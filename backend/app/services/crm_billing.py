"""
CRM Tiers enrichi (Annuaire Entreprises INSEE), Cycle Devis -> Facture Factur-X -> Avoir,
Balance Âgée Clients/Fournisseurs & Relances Impayés.
"""
from datetime import date, timedelta
import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..models import CommercialDoc, EntryLine, JournalEntry, ThirdParty
from ..schemas import FacturXCreateRequest, GuidedInvoiceCreate
from .accounting import create_guided_invoice_entry
from .facturx import create_facturx_invoice


def lookup_siren_insee(siren_or_query: str) -> dict:
    """Interroge l'API publique gratuite recherche-entreprises.api.gouv.fr avec fallback local propre."""
    clean = siren_or_query.strip()
    try:
        r = httpx.get(
            "https://recherche-entreprises.api.gouv.fr/search",
            params={"q": clean, "per_page": 1},
            timeout=3.0,
        )
        if r.status_code == 200:
            results = r.json().get("results", [])
            if results:
                ent = results[0]
                siege = ent.get("siege", {})
                siren = ent.get("siren", clean[:9])
                key = (12 + 3 * (int(siren) % 97)) % 97 if siren.isdigit() else 42
                return {
                    "source": "API_INSEE_GOUV",
                    "name": ent.get("nom_complet", clean),
                    "siren": siren,
                    "siret": siege.get("siret", f"{siren}00018"),
                    "tva_intracom": f"FR{key:02d}{siren}",
                    "address": siege.get("adresse", "France"),
                }
    except Exception:
        pass

    # Fallback local déterministe (utile hors-ligne / sandbox)
    siren = "".join(ch for ch in clean if ch.isdigit())[:9] or "812345678"
    key = (12 + 3 * (int(siren) % 97)) % 97
    return {
        "source": "FALLBACK_LOCAL",
        "name": f"Société {clean.upper()} SAS" if not clean.isdigit() else f"Entreprise SIREN {siren}",
        "siren": siren,
        "siret": f"{siren}00018",
        "tva_intracom": f"FR{key:02d}{siren}",
        "address": "10 Rue de la République, 75001 Paris",
    }


def convert_quote_to_invoice(db: Session, company_id: int, doc_id: int) -> dict:
    quote = db.query(CommercialDoc).filter(CommercialDoc.id == doc_id, CommercialDoc.company_id == company_id).first()
    if not quote or quote.doc_type != "DEVIS":
        raise HTTPException(status_code=404, detail="Devis introuvable.")
    party = db.query(ThirdParty).filter(ThirdParty.id == quote.third_party_id).first()
    inv_num = quote.doc_number.replace("DEV", "FAC")
    today = date.today()
    due = today + timedelta(days=party.payment_terms_days if party else 30)

    # Crée automatiquement la Factur-X EN 16931 + écriture comptable VE
    fx = create_facturx_invoice(
        db,
        company_id,
        FacturXCreateRequest(
            fiscal_year_id=quote.fiscal_year_id,
            direction="SORTANTE",
            invoice_number=inv_num,
            issue_date=quote.issue_date,
            due_date=due,
            counterparty_name=party.name if party else "Client",
            counterparty_siren=party.siren if party else "552100554",
            operation_category="SERVICES",
            amount_ht=quote.amount_ht,
            tva_rate=quote.tva_rate,
            profile="EN16931",
            auto_book=True,
        ),
    )

    inv_doc = CommercialDoc(
        company_id=company_id,
        fiscal_year_id=quote.fiscal_year_id,
        third_party_id=quote.third_party_id,
        doc_type="FACTURE",
        doc_number=inv_num,
        issue_date=quote.issue_date,
        due_date=due,
        status="EMIS",
        description=quote.description,
        amount_ht=quote.amount_ht,
        tva_rate=quote.tva_rate,
        amount_tva=quote.amount_tva,
        amount_ttc=quote.amount_ttc,
        linked_entry_id=fx.linked_entry_id,
    )
    quote.status = "CONVERTI"
    db.add(inv_doc)
    db.commit()
    db.refresh(inv_doc)
    return {"invoice_id": inv_doc.id, "doc_number": inv_doc.doc_number, "facturx_id": fx.id}


def create_credit_note_from_invoice(db: Session, company_id: int, doc_id: int) -> dict:
    inv = db.query(CommercialDoc).filter(CommercialDoc.id == doc_id, CommercialDoc.company_id == company_id).first()
    if not inv or inv.doc_type != "FACTURE":
        raise HTTPException(status_code=404, detail="Facture introuvable.")
    party = db.query(ThirdParty).filter(ThirdParty.id == inv.third_party_id).first()
    av_num = inv.doc_number.replace("FAC", "AV")
    avoir = CommercialDoc(
        company_id=company_id,
        fiscal_year_id=inv.fiscal_year_id,
        third_party_id=inv.third_party_id,
        doc_type="AVOIR",
        doc_number=av_num,
        issue_date=inv.issue_date,
        due_date=inv.issue_date,
        status="EMIS",
        description=f"Avoir sur {inv.doc_number} — {inv.description}",
        amount_ht=-abs(inv.amount_ht),
        tva_rate=inv.tva_rate,
        amount_tva=-abs(inv.amount_tva),
        amount_ttc=-abs(inv.amount_ttc),
    )
    db.add(avoir)
    db.commit()
    db.refresh(avoir)
    return {"avoir_id": avoir.id, "doc_number": avoir.doc_number, "amount_ttc": avoir.amount_ttc}


def compute_aged_balance(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """Calcule la Balance Âgée Clients (411) et Fournisseurs (401) sur les lignes non lettrées."""
    rows = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            EntryLine.ecriture_let == "",
        )
        .all()
    )
    ref_date = date(2025, 12, 31)
    clients = []
    suppliers = []
    for l, e in rows:
        age = max(0, (ref_date - e.ecriture_date).days)
        bucket = "0_30" if age <= 30 else ("31_60" if age <= 60 else ("61_90" if age <= 90 else "PLUS_90"))
        if l.account_num.startswith("411") and l.debit > 0:
            clients.append({
                "party": l.comp_aux_lib or l.line_label,
                "piece_ref": e.piece_ref,
                "date": str(e.ecriture_date),
                "age_days": age,
                "bucket": bucket,
                "amount": l.debit,
            })
        elif l.account_num.startswith("401") and l.credit > 0:
            suppliers.append({
                "party": l.comp_aux_lib or l.line_label,
                "piece_ref": e.piece_ref,
                "date": str(e.ecriture_date),
                "age_days": age,
                "bucket": bucket,
                "amount": l.credit,
            })

    def summarize(items):
        return {
            "total": round(sum(x["amount"] for x in items), 2),
            "0_30": round(sum(x["amount"] for x in items if x["bucket"] == "0_30"), 2),
            "31_60": round(sum(x["amount"] for x in items if x["bucket"] == "31_60"), 2),
            "61_90": round(sum(x["amount"] for x in items if x["bucket"] == "61_90"), 2),
            "PLUS_90": round(sum(x["amount"] for x in items if x["bucket"] == "PLUS_90"), 2),
            "items": items[:25],
        }

    return {"clients": summarize(clients), "suppliers": summarize(suppliers)}
