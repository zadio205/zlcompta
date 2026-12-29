import json
from datetime import date
from typing import List
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import or_
from sqlalchemy.orm import Session
from ..auth.context import require_expert_comptable
from ..auth.dossiers import refuse_hidden_siren
from ..database import get_db
from ..millesimes import get_millesime, list_millesimes as get_all_millesimes
from ..models import (
    Account,
    BankRule,
    BankTransaction,
    CommercialDoc,
    Company,
    CompanyRevisionSetting,
    EdiTransmission,
    FiscalYear,
    GedDocument,
    Journal,
    JournalEntry,
    RevisionCycle,
    SupplierOcrRule,
    ThirdParty,
)
from ..pcg_data import DEFAULT_JOURNALS, PCG_2025_ACCOUNTS
from ..schemas import ApiModel, CompanyCreate, CompanyOut, CompanyUpdate, FiscalYearCreate, FiscalYearOut
from ..services.company_rules import check_fiscal_year, check_siren
from ..services.dossier_lifecycle import delete_dossier, set_archived
from ..services.edi.transmission_status import transmission_kind, transmission_label
from ..services.imports_mass import preview_fec_bytes, reprise_dossier_from_fec
from ..services.paf import append_audit_block
from ..services.sie import list_tax_offices, tax_office
from ..services.tva import vat_regime
from ..services.usage import refuse_second_company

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
        "last_edi_label": transmission_label(last_edi) if last_edi else None,
        "last_edi_kind": transmission_kind(last_edi) if last_edi else None,
        "last_edi_ref": (last_edi.external_tracking_id or last_edi.interchange_ref) if last_edi else None,
    }
    return out


@router.get("", response_model=List[CompanyOut])
def list_companies(db: Session = Depends(get_db)):
    return db.query(Company).order_by(Company.id.asc()).all()


@router.get("/millesimes/catalog")
def list_millesimes():
    return get_all_millesimes()


@router.get("/defaults/summary")
def get_company_defaults_summary():
    """Retourne le résumé du plan comptable PCG et des journaux créés par défaut sur un dossier vierge."""
    return {
        "pcg_version": "PCG 2025 (ANC 2022-06)",
        "accounts_count": len(PCG_2025_ACCOUNTS),
        "journals_count": len(DEFAULT_JOURNALS),
        "journals": [{"code": c, "label": l, "journal_type": t} for c, l, t in DEFAULT_JOURNALS],
    }


@router.get("/{company_id}/template-summary")
def get_company_template_summary(company_id: int, db: Session = Depends(get_db)):
    """Retourne les éléments structurels disponibles sur un dossier existant pour servir de modèle."""
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier modèle introuvable.")

    general_accounts_count = (
        db.query(Account)
        .filter(
            Account.company_id == company_id,
            or_(Account.is_auxiliary == False, Account.is_auxiliary.is_(None)),  # noqa: E712
        )
        .count()
    )
    auxiliary_accounts_count = (
        db.query(Account)
        .filter(Account.company_id == company_id, Account.is_auxiliary == True)  # noqa: E712
        .count()
    )
    journals = db.query(Journal).filter(Journal.company_id == company_id).order_by(Journal.id.asc()).all()
    bank_rules_count = db.query(BankRule).filter(BankRule.company_id == company_id).count()
    ocr_rules_count = (
        db.query(SupplierOcrRule)
        .filter(SupplierOcrRule.company_id == company_id, SupplierOcrRule.siren != (company.siren or ""))
        .count()
    )
    third_parties_count = db.query(ThirdParty).filter(ThirdParty.company_id == company_id).count()
    rev_setting = (
        db.query(CompanyRevisionSetting)
        .filter(CompanyRevisionSetting.company_id == company_id)
        .first()
    )

    return {
        "company_id": company.id,
        "company_name": company.name,
        "siren": company.siren,
        "legal_form": company.legal_form,
        "tax_regime": company.tax_regime,
        "tax_system": company.tax_system,
        "tva_regime": company.tva_regime,
        "general_accounts_count": general_accounts_count,
        "auxiliary_accounts_count": auxiliary_accounts_count,
        "journals_count": len(journals),
        "journals": [{"code": j.code, "label": j.label, "journal_type": j.journal_type} for j in journals],
        "bank_rules_count": bank_rules_count,
        "ocr_rules_count": ocr_rules_count,
        "third_parties_count": third_parties_count,
        "has_revision_settings": rev_setting is not None,
        "materiality_amount": float(rev_setting.materiality_amount) if rev_setting else None,
        "materiality_pct_ca": float(rev_setting.materiality_pct_ca) if rev_setting else None,
    }


