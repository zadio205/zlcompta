"""
Facture électronique d'une TPE ou PME, par la plateforme agréée Super PDP : envoi des ventes, réception des achats, statuts.

- Rien ne part sans une décision : un clic sur la facture, ou l'envoi automatique, arrêté au départ.
- Une facture partie ne part pas deux fois. Une réponse perdue se retrouve en relisant la liste de la plateforme, de même que les
  envois faits après une sauvegarde restaurée.
- La lecture reprend après le dernier numéro vu dans les listes, jamais après celui d'un envoi : une facture reçue entre-temps serait perdue.
- Le compte est celui de l'entreprise. Ses identifiants d'application restent chiffrés sur ce poste.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import DATA_DIR, SessionLocal, take_write_lock
from ..models import CommercialDoc, Company, ElectronicInvoice, ElectronicInvoiceEvent, FacturXInvoice, FiscalYear, GedDocument, PurchaseInvoice, ThirdParty
from ..secret_store import UnreadableSecret, decrypt_secret, encrypt_secret, write_private
from . import achats
from .cii import CREDIT_NOTE_CODES
from .crm_billing import _country_code
from .facturx import addressed_xml
from .ged_ocr import save_ged_document
from .logo import get_logo
from .paf import append_audit_block
from .pdf_engine import build_facturx_hybrid_pdf
from .storage import resolve_ged_path
from .superpdp import AccessRemoved, Refused, SuperPdp, Unreachable, event_reason, invoice_summary
from .usage import ENTREPRISE, get_usage

logger = logging.getLogger("zlcompta.facture_electronique")

VENTE, ACHAT = "VENTE", "ACHAT"
_FILE = DATA_DIR / "superpdp.json"
_LOST_AFTER = timedelta(minutes=10)  # un envoi sans réponse, absent de la liste après ce délai, n'est jamais arrivé
_SHOWN = 200

# --- Statuts ---------------------------------------------------------------------------------
ENVOI, ERREUR, DEPOSEE, RECUE, REJETEE, REFUSEE, LITIGE, ENCAISSEE = "ENVOI", "ERREUR", "DEPOSEE", "RECUE", "REJETEE", "REFUSEE", "LITIGE", "ENCAISSEE"
_STATUS = {
    "api:uploaded": DEPOSEE, "api:validated": DEPOSEE, "api:sent": DEPOSEE, "api:received": RECUE, "api:acknowledged": RECUE, "api:accepted": RECUE,
    "api:invalid": REJETEE, "api:rejected": REJETEE, "fr:200": DEPOSEE, "fr:201": DEPOSEE, "fr:202": RECUE, "fr:203": RECUE, "fr:204": "PRISE_EN_CHARGE",
    "fr:205": "APPROUVEE", "fr:206": "APPROUVEE_EN_PARTIE", "fr:207": LITIGE, "fr:208": "SUSPENDUE", "fr:209": "COMPLETEE", "fr:210": REFUSEE,
    "fr:211": "PAIEMENT_ANNONCE", "fr:212": ENCAISSEE, "fr:213": REJETEE, "fr:501": REJETEE,
}
_TO_FIX = (ERREUR, REJETEE, REFUSEE)
_CAN_RESEND = (ERREUR, REJETEE)  # une facture refusée par le client a bien été émise : elle s'annule par un avoir

# Motifs admis par la norme AFNOR XP Z12-012. Un désaccord sur le contenu se conteste, il ne justifie pas un refus.
REFUSAL_REASONS = {
    "DOUBLON": "Facture reçue en double", "DOUBLE_FACT": "Prestation déjà facturée", "TRANSAC_INC": "Commande ou prestation inconnue", "EMMET_INC": "Fournisseur inconnu",
    "DEST_ERR": "Facture destinée à une autre entreprise", "CONTRAT_TERM": "Contrat terminé", "CMD_ERR": "Numéro de commande faux ou absent",
    "REF_CT_ABSENT": "Référence du contrat absente", "ADR_ERR": "Adresse de facturation fausse", "TX_TVA_ERR": "Taux de TVA faux", "MONTANTTOTAL_ERR": "Montant total faux",
    "CALCUL_ERR": "Erreur de calcul", "NON_CONFORME": "Mention obligatoire absente",
}
DISPUTE_REASONS = {
    "PU_ERR": "Prix différent de celui convenu", "QTE_ERR": "Quantité fausse", "REM_ERR": "Remise oubliée ou fausse", "ART_ERR": "Article ou prestation faux",
    "LIVR_INCOMP": "Livraison incomplète", "QUALITE_ERR": "Qualité insuffisante", "TX_TVA_ERR": "Taux de TVA faux", "MODPAI_ERR": "Conditions de paiement fausses",
    "COORD_BANC_ERR": "Coordonnées bancaires fausses", "AUTRE": "Autre désaccord",
}
_REASONS = {**DISPUTE_REASONS, **REFUSAL_REASONS, "SIRET_ERR": "SIRET faux ou absent", "JUSTIF_ABS": "Justificatif absent", "REF_ERR": "Référence fausse", "CODE_ROUTAGE_ERR": "Code de routage faux ou absent"}


# --- Liaison enregistrée sur ce poste ----------------------------------------------------------
_file_lock = threading.RLock()
_REMOVED = "Super PDP ne reconnaît plus vos identifiants. Créez-en de nouveaux dans votre compte Super PDP, puis reliez-le de nouveau."


def _load() -> Optional[dict]:
    with _file_lock:
        try:
            link = json.loads(_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            link["secret"] = json.loads(decrypt_secret(link["secret"]))
        except (ValueError, KeyError, TypeError, UnreadableSecret):  # clé de ce poste changée
            link.update(secret={}, removed=True, problem=_REMOVED)
        return link


def _store(link: dict) -> None:
    with _file_lock:
        write_private(_FILE, json.dumps({**link, "secret": encrypt_secret(json.dumps(link["secret"]))}, ensure_ascii=False))


def _update(link_id: str, **changes) -> None:
    """Ne touche que ces valeurs : un réglage changé pendant un échange n'est pas écrasé, une liaison retirée ne revient pas."""
    with _file_lock:
        link = _load()
        if link and link["id"] == link_id:
            _store({**link, **changes})


