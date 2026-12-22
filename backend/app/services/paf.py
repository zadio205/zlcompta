import hashlib
import json
import time
from collections import defaultdict
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from ..actor import current_actor_name, current_actor_role
from ..database import take_write_lock
from ..models import AuditChainBlock, AuditChainHead, EntryLine, JournalEntry
from ..secret_store import key_id, sign

EVENT_VALIDATION = "VALIDATION_ECRITURE"
EVENT_RENUMBERING = "CORRECTION_NUMEROTATION"
EVENT_RESTORE = "RESTAURATION_DOSSIER"
_SEAL_KEY = "empreinte_ecriture"
_NO_HASH = "0" * 64


def _cents(value: Optional[float]) -> Optional[int]:
    return None if value is None else int(round(value * 100))


def compute_entry_digest(entry: JournalEntry, lines: Iterable[EntryLine], **former_ids: int) -> str:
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
        **former_ids,  # restauration : identifiants que l'écriture portait quand elle a été scellée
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


def entry_seal_payload(db: Session, entry: JournalEntry, lines: Optional[List[EntryLine]] = None) -> dict:
    """Contenu scellé d'une écriture. `lines` évite de relire des lignes déjà chargées sous le verrou d'écriture."""
    if lines is None:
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


def _block_hash(b: AuditChainBlock) -> str:
    raw = (
        f"{b.company_id}|{b.block_index}|{b.timestamp.isoformat()}|"
        f"{b.actor_name}|{b.actor_role}|{b.event_type}|{b.reference}|{b.payload_summary}|{b.previous_hash}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --- Repère signé de la fin de la chaîne ---
# Les blocs se tiennent entre eux, mais n'importe qui pouvait retirer les derniers ou tout recalculer. Le repère donne leur
# nombre et la dernière empreinte, signés avec une clé rangée hors de la base.


def _sign_head(head: AuditChainHead) -> str:
    return sign("piste-audit", f"{head.company_id}|{head.blocks_count}|{head.last_hash}|{head.incident}")


def _head_problem(head: Optional[AuditChainHead], count: int, last_hash: str) -> str:
    """Ce qui ne va pas entre le repère signé et les blocs présents, ou une chaîne vide."""
    if head is None:
        return "Repère signé de la piste d'audit absent" if count else ""
    if head.key_id != key_id():
        return "Piste d'audit signée avec la clé d'un autre poste : restaurez la sauvegarde complète, qui contient cette clé"
    if head.signature != _sign_head(head):
        return "Repère signé de la piste d'audit falsifié"
    if count < head.blocks_count:
        return f"{head.blocks_count - count} bloc(s) retiré(s) à la fin de la piste d'audit"
    if (count, last_hash) != (head.blocks_count, head.last_hash):
        return "Fin de la piste d'audit réécrite hors de l'application"
    return ""


def _set_head(db: Session, company_id: int, count: int, last_hash: str, incident: str = "") -> AuditChainHead:
    head = db.get(AuditChainHead, company_id) or AuditChainHead(company_id=company_id)
    head.blocks_count, head.last_hash, head.incident, head.key_id = count, last_hash, incident, key_id()
    head.signature = _sign_head(head)
    db.add(head)
    db.flush()
    return head


def _last_block(db: Session, company_id: int) -> Optional[AuditChainBlock]:
    return (
        db.query(AuditChainBlock).filter(AuditChainBlock.company_id == company_id).order_by(AuditChainBlock.block_index.desc()).first()
    )


def sign_existing_chain(db: Session, company_id: int) -> None:
    """Pose un premier repère sur une chaîne qui n'en a pas (mise à jour) ou qui vient d'un autre poste (restauration)."""
    last = _last_block(db, company_id)
    old = db.get(AuditChainHead, company_id)
    incident = old.incident if old else ""
    if old and last and (last.block_index, last.block_hash) != (old.blocks_count, old.last_hash):
        incident = incident or "La piste restaurée ne correspondait pas à son repère signé"
    if last or old:
        _set_head(db, company_id, last.block_index if last else 0, last.block_hash if last else _NO_HASH, incident)


def adopt_foreign_chains(db: Session) -> None:
    """Base restaurée sans sa clé (fichier .db seul) : ses repères sont signés par un autre poste, illisibles ici."""
    foreign = [h.company_id for h in db.query(AuditChainHead).all() if h.key_id != key_id()]
    for company_id in foreign:
        sign_existing_chain(db, company_id)
    db.flush()
    for company_id in foreign:
        append_audit_block(db, company_id, EVENT_RESTORE, "AUTRE-POSTE", {"cle": "Repère signé de nouveau : base restaurée sans sa clé"})
    db.commit()


def append_audit_block(
    db: Session,
    company_id: int,
    event_type: str,
    reference: str,
    payload: dict,
    actor_name: Optional[str] = None,
    actor_role: Optional[str] = None,
) -> AuditChainBlock:
    return append_audit_blocks(db, company_id, event_type, [(reference, payload)], actor_name, actor_role)[0]


def append_audit_blocks(
    db: Session,
    company_id: int,
    event_type: str,
    items: List[Tuple[str, dict]],
    actor_name: Optional[str] = None,
    actor_role: Optional[str] = None,
) -> List[AuditChainBlock]:
    """Ajoute à la chaîne un bloc par (référence, contenu), dans l'ordre, avec une seule lecture du dernier bloc."""
    actor_name = current_actor_name(actor_name)
    actor_role = current_actor_role(actor_role)
    take_write_lock(db, company_id)
    last_block = _last_block(db, company_id)
    index = last_block.block_index if last_block else 0
    prev_hash = last_block.block_hash if last_block else _NO_HASH
    head = db.query(AuditChainHead).filter(AuditChainHead.company_id == company_id).populate_existing().first()
    # Ajouter un bloc ne doit pas effacer la preuve d'une manipulation antérieure
    incident = (head.incident if head else "") or _head_problem(head, index, prev_hash)
    blocks = []
    for reference, payload in items:
        index += 1
        block = AuditChainBlock(
            company_id=company_id,
            block_index=index,
            timestamp=datetime.utcnow(),
            actor_name=actor_name,
            actor_role=actor_role,
            event_type=event_type,
            reference=reference,
            payload_summary=json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str),
            previous_hash=prev_hash,
        )
        block.block_hash = prev_hash = _block_hash(block)
        blocks.append(block)
    db.add_all(blocks)
    db.flush()
    _set_head(db, company_id, index, prev_hash, incident)
    return blocks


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


