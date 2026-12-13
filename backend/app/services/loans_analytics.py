"""
Module Emprunts (Tableaux d'amortissement financiers + ICNE 168840 + Rapprochement 164)
& Comptabilité Analytique Multi-Axes + Contrôle Budgétaire (Réel vs Budget).
"""
from collections import defaultdict
from datetime import date
from typing import List
from sqlalchemy.orm import Session
from ..models import AnalyticAllocation, BudgetLine, FiscalYear, LeasingContract, Loan
from ..schemas import JournalEntryCreate
from .accounting import compute_trial_balance, create_journal_entry


def compute_loan_schedule(loan: Loan) -> dict:
    r = (loan.annual_rate / 100.0) / 12.0
    n = max(1, loan.duration_months)
    if r > 0:
        monthly_pmt = round(loan.principal * (r / (1 - (1 + r) ** (-n))), 2)
    else:
        monthly_pmt = round(loan.principal / n, 2)

    remaining = loan.principal
    rows = []
    yr, mo = loan.start_date.year, loan.start_date.month
    for i in range(1, n + 1):
        interest = round(remaining * r, 2)
        principal_part = round(min(remaining, monthly_pmt - interest), 2)
        if i == n:
            principal_part = round(remaining, 2)
        remaining = round(max(0.0, remaining - principal_part), 2)
        total_out = round(principal_part + interest + loan.monthly_insurance, 2)
        rows.append({
            "installment": i,
            "month": f"{yr}-{mo:02d}",
            "principal_part": principal_part,
            "interest_part": interest,
            "insurance_part": loan.monthly_insurance,
            "total_payment": total_out,
            "remaining_capital": remaining,
        })
        mo += 1
        if mo > 12:
            mo = 1
            yr += 1

    # ICNE estimé (15 jours d'intérêts courus non échus sur dernière échéance)
    icne_31_12 = round(rows[0]["interest_part"] * 0.5, 2) if rows else 0.0
    return {
        "id": loan.id,
        "name": loan.name,
        "lender": loan.lender,
        "account_loan": loan.account_loan or "164000",
        "principal": loan.principal,
        "annual_rate": loan.annual_rate,
        "duration_months": loan.duration_months,
        "start_date": str(loan.start_date),
        "monthly_payment_excl_ins": monthly_pmt,
        "monthly_insurance": loan.monthly_insurance,
        "icne_estimated": icne_31_12,
        "total_interest": round(sum(x["interest_part"] for x in rows), 2),
        "schedule": rows,
    }


def get_loans_overview(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    loans = db.query(Loan).filter(Loan.company_id == company_id).all()
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    bal_164_rows = [r for r in balance if r["account_num"].startswith("164")]
    accounts_164_detail = [
        {
            "account_num": r["account_num"],
            "label": r["account_label"],
            "solde": round(float(r["credit"]) - float(r["debit"]), 2),
        }
        for r in bal_164_rows
    ]
    compta_164 = round(sum(x["solde"] for x in accounts_164_detail), 2)

    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
    cutoff_ym = f"{fy.millesime}-12" if fy else f"{date.today().year}-12"
    schedules = [compute_loan_schedule(l) for l in loans]

    crd_theorique = 0.0
    for s in schedules:
        last_in_fy = [row for row in s["schedule"] if row["month"] <= cutoff_ym]
        crd_theorique += last_in_fy[-1]["remaining_capital"] if last_in_fy else s["principal"]

    return {
        "loans": schedules,
        "reconciliation_164": {
            "capital_restant_du_tableaux": round(crd_theorique, 2),
            "solde_comptable_164000": compta_164,
            "solde_comptable_164_total": compta_164,
            "accounts_164_detail": accounts_164_detail,
            "ecart": round(crd_theorique - compta_164, 2),
        },
    }


def book_loan_icne(db: Session, company_id: int, loan_id: int, fiscal_year_id: int) -> dict:
    loan = db.query(Loan).filter(Loan.id == loan_id, Loan.company_id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
    sched = compute_loan_schedule(loan)
    icne = sched["icne_estimated"]
    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="OD",
            ecriture_date=fy.end_date,
            piece_ref=f"ICNE-EMP-{loan.id}",
            piece_date=fy.end_date,
            label=f"Intérêts Courus Non Échus (ICNE) — {loan.name}",
            validate_immediately=False,
            source="EMPRUNT",
            lines=[
                {"account_num": loan.account_interest, "line_label": f"ICNE {loan.name}", "debit": icne, "credit": 0.0},
                {"account_num": "168840", "line_label": f"Intérêts courus sur emprunt {loan.name}", "debit": 0.0, "credit": icne},
            ],
        ),
    )
    return {"ecriture_num": entry.ecriture_num, "icne": icne}


