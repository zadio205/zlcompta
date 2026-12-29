"""CRM d'une TPE ou PME, sans cabinet : clients, catalogue, affaires, devis et relances."""
import re
from datetime import date, timedelta
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy.orm import Session

from ..actor import current_actor_name
from ..database import get_db
from ..models import Company
from ..schemas import ApiModel, InvoiceLineIn
from ..services import achats
from ..services import crm_entreprise as crm
from ..services import crm_suivi as suivi
from ..services import logo as logos
from ..services.crm_mzc import move_opportunity_stage


def _known_dossier(company_id: int, db: Session = Depends(get_db)) -> None:
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")


router = APIRouter(prefix="/api/companies/{company_id}/entreprise", tags=["CRM TPE/PME"], dependencies=[Depends(_known_dossier)])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=150)]


# --- Logo ---
@router.get("/logo")
def logo(company_id: int, db: Session = Depends(get_db)):
    content = logos.get_logo(db, company_id)
    if content is None:
        return Response(status_code=204)
    return Response(content, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.put("/logo")
def new_logo(company_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    logos.save_logo(db, company_id, file.file.read(logos.MAX_BYTES + 1))
    return {"saved": True}


@router.delete("/logo")
def remove_logo(company_id: int, db: Session = Depends(get_db)):
    logos.delete_logo(db, company_id)
    return {"deleted": True}


# --- Clients et contacts ---
class ClientIn(ApiModel):
    name: Name
    siren: Short = ""
    tva_intracom: str = Field(default="", max_length=20)
    address: str = Field(default="", max_length=250)
    postal_code: str = Field(default="", max_length=15)
    city: str = Field(default="", max_length=100)
    country: str = Field(default="France", max_length=60)
    email: Short = ""
    phone: str = Field(default="", max_length=40)
    payment_terms_days: int = Field(default=30, ge=0, le=120)
    status: Literal["ACTIF", "BLOQUE", "ARCHIVE"] = "ACTIF"
    notes: str = Field(default="", max_length=5000)
    consumer: bool = False
    # SIREN, SIREN_SUFFIXE, SIREN_SIRET ou SIREN_SIRET_CODE
    electronic_address: str = Field(default="", pattern=r"^(\d{9}(_[A-Za-z0-9_]{1,100})?)?$")


class ContactIn(ApiModel):
    name: Name
    role: str = Field(default="", max_length=100)
    email: Short = ""
    phone: str = Field(default="", max_length=40)
    main: bool = False


@router.get("/clients")
def clients(company_id: int, search: str = "", db: Session = Depends(get_db)):
    return crm.list_clients(db, company_id, search)


@router.post("/clients")
def new_client(company_id: int, payload: ClientIn, db: Session = Depends(get_db)):
    return crm.client_out(crm.create_client(db, company_id, payload.model_dump()))


@router.get("/clients/{client_id}")
def client_file(company_id: int, client_id: int, db: Session = Depends(get_db)):
    return suivi.client_file(db, company_id, client_id)


@router.put("/clients/{client_id}")
def edit_client(company_id: int, client_id: int, payload: ClientIn, db: Session = Depends(get_db)):
    return crm.client_out(crm.update_client(db, company_id, client_id, payload.model_dump()))


@router.delete("/clients/{client_id}")
def remove_client(company_id: int, client_id: int, db: Session = Depends(get_db)):
    crm.delete_party(db, crm.find_client(db, company_id, client_id))
    return {"deleted": True}


@router.post("/clients/{client_id}/contacts")
def new_contact(company_id: int, client_id: int, payload: ContactIn, db: Session = Depends(get_db)):
    return crm.save_contact(db, company_id, client_id, payload.model_dump())


@router.put("/clients/{client_id}/contacts/{contact_id}")
def edit_contact(company_id: int, client_id: int, contact_id: int, payload: ContactIn, db: Session = Depends(get_db)):
    return crm.save_contact(db, company_id, client_id, payload.model_dump(), contact_id)


@router.delete("/clients/{client_id}/contacts/{contact_id}")
def remove_contact(company_id: int, client_id: int, contact_id: int, db: Session = Depends(get_db)):
    crm.delete_contact(db, company_id, client_id, contact_id)
    return {"deleted": True}


# --- Catalogue ---
class ItemIn(ApiModel):
    reference: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] = ""
    designation: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    unit: str = Field(default="", max_length=30)
    price_ht: float = Field(ge=0, lt=1e9)
    tva_rate: float = Field(default=20.0, ge=0, lt=100)
    account_num: str = Field(default="", pattern=r"^(70\d{1,8})?$")
    active: bool = True


@router.get("/catalogue")
def catalogue(company_id: int, active_only: bool = False, db: Session = Depends(get_db)):
    return crm.list_items(db, company_id, active_only)


@router.post("/catalogue")
def new_item(company_id: int, payload: ItemIn, db: Session = Depends(get_db)):
    return crm.save_item(db, company_id, payload.model_dump())


@router.put("/catalogue/{item_id}")
def edit_item(company_id: int, item_id: int, payload: ItemIn, db: Session = Depends(get_db)):
    return crm.save_item(db, company_id, payload.model_dump(), item_id)


@router.delete("/catalogue/{item_id}")
def remove_item(company_id: int, item_id: int, db: Session = Depends(get_db)):
    crm.delete_item(db, company_id, item_id)
    return {"deleted": True}


# --- Affaires et devis ---
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class NewCustomerIn(ApiModel):
    name: Name
    contact: Short = ""
    email: Short = ""
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=250)
    postal_code: str = Field(default="", max_length=15)
    city: str = Field(default="", max_length=100)


