"""
Continuous Accounting (Comptabilité Continue) :
- Tableau de bord de clôture permanente (Close Readiness Score)
- Calcul & génération automatique des dotations aux amortissements au prorata temporis
- Génération automatique des écritures de cut-off (CCA 486, PCA 487, FNP 4081, FAE 4181)
- Trésorerie prédictive 3-états (Scénarios Central / Optimiste / Stress Test sur 6 mois)
"""
from fastapi import HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from ..models import EntryLine, FixedAsset, FiscalYear, JournalEntry
from ..schemas import CutoffCreateRequest, JournalEntryCreate
from .accounting import compute_financial_statements, create_journal_entry
from .assets import asset_amounts_for_period, depreciation_lines


def compute_asset_schedule(asset: FixedAsset, fy: FiscalYear) -> dict:
    base = max(0.0, asset.acquisition_value - asset.residual_value)
    amounts = asset_amounts_for_period(asset, fy.start_date, fy.end_date)
    annual_dep = round(base / max(1, asset.useful_life_years), 2)
    fy_dep = amounts["dotation"]
    cumul = amounts["cumul"]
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
    in_year = (JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)

    def has_source(source: str) -> bool:
        return db.query(JournalEntry.id).filter(*in_year, JournalEntry.source == source).first() is not None

    def lines_on(prefixes: tuple):
        return (
            db.query(EntryLine.id)
            .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
            .filter(*in_year, or_(*[EntryLine.account_num.like(f"{p}%") for p in prefixes]))
        )

    assets = (
        db.query(FixedAsset)
        .filter(FixedAsset.company_id == company_id, FixedAsset.is_active == True)
        .all()
    )

    total_entries = db.query(JournalEntry.id).filter(*in_year).count()
    validated_entries = db.query(JournalEntry.id).filter(*in_year, JournalEntry.status == "VALIDE").count()
    brouillard_entries = total_entries - validated_entries

    third_party_lines = lines_on(("401", "411"))
    lettrable_count = third_party_lines.count()
    lettred_count = third_party_lines.filter(func.coalesce(EntryLine.ecriture_let, "") != "").count()

    has_amort = has_source("AMORTISSEMENT") or lines_on(("681",)).first() is not None
    has_cutoff = has_source("CUTOFF") or lines_on(("486", "487", "4081", "4181")).first() is not None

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
    assets = db.query(FixedAsset).filter(FixedAsset.company_id == company_id).order_by(FixedAsset.id.asc()).all()
    lines, total_dep = depreciation_lines(db, fy, assets)
    if not lines:
        return {"created": False, "message": f"Aucune dotation à comptabiliser : l'exercice {fy.label} est à jour."}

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
            validate_immediately=False,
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