def _link_of(company: Company) -> Optional[dict]:
    """Le SIREN est comparé : après une restauration, le même numéro de dossier peut désigner une autre entreprise."""
    link = _load()
    return link if link and (link["company_id"], link["siren"]) == (company.id, company.siren) else None


def _needed(db: Session, company_id: int) -> dict:
    link = _link_of(db.get(Company, company_id))
    if link is None:
        raise HTTPException(status_code=409, detail="Reliez d'abord votre compte Super PDP.")
    if link["removed"]:
        raise HTTPException(status_code=409, detail=_REMOVED)
    return link


def _open(link: dict) -> SuperPdp:
    return SuperPdp(link["secret"]["client_id"], link["secret"]["client_secret"])


@contextmanager
def _explained(removed_status: int = 409):
    try:
        yield
    except AccessRemoved as exc:
        raise HTTPException(status_code=removed_status, detail=str(exc)) from None
    except Unreachable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except Refused as exc:
        raise HTTPException(status_code=400, detail=f"Super PDP a refusé : {exc}" if exc.status not in (403, 429) else str(exc)) from None


def _facts(platform: SuperPdp) -> dict:
    """Ce que l'écran montre du compte. L'adresse d'envoi est celle de réception, ou le numéro de l'entreprise."""
    account = platform.account()
    addresses = platform.reception_addresses()
    own = account["number"]
    return {
        "account": f"{account['env']}:{account['id']}", "env": account["env"], "account_name": account["formal_name"], "number": own,
        "address": own if own in addresses or not addresses else addresses[0], "reception_open": bool(addresses), "vat_regime_missing": not account["vat_regime"],
    }


def connect(db: Session, company_id: int, client_id: str, client_secret: str) -> dict:
    company = db.get(Company, company_id)
    company_id, siren, name = company.id, company.siren, company.name
    db.commit()  # rien ne reste ouvert en base pendant l'échange
    with _explained(removed_status=400), SuperPdp(client_id, client_secret) as platform:
        facts = _facts(platform)
    if facts["env"] == "production" and facts["number"] != siren:
        raise HTTPException(
            status_code=400, detail=f"Ce compte Super PDP est celui de {facts['account_name']} (SIREN {facts['number']}), pas de {name} (SIREN {siren or 'à compléter'})."
        )
    with _file_lock:
        former = _load()
        same = former and (former["company_id"], former["siren"], former["account"]) == (company_id, siren, facts["account"])
        kept = {k: former[k] for k in ("auto", "since", "last_success_at")} if same else {"auto": False, "since": date.today().isoformat(), "last_success_at": None}
        _store({
            **kept, **facts, "id": secrets.token_hex(8), "company_id": company_id, "siren": siren,
            "secret": {"client_id": client_id, "client_secret": client_secret}, "problem": "", "removed": False,
        })
    wake()
    return state(db, company_id)


def configure(db: Session, company_id: int, *, auto: bool, since: date) -> dict:
    _update(_needed(db, company_id)["id"], auto=auto, since=since.isoformat())
    wake()
    return state(db, company_id)


