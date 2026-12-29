"""
Virements fournisseurs : factures à payer, fichier SEPA à déposer à la banque, suivi des virements.

ZLCompta prépare le fichier et n'envoie aucun paiement. Aucune écriture n'est passée : le règlement se comptabilise avec le
relevé bancaire. Une facture mise dans un fichier n'est plus proposée, sauf si son virement est annulé.
"""
from __future__ import annotations

import secrets
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..actor import current_actor_name
from ..database import take_write_lock
from ..models import (
    BankConnection, BankTransaction, Company, EntryLine, FacturXInvoice, FiscalYear, JournalEntry, PaymentBatch, PaymentOrder,
    PurchaseInvoice, ThirdParty,
)
from .missions.commun import centimes, euros, jour
from .paf import append_audit_block
from .sepa import (
    FORMATS, MAX_CENTS, Address, Transfer, bic_error, build_credit_transfer, compact, country_code, iban_error, is_bank_day,
    next_bank_day, sepa_text,
)

_OPENING_JOURNALS = ("AN", "RAN", "ANO")
_METHODS = {"PRELEVEMENT": "par prélèvement", "CB": "par carte", "CHEQUE": "par chèque", "LCR": "par LCR"}
MAX_ORDERS = 1000

Key = Tuple[int, str, str]  # écriture, compte, code du fournisseur


def get_company(db: Session, company_id: int) -> Company:
    company = db.query(Company).filter(Company.id == company_id).first()
    if company is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    return company


def _code_of(account_num: str, aux: Optional[str]) -> str:
    """Code du fournisseur : l'auxiliaire, sinon le compte s'il est individuel (401DUPONT, 4010012), sinon rien."""
    return ((aux or "").strip() or (account_num if account_num[3:].strip("0") else "")).upper()


def _supplier_lines(db: Session, company_id: int):
    return (
        db.query(EntryLine, JournalEntry, FiscalYear)
        .select_from(EntryLine)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .join(FiscalYear, JournalEntry.fiscal_year_id == FiscalYear.id)
        .filter(
            JournalEntry.company_id == company_id,
            or_(EntryLine.account_num.startswith("401"), EntryLine.account_num.startswith("404")),
            or_(EntryLine.ecriture_let == "", EntryLine.ecriture_let.is_(None)),
        )
        .order_by(JournalEntry.ecriture_date, EntryLine.id)
    )


def _open_lines(db: Session, company_id: int) -> Tuple[list, Dict[Tuple[str, str], list]]:
    """
    Lignes fournisseurs non lettrées des exercices ouverts, et références des factures que résument les à-nouveaux.

    Les à-nouveaux reprennent les soldes : les exercices qui les précèdent ne sont plus lus, sinon une dette compterait deux fois.
    """
    rows = _supplier_lines(db, company_id).all()
    first_day = max((fy.start_date for _l, e, fy in rows if e.journal_code.upper() in _OPENING_JOURNALS), default=date.min)
    kept, former = [], defaultdict(list)
    for line, entry, fy in rows:
        if fy.start_date >= first_day and not fy.is_closed:
            kept.append((line, entry))
        elif line.credit > 0 and entry.journal_code.upper() not in _OPENING_JOURNALS:
            former[(line.account_num, _code_of(line.account_num, line.comp_aux_num))].append((fy.start_date, entry.piece_ref, centimes(line.credit)))
    return kept, former


def _references_behind(former: list, cents: int) -> List[str]:
    """Factures que résume un à-nouveau : celles du dernier exercice repris, si leur total fait bien le solde."""
    latest = max((start for start, _ref, _c in former), default=None)
    invoices = [(ref, c) for start, ref, c in former if start == latest]
    return [ref for ref, _c in invoices] if sum(c for _ref, c in invoices) == cents else []


def _active_orders(db: Session, company_id: int) -> List[PaymentOrder]:
    return db.query(PaymentOrder).filter(PaymentOrder.company_id == company_id, PaymentOrder.cancelled_at.is_(None)).order_by(PaymentOrder.id).all()


