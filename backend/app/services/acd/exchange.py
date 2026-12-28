"""
Échange d'écritures entre un dossier ZLCompta et son dossier ACD.

- Envoi : les écritures cochées, avec leur pièce si le cabinet le demande.
- Réception : les écritures d'ACD absentes de ZLCompta, toujours en brouillard.

Le FEC lu dans ACD est comparé aux écritures de ZLCompta avant chaque échange. Une écriture déjà échangée n'est jamais proposée une
seconde fois, et une création restée sans réponse n'est jamais refaite tant que le FEC n'a pas dit si elle a eu lieu.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...actor import current_actor_name
from ...database import take_write_lock
from ...models import AcdDossierLink, AcdExchange, AcdMapping, Company, FiscalYear, GedDocument, JournalEntry
from ...schemas import JournalEntryCreate
from ..accounting import create_journal_entry
from ..imports_mass import _ensure_fec_master_data, _parse_fec_amount, _parse_fec_date, parse_fec_content
from ..fec import FEC_HEADERS
from ..paf import append_audit_block
from ..storage import resolve_ged_path
from .client import AcdClient, AcdError, saved_connection, session
from .matching import KINDS, Matcher, Need, account_root

SOURCE = "IMPORT_ACD"
SEND_AT_ONCE = 20  # l'écran envoie par paquets, pour montrer l'avancement
PIECE_MAX = 16
LABEL_MAX = 50
# Une création sans réponse, absente du FEC après ce délai, n'a pas eu lieu
SETTLE_AFTER = timedelta(minutes=10)
_TO_CHECK = ("EN_COURS", "INCERTAINE")

Line = Tuple[str, int, int]  # compte comparable, débit et crédit en centimes


def _cents(value: float) -> int:
    return round((value or 0.0) * 100)


def _piece(value: str) -> str:
    return " ".join((value or "").split())[:PIECE_MAX].strip().upper()


# --- Lecture du FEC d'ACD -------------------------------------------------------------
@dataclass
class AcdEntry:
    journal: str
    num: str
    day: date
    piece: str
    label: str
    rows: List[dict] = field(default_factory=list)

    @property
    def key(self) -> str:
        return hashlib.sha256(json.dumps([self.journal, self.num, self.day.isoformat()]).encode()).hexdigest()[:20]

    @property
    def amount(self) -> int:
        return sum(r["debit"] for r in self.rows)


def read_entries(text: str, start: date, end: date) -> List[AcdEntry]:
    lines = [l for l in re.split(r"[\r\n]+", text) if l.strip()]
    if not lines:
        return []
    header = lines[0].lstrip("\ufeff")
    separator = max("\t|;", key=header.count)
    names = [h.strip().lower() for h in header.split(separator)]
    if not {"journalcode", "ecriturenum", "ecrituredate", "comptenum"} <= set(names):
        raise AcdError("Le fichier rendu par ACD n'est pas un FEC.")
    found: Dict[tuple, AcdEntry] = {}
    for line in lines[1:]:
        row = {n: v.strip() for n, v in zip(names, line.split(separator))}
        if row.get("journalcode", "").lower() == "journalcode":
            continue  # en-tête du fichier suivant de l'archive
        day = _parse_fec_date(row.get("ecrituredate", ""))
        if day is None or not row.get("comptenum"):
            raise AcdError("Le FEC rendu par ACD contient une ligne sans date ou sans compte. Rien n'a été échangé.")
        if not start <= day <= end:
            continue
        if "debit" in row:
            debit, credit = _cents(_parse_fec_amount(row["debit"])), _cents(_parse_fec_amount(row.get("credit", "")))
        else:
            amount, sens = _cents(_parse_fec_amount(row.get("montant", ""))), row.get("sens", "").upper()
            debit, credit = (amount, 0) if sens in ("D", "DEBIT", "+1", "+") else (0, amount)
        # Un montant négatif d'un côté vaut le même montant de l'autre
        debit, credit = max(debit, 0) + max(-credit, 0), max(credit, 0) + max(-debit, 0)
        key = (row["journalcode"], row["ecriturenum"], day)
        entry = found.setdefault(key, AcdEntry(row["journalcode"], row["ecriturenum"], day, row.get("pieceref", ""), row.get("ecriturelib", "")))
        entry.rows.append({**row, "debit": debit, "credit": credit})
    return list(found.values())


# --- Signatures : une même écriture des deux côtés --------------------------------------
@dataclass(frozen=True)
class Signature:
    journal: str
    day: str
    lines: Tuple[Line, ...]
    piece: str

    @property
    def content(self) -> tuple:
        return self.journal, self.day, self.lines

    def dumps(self) -> str:
        return json.dumps({"journal": self.journal, "day": self.day, "lines": self.lines, "piece": self.piece})

    @classmethod
    def loads(cls, raw: str) -> Optional["Signature"]:
        data = json.loads(raw or "{}")
        if not data:
            return None
        return cls(data["journal"], data["day"], tuple((a, d, c) for a, d, c in data["lines"]), data["piece"])


def signature_of(journal: str, day: date, lines: List[Line], piece: str) -> Signature:
    return Signature(journal.upper(), day.isoformat(), tuple(sorted(l for l in lines if l[1] or l[2])), _piece(piece))


def acd_signature(entry: AcdEntry, matcher: Matcher) -> Signature:
    lines = [(matcher.acd_account(r["comptenum"], r.get("compauxnum", "")), r["debit"], r["credit"]) for r in entry.rows]
    return signature_of(entry.journal, entry.day, lines, entry.piece)


class Ledger:
    """Écritures du FEC d'ACD pas encore reliées à une écriture de ZLCompta."""

    def __init__(self, entries: List[AcdEntry], matcher: Matcher):
        self.left = {i: (e, acd_signature(e, matcher)) for i, e in enumerate(entries)}
        self._index = defaultdict(list)
        for i, (_e, s) in self.left.items():
            self._index[s.content].append(i)

    def take(self, wanted: Dict[int, Signature]) -> Dict[int, AcdEntry]:
        """Relie chaque signature à une écriture d'ACD au plus : d'abord avec le même numéro de pièce, puis sans en tenir compte."""
        found: Dict[int, AcdEntry] = {}
        for same_piece in (True, False):
            for key, signature in wanted.items():
                if key in found:
                    continue
                for i in self._index.get(signature.content, ()):
                    if i in self.left and (not same_piece or self.left[i][1].piece == signature.piece):
                        found[key] = self.left.pop(i)[0]
                        break
        return found


