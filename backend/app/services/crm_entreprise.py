"""
CRM d'une TPE ou PME : clients et contacts, catalogue, affaires, devis, relances et tableau de bord.

Il s'appuie sur les fiches tiers et sur les documents de la facturation : il n'existe qu'une fiche par client et qu'une
suite de numéros. Rien n'est envoyé d'ici : une relance est rédigée, puis notée une fois partie.
"""
import re
from datetime import date, timedelta
from typing import Dict, List

from fastapi import HTTPException
from sqlalchemy.orm import Session, selectinload

from ..actor import current_actor_name
from ..database import take_write_lock
from ..models import (
    BillingSubscription,
    CommercialDoc,
    Company,
    CrmActivity,
    CrmCatalogItem,
    CrmContact,
    CrmOpportunity,
    CrmOpportunityHistory,
    CrmOpportunityQuote,
    CrmProposition,
    CrmProspect,
    CrmReclamation,
    CrmTask,
    FiscalYear,
    PurchaseInvoice,
    ThirdParty,
)
from .company_rules import check_siren
from .crm_billing import _compute_tva_intracom, create_document, doc_lines, invoices_of_quote
from .logo import get_logo
from .quote_pdf import build_quote_pdf
from .crm_mzc import QUOTE_SENT_STAGE, _norm, convert_prospect_to_client, ensure_default_stages, get_pipeline_overview, move_opportunity_stage


# --- Clients ---
SANDBOX_NUMBER = "315143296"  # début des adresses d'essai de Super PDP
CLIENT_FIELDS = (
    "name", "siren", "tva_intracom", "address", "postal_code", "city", "country", "email", "phone", "payment_terms_days", "status", "notes",
    "consumer", "electronic_address",
)


def find_client(db: Session, company_id: int, client_id: int) -> ThirdParty:
    party = (
        db.query(ThirdParty)
        .filter(ThirdParty.id == client_id, ThirdParty.company_id == company_id, ThirdParty.party_type == "CLIENT")
        .first()
    )
    if party is None:
        raise HTTPException(status_code=404, detail="Client introuvable.")
    return party


def client_out(party: ThirdParty) -> dict:
    return {"id": party.id, "code_aux": party.code_aux, **{f: getattr(party, f) for f in CLIENT_FIELDS}}


def _checked_siren(db: Session, company_id: int, siren: str, client_id: int = 0) -> str:
    """SIREN facultatif : un particulier ou un client étranger n'en a pas."""
    if not siren.strip():
        return ""
    siren = check_siren(siren)
    twin = (
        db.query(ThirdParty.name)
        .filter(ThirdParty.company_id == company_id, ThirdParty.party_type == "CLIENT", ThirdParty.siren == siren, ThirdParty.id != client_id)
        .first()
    )
    if twin:
        raise HTTPException(status_code=409, detail=f"Ce SIREN est déjà celui de votre client « {twin[0]} ».")
    return siren


def _checked_address(fields: dict) -> str:
    """Adresse donnée par un client professionnel : son SIREN, suivi au besoin d'un suffixe. Vide, elle vaut son SIREN."""
    address = fields["electronic_address"]
    if fields["consumer"] and (address or fields["siren"]):
        raise HTTPException(status_code=400, detail="Un particulier n'a ni SIREN ni adresse de facturation électronique : son e-mail suffit.")
    if address == fields["siren"]:
        return ""
    # Au bac à sable, toutes les adresses commencent par le même numéro d'essai
    if address and fields["siren"] and address[:9] not in (fields["siren"], SANDBOX_NUMBER):
        raise HTTPException(status_code=400, detail=f"L'adresse de facturation électronique de ce client commence par son SIREN, {fields['siren']}.")
    return address


def next_party_code(db: Session, company_id: int, name: str, prefix: str = "C") -> str:
    """Code auxiliaire tiré du nom, jamais partagé : il distingue les clients et les fournisseurs en comptabilité."""
    base = f"{prefix}-" + (re.sub(r"[^A-Z0-9]", "", _norm(name).upper())[:8] or "TIERS")
    known = {c for (c,) in db.query(ThirdParty.code_aux).filter(ThirdParty.company_id == company_id, ThirdParty.code_aux.startswith(base))}
    if base not in known:
        return base
    return next(code for n in range(2, len(known) + 3) if (code := f"{base}-{n}") not in known)