def _moved_orders(db: Session, orders: List[PaymentOrder]) -> Dict[int, List[PaymentOrder]]:
    """Virements dont l'écriture existe encore, mais plus sur ce compte ou ce fournisseur : elle a été corrigée depuis."""
    ids = {o.linked_entry_id for o in orders if o.linked_entry_id is not None}
    keys = {
        (entry_id, account, _code_of(account, aux))
        for entry_id, account, aux in db.query(EntryLine.entry_id, EntryLine.account_num, EntryLine.comp_aux_num).filter(EntryLine.entry_id.in_(ids))
    }
    moved = defaultdict(list)
    for o in orders:
        if o.linked_entry_id is not None and (o.linked_entry_id, o.account_num, o.supplier_code) not in keys:
            moved[o.linked_entry_id].append(o)
    return moved


def _suppliers(db: Session, company_id: int) -> Dict[str, ThirdParty]:
    rows = db.query(ThirdParty).filter(ThirdParty.company_id == company_id, ThirdParty.party_type == "FOURNISSEUR")
    return {(p.code_aux or "").strip().upper(): p for p in rows}


def debit_accounts(db: Session, company: Company) -> Tuple[List[dict], List[str]]:
    """Comptes que le dossier peut débiter (écran Banque, puis fiche client), et ceux dont l'IBAN est inutilisable."""
    found: Dict[str, dict] = {}
    unusable: List[str] = []
    candidates = [
        (c.iban, c.bic, c.bank_name) for c in db.query(BankConnection).filter(BankConnection.company_id == company.id).order_by(BankConnection.id)
    ] + [(company.iban, company.bic, "Compte de la fiche client")]
    for iban, bic, label in candidates:
        iban, bic = compact(iban), compact(bic)
        if iban_error(iban):
            if iban:
                unusable.append(f"{label} : {iban_error(iban)}")
        else:
            row = found.setdefault(iban, {"iban": iban, "bic": "", "label": label})
            row["bic"] = row["bic"] or ("" if bic_error(bic) else bic)
    return list(found.values()), unusable


