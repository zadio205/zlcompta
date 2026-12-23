"""
CRM Tiers enrichi (Annuaire Entreprises INSEE), Cycle Devis -> Facture Factur-X -> Avoir,
Balance Âgée Clients/Fournisseurs & Relances Impayés.
"""
from datetime import date, timedelta
from typing import Optional
import httpx
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session, lazyload
from ..database import take_write_lock
from ..models import CommercialDoc, EntryLine, FacturXInvoice, FiscalYear, JournalEntry, ThirdParty
from ..schemas import FacturXCreateRequest, JournalEntryCreate
from .accounting import apply_lettrage, create_journal_entry
from .cii import InvalidInvoice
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
    "9210": "ASSOCIATION",
    "9220": "ASSOCIATION",
    "9221": "ASSOCIATION",
    "9222": "ASSOCIATION",
    "9230": "ASSOCIATION",
    "9240": "ASSOCIATION",
    "9260": "ASSOCIATION",
}


def _map_legal_form(nature_juridique: str, nom_complet: str = "") -> str:
    nj = str(nature_juridique or "").strip()
    if nj in _INSEE_LEGAL_FORM_MAP:
        return _INSEE_LEGAL_FORM_MAP[nj]
    if nj.startswith("92"):
        return "ASSOCIATION"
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


def _compute_tva_intracom(siren: str) -> str:
    clean = "".join(ch for ch in str(siren or "") if ch.isdigit())
    if len(clean) != 9:
        return ""
    key = (12 + 3 * (int(clean) % 97)) % 97
    return f"FR{key:02d}{clean}"


def _parse_api_gouv_entity(ent: dict, fallback_digits: str = "") -> dict:
    siege = ent.get("siege") or {}
    siren = str(ent.get("siren") or (fallback_digits[:9] if len(fallback_digits) >= 9 else "")).strip()
    nom = str(ent.get("nom_complet") or ent.get("nom_raison_sociale") or "").strip()
    legal_form = _map_legal_form(str(ent.get("nature_juridique") or ""), nom)
    ape_raw = str(siege.get("activite_principale") or ent.get("activite_principale") or "").strip()
    ape_code = ape_raw.replace(".", "").strip()
    postal_code = str(siege.get("code_postal") or "").strip()
    city = str(siege.get("libelle_commune") or "").strip().title()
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
    etat_admin = str(ent.get("etat_administratif") or "A").strip().upper()

    return {
        "found": True,
        "source": "API_INSEE_GOUV",
        "name": nom,
        "siren": siren,
        "siret": str(siege.get("siret") or "").strip(),
        "tva_intracom": _compute_tva_intracom(siren),
        "legal_form": legal_form,
        "ape_code": ape_code,
        "activity_description": f"Code NAF/APE {ape_raw}" if ape_raw else "",
        "address": geo_addr,
        "postal_code": postal_code,
        "city": city,
        "rcs_city": city,
        "director_name": director_name,
        "creation_date": creation_date,
        "etat_administratif": etat_admin,
        **fiscal,
    }


