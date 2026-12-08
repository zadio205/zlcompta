"""
Continuous Accounting (Comptabilité Continue) :
- Tableau de bord de clôture permanente (Close Readiness Score)
- Calcul & génération automatique des dotations aux amortissements au prorata temporis
- Génération automatique des écritures de cut-off (CCA 486, PCA 487, FNP 4081, FAE 4181)
- Trésorerie prédictive 3-états (Scénarios Central / Optimiste / Stress Test sur 6 mois)
"""
from datetime import date
from sqlalchemy.orm import Session
from ..models import FixedAsset, FiscalYear, JournalEntry
from ..schemas import CutoffCreateRequest, JournalEntryCreate
from .accounting import compute_financial_statements, create_journal_entry


def compute_asset_schedule(asset: FixedAsset, fy: FiscalYear) -> dict:
    base = max(0.0, asset.acquisition_value - asset.residual_value)
    annual_dep = round(base / max(1, asset.useful_life_years), 2)
    # Prorata temporis within fiscal year
    start = max(asset.acquisition_date, fy.start_date)
    end = fy.end_date
    if start > end:
        fy_dep = 0.0
    else:
        days_in_fy = (fy.end_date - fy.start_date).days + 1
        active_days = (end - start).days + 1
        fy_dep = round(annual_dep * min(1.0, active_days / max(1, days_in_fy)), 2)

    elapsed_days_total = max(0, (fy.end_date - asset.acquisition_date).days + 1)
    cumul = min(base, round((annual_dep / 365.0) * elapsed_days_total, 2))
    vnc = round(max(asset.residual_value, asset.acquisition_value - cumul), 2)

    return {
        "id": asset.id,
        "name": asset.name,
        "asset_account": asset.asset_account,
        "depreciation_account": asset.depreciation_account,
        "expense_account": asset.expense_account,
        "acquisition_date": str(asset.acquisition_date),
        "acquisition_value": asset.acquisition_value,
        "useful_life_years": asset.useful_life_years,
        "method": asset.method,
        "annual_depreciation": annual_dep,
        "fy_depreciation": fy_dep,
        "cumulative_depreciation": cumul,
        "net_book_value_vnc": vnc,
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
    has_cutoff = any(e.source == "CUTOFF" or any(l.account_num.startswith(("486", "487", "4081", "4181")) for l in e.lines) for e in entries)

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
    assets = (
        db.query(FixedAsset)
        .filter(FixedAsset.company_id == company_id, FixedAsset.is_active == True)
        .all()
    )
    lines = []
    total_dep = 0.0
    for a in assets:
        sched = compute_asset_schedule(a, fy)
        dep = sched["fy_depreciation"]
        if dep > 0:
            total_dep += dep
            lines.append({
                "account_num": a.expense_account,
                "line_label": f"Dotation amortissement {a.name} ({fy.millesime})",
                "debit": dep,
                "credit": 0.0,
            })
            lines.append({
                "account_num": a.depreciation_account,
                "line_label": f"Amortissement cumulé {a.name}",
                "debit": 0.0,
                "credit": dep,
            })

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
    return {"created": True, "ecriture_num": entry.ecriture_num, "total_depreciation": round(total_dep, 2)}


def generate_cutoff_entry(db: Session, company_id: int, req: CutoffCreateRequest):
    tva = round(req.amount_ht * (req.tva_rate / 100.0), 2)
    ttc = round(req.amount_ht + tva, 2)
    lines = []
    if req.cutoff_type == "CCA":
        lines = [
            {"account_num": "486000", "line_label": f"CCA — {req.label}", "debit": req.amount_ht, "credit": 0.0},
            {"account_num": req.base_account, "line_label": f"Régularisation CCA — {req.label}", "debit": 0.0, "credit": req.amount_ht},
        ]
    elif req.cutoff_type == "PCA":
        lines = [
            {"account_num": req.base_account, "line_label": f"Régularisation PCA — {req.label}", "debit": req.amount_ht, "credit": 0.0},
            {"account_num": "487000", "line_label": f"PCA — {req.label}", "debit": 0.0, "credit": req.amount_ht},
        ]
    elif req.cutoff_type == "FNP":
        lines = [
            {"account_num": req.base_account, "line_label": f"FNP — {req.label}", "debit": req.amount_ht, "credit": 0.0},
        ]
        if tva > 0:
            lines.append({"account_num": "445860", "line_label": f"TVA sur FNP — {req.label}", "debit": tva, "credit": 0.0})
        lines.append({"account_num": "408100", "line_label": f"Fournisseurs FNP — {req.label}", "debit": 0.0, "credit": ttc})
    else:  # FAE
        lines = [
            {"account_num": "418100", "line_label": f"Clients FAE — {req.label}", "debit": ttc, "credit": 0.0},
            {"account_num": req.base_account, "line_label": f"FAE — {req.label}", "debit": 0.0, "credit": req.amount_ht},
        ]
        if tva > 0:
            lines.append({"account_num": "445870", "line_label": f"TVA sur FAE — {req.label}", "debit": 0.0, "credit": tva})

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