def create_client(db: Session, company_id: int, fields: dict) -> ThirdParty:
    take_write_lock(db, company_id)
    fields["siren"] = _checked_siren(db, company_id, fields["siren"])
    fields["electronic_address"] = _checked_address(fields)
    fields["tva_intracom"] = fields["tva_intracom"] or _compute_tva_intracom(fields["siren"])
    party = ThirdParty(company_id=company_id, party_type="CLIENT", code_aux=next_party_code(db, company_id, fields["name"]), **fields)
    db.add(party)
    db.commit()
    return party


def update_client(db: Session, company_id: int, client_id: int, fields: dict) -> ThirdParty:
    party = find_client(db, company_id, client_id)
    fields["siren"] = _checked_siren(db, company_id, fields["siren"], client_id)
    fields["electronic_address"] = _checked_address(fields)
    for key, value in fields.items():
        setattr(party, key, value)
    db.commit()
    return party


def list_clients(db: Session, company_id: int, search: str = "") -> List[dict]:
    parties = db.query(ThirdParty).options(selectinload(ThirdParty.e_billing)).filter(ThirdParty.company_id == company_id, ThirdParty.party_type == "CLIENT").all()
    wanted = _norm(search)
    if wanted:
        parties = [p for p in parties if wanted in _norm(" ".join([p.name, p.city or "", p.siren or "", p.email or "", p.code_aux]))]
    return [client_out(p) for p in sorted(parties, key=lambda p: _norm(p.name))]


def delete_party(db: Session, party: ThirdParty) -> None:
    """Efface une fiche qui n'a servi à aucune vente, avec ce qui n'existe que par elle."""
    linked = db.query(CommercialDoc).filter(CommercialDoc.third_party_id == party.id).count()
    if linked:
        raise HTTPException(status_code=400, detail=f"Suppression impossible : {linked} document(s) commerciaux liés. Passez la fiche en statut ARCHIVE.")
    if db.query(PurchaseInvoice.id).filter(PurchaseInvoice.third_party_id == party.id).first():
        raise HTTPException(status_code=400, detail="Suppression impossible : ce fournisseur a des factures d'achat. Passez la fiche en statut ARCHIVE.")
    if db.query(BillingSubscription.id).filter(BillingSubscription.third_party_id == party.id).first():
        raise HTTPException(status_code=400, detail="Suppression impossible : ce client a un abonnement. Supprimez-le ou mettez-y fin d'abord.")
    if db.query(CrmProspect.id).filter(CrmProspect.converted_third_party_id == party.id).first():
        raise HTTPException(status_code=400, detail="Suppression impossible : ce client a une affaire. Passez la fiche en statut ARCHIVE.")
    if db.query(CrmProposition.id).filter(CrmProposition.third_party_id == party.id).first():
        raise HTTPException(status_code=400, detail="Suppression impossible : ce client a une proposition commerciale. Passez la fiche en statut ARCHIVE.")
    for owned in (CrmContact, CrmActivity, CrmTask, CrmReclamation):
        db.query(owned).filter(owned.third_party_id == party.id).delete()
    db.delete(party)
    db.commit()


# --- Contacts ---
def contact_out(contact: CrmContact) -> dict:
    return {k: getattr(contact, k) for k in ("id", "name", "role", "email", "phone", "main")}


def list_contacts(db: Session, company_id: int, client_id: int) -> List[dict]:
    rows = db.query(CrmContact).filter(CrmContact.company_id == company_id, CrmContact.third_party_id == client_id)
    return [contact_out(c) for c in sorted(rows, key=lambda c: (not c.main, _norm(c.name)))]


def _find_contact(db: Session, company_id: int, client_id: int, contact_id: int) -> CrmContact:
    contact = (
        db.query(CrmContact)
        .filter(CrmContact.id == contact_id, CrmContact.company_id == company_id, CrmContact.third_party_id == client_id)
        .first()
    )
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact introuvable.")
    return contact


def save_contact(db: Session, company_id: int, client_id: int, fields: Dict, contact_id: int | None = None) -> dict:
    find_client(db, company_id, client_id)
    if contact_id is None:
        contact = CrmContact(company_id=company_id, third_party_id=client_id)
        db.add(contact)
    else:
        contact = _find_contact(db, company_id, client_id, contact_id)
    if fields["main"]:
        db.query(CrmContact).filter(CrmContact.company_id == company_id, CrmContact.third_party_id == client_id).update({"main": False})
    for key, value in fields.items():
        setattr(contact, key, value)
    db.commit()
    return contact_out(contact)