# --- Écriture de ZLCompta dans les codes d'ACD -------------------------------------------
def _fingerprint(entry: JournalEntry) -> str:
    content = [entry.journal_code, str(entry.ecriture_date), entry.piece_ref or ""] + sorted(
        [l.account_num, l.comp_aux_num or "", _cents(l.debit), _cents(l.credit)] for l in entry.lines
    )
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()[:20]


def _text(value: str, size: int) -> str:
    cleaned = " ".join((value or "").replace("’", "'").split())
    return cleaned[:size].strip()


@dataclass
class Outgoing:
    entry: JournalEntry
    journal: Optional[str]
    lines: List[Tuple[Need, Optional[str], object]]
    missing: List[Need]
    blocked: str = ""

    def signature(self) -> Optional[Signature]:
        if self.missing:
            return None
        lines = []
        for need, code, line in self.lines:
            comparable = account_root(code) if need[0] == "GENERAL" else code.upper()
            lines.append((comparable, _cents(line.debit), _cents(line.credit)))
        return signature_of(self.journal, self.entry.ecriture_date, lines, self.entry.piece_ref)


def prepare(entry: JournalEntry, matcher: Matcher) -> Outgoing:
    journal = matcher.journal(entry.journal_code)
    missing: List[Need] = [] if journal else [("JOURNAL", entry.journal_code, entry.journal_label)]
    lines, blocked = [], ""
    for line in entry.lines:
        if not _cents(line.debit) and not _cents(line.credit):
            continue
        need = matcher.need_of(line)
        code = matcher.find(need)
        if code is None:
            missing.append(need)
        else:
            blocked = blocked or matcher.forbidden(need, code)
        lines.append((need, code, line))
        if _cents(line.debit) and _cents(line.credit):
            blocked = "Une ligne porte à la fois un débit et un crédit : ACD la refuse."
    if len(lines) < 2 or sum(_cents(l.debit) - _cents(l.credit) for _n, _c, l in lines):
        blocked = "Écriture déséquilibrée."
    return Outgoing(entry, journal, lines, list(dict.fromkeys(missing)), blocked)