def lookup_siren_insee(siren_or_query: str) -> dict:
    """
    Interroge les API publiques officielles françaises (sans clé, données réelles uniquement) :
      1. recherche-entreprises.api.gouv.fr (DINUM / INSEE Sirene + INPI RNE + DGFiP)
      2. data.economie.gouv.fr (Base Sirene v3 Ministère de l'Économie en secours)
    Ne génère JAMAIS de fausses données (raison sociale, adresse ou APE inventés).
    """
    clean = (siren_or_query or "").strip()
    digits = "".join(ch for ch in clean if ch.isdigit())
    siren_9 = digits[:9] if len(digits) >= 9 else ""
    query_param = siren_9 if siren_9 else clean
    network_error = False

    if not query_param:
        return {
            "found": False,
            "source": "INVALID",
            "siren": "",
            "tva_intracom": "",
            "error": "Veuillez saisir un numéro SIREN (9 chiffres) ou une raison sociale.",
        }

    # Source 1 : API officielle Annuaire des Entreprises (INSEE + RNE)
    try:
        r = httpx.get(
            "https://recherche-entreprises.api.gouv.fr/search",
            params={"q": query_param, "per_page": 5},
            headers={"Accept": "application/json", "User-Agent": "ZLCompta/3.0"},
            timeout=5.0,
        )
        if r.status_code == 200:
            results = r.json().get("results", []) or []
            if results:
                ent = (
                    next((e for e in results if str(e.get("siren") or "").strip() == siren_9), results[0])
                    if siren_9
                    else results[0]
                )
                return _parse_api_gouv_entity(ent, fallback_digits=digits)
            # Requête réussie (HTTP 200) mais aucun résultat dans l'annuaire officiel
            return {
                "found": False,
                "source": "NOT_FOUND",
                "siren": siren_9,
                "tva_intracom": _compute_tva_intracom(siren_9),
                "error": f"Aucune entreprise officielle trouvée dans la base INSEE / RNE pour « {query_param} ».",
            }
        network_error = True
    except Exception:
        network_error = True

    # Source 2 (secours) : Base Sirene v3 officielle data.economie.gouv.fr
    if siren_9:
        try:
            r2 = httpx.get(
                "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/base-sirene-v3-ss/records",
                params={"where": f'siren="{siren_9}" AND etablissementsiege="true"', "limit": 1},
                headers={"Accept": "application/json", "User-Agent": "ZLCompta/3.0"},
                timeout=5.0,
            )
            if r2.status_code == 200:
                recs = r2.json().get("results", []) or []
                if recs:
                    rec = recs[0]
                    nom = str(
                        rec.get("denominationunitelegale")
                        or f"{rec.get('prenom1unitelegale') or ''} {rec.get('nomunitelegale') or ''}".strip()
                    ).strip()
                    legal_form = _map_legal_form(str(rec.get("categoriejuridiqueunitelegale") or ""), nom)
                    ape_raw = str(rec.get("activiteprincipaleetablissement") or rec.get("activiteprincipaleunitelegale") or "").strip()
                    cp = str(rec.get("codepostaletablissement") or "").strip()
                    city = str(rec.get("libellecommuneetablissement") or "").strip().title()
                    street = " ".join(
                        p
                        for p in [
                            str(rec.get("numerovoieetablissement") or "").strip(),
                            str(rec.get("typevoieetablissement") or "").strip(),
                            str(rec.get("libellevoieetablissement") or "").strip(),
                        ]
                        if p
                    ).strip()
                    addr = f"{street}, {cp} {city}".strip(", ")
                    fiscal = _suggest_fiscal_defaults(legal_form, str(rec.get("categorieentreprise") or ""))
                    return {
                        "found": True,
                        "source": "API_ECONOMIE_GOUV",
                        "name": nom,
                        "siren": siren_9,
                        "siret": str(rec.get("siret") or "").strip(),
                        "tva_intracom": _compute_tva_intracom(siren_9),
                        "legal_form": legal_form,
                        "ape_code": ape_raw.replace(".", "").strip(),
                        "activity_description": f"Code NAF/APE {ape_raw}" if ape_raw else "",
                        "address": addr,
                        "postal_code": cp,
                        "city": city,
                        "rcs_city": city,
                        "director_name": "",
                        "creation_date": str(rec.get("datecreationunitelegale") or "").strip() or None,
                        "etat_administratif": str(rec.get("etatadministratifunitelegale") or "A").strip().upper(),
                        **fiscal,
                    }
            else:
                network_error = True
        except Exception:
            network_error = True

    return {
        "found": False,
        "source": "OFFLINE" if network_error else "NOT_FOUND",
        "siren": siren_9,
        "tva_intracom": _compute_tva_intracom(siren_9),
        "error": (
            "Impossible de joindre l'API officielle INSEE / RNE depuis le serveur local (mode hors-ligne)."
            if network_error
            else f"Aucune entreprise trouvée dans la base officielle INSEE / RNE pour « {query_param} »."
        ),
    }


_DOC_PREFIX = {"DEVIS": "DEV", "FACTURE": "FAC", "AVOIR": "AV"}


def next_doc_number(db: Session, company_id: int, doc_type: str, issue_date: date) -> str:
    """Numéro suivant d'une suite continue par type de document et par année (art. 242 nonies A, annexe II du CGI)."""
    prefix = f"{_DOC_PREFIX[doc_type]}-{issue_date.year}-"
    known = [n for (n,) in db.query(CommercialDoc.doc_number).filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_number.like(f"{prefix}%"))]
    known += [n for (n,) in db.query(FacturXInvoice.invoice_number).filter(FacturXInvoice.company_id == company_id, FacturXInvoice.direction == "SORTANTE", FacturXInvoice.invoice_number.like(f"{prefix}%"))]
    last = max((int(n[len(prefix):]) for n in known if n[len(prefix):].isdigit()), default=0)
    return f"{prefix}{last + 1:04d}"