def disconnect(db: Session, company_id: int) -> dict:
    """Oublie les identifiants. Le compte Super PDP et l'historique des envois restent."""
    if _link_of(db.get(Company, company_id)):
        with _file_lock:
            _FILE.unlink(missing_ok=True)
    return state(db, company_id)


# --- Ventes à envoyer --------------------------------------------------------------------------
@dataclass(frozen=True)
class Outgoing:
    invoice: FacturXInvoice
    client: Optional[ThirdParty]
    blocker: str  # ce qui manque pour l'envoyer ; vide : elle peut partir

    def out(self) -> dict:
        i = self.invoice
        return {
            "invoice_id": i.id, "number": i.invoice_number, "party": i.counterparty_name, "client_id": self.client.id if self.client else None,
            "issue_date": i.issue_date.isoformat(), "amount_ttc": i.amount_ttc, "blocker": self.blocker,
        }


def _blocker(link: dict, invoice: FacturXInvoice, client: Optional[ThirdParty]) -> str:
    if client is None:
        return "Cette facture n'est liée à aucune fiche client."
    try:
        abroad = _country_code(client.country) != "FR"
    except HTTPException as exc:
        return exc.detail
    if abroad:
        return "Client à l'étranger : ZLCompta ne sait pas encore déclarer cette vente. Faites-le dans votre compte Super PDP."
    if client.consumer and invoice.counterparty_siren:
        return f"Cette facture porte un SIREN ({invoice.counterparty_siren}), mais la fiche du client indique un particulier."
    if client.consumer:
        return "" if client.email else "Ajoutez l'e-mail de ce particulier dans sa fiche : la norme demande une adresse."
    siren = invoice.counterparty_siren or client.siren
    if not siren:
        return "Indiquez le SIREN de ce client dans sa fiche, ou cochez « Particulier »."
    if link["env"] == "production" and client.electronic_address and not client.electronic_address.startswith(siren):
        return f"L'adresse de facturation électronique de ce client ne correspond pas au SIREN de la facture ({siren})."
    return ""


def _live(db: Session, link: dict):
    """Factures passées par ce compte, sans celles qu'un nouvel envoi a remplacées."""
    return db.query(ElectronicInvoice).filter(
        ElectronicInvoice.company_id == link["company_id"], ElectronicInvoice.account == link["account"], ElectronicInvoice.replaced.is_(False)
    )


def _waiting(db: Session, link: dict) -> List[Outgoing]:
    """Ventes datées depuis le jour choisi et jamais parties, de la plus ancienne à la plus récente."""
    company_id = link["company_id"]
    gone = {i for (i,) in _live(db, link).with_entities(ElectronicInvoice.facturx_invoice_id) if i}
    rows = db.query(FacturXInvoice).filter(
        FacturXInvoice.company_id == company_id, FacturXInvoice.direction == "SORTANTE", FacturXInvoice.issue_date >= date.fromisoformat(link["since"])
    )
    invoices = [i for i in rows.order_by(FacturXInvoice.issue_date, FacturXInvoice.id) if i.id not in gone]
    clients: Dict[str, ThirdParty] = dict(
        db.query(CommercialDoc.doc_number, ThirdParty).join(ThirdParty, ThirdParty.id == CommercialDoc.third_party_id)
        .filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_type.in_(("FACTURE", "AVOIR"))).all()
    ) if invoices else {}
    return [Outgoing(i, clients.get(i.invoice_number), _blocker(link, i, clients.get(i.invoice_number))) for i in invoices]


def _explained_refusal(message: str, address: str) -> str:
    if "directory" in message and "address" in message:
        return (
            f"L'adresse {address} est absente de l'annuaire de la facturation électronique : ce client n'a pas encore choisi sa plateforme, "
            "ou il utilise une autre adresse. Demandez-la-lui, puis notez-la dans sa fiche."
        )
    return f"Super PDP a refusé cette facture : {message}"


def _trace(db: Session, row: ElectronicInvoice) -> None:
    sent = {"facture": row.number, "client": row.party, "compte": row.account, "envoi": row.remote_id}
    append_audit_block(db, row.company_id, "FACTURE_ELECTRONIQUE", row.number, sent)