def entry_body(out: Outgoing, matcher: Matcher, ged_id: Optional[int]) -> dict:
    journal = matcher.journals[out.journal]
    by_line = str(journal.get("TypeDeSaisie") or "P").upper() == "B"  # bordereau : la pièce se rattache à chaque ligne
    entry = out.entry
    piece = _text(entry.piece_ref, PIECE_MAX)
    lines = []
    for _need, code, line in out.lines:
        row = {
            "Jour": entry.ecriture_date.day,
            "Compte": code,
            "Libelle": _text(line.line_label or entry.label, LABEL_MAX),
            "Debit": _cents(line.debit) / 100,
            "Credit": _cents(line.credit) / 100,
        }
        if piece:
            row["NumeroPiece"] = piece
            if journal.get("NumeroFacture") is True:
                row["NumeroFacture"] = piece
        if ged_id and by_line:
            row["ReferenceGed"] = str(ged_id)
        lines.append(row)
    body = {"Journal": out.journal, "Mois": entry.ecriture_date.month, "Annee": entry.ecriture_date.year, "LignesEcriture": lines}
    if ged_id and not by_line:
        body["ReferenceGed"] = str(ged_id)
    return body


# --- État d'un dossier --------------------------------------------------------------------
def get_link(db: Session, company_id: int) -> Optional[AcdDossierLink]:
    return db.query(AcdDossierLink).filter(AcdDossierLink.company_id == company_id).first()


def _require(db: Session, company_id: int, fiscal_year_id: int) -> Tuple[AcdDossierLink, FiscalYear]:
    link = get_link(db, company_id)
    if link is None:
        raise HTTPException(status_code=409, detail="Ce dossier n'est pas encore relié à un dossier ACD.")
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if fy is None:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    return link, fy


def state(db: Session, company_id: int) -> dict:
    link = get_link(db, company_id)
    return {
        "connected": saved_connection(db) is not None,
        "link": link and {"code": link.acd_code, "name": link.acd_name, "linked_by": link.linked_by, "linked_at": link.linked_at},
        "chosen": [
            {"kind": m.kind, "zl_code": m.zl_code, "acd_code": m.acd_code}
            for m in db.query(AcdMapping).filter(AcdMapping.company_id == company_id).order_by(AcdMapping.kind, AcdMapping.zl_code)
        ],
    }


def _siren(dossier: dict) -> str:
    return "".join(ch for ch in str(dossier.get("SIRET") or "") if ch.isdigit())[:9]


def list_dossiers(db: Session) -> List[dict]:
    with session(db) as acd:
        rows = acd.dossiers()
    return sorted(
        ({"code": str(d["Code"]), "name": str(d.get("Nom") or ""), "siren": _siren(d)} for d in rows if d.get("Code")),
        key=lambda d: (d["name"].lower(), d["code"]),
    )


def link_dossier(db: Session, company_id: int, code: str, confirmed: bool) -> dict:
    company = db.query(Company).filter(Company.id == company_id).first()
    if company is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    company_siren = company.siren
    dossier = next((d for d in list_dossiers(db) if d["code"] == code), None)
    if dossier is None:
        raise HTTPException(status_code=404, detail=f"Le dossier {code} n'est pas ouvert à ce compte ACD.")
    if dossier["siren"] != company_siren and not confirmed:
        raise HTTPException(
            status_code=409,
            detail=(f"Le SIREN de ce dossier ACD est {dossier['siren']}, celui du dossier ZLCompta est {company_siren}." if dossier["siren"]
                    else "Ce dossier ACD n'a pas de SIRET : vérifiez que c'est la bonne entreprise."),
        )
    other = db.query(AcdDossierLink).filter(AcdDossierLink.acd_code == code, AcdDossierLink.company_id != company_id).first()
    if other is not None:
        raise HTTPException(status_code=409, detail="Ce dossier ACD est déjà relié à un autre dossier ZLCompta.")
    link = get_link(db, company_id)
    if link is not None and link.acd_code != code:
        _forget(db, company_id, link)
        link = None
    if link is None:
        db.add(AcdDossierLink(company_id=company_id, acd_code=code, acd_name=dossier["name"][:200], linked_by=current_actor_name()))
        append_audit_block(db, company_id, "LIAISON_ACD", code, {"dossier_acd": code, "nom": dossier["name"]})
    db.commit()
    return state(db, company_id)


