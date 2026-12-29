"""Suivi commercial d'une TPE ou PME : impayés et relances, fiche client complète, agenda et tableau de bord."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Dict, List

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..actor import current_actor_name
from ..database import take_write_lock
from ..models import CommercialDoc, Company, CrmActivity, CrmProspect, CrmReclamation, CrmTask, ThirdParty
from . import achats, cabinet_sending, e_invoicing
from .crm_billing import _credit_marker
from .crm_entreprise import client_out, deal_board, find_client, list_contacts
from .pdf_engine import _printed_number

_REMINDER = "Relance de la facture "
_CLOSED_CLAIM = ("resolue", "close")


def _day(value: date) -> str:
    return f"{value:%d/%m/%Y}"


# --- Impayés ---
def unpaid(db: Session, company_id: int, client_id: int | None = None) -> List[CommercialDoc]:
    """Factures ni réglées ni annulées par un avoir, de la plus ancienne échéance à la plus récente."""
    docs = db.query(CommercialDoc).filter(CommercialDoc.company_id == company_id)
    if client_id is not None:
        docs = docs.filter(CommercialDoc.third_party_id == client_id)
    credits = [d.description or "" for d in docs.filter(CommercialDoc.doc_type == "AVOIR")]
    invoices = docs.filter(CommercialDoc.doc_type == "FACTURE", CommercialDoc.status != "PAYE").order_by(CommercialDoc.due_date, CommercialDoc.id)
    return [i for i in invoices if not any(c.startswith(_credit_marker(i)) for c in credits)]


def _sum(values) -> float:
    return round(sum(values), 2)


def _late(docs: List[CommercialDoc]) -> List[CommercialDoc]:
    return [d for d in docs if d.due_date < date.today()]


# --- Relances ---
def _reminder_text(company: Company, client: ThirdParty, invoice: CommercialDoc, level: int) -> tuple[str, str]:
    amount = f"{_printed_number(invoice.amount_ttc)}\u00a0€"
    facts = f"notre facture {invoice.doc_number} du {_day(invoice.issue_date)}, d'un montant de {amount} TTC, était à régler le {_day(invoice.due_date)}"
    # L'indemnité de 40 € n'est due que par un professionnel (art. D441-5 du code de commerce)
    fee = " et l'indemnité forfaitaire de 40\u00a0€ pour frais de recouvrement" if client.siren else ""
    if level == 1:
        subject = f"Rappel : facture {invoice.doc_number}"
        body = f"Sauf erreur de notre part, {facts}. Nous n'avons pas encore reçu votre règlement.\n\nS'il est déjà parti, merci de ne pas tenir compte de ce message."
    elif level == 2:
        subject = f"Relance : facture {invoice.doc_number} impayée"
        body = f"Malgré notre rappel, {facts} et reste impayée.\n\nMerci de la régler sous huit jours, ou de nous dire ce qui bloque."
    else:
        subject = f"Mise en demeure : facture {invoice.doc_number}"
        body = (
            f"Malgré nos relances, {facts} et reste impayée.\n\nLe présent message vaut mise en demeure de la régler sous huit jours. "
            f"À défaut, nous demanderons les intérêts de retard{fee}, et nous pourrons saisir la justice."
        )
    return subject, f"Bonjour,\n\n{body}\n\nCordialement,\n{company.name}"


def list_reminders(db: Session, company_id: int) -> List[dict]:
    company = db.get(Company, company_id)
    clients = {c.id: c for c in db.query(ThirdParty).filter(ThirdParty.company_id == company_id)}
    last: Dict[str, date] = {}
    for subject, day in db.query(CrmActivity.objet, CrmActivity.debut).filter(CrmActivity.company_id == company_id, CrmActivity.objet.startswith(_REMINDER)).order_by(CrmActivity.debut):
        last[subject.removeprefix(_REMINDER)] = day.date()
    out = []
    for invoice in _late(unpaid(db, company_id)):
        client = clients[invoice.third_party_id]
        level = min((invoice.reminder_count or 0) + 1, 3)
        subject, message = _reminder_text(company, client, invoice, level)
        out.append({
            "id": invoice.id, "doc_number": invoice.doc_number, "client_id": client.id, "customer": client.name, "email": client.email or "", "phone": client.phone or "",
            "amount_ttc": invoice.amount_ttc, "due_date": str(invoice.due_date), "days_late": (date.today() - invoice.due_date).days,
            "reminder_count": invoice.reminder_count or 0, "last_reminder_on": str(last[invoice.doc_number]) if invoice.doc_number in last else None,
            "level": level, "subject": subject, "message": message,
        })
    return out


def note_reminder(db: Session, company_id: int, doc_id: int, message: str) -> dict:
    """Note une relance que l'utilisateur a faite lui-même : ZLCompta n'envoie rien."""
    take_write_lock(db, company_id)
    invoice = next((d for d in _late(unpaid(db, company_id)) if d.id == doc_id), None)
    if invoice is None:
        raise HTTPException(status_code=409, detail="Cette facture n'est pas à relancer : elle est réglée, annulée, ou pas encore échue.")
    invoice.reminder_count = (invoice.reminder_count or 0) + 1
    db.add(CrmActivity(
        company_id=company_id, third_party_id=invoice.third_party_id, type_activite="email", sens="sortant", objet=f"{_REMINDER}{invoice.doc_number}",
        contenu=message, debut=datetime.now(), created_by_name=current_actor_name(),
    ))
    db.commit()
    return {"reminder_count": invoice.reminder_count}


def mark_paid(db: Session, company_id: int, doc_id: int) -> dict:
    take_write_lock(db, company_id)
    invoice = next((d for d in unpaid(db, company_id) if d.id == doc_id), None)
    if invoice is None:
        raise HTTPException(status_code=409, detail="Cette facture n'attend pas de règlement : elle est déjà réglée, annulée, ou introuvable.")
    invoice.status = "PAYE"
    db.commit()
    return {"id": invoice.id, "doc_number": invoice.doc_number, "status": invoice.status}


# --- Fiche client ---
def client_file(db: Session, company_id: int, client_id: int) -> dict:
    party = find_client(db, company_id, client_id)

    def rows(model, order):
        return db.query(model).filter(model.company_id == company_id, model.third_party_id == client_id).order_by(order)

    documents = rows(CommercialDoc, CommercialDoc.issue_date.desc()).all()
    owed = unpaid(db, company_id, client_id)
    return {
        **client_out(party),
        "contacts": list_contacts(db, company_id, client_id),
        "deals": [d for column in deal_board(db, company_id)["columns"] for d in column["deals"] if d["client_id"] == client_id],
        "documents": [
            {
                "id": d.id, "doc_type": d.doc_type, "doc_number": d.doc_number, "issue_date": str(d.issue_date), "due_date": str(d.due_date), "status": d.status,
                "description": d.description or "", "amount_ht": d.amount_ht, "amount_ttc": d.amount_ttc,
            }
            for d in documents
        ],
        "totals": {
            "billed_ht": _sum(d.amount_ht for d in documents if d.doc_type != "DEVIS"),
            "unpaid_ttc": _sum(d.amount_ttc for d in owed),
            "late_ttc": _sum(d.amount_ttc for d in _late(owed)),
        },
        "tasks": [{"id": t.id, "title": t.titre, "due": str(t.echeance) if t.echeance else None, "done": bool(t.fait)} for t in rows(CrmTask, CrmTask.echeance)],
        "claims": [{"id": c.id, "subject": c.objet, "status": c.statut, "severity": c.gravite} for c in rows(CrmReclamation, CrmReclamation.id.desc())],
        "exchanges": [
            {"id": a.id, "kind": a.type_activite, "subject": a.objet, "content": a.contenu or "", "at": a.debut.isoformat(), "by": a.created_by_name or ""}
            for a in rows(CrmActivity, CrmActivity.debut.desc())
        ],
    }


# --- Agenda ---
def agenda(db: Session, company_id: int, start: date, end: date) -> List[dict]:
    clients = dict(db.query(ThirdParty.id, ThirdParty.name).filter(ThirdParty.company_id == company_id))
    prospects = dict(db.query(CrmProspect.id, CrmProspect.raison_sociale).filter(CrmProspect.company_id == company_id))
    events = []

    def add(day: date, kind: str, ref: int, title: str, client_id: int | None, prospect_id: int | None = None, at: str = "") -> None:
        events.append({"date": str(day), "time": at, "kind": kind, "id": ref, "title": title, "customer": clients.get(client_id) or prospects.get(prospect_id) or ""})

    for t in db.query(CrmTask).filter(CrmTask.company_id == company_id, CrmTask.fait.is_(False), CrmTask.echeance.between(start, end)):
        add(t.echeance, "TACHE", t.id, t.titre, t.third_party_id, t.prospect_id)
    meetings = db.query(CrmActivity).filter(
        CrmActivity.company_id == company_id, CrmActivity.type_activite == "rendez_vous",
        CrmActivity.debut >= datetime.combine(start, time.min), CrmActivity.debut < datetime.combine(end + timedelta(days=1), time.min),
    )
    for a in meetings:
        add(a.debut.date(), "RENDEZ_VOUS", a.id, a.objet, a.third_party_id, a.prospect_id, f"{a.debut:%H:%M}")
    pending = db.query(CommercialDoc).filter(
        CommercialDoc.company_id == company_id, CommercialDoc.doc_type == "DEVIS", CommercialDoc.status == "EMIS", CommercialDoc.due_date.between(start, end)
    )
    for q in pending:
        add(q.due_date, "DEVIS", q.id, f"Fin de validité du devis {q.doc_number}", q.third_party_id)
    for i in unpaid(db, company_id):
        if start <= i.due_date <= end:
            add(i.due_date, "FACTURE", i.id, f"Échéance de la facture {i.doc_number}", i.third_party_id)
    for p in achats.unpaid(db, company_id):
        if start <= p.due_date <= end:
            add(p.due_date, "ACHAT", p.id, f"Facture {p.number} à payer", p.third_party_id)
    return sorted(events, key=lambda e: (e["date"], e["time"], e["title"]))


# --- Tableau de bord ---
def _last_months(today: date, count: int = 12) -> List[str]:
    index = today.year * 12 + today.month - 1
    return [f"{n // 12}-{n % 12 + 1:02d}" for n in range(index - count + 1, index + 1)]


def dashboard(db: Session, company_id: int) -> dict:
    today = date.today()
    months = _last_months(today)
    first = date.fromisoformat(f"{months[0]}-01")
    by_month: Dict[str, float] = defaultdict(float)
    by_client: Dict[int, float] = defaultdict(float)
    sales = db.query(CommercialDoc).filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_type.in_(("FACTURE", "AVOIR")), CommercialDoc.issue_date.between(first, today))
    for doc in sales:  # un avoir est enregistré en négatif
        by_month[f"{doc.issue_date:%Y-%m}"] += doc.amount_ht
        by_client[doc.third_party_id] += doc.amount_ht
    names = dict(db.query(ThirdParty.id, ThirdParty.name).filter(ThirdParty.company_id == company_id))
    best = sorted(((ht, i) for i, ht in by_client.items() if round(ht, 2) > 0), key=lambda row: (-row[0], names[row[1]]))[:5]

    quotes = db.query(CommercialDoc).filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_type == "DEVIS", CommercialDoc.status == "EMIS").all()
    pending = [q for q in quotes if q.due_date >= today]
    owed = unpaid(db, company_id)
    late = _late(owed)
    board = deal_board(db, company_id)
    forecast: Dict[str, float] = defaultdict(float)
    for column in board["columns"]:
        for deal in column["deals"] if column["stage"]["nature"] == "en_cours" else ():
            forecast[deal["expected_on"][:7] if deal["expected_on"] else ""] += deal["weighted_ht"]
    todo = db.query(CrmTask).filter(CrmTask.company_id == company_id, CrmTask.fait.is_(False))
    claims = db.query(CrmReclamation).filter(CrmReclamation.company_id == company_id, or_(CrmReclamation.statut.is_(None), CrmReclamation.statut.not_in(_CLOSED_CLAIM)))
    return {
        "sales": {"month_ht": round(by_month[months[-1]], 2), "year_ht": _sum(by_month[m] for m in months if m.startswith(f"{today.year}-"))},
        "months": [{"month": m, "ht": round(by_month[m], 2)} for m in months],
        "quotes": {"pending_count": len(pending), "pending_ht": _sum(q.amount_ht for q in pending), "expired_count": len(quotes) - len(pending)},
        "unpaid": {"count": len(owed), "ttc": _sum(d.amount_ttc for d in owed), "late_count": len(late), "late_ttc": _sum(d.amount_ttc for d in late)},
        "purchases": achats.summary(db, company_id),
        "accountant": cabinet_sending.summary(db, company_id),
        "e_invoicing": e_invoicing.summary(db, company_id),
        "deals": board["totals"],
        "forecast": [{"month": m or None, "weighted_ht": round(v, 2)} for m, v in sorted(forecast.items(), key=lambda row: row[0] or "9999")],
        "tasks": {"late": todo.filter(CrmTask.echeance < today).count(), "today": todo.filter(CrmTask.echeance == today).count()},
        "claims_open": claims.count(),
        "best_clients": [{"id": i, "name": names[i], "ht": round(ht, 2)} for ht, i in best],
    }