def _send_one(db: Session, link: dict, platform: SuperPdp, item: Outgoing) -> None:
    """Une facture. La ligne est enregistrée avant l'envoi : si la réponse se perd, on sait qu'il faut la rechercher."""
    invoice, client, company_id = item.invoice, item.client, link["company_id"]
    buyer = ("EM", client.email) if client.consumer else ("0225", client.electronic_address or invoice.counterparty_siren or client.siren)
    take_write_lock(db, company_id)
    if _live(db, link).filter(ElectronicInvoice.facturx_invoice_id == invoice.id).first():
        return  # partie entre-temps
    # La copie gardée par l'entreprise est exactement celle que reçoit la plateforme
    invoice.xml_payload = addressed_xml(invoice.xml_payload, seller=link["address"], buyer=buyer, buyer_siren=client.siren or "", consumer=client.consumer)
    pdf = build_facturx_hybrid_pdf(invoice.xml_payload, get_logo(db, company_id))
    row = ElectronicInvoice(
        company_id=company_id, account=link["account"], direction=VENTE, external_id=f"{invoice.invoice_number[:55]}#{secrets.token_hex(4)}", facturx_invoice_id=invoice.id,
        number=invoice.invoice_number, party=invoice.counterparty_name, issue_date=invoice.issue_date, amount_ttc=invoice.amount_ttc, status=ENVOI,
    )
    db.add(row)
    db.commit()
    try:
        row.remote_id = platform.send(pdf, row.external_id, "B2C" if client.consumer else "B2B")
    except AccessRemoved:
        db.delete(row)
        db.commit()
        raise
    except Refused as exc:
        if exc.status == 429:
            db.delete(row)
            db.commit()
            raise
        row.status, row.reason = ERREUR, _explained_refusal(str(exc), buyer[1])
    else:
        row.status = DEPOSEE
        take_write_lock(db, company_id)
        _trace(db, row)
    db.commit()


# --- Lecture de la plateforme ------------------------------------------------------------------
def _known_purchase(db: Session, company_id: int, summary: dict) -> Optional[int]:
    """Facture déjà saisie à la main : reçue une seconde fois par la plateforme, elle n'est pas à enregistrer de nouveau."""
    if not summary["siren"]:
        return None
    rows = db.query(PurchaseInvoice).join(ThirdParty, ThirdParty.id == PurchaseInvoice.third_party_id).filter(PurchaseInvoice.company_id == company_id, ThirdParty.siren == summary["siren"])
    return next((p.id for p in rows if p.number.casefold() == summary["number"].casefold()), None)


def _describe(db: Session, row: ElectronicInvoice, item: dict) -> None:
    summary = invoice_summary(item)
    if summary is None:
        return  # Super PDP n'a pas fini de la lire : au prochain passage
    amount = summary["amount_ttc"]
    if summary["type_code"] in CREDIT_NOTE_CODES and amount:
        amount = -abs(amount)
    row.number, row.party, row.amount_ttc = summary["number"], summary["party"], amount
    row.issue_date = date.fromisoformat(summary["issue_date"][:10]) if summary["issue_date"] else None
    if row.direction == ACHAT:
        row.purchase_invoice_id = row.purchase_invoice_id or _known_purchase(db, row.company_id, summary)
        row.handled = row.handled or row.purchase_invoice_id is not None
    else:
        _match_sale(db, row)


def _match_sale(db: Session, row: ElectronicInvoice) -> None:
    """Vente retrouvée chez la plateforme sans trace ici, après une restauration : le dernier envoi d'un numéro fait foi."""
    if row.facturx_invoice_id is not None or not row.number:
        return
    invoice = db.query(FacturXInvoice).filter(
        FacturXInvoice.company_id == row.company_id, FacturXInvoice.direction == "SORTANTE", FacturXInvoice.invoice_number == row.number
    ).first()
    ours = row.external_id.startswith(f"{row.number[:55]}#")
    if invoice is None or not ours and (row.issue_date, abs(row.amount_ttc or 0)) != (invoice.issue_date, abs(invoice.amount_ttc)):
        return  # facture d'un autre logiciel, qui porte le même numéro
    db.query(ElectronicInvoice).filter(
        ElectronicInvoice.company_id == row.company_id, ElectronicInvoice.account == row.account, ElectronicInvoice.facturx_invoice_id == invoice.id
    ).update({"replaced": True})
    row.facturx_invoice_id, row.party, row.issue_date, row.amount_ttc = invoice.id, invoice.counterparty_name, invoice.issue_date, invoice.amount_ttc


