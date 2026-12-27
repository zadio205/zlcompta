"""
Honoraires et commissions versés dans une année civile, bénéficiaire par bénéficiaire (art. 240 du CGI).

La DAS2 porte sur ce qui a été payé dans l'année, toutes taxes comprises : chaque facture d'honoraires est donc rapprochée
de ses règlements, par le lettrage d'abord, puis par le montant exact, puis dans l'ordre des dates.
"""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ...models import EntryLine, JournalEntry
from .identity import plain

# Compte → nature de la somme. Le préfixe le plus long l'emporte ; None : hors du champ de la DAS2
ACCOUNTS: Dict[str, Optional[str]] = {
    "622": "H", "6221": "C", "6222": "C", "6224": None, "6225": None, "6228": "AR", "6516": "DA",
}
SUPPLIERS = ("401", "403", "4091")
# Contreparties qui valent versement : banque, caisse, compte courant d'un associé, compte de l'exploitant, débiteurs divers
PAID_THROUGH = ("5", "455", "108", "467", "425")
OPENING = ("AN", "RAN")


@dataclass
class Payee:
    label: str
    account: str = ""
    aux: str = ""
    amounts: Dict[str, float] = field(default_factory=lambda: defaultdict(float))
    unpaid: float = 0.0
    payments: List[dict] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class _Move:
    day: date
    entry_id: int
    piece: str
    label: str
    left: float
    letter: tuple
    shares: Dict[str, float] = field(default_factory=dict)  # part de chaque nature dans un euro de la facture
    paid: bool = False  # passe par la banque ou un compte assimilé : un versement, ou son remboursement
    opening: bool = False


def nature(account: str) -> Optional[str]:
    prefix = max((p for p in ACCOUNTS if account.startswith(p)), key=len, default=None)
    return ACCOUNTS[prefix] if prefix else None


def eur(amount: float) -> str:
    return f"{amount:,.2f} €".replace(",", " ").replace(".", ",")


def label_key(label: str) -> str:
    """Repère tiré d'un libellé, sans les numéros de pièce ni les dates : « Honoraires Me Roux 03/2026 » se regroupe."""
    words = [w for w in re.split(r"[^A-Z0-9&']+", plain(label)) if w and not any(c.isdigit() for c in w)]
    return " ".join(words)[:100] or "SANS LIBELLE"


def _gross_by_nature(lines) -> Dict[str, float]:
    """Montant TTC de chaque nature d'une facture : sa base, plus sa TVA (nulle si elle est autoliquidée)."""
    bases: Dict[str, float] = defaultdict(float)
    total = by_rate = 0.0
    rated: Dict[str, float] = defaultdict(float)
    for l in lines:
        if l.account_num[0] not in "2367":
            continue
        net = l.debit - l.credit
        total += net
        vat = net * (l.tva_rate or 0.0) / 100
        by_rate += vat
        if kind := nature(l.account_num):
            bases[kind] += net
            rated[kind] += vat
    vat = sum(l.debit - l.credit for l in lines if l.account_num.startswith("445"))
    if not total:
        return {}
    exact = abs(by_rate - vat) < 0.05  # sinon les taux ne sont pas saisis : la TVA est répartie selon les bases
    return {k: base + (rated[k] if exact else vat * base / total) for k, base in bases.items() if abs(base) >= 0.005}


def _supplier_key(line) -> str:
    aux = (line.comp_aux_num or "").strip().upper()
    if aux:
        return f"AUX:{aux}"
    own = line.account_num[:3] in ("401", "403") and line.account_num[3:].strip("0")
    return f"CPT:{line.account_num}" if own else ""


def _settle(payee: Payee, invoice: _Move, payment: Optional[_Move], amount: float, year: int) -> None:
    """Impute un règlement sur une facture, et retient ce qui a été versé dans l'année."""
    invoice.left = round(invoice.left - amount, 2)
    day = invoice.day
    if payment is not None:
        payment.left = round(payment.left - amount, 2)
        if not payment.paid:  # avoir, extourne ou compensation : la facture est réduite, rien n'est versé
            if invoice.paid and invoice.day.year == year:  # avoir remboursé par le fournisseur
                for kind, share in payment.shares.items():
                    payee.amounts[kind] -= amount * share
            return
        day = payment.day
    if day.year != year:
        return
    if invoice.opening:
        payee.warnings.append(f"{eur(amount)} réglés sur le solde d'ouverture : la nature de ces factures n'est pas dans le dossier.")
        return
    for kind, share in invoice.shares.items():
        payee.amounts[kind] += amount * share
    if invoice.shares:
        payee.payments.append({
            "date": day.isoformat(), "entry_id": invoice.entry_id, "piece_ref": invoice.piece, "label": invoice.label,
            "amount": round(amount * sum(invoice.shares.values()), 2),
        })


