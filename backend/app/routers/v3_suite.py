"""
Router unifié ZLCompta v3 — Tous les 6 packs du benchmark :
1. Révision par Cycles, Feuilles Maîtresses N/N-1 (Flux Analysis) & Cadrage TVA
2. Import FEC 18 colonnes, Import OD Paie (Silae/DSN), Lettrage Auto & Réimputation en Masse
3. OCR Factures + Visionneuse PDF + GED (Dossier Permanent & Annuel)
4. Emprunts & ICNE (168840) + Comptabilité Analytique Multi-Axes & Budgets
5. CRM Tiers (API INSEE SIREN), Devis -> Facture Factur-X -> Avoir, Balance Âgée & Relances
6. Notes de Frais / IK, Multi-Devises (476/477), Consolidation Groupe & Conformité LAB/KYC
"""
import json
import mimetypes
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import Field, ValidationError
from sqlalchemy.orm import Session, lazyload
from ..actor import current_actor_name
from ..auth.context import current_user, require_expert_comptable
from ..database import get_db
from ..models import (
    AnalyticAllocation,
    BillingSubscription,
    BudgetLine,
    CommercialDoc,
    Company,
    ExpenseReport,
    FiscalYear,
    FxOperation,
    GedDocument,
    JournalEntry,
    LeasingContract,
    Loan,
    SupplierOcrRule,
    ThirdParty,
)
from ..schemas import ApiModel, InvoiceLineIn
from ..services.crm_billing import (
    compute_aged_balance,
    convert_quote_to_invoice,
    create_credit_note_from_invoice,
    create_deposit_invoice,
    create_document,
    lookup_siren_insee,
    serialize_documents,
)
from ..services.ged_ocr import (
    GED_DIR,
    audit_and_fix_ged_directions,
    book_ged_documents_batch,
    compute_company_ged_duplicates_map,
    is_ged_doc_prefilled,
    render_ged_pdf_preview_pages,
    save_ged_document,
    upsert_supplier_ocr_rule,
)
from ..services.storage import get_dossier_previews_dir, resolve_ged_path
from ..services.ocr_engine import (
    _FALSE_INVOICE_WORDS,
    extract_invoice_number_from_text,
    matches_active_company,
)
from ..services.imports_mass import (
    apply_fec_post_import_suggestions,
    auto_lettrage_mass,
    decode_fec_bytes,
    detect_fec_post_import_suggestions,
    import_fec_file,
    import_payroll_od,
    mass_reclassify_account,
)
from ..services.payroll_import import PayrollFileOptions, import_payroll_file, preview_payroll_file
from ..services.contract_import import (
    build_leasing_excel_template,
    build_loan_excel_template,
    parse_leasing_document,
    parse_loan_document,
)
from ..services.loans_analytics import (
    book_leasing_rent,
    book_loan_icne,
    book_loan_installment,
    compute_leasing_schedule_summary,
    compute_loan_schedule,
    get_analytics_and_budget,
    get_leasings_overview,
    get_loans_overview,
)
from ..services.nfe_fx_conso_lab import (
    book_expense_report,
    book_fx_conversion_entries,
    compute_fx_revaluation,
    compute_group_consolidation,
    compute_ik_amount,
    get_or_create_lab,
)
from ..services.paf import append_audit_block
from ..services.pdf_engine import _eur, build_table_pdf
from ..services.revision import (
    compute_detailed_tva_cadrage,
    generate_tva_od,
    get_account_workpaper,
    get_revision_dossier,
    point_all_account_lines,
    post_revision_od_for_account,
    reclassify_single_line,
    toggle_line_pointage,
    update_account_revision_state,
    update_revision_cycle,
)

router = APIRouter(prefix="/api", tags=["ZLCompta v3 — Suite Complète Cabinet & ERP"])


# === 1. RÉVISION PAR CYCLES & CADRAGE TVA ===
class RevisionUpdateReq(ApiModel):
    status: Optional[str] = None
    reviewer_comment: Optional[str] = None
    client_question: Optional[str] = None
    client_answer: Optional[str] = None
    guide_items: Optional[list] = None