def _forget(db: Session, company_id: int, link: AcdDossierLink) -> None:
    """Les codes choisis valaient pour ce dossier ACD. Les échanges restent : ils évitent un doublon si on le relie de nouveau."""
    db.query(AcdMapping).filter(AcdMapping.company_id == company_id).delete()
    append_audit_block(db, company_id, "LIAISON_ACD", link.acd_code, {"dossier_acd": link.acd_code, "retire": True})
    db.delete(link)
    db.flush()


def unlink_dossier(db: Session, company_id: int) -> dict:
    link = get_link(db, company_id)
    if link is not None:
        _forget(db, company_id, link)
        db.commit()
    return state(db, company_id)


def save_mappings(db: Session, company_id: int, items: List[dict]) -> dict:
    """Un code ACD vide retire le choix."""
    if get_link(db, company_id) is None:
        raise HTTPException(status_code=409, detail="Ce dossier n'est pas encore relié à un dossier ACD.")
    take_write_lock(db, company_id)
    known = {(m.kind, m.zl_code): m for m in db.query(AcdMapping).filter(AcdMapping.company_id == company_id)}
    for item in items:
        kind, zl_code, acd_code = item["kind"], item["zl_code"].strip(), item["acd_code"].strip()
        if kind not in KINDS or not zl_code:
            raise HTTPException(status_code=400, detail="Correspondance illisible.")
        row = known.get((kind, zl_code))
        if not acd_code:
            if row is not None:
                db.delete(row)
        elif row is not None:
            row.acd_code = acd_code
        else:
            known[(kind, zl_code)] = AcdMapping(company_id=company_id, kind=kind, zl_code=zl_code, acd_code=acd_code)
            db.add(known[(kind, zl_code)])
    db.commit()
    return state(db, company_id)


def create_party(db: Session, company_id: int, kind: str, zl_code: str, code: str, label: str) -> dict:
    """Crée le client ou le fournisseur dans ACD, rattaché au compte collectif des tiers du même genre."""
    link = get_link(db, company_id)
    if link is None:
        raise HTTPException(status_code=409, detail="Ce dossier n'est pas encore relié à un dossier ACD.")
    code, label = code.strip().upper(), _text(label, LABEL_MAX)
    if kind not in ("FOURNISSEUR", "CLIENT") or not code or not label:
        raise HTTPException(status_code=400, detail="Indiquez le code et le nom du tiers à créer.")
    with session(db, link.acd_code) as acd:
        acd.forget_lists()
        rows = acd.suppliers() if kind == "FOURNISSEUR" else acd.customers()
        if any(str(r.get("Code") or "").strip().upper() == code for r in rows):
            raise HTTPException(status_code=409, detail=f"Le code {code} existe déjà dans ACD. Choisissez-le dans la liste ou tapez un autre code.")
        used = Counter(str(r.get("CptCptCol") or "").strip() for r in rows)
        used.pop("", None)
        root = "40" if kind == "FOURNISSEUR" else "41"
        collective = used.most_common(1)[0][0] if used else next(
            (c for c in sorted(str(a.get("Code") or "").strip() for a in acd.general_accounts()) if c.startswith(root + "1")), None
        )
        if collective is None:
            raise HTTPException(status_code=409, detail=f"Aucun compte collectif {root}1 dans ce dossier ACD. Créez d'abord ce tiers dans ACD.")
        acd.create_party(kind, code, label, collective)
    append_audit_block(db, company_id, "LIAISON_ACD", code, {"tiers_cree_dans_acd": code, "nom": label})
    return save_mappings(db, company_id, [{"kind": kind, "zl_code": zl_code, "acd_code": code}])