def ensure_doc_number_free(db: Session, company_id: int, doc_type: str, number: str) -> None:
    if (
        db.query(CommercialDoc.id)
        .filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_type == doc_type, CommercialDoc.doc_number == number)
        .first()
    ):
        raise HTTPException(status_code=400, detail=f"Le numéro {number} est déjà utilisé.")


def _issue_slot(db: Session, company_id: int, doc_type: str, origin: CommercialDoc) -> tuple:
    """
    Date et exercice d'une facture ou d'un avoir que l'on émet : aujourd'hui, ou la fin de l'exercice du document
    d'origine s'il est le seul ouvert. Jamais avant le dernier document de la même suite.
    """
    today = date.today()
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.start_date <= today, FiscalYear.end_date >= today, FiscalYear.is_closed.is_(False))
        .first()
    )
    if fy:
        return today, fy
    fy = db.query(FiscalYear).filter(FiscalYear.id == origin.fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy or fy.is_closed:
        raise HTTPException(status_code=400, detail="Aucun exercice ouvert à la date du jour : ouvrez l'exercice avant de facturer.")
    last = (
        db.query(func.max(CommercialDoc.issue_date))
        .filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_type == doc_type, CommercialDoc.fiscal_year_id == fy.id)
        .scalar()
    )
    return min(max(origin.issue_date, last or origin.issue_date, fy.start_date), fy.end_date), fy


def _country_code(country: Optional[str]) -> str:
    name = (country or "France").strip().upper()
    if name == "FRANCE":
        return "FR"
    if len(name) == 2 and name.isascii() and name.isalpha():
        return name
    raise HTTPException(status_code=400, detail=f"Client à l'étranger : indiquez son pays sur deux lettres dans sa fiche (BE, DE, ES…), au lieu de « {country} ».")


