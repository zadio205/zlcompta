"""Collecte des pièces (côté cabinet) et espace client (côté client, mode serveur uniquement)."""
from __future__ import annotations

from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import Field
from sqlalchemy.orm import Session

from ..auth.context import current_user
from ..database import get_db
from ..models import Company
from ..schemas import ApiModel
from ..services import client_space as space
from ..services import shared_statements
from ..services.storage import resolve_ged_path
from .v3_suite import _delete_ged_doc_row_and_files


# --- Cabinet ---
router = APIRouter(prefix="/api/companies", tags=["Collecte des pièces"])


class RequestReq(ApiModel):
    title: str = Field(max_length=200)
    detail: str = Field(default="", max_length=2000)
    category: str = "ACHATS"
    fiscal_year_id: Optional[int] = None
    due_on: Optional[date] = None


class MonthlyRequestReq(ApiModel):
    title: str = Field(max_length=170)
    detail: str = Field(default="", max_length=2000)
    category: str = "BANQUE"
    first_month: date
    last_month: date
    due_day: int = Field(default=10, ge=1, le=31)


class MissingInvoicesReq(ApiModel):
    fiscal_year_id: int
    entry_ids: List[int]
    due_on: Optional[date] = None


class CloseReq(ApiModel):
    closed_as: str = ""


class RefusalReq(ApiModel):
    reason: str = Field(max_length=1000)


class ShareReq(ApiModel):
    ged_document_id: int
    label: str = Field(default="", max_length=200)


@router.get("/cabinet/client-space")
def collection_overview(db: Session = Depends(get_db)):
    return space.overview(db)


@router.get("/{company_id}/client-space")
def cabinet_view(company_id: int, db: Session = Depends(get_db)):
    return space.cabinet_view(db, company_id)


@router.post("/{company_id}/client-space/requests")
def add_request(company_id: int, payload: RequestReq, db: Session = Depends(get_db)):
    space.create_request(db, company_id, **payload.model_dump())
    return {"created": 1}


@router.post("/{company_id}/client-space/requests/monthly")
def add_monthly_requests(company_id: int, payload: MonthlyRequestReq, db: Session = Depends(get_db)):
    return {"created": space.create_monthly_requests(db, company_id, **payload.model_dump())}


@router.get("/{company_id}/client-space/missing-invoices")
def list_missing_invoices(company_id: int, fiscal_year_id: int, db: Session = Depends(get_db)):
    return space.missing_invoices(db, company_id, fiscal_year_id)


@router.post("/{company_id}/client-space/requests/missing-invoices")
def ask_missing_invoices(company_id: int, payload: MissingInvoicesReq, db: Session = Depends(get_db)):
    return {"created": space.request_missing_invoices(db, company_id, payload.fiscal_year_id, payload.entry_ids, payload.due_on)}


@router.post("/{company_id}/client-space/requests/{request_id}/close")
def close_request(company_id: int, request_id: int, payload: CloseReq, db: Session = Depends(get_db)):
    space.close_request(db, company_id, request_id, payload.closed_as)
    return {"status": "ok"}


@router.post("/{company_id}/client-space/deposits/{deposit_id}/accept")
def accept_deposit(company_id: int, deposit_id: int, db: Session = Depends(get_db)):
    return space.accept_deposit(db, company_id, deposit_id)


@router.post("/{company_id}/client-space/deposits/{deposit_id}/refuse")
def refuse_deposit(company_id: int, deposit_id: int, payload: RefusalReq, db: Session = Depends(get_db)):
    doc = space.refuse_deposit(db, company_id, deposit_id, payload.reason)
    if doc is not None:
        _delete_ged_doc_row_and_files(db, doc)  # enregistre aussi le refus
    else:
        db.commit()
    return {"status": "ok"}


@router.post("/{company_id}/client-space/shared")
def share_document(company_id: int, payload: ShareReq, db: Session = Depends(get_db)):
    space.share(db, company_id, payload.ged_document_id, payload.label)
    return {"status": "ok"}


@router.delete("/{company_id}/client-space/shared/{shared_id}")
def unshare_document(company_id: int, shared_id: int, db: Session = Depends(get_db)):
    space.unshare(db, company_id, shared_id)
    return {"status": "ok"}


# --- Client ---
def _client_only() -> None:
    user = current_user()
    if user is None or not user.is_client:
        raise HTTPException(status_code=403, detail="L'espace client s'ouvre avec un compte client.")


portal = APIRouter(prefix="/api/espace-client", tags=["Espace client"], dependencies=[Depends(_client_only)])


@portal.get("/dossiers")
def my_companies(db: Session = Depends(get_db)):
    # Seuls les dossiers cochés pour ce compte passent le filtre de auth/dossiers.py
    return [{"id": c.id, "name": c.name} for c in db.query(Company).order_by(Company.name)]


@portal.get("/dossiers/{company_id}")
def my_company(company_id: int, db: Session = Depends(get_db)):
    return {**space.client_view(db, company_id), **shared_statements.choices(db, company_id)}


@portal.get("/dossiers/{company_id}/etats/{view}")
def my_statement(
    company_id: int,
    view: str,
    fiscal_year_id: int,
    account: str = Query("", max_length=20),  # grand livre : toutes les lignes de ce compte
    search: str = Query("", max_length=200),
    db: Session = Depends(get_db),
):
    return shared_statements.statement(db, company_id, view, fiscal_year_id, account=account.strip(), search=search)


@portal.get("/dossiers/{company_id}/etats/{view}/pdf")
def my_statement_pdf(company_id: int, view: str, fiscal_year_id: int, db: Session = Depends(get_db)):
    pdf, filename = shared_statements.statement_pdf(db, company_id, view, fiscal_year_id)
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@portal.post("/dossiers/{company_id}/envois")
def send_document(
    company_id: int,
    request_id: Optional[int] = Form(None),
    category: str = Form("ACHATS"),
    comment: str = Form(""),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    return space.deposit(
        db, company_id, request_id=request_id, category=category, comment=comment,
        filename=(file.filename or "") if file else "", content=file.file.read() if file else None,
    )


def _download(doc) -> FileResponse:
    path = resolve_ged_path(doc.file_path, doc.company_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Ce document n'est plus disponible.")
    return FileResponse(str(path), media_type="application/octet-stream", filename=doc.filename, headers={"X-Content-Type-Options": "nosniff"})


@portal.get("/dossiers/{company_id}/envois/{deposit_id}/fichier")
def my_deposit_file(company_id: int, deposit_id: int, db: Session = Depends(get_db)):
    return _download(space.client_file(db, company_id, deposit_id=deposit_id))


@portal.get("/dossiers/{company_id}/documents/{shared_id}/fichier")
def shared_file(company_id: int, shared_id: int, db: Session = Depends(get_db)):
    return _download(space.client_file(db, company_id, shared_id=shared_id))
