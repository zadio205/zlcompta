from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import CareCapitalItem, FacturXInvoice, FixedAsset
from ..schemas import (
    CareItemCreate,
    CutoffCreateRequest,
    FacturXCreateRequest,
    FacturXImportXMLRequest,
    FixedAssetCreate,
)
from ..services.carbon_care import compute_carbon_and_care
from ..services.continuous import (
    generate_cutoff_entry,
    get_continuous_close_dashboard,
    run_auto_depreciation,
)
from ..services.cii import InvalidInvoice, parse_cii
from ..services.facturx import create_facturx_invoice, import_facturx_xml, import_warnings
from ..services.forensic import run_forensic_audit
from ..services.paf import verify_audit_chain

router = APIRouter(prefix="/api/companies/{company_id}", tags=["Innovations Comptables"])


@router.get("/forensic")
def get_forensic_audit(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return run_forensic_audit(db, company_id, fiscal_year_id)


@router.get("/paf-chain")
def get_paf_chain(company_id: int, db: Session = Depends(get_db)):
    return verify_audit_chain(db, company_id)


@router.get("/continuous")
def get_continuous_dashboard(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return get_continuous_close_dashboard(db, company_id, fiscal_year_id)


@router.post("/continuous/assets")
def create_asset(company_id: int, payload: FixedAssetCreate, db: Session = Depends(get_db)):
    from ..services.assets import derive_depreciation_account, is_non_depreciable_account

    data = payload.model_dump()
    acc = (data.get("asset_account") or "").strip()
    if not acc.startswith("2"):
        raise HTTPException(status_code=400, detail="Le compte d'immobilisation doit appartenir à la classe 2.")
    val = float(data.get("acquisition_value") or 0.0)
    res_val = float(data.get("residual_value") or 0.0)
    if val <= 0:
        raise HTTPException(status_code=400, detail="La valeur d'acquisition HT doit être strictement positive.")
    if res_val < 0 or res_val >= val:
        raise HTTPException(status_code=400, detail="La valeur résiduelle doit être comprise entre 0 et la valeur brute.")
    years = int(data.get("useful_life_years") or 5)
    if years < 1 or years > 50:
        raise HTTPException(status_code=400, detail="La durée d'amortissement doit être comprise entre 1 et 50 ans.")
    method = (data.get("method") or "LINEAIRE").upper()
    if method not in ("LINEAIRE", "DEGRESSIF", "DEROGATOIRE", "NON_AMORTISSABLE"):
        raise HTTPException(status_code=400, detail="Mode d'amortissement invalide.")
    if is_non_depreciable_account(acc, method):
        method = "NON_AMORTISSABLE"
    raw_dep = (data.get("depreciation_account") or "").strip()
    if method == "NON_AMORTISSABLE":
        dep_acc = ""
    elif not raw_dep or len(raw_dep) > 6:
        dep_acc = derive_depreciation_account(acc, method)
    else:
        dep_acc = raw_dep
    data["asset_account"] = acc
    data["depreciation_account"] = dep_acc
    data["method"] = method
    data["expense_account"] = (data.get("expense_account") or ("681110" if acc.startswith("20") else "681120")).strip()
    asset = FixedAsset(company_id=company_id, **data)
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return {
        "id": asset.id,
        "name": asset.name,
        "asset_account": asset.asset_account,
        "depreciation_account": asset.depreciation_account,
        "acquisition_value": asset.acquisition_value,
        "method": asset.method,
    }


@router.post("/continuous/run-depreciation")
def trigger_depreciation(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return run_auto_depreciation(db, company_id, fiscal_year_id)


@router.post("/continuous/cutoff")
def trigger_cutoff(company_id: int, payload: CutoffCreateRequest, db: Session = Depends(get_db)):
    entry = generate_cutoff_entry(db, company_id, payload)
    return {"id": entry.id, "ecriture_num": entry.ecriture_num, "label": entry.label}


@router.get("/carbon-care")
def get_carbon_care(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return compute_carbon_and_care(db, company_id, fiscal_year_id)


@router.post("/carbon-care/items")
def add_care_item(company_id: int, payload: CareItemCreate, db: Session = Depends(get_db)):
    debt = max(0.0, payload.preservation_cost - payload.actual_spent)
    item = CareCapitalItem(
        company_id=company_id,
        fiscal_year_id=payload.fiscal_year_id,
        capital_type=payload.capital_type,
        label=payload.label,
        preservation_cost=payload.preservation_cost,
        actual_spent=payload.actual_spent,
        ecological_debt=debt,
        unit_indicator=payload.unit_indicator,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": item.id, "label": item.label, "ecological_debt": item.ecological_debt}


@router.get("/facturx")
def list_facturx(company_id: int, db: Session = Depends(get_db)):
    rows = (
        db.query(FacturXInvoice)
        .filter(FacturXInvoice.company_id == company_id)
        .order_by(FacturXInvoice.issue_date.desc())
        .all()
    )
    return [
        {
            "id": r.id,
            "direction": r.direction,
            "invoice_number": r.invoice_number,
            "issue_date": str(r.issue_date),
            "due_date": str(r.due_date),
            "counterparty_name": r.counterparty_name,
            "counterparty_siren": r.counterparty_siren,
            "operation_category": r.operation_category,
            "tva_on_debits": r.tva_on_debits,
            "amount_ht": r.amount_ht,
            "tva_rate": r.tva_rate,
            "amount_tva": r.amount_tva,
            "amount_ttc": r.amount_ttc,
            "profile": r.profile,
            "lifecycle_status": r.lifecycle_status,
            "e_reporting_required": r.e_reporting_required,
            "xml_payload": r.xml_payload,
            "linked_entry_id": r.linked_entry_id,
        }
        for r in rows
    ]


@router.post("/facturx")
def post_facturx(company_id: int, payload: FacturXCreateRequest, db: Session = Depends(get_db)):
    try:
        inv = create_facturx_invoice(db, company_id, payload)
    except InvalidInvoice as exc:
        raise HTTPException(status_code=400, detail=f"Facture non créée : {exc}")
    return {"id": inv.id, "invoice_number": inv.invoice_number, "xml_payload": inv.xml_payload}


@router.post("/facturx/import-xml")
def post_facturx_import(company_id: int, payload: FacturXImportXMLRequest, db: Session = Depends(get_db)):
    try:
        inv = import_facturx_xml(db, company_id, payload)
    except InvalidInvoice as exc:
        raise HTTPException(status_code=400, detail=f"Factur-X refusée : {exc}")
    return {
        "id": inv.id,
        "invoice_number": inv.invoice_number,
        "amount_ttc": inv.amount_ttc,
        "linked_entry_id": inv.linked_entry_id,
        "warnings": import_warnings(parse_cii(inv.xml_payload)),
    }


FACTURX_STATUSES = {"EMISE", "DEPOSEE", "RECUE", "APPROUVEE", "ENCAISSEE", "REJETEE"}


@router.patch("/facturx/{invoice_id}/status")
def update_facturx_status(company_id: int, invoice_id: int, status: str = Query(...), db: Session = Depends(get_db)):
    inv = (
        db.query(FacturXInvoice)
        .filter(FacturXInvoice.id == invoice_id, FacturXInvoice.company_id == company_id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=404, detail="Facture Factur-X introuvable.")
    if status not in FACTURX_STATUSES:
        raise HTTPException(status_code=400, detail="Statut de facture inconnu.")
    inv.lifecycle_status = status
    db.commit()
    return {"id": inv.id, "lifecycle_status": inv.lifecycle_status}
