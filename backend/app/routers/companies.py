import json
from datetime import date
from typing import List
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session
from ..database import get_db
from ..millesimes import get_millesime, list_millesimes as get_all_millesimes
from ..models import (
    Account,
    BankTransaction,
    CommercialDoc,
    Company,
    EdiTransmission,
    FiscalYear,
    GedDocument,
    Journal,
    JournalEntry,
    RevisionCycle,
    ThirdParty,
)
from ..pcg_data import DEFAULT_JOURNALS, PCG_2025_ACCOUNTS
from ..schemas import CompanyCreate, CompanyOut, CompanyUpdate, FiscalYearCreate, FiscalYearOut
from ..services.imports_mass import preview_fec_bytes, reprise_dossier_from_fec
from ..services.paf import append_audit_block

router = APIRouter(prefix="/api/companies", tags=["Dossiers & Millésimes"])


def _compute_fr_tva(siren: str) -> str:
    clean = "".join(ch for ch in (siren or "") if ch.isdigit())
    if len(clean) == 9:
        key = (12 + 3 * (int(clean) % 97)) % 97
        return f"FR{key:02d}{clean}"
    return ""


def _serialize_company_profile(db: Session, company: Company) -> dict:
    try:
        associates = json.loads(company.associates_json or "[]")
    except Exception:
        associates = []
    if not associates:
        associates = [
            {
                "name": company.director_name or f"Dirigeant principal — {company.name}",
                "role": "Président" if company.legal_form == "SAS" else "Gérant",
                "shares_pct": 100.0,
                "shares_count": 1000,
                "capital_amount": float(company.capital_social or 0.0),
            }
        ]
    entries_count = db.query(JournalEntry).filter(JournalEntry.company_id == company.id).count()
    parties_count = db.query(ThirdParty).filter(ThirdParty.company_id == company.id).count()
    last_edi = (
        db.query(EdiTransmission)
        .filter(EdiTransmission.company_id == company.id)
        .order_by(EdiTransmission.created_at.desc())
        .first()
    )
    out = CompanyOut.model_validate(company).model_dump(mode="json")
    out["associates"] = associates
    out["stats"] = {
        "entries_count": entries_count,
        "third_parties_count": parties_count,
        "fiscal_years_count": len(company.fiscal_years),
        "last_edi_status": last_edi.status if last_edi else None,
        "last_edi_ref": (last_edi.external_tracking_id or last_edi.interchange_ref) if last_edi else None,
    }
    return out


@router.get("", response_model=List[CompanyOut])
def list_companies(db: Session = Depends(get_db)):
    return db.query(Company).order_by(Company.id.asc()).all()


@router.get("/millesimes/catalog")
def list_millesimes():
    return get_all_millesimes()


@router.get("/cabinet/portfolio")
def get_cabinet_portfolio(db: Session = Depends(get_db)):
    """Vue Portefeuille Cabinet multi-dossiers (à la MyUnisoft / Pennylane)."""
    from ..services.accounting import compute_financial_statements

    companies = db.query(Company).order_by(Company.id.asc()).all()
    items = []
    totals = {
        "companies_count": len(companies),
        "ged_pending": 0,
        "bank_pending": 0,
        "draft_entries": 0,
        "overdue_invoices": 0,
    }
    today = date.today()

    for c in companies:
        fys = sorted(c.fiscal_years, key=lambda f: f.millesime, reverse=True)
        active_fy = next((f for f in fys if f.millesime == 2025), None) or (fys[0] if fys else None)

        ged_pending = (
            db.query(GedDocument)
            .filter(GedDocument.company_id == c.id, GedDocument.status == "A_COMPTABILISER")
            .count()
        )
        bank_pending = (
            db.query(BankTransaction)
            .filter(BankTransaction.company_id == c.id, BankTransaction.reconciled.is_(False), BankTransaction.is_pending.is_(False))
            .count()
        )
        draft_entries = (
            db.query(JournalEntry)
            .filter(
                JournalEntry.company_id == c.id,
                JournalEntry.fiscal_year_id == (active_fy.id if active_fy else -1),
                JournalEntry.status == "OUVERTE",
            )
            .count()
        )
        overdue_invoices = (
            db.query(CommercialDoc)
            .filter(
                CommercialDoc.company_id == c.id,
                CommercialDoc.doc_type == "FACTURE",
                CommercialDoc.status != "PAYE",
                CommercialDoc.due_date < today,
            )
            .count()
        )
        cycles = (
            db.query(RevisionCycle)
            .filter(RevisionCycle.company_id == c.id, RevisionCycle.fiscal_year_id == (active_fy.id if active_fy else -1))
            .all()
        )
        validated_cycles = sum(1 for cy in cycles if cy.status in ("REVISE", "VALIDE_EC", "VALIDE"))
        revision_pct = round((validated_cycles / len(cycles)) * 100.0, 1) if cycles else 0.0

        last_edi = (
            db.query(EdiTransmission)
            .filter(EdiTransmission.company_id == c.id)
            .order_by(EdiTransmission.created_at.desc())
            .first()
        )

        ca = 0.0
        resultat_net = 0.0
        if active_fy:
            try:
                stmts = compute_financial_statements(db, c.id, active_fy.id)
                ca = float(stmts["compte_de_resultat"]["chiffre_affaires"] or 0.0)
                resultat_net = float(stmts["compte_de_resultat"]["resultat_net"] or 0.0)
            except Exception:
                pass

        totals["ged_pending"] += ged_pending
        totals["bank_pending"] += bank_pending
        totals["draft_entries"] += draft_entries
        totals["overdue_invoices"] += overdue_invoices

        items.append(
            {
                "company_id": c.id,
                "name": c.name,
                "siren": c.siren,
                "legal_form": c.legal_form,
                "tax_regime": c.tax_regime,
                "tax_system": c.tax_system,
                "tva_regime": c.tva_regime,
                "active_fy_id": active_fy.id if active_fy else None,
                "active_millesime": active_fy.millesime if active_fy else None,
                "fy_closed": bool(active_fy.is_closed) if active_fy else False,
                "ca_ht": round(ca, 2),
                "resultat_net": round(resultat_net, 2),
                "revision_pct": revision_pct,
                "revision_validated": validated_cycles,
                "revision_total": len(cycles) or 10,
                "ged_pending": ged_pending,
                "bank_pending": bank_pending,
                "draft_entries": draft_entries,
                "overdue_invoices": overdue_invoices,
                "last_edi_status": last_edi.status if last_edi else None,
                "last_edi_type": last_edi.flow_type if last_edi else None,
            }
        )

    return {"totals": totals, "dossiers": items}