class DealEditIn(ApiModel):
    title: Title
    amount_ht: float = Field(default=0, ge=0, lt=1e9)
    expected_on: Optional[date] = None


class DealIn(DealEditIn):
    client_id: Optional[int] = None
    prospect: Optional[NewCustomerIn] = None
    stage_id: Optional[int] = None

    @model_validator(mode="after")
    def _one_customer(self):
        if (self.client_id is None) == (self.prospect is None):
            raise ValueError("Choisissez un client, ou saisissez un nouveau contact.")
        return self


class StageIn(ApiModel):
    stage_id: int


class QuoteIn(ApiModel):
    lines: List[InvoiceLineIn] = Field(min_length=1, max_length=200)
    issue_date: Optional[date] = None
    validity_days: int = Field(default=30, ge=1, le=365)
    subject: str = Field(default="", max_length=250)


class DecisionIn(ApiModel):
    accepted: bool
    reason: str = Field(default="", max_length=250)


@router.get("/affaires")
def deals(company_id: int, db: Session = Depends(get_db)):
    return crm.deal_board(db, company_id)


@router.post("/affaires")
def new_deal(company_id: int, payload: DealIn, db: Session = Depends(get_db)):
    return {"id": crm.create_deal(db, company_id, **payload.model_dump())}


@router.put("/affaires/{deal_id}")
def edit_deal(company_id: int, deal_id: int, payload: DealEditIn, db: Session = Depends(get_db)):
    crm.update_deal(db, company_id, deal_id, **payload.model_dump())
    return {"id": deal_id}


@router.delete("/affaires/{deal_id}")
def remove_deal(company_id: int, deal_id: int, db: Session = Depends(get_db)):
    crm.delete_deal(db, company_id, deal_id)
    return {"deleted": True}


@router.post("/affaires/{deal_id}/etape")
def move_deal(company_id: int, deal_id: int, payload: StageIn, db: Session = Depends(get_db)):
    move_opportunity_stage(db, company_id, deal_id, payload.stage_id, actor=current_actor_name())
    return {"id": deal_id}


@router.post("/affaires/{deal_id}/devis")
def quote_deal(company_id: int, deal_id: int, payload: QuoteIn, db: Session = Depends(get_db)):
    return crm.quote_deal(db, company_id, deal_id, lines=payload.lines, **payload.model_dump(exclude={"lines"}))


@router.post("/devis/{doc_id}/decision")
def decide_quote(company_id: int, doc_id: int, payload: DecisionIn, db: Session = Depends(get_db)):
    return crm.decide_quote(db, company_id, doc_id, payload.accepted, payload.reason.strip())


