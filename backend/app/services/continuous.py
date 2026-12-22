"""
Continuous Accounting (Comptabilité Continue) :
- Tableau de bord de clôture permanente (Close Readiness Score)
- Calcul & génération automatique des dotations aux amortissements au prorata temporis
- Génération automatique des écritures de cut-off (CCA 486, PCA 487, FNP 4081, FAE 4181)
- Trésorerie prédictive 3-états (Scénarios Central / Optimiste / Stress Test sur 6 mois)
"""
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..models import Account, FixedAsset, FiscalYear, JournalEntry
from ..schemas import CutoffCreateRequest, JournalEntryCreate
from .accounting import compute_financial_statements, create_journal_entry
from .assets import compute_asset_year_values, derive_depreciation_account
from .paf import append_audit_block


def compute_asset_schedule(asset: FixedAsset, fy: FiscalYear) -> dict:
    base = max(0.0, float(asset.acquisition_value or 0.0) - float(asset.residual_value or 0.0))
    annual_dep = round(base / max(1, asset.useful_life_years), 2)
    vals = compute_asset_year_values(asset, fy.start_date, fy.end_date)

    return {
        "id": asset.id,
        "name": asset.name,
        "asset_account": asset.asset_account,
        "depreciation_account": asset.depreciation_account or derive_depreciation_account(asset.asset_account, asset.method),
        "expense_account": asset.expense_account,
        "acquisition_date": str(asset.acquisition_date),
        "acquisition_value": asset.acquisition_value,
        "useful_life_years": asset.useful_life_years,
        "method": asset.method,
        "annual_depreciation": annual_dep,
        "fy_depreciation": vals["dotation_economique"],
        "fy_derogatoire": vals["dotation_derogatoire"],
        "fy_reprise_derogatoire": vals["reprise_derogatoire"],
        "cumulative_depreciation": vals["cumul_economique"],
        "net_book_value_vnc": vals["vnc"],
    }


def get_continuous_close_dashboard(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    entries = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .all()
    )
    assets = (
        db.query(FixedAsset)
        .filter(FixedAsset.company_id == company_id, FixedAsset.is_active == True)
        .all()
    )

    total_entries = len(entries)
    validated_entries = sum(1 for e in entries if e.status == "VALIDE")
    brouillard_entries = total_entries - validated_entries

    all_lines = [l for e in entries for l in e.lines if l.account_num.startswith(("401", "411"))]
    lettrable_count = len(all_lines)
    lettred_count = sum(1 for l in all_lines if l.ecriture_let)

    has_amort = any(e.source == "AMORTISSEMENT" or any(l.account_num.startswith("681") for l in e.lines) for e in entries)
    has_cutoff = any(
        e.source in ("CUTOFF", "REVISION_CUTOFF")
        or any(l.account_num.startswith(("486", "487", "4081", "4181")) for l in e.lines)
        for e in entries
    )

    # Close readiness score (0..100)
    score = 0
    if total_entries > 0:
        score += int((validated_entries / total_entries) * 40)
    if lettrable_count > 0:
        score += int((lettred_count / lettrable_count) * 25)
    else:
        score += 25
    if has_amort or len(assets) == 0:
        score += 20
    if has_cutoff:
        score += 15

    asset_schedules = [compute_asset_schedule(a, fy) for a in assets]

    # 6-month predictive 3-statement cashflow simulation
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    cash_now = stmts["bilan"]["actif"]["disponibilites"]
    monthly_rev = round(stmts["compte_de_resultat"]["chiffre_affaires"] / 12.0, 2)
    monthly_opex = round(
        (stmts["compte_de_resultat"]["total_charges_exploitation"] - stmts["compte_de_resultat"]["dotations_amortissements"]) / 12.0,
        2,
    )
    monthly_net = monthly_rev - monthly_opex

    months = ["M+1", "M+2", "M+3", "M+4", "M+5", "M+6"]
    forecast = []
    c_central, c_opt, c_stress = cash_now, cash_now, cash_now
    for i, m in enumerate(months, start=1):
        c_central = round(c_central + monthly_net, 2)
        c_opt = round(c_opt + monthly_rev * 1.15 - monthly_opex * 0.96, 2)
        c_stress = round(c_stress + monthly_rev * 0.78 - monthly_opex * 1.05, 2)
        forecast.append({
            "month": m,
            "central": c_central,
            "optimiste": c_opt,
            "stress_test": c_stress,
        })

    return {
        "readiness_score": min(100, score),
        "checklist": [
            {
                "id": "validation",
                "label": "Validation & Scellement PAF des écritures",
                "done": brouillard_entries == 0 and total_entries > 0,
                "detail": f"{validated_entries}/{total_entries} écritures validées ({brouillard_entries} en brouillard)",
            },
            {
                "id": "lettrage",
                "label": "Lettrage des comptes tiers (401 / 411)",
                "done": lettrable_count > 0 and lettred_count / max(1, lettrable_count) >= 0.7,
                "detail": f"{lettred_count}/{lettrable_count} lignes tiers lettrées",
            },
            {
                "id": "amortissements",
                "label": "Dotations aux amortissements (6811)",
                "done": has_amort,
                "detail": f"{len(assets)} immobilisations suivies (dotation annuelle totale : {sum(a['fy_depreciation'] for a in asset_schedules):,.2f} €)",
            },
            {
                "id": "cutoff",
                "label": "Écritures d'inventaire & Cut-Off (CCA / PCA / FNP / FAE)",
                "done": has_cutoff,
                "detail": "Écritures de régularisation comptabilisées" if has_cutoff else "Aucune OD de cut-off générée",
            },
        ],
        "assets": asset_schedules,
        "cashflow_forecast": {
            "starting_cash": cash_now,
            "monthly_burn_or_surplus": round(monthly_net, 2),
            "series": forecast,
        },
    }


