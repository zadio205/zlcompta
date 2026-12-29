"""Retrouver une facture par montant, tiers, numéro ou date, dans tous les exercices d'un dossier. Ne modifie rien.

Une facture est une écriture qui porte un tiers (401, 404, 411) et une contrepartie de charge, d'immobilisation ou de produit.
Un achat payé comptant, sans compte de tiers, est rendu aussi. Un règlement seul n'est jamais pris pour une facture.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session, lazyload

from ..models import EntryLine, FacturXInvoice, JournalEntry, ThirdParty
from .missions.commun import centimes, sans_accent
from .missions.etude import Piece, lire_pieces

_SUPPLIER, _CLIENT = ("401", "404"), ("411",)
_CASH_PURCHASE = ("60", "61", "62", "20", "21")
_COUNTERPART = ("2", "6", "7", "4191", "4091")
_VAT = ("4452", "4456", "4457")
_TOLERANCE = 1  # centime
_NEAR = 5


@dataclass
class _Found:
    entry: JournalEntry
    side: str
    lines: list
    names: str
    net: int
    vat: int
    gross: int


def _words(text: str) -> List[str]:
    return sans_accent(text).replace("-", " ").split()


def _named(names: str, wanted: List[str]) -> bool:
    return all(w in names for w in wanted)


def _matched_amount(amounts: Dict[str, int], wanted: int) -> Optional[str]:
    return next((k for k, v in amounts.items() if v and abs(abs(v) - abs(wanted)) <= _TOLERANCE), None)


def _amounts(gross: int, net: int, vat: int) -> Dict[str, int]:
    return {"TTC": gross, "HT": net, "TVA": vat}


def _read_invoices(db: Session, company_id: int, start: Optional[date], end: Optional[date]) -> List[_Found]:
    parties = {t.code_aux: t.name for t in db.query(ThirdParty).filter(ThirdParty.company_id == company_id)}
    accounts = or_(*(EntryLine.account_num.like(f"{p}%") for p in (*_SUPPLIER, *_CLIENT, *_CASH_PURCHASE)))
    q = db.query(JournalEntry).filter(
        JournalEntry.company_id == company_id, JournalEntry.journal_code.notin_(("AN", "RAN")), JournalEntry.lines.any(accounts),
    )
    if start:
        q = q.filter(JournalEntry.ecriture_date >= start)
    if end:
        q = q.filter(JournalEntry.ecriture_date <= end)
    out = []
    for e in q.order_by(JournalEntry.ecriture_date.desc(), JournalEntry.id.desc()):
        net = {l.id: centimes(l.debit) - centimes(l.credit) for l in e.lines}

        def total(*prefixes: str) -> int:
            return sum(net[l.id] for l in e.lines if l.account_num.startswith(prefixes))

        counterpart = [l for l in e.lines if l.account_num.startswith(_COUNTERPART)]
        if not counterpart:
            continue
        third = [l for l in e.lines if l.account_num.startswith((*_SUPPLIER, *_CLIENT))]
        if third:
            side = "CLIENT" if third[0].account_num.startswith(_CLIENT) else "FOURNISSEUR"
        elif any(l.account_num.startswith("5") for l in e.lines) and all(l.account_num.startswith(_CASH_PURCHASE) for l in counterpart):
            side = "ACHAT_COMPTANT"
        else:
            continue
        sign = -1 if side == "CLIENT" else 1
        ht, vat = sign * total(*_COUNTERPART), sign * total(*_VAT)
        names = " ".join([e.label or "", *(f"{l.comp_aux_num or ''} {l.comp_aux_lib or ''} {l.line_label or ''} {parties.get(l.comp_aux_num, '')}" for l in e.lines)])
        out.append(_Found(e, side, third, sans_accent(names).replace("-", " "), ht, vat, ht + vat))
    return out


def _settlements(db: Session, company_id: int, found: List[_Found]) -> Dict[int, dict]:
    """Lettrage des lignes de tiers et date des règlements lettrés avec elles."""
    # Les codes « L<numéro> » sont uniques ; ceux d'un FEC importé recommencent chaque année
    def key(line: EntryLine, entry: JournalEntry) -> tuple:
        code = line.ecriture_let
        return line.account_num, code, 0 if code[:1] == "L" and code[1:].isdigit() else entry.fiscal_year_id

    codes = {l.ecriture_let for f in found for l in f.lines if l.ecriture_let}
    dates = defaultdict(set)
    if codes:
        rows = (
            db.query(EntryLine, JournalEntry).join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
            .filter(JournalEntry.company_id == company_id, EntryLine.ecriture_let.in_(codes))
        )
        for line, entry in rows:
            if any(l.account_num.startswith("5") for l in entry.lines):
                dates[key(line, entry)].add(str(entry.ecriture_date))
    out = {}
    for f in found:
        lettered = [l for l in f.lines if l.ecriture_let]
        if not f.lines:
            state = "PAYEE_COMPTANT"
        else:
            state = "NON_LETTREE" if not lettered else "LETTREE" if len(lettered) == len(f.lines) else "LETTREE_EN_PARTIE"
        out[f.entry.id] = {"etat": state, "dates": sorted(set().union(*(dates[key(l, f.entry)] for l in lettered)))}
    return out


def search_invoices(
    db: Session, company_id: int, *, amount: Optional[float] = None, party: str = "", number: str = "", side: Optional[str] = None,
    start: Optional[date] = None, end: Optional[date] = None, limit: int = 20,
) -> dict:
    wanted_amount = centimes(amount) if amount is not None else None
    wanted_name = _words(party)
    wanted_number = "".join(_words(number))

    def right_number(*texts: str) -> bool:
        return not wanted_number or any(wanted_number in "".join(_words(t or "")) for t in texts)

    invoices = [f for f in _read_invoices(db, company_id, start, end) if not side or f.side == side or (side == "FOURNISSEUR" and f.side == "ACHAT_COMPTANT")]
    electronic = {
        n.linked_entry_id: n.invoice_number
        for n in db.query(FacturXInvoice).options(lazyload("*")).filter(FacturXInvoice.company_id == company_id, FacturXInvoice.linked_entry_id.isnot(None))
    }
    documents = lire_pieces(db, company_id)
    by_entry = defaultdict(list)
    for d in documents:
        if d.ecriture_id:
            by_entry[d.ecriture_id].append(d)

    def matched(f: _Found) -> Optional[str]:
        return _matched_amount(_amounts(f.gross, f.net, f.vat), wanted_amount) if wanted_amount is not None else None

    def names_ok(f: _Found) -> bool:
        return _named(f"{f.names} {' '.join(sans_accent(d.tiers) for d in by_entry[f.entry.id])}", wanted_name)

    def number_ok(f: _Found) -> bool:
        return right_number(f.entry.piece_ref, f.entry.label, electronic.get(f.entry.id, ""), *(d.numero for d in by_entry[f.entry.id]))

    hits = [f for f in invoices if names_ok(f) and number_ok(f) and (wanted_amount is None or matched(f))]
    near: List[_Found] = []
    if not hits and wanted_amount is not None:
        same_name = sorted((f for f in invoices if wanted_name and names_ok(f)), key=lambda f: min(abs(abs(v) - abs(wanted_amount)) for v in (f.gross, f.net)))
        near = (same_name[:_NEAR] + [f for f in invoices if matched(f) and f not in same_name[:_NEAR]])[:2 * _NEAR]
    elif not hits and wanted_number:
        near = [f for f in invoices if number_ok(f)][:_NEAR]

    shown = hits[:limit]
    settled = _settlements(db, company_id, shown + near)

    def row(f: _Found) -> dict:
        e = f.entry
        return {
            "ecriture_id": e.id, "fiscal_year_id": e.fiscal_year_id, "sens": f.side, "type": "AVOIR" if f.gross < 0 else "FACTURE",
            "numero": electronic.get(e.id) or e.piece_ref, "ecriture_num": e.ecriture_num, "date": str(e.ecriture_date),
            "tiers": next((l.comp_aux_lib or l.comp_aux_num for l in f.lines if l.comp_aux_lib or l.comp_aux_num), ""), "libelle": e.label,
            "ht": f.net / 100, "tva": f.vat / 100, "ttc": f.gross / 100, "montant_trouve": matched(f), "statut": e.status,
            "reglement": settled[e.id], "pieces": [{"piece_id": d.id, "fichier": d.fichier} for d in by_entry[e.id]],
        }

    def unbooked(d: Piece) -> bool:
        if d.ecriture_id or (d.date and ((start and d.date < start) or (end and d.date > end))):
            return False
        return (
            _named(sans_accent(f"{d.tiers} {d.fichier}").replace("-", " "), wanted_name) and right_number(d.numero, d.fichier)
            and (wanted_amount is None or _matched_amount(_amounts(d.ttc, d.ht, d.tva), wanted_amount) is not None)
        )

    waiting = [d for d in documents if unbooked(d)]
    return {
        "total": len(hits),
        "factures": [row(f) for f in shown],
        "pieces_non_saisies": [
            {"piece_id": d.id, "fichier": d.fichier, "tiers": d.tiers, "numero": d.numero, "date": str(d.date) if d.date else None,
             "ht": d.ht / 100, "tva": d.tva / 100, "ttc": d.ttc / 100} for d in waiting[:limit]
        ],
        "proches": [row(f) for f in near],
    }
