"""
Routes API découplées de la passerelle EDI-TDFC (`/api/edi/*`) :
- POST /api/edi/validate                   : contrôles pré-envoi (schéma millésime + provider.validate)
- POST /api/edi/submit                     : fige `pivot_json`, appelle `provider.submit`, enregistre en statut `SUBMITTED`
- GET  /api/edi/transmissions/{id}/status  : rafraîchit le statut auprès du provider et met à jour la base
- GET  /api/edi/transmissions/{id}/receipt : télécharge l'accusé de réception PDF via `provider.download_receipt`
- POST /api/edi/webhook                    : endpoint asynchrone sécurisé par signature HMAC-SHA256 / token
"""
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from ..actor import current_actor_name
from ..database import get_db, upkeep
from ..models import OLD_ZONE_PREFIX, Company, EdiTransmission, FiscalYear, LiasseZoneOverride
from ..services.dossier_lifecycle import refuse_if_archived
from ..services.edi import (
    EdiDeclarationPivot,
    EdiWebhookPayload,
    PartnerApiConfigError,
    get_edi_provider,
    load_backend_env,
)
from ..services.edi.transmission_status import transmission_flags, transmission_kind
from ..services.liasse import LiasseBuilderService
from ..services.paf import append_audit_block

router = APIRouter(prefix="/api/edi", tags=["Passerelle EDI-TDFC Découplée (Adapter)"])

_builder = LiasseBuilderService()


class EdiPreviewRequest(BaseModel):
    company_id: int
    fiscal_year_id: int
    millesime: Optional[int] = None
    regime: Optional[str] = None
    tax_system: Optional[str] = None
    selected_forms: Optional[List[str]] = None
    sci_complete: bool = False
    zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None


class EdiValidateRequest(BaseModel):
    company_id: Optional[int] = None
    fiscal_year_id: Optional[int] = None
    millesime: Optional[int] = None
    regime: Optional[str] = None
    tax_system: Optional[str] = None
    pivot: Optional[EdiDeclarationPivot] = None
    selected_forms: Optional[List[str]] = None
    sci_complete: bool = False
    zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None
    provider_mode: Optional[str] = None


class EdiZoneOverrideRequest(BaseModel):
    company_id: int
    fiscal_year_id: int
    millesime: Optional[int] = None
    form_code: str
    zone_code: str
    override_value: Any
    reason: str = Field(..., min_length=2, description="Motif comptable ou fiscal de la surcharge manuelle")
    regime: Optional[str] = None
    tax_system: Optional[str] = None
    sci_complete: bool = False


class EdiSubmitRequest(BaseModel):
    company_id: int
    fiscal_year_id: Optional[int] = None
    millesime: Optional[int] = None
    regime: Optional[str] = None
    tax_system: Optional[str] = None
    pivot: Optional[EdiDeclarationPivot] = None
    selected_forms: Optional[List[str]] = None
    sci_complete: bool = False
    zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None
    provider_mode: Optional[str] = None
    simulate_outcome: Optional[str] = Field(
        default=None,
        description="Flag de test pour MockEdiAdapter : ACCEPTED | REJECTED | SUBMITTED",
    )


def _serialize_transmission(tx: EdiTransmission) -> Dict[str, Any]:
    try:
        rej = json.loads(tx.rejection_reasons or "[]")
    except Exception:
        rej = []
    try:
        pivot_obj = json.loads(tx.pivot_json) if tx.pivot_json else None
    except Exception:
        pivot_obj = None
    return {
        "id": tx.id,
        "company_id": tx.company_id,
        "fiscal_year_id": tx.fiscal_year_id,
        "millesime": tx.millesime,
        "procedure": tx.procedure,
        "form_type": tx.form_type,
        "form_code": tx.form_code,
        "status": tx.status,
        **transmission_flags(tx),
        "provider_name": tx.provider_name,
        "external_tracking_id": tx.external_tracking_id,
        "dgfip_ack_ref": tx.contrl_ack,
        "rejection_reasons": rej,
        "pivot_json": pivot_obj,
        "interchange_ref": tx.interchange_ref,
        "period_label": tx.period_label,
        "has_file": bool(tx.edi_content or tx.edifact_payload),
        "submitted_at": tx.submitted_at.isoformat() if tx.submitted_at else None,
        "created_at": tx.created_at.isoformat() if tx.created_at else None,
        "updated_at": tx.updated_at.isoformat() if tx.updated_at else None,
    }


