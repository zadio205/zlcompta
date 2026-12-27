"""
Abonnements : une facture par période, avec les mêmes lignes.

Rien ne part tout seul : les périodes commencées et pas encore facturées sont proposées, et l'utilisateur les émet d'un
clic. Une facture numérotée ne se supprime plus, seul un avoir l'annule.
"""
import calendar
import json
from datetime import date, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..database import take_write_lock
from ..models import BillingSubscription, BillingSubscriptionPeriod, CommercialDoc, ThirdParty
from ..schemas import InvoiceLineIn
from .cii import InvalidInvoice
from .crm_billing import _find_party, _issue_slot, issue_invoice
from .invoice_lines import InvoiceLine, read_lines, totals, vat_breakdown


def add_months(day: date, months: int) -> date:
    """Même jour, des mois plus tard ; le dernier du mois s'il n'existe pas (31 janvier, 28 février, 31 mars)."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def period_bounds(sub: BillingSubscription, position: int) -> tuple[date, date]:
    # Toujours compté depuis le début : un abonnement du 31 ne glisse pas au 28 après février
    return add_months(sub.start_date, position * sub.months), add_months(sub.start_date, (position + 1) * sub.months) - timedelta(days=1)


def _next_position(done: set, position: int = 0) -> int:
    """Première période ni facturée ni passée, à partir de celle-ci."""
    while position in done:
        position += 1
    return position


def due_positions(sub: BillingSubscription, periods: List[BillingSubscriptionPeriod], today: date) -> List[int]:
    """Périodes commencées et pas encore facturées, de la plus ancienne à la plus récente."""
    if sub.status != "ACTIF":
        return []
    done = {p.position for p in periods}
    out, position = [], _next_position(done)
    while True:
        start, _end = period_bounds(sub, position)
        if start > today or (sub.end_date and start > sub.end_date):
            return out
        out.append(position)
        position = _next_position(done, position + 1)


def _lines(sub: BillingSubscription) -> List[InvoiceLine]:
    return read_lines(InvoiceLineIn(**l) for l in json.loads(sub.lines_json))


def _find(db: Session, company_id: int, sub_id: int) -> BillingSubscription:
    sub = db.query(BillingSubscription).filter(BillingSubscription.id == sub_id, BillingSubscription.company_id == company_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Abonnement introuvable.")
    return sub


def _periods(db: Session, sub: BillingSubscription) -> List[BillingSubscriptionPeriod]:
    return db.query(BillingSubscriptionPeriod).filter(BillingSubscriptionPeriod.subscription_id == sub.id).order_by(BillingSubscriptionPeriod.position).all()


def list_subscriptions(db: Session, company_id: int, today: Optional[date] = None) -> List[dict]:
    today = today or date.today()
    parties = dict(db.query(ThirdParty.id, ThirdParty.name).filter(ThirdParty.company_id == company_id))
    periods: Dict[int, list] = {}
    for p in db.query(BillingSubscriptionPeriod).filter(BillingSubscriptionPeriod.company_id == company_id).order_by(BillingSubscriptionPeriod.position):
        periods.setdefault(p.subscription_id, []).append(p)
    doc_ids = [p.doc_id for rows in periods.values() for p in rows if p.doc_id]
    numbers = dict(db.query(CommercialDoc.id, CommercialDoc.doc_number).filter(CommercialDoc.company_id == company_id)) if doc_ids else {}

    out = []
    for sub in db.query(BillingSubscription).filter(BillingSubscription.company_id == company_id).order_by(BillingSubscription.label):
        done = periods.get(sub.id, [])
        next_start, _end = period_bounds(sub, _next_position({p.position for p in done}))
        ht, _tva, ttc = totals(vat_breakdown(_lines(sub)))
        out.append({
            "id": sub.id,
            "third_party_id": sub.third_party_id,
            "party_name": parties.get(sub.third_party_id, ""),
            "label": sub.label,
            "months": sub.months,
            "start_date": sub.start_date.isoformat(),
            "end_date": sub.end_date.isoformat() if sub.end_date else None,
            "status": "TERMINE" if sub.end_date and next_start > sub.end_date else sub.status,
            "tva_exemption_reason": sub.tva_exemption_reason,
            "lines": json.loads(sub.lines_json),
            "amount_ht": ht,
            "amount_ttc": ttc,
            "next_date": next_start.isoformat(),
            "due": [dict(zip(("start", "end"), (d.isoformat() for d in period_bounds(sub, n)))) for n in due_positions(sub, done, today)],
            "invoices": [
                {"doc_id": p.doc_id, "doc_number": numbers.get(p.doc_id, ""), "start": period_bounds(sub, p.position)[0].isoformat()} for p in done if p.doc_id
            ],
        })
    return out


def save_subscription(db: Session, company_id: int, data: dict, sub_id: Optional[int] = None) -> dict:
    """Crée ou modifie un abonnement. Un nouveau prix vaut pour les périodes à venir : les factures émises ne changent pas."""
    take_write_lock(db, company_id)
    _find_party(db, company_id, data["third_party_id"])
    lines = [InvoiceLineIn(**l) for l in data.pop("lines")]
    try:
        read = read_lines(lines)
        if any(l.account_num.startswith("4191") for l in read) or totals(vat_breakdown(read))[0] <= 0:
            raise InvalidInvoice("le total hors taxes doit être positif, sur des comptes de vente.")
    except InvalidInvoice as exc:
        raise HTTPException(status_code=400, detail=f"Abonnement non enregistré : {exc}")
    data["label"] = data["label"].strip()
    if not data["label"]:
        raise HTTPException(status_code=400, detail="Donnez un nom à l'abonnement.")
    if data["end_date"] and data["end_date"] < data["start_date"]:
        raise HTTPException(status_code=400, detail="La fin de l'abonnement précède son début.")
    if sub_id is None:
        sub = BillingSubscription(company_id=company_id, status="ACTIF")
        db.add(sub)
    else:
        sub = _find(db, company_id, sub_id)
        if _periods(db, sub) and (sub.start_date, sub.months) != (data["start_date"], data["months"]):
            raise HTTPException(
                status_code=400, detail="Des périodes sont déjà facturées : le début et la fréquence ne changent plus. Mettez fin à cet abonnement et créez-en un autre."
            )
    for name, value in data.items():
        setattr(sub, name, value)
    sub.lines_json = json.dumps([l.model_dump() for l in lines], ensure_ascii=False)
    db.commit()
    return {"id": sub.id}


def set_suspended(db: Session, company_id: int, sub_id: int, suspended: bool, today: Optional[date] = None) -> dict:
    """À la reprise, les périodes commencées pendant la suspension sont passées sans facture ; celles d'avant restent dues."""
    today = today or date.today()
    take_write_lock(db, company_id)
    sub = _find(db, company_id, sub_id)
    if suspended and sub.status == "ACTIF":
        sub.status, sub.suspended_on = "SUSPENDU", today
    elif not suspended and sub.status == "SUSPENDU":
        since, sub.status, sub.suspended_on = sub.suspended_on, "ACTIF", None
        for position in due_positions(sub, _periods(db, sub), today):
            if period_bounds(sub, position)[0] > since:  # celle du jour de la suspension était déjà due
                db.add(BillingSubscriptionPeriod(company_id=company_id, subscription_id=sub.id, position=position, doc_id=None))
    db.commit()
    return {"id": sub.id, "status": sub.status}


