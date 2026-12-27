"""Virements fournisseurs : préparation du fichier SEPA et suivi."""
from datetime import date
from typing import List

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import ApiModel
from ..services import payments as svc

router = APIRouter(prefix="/api/companies/{company_id}/payments", tags=["Virements fournisseurs"])


class SupplierIbanIn(ApiModel):
    code: str = Field(max_length=30)
    name: str = Field(default="", max_length=200)
    iban: str = Field(max_length=60)
    bic: str = Field(default="", max_length=20)


class PaymentItemIn(ApiModel):
    entry_id: int
    account_num: str
    supplier_code: str
    iban: str  # celui affiché à la personne qui paie
    amount: float


class PaymentBatchIn(ApiModel):
    debtor_iban: str
    execution_date: date
    file_format: str = "pain.001.001.09"
    items: List[PaymentItemIn]
    confirmed: bool = False


@router.get("")
def payments_overview(company_id: int, db: Session = Depends(get_db)):
    return svc.overview(db, company_id)


@router.put("/suppliers")
def update_supplier_iban(company_id: int, payload: SupplierIbanIn, db: Session = Depends(get_db)):
    svc.get_company(db, company_id)
    svc.save_supplier_iban(db, company_id, payload.code, payload.name, payload.iban, payload.bic)
    return svc.overview(db, company_id)


@router.post("/batches")
def create_payment_batch(company_id: int, payload: PaymentBatchIn, db: Session = Depends(get_db)):
    return svc.create_batch(db, company_id, **payload.model_dump())


@router.get("/batches/{batch_id}/file")
def download_payment_file(company_id: int, batch_id: int, db: Session = Depends(get_db)):
    batch = svc.batch_file(db, company_id, batch_id)
    return Response(
        batch.xml_payload.encode("utf-8"),
        media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="virements-{batch.message_id}.xml"'},
    )


@router.post("/batches/{batch_id}/cancel")
def cancel_payments(company_id: int, batch_id: int, order_id: int | None = Query(default=None), db: Session = Depends(get_db)):
    svc.cancel(db, company_id, batch_id, order_id)
    return svc.overview(db, company_id)
