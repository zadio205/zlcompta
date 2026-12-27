"""DAS2 et IFU : sommes versées à des tiers et à des associés."""
from typing import Dict, List, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import ApiModel
from ..services.third_party_returns import returns as svc
from ..services.third_party_returns.files import compress

router = APIRouter(prefix="/api/companies/{company_id}/returns/{kind}/{year}", tags=["DAS2 et IFU"])


class ReturnRowIn(ApiModel):
    key: str = Field(default="", max_length=160)  # vide : bénéficiaire ajouté à la main
    identity: Dict[str, bool | str]
    amounts: Dict[str, float] = {}  # zones corrigées ; les autres restent calculées
    options: List[str] = []
    excluded: bool = False
    note: str = Field(default="", max_length=1000)


class MergeIn(ApiModel):
    key: str
    into: str


class ContactIn(ApiModel):
    name: str = Field(max_length=100)
    phone: str = Field(max_length=30)
    email: str = Field(max_length=60)
    siren: str = Field(pattern=r"^\d{9}$")


class ReturnFileIn(ApiModel):
    contact: ContactIn
    format: Literal["txt", "gz"] = "gz"
    corrective: bool = False
    only: List[str] = []


@router.get("")
def get_return(company_id: int, kind: str, year: int, db: Session = Depends(get_db)):
    return svc.build_return(db, company_id, kind, year)


@router.put("/rows")
def save_return_row(company_id: int, kind: str, year: int, payload: ReturnRowIn, db: Session = Depends(get_db)):
    return svc.save_row(db, company_id, kind, year, payload.model_dump())


@router.delete("/rows")
def reset_return_row(company_id: int, kind: str, year: int, key: str = Query(...), db: Session = Depends(get_db)):
    return svc.reset_row(db, company_id, kind, year, key)


@router.post("/merge")
def merge_return_rows(company_id: int, kind: str, year: int, payload: MergeIn, db: Session = Depends(get_db)):
    return svc.merge_rows(db, company_id, kind, year, payload.key, payload.into)


@router.post("/file")
def return_file(company_id: int, kind: str, year: int, payload: ReturnFileIn, db: Session = Depends(get_db)):
    name, content = svc.build_file(
        db, company_id, kind, year, payload.contact.model_dump(), corrective=payload.corrective, only=payload.only,
    )
    body, name = (compress(content, name), f"{name}.gz") if payload.format == "gz" else (content.encode("ascii"), name)
    return Response(body, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/summary.csv")
def return_summary(company_id: int, kind: str, year: int, db: Session = Depends(get_db)):
    body = svc.build_csv(db, company_id, kind, year)
    return Response(body, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{kind}-{year}.csv"'})
