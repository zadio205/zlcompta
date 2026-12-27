"""Abonnements : factures récurrentes d'un dossier."""
from datetime import date
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import ApiModel, InvoiceLineIn
from ..services import subscriptions as svc

router = APIRouter(prefix="/api/companies/{company_id}/subscriptions", tags=["Abonnements"])


class SubscriptionIn(ApiModel):
    third_party_id: int
    label: str = Field(max_length=200)
    months: Literal[1, 3, 6, 12] = 1
    start_date: date = Field(ge=date(2000, 1, 1))
    end_date: Optional[date] = None
    lines: List[InvoiceLineIn] = Field(min_length=1, max_length=500)
    tva_exemption_reason: str = Field(default="", max_length=250)


class IssueIn(ApiModel):
    subscription_ids: Optional[List[int]] = None  # vide : tous les abonnements du dossier


@router.get("")
def get_subscriptions(company_id: int, db: Session = Depends(get_db)):
    return svc.list_subscriptions(db, company_id)


@router.post("")
def post_subscription(company_id: int, payload: SubscriptionIn, db: Session = Depends(get_db)):
    return svc.save_subscription(db, company_id, payload.model_dump())


@router.post("/issue")
def post_issue(company_id: int, payload: IssueIn, db: Session = Depends(get_db)):
    return svc.issue_due(db, company_id, payload.subscription_ids)


@router.put("/{subscription_id}")
def put_subscription(company_id: int, subscription_id: int, payload: SubscriptionIn, db: Session = Depends(get_db)):
    return svc.save_subscription(db, company_id, payload.model_dump(), subscription_id)


@router.post("/{subscription_id}/suspend")
def post_suspend(company_id: int, subscription_id: int, db: Session = Depends(get_db)):
    return svc.set_suspended(db, company_id, subscription_id, True)


@router.post("/{subscription_id}/resume")
def post_resume(company_id: int, subscription_id: int, db: Session = Depends(get_db)):
    return svc.set_suspended(db, company_id, subscription_id, False)


@router.delete("/{subscription_id}")
def delete_subscription(company_id: int, subscription_id: int, db: Session = Depends(get_db)):
    return svc.delete_subscription(db, company_id, subscription_id)