@router.get("/companies/{company_id}/v3/revision")
def api_get_revision(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return get_revision_dossier(db, company_id, fiscal_year_id)


@router.patch("/companies/{company_id}/v3/revision/cycles/{cycle_id}")
def api_patch_cycle(
    company_id: int,
    cycle_id: int,
    payload: RevisionUpdateReq,
    x_zl_actor: Optional[str] = Header(default=None),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    if payload.status == "VALIDE_EC":
        require_expert_comptable("Validation du cycle")
    me = current_user()
    return update_revision_cycle(
        db,
        company_id,
        cycle_id,
        payload.status,
        payload.reviewer_comment,
        payload.client_question,
        payload.client_answer,
        payload.guide_items,
        actor_name=current_actor_name(x_zl_actor),
        role=me.role if me else x_zl_role,
    )


class TvaOdGenerateReq(ApiModel):
    fiscal_year_id: int
    mode: str = "CA3"  # CA3 | REGULARISATION
    period_label: Optional[str] = None
    od_date: Optional[date] = None
    period_code: Optional[str] = None
    round_to_euro: bool = False


@router.get("/companies/{company_id}/v3/revision/tva/cadrage")
def api_get_tva_cadrage(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return compute_detailed_tva_cadrage(db, company_id, fiscal_year_id)


@router.post("/companies/{company_id}/v3/revision/tva/generate-od")
def api_generate_tva_od(
    company_id: int,
    payload: TvaOdGenerateReq,
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    actor = current_actor_name(x_zl_actor)
    return generate_tva_od(
        db=db,
        company_id=company_id,
        fiscal_year_id=payload.fiscal_year_id,
        mode=payload.mode,
        period_label=payload.period_label,
        od_date=payload.od_date,
        actor_name=actor,
        period_code=payload.period_code,
        round_to_euro=payload.round_to_euro,
    )


class RevisionSettingsReq(ApiModel):
    materiality_amount: float = 500.0
    materiality_pct_ca: float = 1.0


class TvaLockReq(ApiModel):
    fiscal_year_id: int
    period_code: str
    exigibilite: str = "DEBITS"


class CutoffProrataReq(ApiModel):
    fiscal_year_id: int
    cutoff_type: str  # CCA | PCA | FNP | FAE
    base_account: str
    label: str
    total_amount_ht: float
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    tva_rate: float = 0.0
    auto_extourne_n1: bool = True
    comp_aux_num: Optional[str] = None
    comp_aux_lib: Optional[str] = None


class DoubtfulReceivableReq(ApiModel):
    fiscal_year_id: int
    client_name: str
    amount_ttc: float
    tva_rate: float = 20.0
    provision_pct: float = 50.0
    comp_aux_num: Optional[str] = None
    action: str = "RECLASS_AND_PROVISION"
    client_account: str = "411000"


class StockVariationReq(ApiModel):
    fiscal_year_id: int
    stock_account: str
    initial_stock: float = 0.0
    final_stock: float = 0.0
    label: str = "Inventaire physique des stocks"
    variation_account: Optional[str] = None
    initial_depreciation: float = 0.0
    final_depreciation: float = 0.0
    depreciation_account: Optional[str] = None


@router.get("/companies/{company_id}/v3/revision/settings")
def api_get_revision_settings(company_id: int, db: Session = Depends(get_db)):
    from ..services.revision_pro import get_or_create_revision_settings
    s = get_or_create_revision_settings(db, company_id)
    return {
        "company_id": s.company_id,
        "materiality_amount": float(s.materiality_amount or 500.0),
        "materiality_pct_ca": float(s.materiality_pct_ca or 1.0),
    }


@router.put("/companies/{company_id}/v3/revision/settings")
def api_put_revision_settings(company_id: int, payload: RevisionSettingsReq, db: Session = Depends(get_db)):
    from ..services.revision_pro import get_or_create_revision_settings
    s = get_or_create_revision_settings(db, company_id)
    s.materiality_amount = max(0.0, float(payload.materiality_amount))
    s.materiality_pct_ca = max(0.0, float(payload.materiality_pct_ca))
    db.commit()
    db.refresh(s)
    return {
        "company_id": s.company_id,
        "materiality_amount": float(s.materiality_amount),
        "materiality_pct_ca": float(s.materiality_pct_ca),
    }


@router.get("/companies/{company_id}/v3/revision/tva/periodic")
def api_get_periodic_tva(
    company_id: int,
    fiscal_year_id: int = Query(...),
    period_code: str = Query(default="ANNUEL"),
    exigibilite: str = Query(default="DEBITS"),
    db: Session = Depends(get_db),
):
    from ..services.revision_pro import compute_periodic_tva_cadrage
    return compute_periodic_tva_cadrage(db, company_id, fiscal_year_id, period_code, exigibilite)


@router.post("/companies/{company_id}/v3/revision/tva/lock-period")
def api_lock_tva_period(
    company_id: int,
    payload: TvaLockReq,
    x_zl_actor: Optional[str] = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    from ..services.revision_pro import lock_tva_period
    return lock_tva_period(
        db,
        company_id,
        payload.fiscal_year_id,
        payload.period_code,
        payload.exigibilite,
        actor=current_actor_name(x_zl_actor),
    )


@router.delete("/companies/{company_id}/v3/revision/tva/lock-period/{lock_id}")
def api_unlock_tva_period(
    company_id: int,
    lock_id: int,
    x_zl_actor: Optional[str] = Header(default="Cabinet"),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    from ..services.revision_pro import unlock_tva_period
    return unlock_tva_period(db, company_id, lock_id, actor=current_actor_name(x_zl_actor), role=x_zl_role)


@router.post("/companies/{company_id}/v3/revision/cutoff-prorata")
def api_cutoff_prorata(
    company_id: int,
    payload: CutoffProrataReq,
    x_zl_actor: Optional[str] = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    from ..services.revision_pro import generate_cutoff_prorata_with_extourne
    return generate_cutoff_prorata_with_extourne(
        db,
        company_id,
        payload.fiscal_year_id,
        payload.cutoff_type,
        payload.base_account,
        payload.label,
        payload.total_amount_ht,
        payload.period_start,
        payload.period_end,
        payload.tva_rate,
        payload.auto_extourne_n1,
        comp_aux_num=payload.comp_aux_num,
        comp_aux_lib=payload.comp_aux_lib,
        actor=current_actor_name(x_zl_actor),
    )


@router.post("/companies/{company_id}/v3/revision/doubtful-receivable")
def api_doubtful_receivable(
    company_id: int,
    payload: DoubtfulReceivableReq,
    x_zl_actor: Optional[str] = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    from ..services.revision_pro import post_doubtful_receivable_od
    return post_doubtful_receivable_od(
        db,
        company_id,
        payload.fiscal_year_id,
        payload.client_name,
        payload.amount_ttc,
        payload.tva_rate,
        payload.provision_pct,
        payload.comp_aux_num,
        action=payload.action,
        client_account=payload.client_account,
        actor=current_actor_name(x_zl_actor),
    )


@router.post("/companies/{company_id}/v3/revision/stock-variation")
def api_stock_variation(
    company_id: int,
    payload: StockVariationReq,
    x_zl_actor: Optional[str] = Header(default="Cabinet"),
    db: Session = Depends(get_db),
):
    from ..services.revision_pro import post_stock_variation_od
    return post_stock_variation_od(
        db,
        company_id,
        payload.fiscal_year_id,
        payload.stock_account,
        payload.initial_stock,
        payload.final_stock,
        payload.label,
        payload.variation_account,
        initial_depreciation=payload.initial_depreciation,
        final_depreciation=payload.final_depreciation,
        depreciation_account=payload.depreciation_account,
        actor=current_actor_name(x_zl_actor),
    )


@router.get("/companies/{company_id}/v3/revision/cutoff-proposals")
def api_cutoff_proposals(
    company_id: int,
    fiscal_year_id: int = Query(...),
    db: Session = Depends(get_db),
):
    from ..services.revision_pro import compute_cutoff_proposals
    return compute_cutoff_proposals(db, company_id, fiscal_year_id)


@router.get("/companies/{company_id}/v3/revision/doubtful-proposals")
def api_doubtful_proposals(
    company_id: int,
    fiscal_year_id: int = Query(...),
    min_age_days: int = Query(default=365, ge=0, le=3650),
    db: Session = Depends(get_db),
):
    from ..services.revision_pro import compute_doubtful_receivable_proposals
    return compute_doubtful_receivable_proposals(db, company_id, fiscal_year_id, min_age_days=min_age_days)


@router.get("/companies/{company_id}/v3/revision/inventory-entries")
def api_list_inventory_entries(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    from ..services.revision_pro import list_inventory_cutoff_entries
    return list_inventory_cutoff_entries(db, company_id, fiscal_year_id)


@router.get("/companies/{company_id}/v3/revision/dossier-pdf")
def api_revision_dossier_pdf(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    from ..services.revision_pro import build_full_revision_dossier_pdf
    pdf = build_full_revision_dossier_pdf(db, company_id, fiscal_year_id)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="dossier-revision-{company_id}-{fiscal_year_id}.pdf"'},
    )


@router.get("/companies/{company_id}/v3/anomalies")
def api_company_anomalies(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    from ..services.revision_pro import compute_company_anomalies
    return compute_company_anomalies(db, company_id, fiscal_year_id)


# === 2. IMPORT FEC, OD PAIE, LETTRAGE AUTO & RÉIMPUTATION ===
class PayrollOdReq(ApiModel):
    fiscal_year_id: int
    period_label: str
    od_date: date
    salaires_bruts: float
    charges_patronales: float
    charges_salariales: float
    pas_impot_source: float = 0.0


class ReclassifyReq(ApiModel):
    fiscal_year_id: int
    from_account: str
    to_account: str


@router.post("/companies/{company_id}/v3/import-fec")
async def api_import_fec(
    company_id: int,
    fiscal_year_id: int = Query(...),
    file: UploadFile = File(...),
    attach_documents: bool = Form(False),
    documents: List[UploadFile] = File(default=[]),
    third_party_mode: str = Form("COLLECTIVE_ONLY"),
    supplier_roots: str = Form("09,08,F,FRN,FOU"),
    client_roots: str = Form("01,C,CLI,CLT"),
    target_supplier_prefix: str = Form(""),
    target_client_prefix: str = Form(""),
    keep_validated: bool = Form(False),
    db: Session = Depends(get_db),
):
    raw_bytes = await file.read()
    raw = decode_fec_bytes(raw_bytes)
    doc_payloads = []
    if attach_documents and documents:
        for d in documents:
            if d and d.filename:
                doc_payloads.append((d.filename, await d.read(), d.content_type or ""))
    return import_fec_file(
        db,
        company_id,
        fiscal_year_id,
        raw,
        documents=doc_payloads,
        attach_documents=attach_documents,
        fec_filename=file.filename or "",
        third_party_mode=third_party_mode,
        supplier_roots=supplier_roots,
        client_roots=client_roots,
        target_supplier_prefix=target_supplier_prefix,
        target_client_prefix=target_client_prefix,
        keep_validated=keep_validated,
    )


@router.post("/companies/{company_id}/v3/import-payroll")
def api_import_payroll(company_id: int, payload: PayrollOdReq, db: Session = Depends(get_db)):
    return import_payroll_od(
        db,
        company_id,
        payload.fiscal_year_id,
        payload.period_label,
        payload.od_date,
        payload.salaires_bruts,
        payload.charges_patronales,
        payload.charges_salariales,
        payload.pas_impot_source,
    )


def _payroll_options(raw: str) -> PayrollFileOptions:
    try:
        return PayrollFileOptions.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail="Réglages de l'import de paie illisibles.") from exc


@router.post("/companies/{company_id}/v3/payroll-file/preview")
def api_preview_payroll_file(
    company_id: int, fiscal_year_id: int = Query(...), file: UploadFile = File(...), options: str = Form("{}"), db: Session = Depends(get_db)
):
    return preview_payroll_file(db, company_id, fiscal_year_id, file.file.read(), _payroll_options(options))


@router.post("/companies/{company_id}/v3/payroll-file/import")
def api_import_payroll_file(
    company_id: int, fiscal_year_id: int = Query(...), file: UploadFile = File(...), options: str = Form("{}"), db: Session = Depends(get_db)
):
    return import_payroll_file(db, company_id, fiscal_year_id, file.file.read(), _payroll_options(options))


@router.post("/companies/{company_id}/v3/auto-lettrage")
def api_auto_lettrage(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return auto_lettrage_mass(db, company_id, fiscal_year_id)


@router.post("/companies/{company_id}/v3/mass-reclassify")
def api_mass_reclassify(company_id: int, payload: ReclassifyReq, db: Session = Depends(get_db)):
    return mass_reclassify_account(db, company_id, payload.fiscal_year_id, payload.from_account, payload.to_account)


# === 3. OCR FACTURES + VISIONNEUSE PDF + GED ===
class SupplierOcrRuleReq(ApiModel):
    siren: str
    supplier_name: str = ""
    default_account_num: str
    default_journal_code: str = "AC"
    default_tva_rate: float = 20.0


class GedBatchBookItem(ApiModel):
    doc_id: int
    account_num: Optional[str] = None
    journal_code: Optional[str] = "AC"
    supplier_name: Optional[str] = None
    siren: Optional[str] = None
    invoice_number: Optional[str] = None
    issue_date: Optional[str] = None
    amount_ht: Optional[float] = None
    amount_tva: Optional[float] = None
    amount_ttc: Optional[float] = None
    tva_rate: Optional[float] = None
    memorize_rule: bool = True


class GedBatchBookReq(ApiModel):
    fiscal_year_id: int
    items: List[GedBatchBookItem]


class GedUpdateReq(ApiModel):
    category: Optional[str] = None
    folder: Optional[str] = None
    status: Optional[str] = None
    ocr_data: Optional[dict] = None


class GedAttachReq(ApiModel):
    entry_id: int


class GedDuplicateDecisionReq(ApiModel):
    decision: str
    detach_if_linked: bool = False


class GedFixDirectionsReq(ApiModel):
    doc_ids: Optional[List[int]] = None


def _delete_ged_doc_row_and_files(db: Session, doc: GedDocument) -> None:
    doc_id = doc.id
    company_id = doc.company_id
    p = resolve_ged_path(doc.file_path, company_id)
    db.delete(doc)
    db.commit()
    if p and p.exists():
        try:
            p.unlink()
        except OSError:
            pass
    shutil.rmtree(get_dossier_previews_dir(company_id, doc_id), ignore_errors=True)
    shutil.rmtree(GED_DIR / "_previews" / f"doc_{doc_id}", ignore_errors=True)


def _compute_doc_direction_info(
    d: GedDocument,
    ocr_data: dict,
    company: Optional[Company],
    entry_by_id: dict,
) -> dict:
    cat_upper = str(d.category or "").strip().upper()
    if cat_upper not in ("ACHATS", "VENTES", "FACTURE"):
        return {"direction_mismatch": False, "direction_mismatch_detail": ""}

    reasons = []
    det_dir = str(ocr_data.get("detected_direction") or "").strip().upper()
    conf = str(ocr_data.get("direction_confidence") or "").strip().upper()
    ocr_ttc = float(ocr_data.get("amount_ttc") or 0.0)
    self_party = bool(
        company
        and matches_active_company(
            ocr_data.get("supplier_name"),
            ocr_data.get("siren"),
            company.name,
            company.siren,
        )
    )
    if self_party:
        reasons.append(f"Tiers lu = société du dossier ({ocr_data.get('supplier_name')})")

    if conf == "COMPANY_MATCH":
        if det_dir == "VENTE" and cat_upper == "ACHATS":
            reasons.append("Facture de vente classée dans Achats")
        elif det_dir == "ACHAT" and cat_upper == "VENTES":
            reasons.append("Facture d'achat classée dans Ventes")

    if d.linked_entry_id and d.linked_entry_id in entry_by_id:
        e_info = entry_by_id[d.linked_entry_id]
        e_jrn = e_info["journal_code"]
        e_ttc = e_info["total_ttc"]
        if conf == "COMPANY_MATCH" or self_party:
            expected_jrn = "VE" if (det_dir == "VENTE" or self_party) else "AC"
            if e_jrn != expected_jrn:
                reasons.append(f"Écriture {e_info['ecriture_num']} en {e_jrn} au lieu de {expected_jrn}")
        if ocr_ttc > 0 and e_ttc > 0 and abs(e_ttc - ocr_ttc) > 0.05:
            reasons.append(f"Montant écriture ({e_ttc:.2f} €) != facture ({ocr_ttc:.2f} €)")

    return {
        "direction_mismatch": bool(reasons),
        "direction_mismatch_detail": " • ".join(reasons),
    }


def _serialize_ged_doc(
    d: GedDocument,
    dup_info: Optional[dict] = None,
    direction_info: Optional[dict] = None,
) -> dict:
    p = resolve_ged_path(d.file_path, d.company_id)
    file_size = p.stat().st_size if (p and p.exists()) else 0
    ocr_data = json.loads(d.ocr_summary or "{}")
    if isinstance(ocr_data, dict):
        inv = str(ocr_data.get("invoice_number") or "").strip()
        if not inv or inv.upper() in _FALSE_INVOICE_WORDS:
            healed = extract_invoice_number_from_text(str(ocr_data.get("raw_excerpt") or ""), d.filename or "")
            if healed:
                ocr_data["invoice_number"] = healed
    dup_decision = ocr_data.get("duplicate_decision") if isinstance(ocr_data, dict) else None
    raw_status = str(d.status or "").strip().upper()
    if d.linked_entry_id or raw_status in ("COMPTABILISE", "RATTACHEE", "ARCHIVEE"):
        effective_status = d.status or "COMPTABILISE"
    elif raw_status == "A_VALIDER" or is_ged_doc_prefilled(ocr_data):
        effective_status = "A_VALIDER"
    else:
        effective_status = "A_TRAITER"
    return {
        "id": d.id,
        "folder": d.folder,
        "category": d.category,
        "filename": d.filename,
        "mime_type": d.mime_type,
        "file_size": file_size,
        "ocr_data": ocr_data if isinstance(ocr_data, dict) else {},
        "linked_entry_id": d.linked_entry_id,
        "status": effective_status,
        "uploaded_at": d.uploaded_at.isoformat(),
        "is_duplicate": bool((dup_info or {}).get("is_duplicate", False)),
        "duplicate_decision": dup_decision,
        "duplicate_reasons": list((dup_info or {}).get("reasons", [])),
        "duplicate_matches": list((dup_info or {}).get("matches", [])),
        "direction_mismatch": bool((direction_info or {}).get("direction_mismatch", False)),
        "direction_mismatch_detail": str((direction_info or {}).get("direction_mismatch_detail", "")),
    }


def _serialize_supplier_rule(r: SupplierOcrRule) -> dict:
    return {
        "id": r.id,
        "company_id": r.company_id,
        "siren": r.siren,
        "supplier_name": r.supplier_name,
        "default_account_num": r.default_account_num,
        "default_journal_code": r.default_journal_code,
        "default_tva_rate": float(r.default_tva_rate or 20.0),
        "usage_count": int(r.usage_count or 1),
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


@router.get("/companies/{company_id}/v3/ged")
def api_list_ged(
    company_id: int,
    folder: Optional[str] = None,
    fiscal_year_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    all_docs = (
        db.query(GedDocument)
        .filter(GedDocument.company_id == company_id)
        .order_by(GedDocument.uploaded_at.desc())
        .all()
    )
    company = db.query(Company).filter(Company.id == company_id).first()
    linked_ids = [d.linked_entry_id for d in all_docs if d.linked_entry_id]
    entry_by_id = {}
    if linked_ids:
        for e in db.query(JournalEntry).filter(JournalEntry.id.in_(linked_ids)).all():
            entry_by_id[e.id] = {
                "journal_code": (e.journal_code or "").upper(),
                "ecriture_num": e.ecriture_num,
                "total_ttc": round(sum(float(l.debit or 0.0) for l in e.lines), 2),
                "status": e.status,
            }
    dup_map = compute_company_ged_duplicates_map(all_docs)
    docs = all_docs
    if folder:
        docs = [d for d in docs if d.folder == folder]
    if fiscal_year_id is not None:
        docs = [d for d in docs if d.fiscal_year_id is None or d.fiscal_year_id == fiscal_year_id]
    out = []
    for d in docs:
        try:
            ocr_dict = json.loads(d.ocr_summary or "{}")
            if not isinstance(ocr_dict, dict):
                ocr_dict = {}
        except Exception:
            ocr_dict = {}
        dir_info = _compute_doc_direction_info(d, ocr_dict, company, entry_by_id)
        ser = _serialize_ged_doc(d, dup_map.get(d.id), dir_info)
        ser["fiscal_year_id"] = d.fiscal_year_id
        ser["linked_entry_status"] = entry_by_id.get(d.linked_entry_id, {}).get("status") if d.linked_entry_id else None
        out.append(ser)
    return out


@router.get("/companies/{company_id}/v3/ged/direction-audit")
def api_audit_ged_directions(company_id: int, db: Session = Depends(get_db)):
    return audit_and_fix_ged_directions(db, company_id, apply_fix=False)


@router.post("/companies/{company_id}/v3/ged/fix-directions")
def api_fix_ged_directions(
    company_id: int,
    payload: Optional[GedFixDirectionsReq] = None,
    x_zl_actor: Optional[str] = Header(default=None),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    actor = current_actor_name(x_zl_actor)
    role = (x_zl_role or "EXPERT_COMPTABLE").strip()
    return audit_and_fix_ged_directions(
        db,
        company_id,
        apply_fix=True,
        doc_ids=payload.doc_ids if payload else None,
        actor_name=actor,
        actor_role=role,
    )


@router.post("/companies/{company_id}/v3/ged/upload")
async def api_upload_ged(
    company_id: int,
    fiscal_year_id: Optional[int] = Query(None),
    folder: str = Query("ANNUEL"),
    category: str = Query("FACTURE"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if fiscal_year_id is not None and (folder or "ANNUEL").upper() == "ANNUEL":
        fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
        if not fy:
            raise HTTPException(status_code=404, detail="Exercice introuvable.")
        if fy.is_closed:
            raise HTTPException(status_code=400, detail="Exercice clôturé : dépôt de document annuel interdit.")
    raw = await file.read()
    doc = save_ged_document(db, company_id, fiscal_year_id, folder, category, file.filename or "document.pdf", file.content_type or "application/pdf", raw, run_ocr=(category.upper() in ("FACTURE", "ACHATS", "VENTES")))
    all_docs = db.query(GedDocument).filter(GedDocument.company_id == company_id).all()
    dup_map = compute_company_ged_duplicates_map(all_docs)
    ser = _serialize_ged_doc(doc, dup_map.get(doc.id))
    ser["fiscal_year_id"] = doc.fiscal_year_id
    return ser


@router.post("/companies/{company_id}/v3/ged/{doc_id}/re-ocr")
def api_re_ocr_ged(company_id: int, doc_id: int, db: Session = Depends(get_db)):
    from ..services.ocr_engine import extract_invoice_with_free_ocr

    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    p = resolve_ged_path(doc.file_path, company_id) if doc else None
    if not doc or not p or not p.exists():
        raise HTTPException(status_code=404, detail="Fichier GED introuvable.")
    company = db.query(Company).filter(Company.id == company_id).first()
    raw_bytes = p.read_bytes()
    ocr = extract_invoice_with_free_ocr(
        raw_bytes,
        doc.filename or "document.pdf",
        db=db,
        company_name=company.name if company else "",
        company_siren=company.siren if company else "",
        upload_category=doc.category or "",
    )
    try:
        prev = json.loads(doc.ocr_summary or "{}")
    except Exception:
        prev = {}
    for k in ("file_sha256", "duplicate_decision", "duplicate_kept_ids"):
        if k in prev:
            ocr[k] = prev[k]
    doc.ocr_summary = json.dumps(ocr, ensure_ascii=False)
    if not doc.linked_entry_id and doc.status != "ARCHIVEE":
        doc.status = "A_VALIDER" if is_ged_doc_prefilled(ocr) else "A_TRAITER"
    db.commit()
    db.refresh(doc)
    return _serialize_ged_doc(doc)


@router.patch("/companies/{company_id}/v3/ged/{doc_id}")
def api_update_ged(company_id: int, doc_id: int, payload: GedUpdateReq, db: Session = Depends(get_db)):
    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Pièce GED introuvable.")
    if payload.category is not None:
        doc.category = payload.category
    if payload.folder is not None:
        doc.folder = payload.folder
    if payload.status is not None:
        doc.status = payload.status
    if payload.ocr_data is not None:
        doc.ocr_summary = json.dumps(payload.ocr_data, ensure_ascii=False)
    db.commit()
    db.refresh(doc)
    return _serialize_ged_doc(doc)


@router.post("/companies/{company_id}/v3/ged/{doc_id}/attach")
def api_attach_ged(
    company_id: int,
    doc_id: int,
    payload: GedAttachReq,
    x_zl_actor: Optional[str] = Header(default=None),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Pièce GED introuvable.")
    entry = db.query(JournalEntry).filter(JournalEntry.id == payload.entry_id, JournalEntry.company_id == company_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Écriture comptable introuvable.")
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : rattachement interdit.")
    doc.linked_entry_id = entry.id
    doc.status = "RATTACHEE"
    append_audit_block(
        db,
        company_id=company_id,
        event_type="GED_ATTACH",
        reference=entry.ecriture_num,
        payload={"doc_id": doc.id, "filename": doc.filename, "entry_id": entry.id},
        actor_name=x_zl_actor,
        actor_role=(x_zl_role or "EXPERT_COMPTABLE").strip(),
    )
    db.commit()
    db.refresh(doc)
    return _serialize_ged_doc(doc)


@router.post("/companies/{company_id}/v3/ged/{doc_id}/detach")
def api_detach_ged(
    company_id: int,
    doc_id: int,
    x_zl_actor: Optional[str] = Header(default=None),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Pièce GED introuvable.")
    old_eid = doc.linked_entry_id
    if old_eid:
        entry = db.query(JournalEntry).filter(JournalEntry.id == old_eid, JournalEntry.company_id == company_id).first()
        if entry:
            fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
            if fy and fy.is_closed:
                raise HTTPException(status_code=400, detail="Exercice clôturé : détachement interdit.")
            if (entry.status or "").upper() == "VALIDE":
                raise HTTPException(status_code=400, detail="Intangibilité PAF (Art. L.102 B LPF) : impossible de détacher un justificatif d'une écriture validée.")
    doc.linked_entry_id = None
    try:
        ocr_data = json.loads(doc.ocr_summary or "{}")
    except Exception:
        ocr_data = {}
    doc.status = "A_VALIDER" if is_ged_doc_prefilled(ocr_data) else "A_TRAITER"
    append_audit_block(
        db,
        company_id=company_id,
        event_type="GED_DETACH",
        reference=f"GED-{doc.id}",
        payload={"doc_id": doc.id, "filename": doc.filename, "old_entry_id": old_eid},
        actor_name=x_zl_actor,
        actor_role=(x_zl_role or "EXPERT_COMPTABLE").strip(),
    )
    db.commit()
    db.refresh(doc)
    return _serialize_ged_doc(doc)


@router.delete("/companies/{company_id}/v3/ged/{doc_id}")
def api_delete_ged(
    company_id: int,
    doc_id: int,
    x_zl_actor: Optional[str] = Header(default=None),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Pièce GED introuvable.")
    if doc.linked_entry_id:
        raise HTTPException(status_code=400, detail="Détachez d'abord la pièce de son écriture avant de la supprimer.")
    if doc.fiscal_year_id:
        fy = db.query(FiscalYear).filter(FiscalYear.id == doc.fiscal_year_id).first()
        if fy and fy.is_closed:
            raise HTTPException(status_code=400, detail="Exercice clôturé : suppression d'archive GED interdite.")
    append_audit_block(
        db,
        company_id=company_id,
        event_type="GED_DELETE",
        reference=f"GED-{doc.id}",
        payload={"doc_id": doc.id, "filename": doc.filename},
        actor_name=x_zl_actor,
        actor_role=(x_zl_role or "EXPERT_COMPTABLE").strip(),
    )
    _delete_ged_doc_row_and_files(db, doc)
    return {"deleted": True, "id": doc_id}


@router.post("/companies/{company_id}/v3/ged/{doc_id}/duplicate-decision")
def api_ged_duplicate_decision(
    company_id: int,
    doc_id: int,
    payload: GedDuplicateDecisionReq,
    db: Session = Depends(get_db),
):
    decision = str(payload.decision or "").strip().upper()
    if decision not in ("KEEP", "DELETE"):
        raise HTTPException(status_code=400, detail="Décision invalide : utilisez KEEP ou DELETE.")
    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Pièce GED introuvable.")

    if decision == "DELETE":
        if doc.linked_entry_id:
            linked_e = db.query(JournalEntry).filter(JournalEntry.id == doc.linked_entry_id, JournalEntry.company_id == company_id).first()
            if linked_e:
                fy_e = db.query(FiscalYear).filter(FiscalYear.id == linked_e.fiscal_year_id).first()
                if fy_e and fy_e.is_closed:
                    raise HTTPException(status_code=400, detail="Exercice clôturé : suppression de doublon interdite.")
                if (linked_e.status or "").upper() == "VALIDE":
                    raise HTTPException(status_code=400, detail="Intangibilité PAF : pièce rattachée à une écriture validée.")
        if doc.linked_entry_id and not payload.detach_if_linked:
            raise HTTPException(
                status_code=400,
                detail="Cette pièce est rattachée à une écriture comptable. Confirmez le détachement pour la supprimer.",
            )
        if doc.linked_entry_id and payload.detach_if_linked:
            doc.linked_entry_id = None
            doc.status = "A_TRAITER"
            db.flush()
        append_audit_block(
            db,
            company_id=company_id,
            event_type="GED_DUPLICATE_DELETE",
            reference=f"GED-{doc.id}",
            payload={"doc_id": doc.id, "filename": doc.filename},
        )
        _delete_ged_doc_row_and_files(db, doc)
        return {"decision": "DELETE", "deleted": True, "id": doc_id}

    all_docs = db.query(GedDocument).filter(GedDocument.company_id == company_id).all()
    dup_map = compute_company_ged_duplicates_map(all_docs)
    matched_ids = [
        int(m["matched_doc_id"])
        for m in (dup_map.get(doc.id, {}).get("matches") or [])
        if m.get("matched_doc_id") is not None
    ]
    ocr_data = json.loads(doc.ocr_summary or "{}")
    if not isinstance(ocr_data, dict):
        ocr_data = {}
    existing_kept = [int(x) for x in (ocr_data.get("duplicate_kept_ids") or []) if str(x).isdigit()]
    ocr_data["duplicate_decision"] = "KEEP"
    ocr_data["duplicate_kept_ids"] = sorted(set(existing_kept + matched_ids))
    doc.ocr_summary = json.dumps(ocr_data, ensure_ascii=False)
    db.commit()
    db.refresh(doc)
    return {
        "decision": "KEEP",
        "document": _serialize_ged_doc(
            doc,
            {"is_duplicate": False, "reasons": [], "matches": []},
        ),
    }


@router.post("/companies/{company_id}/v3/ged/auto-match")
def api_auto_match_ged(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    """Rapprochement automatique sûr des pièces GED 'À traiter' avec les écritures comptables par montant TTC unique."""
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : rapprochement automatique interdit.")
    pending_docs = (
        db.query(GedDocument)
        .filter(
            GedDocument.company_id == company_id,
            GedDocument.linked_entry_id.is_(None),
            GedDocument.status.in_(["A_TRAITER", "A_VALIDER", None]),
            (GedDocument.fiscal_year_id == fiscal_year_id) | (GedDocument.fiscal_year_id.is_(None)),
        )
        .all()
    )
    entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.journal_code.in_(["AC", "VE", "BQ", "OD"]),
        )
        .all()
    )
    already_linked = {
        d.linked_entry_id
        for d in db.query(GedDocument).filter(GedDocument.company_id == company_id, GedDocument.linked_entry_id.isnot(None)).all()
    }
    entry_totals = []
    for e in entries:
        if e.id in already_linked:
            continue
        tot = round(sum(float(l.debit or 0.0) for l in e.lines), 2)
        if tot > 0:
            entry_totals.append((e, tot))

    matched = []
    used_entries = set()
    for doc in pending_docs:
        ocr = json.loads(doc.ocr_summary or "{}")
        ttc = float(ocr.get("amount_ttc") or 0.0)
        if ttc <= 0:
            continue
        candidates = [e for e, tot in entry_totals if e.id not in used_entries and abs(tot - ttc) <= 0.05]
        if len(candidates) == 1:
            target = candidates[0]
            doc.linked_entry_id = target.id
            doc.status = "RATTACHEE"
            used_entries.add(target.id)
            matched.append({"doc_id": doc.id, "filename": doc.filename, "entry_id": target.id, "ecriture_num": target.ecriture_num, "amount_ttc": ttc})
    db.commit()
    return {"matched_count": len(matched), "matches": matched}


@router.post("/companies/{company_id}/v3/ged/upload-batch")
async def api_upload_ged_batch(
    company_id: int,
    fiscal_year_id: Optional[int] = Query(None),
    folder: str = Query("ANNUEL"),
    category: str = Query("FACTURE"),
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
):
    if fiscal_year_id is not None and (folder or "ANNUEL").upper() == "ANNUEL":
        fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
        if not fy:
            raise HTTPException(status_code=404, detail="Exercice introuvable.")
        if fy.is_closed:
            raise HTTPException(status_code=400, detail="Exercice clôturé : dépôt par lot interdit.")
    saved_docs = []
    for f in files:
        raw = await f.read()
        doc = save_ged_document(
            db,
            company_id,
            fiscal_year_id,
            folder,
            category,
            f.filename or "document.pdf",
            f.content_type or "application/pdf",
            raw,
            run_ocr=(category.upper() in ("FACTURE", "ACHATS", "VENTES")),
        )
        saved_docs.append(doc)
    all_docs = db.query(GedDocument).filter(GedDocument.company_id == company_id).all()
    dup_map = compute_company_ged_duplicates_map(all_docs)
    docs_out = [_serialize_ged_doc(doc, dup_map.get(doc.id)) for doc in saved_docs]
    dup_count = sum(1 for x in docs_out if x.get("is_duplicate"))
    return {"uploaded_count": len(docs_out), "duplicate_count": dup_count, "documents": docs_out}


@router.post("/companies/{company_id}/v3/ged/book-batch")
def api_book_ged_batch(
    company_id: int,
    payload: GedBatchBookReq,
    x_zl_actor: Optional[str] = Header(default=None),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    actor = current_actor_name(x_zl_actor)
    role = (x_zl_role or "EXPERT_COMPTABLE").strip()
    return book_ged_documents_batch(
        db=db,
        company_id=company_id,
        fiscal_year_id=payload.fiscal_year_id,
        items=[it.model_dump() for it in payload.items],
        actor_name=actor,
        actor_role=role,
    )


@router.get("/companies/{company_id}/v3/ged/supplier-rules")
def api_list_supplier_rules(company_id: int, db: Session = Depends(get_db)):
    rules = (
        db.query(SupplierOcrRule)
        .filter(SupplierOcrRule.company_id == company_id)
        .order_by(SupplierOcrRule.usage_count.desc(), SupplierOcrRule.updated_at.desc())
        .all()
    )
    return [_serialize_supplier_rule(r) for r in rules]


@router.put("/companies/{company_id}/v3/ged/supplier-rules")
def api_upsert_supplier_rule(company_id: int, payload: SupplierOcrRuleReq, db: Session = Depends(get_db)):
    rule = upsert_supplier_ocr_rule(
        db=db,
        company_id=company_id,
        siren=payload.siren,
        supplier_name=payload.supplier_name,
        default_account_num=payload.default_account_num,
        default_journal_code=payload.default_journal_code,
        default_tva_rate=payload.default_tva_rate,
        increment_usage=False,
    )
    return _serialize_supplier_rule(rule)


@router.delete("/companies/{company_id}/v3/ged/supplier-rules/{rule_id}")
def api_delete_supplier_rule(company_id: int, rule_id: int, db: Session = Depends(get_db)):
    rule = (
        db.query(SupplierOcrRule)
        .filter(SupplierOcrRule.id == rule_id, SupplierOcrRule.company_id == company_id)
        .first()
    )
    if not rule:
        raise HTTPException(status_code=404, detail="Règle fournisseur introuvable.")
    db.delete(rule)
    db.commit()
    return {"deleted": True, "id": rule_id}


@router.get("/companies/{company_id}/v3/ged/{doc_id}/file")
def api_download_ged_file(company_id: int, doc_id: int, db: Session = Depends(get_db)):
    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    p = resolve_ged_path(doc.file_path, company_id) if doc else None
    if not doc or not p or not p.exists():
        raise HTTPException(status_code=404, detail="Fichier GED introuvable.")
    media_type = (doc.mime_type or "").strip()
    if not media_type or media_type == "application/octet-stream":
        media_type = mimetypes.guess_type(doc.filename or "")[0] or "application/pdf"
    # Sécurité XSS : forcer attachment sur les fichiers SVG
    is_svg = "svg" in media_type.lower() or (doc.filename or "").lower().endswith(".svg")
    return FileResponse(
        str(p),
        media_type=media_type,
        filename=doc.filename,
        content_disposition_type="attachment" if is_svg else "inline",
        headers={"Cache-Control": "private, max-age=60", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/companies/{company_id}/v3/ged/{doc_id}/preview-info")
def api_ged_preview_info(company_id: int, doc_id: int, db: Session = Depends(get_db)):
    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    p = resolve_ged_path(doc.file_path, company_id) if doc else None
    if not doc or not p or not p.exists():
        raise HTTPException(status_code=404, detail="Fichier GED introuvable.")
    media_type = (doc.mime_type or "").strip()
    if not media_type or media_type == "application/octet-stream":
        media_type = mimetypes.guess_type(doc.filename or "")[0] or "application/pdf"
    low = (doc.filename or "").lower()
    if media_type.startswith("image/") or low.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")):
        return {
            "kind": "image",
            "page_count": 1,
            "pages": [f"/api/companies/{company_id}/v3/ged/{doc_id}/file"],
            "filename": doc.filename,
            "mime_type": media_type,
        }
    if media_type.startswith("text/") or media_type == "application/xml" or low.endswith((".txt", ".xml", ".csv")):
        return {
            "kind": "text",
            "page_count": 1,
            "pages": [f"/api/companies/{company_id}/v3/ged/{doc_id}/file"],
            "filename": doc.filename,
            "mime_type": media_type,
        }
    pages = render_ged_pdf_preview_pages(doc.id, p, max_pages=10, company_id=company_id)
    return {
        "kind": "pdf",
        "page_count": len(pages),
        "pages": [f"/api/companies/{company_id}/v3/ged/{doc_id}/preview-page/{i + 1}" for i in range(len(pages))],
        "filename": doc.filename,
        "mime_type": media_type,
    }


@router.get("/companies/{company_id}/v3/ged/{doc_id}/preview-page/{page_num}")
def api_ged_preview_page(company_id: int, doc_id: int, page_num: int, db: Session = Depends(get_db)):
    if page_num < 1:
        raise HTTPException(status_code=404, detail="Numéro de page invalide.")
    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    p = resolve_ged_path(doc.file_path, company_id) if doc else None
    if not doc or not p or not p.exists():
        raise HTTPException(status_code=404, detail="Fichier GED introuvable.")
    pages = render_ged_pdf_preview_pages(doc.id, p, max_pages=max(10, page_num), company_id=company_id)
    if page_num > len(pages) or not pages[page_num - 1].exists():
        raise HTTPException(status_code=404, detail="Page d'aperçu introuvable.")
    return FileResponse(
        pages[page_num - 1],
        media_type="image/png",
        filename=f"{Path(doc.filename).stem}_p{page_num}.png",
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=300"},
    )


# === 4. EMPRUNTS / ICNE & ANALYTIQUE / BUDGETS ===
class LoanCreateReq(ApiModel):
    name: str
    lender: str
    principal: float
    annual_rate: float
    duration_months: int = 60
    start_date: date
    monthly_insurance: float = 0.0
    account_loan: str = "164000"
    account_interest: str = "661100"
    account_insurance: str = "616000"
    account_bank: str = "512000"
    account_icne: str = "168840"
    journal_code: str = "BQ"
    icne_journal_code: str = "OD"
    custom_schedule: Optional[List[dict]] = None


class LoanUpdateReq(ApiModel):
    name: Optional[str] = None
    lender: Optional[str] = None
    principal: Optional[float] = None
    annual_rate: Optional[float] = None
    duration_months: Optional[int] = None
    start_date: Optional[date] = None
    monthly_insurance: Optional[float] = None
    account_loan: Optional[str] = None
    account_interest: Optional[str] = None
    account_insurance: Optional[str] = None
    account_bank: Optional[str] = None
    account_icne: Optional[str] = None
    journal_code: Optional[str] = None
    icne_journal_code: Optional[str] = None
    custom_schedule: Optional[List[dict]] = None
    clear_custom_schedule: bool = False


class LeasingCreateReq(ApiModel):
    name: str
    lessor: str = "Crédit-Bailleur"
    contract_type: str = "MOBILIER"
    account_num: str = "612200"
    account_tva: str = "445660"
    account_counterparty: str = "401000"
    account_deposit: str = "275000"
    account_option_asset: str = "218200"
    tva_rate: float = 20.0
    journal_code: str = "AC"
    asset_original_value: float = 0.0
    start_date: date
    duration_months: int = 48
    monthly_rent_ht: float = 0.0
    residual_purchase_option: float = 0.0
    deposit_amount: float = 0.0
    is_active: bool = True
    custom_schedule: Optional[List[dict]] = None


class LeasingUpdateReq(ApiModel):
    name: Optional[str] = None
    lessor: Optional[str] = None
    contract_type: Optional[str] = None
    account_num: Optional[str] = None
    account_tva: Optional[str] = None
    account_counterparty: Optional[str] = None
    account_deposit: Optional[str] = None
    account_option_asset: Optional[str] = None
    tva_rate: Optional[float] = None
    journal_code: Optional[str] = None
    asset_original_value: Optional[float] = None
    start_date: Optional[date] = None
    duration_months: Optional[int] = None
    monthly_rent_ht: Optional[float] = None
    residual_purchase_option: Optional[float] = None
    deposit_amount: Optional[float] = None
    is_active: Optional[bool] = None
    custom_schedule: Optional[List[dict]] = None
    clear_custom_schedule: bool = False


class FecSuggestionsApplyReq(ApiModel):
    assets: List[dict] = []
    loans: List[dict] = []
    leasings: List[dict] = []


class AnalyticAllocReq(ApiModel):
    fiscal_year_id: int
    axis_name: str
    tag_code: str
    account_num: str
    amount: float


class BudgetCreateReq(ApiModel):
    fiscal_year_id: int
    account_num: str
    label: str
    analytic_tag: str = "GLOBAL"
    annual_budget: float


@router.get("/companies/{company_id}/v3/loans")
def api_get_loans(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return get_loans_overview(db, company_id, fiscal_year_id)


@router.get("/companies/{company_id}/v3/loans/import-template")
def api_loan_import_template(company_id: int):
    xlsx = build_loan_excel_template()
    return Response(
        content=xlsx,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="modele-tableau-emprunt.xlsx"'},
    )


@router.post("/companies/{company_id}/v3/loans/parse-file")
async def api_parse_loan_file(
    company_id: int,
    file: UploadFile = File(...),
    fiscal_year_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    fy = (
        db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
        if fiscal_year_id
        else db.query(FiscalYear).filter(FiscalYear.company_id == company_id).order_by(FiscalYear.id.desc()).first()
    )
    default_year = fy.millesime if fy else 2026
    raw = await file.read()
    return parse_loan_document(raw, file.filename or "emprunt.xlsx", default_year=default_year)


@router.post("/companies/{company_id}/v3/loans")
def api_create_loan(company_id: int, payload: LoanCreateReq, db: Session = Depends(get_db)):
    data = payload.model_dump(exclude={"custom_schedule"})
    if payload.custom_schedule:
        data["custom_schedule_json"] = json.dumps(payload.custom_schedule, ensure_ascii=False)
    loan = Loan(company_id=company_id, **data)
    db.add(loan)
    db.commit()
    db.refresh(loan)
    return compute_loan_schedule(loan)


@router.put("/companies/{company_id}/v3/loans/{loan_id}")
def api_update_loan(company_id: int, loan_id: int, payload: LoanUpdateReq, db: Session = Depends(get_db)):
    loan = db.query(Loan).filter(Loan.id == loan_id, Loan.company_id == company_id).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Emprunt introuvable.")
    updates = payload.model_dump(exclude_unset=True, exclude={"custom_schedule", "clear_custom_schedule"})
    for k, v in updates.items():
        if v is not None:
            setattr(loan, k, v)
    if payload.clear_custom_schedule:
        loan.custom_schedule_json = ""
    elif payload.custom_schedule is not None:
        loan.custom_schedule_json = json.dumps(payload.custom_schedule, ensure_ascii=False) if payload.custom_schedule else ""
    db.commit()
    db.refresh(loan)
    return compute_loan_schedule(loan)


@router.delete("/companies/{company_id}/v3/loans/{loan_id}")
def api_delete_loan(company_id: int, loan_id: int, db: Session = Depends(get_db)):
    loan = db.query(Loan).filter(Loan.id == loan_id, Loan.company_id == company_id).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Emprunt introuvable.")
    db.delete(loan)
    db.commit()
    return {"deleted": loan_id}


@router.post("/companies/{company_id}/v3/loans/{loan_id}/book-icne")
def api_book_icne(company_id: int, loan_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    try:
        return book_loan_icne(db, company_id, loan_id, fiscal_year_id)
    except ValueError as e:
        msg = str(e)
        raise HTTPException(status_code=404 if "introuvable" in msg.lower() else 400, detail=msg)


@router.get("/companies/{company_id}/v3/analytics")
def api_get_analytics(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return get_analytics_and_budget(db, company_id, fiscal_year_id)


@router.post("/companies/{company_id}/v3/analytics/allocations")
def api_add_allocation(company_id: int, payload: AnalyticAllocReq, db: Session = Depends(get_db)):
    a = AnalyticAllocation(company_id=company_id, **payload.model_dump())
    db.add(a)
    db.commit()
    return {"id": a.id, "tag_code": a.tag_code}


@router.post("/companies/{company_id}/v3/analytics/budgets")
def api_add_budget(company_id: int, payload: BudgetCreateReq, db: Session = Depends(get_db)):
    b = BudgetLine(company_id=company_id, **payload.model_dump())
    db.add(b)
    db.commit()
    return {"id": b.id, "account_num": b.account_num}


# === 5. CRM TIERS, FICHE CLIENT 360°, DEVIS -> FACTURE -> AVOIR & BALANCE ÂGÉE ===
class ThirdPartyReq(ApiModel):
    party_type: str = "CLIENT"
    code_aux: str
    name: str
    siren: str = ""
    siret: str = ""
    tva_intracom: str = ""
    address: str = ""
    postal_code: str = ""
    city: str = ""
    country: str = "France"
    contact_name: str = ""
    email: str = ""
    phone: str = ""
    payment_terms_days: int = 30
    payment_method: str = "VIREMENT"
    credit_limit: float = 0.0
    iban: str = ""
    bic: str = ""
    status: str = "ACTIF"
    notes: str = ""
    kyc_risk_level: str = "FAIBLE"


class ThirdPartyUpdateReq(ApiModel):
    party_type: Optional[str] = None
    code_aux: Optional[str] = None
    name: Optional[str] = None
    siren: Optional[str] = None
    siret: Optional[str] = None
    tva_intracom: Optional[str] = None
    address: Optional[str] = None
    postal_code: Optional[str] = None
    city: Optional[str] = None
    country: Optional[str] = None
    contact_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    payment_terms_days: Optional[int] = None
    payment_method: Optional[str] = None
    credit_limit: Optional[float] = None
    iban: Optional[str] = None
    bic: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None
    kyc_risk_level: Optional[str] = None


def _serialize_party(p: ThirdParty) -> dict:
    return {
        "id": p.id,
        "company_id": p.company_id,
        "party_type": p.party_type,
        "code_aux": p.code_aux,
        "name": p.name,
        "siren": p.siren or "",
        "siret": p.siret or "",
        "tva_intracom": p.tva_intracom or "",
        "address": p.address or "",
        "postal_code": getattr(p, "postal_code", "") or "",
        "city": getattr(p, "city", "") or "",
        "country": getattr(p, "country", "France") or "France",
        "contact_name": getattr(p, "contact_name", "") or "",
        "email": p.email or "",
        "phone": getattr(p, "phone", "") or "",
        "payment_terms_days": p.payment_terms_days,
        "payment_method": getattr(p, "payment_method", "VIREMENT") or "VIREMENT",
        "credit_limit": float(getattr(p, "credit_limit", 0.0) or 0.0),
        "iban": p.iban or "",
        "bic": getattr(p, "bic", "") or "",
        "status": getattr(p, "status", "ACTIF") or "ACTIF",
        "notes": getattr(p, "notes", "") or "",
        "kyc_risk_level": p.kyc_risk_level or "FAIBLE",
    }


class CommercialDocReq(ApiModel):
    fiscal_year_id: int
    third_party_id: int
    doc_type: str = "DEVIS"
    doc_number: str = ""  # vide : numéro suivant de la suite
    issue_date: date
    due_date: date
    description: str
    # Une seule ligne : montant et taux. Plusieurs : `lines`, qui les remplace
    amount_ht: float = 0.0
    tva_rate: float = 20.0
    lines: List[InvoiceLineIn] = Field(default_factory=list, max_length=500)
    tva_exemption_reason: str = ""


class DepositReq(ApiModel):
    percent: Optional[float] = Field(default=None, gt=0, le=100)
    amount_ht: Optional[float] = Field(default=None, gt=0)
    tva_exemption_reason: str = ""


@router.get("/v3/insee/lookup")
def api_insee_lookup(q: str = Query(...)):
    return lookup_siren_insee(q)


@router.get("/companies/{company_id}/v3/crm")
def api_get_crm(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    parties = db.query(ThirdParty).filter(ThirdParty.company_id == company_id).order_by(ThirdParty.name.asc()).all()
    docs = (
        db.query(CommercialDoc)
        .filter(CommercialDoc.company_id == company_id, CommercialDoc.fiscal_year_id == fiscal_year_id)
        .order_by(CommercialDoc.issue_date.desc())
        .all()
    )
    party_map = {p.id: p.name for p in parties}
    aged = compute_aged_balance(db, company_id, fiscal_year_id)
    details = serialize_documents(db, company_id, docs)

    # Agrégats rapides par tiers (CA facturé TTC + encours non payé)
    docs_by_party: dict = {}
    for d in docs:
        docs_by_party.setdefault(d.third_party_id, []).append(d)

    parties_out = []
    for p in parties:
        pdocs = docs_by_party.get(p.id, [])
        invoiced = round(sum(d.amount_ttc for d in pdocs if d.doc_type in ("FACTURE", "AVOIR")), 2)
        open_amt = round(
            sum(d.amount_ttc for d in pdocs if d.doc_type == "FACTURE" and d.status not in ("PAYE", "CONVERTI")),
            2,
        )
        parties_out.append({
            **_serialize_party(p),
            "docs_count": len(pdocs),
            "total_invoiced_ttc": invoiced,
            "open_balance_ttc": open_amt,
        })

    return {
        "third_parties": parties_out,
        "documents": [
            {
                "id": d.id,
                "third_party_id": d.third_party_id,
                "doc_type": d.doc_type,
                "doc_number": d.doc_number,
                "party_name": party_map.get(d.third_party_id, ""),
                "issue_date": str(d.issue_date),
                "due_date": str(d.due_date),
                "status": d.status,
                "description": d.description,
                "amount_ht": d.amount_ht,
                "tva_rate": d.tva_rate,
                "amount_tva": d.amount_tva,
                "amount_ttc": d.amount_ttc,
                "reminder_count": d.reminder_count,
                **details[d.id],
            }
            for d in docs
        ],
        "aged_balance": aged,
    }


@router.get("/companies/{company_id}/v3/crm/third-parties/{party_id}")
def api_get_third_party_detail(
    company_id: int,
    party_id: int,
    fiscal_year_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    from ..models import EntryLine, JournalEntry

    party = db.query(ThirdParty).filter(ThirdParty.id == party_id, ThirdParty.company_id == company_id).first()
    if not party:
        raise HTTPException(status_code=404, detail="Fiche tiers introuvable.")

    q_docs = db.query(CommercialDoc).filter(
        CommercialDoc.company_id == company_id,
        CommercialDoc.third_party_id == party_id,
    )
    if fiscal_year_id is not None:
        q_docs = q_docs.filter(CommercialDoc.fiscal_year_id == fiscal_year_id)
    docs = q_docs.order_by(CommercialDoc.issue_date.desc()).all()

    total_ht = round(sum(d.amount_ht for d in docs if d.doc_type in ("FACTURE", "AVOIR")), 2)
    total_ttc = round(sum(d.amount_ttc for d in docs if d.doc_type in ("FACTURE", "AVOIR")), 2)
    total_paid = round(sum(d.amount_ttc for d in docs if d.doc_type == "FACTURE" and d.status == "PAYE"), 2)
    total_open = round(
        sum(d.amount_ttc for d in docs if d.doc_type == "FACTURE" and d.status not in ("PAYE", "CONVERTI")),
        2,
    )
    overdue_count = sum(1 for d in docs if d.doc_type == "FACTURE" and d.status == "EN_RETARD")

    # Mouvements comptables sur le compte auxiliaire du tiers (411 / 401)
    q_mov = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry)
        .options(lazyload(JournalEntry.lines))
        .filter(
            JournalEntry.company_id == company_id,
            EntryLine.account_num.like("401%") | EntryLine.account_num.like("411%"),
        )
    )
    if fiscal_year_id is not None:
        q_mov = q_mov.filter(JournalEntry.fiscal_year_id == fiscal_year_id)
    raw_movs = q_mov.order_by(JournalEntry.ecriture_date.desc()).all()
    code_u = (party.code_aux or "").upper()
    name_u = (party.name or "").upper()
    movements = []
    acc_debit = 0.0
    acc_credit = 0.0
    for line, entry in raw_movs:
        if not (line.account_num.startswith("411") or line.account_num.startswith("401")):
            continue
        aux_match = code_u and (line.comp_aux_num or "").upper() == code_u
        lib_match = name_u and (
            name_u in (line.comp_aux_lib or "").upper() or name_u in (line.line_label or "").upper()
        )
        if aux_match or lib_match:
            acc_debit += float(line.debit or 0.0)
            acc_credit += float(line.credit or 0.0)
            movements.append({
                "line_id": line.id,
                "date": str(entry.ecriture_date),
                "journal_code": entry.journal_code,
                "piece_ref": entry.piece_ref,
                "account_num": line.account_num,
                "comp_aux_num": line.comp_aux_num,
                "label": line.line_label,
                "debit": line.debit,
                "credit": line.credit,
                "ecriture_let": line.ecriture_let,
            })

    return {
        "party": _serialize_party(party),
        "kpis": {
            "total_invoiced_ht": total_ht,
            "total_invoiced_ttc": total_ttc,
            "total_paid_ttc": total_paid,
            "total_open_ttc": total_open,
            "accounting_balance": round(acc_debit - acc_credit, 2),
            "docs_count": len(docs),
            "overdue_count": overdue_count,
            "movements_count": len(movements),
        },
        "documents": [
            {
                "id": d.id,
                "doc_type": d.doc_type,
                "doc_number": d.doc_number,
                "issue_date": str(d.issue_date),
                "due_date": str(d.due_date),
                "status": d.status,
                "description": d.description,
                "amount_ht": d.amount_ht,
                "tva_rate": d.tva_rate,
                "amount_ttc": d.amount_ttc,
                "reminder_count": d.reminder_count,
            }
            for d in docs
        ],
        "accounting_movements": movements[:50],
    }


@router.post("/companies/{company_id}/v3/crm/third-parties")
def api_create_party(company_id: int, payload: ThirdPartyReq, db: Session = Depends(get_db)):
    p = ThirdParty(company_id=company_id, **payload.model_dump())
    db.add(p)
    db.commit()
    db.refresh(p)
    return _serialize_party(p)


@router.put("/companies/{company_id}/v3/crm/third-parties/{party_id}")
def api_update_party(company_id: int, party_id: int, payload: ThirdPartyUpdateReq, db: Session = Depends(get_db)):
    party = db.query(ThirdParty).filter(ThirdParty.id == party_id, ThirdParty.company_id == company_id).first()
    if not party:
        raise HTTPException(status_code=404, detail="Fiche tiers introuvable.")
    for k, v in payload.model_dump(exclude_unset=True).items():
        if hasattr(party, k):
            setattr(party, k, v)
    db.commit()
    db.refresh(party)
    return _serialize_party(party)


@router.delete("/companies/{company_id}/v3/crm/third-parties/{party_id}")
def api_delete_party(company_id: int, party_id: int, db: Session = Depends(get_db)):
    party = db.query(ThirdParty).filter(ThirdParty.id == party_id, ThirdParty.company_id == company_id).first()
    if not party:
        raise HTTPException(status_code=404, detail="Fiche tiers introuvable.")
    linked = db.query(CommercialDoc).filter(CommercialDoc.third_party_id == party_id).count()
    if linked > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Suppression impossible : {linked} document(s) commerciaux liés. Passez la fiche en statut ARCHIVE.",
        )
    if db.query(BillingSubscription.id).filter(BillingSubscription.third_party_id == party_id).first():
        raise HTTPException(status_code=400, detail="Suppression impossible : ce client a un abonnement. Supprimez-le ou mettez-y fin d'abord.")
    db.delete(party)
    db.commit()
    return {"deleted": True, "id": party_id}


@router.post("/companies/{company_id}/v3/crm/documents")
def api_create_doc(company_id: int, payload: CommercialDocReq, db: Session = Depends(get_db)):
    data = payload.model_dump(exclude={"lines", "amount_ht", "tva_rate"})
    lines = payload.lines or [InvoiceLineIn(description=payload.description, unit_price=payload.amount_ht, tva_rate=payload.tva_rate)]
    d = create_document(db, company_id, lines=lines, **data)
    return {"id": d.id, "doc_number": d.doc_number, "amount_ttc": d.amount_ttc}


@router.post("/companies/{company_id}/v3/crm/documents/{doc_id}/deposit")
def api_deposit_invoice(company_id: int, doc_id: int, payload: DepositReq, db: Session = Depends(get_db)):
    return create_deposit_invoice(db, company_id, doc_id, **payload.model_dump())


@router.post("/companies/{company_id}/v3/crm/documents/{doc_id}/convert")
def api_convert_quote(company_id: int, doc_id: int, tva_exemption_reason: str = Query(""), db: Session = Depends(get_db)):
    return convert_quote_to_invoice(db, company_id, doc_id, tva_exemption_reason)


@router.post("/companies/{company_id}/v3/crm/documents/{doc_id}/credit-note")
def api_credit_note(company_id: int, doc_id: int, db: Session = Depends(get_db)):
    return create_credit_note_from_invoice(db, company_id, doc_id)


@router.post("/companies/{company_id}/v3/crm/documents/{doc_id}/remind")
def api_remind_doc(company_id: int, doc_id: int, db: Session = Depends(get_db)):
    d = db.query(CommercialDoc).filter(CommercialDoc.id == doc_id, CommercialDoc.company_id == company_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Document introuvable.")
    d.reminder_count += 1
    db.commit()
    return {"id": d.id, "reminder_count": d.reminder_count, "message": f"Relance #{d.reminder_count} enregistrée pour {d.doc_number}."}


# === 6. NDF / IK, MULTI-DEVISES (476/477), CONSOLIDATION & LAB / KYC ===
class ExpenseReq(ApiModel):
    fiscal_year_id: int
    employee_name: str
    report_date: date
    expense_type: str  # IK, REPAS, HOTEL, PEAGE, TRANSPORT
    description: str
    km_distance: float = 0.0
    vehicle_cv: int = 5
    is_electric: bool = False
    amount_ttc: float = 0.0
    tva_recoverable: float = 0.0


class FxOpReq(ApiModel):
    fiscal_year_id: int
    op_type: str = "CREANCE_CLIENT"
    reference: str
    counterparty: str
    currency: str = "USD"
    amount_fx: float
    booking_rate: float
    closing_rate: float


class LabUpdateReq(ApiModel):
    beneficial_owner: str
    rbe_verified: bool = True
    pep_exposed: bool = False
    high_risk_country: bool = False
    cash_intensive: bool = False
    notes: str = ""


@router.get("/companies/{company_id}/v3/governance")
def api_get_governance(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    expenses = (
        db.query(ExpenseReport)
        .filter(ExpenseReport.company_id == company_id, ExpenseReport.fiscal_year_id == fiscal_year_id)
        .order_by(ExpenseReport.report_date.desc())
        .all()
    )
    fx = compute_fx_revaluation(db, company_id, fiscal_year_id)
    fy_obj = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    conso_millesime = fy_obj.millesime if fy_obj else 2025
    conso = compute_group_consolidation(db, millesime=conso_millesime)
    lab = get_or_create_lab(db, company_id)
    return {
        "expenses": [
            {
                "id": e.id,
                "employee_name": e.employee_name,
                "report_date": str(e.report_date),
                "expense_type": e.expense_type,
                "description": e.description,
                "km_distance": e.km_distance,
                "vehicle_cv": e.vehicle_cv,
                "amount_ttc": e.amount_ttc,
                "tva_recoverable": e.tva_recoverable,
                "status": e.status,
            }
            for e in expenses
        ],
        "fx": fx,
        "consolidation": conso,
        "lab": {
            "beneficial_owner": lab.beneficial_owner,
            "rbe_verified": lab.rbe_verified,
            "pep_exposed": lab.pep_exposed,
            "high_risk_country": lab.high_risk_country,
            "cash_intensive": lab.cash_intensive,
            "vigilance_level": lab.vigilance_level,
            "risk_score": lab.risk_score,
            "notes": lab.notes,
        },
    }


@router.post("/companies/{company_id}/v3/expenses")
def api_add_expense(company_id: int, payload: ExpenseReq, db: Session = Depends(get_db)):
    fy = db.query(FiscalYear).filter(FiscalYear.id == payload.fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : ajout NDF interdit.")
    etype = (payload.expense_type or "REPAS").strip().upper()
    if etype == "IK":
        if (payload.km_distance or 0.0) <= 0:
            raise HTTPException(status_code=400, detail="La distance kilométrique doit être strictement positive.")
        is_elec = bool(getattr(payload, "is_electric", False))
        amt = compute_ik_amount(payload.km_distance, payload.vehicle_cv, is_electric=is_elec)
        tva = 0.0
    else:
        amt = round(float(payload.amount_ttc or 0.0), 2)
        if amt <= 0:
            raise HTTPException(status_code=400, detail="Le montant TTC doit être strictement positif.")
        # Règle fiscale FR : pas de TVA récupérable sur hôtel/transport/IK
        if etype in ("HOTEL", "TRANSPORT"):
            tva = 0.0
        else:
            tva = round(float(payload.tva_recoverable or 0.0), 2)
            if tva < 0 or tva >= amt:
                raise HTTPException(status_code=400, detail="TVA récupérable invalide.")
    rep = ExpenseReport(
        company_id=company_id,
        fiscal_year_id=payload.fiscal_year_id,
        employee_name=payload.employee_name,
        report_date=payload.report_date,
        expense_type=etype,
        description=payload.description,
        km_distance=payload.km_distance,
        vehicle_cv=payload.vehicle_cv,
        amount_ttc=amt,
        tva_recoverable=tva,
    )
    db.add(rep)
    db.commit()
    db.refresh(rep)
    return {"id": rep.id, "amount_ttc": rep.amount_ttc, "tva_recoverable": rep.tva_recoverable}


@router.delete("/companies/{company_id}/v3/expenses/{rep_id}")
def api_delete_expense(company_id: int, rep_id: int, db: Session = Depends(get_db)):
    rep = db.query(ExpenseReport).filter(ExpenseReport.id == rep_id, ExpenseReport.company_id == company_id).first()
    if not rep:
        raise HTTPException(status_code=404, detail="Note de frais introuvable.")
    if rep.status == "COMPTABILISE":
        raise HTTPException(status_code=400, detail="Impossible de supprimer une note de frais déjà comptabilisée.")
    fy = db.query(FiscalYear).filter(FiscalYear.id == rep.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : suppression interdite.")
    db.delete(rep)
    db.commit()
    return {"deleted": True, "id": rep_id}


@router.post("/companies/{company_id}/v3/expenses/{rep_id}/book")
def api_book_expense(company_id: int, rep_id: int, db: Session = Depends(get_db)):
    return book_expense_report(db, company_id, rep_id)


@router.post("/companies/{company_id}/v3/fx")
def api_add_fx(company_id: int, payload: FxOpReq, db: Session = Depends(get_db)):
    fy = db.query(FiscalYear).filter(FiscalYear.id == payload.fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : ajout d'opération devise interdit.")
    if payload.amount_fx <= 0 or payload.booking_rate <= 0 or payload.closing_rate <= 0:
        raise HTTPException(status_code=400, detail="Le montant en devise et les taux de change doivent être strictement positifs.")
    op = FxOperation(company_id=company_id, **payload.model_dump())
    db.add(op)
    db.commit()
    return {"id": op.id, "reference": op.reference}


@router.delete("/companies/{company_id}/v3/fx/{op_id}")
def api_delete_fx(company_id: int, op_id: int, db: Session = Depends(get_db)):
    op = db.query(FxOperation).filter(FxOperation.id == op_id, FxOperation.company_id == company_id).first()
    if not op:
        raise HTTPException(status_code=404, detail="Opération devise introuvable.")
    fy = db.query(FiscalYear).filter(FiscalYear.id == op.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : suppression interdite.")
    db.delete(op)
    db.commit()
    return {"deleted": True, "id": op_id}


@router.post("/companies/{company_id}/v3/fx/book-conversion")
def api_book_fx(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return book_fx_conversion_entries(db, company_id, fiscal_year_id)


@router.put("/companies/{company_id}/v3/lab")
def api_update_lab(
    company_id: int,
    payload: LabUpdateReq,
    x_zl_actor: Optional[str] = Header(default=None),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    lab = get_or_create_lab(db, company_id)
    lab.beneficial_owner = payload.beneficial_owner
    lab.rbe_verified = payload.rbe_verified
    lab.pep_exposed = payload.pep_exposed
    lab.high_risk_country = payload.high_risk_country
    lab.cash_intensive = payload.cash_intensive
    lab.notes = payload.notes
    score = 10 + (0 if lab.rbe_verified else 25) + (35 if lab.pep_exposed else 0) + (30 if lab.high_risk_country else 0) + (20 if lab.cash_intensive else 0)
    lab.risk_score = min(100, score)
    lab.vigilance_level = "RENFORCEE" if score >= 50 else ("NORMALE" if score >= 20 else "SIMPLIFIEE")
    lab.updated_at = datetime.utcnow()
    append_audit_block(
        db,
        company_id=company_id,
        event_type="LAB_KYC_UPDATE",
        reference=f"LAB-{company_id}",
        payload={"vigilance_level": lab.vigilance_level, "risk_score": lab.risk_score, "rbe_verified": lab.rbe_verified},
        actor_name=x_zl_actor,
        actor_role=(x_zl_role or "EXPERT_COMPTABLE").strip(),
    )
    db.commit()
    return {"risk_score": lab.risk_score, "vigilance_level": lab.vigilance_level}


@router.get("/companies/{company_id}/v3/lab/pdf")
def api_lab_pdf(company_id: int, db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    lab = get_or_create_lab(db, company_id)
    evaluated = lab.vigilance_level != "A_EVALUER"

    def finding(value: str) -> str:
        return value if evaluated else "À évaluer"

    pdf = build_table_pdf(
        title="FICHE DE VIGILANCE LAB / KYC (NORME OEC)",
        subtitle=(
            f"Niveau de vigilance : {lab.vigilance_level} • Score de risque : {lab.risk_score} / 100"
            if evaluated
            else "Questionnaire à remplir par le cabinet"
        ),
        company_header=f"{company.name} • SIREN {company.siren} • APE {company.ape_code}",
        headers=["Critère LAB / TRACFIN", "Constatation"],
        rows=[
            ["Bénéficiaire(s) effectif(s) (RBE)", lab.beneficial_owner or "À renseigner"],
            ["Vérification Registre RBE", "Vérifié ✓" if lab.rbe_verified else "Non vérifié"],
            ["Personne Politiquement Exposée (PPE)", finding("OUI (Alerte)" if lab.pep_exposed else "Non")],
            ["Exposition pays à risque GAFI", finding("OUI (Alerte)" if lab.high_risk_country else "Non")],
            ["Activité à fort volume d'espèces", finding("OUI" if lab.cash_intensive else "Non")],
            ["Observations du Cabinet", lab.notes],
        ],
    )
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="fiche-lab-{company.siren}.pdf"'})


# === ENDPOINTS INTERACTIFS RÉVISION COMPTE PAR COMPTE, EMPRUNTS & CONSOLIDATION ===
class AccountRevisionReq(ApiModel):
    status: Optional[str] = None
    note: Optional[str] = None
    client_question: Optional[str] = None
    client_answer: Optional[str] = None
    reviewed_by: Optional[str] = None


class ReclassifyLineReq(ApiModel):
    new_account_num: str


class RevisionOdReq(ApiModel):
    fiscal_year_id: int
    od_type: str  # CCA, PCA, FNP, FAE, PROVISION, RECLASSEMENT
    account_num: str
    counterpart_account: str = "681500"
    label: str
    amount_ht: float
    tva_rate: float = 0.0
    auto_extourne_n1: bool = True
    direction: str = "CREDIT_ACCOUNT"


@router.get("/companies/{company_id}/v3/revision/accounts/{account_num}")
def api_get_account_workpaper(
    company_id: int,
    account_num: str,
    fiscal_year_id: int = Query(...),
    comp_aux_num: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    return get_account_workpaper(db, company_id, fiscal_year_id, account_num, comp_aux_num=comp_aux_num)


@router.patch("/companies/{company_id}/v3/revision/accounts/{account_num}")
def api_patch_account_revision(
    company_id: int,
    account_num: str,
    fiscal_year_id: int = Query(...),
    comp_aux_num: Optional[str] = Query(None),
    payload: AccountRevisionReq = ...,
    x_zl_actor: Optional[str] = Header(default=None),
    x_zl_role: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    if payload.status == "VALIDE_EC":
        require_expert_comptable("Validation du compte")
    me = current_user()
    return update_account_revision_state(
        db,
        company_id,
        fiscal_year_id,
        account_num,
        status=payload.status,
        note=payload.note,
        client_question=payload.client_question,
        client_answer=payload.client_answer,
        reviewed_by=me.full_name if me else (payload.reviewed_by or x_zl_actor or ""),
        comp_aux_num=comp_aux_num,
        role=x_zl_role,
    )


@router.post("/companies/{company_id}/v3/revision/lines/{line_id}/toggle-point")
def api_toggle_point(company_id: int, line_id: int, db: Session = Depends(get_db)):
    return toggle_line_pointage(db, company_id, line_id)


@router.post("/companies/{company_id}/v3/revision/accounts/{account_num}/point-all")
def api_point_all(
    company_id: int,
    account_num: str,
    fiscal_year_id: int = Query(...),
    pointed: bool = Query(True),
    comp_aux_num: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    return point_all_account_lines(db, company_id, fiscal_year_id, account_num, pointed, comp_aux_num=comp_aux_num)


@router.post("/companies/{company_id}/v3/revision/lines/{line_id}/reclassify")
def api_reclassify_line(
    company_id: int,
    line_id: int,
    payload: ReclassifyLineReq,
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    return reclassify_single_line(db, company_id, line_id, payload.new_account_num, actor_name=current_actor_name(x_zl_actor))


@router.post("/companies/{company_id}/v3/revision/od")
def api_post_revision_od(
    company_id: int,
    payload: RevisionOdReq,
    x_zl_actor: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    return post_revision_od_for_account(
        db,
        company_id,
        payload.fiscal_year_id,
        payload.od_type,
        payload.account_num,
        payload.counterpart_account,
        payload.label,
        payload.amount_ht,
        payload.tva_rate,
        auto_extourne_n1=payload.auto_extourne_n1,
        direction=payload.direction,
        actor_name=current_actor_name(x_zl_actor),
    )


@router.get("/companies/{company_id}/v3/revision/cycles/{cycle_code}/pdf")
def api_revision_cycle_pdf(company_id: int, cycle_code: str, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    dossier = get_revision_dossier(db, company_id, fiscal_year_id)
    cyc = next((c for c in dossier["cycles"] if c["cycle_code"] == cycle_code), None)
    if not cyc:
        raise HTTPException(status_code=404, detail="Cycle introuvable.")
    pdf = build_table_pdf(
        title=f"FEUILLE MAÎTRESSE & GUIDE DE RÉVISION — {cyc['label']}",
        subtitle=(
            f"Exercice {dossier['millesime']} • Comptes révisés : {cyc['reviewed_accounts_count']}/{cyc['accounts_count']} "
            f"• Guide OEC : {cyc['guide_completed_count']}/{cyc['guide_total_count']} points • Statut cycle : {cyc['status']}"
        ),
        company_header=f"{company.name} • SIREN {company.siren}",
        headers=["Compte / Point", "Libellé / Diligence", "Solde N / Réponse", "Solde N-1", "Var. €", "Flux %", "Pointage", "Statut"],
        rows=[
            [
                r["account_num"],
                r["account_label"][:35],
                _eur(r["solde_n"]),
                _eur(r["solde_n1"]),
                _eur(r["variation_eur"]),
                f"{r['variation_pct']}%",
                f"{r['lines_pointed']}/{r['lines_total']}",
                r["revision_status"],
            ]
            for r in cyc["lead_sheet"]
        ]
        + [
            [
                f"GUIDE {g['code']}",
                g["question"][:42],
                g.get("answer", "NON_TRAITE"),
                g.get("reference", "")[:18],
                "",
                "",
                "",
                g.get("comment", "")[:24],
            ]
            for g in cyc.get("guide_items", [])
        ],
        landscape_mode=True,
    )
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="revision-cycle-{cycle_code}.pdf"'})


@router.post("/companies/{company_id}/v3/loans/{loan_id}/book-installment")
def api_book_installment(
    company_id: int,
    loan_id: int,
    fiscal_year_id: int = Query(...),
    installment_num: int = Query(1),
    db: Session = Depends(get_db),
):
    try:
        return book_loan_installment(db, company_id, loan_id, fiscal_year_id, installment_num)
    except ValueError as e:
        msg = str(e)
        raise HTTPException(status_code=404 if "introuvable" in msg.lower() else 400, detail=msg)


@router.get("/companies/{company_id}/v3/leasings/import-template")
def api_leasing_import_template(company_id: int):
    xlsx = build_leasing_excel_template()
    return Response(
        content=xlsx,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="modele-credit-bail.xlsx"'},
    )


@router.post("/companies/{company_id}/v3/leasings/parse-file")
async def api_parse_leasing_file(
    company_id: int,
    file: UploadFile = File(...),
    fiscal_year_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    fy = (
        db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
        if fiscal_year_id
        else db.query(FiscalYear).filter(FiscalYear.company_id == company_id).order_by(FiscalYear.id.desc()).first()
    )
    default_year = fy.millesime if fy else 2026
    raw = await file.read()
    return parse_leasing_document(raw, file.filename or "credit-bail.xlsx", default_year=default_year)


@router.get("/companies/{company_id}/v3/leasings")
def api_get_leasings(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return get_leasings_overview(db, company_id, fiscal_year_id)


@router.post("/companies/{company_id}/v3/leasings")
def api_create_leasing(company_id: int, payload: LeasingCreateReq, db: Session = Depends(get_db)):
    data = payload.model_dump(exclude={"custom_schedule"})
    if payload.custom_schedule:
        data["custom_schedule_json"] = json.dumps(payload.custom_schedule, ensure_ascii=False)
    c = LeasingContract(company_id=company_id, **data)
    db.add(c)
    db.commit()
    db.refresh(c)
    fy = db.query(FiscalYear).filter(FiscalYear.company_id == company_id).order_by(FiscalYear.id.desc()).first()
    if fy:
        return compute_leasing_schedule_summary(c, fy)
    return {"id": c.id, "name": c.name}


@router.put("/companies/{company_id}/v3/leasings/{contract_id}")
def api_update_leasing(
    company_id: int,
    contract_id: int,
    payload: LeasingUpdateReq,
    fiscal_year_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    c = (
        db.query(LeasingContract)
        .filter(LeasingContract.id == contract_id, LeasingContract.company_id == company_id)
        .first()
    )
    if not c:
        raise HTTPException(status_code=404, detail="Contrat de crédit-bail introuvable.")
    updates = payload.model_dump(exclude_unset=True, exclude={"custom_schedule", "clear_custom_schedule"})
    for k, v in updates.items():
        if v is not None:
            setattr(c, k, v)
    if payload.clear_custom_schedule:
        c.custom_schedule_json = ""
    elif payload.custom_schedule is not None:
        c.custom_schedule_json = json.dumps(payload.custom_schedule, ensure_ascii=False) if payload.custom_schedule else ""
    db.commit()
    db.refresh(c)
    fy = (
        db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
        if fiscal_year_id
        else db.query(FiscalYear).filter(FiscalYear.company_id == company_id).order_by(FiscalYear.id.desc()).first()
    )
    if fy:
        return compute_leasing_schedule_summary(c, fy)
    return {
        "id": c.id,
        "name": c.name,
        "lessor": c.lessor,
        "contract_type": c.contract_type,
        "account_num": c.account_num,
        "account_tva": c.account_tva,
        "account_counterparty": c.account_counterparty,
        "account_deposit": c.account_deposit,
        "account_option_asset": c.account_option_asset,
        "tva_rate": c.tva_rate,
        "journal_code": c.journal_code,
        "asset_original_value": c.asset_original_value,
        "start_date": str(c.start_date),
        "duration_months": c.duration_months,
        "monthly_rent_ht": c.monthly_rent_ht,
        "residual_purchase_option": c.residual_purchase_option,
        "deposit_amount": c.deposit_amount,
        "is_active": c.is_active,
    }


@router.post("/companies/{company_id}/v3/leasings/{contract_id}/book-rent")
def api_book_leasing_rent(
    company_id: int,
    contract_id: int,
    fiscal_year_id: int = Query(...),
    installment_num: int = Query(1),
    db: Session = Depends(get_db),
):
    try:
        return book_leasing_rent(db, company_id, contract_id, fiscal_year_id, installment_num)
    except ValueError as e:
        msg = str(e)
        raise HTTPException(status_code=404 if "introuvable" in msg.lower() else 400, detail=msg)


@router.delete("/companies/{company_id}/v3/leasings/{contract_id}")
def api_delete_leasing(company_id: int, contract_id: int, db: Session = Depends(get_db)):
    c = (
        db.query(LeasingContract)
        .filter(LeasingContract.id == contract_id, LeasingContract.company_id == company_id)
        .first()
    )
    if not c:
        raise HTTPException(status_code=404, detail="Contrat de crédit-bail introuvable.")
    db.delete(c)
    db.commit()
    return {"deleted": contract_id}


@router.get("/companies/{company_id}/v3/fec-post-import-suggestions")
def api_get_fec_post_import_suggestions(
    company_id: int,
    fiscal_year_id: int = Query(...),
    db: Session = Depends(get_db),
):
    return detect_fec_post_import_suggestions(db, company_id, fiscal_year_id)


@router.post("/companies/{company_id}/v3/fec-post-import-apply")
def api_apply_fec_post_import_suggestions(
    company_id: int,
    payload: FecSuggestionsApplyReq,
    db: Session = Depends(get_db),
):
    return apply_fec_post_import_suggestions(
        db=db,
        company_id=company_id,
        assets_items=payload.assets,
        loans_items=payload.loans,
        leasings_items=payload.leasings,
    )


@router.patch("/companies/{company_id}/v3/crm/documents/{doc_id}/pay")
def api_mark_doc_paid(company_id: int, doc_id: int, db: Session = Depends(get_db)):
    d = db.query(CommercialDoc).filter(CommercialDoc.id == doc_id, CommercialDoc.company_id == company_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Document introuvable.")
    d.status = "PAYE"
    db.commit()
    return {"id": d.id, "doc_number": d.doc_number, "status": "PAYE"}


@router.get("/v3/consolidation")
def api_consolidation(millesime: int = Query(2025), intercompany_elim: float = Query(0.0), db: Session = Depends(get_db)):
    return compute_group_consolidation(db, millesime=millesime, intercompany_elim=intercompany_elim)