@router.post("/fec-preview")
async def preview_fec_for_reprise(
    file: UploadFile = File(...),
    third_party_mode: str = Form("COLLECTIVE_ONLY"),
    supplier_roots: str = Form("09,08,F,FRN,FOU"),
    client_roots: str = Form("01,C,CLI,CLT"),
    target_supplier_prefix: str = Form(""),
    target_client_prefix: str = Form(""),
):
    """Analyse un fichier FEC avant reprise (détection SIREN, racines Tiers, enrichissement INSEE, période, écritures et PieceRef)."""
    raw = await file.read()
    return preview_fec_bytes(
        raw,
        filename=file.filename or "",
        third_party_mode=third_party_mode,
        supplier_roots=supplier_roots,
        client_roots=client_roots,
        target_supplier_prefix=target_supplier_prefix,
        target_client_prefix=target_client_prefix,
    )


@router.post("/reprise-fec")
async def create_or_reprise_company_from_fec(
    fec_file: UploadFile = File(...),
    documents: List[UploadFile] = File(default=[]),
    attach_documents: bool = Form(True),
    reuse_existing_company: bool = Form(False),
    third_party_mode: str = Form("COLLECTIVE_ONLY"),
    supplier_roots: str = Form("09,08,F,FRN,FOU"),
    client_roots: str = Form("01,C,CLI,CLT"),
    target_supplier_prefix: str = Form(""),
    target_client_prefix: str = Form(""),
    siren: str = Form(""),
    name: str = Form(""),
    legal_form: str = Form(""),
    tax_regime: str = Form(""),
    tax_system: str = Form(""),
    tva_regime: str = Form(""),
    address: str = Form(""),
    postal_code: str = Form(""),
    city: str = Form(""),
    ape_code: str = Form(""),
    director_name: str = Form(""),
    db: Session = Depends(get_db),
):
    """Reprise complète d'un dossier à partir d'un FEC (+ normalisation racines Tiers & justificatifs GED si nom == PieceRef)."""
    fec_bytes = await fec_file.read()
    doc_payloads = []
    if attach_documents and documents:
        for d in documents:
            if d and d.filename:
                doc_payloads.append((d.filename, await d.read(), d.content_type or ""))

    res = reprise_dossier_from_fec(
        db=db,
        fec_bytes=fec_bytes,
        fec_filename=fec_file.filename or "fec.txt",
        siren=siren,
        name=name,
        legal_form=legal_form,
        tax_regime=tax_regime,
        tax_system=tax_system,
        tva_regime=tva_regime,
        address=address,
        postal_code=postal_code,
        city=city,
        ape_code=ape_code,
        director_name=director_name,
        reuse_existing_company=reuse_existing_company,
        attach_documents=attach_documents,
        documents=doc_payloads,
        third_party_mode=third_party_mode,
        supplier_roots=supplier_roots,
        client_roots=client_roots,
        target_supplier_prefix=target_supplier_prefix,
        target_client_prefix=target_client_prefix,
    )
    return {
        "company_created": res["company_created"],
        "fiscal_year_created": res["fiscal_year_created"],
        "company": CompanyOut.model_validate(res["company"]).model_dump(mode="json"),
        "fiscal_year_id": res["fiscal_year_id"],
        "millesime": res["millesime"],
        "import_report": res["import_report"],
    }


