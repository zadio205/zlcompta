"""
Module Emprunts (Tableaux d'amortissement financiers + ICNE 168840 + Rapprochement 164)
& Comptabilité Analytique Multi-Axes + Contrôle Budgétaire (Réel vs Budget).
"""
from collections import defaultdict
from datetime import date
from sqlalchemy.orm import Session
from ..models import AnalyticAllocation, BudgetLine, FiscalYear, Loan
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
    bal_164 = next((r for r in balance if r["account_num"] == "164000"), None)
    compta_164 = round((bal_164["credit"] - bal_164["debit"]), 2) if bal_164 else 0.0

    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
    cutoff_ym = f"{fy.millesime}-12"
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
