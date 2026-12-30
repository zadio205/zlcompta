import json
from typing import List, Optional
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session
from ..database import get_db
from ..millesimes import (
    clone_millesime,
    get_millesime,
    import_millesime_json,
    list_millesimes,
    save_millesime_pack,
)
from ..models import EdiTransmission
from ..schemas import ApiModel, EdiGenerateRequest
from ..services.edi import (
    build_tva_pdf,
    compute_liasse_fiscale,
    compute_tva_declaration,
    generate_edi_transmission,
)
from ..services.edi.transmission_status import transmission_flags
from ..services.plaquette_cerfa import (
    build_cerfa_plaquette_pdf,
    form_start_pages,
    get_plaquette_catalog_for_company,
    send_selected_forms_edi_tdfc,
)

router = APIRouter(prefix="/api/companies/{company_id}/edi", tags=["EDI-TDFC, EDI-TVA & EDI-PAIEMENT"])
plaquette_router = APIRouter(prefix="/api/companies/{company_id}/plaquette", tags=["Plaquette & Formulaires CERFA"])
millesimes_router = APIRouter(prefix="/api/millesimes", tags=["Gestionnaire de Millésimes DGFiP"])


class PlaquetteSelectionReq(ApiModel):
    fiscal_year_id: int
    selected_codes: List[str] = []


class MillesimeCloneReq(ApiModel):
    from_year: int = 2026
    to_year: int = 2027
    label: Optional[str] = None
    campaign_open_tdfc: Optional[str] = None
    campaign_open_tva: Optional[str] = None
    campaign_open_paiement: Optional[str] = None


class MillesimeUpdateReq(ApiModel):
    label: Optional[str] = None
    campaign_open_tdfc: Optional[str] = None
    campaign_open_tva: Optional[str] = None
    campaign_open_paiement: Optional[str] = None
    dgfip_acceptance_deadline: Optional[str] = None
    is_reduced_rate: Optional[float] = None
    is_reduced_threshold: Optional[float] = None
    is_normal_rate: Optional[float] = None
    cir_operating_rate: Optional[float] = None
    cii_rate: Optional[float] = None
    cvae_rate_max: Optional[float] = None
    cerfa_revisions: Optional[dict] = None
    tables_schema: Optional[dict] = None
    notes: Optional[List[str]] = None


# === PLAQUETTE & FORMULAIRES CERFA ===
@plaquette_router.get("/catalog")
def api_plaquette_catalog(
    company_id: int,
    fiscal_year_id: int = Query(...),
    millesime: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    return get_plaquette_catalog_for_company(db, company_id, fiscal_year_id, millesime_override=millesime)


@plaquette_router.get("/pdf")
def api_plaquette_pdf_get(
    company_id: int,
    fiscal_year_id: int = Query(...),
    codes: Optional[str] = Query(None),
    disposition: str = Query("inline"),
    strict: bool = Query(False),
    millesime: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    selected = [c.strip() for c in codes.split(",") if c.strip()] if codes else None
    pdf = build_cerfa_plaquette_pdf(
        db, company_id, fiscal_year_id, selected, strict=strict, millesime_override=millesime
    )
    disp = "attachment" if disposition == "attachment" else "inline"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disp}; filename="plaquette-cerfa-zlcompta.pdf"',
            "X-Form-Pages": json.dumps(form_start_pages(pdf)),
        },
    )


@plaquette_router.post("/pdf")
def api_plaquette_pdf_post(company_id: int, payload: PlaquetteSelectionReq, db: Session = Depends(get_db)):
    pdf = build_cerfa_plaquette_pdf(db, company_id, payload.fiscal_year_id, payload.selected_codes)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="plaquette-cerfa-zlcompta.pdf"'},
    )


@plaquette_router.post("/send-edi-tdfc")
def api_plaquette_send_edi(company_id: int, payload: PlaquetteSelectionReq, db: Session = Depends(get_db)):
    tx = send_selected_forms_edi_tdfc(db, company_id, payload.fiscal_year_id, payload.selected_codes)
    return {
        "id": tx.id,
        "millesime": tx.millesime,
        "procedure": tx.procedure,
        "form_code": tx.form_code,
        "period_label": tx.period_label,
        "status": tx.status,
        **transmission_flags(tx),
        "interchange_ref": tx.interchange_ref,
        "warnings": getattr(tx, "edi_warnings", []),
        "edifact_payload": tx.edifact_payload,
        "contrl_ack": tx.contrl_ack,
        "autack_signature": tx.autack_signature,
        "amount_due": tx.amount_due,
        "created_at": tx.created_at.isoformat(),
    }