# --- Comparaison des deux dossiers ------------------------------------------------------------
@dataclass
class Comparison:
    outgoing: Dict[int, Outgoing]
    exchanges: Dict[int, AcdExchange]  # par écriture ZLCompta
    present: Dict[int, AcdEntry]  # écritures ZLCompta retrouvées dans ACD sans avoir été échangées
    lost: Dict[int, AcdExchange]  # écritures échangées, introuvables telles quelles dans ACD
    incoming: List[AcdEntry]
    changed: set  # clés des écritures d'ACD qui remplacent une écriture déjà échangée


def _compare(db: Session, acd: AcdClient, link: AcdDossierLink, fy: FiscalYear, matcher: Matcher, *, fresh: bool = True) -> Comparison:
    """`fresh=False` reprend le FEC lu il y a peu : un envoi par paquets ne le redemande pas à chaque fois."""
    company_id, acd_code, fy_id = link.company_id, link.acd_code, fy.id
    start, end = fy.start_date, fy.end_date
    db.commit()  # la lecture du FEC peut durer : la base reste libre
    ledger = Ledger(read_entries(acd.fec(start, end, fresh=fresh), start, end), matcher)

    def read_exchanges() -> Dict[int, AcdExchange]:
        rows = db.query(AcdExchange).filter(
            AcdExchange.company_id == company_id, AcdExchange.fiscal_year_id == fy_id,
            AcdExchange.linked_entry_id.isnot(None), AcdExchange.acd_dossier == acd_code,
        )
        return {x.linked_entry_id: x for x in rows}

    exchanges = read_exchanges()
    in_acd = {i: x for i, x in exchanges.items() if x.status in ("FAITE", *_TO_CHECK)}
    signatures = {i: s for i, x in in_acd.items() if (s := Signature.loads(x.signature_json))}
    matched = ledger.take(signatures)

    now = datetime.utcnow()
    for i, x in in_acd.items():
        if x.status not in _TO_CHECK:
            continue
        # La connexion est réservée à cette comparaison : une demande encore « en cours » a été interrompue
        if i in matched:
            x.status, x.message = "FAITE", "Réponse d'ACD perdue, écriture retrouvée dans son FEC."
        elif fresh and now - x.updated_at > SETTLE_AFTER:
            x.status, x.message = "REFUSEE", "ACD n'avait pas répondu et l'écriture est absente de son FEC : vous pouvez la renvoyer."
        elif x.status == "EN_COURS":
            x.status, x.message = "INCERTAINE", "Envoi interrompu avant la réponse d'ACD."
    db.commit()

    exchanges = read_exchanges()
    in_acd = {i: x for i, x in exchanges.items() if x.status in ("FAITE", *_TO_CHECK)}
    entries = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fy_id)
        .order_by(JournalEntry.ecriture_date, JournalEntry.id)
        .all()
    )
    outgoing = {e.id: prepare(e, matcher) for e in entries}
    free = {i: s for i, o in outgoing.items() if (i not in exchanges or exchanges[i].status in ("REFUSEE", "PREPARATION")) and (s := o.signature())}
    present = ledger.take(free)
    lost = {i: x for i, x in in_acd.items() if i not in matched and x.status == "FAITE"}

    # Une écriture modifiée dans ACD depuis l'échange n'est pas une nouvelle écriture
    lost_nums = {(s.journal, x.acd_entry_id) for i, x in lost.items() if x.direction == "RECEPTION" and (s := signatures.get(i))}
    lost_pieces = {(s.journal, s.piece) for i in lost if (s := signatures.get(i)) and s.piece}
    incoming, changed = [], set()
    for entry, signature in ledger.left.values():
        incoming.append(entry)
        if (signature.journal, entry.num) in lost_nums or (signature.journal, signature.piece) in lost_pieces:
            changed.add(entry.key)
    incoming.sort(key=lambda e: (e.day, e.journal, e.num))
    return Comparison(outgoing, exchanges, present, lost, incoming, changed)


def _documents(db: Session, company_id: int) -> Dict[int, List[GedDocument]]:
    found = defaultdict(list)
    for doc in db.query(GedDocument).filter(GedDocument.company_id == company_id, GedDocument.linked_entry_id.isnot(None)).order_by(GedDocument.id):
        found[doc.linked_entry_id].append(doc)
    return found