def delete_contact(db: Session, company_id: int, client_id: int, contact_id: int) -> None:
    db.delete(_find_contact(db, company_id, client_id, contact_id))
    db.commit()


# --- Catalogue ---
def item_out(item: CrmCatalogItem) -> dict:
    return {k: getattr(item, k) for k in ("id", "reference", "designation", "unit", "price_ht", "tva_rate", "account_num", "active")}


def list_items(db: Session, company_id: int, active_only: bool = False) -> List[dict]:
    rows = db.query(CrmCatalogItem).filter(CrmCatalogItem.company_id == company_id)
    if active_only:
        rows = rows.filter(CrmCatalogItem.active.is_(True))
    return [item_out(i) for i in sorted(rows, key=lambda i: _norm(i.designation))]


def _find_item(db: Session, company_id: int, item_id: int) -> CrmCatalogItem:
    item = db.query(CrmCatalogItem).filter(CrmCatalogItem.id == item_id, CrmCatalogItem.company_id == company_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Article introuvable.")
    return item


def save_item(db: Session, company_id: int, fields: dict, item_id: int | None = None) -> dict:
    take_write_lock(db, company_id)
    item = _find_item(db, company_id, item_id) if item_id is not None else CrmCatalogItem(company_id=company_id)
    if fields["reference"]:
        twin = db.query(CrmCatalogItem).filter(CrmCatalogItem.company_id == company_id, CrmCatalogItem.reference == fields["reference"]).first()
        if twin is not None and twin.id != item_id:
            raise HTTPException(status_code=409, detail=f"La référence {twin.reference} est déjà celle de « {twin.designation} ».")
    for key, value in fields.items():
        setattr(item, key, value)
    db.add(item)
    db.commit()
    return item_out(item)


def delete_item(db: Session, company_id: int, item_id: int) -> None:
    db.delete(_find_item(db, company_id, item_id))
    db.commit()


# --- Affaires (opportunités) et devis ---
def _find_deal(db: Session, company_id: int, deal_id: int) -> CrmOpportunity:
    deal = db.query(CrmOpportunity).filter(CrmOpportunity.id == deal_id, CrmOpportunity.company_id == company_id).first()
    if deal is None:
        raise HTTPException(status_code=404, detail="Affaire introuvable.")
    return deal


def _prospect_of_client(db: Session, company_id: int, client_id: int) -> CrmProspect:
    """Une opportunité s'appuie sur un prospect : pour un client déjà connu, c'est un prospect converti d'office."""
    party = find_client(db, company_id, client_id)
    prospect = db.query(CrmProspect).filter(CrmProspect.company_id == company_id, CrmProspect.converted_third_party_id == client_id).first()
    if prospect is None:
        prospect = CrmProspect(
            company_id=company_id, raison_sociale=party.name, siren=party.siren or "", ville=party.city or "", statut="converti",
            converted_third_party_id=client_id,
        )
        db.add(prospect)
        db.flush()
    return prospect


def create_deal(
    db: Session, company_id: int, *, title: str, amount_ht: float, expected_on: date | None, client_id: int | None, prospect: dict | None,
    stage_id: int | None,
) -> int:
    stages = ensure_default_stages(db, company_id)
    stage = next((s for s in stages if s.id == stage_id), None) if stage_id else stages[0]
    if stage is None:
        raise HTTPException(status_code=404, detail="Étape introuvable.")
    if client_id:
        customer = _prospect_of_client(db, company_id, client_id)
    else:
        customer = CrmProspect(
            company_id=company_id, raison_sociale=prospect["name"], contact_nom=prospect["contact"], contact_email=prospect["email"],
            email=prospect["email"], telephone=prospect["phone"], adresse=prospect["address"], code_postal=prospect["postal_code"], ville=prospect["city"],
        )
        db.add(customer)
        db.flush()
    deal = CrmOpportunity(
        company_id=company_id, prospect_id=customer.id, stage_id=stage.id, titre=title, montant_ht=round(amount_ht, 2), probabilite=stage.probabilite,
        date_prevue=expected_on,
    )
    db.add(deal)
    db.flush()
    db.add(CrmOpportunityHistory(opportunity_id=deal.id, stage_after_id=stage.id, actor_name=current_actor_name()))
    db.commit()
    return deal.id


def update_deal(db: Session, company_id: int, deal_id: int, *, title: str, amount_ht: float, expected_on: date | None) -> None:
    deal = _find_deal(db, company_id, deal_id)
    deal.titre, deal.montant_ht, deal.date_prevue = title, round(amount_ht, 2), expected_on
    db.commit()


def delete_deal(db: Session, company_id: int, deal_id: int) -> None:
    """Ses devis restent dans la facturation : ils sont numérotés."""
    deal = _find_deal(db, company_id, deal_id)
    for attached in (CrmOpportunityHistory, CrmOpportunityQuote):
        db.query(attached).filter(attached.opportunity_id == deal_id).delete()
    db.delete(deal)
    db.commit()


def quote_out(doc: CommercialDoc) -> dict:
    return {
        "id": doc.id, "doc_number": doc.doc_number, "status": doc.status, "issue_date": str(doc.issue_date), "valid_until": str(doc.due_date),
        "amount_ht": doc.amount_ht, "amount_ttc": doc.amount_ttc,
    }


def _quotes_of(db: Session, company_id: int, deal_id: int | None = None) -> List[tuple]:
    rows = db.query(CrmOpportunityQuote, CommercialDoc).join(CommercialDoc, CommercialDoc.id == CrmOpportunityQuote.doc_id).filter(CrmOpportunityQuote.company_id == company_id)
    if deal_id is not None:
        rows = rows.filter(CrmOpportunityQuote.opportunity_id == deal_id)
    return rows.order_by(CrmOpportunityQuote.id).all()


def deal_board(db: Session, company_id: int) -> dict:
    overview = get_pipeline_overview(db, company_id)
    customers = dict(db.query(CrmProspect.id, CrmProspect.converted_third_party_id).filter(CrmProspect.company_id == company_id))
    quotes: Dict[int, list] = {}
    for link, doc in _quotes_of(db, company_id):
        quotes.setdefault(link.opportunity_id, []).append((link, doc))

    def deal_out(o: dict) -> dict:
        mine = quotes.get(o["id"], [])
        reasons = [link.refusal_reason for link, _doc in mine if link.refusal_reason]
        return {
            "id": o["id"], "title": o["titre"], "customer": o["prospect_name"], "client_id": customers.get(o["prospect_id"]), "stage_id": o["stage_id"],
            "amount_ht": o["montant_ht"], "weighted_ht": o["montant_pondere"], "probability": o["probabilite"], "expected_on": o["date_prevue"],
            "quotes": [quote_out(doc) for _link, doc in mine], "lost_reason": reasons[-1] if reasons and o["stage_nature"] == "perdue" else "",
        }

    totals = overview["kpis"]
    return {
        "stages": overview["stages"],
        "columns": [
            {"stage": c["stage"], "amount_ht": c["montant"], "weighted_ht": c["pondere"], "deals": [deal_out(o) for o in c["opportunities"]]}
            for c in overview["colonnes"]
        ],
        "totals": {
            "open_count": totals["en_cours_nombre"], "open_ht": totals["en_cours_montant"], "weighted_ht": totals["en_cours_pondere"],
            "won_count": totals["gagnees_nombre"], "lost_count": totals["perdues_nombre"], "success_rate": totals["taux_conversion"],
        },
    }


def _client_of_deal(db: Session, company_id: int, deal: CrmOpportunity) -> int:
    """Un devis s'adresse à un client : le premier crée la fiche du nouveau contact."""
    prospect = db.get(CrmProspect, deal.prospect_id)
    if prospect.converted_third_party_id:
        return prospect.converted_third_party_id
    done = convert_prospect_to_client(db, company_id, prospect.id, actor=current_actor_name())
    if done["created"] and prospect.contact_nom:
        db.add(CrmContact(company_id=company_id, third_party_id=done["third_party_id"], name=prospect.contact_nom, email=prospect.contact_email or "", phone=prospect.telephone or "", main=True))
        db.commit()
    return done["third_party_id"]


def open_year(db: Session, company_id: int, day: date, purpose: str = "de faire un devis") -> FiscalYear:
    year = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.start_date <= day, FiscalYear.end_date >= day, FiscalYear.is_closed.is_(False))
        .first()
    )
    if year is None:
        raise HTTPException(status_code=409, detail=f"Aucun exercice ouvert au {day:%d/%m/%Y} : ouvrez-le avant {purpose}.")
    return year


