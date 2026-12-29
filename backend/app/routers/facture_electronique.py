"""Version entreprise : facture électronique par la plateforme agréée Super PDP."""
from datetime import date
from typing import Annotated, List, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StringConstraints
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Company
from ..schemas import ApiModel
from ..services import e_invoicing
from ..services.usage import ENTREPRISE, get_usage
from .crm_entreprise import PurchaseIn


def _own_company(company_id: int, db: Session = Depends(get_db)) -> None:
    if get_usage(db) != ENTREPRISE:
        raise HTTPException(status_code=403, detail="La facture électronique est réservée à la version entreprise.")
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")


router = APIRouter(prefix="/api/companies/{company_id}/entreprise/facture-electronique", tags=["Facture électronique"], dependencies=[Depends(_own_company)])

Written = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ConnectIn(ApiModel):
    client_id: Written
    client_secret: Written


class SettingsIn(ApiModel):
    auto: bool
    since: date


class SendIn(ApiModel):
    invoice_ids: List[int] = Field(min_length=1, max_length=200)


class RefusalIn(ApiModel):
    reason: Literal[tuple(e_invoicing.REFUSAL_REASONS)]
    comment: Written


class DisputeIn(ApiModel):
    reason: Literal[tuple(e_invoicing.DISPUTE_REASONS)]
    comment: Written


@router.get("")
def read_state(company_id: int, db: Session = Depends(get_db)):
    return e_invoicing.state(db, company_id)


@router.post("/connexion")
def connect(company_id: int, payload: ConnectIn, db: Session = Depends(get_db)):
    return e_invoicing.connect(db, company_id, payload.client_id, payload.client_secret)


@router.put("")
def configure(company_id: int, payload: SettingsIn, db: Session = Depends(get_db)):
    return e_invoicing.configure(db, company_id, auto=payload.auto, since=payload.since)


@router.delete("")
def disconnect(company_id: int, db: Session = Depends(get_db)):
    return e_invoicing.disconnect(db, company_id)


@router.post("/actualisation")
def refresh(company_id: int, db: Session = Depends(get_db)):
    return e_invoicing.refresh(db, company_id)


@router.post("/envoi")
def send(company_id: int, payload: SendIn, db: Session = Depends(get_db)):
    return e_invoicing.send(db, company_id, payload.invoice_ids)


@router.post("/factures/{row_id}/renvoi")
def send_again(company_id: int, row_id: int, db: Session = Depends(get_db)):
    return e_invoicing.send_again(db, company_id, row_id)


@router.post("/factures/{row_id}/classement")
def file_away(company_id: int, row_id: int, db: Session = Depends(get_db)):
    return e_invoicing.file_away(db, company_id, row_id)


@router.get("/factures/{row_id}/lecture")
def read_received(company_id: int, row_id: int, db: Session = Depends(get_db)):
    return e_invoicing.read_received(db, company_id, row_id)


@router.post("/factures/{row_id}/achat")
def book_received(company_id: int, row_id: int, payload: PurchaseIn, db: Session = Depends(get_db)):
    return e_invoicing.book_received(db, company_id, row_id, payload.model_dump())


@router.post("/factures/{row_id}/refus")
def refuse(company_id: int, row_id: int, payload: RefusalIn, db: Session = Depends(get_db)):
    return e_invoicing.answer_supplier(db, company_id, row_id, refuse=True, reason=payload.reason, comment=payload.comment)


@router.post("/factures/{row_id}/litige")
def dispute(company_id: int, row_id: int, payload: DisputeIn, db: Session = Depends(get_db)):
    return e_invoicing.answer_supplier(db, company_id, row_id, refuse=False, reason=payload.reason, comment=payload.comment)