def get_analytics_and_budget(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    allocs = (
        db.query(AnalyticAllocation)
        .filter(AnalyticAllocation.company_id == company_id, AnalyticAllocation.fiscal_year_id == fiscal_year_id)
        .all()
    )
    by_axis = defaultdict(lambda: defaultdict(lambda: {"produits": 0.0, "charges": 0.0, "resultat": 0.0}))
    for a in allocs:
        bucket = by_axis[a.axis_name][a.tag_code]
        if a.amount >= 0:
            bucket["produits"] = round(bucket["produits"] + a.amount, 2)
        else:
            bucket["charges"] = round(bucket["charges"] + abs(a.amount), 2)
        bucket["resultat"] = round(bucket["produits"] - bucket["charges"], 2)

    axes_summary = []
    for axis, tags in by_axis.items():
        axes_summary.append({
            "axis": axis,
            "tags": [{"tag": k, **v} for k, v in tags.items()],
        })

    # Contrôle Budgétaire : Réel (Balance) vs Budget
    budgets = (
        db.query(BudgetLine)
        .filter(BudgetLine.company_id == company_id, BudgetLine.fiscal_year_id == fiscal_year_id)
        .all()
    )
    bal = compute_trial_balance(db, company_id, fiscal_year_id)
    bal_map = {r["account_num"]: r for r in bal}

    budget_rows = []
    for b in budgets:
        r = bal_map.get(b.account_num)
        actual = 0.0
        if r:
            actual = round(r["credit"] - r["debit"], 2) if b.account_num.startswith("7") else round(r["debit"] - r["credit"], 2)
        variance = round(actual - b.annual_budget, 2)
        variance_pct = round((variance / b.annual_budget) * 100, 1) if b.annual_budget else 0.0
        budget_rows.append({
            "id": b.id,
            "account_num": b.account_num,
            "label": b.label,
            "analytic_tag": b.analytic_tag,
            "annual_budget": b.annual_budget,
            "actual": actual,
            "variance_eur": variance,
            "variance_pct": variance_pct,
        })

    return {"axes": axes_summary, "budget_vs_actual": budget_rows}


def book_loan_installment(db: Session, company_id: int, loan_id: int, fiscal_year_id: int, installment_num: int) -> dict:
    loan = db.query(Loan).filter(Loan.id == loan_id, Loan.company_id == company_id).first()
    sched = compute_loan_schedule(loan)
    row = next((r for r in sched["schedule"] if r["installment"] == installment_num), None)
    if not row:
        raise ValueError("Échéance introuvable.")
    yr, mo = [int(x) for x in row["month"].split("-")]
    dt = date(yr, mo, min(28, loan.start_date.day))
    lines = [
        {"account_num": loan.account_loan, "line_label": f"Amortissement capital #{installment_num} — {loan.name}", "debit": row["principal_part"], "credit": 0.0},
    ]
    if row["interest_part"] > 0:
        lines.append({"account_num": loan.account_interest, "line_label": f"Intérêts emprunt #{installment_num} — {loan.name}", "debit": row["interest_part"], "credit": 0.0})
    if row["insurance_part"] > 0:
        lines.append({"account_num": loan.account_insurance, "line_label": f"Assurance emprunt #{installment_num} — {loan.name}", "debit": row["insurance_part"], "credit": 0.0})
    lines.append({"account_num": "512000", "line_label": f"Prélèvement échéance #{installment_num} — {loan.lender}", "debit": 0.0, "credit": row["total_payment"]})

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="BQ",
            ecriture_date=dt,
            piece_ref=f"EMP-{loan.id}-E{installment_num:02d}",
            piece_date=dt,
            label=f"Échéance #{installment_num} ({row['month']}) — {loan.name}",
            validate_immediately=False,
            source="EMPRUNT",
            lines=lines,
        ),
    )
    return {"ecriture_num": entry.ecriture_num, "installment": installment_num, "total_payment": row["total_payment"]}


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def compute_leasing_schedule_summary(contract: LeasingContract, fy: FiscalYear) -> dict:
    """Calcule les loyers de l'exercice et la ventilation réglementaire des engagements restants (< 1 an, 1-5 ans, > 5 ans)."""
    n_months = max(1, int(contract.duration_months or 48))
    monthly = round(float(contract.monthly_rent_ht or 0.0), 2)
    start_ym = contract.start_date.year * 12 + (contract.start_date.month - 1)
    end_ym = start_ym + n_months - 1

    fy_start_ym = fy.start_date.year * 12 + (fy.start_date.month - 1)
    fy_end_ym = fy.end_date.year * 12 + (fy.end_date.month - 1)

    months_in_fy = max(0, min(end_ym, fy_end_ym) - max(start_ym, fy_start_ym) + 1)
    rent_fy = round(months_in_fy * monthly, 2)

    months_elapsed = max(0, min(end_ym, fy_end_ym) - start_ym + 1)
    rents_paid_cumul = round(months_elapsed * monthly, 2)

    rem_start = max(start_ym, fy_end_ym + 1)
    rem_months = max(0, end_ym - rem_start + 1)
    m_lt_1y = min(12, rem_months)
    m_1_5y = min(48, max(0, rem_months - 12))
    m_gt_5y = max(0, rem_months - 60)

    rem_lt_1y = round(m_lt_1y * monthly, 2)
    rem_1_to_5y = round(m_1_5y * monthly, 2)
    rem_gt_5y = round(m_gt_5y * monthly, 2)
    total_rem_rents = round(rem_lt_1y + rem_1_to_5y + rem_gt_5y, 2)
    option_val = round(float(contract.residual_purchase_option or 0.0), 2) if contract.is_active else 0.0

    ey, em = _add_months(contract.start_date.year, contract.start_date.month, n_months - 1)
    years_total = max(1.0, n_months / 12.0)
    theo_annual_dep = round(float(contract.asset_original_value or 0.0) / years_total, 2)

    return {
        "id": contract.id,
        "name": contract.name,
        "lessor": contract.lessor,
        "contract_type": contract.contract_type or "MOBILIER",
        "account_num": contract.account_num or "612200",
        "asset_original_value": round(float(contract.asset_original_value or 0.0), 2),
        "start_date": str(contract.start_date),
        "end_month": f"{ey}-{em:02d}",
        "duration_months": n_months,
        "monthly_rent_ht": monthly,
        "residual_purchase_option": option_val,
        "deposit_amount": round(float(contract.deposit_amount or 0.0), 2),
        "is_active": bool(contract.is_active),
        "rent_fy": rent_fy,
        "rents_paid_cumul": rents_paid_cumul,
        "remaining_months": rem_months,
        "remaining_lt_1y": rem_lt_1y,
        "remaining_1_to_5y": rem_1_to_5y,
        "remaining_gt_5y": rem_gt_5y,
        "total_remaining_rents": total_rem_rents,
        "total_off_balance_commitment": round(total_rem_rents + option_val, 2),
        "theoretical_annual_depreciation": theo_annual_dep,
    }


