import hashlib
import json
from collections import defaultdict
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Set

from sqlalchemy.orm import Session

from ..actor import current_actor_name, current_actor_role
from ..database import take_write_lock
from ..models import AuditChainBlock, EntryLine, JournalEntry

EVENT_VALIDATION = "VALIDATION_ECRITURE"
EVENT_RENUMBERING = "CORRECTION_NUMEROTATION"
_SEAL_KEY = "empreinte_ecriture"


def _cents(value: Optional[float]) -> Optional[int]:
    return None if value is None else int(round(value * 100))


def compute_entry_digest(entry: JournalEntry, lines: Iterable[EntryLine]) -> str:
    """Empreinte d'une écriture et de toutes ses lignes. Le lettrage et le pointage n'en font pas partie : ils évoluent."""
    content = {
        "id": entry.id,
        "exercice": entry.fiscal_year_id,
        "journal": entry.journal_code,
        "journal_lib": entry.journal_label,
        "num": entry.ecriture_num,
        "date": str(entry.ecriture_date),
        "piece": entry.piece_ref,
        "piece_date": str(entry.piece_date),
        "libelle": entry.label,
        "validation": str(entry.valid_date),
        "lignes": [
            [
                l.account_num,
                l.account_label,
                l.comp_aux_num or "",
                l.comp_aux_lib or "",
                l.line_label,
                _cents(l.debit or 0.0),
                _cents(l.credit or 0.0),
                _cents(l.montant_devise),
                l.idevise or "",
            ]
            for l in sorted(lines, key=lambda x: x.id)
        ],
    }
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def entry_seal_payload(db: Session, entry: JournalEntry) -> dict:
    lines = db.query(EntryLine).filter(EntryLine.entry_id == entry.id).all()
    return {
        "entry_id": entry.id,
        "ecriture_num": entry.ecriture_num,
        "date": str(entry.ecriture_date),
        "piece_ref": entry.piece_ref,
        "total": round(sum(l.debit or 0.0 for l in lines), 2),
        "label": entry.label,
        _SEAL_KEY: compute_entry_digest(entry, lines),
    }


def append_audit_block(
    db: Session,
    company_id: int,
    event_type: str,
    reference: str,
    payload: dict,
    actor_name: Optional[str] = None,
    actor_role: Optional[str] = None,
) -> AuditChainBlock:
    actor_name = current_actor_name(actor_name)
    actor_role = current_actor_role(actor_role)
    take_write_lock(db, company_id)
    last_block = (
        db.query(AuditChainBlock)
        .filter(AuditChainBlock.company_id == company_id)
        .order_by(AuditChainBlock.block_index.desc())
        .first()
    )
    next_index = (last_block.block_index + 1) if last_block else 1
    prev_hash = last_block.block_hash if last_block else ("0" * 64)
    now = datetime.utcnow()
    summary_str = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)

    raw = f"{company_id}|{next_index}|{now.isoformat()}|{actor_name}|{actor_role}|{event_type}|{reference}|{summary_str}|{prev_hash}"
    block_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()

    block = AuditChainBlock(
        company_id=company_id,
        block_index=next_index,
        timestamp=now,
        actor_name=actor_name,
        actor_role=actor_role,
        event_type=event_type,
        reference=reference,
        payload_summary=summary_str,
        previous_hash=prev_hash,
        block_hash=block_hash,
    )
    db.add(block)
    db.flush()
    return block