def list_payables(db: Session, company: Company) -> List[dict]:
    lines, former = _open_lines(db, company.id)
    suppliers, orders = _suppliers(db, company.id), _active_orders(db, company.id)
    own_ibans = {a["iban"] for a in debit_accounts(db, company)[0]}
    due_dates = dict(
        db.query(FacturXInvoice.linked_entry_id, FacturXInvoice.due_date).filter(
            FacturXInvoice.company_id == company.id, FacturXInvoice.linked_entry_id.is_not(None))
    )
    purchases = {p.linked_entry_id: p for p in db.query(PurchaseInvoice).filter(PurchaseInvoice.company_id == company.id, PurchaseInvoice.linked_entry_id.is_not(None))}
    due_dates.update({entry_id: p.due_date for entry_id, p in purchases.items()})
    pending = Counter(
        -cents for (cents,) in db.query(BankTransaction.amount_cents).filter(
            BankTransaction.company_id == company.id, BankTransaction.reconciled.is_(False), BankTransaction.amount_cents < 0)
    )
    iban_owners = defaultdict(set)
    for code, p in suppliers.items():
        if p.iban:
            iban_owners[compact(p.iban)].add(code)

    ordered: Dict[Key, int] = defaultdict(int)
    last_iban: Dict[str, str] = {}
    for o in orders:
        last_iban[o.supplier_code] = o.iban
        if o.linked_entry_id is not None:
            ordered[(o.linked_entry_id, o.account_num, o.supplier_code)] += o.amount_cents
    # Virements dont la facture n'est plus lue ici : écriture supprimée, ou reprise dans les à-nouveaux après clôture
    unsettled = {
        (l.entry_id, l.account_num, _code_of(l.account_num, l.comp_aux_num)) for l, _e, _fy in _supplier_lines(db, company.id)
    }
    read = {(l.entry_id, l.account_num, _code_of(l.account_num, l.comp_aux_num)) for l, _e in lines}
    lost: Dict[str, List[PaymentOrder]] = defaultdict(list)
    for o in orders:
        key = (o.linked_entry_id, o.account_num, o.supplier_code)
        if o.linked_entry_id is None or (key in unsettled and key not in read):
            lost[o.supplier_code].append(o)

    moved = _moved_orders(db, orders)

    credits: Dict[Key, dict] = {}
    balance: Dict[Tuple[str, str], int] = defaultdict(int)
    debits: Dict[Tuple[str, str], int] = defaultdict(int)
    for line, entry in lines:
        code = _code_of(line.account_num, line.comp_aux_num)
        cents = centimes(line.credit) - centimes(line.debit)
        balance[(line.account_num, code)] += cents
        if cents < 0:
            debits[(line.account_num, code)] -= cents
        elif cents > 0:
            row = credits.setdefault((entry.id, line.account_num, code), {"entry": entry, "line": line, "cents": 0, "currency": ""})
            row["cents"] += cents
            if (line.idevise or "EUR").upper() != "EUR":
                row["currency"] = line.idevise
    same = Counter((k[2], r["entry"].piece_ref, r["cents"]) for k, r in credits.items())

    result = []
    for key, row in credits.items():
        entry, line, (_, account, code) = row["entry"], row["line"], key
        party = suppliers.get(code) if code else None
        opening = entry.journal_code.upper() in _OPENING_JOURNALS
        invoice_day = entry.piece_date or entry.ecriture_date
        delay = 30 if party is None or party.payment_terms_days is None else party.payment_terms_days
        due = invoice_day if opening else due_dates.get(entry.id) or invoice_day + timedelta(days=delay)
        name = (party.name if party else "") or (line.comp_aux_lib or "").strip() or line.account_label
        iban = compact(party.iban) if party else ""
        bic = compact(party.bic) if party else ""
        in_transfer = ordered[key]
        remaining = max(0, row["cents"] - in_transfer)
        fault = iban_error(iban)

        blocked = ""
        if not code:
            blocked = "Facture sans fournisseur : précisez le tiers dans l'écriture"
        elif not remaining:
            blocked = "Déjà dans un fichier de virements"
        elif party and party.status == "BLOQUE":
            blocked = "Fournisseur bloqué dans sa fiche"
        elif balance[(account, code)] <= 0:
            blocked = "Compte du fournisseur soldé ou débiteur : lettrez-le d'abord"
        elif fault:
            blocked = fault
        elif bic_error(bic):
            blocked = bic_error(bic)
        elif iban in own_ibans:
            blocked = "L'IBAN du fournisseur est celui du dossier"
        elif not sepa_text(name, 70):
            blocked = "Nom du fournisseur illisible par les banques"

        refs = _references_behind(former.get((account, code), []), row["cents"]) if opening else []
        subject = (f"Solde {' '.join(refs)}" if refs else f"Solde au {entry.ecriture_date:%d.%m.%Y}") if opening else entry.piece_ref
        warnings = []
        if debits[(account, code)]:
            warnings.append(f"{euros(debits[(account, code)])} au débit non lettrés chez ce fournisseur : règlement ou avoir à déduire ?")
        noted = purchases.get(entry.id)
        if noted is not None and noted.paid_on:
            warnings.append(f"Notée payée le {noted.paid_on:%d/%m/%Y} dans les factures d'achat : ne la payez pas deux fois")
        if pending[row["cents"]] or pending[remaining]:
            warnings.append("Un débit du même montant attend d'être rapproché dans Banque : facture peut-être déjà payée")
        if opening:
            warnings.append("Solde repris de l'exercice précédent" + (f" ({', '.join(refs)})" if refs else "") + " : vérifiez ce qui reste dû")
        if party and party.payment_method in _METHODS:
            warnings.append(f"Fournisseur habituellement réglé {_METHODS[party.payment_method]}")
        if row["currency"]:
            warnings.append(f"Facture en {row['currency']} : un virement SEPA part en euros")
        if same[(code, entry.piece_ref, row["cents"])] > 1:
            warnings.append("Deux factures de ce fournisseur portent la même référence et le même montant")
        if iban and len(iban_owners[iban]) > 1:
            warnings.append("Le même IBAN figure sur la fiche d'un autre fournisseur")
        previous = [o for o in lost[code] if opening or o.piece_ref == entry.piece_ref or o.amount_cents == row["cents"]]
        if previous:
            warnings.append(f"Déjà {euros(sum(o.amount_cents for o in previous))} en virement pour ce fournisseur, sur une écriture supprimée ou clôturée")
        if moved[entry.id]:
            names = ", ".join(sorted({o.supplier_name for o in moved[entry.id]}))
            warnings.append(f"Déjà {euros(sum(o.amount_cents for o in moved[entry.id]))} en virement à {names}, avant correction de l'écriture : annulez-le s'il n'est pas parti")

        result.append({
            "entry_id": entry.id, "account_num": account, "supplier_code": code, "supplier_name": name, "has_card": party is not None,
            "iban": iban, "bic": bic, "iban_missing": bool(code and (fault or bic_error(bic))),
            "iban_check": "" if fault else "" if last_iban.get(code) == iban else "CHANGE" if code in last_iban else "NOUVEAU",
            "piece_ref": entry.piece_ref, "label": line.line_label, "invoice_date": invoice_day, "due_date": due,
            "amount": row["cents"] / 100, "in_transfer": in_transfer / 100, "remaining": remaining / 100,
            "remittance": sepa_text(subject, 140) or f"Facture du {invoice_day:%d.%m.%Y}",
            "blocked": blocked, "warnings": warnings,
        })
    result.sort(key=lambda r: (r["due_date"], r["supplier_name"], r["entry_id"]))
    return result