def _read_chain(db: Session, company_id: int) -> Tuple[List[AuditChainBlock], Optional[AuditChainHead], str]:
    for attempt in range(3):
        head = db.query(AuditChainHead).filter(AuditChainHead.company_id == company_id).populate_existing().first()
        blocks = (
            db.query(AuditChainBlock)
            .filter(AuditChainBlock.company_id == company_id)
            .order_by(AuditChainBlock.block_index.asc())
            .all()
        )
        problem = _head_problem(head, len(blocks), blocks[-1].block_hash if blocks else _NO_HASH)
        if not problem or attempt == 2:
            break
        time.sleep(0.05)  # un autre poste a pu ajouter un bloc entre les deux lectures
    return blocks, head, problem


def rebase_restored_chain(db: Session, company_id: int, former_company_id: int, entry_ids: Dict[int, int], year_ids: Dict[int, int]) -> None:
    """
    Adapte la piste d'audit d'un dossier restauré sous de nouveaux identifiants, qui entrent dans les empreintes.

    Seul ce qui était juste est recalculé : un bloc ou une écriture déjà falsifiés dans la sauvegarde gardent leur
    empreinte fausse et restent signalés. À appeler protections de la base suspendues.
    """
    blocks = (
        db.query(AuditChainBlock).filter(AuditChainBlock.company_id == company_id).order_by(AuditChainBlock.block_index.asc()).all()
    )
    entries = {e.id: e for e in db.query(JournalEntry).filter(JournalEntry.company_id == company_id)}
    former_years = {new: old for old, new in year_ids.items()}
    renamed: Dict[str, str] = {}
    for b in blocks:
        b.company_id = former_company_id
        sound = _block_hash(b) == b.block_hash
        b.company_id = company_id
        old_hash = b.block_hash
        try:
            payload = json.loads(b.payload_summary or "{}")
        except ValueError:
            payload = {}
        former_id = payload.get("entry_id") if isinstance(payload, dict) else None
        if sound and payload.get(_SEAL_KEY) and former_id:
            entry = entries.get(entry_ids.get(int(former_id), 0))
            if entry is not None:
                payload["entry_id"] = entry.id
                ids = {"id": int(former_id), "exercice": former_years.get(entry.fiscal_year_id, entry.fiscal_year_id)}
                if compute_entry_digest(entry, entry.lines, **ids) == payload[_SEAL_KEY]:
                    payload[_SEAL_KEY] = compute_entry_digest(entry, entry.lines)
                b.payload_summary = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        b.previous_hash = renamed.get(b.previous_hash, b.previous_hash)
        if sound:
            b.block_hash = _block_hash(b)
        renamed[old_hash] = b.block_hash
    for entry in entries.values():
        entry.paf_hash = renamed.get(entry.paf_hash or "", entry.paf_hash)
    db.flush()


def verify_audit_chain(db: Session, company_id: int) -> dict:
    blocks, head, head_problem = _read_chain(db, company_id)
    expected_prev = _NO_HASH
    anomalies = [a for a in dict.fromkeys((head.incident if head else "", head_problem)) if a]
    for position, b in enumerate(blocks, start=1):
        if b.block_index != position:
            anomalies.append(f"Bloc #{position} manquant dans la chaîne")
            break
    for b in blocks:
        if b.previous_hash != expected_prev:
            anomalies.append(f"Rupture de chaînage au bloc #{b.block_index} ({b.reference})")
        if _block_hash(b) != b.block_hash:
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
