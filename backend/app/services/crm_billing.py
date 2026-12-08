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


_INSEE_LEGAL_FORM_MAP = {
    "5710": "SAS",
    "5720": "SASU",
    "5499": "SARL",
    "5498": "EURL",
    "5485": "SELARL",
    "5495": "SARL",
    "6540": "SCI",
    "6541": "SCI",
    "6542": "SCI",
    "6543": "SCI",
    "6544": "SCI",
    "1000": "EI",
    "5505": "SA",
    "5510": "SA",
    "5599": "SA",
    "5202": "SNC",
}


def _map_legal_form(nature_juridique: str, nom_complet: str = "") -> str:
    nj = str(nature_juridique or "").strip()
    if nj in _INSEE_LEGAL_FORM_MAP:
        return _INSEE_LEGAL_FORM_MAP[nj]
    if nj.startswith("654"):
        return "SCI"
    if nj.startswith("57"):
        return "SAS"
    if nj.startswith("54"):
        return "SARL"
    if nj.startswith("1"):
        return "EI"
    up = (nom_complet or "").upper()
    for candidate in ("SASU", "SELARL", "EURL", "SARL", "SCI", "SAS"):
        if f" {candidate}" in f" {up} " or up.startswith(f"{candidate} "):
            return candidate
    return "SAS"


def _suggest_fiscal_defaults(legal_form: str, categorie_entreprise: str = "") -> dict:
    lf = (legal_form or "SAS").upper()
    if lf == "SCI":
        return {"tax_regime": "SCI", "tax_system": "IR", "tva_regime": "FRANCHISE"}
    if lf == "EI":
        return {"tax_regime": "BNC", "tax_system": "IR", "tva_regime": "CA12"}
    cat = (categorie_entreprise or "").upper()
    regime = "REEL_SIMPLIFIE" if cat == "PME" and lf in ("EURL", "SARL") else "REEL_NORMAL"
    return {
        "tax_regime": regime,
        "tax_system": "IS",
        "tva_regime": "CA12" if regime == "REEL_SIMPLIFIE" else "CA3_MENSUEL",
    }


def lookup_siren_insee(siren_or_query: str) -> dict:
    """Interroge l'API publique gratuite recherche-entreprises.api.gouv.fr (INSEE / RNE) avec fallback local propre."""
    clean = siren_or_query.strip()
    digits = "".join(ch for ch in clean if ch.isdigit())
    query_param = digits[:9] if len(digits) >= 9 else clean

    try:
        r = httpx.get(
            "https://recherche-entreprises.api.gouv.fr/search",
            params={"q": query_param, "per_page": 1},
            timeout=4.0,
        )
        if r.status_code == 200:
            results = r.json().get("results", [])
            if results:
                ent = results[0]
                siege = ent.get("siege") or {}
                siren = str(ent.get("siren") or (digits[:9] if len(digits) >= 9 else "")).strip()
                key = (12 + 3 * (int(siren) % 97)) % 97 if siren.isdigit() and len(siren) == 9 else 42
                nom = str(ent.get("nom_complet") or ent.get("nom_raison_sociale") or clean).strip()
                legal_form = _map_legal_form(str(ent.get("nature_juridique") or ""), nom)
                ape_raw = str(siege.get("activite_principale") or ent.get("activite_principale") or "62.01Z")
                ape_code = ape_raw.replace(".", "").strip() or "6201Z"
                postal_code = str(siege.get("code_postal") or "").strip() or "75008"
                city = str(siege.get("libelle_commune") or "").strip().title() or "Paris"
                geo_addr = str(siege.get("geo_adresse") or siege.get("adresse") or "").strip()
                if not geo_addr:
                    parts = [
                        str(siege.get("numero_voie") or "").strip(),
                        str(siege.get("type_voie") or "").strip(),
                        str(siege.get("libelle_voie") or "").strip(),
                    ]
                    street = " ".join(p for p in parts if p).strip()
                    geo_addr = f"{street}, {postal_code} {city}".strip(", ")

                # Dirigeant principal (RNE)
                director_name = ""
                dirigeants = ent.get("dirigeants") or []
                if dirigeants and isinstance(dirigeants, list):
                    d0 = dirigeants[0] or {}
                    if d0.get("type_dirigeant") == "personne morale" and d0.get("denomination"):
                        director_name = str(d0.get("denomination")).strip()
                    else:
                        prenoms = str(d0.get("prenoms") or "").strip().title()
                        nom_dir = str(d0.get("nom") or "").strip().upper()
                        director_name = f"{prenoms} {nom_dir}".strip()

                fiscal = _suggest_fiscal_defaults(legal_form, str(ent.get("categorie_entreprise") or ""))
                creation_date = str(ent.get("date_creation") or "").strip() or None

                return {
                    "source": "API_INSEE_GOUV",
                    "name": nom,
                    "siren": siren,
                    "siret": str(siege.get("siret") or f"{siren}00018").strip(),
                    "tva_intracom": f"FR{key:02d}{siren}" if len(siren) == 9 else "",
                    "legal_form": legal_form,
                    "ape_code": ape_code,
                    "activity_description": f"Code NAF/APE {ape_raw}",
                    "address": geo_addr,
                    "postal_code": postal_code,
                    "city": city,
                    "rcs_city": city,
                    "director_name": director_name,
                    "creation_date": creation_date,
                    **fiscal,
                }
    except Exception:
        pass

    # Fallback local déterministe (utile hors-ligne / sandbox)
    siren = digits[:9] if len(digits) >= 9 else (digits.ljust(9, "0") if digits else "812345678")
    key = (12 + 3 * (int(siren) % 97)) % 97
    return {
        "source": "FALLBACK_LOCAL",
        "name": f"Société {clean.upper()} SAS" if not clean.isdigit() else f"Entreprise SIREN {siren}",
        "siren": siren,
        "siret": f"{siren}00018",
        "tva_intracom": f"FR{key:02d}{siren}",
        "legal_form": "SAS",
        "ape_code": "6201Z",
        "activity_description": "Conseil et services aux entreprises",
        "address": "10 Rue de la République, 75001 Paris",
        "postal_code": "75001",
        "city": "Paris",
        "rcs_city": "Paris",
        "director_name": "",
        "creation_date": None,
        "tax_regime": "REEL_NORMAL",
        "tax_system": "IS",
        "tva_regime": "CA3_MENSUEL",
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