def _outgoing_state(o: Outgoing, c: Comparison, matcher: Matcher) -> Tuple[str, str]:
    x = c.exchanges.get(o.entry.id)
    if x is not None and x.status in ("FAITE", *_TO_CHECK):
        if x.status in _TO_CHECK:
            return "INCERTAINE", "ACD n'a pas répondu. Comparez de nouveau dans dix minutes : ZLCompta dira si l'écriture existe."
        if o.entry.id in c.lost:
            return "ECART", "Modifiée ou supprimée dans ACD depuis l'échange. Corrigez-la à la main d'un côté ou de l'autre."
        if x.entry_version != _fingerprint(o.entry):
            return "ECART", "Modifiée dans ZLCompta depuis l'échange. Reportez la modification dans ACD."
        return "FAITE", "Reçue d'ACD." if x.direction == "RECEPTION" else x.message
    if o.entry.id in c.present:
        return "PRESENTE", f"Déjà dans ACD : journal {c.present[o.entry.id].journal}, écriture {c.present[o.entry.id].num}."
    if matcher.is_opening(o.journal or o.entry.journal_code):
        return "BLOQUEE", "À-nouveaux : ACD les calcule lui-même."
    if o.missing:
        return "A_RELIER", "Code ACD à indiquer : " + ", ".join(code for _k, code, _l in o.missing) + "."
    if o.blocked:
        return "BLOQUEE", o.blocked
    return "A_ENVOYER", x.message if x is not None else ""