def get_leasings_overview(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        fy = db.query(FiscalYear).filter(FiscalYear.company_id == company_id).first()

    contracts = (
        db.query(LeasingContract)
        .filter(LeasingContract.company_id == company_id)
        .order_by(LeasingContract.start_date.asc(), LeasingContract.id.asc())
        .all()
    )
    items: List[dict] = [compute_leasing_schedule_summary(c, fy) for c in contracts] if fy else []

    balance = compute_trial_balance(db, company_id, fiscal_year_id) if fy else []
    bal_612_rows = [r for r in balance if r["account_num"].startswith("612")]
    accounts_612_detail = [
        {
            "account_num": r["account_num"],
            "label": r["account_label"],
            "solde": round(float(r["debit"]) - float(r["credit"]), 2),
        }
        for r in bal_612_rows
    ]
    compta_612 = round(sum(x["solde"] for x in accounts_612_detail), 2)
    theo_fy = round(sum(x["rent_fy"] for x in items), 2)

    rem_lt_1y = round(sum(x["remaining_lt_1y"] for x in items), 2)
    rem_1_5y = round(sum(x["remaining_1_to_5y"] for x in items), 2)
    rem_gt_5y = round(sum(x["remaining_gt_5y"] for x in items), 2)
    tot_rem = round(rem_lt_1y + rem_1_5y + rem_gt_5y, 2)
    tot_opt = round(sum(x["residual_purchase_option"] for x in items), 2)

    return {
        "contracts": items,
        "summary": {
            "contracts_count": len(items),
            "total_original_value": round(sum(x["asset_original_value"] for x in items), 2),
            "total_rent_fy": theo_fy,
            "total_rents_paid_cumul": round(sum(x["rents_paid_cumul"] for x in items), 2),
            "remaining_lt_1y": rem_lt_1y,
            "remaining_1_to_5y": rem_1_5y,
            "remaining_gt_5y": rem_gt_5y,
            "total_remaining_rents": tot_rem,
            "total_purchase_options": tot_opt,
            "total_off_balance_commitment": round(tot_rem + tot_opt, 2),
        },
        "reconciliation_612": {
            "loyers_theoriques_contrats": theo_fy,
            "solde_comptable_612": compta_612,
            "ecart": round(theo_fy - compta_612, 2),
            "accounts_612_detail": accounts_612_detail,
        },
    }