def _read_invoices(db: Session, link: dict, platform: SuperPdp) -> None:
    mine = db.query(ElectronicInvoice).filter(ElectronicInvoice.company_id == link["company_id"], ElectronicInvoice.account == link["account"])
    last = mine.filter(ElectronicInvoice.listed.is_(True)).with_entities(func.max(ElectronicInvoice.remote_id)).scalar() or 0
    db.commit()
    for page in platform.invoices_after(last):
        take_write_lock(db, link["company_id"])
        for item in page:
            direction, external_id = ACHAT if item["direction"] == "in" else VENTE, item.get("external_id") or ""
            row = mine.filter(ElectronicInvoice.remote_id == item["id"]).first()
            if row is None and external_id:
                row = mine.filter(ElectronicInvoice.external_id == external_id, ElectronicInvoice.remote_id.is_(None), ElectronicInvoice.status == ENVOI).first()
            if row is None:
                row = ElectronicInvoice(
                    company_id=link["company_id"], account=link["account"], direction=direction, external_id=external_id[:64], status=RECUE if direction == ACHAT else DEPOSEE,
                    sent_at=datetime.fromisoformat(item["created_at"]).replace(tzinfo=None),
                )
                db.add(row)
            found = row.status == ENVOI
            row.remote_id, row.listed = item["id"], True
            if found:  # la réponse s'était perdue
                row.status = DEPOSEE
                _trace(db, row)
            db.flush()
            if not row.number:
                _describe(db, row, item)
        db.commit()
    for row in mine.filter(ElectronicInvoice.number == "", ElectronicInvoice.remote_id.is_not(None)).all():
        item = platform.invoice(row.remote_id)
        _describe(db, row, item)
        db.commit()
    mine.filter(ElectronicInvoice.status == ENVOI, ElectronicInvoice.sent_at < datetime.utcnow() - _LOST_AFTER).delete()
    db.commit()


def _status_of(codes: List[str]) -> str:
    """Les statuts s'ajoutent sans ordre garanti. Un rejet ou un refus est définitif ; sinon, le dernier statut officiel prime."""
    known = [c for c in codes if c in _STATUS]
    for final in (REJETEE, REFUSEE):
        if any(_STATUS[c] == final for c in known):
            return final
    official = [c for c in known if c.startswith("fr:")]
    return _STATUS[(official or known)[-1]] if known else ""


def _read_events(db: Session, link: dict, platform: SuperPdp) -> None:
    rows = {
        r.remote_id: r for r in db.query(ElectronicInvoice).filter(
            ElectronicInvoice.company_id == link["company_id"], ElectronicInvoice.account == link["account"], ElectronicInvoice.listed.is_(True))
    }
    ids = [r.id for r in rows.values()]
    events = db.query(ElectronicInvoiceEvent).filter(ElectronicInvoiceEvent.company_id == link["company_id"])
    last = events.join(ElectronicInvoice, ElectronicInvoice.id == ElectronicInvoiceEvent.electronic_invoice_id).filter(
        ElectronicInvoice.account == link["account"]).with_entities(func.max(ElectronicInvoiceEvent.remote_id)).scalar() or 0
    if not ids:
        return
    db.commit()
    newest = max(rows)
    for page in platform.events_after(last):
        changed, complete = set(), True
        take_write_lock(db, link["company_id"])
        for event in page:
            row = rows.get(event["invoice_id"])
            if row is None and event["invoice_id"] > newest:  # arrivée depuis la lecture de la liste : on reprendra ici au prochain passage
                complete = False
                break
            if row is None:
                continue
            code, said = event_reason(event)
            text = " : ".join(filter(None, (_REASONS.get(code, code), said)))
            db.add(ElectronicInvoiceEvent(
                company_id=link["company_id"], electronic_invoice_id=row.id, remote_id=event["id"], code=event["status_code"][:40], reason=text,
                created_at=datetime.fromisoformat(event["created_at"]).replace(tzinfo=None),
            ))
            changed.add(row.id)
        db.flush()
        for row in (r for r in rows.values() if r.id in changed):
            history = events.filter(ElectronicInvoiceEvent.electronic_invoice_id == row.id).order_by(ElectronicInvoiceEvent.remote_id).all()
            row.status = _status_of([e.code for e in history]) or row.status
            row.reason = next((e.reason for e in reversed(history) if e.reason and _STATUS.get(e.code) == row.status), "")
        db.commit()
        if not complete:
            return


def _fetch_files(db: Session, link: dict, platform: SuperPdp) -> None:
    """Original de chaque facture reçue, gardé avec les pièces du dossier : la loi demande de le conserver."""
    missing = _live(db, link).filter(ElectronicInvoice.direction == ACHAT, ElectronicInvoice.ged_document_id.is_(None), ElectronicInvoice.number != "").all()
    typed = db.query(PurchaseInvoice.id).filter(PurchaseInvoice.id.in_([r.purchase_invoice_id for r in missing if r.purchase_invoice_id]), PurchaseInvoice.ged_document_id.is_(None))
    without_file = {i for (i,) in typed}
    for row in missing:
        if row.handled and row.purchase_invoice_id not in without_file:
            continue  # classée, puis fichier supprimé : on ne le fait pas revenir
        remote_id, name = row.remote_id, f"{row.party} {row.number}.pdf"
        db.commit()
        try:
            content = platform.pdf(remote_id)
        except Refused as exc:
            logger.warning("Fichier de la facture reçue %s non lu : %s", remote_id, exc)
            continue
        year = db.query(FiscalYear).filter(FiscalYear.company_id == row.company_id, FiscalYear.start_date <= row.issue_date, FiscalYear.end_date >= row.issue_date).first() if row.issue_date else None
        file = save_ged_document(db, row.company_id, year.id if year else None, "ANNUEL", "ACHATS", name, "application/pdf", content, run_ocr=False)
        row.ged_document_id = file.id
        if row.purchase_invoice_id in without_file:
            achats.link_file(db, row.company_id, row.purchase_invoice_id, file)
        db.commit()