def run_auto_depreciation(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : comptabilisation des dotations interdite.")

    existing = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            (JournalEntry.source == "AMORTISSEMENT") | (JournalEntry.piece_ref == f"AMORT-{fy.millesime}"),
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"Les dotations aux amortissements {fy.millesime} ont déjà été comptabilisées ({existing.ecriture_num}).",
        )

    assets = (
        db.query(FixedAsset)
        .filter(FixedAsset.company_id == company_id, FixedAsset.is_active == True)
        .all()
    )
    lines = []
    total_dep = 0.0
    total_derog = 0.0
    total_rep_derog = 0.0
    assets_count = 0

    for a in assets:
        vals = compute_asset_year_values(a, fy.start_date, fy.end_date)
        if not vals["exists_in_fy"]:
            continue
        dep = vals["dotation_economique"]
        dot_derog = vals["dotation_derogatoire"]
        rep_derog = vals["reprise_derogatoire"]
        dep_acc = a.depreciation_account or derive_depreciation_account(a.asset_account, a.method)

        booked_any = False
        if dep > 0 and dep_acc:
            _ensure_cutoff_account(db, company_id, a.expense_account, f"Dotations {a.expense_account}", "CHARGES")
            _ensure_cutoff_account(db, company_id, dep_acc, f"Amortissements {a.asset_account}", "IMMO")
            total_dep = round(total_dep + dep, 2)
            lines.append({
                "account_num": a.expense_account,
                "line_label": f"Dotation amortissement {a.name} ({fy.millesime})",
                "debit": dep,
                "credit": 0.0,
            })
            lines.append({
                "account_num": dep_acc,
                "line_label": f"Amortissement cumulé {a.name}",
                "debit": 0.0,
                "credit": dep,
            })
            booked_any = True

        if dot_derog > 0:
            _ensure_cutoff_account(db, company_id, "687250", "Dotations aux amortissements dérogatoires", "CHARGES")
            _ensure_cutoff_account(db, company_id, "145000", "Amortissements dérogatoires", "PASSIF")
            total_derog = round(total_derog + dot_derog, 2)
            lines.append({
                "account_num": "687250",
                "line_label": f"Dotation dérogatoire {a.name} ({fy.millesime})",
                "debit": dot_derog,
                "credit": 0.0,
            })
            lines.append({
                "account_num": "145000",
                "line_label": f"Amortissement dérogatoire {a.name}",
                "debit": 0.0,
                "credit": dot_derog,
            })
            booked_any = True

        if rep_derog > 0:
            _ensure_cutoff_account(db, company_id, "145000", "Amortissements dérogatoires", "PASSIF")
            _ensure_cutoff_account(db, company_id, "787250", "Reprises sur amortissements dérogatoires", "PRODUITS")
            total_rep_derog = round(total_rep_derog + rep_derog, 2)
            lines.append({
                "account_num": "145000",
                "line_label": f"Reprise dérogatoire {a.name} ({fy.millesime})",
                "debit": rep_derog,
                "credit": 0.0,
            })
            lines.append({
                "account_num": "787250",
                "line_label": f"Reprise amort. dérogatoire {a.name}",
                "debit": 0.0,
                "credit": rep_derog,
            })
            booked_any = True

        if booked_any:
            assets_count += 1

    if not lines:
        return {"created": False, "message": "Aucune dotation à comptabiliser."}

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="OD",
            ecriture_date=fy.end_date,
            piece_ref=f"AMORT-{fy.millesime}",
            piece_date=fy.end_date,
            label=f"Dotations automatiques aux amortissements — {fy.label}",
            validate_immediately=True,
            source="AMORTISSEMENT",
            lines=lines,
        ),
    )
    append_audit_block(
        db,
        company_id,
        event_type="AMORTISSEMENTS_DOTATIONS",
        reference=entry.ecriture_num,
        payload={
            "fiscal_year_id": fiscal_year_id,
            "millesime": fy.millesime,
            "assets_count": assets_count,
            "total_depreciation": total_dep,
            "total_derogatoire": total_derog,
            "total_reprise_derogatoire": total_rep_derog,
        },
    )
    db.commit()
    return {
        "created": True,
        "ecriture_num": entry.ecriture_num,
        "entry_id": entry.id,
        "total_depreciation": total_dep,
        "total_derogatoire": total_derog,
        "total_reprise_derogatoire": total_rep_derog,
        "assets_count": assets_count,
    }