def _resolve_pivot_and_report(
    db: Session,
    company_id: Optional[int],
    fiscal_year_id: Optional[int],
    pivot: Optional[EdiDeclarationPivot],
    selected_forms: Optional[List[str]],
    sci_complete: bool,
    millesime: Optional[int] = None,
    regime: Optional[str] = None,
    tax_system: Optional[str] = None,
    zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> tuple[EdiDeclarationPivot, List[dict], List[dict], Optional[dict]]:
    if pivot is not None:
        if metadata:
            pivot = pivot.model_copy(update={"metadata": {**pivot.metadata, **metadata}})
        return pivot, [], [], None
    if company_id is not None and fiscal_year_id is not None:
        built_pivot, report, _company, _fy = _builder.build_from_company_db(
            db=db,
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            millesime_override=millesime,
            regime_override=regime,
            tax_system_override=tax_system,
            selected_forms=selected_forms,
            sci_complete=sci_complete,
            zone_overrides=zone_overrides,
            metadata=metadata,
            strict=False,
        )
        return built_pivot, report["validation_results"], report["blocking_errors"], report
    raise HTTPException(
        status_code=400,
        detail="Fournissez soit un payload `pivot`, soit le couple `(company_id, fiscal_year_id)`.",
    )


# Ancien secret par défaut, publié avec le code : il ne prouve rien
_PUBLIC_DEFAULT_SECRET = "zlcompta-local-edi-webhook-secret"


def compute_edi_webhook_signature(raw_body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _verify_webhook_auth(
    raw_body: bytes,
    x_edi_signature: Optional[str],
    x_edi_webhook_token: Optional[str],
    authorization: Optional[str],
) -> None:
    load_backend_env()
    secret = os.getenv("EDI_WEBHOOK_SECRET", "").strip()
    if not secret or secret == _PUBLIC_DEFAULT_SECRET:
        raise HTTPException(status_code=503, detail="Webhook EDI désactivé : EDI_WEBHOOK_SECRET n'est pas configuré.")

    # 1. Vérification HMAC-SHA256 prioritaire
    if x_edi_signature:
        expected = compute_edi_webhook_signature(raw_body, secret)
        provided = x_edi_signature.strip()
        if not provided.startswith("sha256="):
            provided = f"sha256={provided}"
        if hmac.compare_digest(expected, provided):
            return
        raise HTTPException(status_code=401, detail="Signature HMAC webhook EDI invalide.")

    # 2. Fallback token partagé (X-EDI-Webhook-Token ou Authorization: Bearer)
    token = x_edi_webhook_token
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    if token and hmac.compare_digest(secret, token.strip()):
        return

    raise HTTPException(
        status_code=401,
        detail="Authentification webhook EDI manquante ou invalide (X-EDI-Signature HMAC-SHA256 ou X-EDI-Webhook-Token requis).",
    )


@router.post("/preview")
def api_edi_preview(req: EdiPreviewRequest, db: Session = Depends(get_db)):
    """Construit l'espace de travail complet d'une liasse (formulaires, cases éditables, formules et contrôles)."""
    pivot, report, _company, _fy = _builder.build_from_company_db(
        db=db,
        company_id=req.company_id,
        fiscal_year_id=req.fiscal_year_id,
        millesime_override=req.millesime,
        regime_override=req.regime,
        tax_system_override=req.tax_system,
        selected_forms=req.selected_forms,
        sci_complete=req.sci_complete,
        zone_overrides=req.zone_overrides,
        strict=False,
    )
    provider = get_edi_provider()
    return {
        "provider": provider.provider_name,
        "millesime": report["millesime"],
        "regime": report["regime"],
        "tax_system": report["tax_system"],
        "form_type": report["form_type"],
        "packs_loaded": report["packs_loaded"],
        "is_valid": report["is_valid"],
        "overrides_count": report.get("overrides_count", 0),
        "validation_results": report["validation_results"],
        "blocking_errors": report["blocking_errors"],
        "forms_ui": report["forms_ui"],
        "pivot": pivot.model_dump(mode="json"),
    }


@router.get("/transmissions")
def api_edi_list_transmissions(company_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Liste l'historique des télétransmissions EDI-TDFC (avec statuts, tracking_id et motifs de rejet)."""
    q = db.query(EdiTransmission)
    if company_id is not None:
        q = q.filter(EdiTransmission.company_id == company_id)
    rows = q.order_by(EdiTransmission.created_at.desc()).all()
    return [_serialize_transmission(tx) for tx in rows]


@router.post("/validate")
def api_edi_validate(req: EdiValidateRequest, db: Session = Depends(get_db)):
    pivot, schema_validations, schema_blocking, report = _resolve_pivot_and_report(
        db=db,
        company_id=req.company_id,
        fiscal_year_id=req.fiscal_year_id,
        pivot=req.pivot,
        selected_forms=req.selected_forms,
        sci_complete=req.sci_complete,
        millesime=req.millesime,
        regime=req.regime,
        tax_system=req.tax_system,
        zone_overrides=req.zone_overrides,
    )
    try:
        provider = get_edi_provider(req.provider_mode)
        provider_issues = provider.validate(pivot)
    except PartnerApiConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    provider_blocking = [i for i in provider_issues if str(i.get("severity", "ERROR")).upper() == "ERROR"]
    provider_warnings = [i for i in provider_issues if str(i.get("severity", "ERROR")).upper() != "ERROR"]
    schema_warnings = [vr for vr in schema_validations if not vr.get("blocking", True) and not vr.get("ok", True)]
    all_blocking = schema_blocking + provider_blocking
    return {
        "valid": len(all_blocking) == 0,
        "provider": provider.provider_name,
        "form_type": pivot.form_type,
        "millesime": pivot.millesime,
        "forms_count": len(pivot.forms),
        "schema_validations": schema_validations,
        "provider_issues": provider_issues,
        "warnings": schema_warnings + provider_warnings,
        "blocking_errors": all_blocking,
        "forms_ui": report["forms_ui"] if report else None,
        "pivot": pivot.model_dump(mode="json"),
    }


@router.post("/submit")
def api_edi_submit(req: EdiSubmitRequest, db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == req.company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    refuse_if_archived(db, req.company_id)

    meta: Dict[str, Any] = {}
    if req.simulate_outcome:
        meta["simulate_outcome"] = req.simulate_outcome

    pivot, _schema_validations, schema_blocking, _report = _resolve_pivot_and_report(
        db=db,
        company_id=req.company_id,
        fiscal_year_id=req.fiscal_year_id,
        pivot=req.pivot,
        selected_forms=req.selected_forms,
        sci_complete=req.sci_complete,
        millesime=req.millesime,
        regime=req.regime,
        tax_system=req.tax_system,
        zone_overrides=req.zone_overrides,
        metadata=meta,
    )
    if schema_blocking:
        msgs = "; ".join(f"[{e['code']}] {e['label']}" for e in schema_blocking)
        raise HTTPException(status_code=422, detail=f"Soumission EDI bloquée (contrôles millésime) : {msgs}")

    try:
        provider = get_edi_provider(req.provider_mode)
        provider_issues = provider.validate(pivot)
    except PartnerApiConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    provider_blocking = [i for i in provider_issues if str(i.get("severity", "ERROR")).upper() == "ERROR"]
    if provider_blocking:
        msgs = "; ".join(f"[{i.get('code', 'EDI')}] {i.get('message', '')}" for i in provider_blocking)
        raise HTTPException(status_code=422, detail=f"Soumission EDI bloquée (contrôles partenaire) : {msgs}")

    # Snapshot immuable du JSON pivot transmis
    frozen_pivot_json = pivot.model_dump_json()

    try:
        result = provider.submit(pivot)
    except PartnerApiConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    submitted_naive = result.submitted_at.astimezone(timezone.utc).replace(tzinfo=None)
    forms_summary = ", ".join(list(pivot.forms.keys())[:4])
    if len(pivot.forms) > 4:
        forms_summary += f" (+{len(pivot.forms) - 4})"

    tx = EdiTransmission(
        company_id=req.company_id,
        fiscal_year_id=req.fiscal_year_id,
        millesime=pivot.millesime,
        procedure=pivot.procedure,
        form_type=pivot.form_type,
        form_code=forms_summary[:60],
        period_label=f"{pivot.period_start.isoformat()} -> {pivot.period_end.isoformat()}",
        status=result.status,
        provider_name=result.provider,
        external_tracking_id=result.external_tracking_id,
        pivot_json=frozen_pivot_json,
        rejection_reasons="[]",
        interchange_ref=result.external_tracking_id[:60],
        edifact_payload="",
        submitted_at=submitted_naive,
        created_at=now_naive,
        updated_at=now_naive,
    )
    with upkeep(db):  # déjà partie : enregistrée même si le dossier vient d'être archivé pendant l'envoi
        db.add(tx)
    db.commit()
    db.refresh(tx)

    append_audit_block(
        db=db,
        company_id=req.company_id,
        event_type="EDI_GATEWAY_SUBMIT",
        reference=result.external_tracking_id,
        payload={
            "transmission_id": tx.id,
            "provider": result.provider,
            "form_type": pivot.form_type,
            "millesime": pivot.millesime,
            "status": tx.status,
            "nature": transmission_kind(tx),
            "forms": list(pivot.forms.keys()),
        },
    )
    db.commit()

    return {
        **_serialize_transmission(tx),
        "submission_message": result.message,
    }


@router.get("/transmissions/{transmission_id}/status")
def api_edi_transmission_status(
    transmission_id: int,
    provider_mode: Optional[str] = None,
    db: Session = Depends(get_db),
):
    tx = db.query(EdiTransmission).filter(EdiTransmission.id == transmission_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Télétransmission introuvable.")
    if not tx.external_tracking_id:
        return _serialize_transmission(tx)

    mode = provider_mode or ("mock" if tx.provider_name == "mock" else None)
    try:
        provider = get_edi_provider(mode)
        st = provider.get_status(tx.external_tracking_id)
    except PartnerApiConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    tx.status = st.status
    tx.rejection_reasons = json.dumps(st.rejection_reasons, ensure_ascii=False)
    if st.dgfip_ack_ref:
        tx.contrl_ack = st.dgfip_ack_ref
    tx.updated_at = st.updated_at.astimezone(timezone.utc).replace(tzinfo=None)
    db.commit()
    db.refresh(tx)

    return {
        **_serialize_transmission(tx),
        "receipt_available": st.receipt_available,
    }


@router.get("/transmissions/{transmission_id}/receipt")
def api_edi_transmission_receipt(
    transmission_id: int,
    provider_mode: Optional[str] = None,
    db: Session = Depends(get_db),
):
    tx = db.query(EdiTransmission).filter(EdiTransmission.id == transmission_id).first()
    if not tx or not tx.external_tracking_id:
        raise HTTPException(status_code=404, detail="Télétransmission ou identifiant partenaire introuvable.")

    mode = provider_mode or ("mock" if tx.provider_name == "mock" else None)
    try:
        provider = get_edi_provider(mode)
        pdf_bytes = provider.download_receipt(tx.external_tracking_id)
    except PartnerApiConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="accuse-edi-{tx.external_tracking_id}.pdf"'},
    )


@router.post("/webhook")
async def api_edi_webhook(
    request: Request,
    x_edi_signature: Optional[str] = Header(default=None),
    x_edi_webhook_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    _verify_webhook_auth(raw_body, x_edi_signature, x_edi_webhook_token, authorization)

    try:
        payload = EdiWebhookPayload.model_validate_json(raw_body)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Payload webhook EDI invalide : {exc}")

    tx = (
        db.query(EdiTransmission)
        .filter(EdiTransmission.external_tracking_id == payload.external_tracking_id)
        .first()
    )
    if not tx:
        raise HTTPException(
            status_code=404,
            detail=f"Aucune télétransmission associée à external_tracking_id='{payload.external_tracking_id}'.",
        )

    tx.status = payload.status
    tx.rejection_reasons = json.dumps(payload.rejection_reasons, ensure_ascii=False)
    if payload.dgfip_ack_ref:
        tx.contrl_ack = payload.dgfip_ack_ref
    tx.updated_at = (
        payload.event_timestamp.astimezone(timezone.utc).replace(tzinfo=None)
        if payload.event_timestamp
        else datetime.now(timezone.utc).replace(tzinfo=None)
    )
    db.commit()
    db.refresh(tx)

    append_audit_block(
        db=db,
        company_id=tx.company_id,
        event_type="EDI_WEBHOOK_STATUS",
        reference=tx.external_tracking_id,
        payload={
            "transmission_id": tx.id,
            "status": tx.status,
            "dgfip_ack_ref": tx.contrl_ack,
            "rejection_count": len(payload.rejection_reasons),
        },
    )
    db.commit()

    return {
        "acknowledged": True,
        "transmission": _serialize_transmission(tx),
    }


@router.get("/zone-breakdown")
def api_edi_zone_breakdown(
    company_id: int = Query(...),
    fiscal_year_id: int = Query(...),
    form_code: str = Query(...),
    zone_code: str = Query(...),
    millesime: Optional[int] = Query(None),
    regime: Optional[str] = Query(None),
    tax_system: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """Drill-down PCG complet d'une case de liasse fiscale : comptes contributeurs, formule, écritures récentes & surcharge active."""
    return _builder.get_zone_breakdown_from_db(
        db=db,
        company_id=company_id,
        fiscal_year_id=fiscal_year_id,
        form_code=form_code,
        zone_code=zone_code,
        millesime_override=millesime,
        regime_override=regime,
        tax_system_override=tax_system,
    )


@router.get("/overrides")
def api_edi_list_overrides(
    company_id: int = Query(...),
    fiscal_year_id: int = Query(...),
    millesime: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    """Liste les surcharges manuelles persistées pour un exercice."""
    q = db.query(LiasseZoneOverride).filter(
        LiasseZoneOverride.company_id == company_id,
        LiasseZoneOverride.fiscal_year_id == fiscal_year_id,
        ~LiasseZoneOverride.zone_code.startswith(OLD_ZONE_PREFIX, autoescape=True),
    )
    if millesime is not None:
        q = q.filter(LiasseZoneOverride.millesime == millesime)
    rows = q.order_by(LiasseZoneOverride.updated_at.desc()).all()
    return [
        {
            "id": r.id,
            "company_id": r.company_id,
            "fiscal_year_id": r.fiscal_year_id,
            "millesime": r.millesime,
            "form_code": r.form_code,
            "zone_code": r.zone_code,
            "override_value": r.override_value,
            "reason": r.reason,
            "updated_by": r.updated_by,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
    ]


@router.put("/overrides")
def api_edi_upsert_override(
    req: EdiZoneOverrideRequest,
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Enregistre ou met à jour une surcharge manuelle persistée avec motif & scellement PAF, puis recalcule la liasse."""
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == req.fiscal_year_id, FiscalYear.company_id == req.company_id)
        .first()
    )
    if not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

    target_millesime = int(req.millesime) if req.millesime else fy.millesime
    actor = current_actor_name(x_zl_actor)
    val_str = str(req.override_value).strip()
    if val_str == "":
        raise HTTPException(status_code=400, detail="La valeur de surcharge ne peut pas être vide.")
    reason_clean = req.reason.strip()
    if len(reason_clean) < 2:
        raise HTTPException(status_code=400, detail="Un motif de surcharge est obligatoire (minimum 2 caractères).")

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    existing = (
        db.query(LiasseZoneOverride)
        .filter(
            LiasseZoneOverride.company_id == req.company_id,
            LiasseZoneOverride.fiscal_year_id == req.fiscal_year_id,
            LiasseZoneOverride.millesime == target_millesime,
            LiasseZoneOverride.form_code == req.form_code,
            LiasseZoneOverride.zone_code == req.zone_code,
        )
        .first()
    )
    prev_val = existing.override_value if existing else None
    if existing:
        existing.override_value = val_str
        existing.reason = reason_clean
        existing.updated_by = actor
        existing.updated_at = now_naive
        ov_row = existing
    else:
        ov_row = LiasseZoneOverride(
            company_id=req.company_id,
            fiscal_year_id=req.fiscal_year_id,
            millesime=target_millesime,
            form_code=req.form_code,
            zone_code=req.zone_code,
            override_value=val_str,
            reason=reason_clean,
            updated_by=actor,
            updated_at=now_naive,
        )
        db.add(ov_row)
    db.commit()
    db.refresh(ov_row)

    append_audit_block(
        db=db,
        company_id=req.company_id,
        event_type="SURCHARGE_LIASSE",
        reference=f"{req.form_code}:{req.zone_code}",
        payload={
            "millesime": target_millesime,
            "form_code": req.form_code,
            "zone_code": req.zone_code,
            "previous_override": prev_val,
            "new_value": val_str,
            "reason": reason_clean,
        },
        actor_name=actor,
    )
    db.commit()

    pivot, report, _company, _fy = _builder.build_from_company_db(
        db=db,
        company_id=req.company_id,
        fiscal_year_id=req.fiscal_year_id,
        millesime_override=target_millesime,
        regime_override=req.regime,
        tax_system_override=req.tax_system,
        sci_complete=req.sci_complete,
        strict=False,
    )
    return {
        "override": {
            "id": ov_row.id,
            "form_code": ov_row.form_code,
            "zone_code": ov_row.zone_code,
            "override_value": ov_row.override_value,
            "reason": ov_row.reason,
            "updated_by": ov_row.updated_by,
            "updated_at": ov_row.updated_at.isoformat() if ov_row.updated_at else None,
        },
        "millesime": report["millesime"],
        "is_valid": report["is_valid"],
        "overrides_count": report.get("overrides_count", 0),
        "validation_results": report["validation_results"],
        "blocking_errors": report["blocking_errors"],
        "forms_ui": report["forms_ui"],
        "pivot": pivot.model_dump(mode="json"),
    }


@router.delete("/overrides")
def api_edi_delete_override(
    company_id: int = Query(...),
    fiscal_year_id: int = Query(...),
    form_code: str = Query(...),
    zone_code: str = Query(...),
    millesime: Optional[int] = Query(None),
    regime: Optional[str] = Query(None),
    tax_system: Optional[str] = Query(None),
    sci_complete: bool = Query(False),
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Supprime une surcharge manuelle persistée et rétablit le calcul automatique PCG."""
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

    target_millesime = int(millesime) if millesime else fy.millesime
    actor = current_actor_name(x_zl_actor)
    existing = (
        db.query(LiasseZoneOverride)
        .filter(
            LiasseZoneOverride.company_id == company_id,
            LiasseZoneOverride.fiscal_year_id == fiscal_year_id,
            LiasseZoneOverride.millesime == target_millesime,
            LiasseZoneOverride.form_code == form_code,
            LiasseZoneOverride.zone_code == zone_code,
        )
        .first()
    )
    deleted = False
    if existing:
        old_val = existing.override_value
        db.delete(existing)
        db.commit()
        deleted = True
        append_audit_block(
            db=db,
            company_id=company_id,
            event_type="SUPPRESSION_SURCHARGE_LIASSE",
            reference=f"{form_code}:{zone_code}",
            payload={
                "millesime": target_millesime,
                "form_code": form_code,
                "zone_code": zone_code,
                "removed_value": old_val,
            },
            actor_name=actor,
        )
        db.commit()

    pivot, report, _company, _fy = _builder.build_from_company_db(
        db=db,
        company_id=company_id,
        fiscal_year_id=fiscal_year_id,
        millesime_override=target_millesime,
        regime_override=regime,
        tax_system_override=tax_system,
        sci_complete=sci_complete,
        strict=False,
    )
    return {
        "deleted": deleted,
        "millesime": report["millesime"],
        "is_valid": report["is_valid"],
        "overrides_count": report.get("overrides_count", 0),
        "validation_results": report["validation_results"],
        "blocking_errors": report["blocking_errors"],
        "forms_ui": report["forms_ui"],
        "pivot": pivot.model_dump(mode="json"),
    }