def delete_subscription(db: Session, company_id: int, sub_id: int) -> dict:
    take_write_lock(db, company_id)
    sub = _find(db, company_id, sub_id)
    periods = _periods(db, sub)
    if any(p.doc_id for p in periods):
        raise HTTPException(status_code=400, detail="Cet abonnement a déjà des factures : indiquez une date de fin au lieu de le supprimer.")
    for p in periods:
        db.delete(p)
    db.flush()
    db.delete(sub)
    db.commit()
    return {"deleted": True, "id": sub_id}


def _issue_next(db: Session, company_id: int, sub_id: int, today: date) -> Optional[dict]:
    """Émet la plus ancienne période due. Le verrou est pris avant de la chercher : un double clic ne facture pas deux fois."""
    take_write_lock(db, company_id)
    db.expire_all()
    sub = _find(db, company_id, sub_id)
    due = due_positions(sub, _periods(db, sub), today)
    if not due:
        db.rollback()
        return None
    start, end = period_bounds(sub, due[0])
    issue_date, fy = _issue_slot(db, company_id, "FACTURE")
    doc, fx = issue_invoice(
        db, company_id, _find_party(db, company_id, sub.third_party_id), _lines(sub), fiscal_year_id=fy.id, issue_date=issue_date,
        description=f"{sub.label} du {start:%d/%m/%Y} au {end:%d/%m/%Y}", period=(start, end), tva_exemption_reason=sub.tva_exemption_reason,
    )
    db.add(BillingSubscriptionPeriod(company_id=company_id, subscription_id=sub.id, position=due[0], doc_id=doc.id))
    db.commit()
    return {"subscription_id": sub_id, "doc_id": doc.id, "doc_number": doc.doc_number, "amount_ttc": doc.amount_ttc, "facturx_id": fx.id}


def issue_due(db: Session, company_id: int, only: Optional[List[int]] = None) -> dict:
    """Émet toutes les périodes dues. Un abonnement refusé (adresse incomplète…) n'empêche pas les autres."""
    today = date.today()
    subs = db.query(BillingSubscription.id, BillingSubscription.label).filter(BillingSubscription.company_id == company_id).order_by(BillingSubscription.id)
    if only is not None:
        subs = subs.filter(BillingSubscription.id.in_(only))
    invoices, errors = [], []
    for sub_id, label in subs.all():
        try:
            while issued := _issue_next(db, company_id, sub_id, today):
                invoices.append(issued)
        except HTTPException as exc:
            db.rollback()
            errors.append({"subscription_id": sub_id, "label": label, "detail": exc.detail})
    return {"invoices": invoices, "errors": errors}