def compare(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    link, fy = _require(db, company_id, fiscal_year_id)
    with session(db, link.acd_code) as acd:
        acd.forget_lists()
        matcher = Matcher(db, company_id, acd)
        result = _compare(db, acd, link, fy, matcher)
    documents = _documents(db, company_id)

    outgoing, missing = [], {}
    for o in result.outgoing.values():
        status, message = _outgoing_state(o, result, matcher)
        e = o.entry
        if status == "A_RELIER":
            for need in o.missing:
                missing.setdefault(need[:2], [need, 0])[1] += 1
        outgoing.append({
            "entry_id": e.id, "journal": e.journal_code, "num": e.ecriture_num, "date": e.ecriture_date, "piece": e.piece_ref, "label": e.label,
            "amount": sum(_cents(l.debit) for l in e.lines) / 100, "validated": e.status == "VALIDE", "documents": len(documents.get(e.id, ())),
            "status": status, "message": message,
        })

    has_opening = any(matcher.is_opening(o.entry.journal_code) for o in result.outgoing.values())
    incoming = []
    for entry in result.incoming:
        blocked = _incoming_block(entry, result, matcher, has_opening)
        incoming.append({
            "key": entry.key, "journal": entry.journal, "num": entry.num, "date": entry.day, "piece": entry.piece, "label": entry.label,
            "amount": entry.amount / 100, "blocked": blocked,
        })
    return {
        **state(db, company_id),
        "outgoing": outgoing,
        "incoming": incoming,
        "missing": [
            {
                "kind": kind, "zl_code": code, "label": need[2], "count": count,
                "suggested_code": matcher.suggested_party_code(kind, need[2]) if kind in ("FOURNISSEUR", "CLIENT") else "",
            }
            for (kind, code), (need, count) in sorted(missing.items())
        ],
        "choices": matcher.choices(),
    }


def _incoming_block(entry: AcdEntry, c: Comparison, matcher: Matcher, has_opening: bool) -> str:
    if entry.key in c.changed:
        return "Modifiée dans ACD depuis l'échange : corrigez l'écriture dans ZLCompta."
    if sum(r["debit"] - r["credit"] for r in entry.rows):
        return "Déséquilibrée dans le FEC d'ACD."
    if has_opening and matcher.is_opening(entry.journal):
        return "ZLCompta a déjà les à-nouveaux de cet exercice."
    return ""


# --- Envoi --------------------------------------------------------------------------------------
def _claim(db: Session, link: AcdDossierLink, entry: JournalEntry, signature: Signature) -> AcdExchange:
    """Réserve l'écriture avant de parler à ACD : deux personnes ne peuvent pas l'envoyer en même temps."""
    take_write_lock(db, link.company_id)
    x = db.query(AcdExchange).filter(AcdExchange.linked_entry_id == entry.id).first()
    if x is not None and x.acd_dossier != link.acd_code:  # échangée avec un dossier ACD relié auparavant
        db.delete(x)
        db.flush()
        x = None
    if x is None:
        x = AcdExchange(company_id=link.company_id, fiscal_year_id=entry.fiscal_year_id, linked_entry_id=entry.id, direction="ENVOI", acd_dossier=link.acd_code)
        db.add(x)
    x.status, x.message, x.done_by = "PREPARATION", "", current_actor_name()
    x.signature_json, x.entry_version = signature.dumps(), _fingerprint(entry)
    db.commit()
    return x


def _send_document(db: Session, acd: AcdClient, x: AcdExchange, out: Outgoing, documents: List[GedDocument]) -> str:
    """Dépose la première pièce lisible dans la GED d'ACD. Renvoie ce que l'utilisateur doit savoir."""
    if x.acd_ged_id:
        return ""
    for doc in documents:
        path = resolve_ged_path(doc.file_path, doc.company_id)
        if path is None or not path.is_file():
            continue
        name, mime, content = doc.filename, doc.mime_type or mimetypes.guess_type(doc.filename)[0] or "application/octet-stream", path.read_bytes()
        db.commit()
        branch = acd.filing_branch(out.journal)
        if not branch:
            raise AcdError(f"ACD n'a pas de plan de classement pour les pièces du journal {out.journal}. Réglez-le dans ACD, ou envoyez sans les pièces.", status=422)
        x.acd_ged_id = acd.add_document(name, content, mime, branch, out.entry.ecriture_date)
        db.commit()  # une nouvelle tentative ne la déposera pas une seconde fois
        return "Seule la première pièce est partie : ACD en accepte une par écriture." if len(documents) > 1 else ""
    return "Le fichier de la pièce est introuvable : écriture envoyée sans elle." if documents else ""


def send(db: Session, company_id: int, fiscal_year_id: int, entry_ids: List[int], with_documents: bool) -> dict:
    link, fy = _require(db, company_id, fiscal_year_id)
    wanted = list(dict.fromkeys(entry_ids))
    if not wanted or len(wanted) > SEND_AT_ONCE:
        raise HTTPException(status_code=400, detail=f"Envoyez de 1 à {SEND_AT_ONCE} écritures à la fois.")
    results = []
    with session(db, link.acd_code) as acd:
        matcher = Matcher(db, company_id, acd)
        result = _compare(db, acd, link, fy, matcher, fresh=False)
        documents = _documents(db, company_id) if with_documents else {}
        for entry_id in wanted:
            out = result.outgoing.get(entry_id)
            if out is None:
                results.append({"entry_id": entry_id, "sent": False, "message": "Écriture introuvable dans cet exercice."})
                continue
            status, message = _outgoing_state(out, result, matcher)
            if status != "A_ENVOYER":
                results.append({"entry_id": entry_id, "sent": False, "message": message or "Déjà dans ACD."})
                continue
            x = _claim(db, link, out.entry, out.signature())
            try:
                note = _send_document(db, acd, x, out, documents.get(entry_id, [])) if with_documents else ""
                body = entry_body(out, matcher, x.acd_ged_id if with_documents else None)
                x.status = "EN_COURS"
                db.commit()
                x.acd_entry_id = str(acd.create_entry(body))
                x.status, x.message = "FAITE", note
            except AcdError as exc:
                x.status, x.message = ("INCERTAINE" if exc.uncertain and x.status == "EN_COURS" else "REFUSEE"), str(exc.detail)[:500]
                db.commit()
                results.append({"entry_id": entry_id, "sent": False, "message": x.message})
                if exc.status_code in (502, 409):
                    break  # panne ou droits : les suivantes échoueraient aussi
                continue
            db.commit()
            results.append({"entry_id": entry_id, "sent": True, "message": note})
    sent = [r["entry_id"] for r in results if r["sent"]]
    if sent:
        nums = [result.outgoing[i].entry.ecriture_num for i in sent]
        append_audit_block(db, company_id, "ENVOI_ACD", link.acd_code, {"dossier_acd": link.acd_code, "ecritures": nums})
        db.commit()
    return {"results": results, "stopped": len(results) < len(wanted)}


# --- Réception ------------------------------------------------------------------------------------
def _as_zl_fec(entries: List[AcdEntry], matcher: Matcher) -> str:
    """Les écritures retenues, en FEC, avec les codes de ZLCompta : la suite est celle de la reprise d'un FEC."""
    lines = ["\t".join(FEC_HEADERS)]
    for number, entry in enumerate(entries):
        journal = matcher.zl_journal(entry.journal)
        for r in entry.rows:
            account, label, aux, aux_label = matcher.zl_line(r["comptenum"], r.get("comptelib", ""), r.get("compauxnum", ""), r.get("compauxlib", ""))
            values = [
                journal, r.get("journallib", ""), str(number), f"{entry.day:%Y%m%d}", account, label, aux, aux_label, entry.piece, r.get("piecedate", ""),
                r.get("ecriturelib", ""), f"{r['debit'] / 100:.2f}", f"{r['credit'] / 100:.2f}", "", "", "", "", "",
            ]
            lines.append("\t".join(" ".join(str(v).split()) for v in values))
    return "\n".join(lines)


def receive(db: Session, company_id: int, fiscal_year_id: int, keys: List[str]) -> dict:
    link, fy = _require(db, company_id, fiscal_year_id)
    if fy.is_closed:
        raise HTTPException(status_code=409, detail="Cet exercice est clôturé dans ZLCompta : il ne reçoit plus d'écriture.")
    with session(db, link.acd_code) as acd:
        matcher = Matcher(db, company_id, acd)
        result = _compare(db, acd, link, fy, matcher)
        acd_code, fy_id = link.acd_code, fy.id
        has_opening = any(matcher.is_opening(o.entry.journal_code) for o in result.outgoing.values())
        available = {e.key: e for e in result.incoming if not _incoming_block(e, result, matcher, has_opening)}
        chosen = [available[k] for k in dict.fromkeys(keys) if k in available]
        if not chosen:
            raise HTTPException(status_code=409, detail="Ces écritures ne sont plus à recevoir. Comparez de nouveau les deux dossiers.")
        parsed = parse_fec_content(_as_zl_fec(chosen, matcher), third_party_mode="KEEP_RAW", remap_79=fy.start_date >= date(2025, 1, 1))
        _ensure_fec_master_data(db, company_id, parsed)
        db.commit()

        actor, received, refused = current_actor_name(), 0, []
        for (journal, number), rows in parsed["grouped_entries"].items():
            source = chosen[int(number)]
            first = rows[0]
            try:
                entry = create_journal_entry(
                    db, company_id,
                    JournalEntryCreate(
                        fiscal_year_id=fy_id, journal_code=journal, ecriture_date=source.day, piece_ref=(source.piece or source.num)[:80],
                        piece_date=first["piece_date"], label=(source.label or f"Écriture ACD {source.num}")[:250], source=SOURCE,
                        lines=[
                            {k: r[k] for k in ("account_num", "account_label", "comp_aux_num", "comp_aux_lib", "line_label", "debit", "credit")}
                            for r in rows if r["debit"] or r["credit"]
                        ],
                    ),
                    commit=False,
                )
                entry.origin_num = source.num[:60]
                db.add(AcdExchange(
                    company_id=company_id, fiscal_year_id=fy_id, linked_entry_id=entry.id, direction="RECEPTION", status="FAITE", acd_dossier=acd_code,
                    acd_entry_id=source.num[:60], signature_json=acd_signature(source, matcher).dumps(), entry_version=_fingerprint(entry), done_by=actor,
                ))
                db.commit()  # l'écriture et la trace de sa réception ensemble, ou aucune des deux
                received += 1
            except (HTTPException, IntegrityError) as exc:
                db.rollback()
                refused.append({"journal": source.journal, "num": source.num, "message": exc.detail if isinstance(exc, HTTPException) else "Enregistrement refusé."})
        if received:
            append_audit_block(db, company_id, "RECEPTION_ACD", acd_code, {"dossier_acd": acd_code, "ecritures": received})
            db.commit()
    return {"received": received, "refused": refused[:50], "accounts_79_remapped": parsed["third_party_analysis"]["accounts_79_remapped_count"]}