def _declare(db: Session, link: dict, platform: SuperPdp) -> None:
    """Statuts qui découlent de ce que l'entreprise a noté : achat enregistré, vente réglée."""
    company_id = link["company_id"]
    paid = {n for (n,) in db.query(CommercialDoc.doc_number).filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_type == "FACTURE", CommercialDoc.status == "PAYE", CommercialDoc.amount_ttc > 0)}
    due = []
    for row in _live(db, link).filter(ElectronicInvoice.listed.is_(True), ElectronicInvoice.status.not_in(_TO_FIX)):
        code = "fr:204" if row.direction == ACHAT and row.purchase_invoice_id else "fr:212" if row.direction == VENTE and row.facturx_invoice_id and row.number in paid else ""
        if not code or row.declared == code:
            continue
        codes = {c for (c,) in db.query(ElectronicInvoiceEvent.code).filter(ElectronicInvoiceEvent.electronic_invoice_id == row.id)}
        if code not in codes and codes - {"api:uploaded"}:  # Super PDP doit d'abord l'avoir traitée
            due.append((row, code))
    for row, code in due:
        remote_id = row.remote_id
        db.commit()
        try:
            platform.declare(remote_id, code)
        except Refused as exc:
            if exc.status == 429:
                raise
            row.reason = f"Super PDP n'a pas accepté le statut {'« Encaissée »' if code == 'fr:212' else '« Prise en charge »'} : {exc}"
        row.declared = code
        db.commit()


# --- Un échange complet ------------------------------------------------------------------------
_working = threading.Lock()
_BUSY_SECONDS = 60


@contextmanager
def _alone():
    if not _working.acquire(timeout=_BUSY_SECONDS):
        raise HTTPException(status_code=409, detail="Un échange avec Super PDP est en cours : réessayez dans une minute.")
    try:
        yield
    finally:
        _working.release()


def _read_all(db: Session, link: dict, platform: SuperPdp) -> None:
    _read_invoices(db, link, platform)
    _read_events(db, link, platform)


def _exchange(db: Session, link: dict, platform: SuperPdp) -> None:
    facts = _facts(platform)
    if facts["account"] != link["account"]:
        raise AccessRemoved(_REMOVED)
    _update(link["id"], **facts)
    _read_all(db, link, platform)
    _fetch_files(db, link, platform)
    _declare(db, link, platform)
    _read_events(db, link, platform)
    for item in _waiting(db, link) if link["auto"] else ():
        now = _load()
        if _stopping.is_set() or not now or (now["id"], now["auto"], now["since"]) != (link["id"], True, link["since"]):
            return
        if not item.blocker:
            _send_one(db, link, platform, item)


def _sync(db: Session, link: dict) -> None:
    """Tout échec est noté dans la liaison, pour l'écran, et sera réessayé."""
    changes = {"problem": "", "last_success_at": f"{datetime.utcnow().isoformat(timespec='seconds')}Z"}
    try:
        with _open(link) as platform:
            _exchange(db, link, platform)
    except AccessRemoved:
        changes = {"problem": _REMOVED, "removed": True}
    except Unreachable as exc:
        changes = {"problem": str(exc)}
    except Refused as exc:
        changes = {"problem": str(exc) if exc.status in (403, 429) else f"Super PDP a refusé une demande : {exc}"}
    except (KeyError, TypeError, ValueError):
        logger.exception("Réponse inattendue de Super PDP")
        changes = {"problem": "Super PDP a envoyé une réponse inattendue."}
    finally:
        db.rollback()
        _update(link["id"], **changes)


def refresh(db: Session, company_id: int) -> dict:
    _needed(db, company_id)
    with _alone():
        _sync(db, _needed(db, company_id))
    return state(db, company_id)