@router.get("/cabinet/portfolio")
def get_cabinet_portfolio(db: Session = Depends(get_db)):
    """Vue Portefeuille Cabinet multi-dossiers (à la MyUnisoft / Pennylane)."""
    from ..services.accounting import compute_financial_statements

    companies = db.query(Company).filter(Company.archived_at.is_(None)).order_by(Company.id.asc()).all()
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
        # Exercice ouvert en cours, sinon le plus récent
        fys = sorted(c.fiscal_years, key=lambda f: f.start_date, reverse=True)
        active_fy = next((f for f in fys if f.start_date <= today <= f.end_date and not f.is_closed), None) or (fys[0] if fys else None)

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
                "tva_regime": vat_regime(c, active_fy) if active_fy else c.tva_regime,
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
                "last_edi_label": transmission_label(last_edi) if last_edi else None,
                "last_edi_kind": transmission_kind(last_edi) if last_edi else None,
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
    keep_validated: bool = Form(False),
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
        keep_validated=keep_validated,
    )
    return {
        "company_created": res["company_created"],
        "fiscal_year_created": res["fiscal_year_created"],
        "company": CompanyOut.model_validate(res["company"]).model_dump(mode="json"),
        "fiscal_year_id": res["fiscal_year_id"],
        "millesime": res["millesime"],
        "import_report": res["import_report"],
    }


@router.post("/{company_id}/archive", response_model=CompanyOut)
def archive_company(company_id: int, db: Session = Depends(get_db)):
    require_expert_comptable("Archivage d'un dossier")
    return set_archived(db, company_id, True)


@router.post("/{company_id}/unarchive", response_model=CompanyOut)
def unarchive_company(company_id: int, db: Session = Depends(get_db)):
    require_expert_comptable("Désarchivage d'un dossier")
    refuse_second_company(db)
    return set_archived(db, company_id, False)


class DossierDeletionReq(ApiModel):
    confirm_siren: str
    accept_retention: bool = False


@router.delete("/{company_id}")
def delete_company(company_id: int, payload: DossierDeletionReq, db: Session = Depends(get_db)):
    require_expert_comptable("Suppression d'un dossier")
    return delete_dossier(db, company_id, payload.confirm_siren, payload.accept_retention)


@router.get("/{company_id}/tax-offices")
def get_tax_offices(company_id: int, postal_code: str = ""):
    """Annuaire des SIE de la DGFiP, avec ceux compétents pour un code postal."""
    return list_tax_offices(postal_code)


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
        if clean_siren != company.siren:
            clean_siren = check_siren(clean_siren)
        refuse_hidden_siren(db, clean_siren)
        conflict = db.query(Company).filter(Company.siren == clean_siren, Company.id != company_id).first()
        if conflict:
            raise HTTPException(status_code=400, detail="Un autre dossier utilise déjà ce SIREN.")
        updates["siren"] = clean_siren

    if "siret" in updates and updates["siret"] is not None:
        clean_siret = "".join(ch for ch in updates["siret"] if ch.isdigit())
        if clean_siret and len(clean_siret) != 14:
            raise HTTPException(status_code=400, detail="Le SIRET doit contenir exactement 14 chiffres.")
        updates["siret"] = clean_siret

    for key in ("sie_id", "tax_file_number", "tax_file_key"):
        if key in updates:
            updates[key] = (updates[key] or "").strip()
    if updates.get("sie_id", "") not in ("", company.sie_id):
        office = tax_office(updates["sie_id"])
        if not office:
            raise HTTPException(status_code=400, detail="Ce service des impôts n'est pas dans l'annuaire de la DGFiP, ou il a fermé.")
        updates["sie_name"] = office["name"]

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
            "sie_name": company.sie_name,
        },
    )
    db.commit()
    return _serialize_company_profile(db, company)


