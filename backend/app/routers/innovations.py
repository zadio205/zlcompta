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
from ..services.facturx import create_facturx_invoice, import_facturx_xml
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
    asset = FixedAsset(company_id=company_id, **payload.model_dump())
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return {"id": asset.id, "name": asset.name, "acquisition_value": asset.acquisition_value}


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
    inv = create_facturx_invoice(db, company_id, payload)
    return {"id": inv.id, "invoice_number": inv.invoice_number, "xml_payload": inv.xml_payload}


@router.post("/facturx/import-xml")
def post_facturx_import(company_id: int, payload: FacturXImportXMLRequest, db: Session = Depends(get_db)):
    try:
        inv = import_facturx_xml(db, company_id, payload)
        return {"id": inv.id, "invoice_number": inv.invoice_number, "amount_ttc": inv.amount_ttc}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"XML Factur-X invalide : {exc}")


@router.patch("/facturx/{invoice_id}/status")
def update_facturx_status(company_id: int, invoice_id: int, status: str = Query(...), db: Session = Depends(get_db)):
    inv = (
        db.query(FacturXInvoice)
        .filter(FacturXInvoice.id == invoice_id, FacturXInvoice.company_id == company_id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=404, detail="Facture Factur-X introuvable.")
    inv.lifecycle_status = status
    db.commit()
    return {"id": inv.id, "lifecycle_status": inv.lifecycle_status}