def send(db: Session, company_id: int, invoice_ids: List[int]) -> dict:
    """Envoie les factures choisies. La liste de la plateforme est relue avant : aucune ne part en double."""
    with _alone():
        link = _needed(db, company_id)
        with _explained(), _open(link) as platform:
            _read_all(db, link, platform)
            ready = {o.invoice.id: o for o in _waiting(db, link)}
            chosen = [ready.get(i) for i in dict.fromkeys(invoice_ids)]
            if None in chosen:
                raise HTTPException(status_code=409, detail="Cette facture est déjà partie, ou elle n'existe plus. Actualisez la liste.")
            blocked = next((o for o in chosen if o.blocker), None)
            if blocked:
                raise HTTPException(status_code=409, detail=f"Facture {blocked.invoice.invoice_number} : {blocked.blocker}")
            for item in chosen:
                _send_one(db, link, platform, item)
    wake()
    return state(db, company_id)


# --- Gestes sur une facture --------------------------------------------------------------------
def _find(db: Session, link: dict, row_id: int, direction: str = "") -> ElectronicInvoice:
    row = _live(db, link).filter(ElectronicInvoice.id == row_id).first()
    if row is None or direction and row.direction != direction:
        raise HTTPException(status_code=404, detail="Facture introuvable.")
    return row


def send_again(db: Session, company_id: int, row_id: int) -> dict:
    """Facture rejetée ou non partie : elle redevient à envoyer, l'ancien envoi reste dans l'historique."""
    link = _needed(db, company_id)
    take_write_lock(db, company_id)
    row = _find(db, link, row_id, VENTE)
    if row.status not in _CAN_RESEND or row.facturx_invoice_id is None:
        raise HTTPException(status_code=409, detail="Cette facture a déjà été remise à votre client. Pour l'annuler, faites un avoir.")
    row.replaced = True
    db.commit()
    wake()
    return state(db, company_id)


def file_away(db: Session, company_id: int, row_id: int) -> dict:
    """Plus rien à faire sur cette facture : elle quitte les listes à traiter, sans rien dire à la plateforme."""
    row = _find(db, _needed(db, company_id), row_id)
    row.handled = True
    db.commit()
    return state(db, company_id)


def _to_book(db: Session, company_id: int, row_id: int) -> ElectronicInvoice:
    row = _find(db, _needed(db, company_id), row_id, ACHAT)
    if row.purchase_invoice_id:
        raise HTTPException(status_code=409, detail="Cette facture est déjà dans vos achats.")
    if row.status == REFUSEE:
        raise HTTPException(status_code=409, detail="Vous avez refusé cette facture.")
    if (row.amount_ttc or 0) < 0:
        raise HTTPException(status_code=409, detail="C'est un avoir : ZLCompta ne l'enregistre pas encore dans les achats. Transmettez-le à votre comptable, puis classez-le.")
    return row


def read_received(db: Session, company_id: int, row_id: int) -> dict:
    """Contenu de la facture reçue, pour préremplir l'achat."""
    row = _to_book(db, company_id, row_id)
    doc = db.get(GedDocument, row.ged_document_id) if row.ged_document_id else None
    path = resolve_ged_path(doc.file_path, company_id) if doc else None
    if path is None:
        raise HTTPException(status_code=409, detail="Le fichier de cette facture n'est pas encore arrivé. Actualisez la liste dans un instant.")
    return achats.read_file(db, company_id, path.read_bytes())


def book_received(db: Session, company_id: int, row_id: int, fields: dict) -> dict:
    """Enregistre l'achat avec son original. Le fournisseur verra « Prise en charge », sans que cela vaille accord."""
    take_write_lock(db, company_id)
    row = _to_book(db, company_id, row_id)
    purchase = achats.create_purchase(db, company_id, fields, commit=False)
    row.purchase_invoice_id, row.handled = purchase["id"], True
    if row.ged_document_id:
        achats.link_file(db, company_id, purchase["id"], db.get(GedDocument, row.ged_document_id))
    db.commit()
    wake()
    return achats.purchase_out(db, company_id, purchase["id"])


def answer_supplier(db: Session, company_id: int, row_id: int, *, refuse: bool, reason: str, comment: str) -> dict:
    """Refus, définitif, ou litige, qui laisse la facture à traiter. Le fournisseur reçoit le motif et le commentaire."""
    with _alone():
        link = _needed(db, company_id)
        row = _find(db, link, row_id, ACHAT)
        if refuse and row.purchase_invoice_id:
            raise HTTPException(status_code=409, detail="Cette facture est dans vos achats. Contestez-la, ou supprimez d'abord l'achat.")
        if row.status == REFUSEE:
            raise HTTPException(status_code=409, detail="Vous avez déjà refusé cette facture.")
        remote_id = row.remote_id
        db.commit()
        with _explained(), _open(link) as platform:
            platform.declare(remote_id, "fr:210" if refuse else "fr:207", reason, comment)
            row.status, row.reason, row.handled = REFUSEE if refuse else LITIGE, f"{_REASONS[reason]} : {comment}", refuse or row.handled
            take_write_lock(db, company_id)
            append_audit_block(db, company_id, "FACTURE_ELECTRONIQUE", row.number, {"facture": row.number, "fournisseur": row.party, "reponse": row.status, "motif": reason})
            db.commit()
    wake()
    return state(db, company_id)


