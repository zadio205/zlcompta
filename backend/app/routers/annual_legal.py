"""Juridique annuel : approbation des comptes, affectation du résultat et dépôt au greffe."""
from datetime import date
from typing import Dict, Literal, Optional

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import ApiModel
from ..services import annual_legal as legal
from ..services import annual_legal_docs as docs

router = APIRouter(prefix="/api/companies", tags=["Juridique annuel"])


class AttendanceIn(ApiModel):
    status: Literal["PRESENT", "REPRESENTE", "ABSENT"] = "PRESENT"
    proxy: str = Field(default="", max_length=150)


class VoteIn(ApiModel):
    against: int = Field(default=0, ge=0)
    abstain: int = Field(default=0, ge=0)
    excluded: int = Field(default=0, ge=0)


class LegalFileIn(ApiModel):
    """Seuls les champs envoyés sont enregistrés."""

    convocation_date: Optional[date] = None
    meeting_date: Optional[date] = None
    meeting_time: str = Field(default="", max_length=10)
    meeting_place: str = Field(default="", max_length=300)
    chair_name: str = Field(default="", max_length=150)
    second_consultation: bool = False
    dividends: float = Field(default=0.0, ge=0)
    other_reserves: float = Field(default=0.0, ge=0)
    agreements_status: Literal["", "NEANT", "EXISTE"] = ""
    agreements_text: str = Field(default="", max_length=5000)
    non_deductible_expenses: Optional[float] = Field(default=None, ge=0)
    non_deductible_tax: Optional[float] = Field(default=None, ge=0)
    prior_dividends: Dict[str, float] = {}
    headcount: Optional[int] = Field(default=None, ge=0)
    relief_excluded: bool = False
    in_group: bool = False
    auditor_name: str = Field(default="", max_length=150)
    report_activity: str = Field(default="", max_length=20000)
    report_events: str = Field(default="", max_length=20000)
    report_outlook: str = Field(default="", max_length=20000)
    report_research: str = Field(default="", max_length=20000)
    debates: str = Field(default="", max_length=20000)
    attendance: Dict[str, AttendanceIn] = {}
    votes: Dict[Literal["COMPTES", "QUITUS", "AFFECTATION", "CONVENTIONS", "POUVOIRS"], VoteIn] = {}
    dividends_paid_on: Optional[date] = None
    filing_required: Optional[bool] = None
    publication: Literal["PUBLIC", "CONFIDENTIEL", "RESULTAT", "SIMPLIFIEE"] = "PUBLIC"
    filed_on: Optional[date] = None
    filing_reference: str = Field(default="", max_length=80)


class ApprovalIn(ApiModel):
    approved: bool


@router.get("/cabinet/annual-legal")
def cabinet_overview(db: Session = Depends(get_db)):
    return legal.overview(db)


@router.get("/{company_id}/annual-legal")
def read_file(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return legal.state(db, company_id, fiscal_year_id)


@router.put("/{company_id}/annual-legal")
def save_file(company_id: int, payload: LegalFileIn, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    legal.save(db, company_id, fiscal_year_id, payload.model_dump(exclude_unset=True))
    return legal.state(db, company_id, fiscal_year_id)


@router.post("/{company_id}/annual-legal/approval")
def set_approval(
    company_id: int,
    payload: ApprovalIn,
    fiscal_year_id: int = Query(...),
    x_zl_actor: Optional[str] = Header(default=None, alias="X-ZL-Actor"),
    x_zl_role: str = Header(default="EXPERT_COMPTABLE", alias="X-ZL-Role"),
    db: Session = Depends(get_db),
):
    legal.approve(db, company_id, fiscal_year_id, payload.approved, x_zl_actor, x_zl_role)
    return legal.state(db, company_id, fiscal_year_id)


@router.post("/{company_id}/annual-legal/allocation")
def book_allocation(
    company_id: int,
    fiscal_year_id: int = Query(...),
    x_zl_role: str = Header(default="EXPERT_COMPTABLE", alias="X-ZL-Role"),
    db: Session = Depends(get_db),
):
    legal.book_allocation(db, company_id, fiscal_year_id, x_zl_role)
    return legal.state(db, company_id, fiscal_year_id)


_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "zip": "application/zip",
}


def _download(content: bytes, filename: str) -> Response:
    return Response(content=content, media_type=_TYPES[filename.rsplit(".", 1)[1]], headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/{company_id}/annual-legal/documents/{code}")
def download_document(company_id: int, code: str, fiscal_year_id: int = Query(...), file_format: Literal["pdf", "docx"] = "pdf", db: Session = Depends(get_db)):
    return _download(*docs.build_document(db, company_id, fiscal_year_id, code, file_format))


@router.get("/{company_id}/annual-legal/filing-package")
def download_filing_package(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return _download(*docs.build_filing_package(db, company_id, fiscal_year_id))