@router.post("", response_model=CompanyOut)
def create_company(payload: CompanyCreate, db: Session = Depends(get_db)):
    refuse_second_company(db)
    payload.siren = check_siren(payload.siren)
    refuse_hidden_siren(db, payload.siren)
    existing = db.query(Company).filter(Company.siren == payload.siren).first()
    if existing:
        raise HTTPException(status_code=400, detail="Un dossier avec ce SIREN existe déjà.")

    template = None
    if payload.template_company_id is not None:
        template = db.query(Company).filter(Company.id == payload.template_company_id).first()
        if not template:
            raise HTTPException(status_code=404, detail="Dossier modèle introuvable.")

    data = payload.model_dump(
        exclude={
            "initial_millesime",
            "template_company_id",
            "copy_accounts",
            "copy_journals",
            "copy_bank_rules",
            "copy_ocr_rules",
            "copy_revision_settings",
            "copy_third_parties",
        }
    )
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

    copied_accounts = 0
    copied_journals = 0
    copied_bank_rules = 0
    copied_ocr_rules = 0
    copied_third_parties = 0
    copied_revision = False

    # 1. Plan comptable : copie depuis le dossier modèle ou PCG 2025 par défaut
    if template and payload.copy_accounts:
        src_query = db.query(Account).filter(Account.company_id == template.id)
        if not payload.copy_third_parties:
            src_query = src_query.filter(or_(Account.is_auxiliary == False, Account.is_auxiliary.is_(None)))  # noqa: E712
        seen_nums = set()
        for src_acc in src_query.order_by(Account.number.asc(), Account.id.asc()).all():
            if src_acc.number in seen_nums:
                continue
            seen_nums.add(src_acc.number)
            db.add(
                Account(
                    company_id=company.id,
                    number=src_acc.number,
                    label=src_acc.label,
                    account_class=src_acc.account_class,
                    category=src_acc.category,
                    is_auxiliary=bool(src_acc.is_auxiliary) if payload.copy_third_parties else False,
                    pcg_2025_status=src_acc.pcg_2025_status,
                    ifrs_code=src_acc.ifrs_code,
                    ifrs_label=src_acc.ifrs_label,
                    co2_factor_kg_per_eur=src_acc.co2_factor_kg_per_eur,
                    tva_default_rate=src_acc.tva_default_rate,
                )
            )
            copied_accounts += 1

    if copied_accounts == 0:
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
            copied_accounts += 1

    # 2. Journaux : copie depuis le dossier modèle ou 5 journaux standards par défaut
    if template and payload.copy_journals:
        seen_codes = set()
        for src_j in db.query(Journal).filter(Journal.company_id == template.id).order_by(Journal.id.asc()).all():
            if src_j.code in seen_codes:
                continue
            seen_codes.add(src_j.code)
            db.add(Journal(company_id=company.id, code=src_j.code, label=src_j.label, journal_type=src_j.journal_type))
            copied_journals += 1

    if copied_journals == 0:
        for code, lbl, jtype in DEFAULT_JOURNALS:
            db.add(Journal(company_id=company.id, code=code, label=lbl, journal_type=jtype))
            copied_journals += 1

    # 3. Paramètres optionnels copiés depuis le dossier modèle (sans écritures, GED ni banque)
    if template:
        if payload.copy_bank_rules:
            for rule in db.query(BankRule).filter(BankRule.company_id == template.id).order_by(BankRule.id.asc()).all():
                db.add(
                    BankRule(
                        company_id=company.id,
                        keyword=rule.keyword,
                        target_account=rule.target_account,
                        tva_rate=rule.tva_rate,
                        label_override=rule.label_override,
                    )
                )
                copied_bank_rules += 1

        if payload.copy_ocr_rules:
            excluded_sirens = {s for s in (company.siren, template.siren) if s}
            for ocr_rule in (
                db.query(SupplierOcrRule)
                .filter(SupplierOcrRule.company_id == template.id)
                .order_by(SupplierOcrRule.id.asc())
                .all()
            ):
                if ocr_rule.siren in excluded_sirens:
                    continue
                db.add(
                    SupplierOcrRule(
                        company_id=company.id,
                        siren=ocr_rule.siren,
                        supplier_name=ocr_rule.supplier_name,
                        default_account_num=ocr_rule.default_account_num,
                        default_journal_code=ocr_rule.default_journal_code,
                        default_tva_rate=ocr_rule.default_tva_rate,
                        usage_count=1,
                    )
                )
                copied_ocr_rules += 1

        if payload.copy_revision_settings:
            rev = (
                db.query(CompanyRevisionSetting)
                .filter(CompanyRevisionSetting.company_id == template.id)
                .first()
            )
            if rev:
                db.add(
                    CompanyRevisionSetting(
                        company_id=company.id,
                        materiality_amount=rev.materiality_amount,
                        materiality_pct_ca=rev.materiality_pct_ca,
                    )
                )
                copied_revision = True

        if payload.copy_third_parties:
            for tp in db.query(ThirdParty).filter(ThirdParty.company_id == template.id).order_by(ThirdParty.id.asc()).all():
                if tp.siren and tp.siren == company.siren:
                    continue
                db.add(
                    ThirdParty(
                        company_id=company.id,
                        party_type=tp.party_type,
                        code_aux=tp.code_aux,
                        name=tp.name,
                        siren=tp.siren,
                        siret=tp.siret,
                        tva_intracom=tp.tva_intracom,
                        address=tp.address,
                        postal_code=tp.postal_code,
                        city=tp.city,
                        country=tp.country,
                        contact_name=tp.contact_name,
                        email=tp.email,
                        phone=tp.phone,
                        payment_terms_days=tp.payment_terms_days,
                        payment_method=tp.payment_method,
                        credit_limit=tp.credit_limit,
                        iban=tp.iban,
                        bic=tp.bic,
                        status=tp.status,
                        notes=tp.notes,
                        kyc_risk_level=tp.kyc_risk_level,
                    )
                )
                copied_third_parties += 1

    db.flush()
    append_audit_block(
        db=db,
        company_id=company.id,
        event_type="CREATION_DOSSIER",
        reference=f"DOSSIER-{company.siren}",
        payload={
            "source": "TEMPLATE" if template else "DEFAULT_PCG_2025",
            "template_company_id": template.id if template else None,
            "template_company_name": template.name if template else None,
            "accounts_count": copied_accounts,
            "journals_count": copied_journals,
            "bank_rules_count": copied_bank_rules,
            "ocr_rules_count": copied_ocr_rules,
            "third_parties_count": copied_third_parties,
            "revision_settings_copied": copied_revision,
        },
    )

    db.commit()
    db.refresh(company)
    return company


@router.post("/{company_id}/fiscal-years", response_model=FiscalYearOut)
def create_fiscal_year(company_id: int, payload: FiscalYearCreate, db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    check_fiscal_year(payload.start_date, payload.end_date, payload.millesime)
    overlap = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.start_date <= payload.end_date, FiscalYear.end_date >= payload.start_date)
        .first()
    )
    if overlap:
        raise HTTPException(
            status_code=400,
            detail=f"Ces dates chevauchent {overlap.label} ({overlap.start_date:%d/%m/%Y} au {overlap.end_date:%d/%m/%Y}).",
        )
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