def _advance_to_quote_sent(db: Session, deal: CrmOpportunity) -> None:
    """Avance l'affaire à « Devis remis », sans jamais la faire reculer. Étape renommée ou retirée : l'affaire reste où elle est."""
    stages = {s.id: s for s in ensure_default_stages(db, deal.company_id)}
    here = stages.get(deal.stage_id)
    target = next((s for s in stages.values() if s.nom == QUOTE_SENT_STAGE and s.active and s.nature == "en_cours"), None)
    if here and target and here.nature == "en_cours" and here.ordre < target.ordre:
        move_opportunity_stage(db, deal.company_id, deal.id, target.id, actor=current_actor_name())


def quote_deal(db: Session, company_id: int, deal_id: int, *, lines: list, issue_date: date | None, validity_days: int, subject: str) -> dict:
    deal = _find_deal(db, company_id, deal_id)
    day = issue_date or date.today()
    year = open_year(db, company_id, day)
    doc = create_document(
        db, company_id, fiscal_year_id=year.id, third_party_id=_client_of_deal(db, company_id, deal), doc_type="DEVIS", doc_number="", issue_date=day,
        due_date=day + timedelta(days=validity_days), description=subject or deal.titre, lines=lines,
    )
    db.add(CrmOpportunityQuote(company_id=company_id, opportunity_id=deal_id, doc_id=doc.id))
    deal.montant_ht = doc.amount_ht
    _advance_to_quote_sent(db, deal)
    db.commit()
    return quote_out(doc)