def _cancel_returned(bills: List[_Move], settlements: List[_Move]) -> None:
    """Règlement rejeté ou contre-passé : l'encaissement du même montant l'annule, sauf s'il rembourse un avoir."""
    for back in (b for b in bills if b.paid and not b.shares):
        if any(not p.paid and abs(p.left - back.left) < 0.005 for p in settlements):
            continue
        sent = next((p for p in settlements if p.paid and p.day <= back.day and abs(p.left - back.left) < 0.005), None)
        if sent:
            sent.left = back.left = 0.0


def _match(payee: Payee, invoices: List[_Move], payments: List[_Move], year: int, *, by_date: bool) -> None:
    groups = defaultdict(lambda: ([], []))
    for side, moves in enumerate((invoices, payments)):
        for m in moves:
            if m.letter:
                groups[m.letter][side].append(m)

    def in_order(bills, settlements):
        for p in settlements:
            for i in bills:
                amount = min(p.left, i.left)
                if amount > 0.004:
                    _settle(payee, i, p, amount, year)

    for bills, settlements in groups.values():
        in_order(bills, settlements)
    for p in payments:
        same = next((i for i in invoices if p.left > 0.004 and abs(i.left - p.left) < 0.005), None)
        if same:
            _settle(payee, same, p, p.left, year)
    if by_date:
        in_order(invoices, payments)


def _load(db: Session, company_id: int, year: int):
    """Écritures d'honoraires, et tout ce qui touche les fournisseurs concernés, jusqu'à la fin de l'année."""
    columns = (
        EntryLine.entry_id, EntryLine.account_num, EntryLine.account_label, EntryLine.comp_aux_num, EntryLine.comp_aux_lib, EntryLine.debit,
        EntryLine.credit, EntryLine.tva_rate, EntryLine.ecriture_let, JournalEntry.ecriture_date, JournalEntry.fiscal_year_id,
        JournalEntry.journal_code, JournalEntry.piece_ref, JournalEntry.label,
    )
    in_scope = (JournalEntry.company_id == company_id, JournalEntry.ecriture_date <= date(year, 12, 31))

    def entries(condition):
        ids = select(EntryLine.entry_id).join(JournalEntry, JournalEntry.id == EntryLine.entry_id).where(*in_scope, condition)
        rows = db.execute(select(*columns).join(JournalEntry, JournalEntry.id == EntryLine.entry_id).where(*in_scope, EntryLine.entry_id.in_(ids)).order_by(JournalEntry.ecriture_date, EntryLine.id))
        grouped = defaultdict(list)
        for row in rows:
            grouped[row.entry_id].append(row)
        return grouped

    def starts(prefixes):
        return or_(*(EntryLine.account_num.like(f"{p}%") for p in prefixes))

    found = entries(starts(p for p in ACCOUNTS if len(p) == 3 or not p.startswith("622")))
    suppliers = {l for lines in found.values() for l in lines if l.account_num.startswith(SUPPLIERS)}
    auxiliaries = sorted({l.comp_aux_num for l in suppliers if l.comp_aux_num})
    accounts = sorted({l.account_num for l in suppliers if not l.comp_aux_num})
    wanted = []
    if auxiliaries:
        wanted.append(starts(SUPPLIERS) & EntryLine.comp_aux_num.in_(auxiliaries))
    if accounts:
        wanted.append(EntryLine.account_num.in_(accounts) & (EntryLine.comp_aux_num.is_(None) | (EntryLine.comp_aux_num == "")))
    for condition in wanted:
        found.update(entries(condition))
    return found