# --- Écran -------------------------------------------------------------------------------------
def _handled_out(row: ElectronicInvoice) -> bool:
    return row.handled or row.direction == VENTE and row.status not in _TO_FIX


def summary(db: Session, company_id: int) -> dict:
    """Pour le tableau de bord : ce qui demande un geste de l'entreprise."""
    link = _link_of(db.get(Company, company_id))
    if link is None:
        return {"to_fix": 0, "to_handle": 0, "stopped": False}
    open_ = [r for r in _live(db, link).filter(ElectronicInvoice.handled.is_(False)) if not _handled_out(r)]
    return {"to_fix": sum(r.direction == VENTE for r in open_), "to_handle": sum(r.direction == ACHAT for r in open_), "stopped": link["removed"]}


_LINK_FIELDS = ("env", "account_name", "address", "reception_open", "vat_regime_missing", "auto", "since", "last_success_at", "problem")


def state(db: Session, company_id: int) -> dict:
    company = db.get(Company, company_id)
    link = _link_of(company)
    reasons = {"refusal_reasons": REFUSAL_REASONS, "dispute_reasons": DISPUTE_REASONS}
    if link is None:
        other = _load()
        changed = other is not None and other["company_id"] == company_id
        return {
            "linked": False, "access_removed": False, "env": "", "account_name": "", "address": "", "reception_open": False, "vat_regime_missing": False, "auto": False,
            "since": date.today().isoformat(), "last_success_at": None, "problem": "Le SIREN de votre entreprise a changé. Reliez de nouveau votre compte Super PDP." if changed else "",
            "waiting": [], "sent": [], "received": [], **reasons,
        }
    rows = sorted(_live(db, link).order_by(ElectronicInvoice.id.desc()), key=_handled_out)  # ce qui demande un geste d'abord

    def shown(direction: str) -> List[dict]:
        return [
            {
                "id": r.id, "number": r.number, "party": r.party, "issue_date": r.issue_date.isoformat() if r.issue_date else None, "amount_ttc": r.amount_ttc,
                "credit_note": (r.amount_ttc or 0) < 0, "status": r.status, "reason": r.reason, "at": f"{r.sent_at.isoformat(timespec='seconds')}Z",
                "to_handle": not _handled_out(r), "can_resend": r.direction == VENTE and r.status in _CAN_RESEND and r.facturx_invoice_id is not None,
                "facturx_id": r.facturx_invoice_id, "document_id": r.ged_document_id, "purchase_id": r.purchase_invoice_id,
            }
            for r in rows if r.direction == direction
        ][:_SHOWN]

    return {
        "linked": True, "access_removed": link["removed"], **{k: link[k] for k in _LINK_FIELDS},
        "waiting": [o.out() for o in _waiting(db, link)], "sent": shown(VENTE), "received": shown(ACHAT), **reasons,
    }


# --- En arrière-plan ---------------------------------------------------------------------------
_thread: Optional[threading.Thread] = None
_stopping, _woken = threading.Event(), threading.Event()


def wake() -> None:
    _woken.set()


def _pace() -> float:
    """Secondes entre deux passages : les statuts mettent des minutes ou des jours à changer."""
    try:
        return max(0.1, float(os.environ.get("ZLCOMPTA_SUPERPDP_SECONDES", "600")))
    except ValueError:
        return 600.0


def _pass() -> None:
    link = _load()
    if not link or link["removed"] or not _working.acquire(blocking=False):
        return
    db = SessionLocal()
    try:
        company = db.get(Company, link["company_id"])
        if company is not None and company.archived_at is None and _link_of(company) and get_usage(db) == ENTREPRISE:
            _sync(db, link)
    finally:
        db.close()
        _working.release()


def _loop() -> None:
    while not _stopping.is_set():
        _woken.clear()
        try:
            _pass()
        except Exception:
            logger.exception("Échange avec Super PDP interrompu")
        _woken.wait(_pace())


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stopping.clear()
    _thread = threading.Thread(target=_loop, name="zlcompta-superpdp", daemon=True)
    _thread.start()


def stop() -> None:
    _stopping.set()
    wake()
    if _thread:
        _thread.join(timeout=5)
        if _thread.is_alive():
            return
    _stopping.clear()


@contextmanager
def paused():
    """Pendant une restauration, aucune facture ne part ni n'arrive : le dossier change."""
    with _alone():
        yield
