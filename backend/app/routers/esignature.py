"""
Routeur Signature électronique (OpenSign).

- GET  /api/esignature/status                                     : configuration (sans secret)
- POST /api/esignature/opensign/webhook?token=...                 : réception des évènements OpenSign
- GET  /api/companies/{cid}/esignature/requests                   : suivi des demandes
- POST /api/companies/{cid}/esignature/propositions/{id}/send     : proposition / lettre de mission CRM
- POST /api/companies/{cid}/esignature/ged/{doc_id}/send          : pièce PDF de la GED
- POST /api/companies/{cid}/esignature/requests/{id}/sync         : relecture du statut chez OpenSign
- POST /api/companies/{cid}/esignature/requests/{id}/revoke       : révocation
- GET  /api/companies/{cid}/esignature/requests/{id}/signed-pdf   : PDF signé archivé en GED
"""
from __future__ import annotations

import hmac
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Company, GedDocument, SignatureRequest
from ..services.esignature.opensign import OpenSignSettings
from ..services.esignature.service import (
    get_status,
    handle_webhook_event,
    revoke_request,
    send_ged_document,
    send_proposition,
    serialize_request,
    sync_request,
)

router = APIRouter(tags=["Signature électronique (OpenSign)"])


class SignerIn(BaseModel):
    name: str = ""
    email: str
    phone: str = ""
    role: str = ""


class SendPropositionIn(BaseModel):
    signers: List[SignerIn] = Field(default_factory=list)
    cosign_cabinet: bool = False
    note: str = ""
    expiry_days: Optional[int] = Field(default=None, ge=1, le=365)


class SendGedIn(BaseModel):
    signers: List[SignerIn]
    note: str = ""
    expiry_days: Optional[int] = Field(default=None, ge=1, le=365)


def _ensure_company(db: Session, company_id: int) -> Company:
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    return company


@router.get("/api/esignature/status")
def api_esignature_status():
    return get_status()


@router.post("/api/esignature/opensign/webhook")
async def api_opensign_webhook(
    request: Request,
    token: str = Query(default=""),
    x_webhook_token: str = Header(default=""),
    db: Session = Depends(get_db),
):
    secret = OpenSignSettings.from_env().webhook_secret
    if not secret:
        raise HTTPException(status_code=503, detail="Webhook OpenSign désactivé : OPENSIGN_WEBHOOK_SECRET non défini.")
    provided = token or x_webhook_token
    if not provided or not hmac.compare_digest(provided.encode(), secret.encode()):
        raise HTTPException(status_code=401, detail="Jeton webhook invalide.")
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Corps JSON invalide.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Corps JSON invalide.")
    return handle_webhook_event(db, payload)


@router.get("/api/companies/{company_id}/esignature/requests")
def api_list_requests(
    company_id: int,
    source_type: Optional[str] = None,
    source_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    q = db.query(SignatureRequest).filter(SignatureRequest.company_id == company_id)
    if source_type:
        q = q.filter(SignatureRequest.source_type == source_type.upper())
    if source_id is not None:
        q = q.filter(SignatureRequest.source_id == source_id)
    return [serialize_request(r) for r in q.order_by(SignatureRequest.created_at.desc()).all()]


@router.post("/api/companies/{company_id}/esignature/propositions/{prop_id}/send")
def api_send_proposition(
    company_id: int,
    prop_id: int,
    payload: SendPropositionIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    req = send_proposition(
        db, company_id, prop_id,
        signers=[s.model_dump() for s in payload.signers],
        cosign_cabinet=payload.cosign_cabinet,
        note=payload.note,
        expiry_days=payload.expiry_days,
        actor=x_zl_actor,
    )
    return serialize_request(req)


@router.post("/api/companies/{company_id}/esignature/ged/{doc_id}/send")
def api_send_ged(
    company_id: int,
    doc_id: int,
    payload: SendGedIn,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    _ensure_company(db, company_id)
    req = send_ged_document(
        db, company_id, doc_id,
        signers=[s.model_dump() for s in payload.signers],
        note=payload.note,
        expiry_days=payload.expiry_days,
        actor=x_zl_actor,
    )
    return serialize_request(req)


@router.post("/api/companies/{company_id}/esignature/requests/{req_id}/sync")
def api_sync_request(company_id: int, req_id: int, db: Session = Depends(get_db)):
    return serialize_request(sync_request(db, company_id, req_id))


@router.post("/api/companies/{company_id}/esignature/requests/{req_id}/revoke")
def api_revoke_request(
    company_id: int,
    req_id: int,
    x_zl_actor: str = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    return serialize_request(revoke_request(db, company_id, req_id, actor=x_zl_actor))


@router.get("/api/companies/{company_id}/esignature/requests/{req_id}/signed-pdf")
def api_signed_pdf(company_id: int, req_id: int, db: Session = Depends(get_db)):
    req = db.query(SignatureRequest).filter(SignatureRequest.id == req_id, SignatureRequest.company_id == company_id).first()
    if not req or not req.signed_ged_document_id:
        raise HTTPException(status_code=404, detail="PDF signé non disponible.")
    doc = db.query(GedDocument).filter(GedDocument.id == req.signed_ged_document_id, GedDocument.company_id == company_id).first()
    if not doc or not Path(doc.file_path).is_file():
        raise HTTPException(status_code=404, detail="PDF signé introuvable dans la GED.")
    return FileResponse(doc.file_path, media_type="application/pdf", filename=doc.filename)