@router.get("/devis/{doc_id}/pdf")
def quote_pdf(company_id: int, doc_id: int, db: Session = Depends(get_db)):
    number, content = crm.quote_pdf(db, company_id, doc_id)
    return Response(content, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{re.sub(r"[^A-Za-z0-9._-]", "-", number)}.pdf"'})


# --- Factures d'achat ---
class SupplierIn(ApiModel):
    name: Name
    siren: Short = ""
    email: Short = ""
    phone: str = Field(default="", max_length=40)
    payment_terms_days: int = Field(default=30, ge=0, le=120)


class PurchaseIn(ApiModel):
    supplier_id: Optional[int] = None
    supplier: Optional[SupplierIn] = None
    number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    issue_date: date
    due_date: Optional[date] = None  # vide : délai de paiement du fournisseur
    amount_ht: float = Field(ge=0.01, lt=1e9)
    tva_rate: float = Field(default=20.0, ge=0, le=20)
    amount_tva: Optional[float] = Field(default=None, ge=0, lt=1e9)  # celle écrite sur la facture, si elle diffère du calcul
    nature: Literal[tuple(achats.NATURES)] = "AUTRE"
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=250)] = ""

    @model_validator(mode="after")
    def _one_supplier(self):
        if (self.supplier_id is None) == (self.supplier is None):
            raise ValueError("Choisissez un fournisseur, ou saisissez-en un nouveau.")
        return self


class PaymentIn(ApiModel):
    paid_on: date
    method: Literal[achats.METHODS] = "VIREMENT"


@router.get("/fournisseurs")
def suppliers(company_id: int, db: Session = Depends(get_db)):
    return achats.list_suppliers(db, company_id)


@router.get("/achats")
def purchases(company_id: int, status: Literal["", "A_PAYER", "EN_RETARD", "PAYEE"] = "", search: str = "", db: Session = Depends(get_db)):
    return achats.list_purchases(db, company_id, status, search)


@router.post("/achats")
def new_purchase(company_id: int, payload: PurchaseIn, db: Session = Depends(get_db)):
    return achats.create_purchase(db, company_id, payload.model_dump())


@router.post("/achats/lecture")
def read_purchase_file(company_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Lit une facture reçue pour préremplir le formulaire, sans rien enregistrer."""
    return achats.read_file(db, company_id, file.file.read(achats.MAX_FILE_BYTES + 1))


@router.put("/achats/{purchase_id}")
def edit_purchase(company_id: int, purchase_id: int, payload: PurchaseIn, db: Session = Depends(get_db)):
    return achats.update_purchase(db, company_id, purchase_id, payload.model_dump())


@router.delete("/achats/{purchase_id}")
def remove_purchase(company_id: int, purchase_id: int, db: Session = Depends(get_db)):
    achats.delete_purchase(db, company_id, purchase_id)
    return {"deleted": True}


@router.post("/achats/{purchase_id}/paiement")
def pay_purchase(company_id: int, purchase_id: int, payload: PaymentIn, db: Session = Depends(get_db)):
    return achats.pay_purchase(db, company_id, purchase_id, payload.paid_on, payload.method)


@router.delete("/achats/{purchase_id}/paiement")
def undo_payment(company_id: int, purchase_id: int, db: Session = Depends(get_db)):
    return achats.undo_payment(db, company_id, purchase_id)


@router.put("/achats/{purchase_id}/piece")
def attach_purchase_file(company_id: int, purchase_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    return achats.attach_file(db, company_id, purchase_id, file.filename or "facture", file.file.read(achats.MAX_FILE_BYTES + 1))


# --- Relances, agenda et tableau de bord ---
class ReminderIn(ApiModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]


@router.get("/relances")
def reminders(company_id: int, db: Session = Depends(get_db)):
    return suivi.list_reminders(db, company_id)


@router.post("/relances/{doc_id}")
def note_reminder(company_id: int, doc_id: int, payload: ReminderIn, db: Session = Depends(get_db)):
    return suivi.note_reminder(db, company_id, doc_id, payload.message)


@router.get("/agenda")
def agenda(company_id: int, start: date, end: date, db: Session = Depends(get_db)):
    if not start <= end <= start + timedelta(days=366):
        raise HTTPException(status_code=422, detail="Choisissez une période d'un an au plus.")
    return suivi.agenda(db, company_id, start, end)


@router.get("/tableau-de-bord")
def dashboard(company_id: int, db: Session = Depends(get_db)):
    return suivi.dashboard(db, company_id)