def list_batches(db: Session, company_id: int) -> List[dict]:
    open_keys = {
        (l.entry_id, l.account_num, _code_of(l.account_num, l.comp_aux_num)) for l, _e, _fy in _supplier_lines(db, company_id) if l.credit > l.debit
    }
    by_batch = defaultdict(list)
    orders = db.query(PaymentOrder).filter(PaymentOrder.company_id == company_id).order_by(PaymentOrder.id).all()
    moved = {o.id for rows in _moved_orders(db, orders).values() for o in rows}
    for o in orders:
        if o.cancelled_at:
            state = "ANNULE"
        elif o.linked_entry_id is None or o.id in moved:
            state = "SANS_ECRITURE"
        else:
            state = "EN_COURS" if (o.linked_entry_id, o.account_num, o.supplier_code) in open_keys else "REGLE"
        by_batch[o.batch_id].append({
            "id": o.id, "supplier_name": o.supplier_name, "piece_ref": o.piece_ref, "iban": o.iban, "amount": o.amount_cents / 100, "state": state,
        })
    return [
        {
            "id": b.id, "message_id": b.message_id, "file_format": b.file_format, "execution_date": b.execution_date, "debtor_iban": b.debtor_iban,
            "created_at": b.created_at, "created_by": b.created_by, "orders": by_batch[b.id],
            "total": round(sum(o["amount"] for o in by_batch[b.id]), 2),
            "cancelled": all(o["state"] == "ANNULE" for o in by_batch[b.id]),
        }
        for b in db.query(PaymentBatch).filter(PaymentBatch.company_id == company_id).order_by(PaymentBatch.id.desc())
    ]


def overview(db: Session, company_id: int) -> dict:
    company = get_company(db, company_id)
    accounts, unusable = debit_accounts(db, company)
    return {
        "accounts": accounts,
        "unusable_accounts": unusable,
        "execution_date": next_bank_day(date.today() + timedelta(days=1)),
        "payables": list_payables(db, company),
        "batches": list_batches(db, company_id),
    }