def find_quote(db: Session, company_id: int, doc_id: int) -> CommercialDoc:
    quote = db.query(CommercialDoc).filter(CommercialDoc.id == doc_id, CommercialDoc.company_id == company_id, CommercialDoc.doc_type == "DEVIS").first()
    if quote is None:
        raise HTTPException(status_code=404, detail="Devis introuvable.")
    return quote


def _deal_link(db: Session, company_id: int, doc_id: int) -> CrmOpportunityQuote | None:
    return db.query(CrmOpportunityQuote).filter(CrmOpportunityQuote.doc_id == doc_id, CrmOpportunityQuote.company_id == company_id).first()


def _close_deal(db: Session, deal: CrmOpportunity, outcome: str, amount_ht: float) -> None:
    deal.montant_ht = amount_ht
    stage = next((s for s in ensure_default_stages(db, deal.company_id) if s.nature == outcome and s.active), None)
    if stage is not None and stage.id != deal.stage_id:
        move_opportunity_stage(db, deal.company_id, deal.id, stage.id, actor=current_actor_name())


def win_deal_of_quote(db: Session, company_id: int, doc_id: int) -> None:
    """Facturer un devis, même sans avoir noté l'accord du client, gagne son affaire."""
    link = _deal_link(db, company_id, doc_id)
    if link is not None:
        _close_deal(db, _find_deal(db, company_id, link.opportunity_id), "gagnee", find_quote(db, company_id, doc_id).amount_ht)
        db.commit()


def quote_pdf(db: Session, company_id: int, doc_id: int) -> tuple[str, bytes]:
    quote = find_quote(db, company_id, doc_id)
    return quote.doc_number, build_quote_pdf(db.get(Company, company_id), db.get(ThirdParty, quote.third_party_id), quote, doc_lines(db, [quote])[quote.id], get_logo(db, company_id))


def decide_quote(db: Session, company_id: int, doc_id: int, accepted: bool, reason: str = "") -> dict:
    """Réponse du client. Accepté, l'affaire est gagnée ; refusé, elle est perdue si aucun autre devis n'attend."""
    take_write_lock(db, company_id)
    quote = find_quote(db, company_id, doc_id)
    if quote.status == "CONVERTI" or (not accepted and invoices_of_quote(db, quote, "ACOMPTE")):
        raise HTTPException(status_code=409, detail=f"Le devis {quote.doc_number} est déjà facturé : sa réponse ne change plus.")
    quote.status = "ACCEPTE" if accepted else "REFUSE"
    link = _deal_link(db, company_id, doc_id)
    if link is not None:
        link.refusal_reason = "" if accepted else reason
        deal = _find_deal(db, company_id, link.opportunity_id)
        if accepted:
            _close_deal(db, deal, "gagnee", quote.amount_ht)
        elif all(doc.status == "REFUSE" for _link, doc in _quotes_of(db, company_id, deal.id)):
            _close_deal(db, deal, "perdue", quote.amount_ht)
    db.commit()
    return quote_out(quote)