def convert_quote_to_invoice(db: Session, company_id: int, doc_id: int, tva_exemption_reason: str = "") -> dict:
    take_write_lock(db, company_id)  # avant de lire le statut : un double clic facturerait deux fois
    quote = db.query(CommercialDoc).filter(CommercialDoc.id == doc_id, CommercialDoc.company_id == company_id).first()
    if not quote or quote.doc_type != "DEVIS":
        raise HTTPException(status_code=404, detail="Devis introuvable.")
    if quote.status == "CONVERTI":
        raise HTTPException(status_code=400, detail=f"Le devis {quote.doc_number} est déjà facturé.")
    party = db.query(ThirdParty).filter(ThirdParty.id == quote.third_party_id).first()
    issue_date, fy = _issue_slot(db, company_id, "FACTURE", quote)
    inv_num = next_doc_number(db, company_id, "FACTURE", issue_date)
    due = issue_date + timedelta(days=party.payment_terms_days if party else 30)

    # Crée automatiquement la Factur-X EN 16931 + écriture comptable VE
    request = FacturXCreateRequest(
        fiscal_year_id=fy.id,
        direction="SORTANTE",
        invoice_number=inv_num,
        issue_date=issue_date,
        due_date=due,
        counterparty_name=party.name if party else "Client",
        counterparty_siren=(party.siren or "") if party else "",
        counterparty_address=(party.address or "") if party else "",
        counterparty_postal_code=(party.postal_code or "") if party else "",
        counterparty_city=(party.city or "") if party else "",
        counterparty_country=_country_code(party.country if party else ""),
        description=quote.description or "",
        operation_category="SERVICES",
        amount_ht=quote.amount_ht,
        tva_rate=quote.tva_rate,
        tva_exemption_reason=tva_exemption_reason,
        profile="EN16931",
        auto_book=True,
    )
    try:
        fx = create_facturx_invoice(db, company_id, request, commit=False)  # le verrou tient jusqu'au devis « converti »
    except InvalidInvoice as exc:
        raise HTTPException(status_code=400, detail=f"Facture non créée : {exc}")

    inv_doc = CommercialDoc(
        company_id=company_id,
        fiscal_year_id=fy.id,
        third_party_id=quote.third_party_id,
        doc_type="FACTURE",
        doc_number=inv_num,
        issue_date=issue_date,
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
    """Avoir total d'une facture : numéro de sa propre suite, écriture inverse au journal des ventes, lettrage des deux."""
    take_write_lock(db, company_id)  # avant de chercher un avoir existant : un double clic en ferait deux
    inv = db.query(CommercialDoc).filter(CommercialDoc.id == doc_id, CommercialDoc.company_id == company_id).first()
    if not inv or inv.doc_type != "FACTURE":
        raise HTTPException(status_code=404, detail="Facture introuvable.")
    marker = f"Avoir sur {inv.doc_number} — "
    if (
        db.query(CommercialDoc.id)
        .filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_type == "AVOIR", CommercialDoc.description.startswith(marker, autoescape=True))
        .first()
    ):
        raise HTTPException(status_code=400, detail=f"La facture {inv.doc_number} a déjà un avoir.")
    party = db.query(ThirdParty).filter(ThirdParty.id == inv.third_party_id).first()
    issue_date, fy = _issue_slot(db, company_id, "AVOIR", inv)
    av_num = next_doc_number(db, company_id, "AVOIR", issue_date)

    original = (
        db.query(JournalEntry).filter(JournalEntry.id == inv.linked_entry_id, JournalEntry.company_id == company_id).first()
        if inv.linked_entry_id
        else None
    )
    entry = None
    if original:  # une facture jamais comptabilisée n'a rien à annuler en comptabilité
        entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code=original.journal_code,
                ecriture_date=issue_date,
                piece_ref=av_num,
                piece_date=issue_date,
                label=f"Avoir {av_num} sur {inv.doc_number} — {party.name if party else 'Client'}"[:250],
                validate_immediately=True,
                source="FACTURX",
                lines=[
                    {
                        "account_num": l.account_num,
                        "comp_aux_num": l.comp_aux_num or "",
                        "comp_aux_lib": l.comp_aux_lib or "",
                        "line_label": f"Avoir {av_num} sur {inv.doc_number}",
                        "debit": round(l.credit or 0.0, 2),
                        "credit": round(l.debit or 0.0, 2),
                        "tva_rate": l.tva_rate,
                    }
                    for l in original.lines
                ],
            ),
            commit=False,  # le verrou tient jusqu'à l'enregistrement de l'avoir
        )
    avoir = CommercialDoc(
        company_id=company_id,
        fiscal_year_id=fy.id,
        third_party_id=inv.third_party_id,
        doc_type="AVOIR",
        doc_number=av_num,
        issue_date=issue_date,
        due_date=issue_date,
        status="EMIS",
        description=f"{marker}{inv.description}"[:250],
        amount_ht=-abs(inv.amount_ht),
        tva_rate=inv.tva_rate,
        amount_tva=-abs(inv.amount_tva),
        amount_ttc=-abs(inv.amount_ttc),
        linked_entry_id=entry.id if entry else None,
    )
    db.add(avoir)
    db.commit()
    db.refresh(avoir)

    if entry:
        # Facture pas encore réglée : l'avoir la solde
        clients = [l for l in [*original.lines, *entry.lines] if l.account_num.startswith("411")]
        original_fy = db.query(FiscalYear).filter(FiscalYear.id == original.fiscal_year_id).first()
        if len(clients) >= 2 and not original_fy.is_closed and not any(l.ecriture_let for l in clients):
            apply_lettrage(db, company_id, [l.id for l in clients])
    return {
        "avoir_id": avoir.id,
        "doc_number": avoir.doc_number,
        "amount_ttc": avoir.amount_ttc,
        "ecriture_num": entry.ecriture_num if entry else None,
    }


def compute_aged_balance(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """Calcule la Balance Âgée Clients (411) et Fournisseurs (401) sur les lignes non lettrées."""
    rows = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry)
        .options(lazyload(JournalEntry.lines))
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            EntryLine.account_num.like("401%") | EntryLine.account_num.like("411%"),
            (EntryLine.ecriture_let == "") | (EntryLine.ecriture_let.is_(None)),
        )
        .all()
    )
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    ref_date = min(date.today(), fy.end_date) if fy else date.today()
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