def save_supplier_iban(db: Session, company_id: int, code: str, name: str, iban: str, bic: str) -> None:
    """Coordonnées bancaires d'un fournisseur ; crée sa fiche s'il n'en a pas. L'ancien et le nouvel IBAN vont dans la piste d'audit."""
    take_write_lock(db, company_id)
    code, iban, bic = code.strip().upper(), compact(iban), compact(bic)
    fault = iban_error(iban) or bic_error(bic)
    if fault:
        raise HTTPException(status_code=400, detail=f"{fault}.")
    party = _suppliers(db, company_id).get(code)
    if party is None:
        if not code or not name.strip():
            raise HTTPException(status_code=400, detail="Indiquez le code et le nom du fournisseur.")
        party = ThirdParty(company_id=company_id, party_type="FOURNISSEUR", code_aux=code, name=name.strip())
        db.add(party)
    former = compact(party.iban)
    party.iban, party.bic = iban, bic
    if former != iban:
        append_audit_block(db, company_id, "IBAN_FOURNISSEUR", code, {"ancien": former, "nouveau": iban})
    db.commit()


def create_batch(
    db: Session, company_id: int, *, debtor_iban: str, execution_date: date, file_format: str, items: List[dict], confirmed: bool,
) -> dict:
    # Verrou avant lecture : deux personnes ne mettent pas la même facture dans deux fichiers
    take_write_lock(db, company_id)
    company = get_company(db, company_id)
    if file_format not in FORMATS:
        raise HTTPException(status_code=400, detail="Format de fichier inconnu.")
    if not items:
        raise HTTPException(status_code=400, detail="Sélectionnez au moins une facture à payer.")
    if len(items) > MAX_ORDERS:
        raise HTTPException(status_code=400, detail=f"Un fichier contient au plus {MAX_ORDERS} virements : faites-en plusieurs.")
    if execution_date < date.today():
        raise HTTPException(status_code=400, detail="La date d'exécution est passée.")
    if execution_date > date.today() + timedelta(days=365):
        raise HTTPException(status_code=400, detail="La date d'exécution est à plus d'un an.")
    if not is_bank_day(execution_date):
        raise HTTPException(status_code=400, detail=f"Les banques n'exécutent pas de virement ce jour-là. Prochain jour ouvré : {jour(next_bank_day(execution_date))}.")
    account = next((a for a in debit_accounts(db, company)[0] if a["iban"] == compact(debtor_iban)), None)
    if account is None:
        raise HTTPException(status_code=400, detail="Choisissez un compte à débiter du dossier.")
    debtor_name = sepa_text(company.name, 70)
    if not debtor_name:
        raise HTTPException(status_code=400, detail="Le nom du dossier est illisible par les banques.")

    payables = {(p["entry_id"], p["account_num"], p["supplier_code"]): p for p in list_payables(db, company)}
    chosen, seen, to_confirm = [], set(), []
    for item in items:
        key = (item["entry_id"], item["account_num"], item["supplier_code"])
        payable = payables.get(key)
        if payable is None or key in seen:
            raise HTTPException(status_code=409, detail="Une facture sélectionnée n'est plus à payer : actualisez la liste.")
        seen.add(key)
        ref = f"{payable['supplier_name']}, {payable['piece_ref']}"
        if payable["blocked"]:
            raise HTTPException(status_code=409, detail=f"{ref} : {payable['blocked']}.")
        cents = centimes(item["amount"])
        if not 0 < cents <= min(centimes(payable["remaining"]), MAX_CENTS):
            raise HTTPException(status_code=400, detail=f"{ref} : le montant doit aller de 0,01 € à {euros(centimes(payable['remaining']))}.")
        if payable["iban"] != compact(item["iban"]):
            raise HTTPException(status_code=409, detail=f"{ref} : l'IBAN a changé depuis l'affichage de la liste. Actualisez-la.")
        if payable["warnings"] or payable["iban_check"]:
            to_confirm.append(ref)
        chosen.append((payable, cents))
    if to_confirm and not confirmed:
        raise HTTPException(status_code=409, detail=f"Points à vérifier avant de payer : {' ; '.join(to_confirm[:5])}.")

    now = datetime.now()
    message_id = f"ZL{now:%y%m%d%H%M%S}{secrets.token_hex(4).upper()}"
    suppliers = _suppliers(db, company_id)
    transfers = []
    for n, (p, cents) in enumerate(chosen, start=1):
        party = suppliers[p["supplier_code"]]
        transfers.append(Transfer(
            end_to_end_id=f"{message_id}-{n}", name=sepa_text(p["supplier_name"], 70), iban=p["iban"], bic=p["bic"], amount_cents=cents,
            remittance=p["remittance"], address=_address(party.address, party.postal_code, party.city, country_code(party.country)),
        ))
    # Un dossier peut être à Monaco ; les départements d'outre-mer s'écrivent FR, comme leurs IBAN
    country = "MC" if (company.postal_code or "").startswith("980") else "FR"
    xml = build_credit_transfer(
        file_format, message_id, now, execution_date, debtor_name, account["iban"], account["bic"],
        _address(company.address, company.postal_code, company.city, country), transfers,
    )
    batch = PaymentBatch(
        company_id=company_id, message_id=message_id, file_format=file_format, execution_date=execution_date, debtor_name=debtor_name,
        debtor_iban=account["iban"], debtor_bic=account["bic"], xml_payload=xml, created_by=current_actor_name(),
    )
    db.add(batch)
    db.flush()
    for (p, cents), t in zip(chosen, transfers):
        db.add(PaymentOrder(
            company_id=company_id, batch_id=batch.id, linked_entry_id=p["entry_id"], account_num=p["account_num"], supplier_code=p["supplier_code"],
            supplier_name=p["supplier_name"], piece_ref=p["piece_ref"], iban=t.iban, bic=t.bic, amount_cents=cents,
            end_to_end_id=t.end_to_end_id, remittance=t.remittance,
        ))
    total = sum(t.amount_cents for t in transfers)
    append_audit_block(db, company_id, "VIREMENTS_SEPA", message_id, {
        "nombre": len(transfers), "total_centimes": total, "compte": account["iban"], "execution": execution_date.isoformat(),
        "points_verifies": to_confirm,
    })
    db.commit()
    return {"id": batch.id, "message_id": message_id, "count": len(transfers), "total": total / 100}