# === GESTIONNAIRE DE MILLÉSIMES ÉVOLUTIFS ===
@millesimes_router.get("")
def api_list_millesimes():
    return list_millesimes()


@millesimes_router.get("/{year}/export")
def api_export_millesime(year: int):
    pack = get_millesime(year)
    raw = json.dumps(pack, ensure_ascii=False, indent=2).encode("utf-8")
    return Response(
        content=raw,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="zlcompta-millesime-{year}.json"'},
    )


@millesimes_router.post("/clone")
def api_clone_millesime(payload: MillesimeCloneReq):
    overrides = {
        k: v
        for k, v in payload.model_dump().items()
        if k not in ("from_year", "to_year") and v is not None
    }
    try:
        return clone_millesime(payload.from_year, payload.to_year, overrides)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@millesimes_router.put("/{year}")
def api_update_millesime(year: int, payload: MillesimeUpdateReq):
    if get_millesime(year)["millesime"] != year:  # année inconnue : le plus récent est renvoyé à la place
        raise HTTPException(status_code=404, detail=f"Le millésime {year} n'existe pas : préparez-le d'abord depuis un autre.")
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    updates["millesime"] = year
    return save_millesime_pack(updates)


@millesimes_router.post("/import")
async def api_import_millesime(file: UploadFile = File(...)):
    raw = await file.read()
    try:
        return import_millesime_json(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# === TÉLÉTRANSMISSION EDI (TDFC, TVA, PAIEMENT) ===
@router.get("/liasse")
def get_liasse(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return compute_liasse_fiscale(db, company_id, fiscal_year_id)


@router.get("/tva")
def get_tva(
    company_id: int,
    fiscal_year_id: int = Query(...),
    period_code: Optional[str] = None,
    exigibilite: str = "DEBITS",
    db: Session = Depends(get_db),
):
    return compute_tva_declaration(db, company_id, fiscal_year_id, period_code, exigibilite)


@router.get("/tva/pdf")
def get_tva_pdf(
    company_id: int,
    fiscal_year_id: int = Query(...),
    period_code: Optional[str] = None,
    exigibilite: str = "DEBITS",
    db: Session = Depends(get_db),
):
    """Déclaration de TVA de la période sur l'imprimé officiel (3310-CA3-SD ou 3517-S-SD)."""
    pdf, filename = build_tva_pdf(db, company_id, fiscal_year_id, period_code, exigibilite)
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{filename}"'})


@router.get("/transmissions")
def list_transmissions(company_id: int, db: Session = Depends(get_db)):
    rows = (
        db.query(EdiTransmission)
        .filter(EdiTransmission.company_id == company_id)
        .order_by(EdiTransmission.created_at.desc())
        .all()
    )
    return [
        {
            "id": r.id,
            "fiscal_year_id": r.fiscal_year_id,
            "millesime": r.millesime,
            "procedure": r.procedure,
            "form_code": r.form_code,
            "period_label": r.period_label,
            "status": r.status,
            **transmission_flags(r),
            "interchange_ref": r.interchange_ref,
            "edifact_payload": r.edifact_payload,
            "contrl_ack": r.contrl_ack,
            "autack_signature": r.autack_signature,
            "amount_due": r.amount_due,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/generate")
def generate_edi(company_id: int, payload: EdiGenerateRequest, db: Session = Depends(get_db)):
    tx = generate_edi_transmission(
        db=db,
        company_id=company_id,
        fiscal_year_id=payload.fiscal_year_id,
        procedure=payload.procedure,
        period_label=payload.period_label,
        tax_type=payload.tax_type,
        amount_override=payload.amount_override,
        period_code=payload.period_code,
        exigibilite=payload.exigibilite,
    )
    return {
        "id": tx.id,
        "millesime": tx.millesime,
        "procedure": tx.procedure,
        "form_code": tx.form_code,
        "period_label": tx.period_label,
        "status": tx.status,
        **transmission_flags(tx),
        "interchange_ref": tx.interchange_ref,
        "edifact_payload": tx.edifact_payload,
        "contrl_ack": tx.contrl_ack,
        "autack_signature": tx.autack_signature,
        "amount_due": tx.amount_due,
        "created_at": tx.created_at.isoformat(),
    }