@router.get("/{company_id}")
def get_company_profile(company_id: int, db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    return _serialize_company_profile(db, company)


@router.put("/{company_id}")
def update_company_profile(company_id: int, payload: CompanyUpdate, db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")

    updates = payload.model_dump(exclude_unset=True)
    if "siren" in updates and updates["siren"] is not None:
        clean_siren = "".join(ch for ch in updates["siren"] if ch.isdigit())
        if len(clean_siren) != 9:
            raise HTTPException(status_code=400, detail="Le SIREN doit contenir exactement 9 chiffres.")
        conflict = db.query(Company).filter(Company.siren == clean_siren, Company.id != company_id).first()
        if conflict:
            raise HTTPException(status_code=400, detail="Un autre dossier utilise déjà ce SIREN.")
        updates["siren"] = clean_siren

    if "siret" in updates and updates["siret"] is not None:
        clean_siret = "".join(ch for ch in updates["siret"] if ch.isdigit())
        if len(clean_siret) != 14:
            raise HTTPException(status_code=400, detail="Le SIRET doit contenir exactement 14 chiffres.")
        updates["siret"] = clean_siret

    associates = updates.pop("associates", None)
    if associates is not None:
        total_pct = round(sum(float(a.get("shares_pct", 0.0) or 0.0) for a in associates), 2)
        if total_pct > 100.01:
            raise HTTPException(status_code=400, detail=f"La somme des parts d'associés dépasse 100 % ({total_pct} %).")
        company.associates_json = json.dumps(associates, ensure_ascii=False)

    for k, v in updates.items():
        if hasattr(company, k):
            setattr(company, k, v)

    if not company.tva_intracom and company.siren:
        company.tva_intracom = _compute_fr_tva(company.siren)

    db.commit()
    db.refresh(company)
    append_audit_block(
        db=db,
        company_id=company.id,
        event_type="MAJ_FICHE_CLIENT",
        reference=f"DOSSIER-{company.siren}",
        payload={
            "name": company.name,
            "tax_regime": company.tax_regime,
            "tax_system": company.tax_system,
            "tva_regime": company.tva_regime,
            "kyc_status": company.kyc_status,
        },
    )
    db.commit()
    return _serialize_company_profile(db, company)


@router.post("", response_model=CompanyOut)
def create_company(payload: CompanyCreate, db: Session = Depends(get_db)):
    existing = db.query(Company).filter(Company.siren == payload.siren).first()
    if existing:
        raise HTTPException(status_code=400, detail="Un dossier avec ce SIREN existe déjà.")

    data = payload.model_dump(exclude={"initial_millesime"})
    if not data.get("tva_intracom"):
        data["tva_intracom"] = _compute_fr_tva(data["siren"])
    company = Company(**data)
    db.add(company)
    db.flush()

    m = payload.initial_millesime
    m_cfg = get_millesime(m)
    fy = FiscalYear(
        company_id=company.id,
        label=f"Exercice {m}",
        millesime=m,
        start_date=date(m, 1, 1),
        end_date=date(m, 12, 31),
        is_closed=False,
        pcg_version=m_cfg["pcg_version"],
    )
    db.add(fy)

    for num, lbl, cls, cat, st, ifrs_c, ifrs_l, co2, tva in PCG_2025_ACCOUNTS:
        db.add(
            Account(
                company_id=company.id,
                number=num,
                label=lbl,
                account_class=cls,
                category=cat,
                pcg_2025_status=st,
                ifrs_code=ifrs_c,
                ifrs_label=ifrs_l,
                co2_factor_kg_per_eur=co2,
                tva_default_rate=tva,
            )
        )
    for code, lbl, jtype in DEFAULT_JOURNALS:
        db.add(Journal(company_id=company.id, code=code, label=lbl, journal_type=jtype))

    db.commit()
    db.refresh(company)
    return company


@router.post("/{company_id}/fiscal-years", response_model=FiscalYearOut)
def create_fiscal_year(company_id: int, payload: FiscalYearCreate, db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    m_cfg = get_millesime(payload.millesime)
    fy = FiscalYear(
        company_id=company_id,
        label=payload.label,
        millesime=payload.millesime,
        start_date=payload.start_date,
        end_date=payload.end_date,
        is_closed=False,
        pcg_version=m_cfg["pcg_version"],
    )
    db.add(fy)
    db.commit()
    db.refresh(fy)
    return fy