def _ensure_cutoff_account(db: Session, company_id: int, number: str, label: str, category: str = "TIERS") -> None:
    if not db.query(Account).filter(Account.company_id == company_id, Account.number == number).first():
        cls = int(number[0]) if number and number[0].isdigit() else 4
        db.add(Account(company_id=company_id, number=number, label=label, account_class=cls, category=category))
        db.flush()


def generate_cutoff_entry(db: Session, company_id: int, req: CutoffCreateRequest):
    tva = round(req.amount_ht * (req.tva_rate / 100.0), 2)
    ttc = round(req.amount_ht + tva, 2)
    base_acc = (req.base_account or "").strip()
    _ensure_cutoff_account(db, company_id, base_acc, f"Compte {base_acc}", "CHARGES" if base_acc.startswith("6") else "PRODUITS")
    lines = []
    if req.cutoff_type == "CCA":
        _ensure_cutoff_account(db, company_id, "486000", "Charges constatées d'avance", "TIERS")
        lines = [
            {"account_num": "486000", "line_label": f"CCA — {req.label}", "debit": req.amount_ht, "credit": 0.0},
            {"account_num": base_acc, "line_label": f"Régularisation CCA — {req.label}", "debit": 0.0, "credit": req.amount_ht},
        ]
    elif req.cutoff_type == "PCA":
        _ensure_cutoff_account(db, company_id, "487000", "Produits constatés d'avance", "TIERS")
        lines = [
            {"account_num": base_acc, "line_label": f"Régularisation PCA — {req.label}", "debit": req.amount_ht, "credit": 0.0},
            {"account_num": "487000", "line_label": f"PCA — {req.label}", "debit": 0.0, "credit": req.amount_ht},
        ]
    elif req.cutoff_type == "FNP":
        _ensure_cutoff_account(db, company_id, "408100", "Fournisseurs — Factures non parvenues", "TIERS")
        lines = [
            {"account_num": base_acc, "line_label": f"FNP — {req.label}", "debit": req.amount_ht, "credit": 0.0},
        ]
        if tva > 0:
            _ensure_cutoff_account(db, company_id, "445860", "TVA sur factures non parvenues", "TIERS")
            lines.append({"account_num": "445860", "line_label": f"TVA sur FNP — {req.label}", "debit": tva, "credit": 0.0, "tva_rate": round(float(req.tva_rate), 2)})
        lines.append({"account_num": "408100", "line_label": f"Fournisseurs FNP — {req.label}", "debit": 0.0, "credit": ttc})
    else:  # FAE
        _ensure_cutoff_account(db, company_id, "418100", "Clients — Produits non encore facturés", "TIERS")
        lines = [
            {"account_num": "418100", "line_label": f"Clients FAE — {req.label}", "debit": ttc, "credit": 0.0},
            {"account_num": base_acc, "line_label": f"FAE — {req.label}", "debit": 0.0, "credit": req.amount_ht, "tva_rate": round(float(req.tva_rate), 2)},
        ]
        if tva > 0:
            _ensure_cutoff_account(db, company_id, "445870", "TVA sur factures à établir", "TIERS")
            lines.append({"account_num": "445870", "line_label": f"TVA sur FAE — {req.label}", "debit": 0.0, "credit": tva, "tva_rate": round(float(req.tva_rate), 2)})

    return create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=req.fiscal_year_id,
            journal_code="OD",
            ecriture_date=req.cutoff_date,
            piece_ref=f"{req.cutoff_type}-{req.cutoff_date.strftime('%Y%m%d')}",
            piece_date=req.cutoff_date,
            label=f"Cut-Off {req.cutoff_type} — {req.label}",
            validate_immediately=True,
            source="CUTOFF",
            lines=lines,
        ),
    )