def compute_fees(db: Session, company_id: int, year: int) -> Dict[str, Payee]:
    found = _load(db, company_id, year)
    first_year = db.scalar(
        select(JournalEntry.fiscal_year_id).where(JournalEntry.company_id == company_id).order_by(JournalEntry.ecriture_date).limit(1)
    )
    payees: Dict[str, Payee] = {}
    invoices: Dict[str, List[_Move]] = defaultdict(list)
    payments: Dict[str, List[_Move]] = defaultdict(list)

    for entry_id, lines in sorted(found.items(), key=lambda item: (item[1][0].ecriture_date, item[0])):
        first = lines[0]
        opening = (first.journal_code or "").upper() in OPENING
        if opening and first.fiscal_year_id != first_year:
            continue  # le détail est déjà dans l'exercice précédent
        gross = _gross_by_nature(lines)
        by_supplier = defaultdict(list)
        for l in lines:
            if l.account_num.startswith(SUPPLIERS):
                by_supplier[_supplier_key(l)].append(l)
        nets = {key: round(sum(l.credit - l.debit for l in group), 2) for key, group in by_supplier.items()}
        billed = sum(net for net in nets.values() if net > 0)
        bank = 0.0 if opening else sum(l.credit - l.debit for l in lines if l.account_num.startswith(PAID_THROUGH))

        # Part réglée dans l'écriture même : achat au comptant, avec ou sans passage par le compte fournisseur
        total = sum(gross.values())
        if total * bank > 0:
            on_spot = abs(bank) / (abs(bank) + billed)
            named = next((l for group in by_supplier.values() for l in group), None) or next((l for l in lines if (l.comp_aux_num or "").strip()), first)
            aux = (named.comp_aux_num or "").strip()
            key = (_supplier_key(named) if by_supplier else f"AUX:{aux.upper()}" if aux else "") or f"LIB:{label_key(first.label)}"
            payee = payees.setdefault(key, Payee(named.comp_aux_lib or aux or first.label, named.account_num if by_supplier else "", aux))
            if first.ecriture_date.year == year:
                for kind, amount in gross.items():
                    payee.amounts[kind] += amount * on_spot
                payee.payments.append({
                    "date": first.ecriture_date.isoformat(), "entry_id": entry_id, "piece_ref": first.piece_ref, "label": first.label,
                    "amount": round(total * on_spot, 2),
                })
            billed += max(bank, 0.0)

        for key, net in nets.items():
            if abs(net) < 0.005:
                continue  # effet accepté, acompte imputé : rien ne change pour le fournisseur
            named = by_supplier[key][0]
            letter = next((l.ecriture_let for l in by_supplier[key] if l.ecriture_let), "")
            # Un code repris d'un FEC ne vaut que dans son exercice, ceux de ZLCompta sont uniques
            unique = letter[:1] == "L" and letter[1:].isdigit()
            move = _Move(
                first.ecriture_date, entry_id, first.piece_ref, first.label, abs(net), (letter if unique else (first.fiscal_year_id, letter)) if letter else (),
                paid=bank * net < 0, opening=opening,
            )
            if net > 0:
                move.shares = {k: v / billed for k, v in gross.items() if v > 0 and not move.paid}
                invoices[key].append(move)
            else:
                move.shares = {k: v / net for k, v in gross.items() if v < 0}
                payments[key].append(move)
            if key and key not in payees:
                payees[key] = Payee(named.comp_aux_lib or named.account_label or key[4:], named.account_num, named.comp_aux_num or "")

    for key in {*invoices, *payments}:
        bills, settlements = invoices[key], payments[key]
        _cancel_returned(bills, settlements)
        if key:
            payee = payees[key]
            _match(payee, bills, settlements, year, by_date=True)
            advance = sum(p.left for p in settlements if p.paid and p.day.year == year)
            if advance > 0.004:
                payee.warnings.append(f"{eur(advance)} versés sans facture en face : à ajouter s'il s'agit d'honoraires.")
            payee.unpaid = round(sum(i.left * sum(i.shares.values()) for i in bills), 2)
            continue
        # Compte collectif sans tiers : le bénéficiaire se lit dans le libellé de la facture, son règlement peut rester introuvable
        named_bills = defaultdict(list)
        for bill in bills:
            if bill.shares:
                named_bills[f"LIB:{label_key(bill.label)}"].append(bill)
        owners = {id(b): payees.setdefault(k, Payee(group[0].label, "401")) for k, group in named_bills.items() for b in group}
        scratch = Payee("")
        for bill in bills:
            before = bill.left
            linked = [p for p in settlements if p.letter and p.letter == bill.letter] or [p for p in settlements if abs(p.left - before) < 0.005]
            owner = owners.get(id(bill), scratch)
            for p in linked:
                if min(p.left, bill.left) > 0.004:
                    _settle(owner, bill, p, min(p.left, bill.left), year)
            if owner is not scratch and bill.left > 0.004 and bill.day.year == year:
                owner.warnings.append(f"Pièce {bill.piece} : règlement introuvable, la date de la facture est retenue.")
                _settle(owner, bill, None, bill.left, year)

    kept = {}
    for key, payee in payees.items():
        payee.amounts = {k: round(v, 2) for k, v in payee.amounts.items() if abs(v) >= 0.005}
        payee.payments.sort(key=lambda p: p["date"])
        payee.warnings = list(dict.fromkeys(payee.warnings))
        if payee.amounts or payee.unpaid > 0:
            kept[key] = payee
    return kept