def _check_sealed_entries(db: Session, company_id: int, blocks: List[AuditChainBlock]) -> dict:
    """Compare les écritures validées, lignes comprises, avec ce que la chaîne a scellé."""
    seals: Dict[int, dict] = {}  # le dernier scellement d'une écriture fait foi
    legacy: Dict[str, dict] = {}  # anciens blocs : ni identifiant, ni lignes
    for b in blocks:
        if b.event_type not in (EVENT_VALIDATION, EVENT_RENUMBERING):
            continue
        try:
            payload = json.loads(b.payload_summary or "{}")
        except ValueError:
            continue
        if payload.get(_SEAL_KEY) and payload.get("entry_id"):
            seals[int(payload["entry_id"])] = payload
        elif b.event_type == EVENT_VALIDATION:
            legacy[b.block_hash] = payload

    entries = (
        db.query(JournalEntry).filter(JournalEntry.company_id == company_id, JournalEntry.status == "VALIDE").all()
    )
    lines_by_entry: Dict[int, List[EntryLine]] = defaultdict(list)
    for line in (
        db.query(EntryLine)
        .join(JournalEntry, JournalEntry.id == EntryLine.entry_id)
        .filter(JournalEntry.company_id == company_id, JournalEntry.status == "VALIDE")
    ):
        lines_by_entry[line.entry_id].append(line)

    anomalies: List[str] = []
    legacy_seen: Set[str] = set()
    for e in entries:
        lines = lines_by_entry.get(e.id, [])
        if e.id in seals:
            if compute_entry_digest(e, lines) != seals[e.id][_SEAL_KEY]:
                anomalies.append(f"Écriture {e.ecriture_num} modifiée après sa validation")
            continue
        old = legacy.get(e.paf_hash or "")
        if old is None:
            anomalies.append(f"Écriture {e.ecriture_num} validée sans scellement")
            continue
        legacy_seen.add(e.paf_hash)
        total = round(sum(l.debit or 0.0 for l in lines), 2)
        same = (
            old.get("ecriture_num") == e.ecriture_num
            and old.get("date") == str(e.ecriture_date)
            and old.get("piece_ref") == e.piece_ref
            and old.get("label") == e.label
            and abs(float(old.get("total") or 0.0) - total) < 0.01
        )
        if not same:
            anomalies.append(f"Écriture {e.ecriture_num} modifiée après sa validation")

    validated_ids = {e.id for e in entries}
    validated_hashes = {e.paf_hash for e in entries}
    for entry_id, payload in seals.items():
        if entry_id not in validated_ids:
            anomalies.append(f"Écriture validée {payload.get('ecriture_num')} disparue")
    for block_hash, payload in legacy.items():
        if block_hash not in validated_hashes:
            anomalies.append(f"Écriture validée {payload.get('ecriture_num')} disparue")

    return {"anomalies": anomalies, "checked": len(entries), "legacy": len(legacy_seen)}


def verify_audit_chain(db: Session, company_id: int) -> dict:
    blocks = (
        db.query(AuditChainBlock)
        .filter(AuditChainBlock.company_id == company_id)
        .order_by(AuditChainBlock.block_index.asc())
        .all()
    )
    expected_prev = "0" * 64
    anomalies = []
    for position, b in enumerate(blocks, start=1):
        if b.block_index != position:
            anomalies.append(f"Bloc #{position} manquant dans la chaîne")
            break
    for b in blocks:
        if b.previous_hash != expected_prev:
            anomalies.append(f"Rupture de chaînage au bloc #{b.block_index} ({b.reference})")
        raw = (
            f"{b.company_id}|{b.block_index}|{b.timestamp.isoformat()}|"
            f"{b.actor_name}|{b.actor_role}|{b.event_type}|{b.reference}|{b.payload_summary}|{b.previous_hash}"
        )
        recomputed = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if recomputed != b.block_hash:
            anomalies.append(f"Empreinte SHA-256 altérée au bloc #{b.block_index} ({b.reference})")
        expected_prev = b.block_hash

    entries_check = _check_sealed_entries(db, company_id, blocks)
    anomalies.extend(entries_check["anomalies"])

    return {
        "company_id": company_id,
        "total_blocks": len(blocks),
        "is_intact": len(anomalies) == 0,
        "latest_hash": blocks[-1].block_hash if blocks else None,
        "anomalies": anomalies[:50],
        "anomalies_count": len(anomalies),
        "entries_checked": entries_check["checked"],
        # Écritures validées avant le scellement des lignes : seuls en-tête et total sont contrôlés
        "entries_without_line_seal": entries_check["legacy"],
        "blocks": [
            {
                "id": b.id,
                "block_index": b.block_index,
                "timestamp": b.timestamp.isoformat(),
                "actor_name": b.actor_name,
                "actor_role": b.actor_role,
                "event_type": b.event_type,
                "reference": b.reference,
                "payload_summary": b.payload_summary,
                "previous_hash": b.previous_hash,
                "block_hash": b.block_hash,
            }
            for b in reversed(blocks[-50:])
        ],
    }