def _address(street: str, postal_code: str, city: str, country: str) -> Address:
    street, postal_code = (street or "").strip(), (postal_code or "").strip()
    # L'annuaire INSEE donne l'adresse entière sur une ligne : elle ne va pas dans la balise de la rue
    return Address("" if postal_code and postal_code in street else street, postal_code, (city or "").strip(), country)


def get_batch(db: Session, company_id: int, batch_id: int) -> PaymentBatch:
    batch = db.query(PaymentBatch).filter(PaymentBatch.id == batch_id, PaymentBatch.company_id == company_id).first()
    if batch is None:
        raise HTTPException(status_code=404, detail="Fichier de virements introuvable.")
    return batch


def batch_file(db: Session, company_id: int, batch_id: int) -> PaymentBatch:
    batch = get_batch(db, company_id, batch_id)
    cancelled = db.query(func.count(PaymentOrder.id)).filter(PaymentOrder.batch_id == batch.id, PaymentOrder.cancelled_at.is_not(None)).scalar()
    if cancelled:
        raise HTTPException(status_code=409, detail="Un virement de ce fichier est annulé : le déposer maintenant le paierait quand même.")
    return batch


def cancel(db: Session, company_id: int, batch_id: int, order_id: Optional[int] = None) -> None:
    """Annule un virement, ou tous ceux du fichier : non déposé, ou refusé par la banque. Les factures redeviennent à payer."""
    take_write_lock(db, company_id)
    batch = get_batch(db, company_id, batch_id)
    q = db.query(PaymentOrder).filter(PaymentOrder.batch_id == batch.id, PaymentOrder.cancelled_at.is_(None))
    if order_id is not None:
        q = q.filter(PaymentOrder.id == order_id)
    orders = q.all()
    if not orders:
        raise HTTPException(status_code=409, detail="Ce virement est déjà annulé.")
    for o in orders:
        o.cancelled_at = datetime.utcnow()
    append_audit_block(db, company_id, "VIREMENTS_SEPA_ANNULES", batch.message_id, {"virements": [o.end_to_end_id for o in orders]})
    db.commit()
