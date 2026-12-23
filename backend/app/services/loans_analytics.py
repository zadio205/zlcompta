"""
Module Emprunts (Tableaux d'amortissement financiers + ICNE 168840 + Rapprochement 164)
& Comptabilité Analytique Multi-Axes + Contrôle Budgétaire (Réel vs Budget).
"""
import json
import re
from collections import defaultdict
from datetime import date, timedelta
from typing import List, Optional
from sqlalchemy.orm import Session
from ..database import take_write_lock
from ..models import AnalyticAllocation, BudgetLine, FiscalYear, JournalEntry, LeasingContract, Loan
from ..schemas import JournalEntryCreate
from .accounting import compute_trial_balance, create_journal_entry


def _parse_ym(month_str: str) -> int:
    try:
        parts = str(month_str).split("-")
        return int(parts[0]) * 12 + (int(parts[1]) - 1)
    except Exception:
        return 0


def _refuse_booked_installment(db: Session, company_id: int, piece_ref: str, installment_num: int) -> None:
    existing = (
        db.query(JournalEntry.ecriture_num)
        .filter(JournalEntry.company_id == company_id, JournalEntry.piece_ref == piece_ref)
        .first()
    )
    if existing:
        raise ValueError(f"L'échéance {installment_num} est déjà comptabilisée (écriture {existing[0]}).")


def _installment_date(row: dict, day: int) -> date:
    raw = str(row.get("due_date") or "")[:10]
    try:
        return date.fromisoformat(raw)
    except ValueError:
        year, month = [int(x) for x in row["month"].split("-")]
        return date(year, month, min(28, day))


def loan_accrued_interest(loan: Loan, rows: List[dict], closing: date) -> float:
    """
    Intérêts courus non échus à la clôture : part, au jour près, des intérêts de la première échéance qui la suit.
    """
    if closing < loan.start_date:
        return 0.0  # emprunt pas encore débloqué
    previous = None
    for row in rows:
        due = _installment_date(row, loan.start_date.day)
        if due > closing:
            if previous is None:
                previous = (due.replace(day=1) - timedelta(days=1)).replace(day=min(28, due.day))
            days = max(1, (due - previous).days)
            elapsed = min(days, max(0, (closing - previous).days))
            return round(float(row["interest_part"]) * elapsed / days, 2)
        previous = due
    return 0.0


def compute_loan_schedule(loan: Loan, closing: Optional[date] = None) -> dict:
    raw_custom = getattr(loan, "custom_schedule_json", None) or ""
    rows = []
    schedule_source = "CALCULATED"

    if raw_custom.strip():
        try:
            loaded = json.loads(raw_custom)
            if isinstance(loaded, list) and len(loaded) > 0:
                rem = float(loan.principal or 0.0)
                for idx, item in enumerate(loaded, start=1):
                    p_part = round(float(item.get("principal_part", 0.0) or 0.0), 2)
                    i_part = round(float(item.get("interest_part", 0.0) or 0.0), 2)
                    ins_part = round(float(item.get("insurance_part", 0.0) or 0.0), 2)
                    tot_part = item.get("total_payment")
                    if tot_part is None:
                        tot_part = round(p_part + i_part + ins_part, 2)
                    else:
                        tot_part = round(float(tot_part), 2)
                    if item.get("remaining_capital") is not None:
                        rem = round(max(0.0, float(item["remaining_capital"])), 2)
                    else:
                        rem = round(max(0.0, rem - p_part), 2)
                    due_date = item.get("due_date") or None
                    month_str = item.get("month") or (str(due_date)[:7] if due_date else f"{loan.start_date.year}-{loan.start_date.month:02d}")
                    rows.append({
                        "installment": int(item.get("installment") or idx),
                        "due_date": due_date,
                        "month": month_str,
                        "principal_part": p_part,
                        "interest_part": i_part,
                        "insurance_part": ins_part,
                        "total_payment": tot_part,
                        "remaining_capital": rem,
                    })
                schedule_source = "IMPORTED"
        except Exception:
            rows = []

    if rows:
        amort_pmts = [round(x["principal_part"] + x["interest_part"], 2) for x in rows if x["principal_part"] > 0]
        monthly_pmt = amort_pmts[0] if amort_pmts else round(rows[0]["principal_part"] + rows[0]["interest_part"], 2)
    else:
        r = (loan.annual_rate / 100.0) / 12.0
        n = max(1, loan.duration_months)
        if r > 0:
            monthly_pmt = round(loan.principal * (r / (1 - (1 + r) ** (-n))), 2)
        else:
            monthly_pmt = round(loan.principal / n, 2)

        remaining = loan.principal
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
                "due_date": f"{yr:04d}-{mo:02d}-{min(28, loan.start_date.day):02d}",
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

    icne = loan_accrued_interest(loan, rows, closing or date.today())
    return {
        "id": loan.id,
        "name": loan.name,
        "lender": loan.lender,
        "account_loan": loan.account_loan or "164000",
        "account_interest": loan.account_interest or "661100",
        "account_insurance": loan.account_insurance or "616000",
        "account_bank": getattr(loan, "account_bank", None) or "512000",
        "account_icne": getattr(loan, "account_icne", None) or "168840",
        "journal_code": getattr(loan, "journal_code", None) or "BQ",
        "icne_journal_code": getattr(loan, "icne_journal_code", None) or "OD",
        "principal": loan.principal,
        "annual_rate": loan.annual_rate,
        "duration_months": len(rows) if schedule_source == "IMPORTED" else loan.duration_months,
        "start_date": str(loan.start_date),
        "monthly_payment_excl_ins": monthly_pmt,
        "monthly_insurance": loan.monthly_insurance,
        "icne_estimated": icne,
        "total_interest": round(sum(x["interest_part"] for x in rows), 2),
        "schedule_source": schedule_source,
        "schedule": rows,
    }


def loan_maturities(schedule: List[dict], closing: date) -> dict:
    """Capital restant dû à la clôture, réparti par échéance (annexe et tableau des dettes)."""
    end = closing.year * 12 + closing.month - 1
    out = {"moins_1_an": 0.0, "de_1_a_5_ans": 0.0, "plus_5_ans": 0.0}
    for row in schedule:
        months = _parse_ym(row["month"]) - end
        if months > 0:
            out["moins_1_an" if months <= 12 else "de_1_a_5_ans" if months <= 60 else "plus_5_ans"] += row["principal_part"]
    return {k: round(v, 2) for k, v in out.items()}


def get_loans_overview(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    loans = db.query(Loan).filter(Loan.company_id == company_id).order_by(Loan.id.asc()).all()
    loan_by_id = {l.id: l for l in loans}
    configured_loan_accounts = {(l.account_loan or "164000") for l in loans}
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    bal_map_credit = {
        r["account_num"]: round(float(r["credit"]) - float(r["debit"]), 2) for r in balance
    }
    bal_164_rows = [
        r for r in balance if r["account_num"].startswith("164") or r["account_num"] in configured_loan_accounts
    ]
    accounts_164_detail = [
        {
            "account_num": r["account_num"],
            "label": r["account_label"],
            "solde": round(float(r["credit"]) - float(r["debit"]), 2),
        }
        for r in bal_164_rows
    ]
    compta_164 = round(sum(x["solde"] for x in accounts_164_detail), 2)

    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
    fy_start_ym = f"{fy.start_date.year:04d}-{fy.start_date.month:02d}" if fy else f"{date.today().year:04d}-01"
    cutoff_ym = f"{fy.end_date.year:04d}-{fy.end_date.month:02d}" if fy else f"{date.today().year:04d}-12"

    # Détection des échéances réellement comptabilisées sur l'exercice (EMP-<loan_id>-E<num>)
    booked_map: dict[tuple[int, int], str] = {}
    emp_entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.piece_ref.like("EMP-%"),
        )
        .order_by(JournalEntry.id.asc())
        .all()
    )
    for je in emp_entries:
        m = re.match(r"^EMP-(\d+)-E(\d+)$", (je.piece_ref or "").strip())
        if m:
            booked_map[(int(m.group(1)), int(m.group(2)))] = je.ecriture_num

    schedules = [compute_loan_schedule(l, fy.end_date if fy else None) for l in loans]

    crd_theorique = 0.0
    for s in schedules:
        loan_obj = loan_by_id.get(s["id"])
        for row in s["schedule"]:
            ecriture_num = booked_map.get((s["id"], int(row["installment"])))
            row["booked"] = bool(ecriture_num)
            row["booked_ecriture_num"] = ecriture_num

        if fy and loan_obj and loan_obj.start_date > fy.end_date:
            crd_fin = 0.0
            cap_ex = 0.0
            int_ex = 0.0
        else:
            le_fy = [row for row in s["schedule"] if row["month"] <= cutoff_ym]
            in_fy = [row for row in s["schedule"] if fy_start_ym <= row["month"] <= cutoff_ym]
            crd_fin = round(le_fy[-1]["remaining_capital"], 2) if le_fy else round(float(s["principal"]), 2)
            cap_ex = round(sum(float(row["principal_part"]) for row in in_fy), 2)
            int_ex = round(sum(float(row["interest_part"]) for row in in_fy), 2)

        s["crd_fin_exercice"] = crd_fin
        s["capital_amorti_exercice"] = cap_ex
        s["interets_exercice"] = int_ex
        s["booked_installments_count"] = sum(1 for row in s["schedule"] if row["booked"])
        crd_theorique += crd_fin

    # Rapprochement par compte d'emprunt réel (permet d'afficher le solde comptable réel du contrat sélectionné)
    for s in schedules:
        acc_loan = s["account_loan"] or "164000"
        same_acc = [x for x in schedules if (x["account_loan"] or "164000") == acc_loan]
        solde_compte = bal_map_credit.get(acc_loan, 0.0)
        crd_sur_compte = round(sum(float(x["crd_fin_exercice"]) for x in same_acc), 2)
        s["solde_comptable_compte"] = solde_compte
        s["shared_account_loans_count"] = len(same_acc)
        s["crd_total_sur_compte"] = crd_sur_compte
        s["ecart_compte"] = round(float(s["crd_fin_exercice"]) - solde_compte, 2)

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
    take_write_lock(db, company_id)  # avant de chercher une écriture existante : un double clic en passerait deux
    loan = db.query(Loan).filter(Loan.id == loan_id, Loan.company_id == company_id).populate_existing().first()
    if not loan:
        raise ValueError("Emprunt introuvable.")
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).populate_existing().first()
    if not fy:
        raise ValueError("Exercice introuvable.")
    icne = compute_loan_schedule(loan, fy.end_date)["icne_estimated"]
    if icne < 0.01:
        raise ValueError(f"Aucun intérêt couru au {fy.end_date:%d/%m/%Y} sur cet emprunt.")
    existing = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fy.id,
            JournalEntry.source == "EMPRUNT",
            JournalEntry.piece_ref == f"ICNE-EMP-{loan.id}",
        )
        .first()
    )
    if existing:
        raise ValueError(f"Les intérêts courus de {fy.label} sont déjà passés (écriture {existing.ecriture_num}).")
    acc_interest = loan.account_interest or "661100"
    acc_icne = getattr(loan, "account_icne", None) or "168840"
    j_code = getattr(loan, "icne_journal_code", None) or "OD"
    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code=j_code,
            ecriture_date=fy.end_date,
            piece_ref=f"ICNE-EMP-{loan.id}",
            piece_date=fy.end_date,
            label=f"Intérêts Courus Non Échus (ICNE) — {loan.name}",
            validate_immediately=False,
            source="EMPRUNT",
            lines=[
                {"account_num": acc_interest, "line_label": f"ICNE {loan.name}", "debit": icne, "credit": 0.0},
                {"account_num": acc_icne, "line_label": f"Intérêts courus sur emprunt {loan.name}", "debit": 0.0, "credit": icne},
            ],
        ),
        commit=False,
    )
    db.commit()
    return {
        "ecriture_num": entry.ecriture_num,
        "icne": icne,
        "account_interest": acc_interest,
        "account_icne": acc_icne,
        "journal_code": j_code,
    }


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
    take_write_lock(db, company_id)  # avant de chercher une écriture existante : un double clic en passerait deux
    loan = db.query(Loan).filter(Loan.id == loan_id, Loan.company_id == company_id).populate_existing().first()
    if not loan:
        raise ValueError("Emprunt introuvable.")
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).populate_existing().first()
    if not fy:
        raise ValueError("Exercice introuvable.")
    sched = compute_loan_schedule(loan)
    row = next((r for r in sched["schedule"] if r["installment"] == installment_num), None)
    if not row:
        raise ValueError("Échéance introuvable.")
    piece_ref = f"EMP-{loan.id}-E{installment_num:02d}"
    _refuse_booked_installment(db, company_id, piece_ref, installment_num)
    if row.get("due_date"):
        try:
            dt = date.fromisoformat(str(row["due_date"])[:10])
        except Exception:
            yr, mo = [int(x) for x in row["month"].split("-")]
            dt = date(yr, mo, min(28, loan.start_date.day))
    else:
        yr, mo = [int(x) for x in row["month"].split("-")]
        dt = date(yr, mo, min(28, loan.start_date.day))
    acc_loan = loan.account_loan or "164000"
    acc_interest = loan.account_interest or "661100"
    acc_insurance = loan.account_insurance or "616000"
    acc_bank = getattr(loan, "account_bank", None) or "512000"
    j_code = getattr(loan, "journal_code", None) or "BQ"
    lines = [
        {"account_num": acc_loan, "line_label": f"Amortissement capital #{installment_num} — {loan.name}", "debit": row["principal_part"], "credit": 0.0},
    ]
    if row["interest_part"] > 0:
        lines.append({"account_num": acc_interest, "line_label": f"Intérêts emprunt #{installment_num} — {loan.name}", "debit": row["interest_part"], "credit": 0.0})
    if row["insurance_part"] > 0:
        lines.append({"account_num": acc_insurance, "line_label": f"Assurance emprunt #{installment_num} — {loan.name}", "debit": row["insurance_part"], "credit": 0.0})
    lines.append({"account_num": acc_bank, "line_label": f"Prélèvement échéance #{installment_num} — {loan.lender}", "debit": 0.0, "credit": row["total_payment"]})

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code=j_code,
            ecriture_date=dt,
            piece_ref=piece_ref,
            piece_date=dt,
            label=f"Échéance #{installment_num} ({row['month']}) — {loan.name}",
            validate_immediately=False,
            source="EMPRUNT",
            lines=lines,
        ),
        commit=False,
    )
    db.commit()
    return {
        "ecriture_num": entry.ecriture_num,
        "installment": installment_num,
        "total_payment": row["total_payment"],
        "journal_code": j_code,
        "account_bank": acc_bank,
    }


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def compute_leasing_schedule_summary(contract: LeasingContract, fy: FiscalYear) -> dict:
    """Calcule les loyers de l'exercice et la ventilation réglementaire des engagements restants (< 1 an, 1-5 ans, > 5 ans)."""
    tva_rate = float(getattr(contract, "tva_rate", 20.0) if getattr(contract, "tva_rate", None) is not None else 20.0)
    acc_num = contract.account_num or ("612500" if (contract.contract_type or "MOBILIER") == "IMMOBILIER" else "612200")
    acc_tva = getattr(contract, "account_tva", None) or "445660"
    acc_cp = getattr(contract, "account_counterparty", None) or "401000"
    acc_dep = getattr(contract, "account_deposit", None) or "275000"
    acc_opt = getattr(contract, "account_option_asset", None) or "218200"
    j_code = getattr(contract, "journal_code", None) or "AC"

    fy_start_ym = fy.start_date.year * 12 + (fy.start_date.month - 1)
    fy_end_ym = fy.end_date.year * 12 + (fy.end_date.month - 1)
    option_val = round(float(contract.residual_purchase_option or 0.0), 2) if contract.is_active else 0.0

    raw_custom = getattr(contract, "custom_schedule_json", None) or ""
    schedule: list[dict] = []
    schedule_source = "CALCULATED"
    if raw_custom.strip():
        try:
            loaded = json.loads(raw_custom)
            if isinstance(loaded, list) and len(loaded) > 0:
                yr0, mo0 = contract.start_date.year, contract.start_date.month
                for idx, item in enumerate(loaded):
                    due_date = item.get("due_date") or None
                    month_str = item.get("month") or (str(due_date)[:7] if due_date else None)
                    if not month_str:
                        yy, mm = _add_months(yr0, mo0, idx)
                        month_str = f"{yy:04d}-{mm:02d}"
                        due_date = due_date or f"{yy:04d}-{mm:02d}-{min(28, contract.start_date.day):02d}"
                    ht = round(float(item.get("rent_ht", 0.0) or 0.0), 2)
                    tva_amt = item.get("tva_amount")
                    if tva_amt is None:
                        tva_amt = round(ht * (tva_rate / 100.0), 2)
                    else:
                        tva_amt = round(float(tva_amt), 2)
                    ttc_amt = item.get("rent_ttc")
                    if ttc_amt is None:
                        ttc_amt = round(ht + tva_amt, 2)
                    else:
                        ttc_amt = round(float(ttc_amt), 2)
                    schedule.append({
                        "installment": int(item.get("installment") or (idx + 1)),
                        "due_date": due_date,
                        "month": month_str,
                        "rent_ht": ht,
                        "tva_amount": tva_amt,
                        "rent_ttc": ttc_amt,
                        "remaining_months": 0,
                        "remaining_rents_ht": 0.0,
                    })
                n_custom = len(schedule)
                for idx, r in enumerate(schedule):
                    r["remaining_months"] = max(0, n_custom - (idx + 1))
                    r["remaining_rents_ht"] = round(sum(x["rent_ht"] for x in schedule[idx + 1 :]), 2)
                schedule_source = "IMPORTED"
        except Exception:
            schedule = []

    if schedule_source == "IMPORTED" and schedule:
        n_months = len(schedule)
        sorted_rents = sorted(r["rent_ht"] for r in schedule)
        monthly = round(float(contract.monthly_rent_ht or sorted_rents[len(sorted_rents) // 2]), 2)
        rent_fy = round(sum(r["rent_ht"] for r in schedule if fy_start_ym <= _parse_ym(r["month"]) <= fy_end_ym), 2)
        rents_paid_cumul = round(sum(r["rent_ht"] for r in schedule if _parse_ym(r["month"]) <= fy_end_ym), 2)

        future = [r for r in schedule if _parse_ym(r["month"]) > fy_end_ym]
        rem_months = len(future)
        rem_lt_1y = round(sum(r["rent_ht"] for r in future if 1 <= (_parse_ym(r["month"]) - fy_end_ym) <= 12), 2)
        rem_1_to_5y = round(sum(r["rent_ht"] for r in future if 13 <= (_parse_ym(r["month"]) - fy_end_ym) <= 60), 2)
        rem_gt_5y = round(sum(r["rent_ht"] for r in future if (_parse_ym(r["month"]) - fy_end_ym) > 60), 2)
        total_rem_rents = round(rem_lt_1y + rem_1_to_5y + rem_gt_5y, 2)
        end_month = schedule[-1]["month"]
        years_total = max(1.0, n_months / 12.0)
        theo_annual_dep = round(float(contract.asset_original_value or 0.0) / years_total, 2)
    else:
        n_months = max(1, int(contract.duration_months or 48))
        monthly = round(float(contract.monthly_rent_ht or 0.0), 2)
        start_ym = contract.start_date.year * 12 + (contract.start_date.month - 1)
        end_ym = start_ym + n_months - 1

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

        ey, em = _add_months(contract.start_date.year, contract.start_date.month, n_months - 1)
        end_month = f"{ey}-{em:02d}"
        years_total = max(1.0, n_months / 12.0)
        theo_annual_dep = round(float(contract.asset_original_value or 0.0) / years_total, 2)

        yr, mo = contract.start_date.year, contract.start_date.month
        for i in range(1, n_months + 1):
            tva_amt = round(monthly * (tva_rate / 100.0), 2)
            ttc_amt = round(monthly + tva_amt, 2)
            rem_m = max(0, n_months - i)
            schedule.append({
                "installment": i,
                "due_date": f"{yr:04d}-{mo:02d}-{min(28, contract.start_date.day):02d}",
                "month": f"{yr}-{mo:02d}",
                "rent_ht": monthly,
                "tva_amount": tva_amt,
                "rent_ttc": ttc_amt,
                "remaining_months": rem_m,
                "remaining_rents_ht": round(rem_m * monthly, 2),
            })
            mo += 1
            if mo > 12:
                mo = 1
                yr += 1

    return {
        "id": contract.id,
        "name": contract.name,
        "lessor": contract.lessor,
        "contract_type": contract.contract_type or "MOBILIER",
        "account_num": acc_num,
        "account_tva": acc_tva,
        "account_counterparty": acc_cp,
        "account_deposit": acc_dep,
        "account_option_asset": acc_opt,
        "tva_rate": tva_rate,
        "journal_code": j_code,
        "asset_original_value": round(float(contract.asset_original_value or 0.0), 2),
        "start_date": str(contract.start_date),
        "end_month": end_month,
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
        "schedule_source": schedule_source,
        "schedule": schedule,
    }


def book_leasing_rent(
    db: Session,
    company_id: int,
    contract_id: int,
    fiscal_year_id: int,
    installment_num: int,
) -> dict:
    take_write_lock(db, company_id)  # avant de chercher une écriture existante : un double clic en passerait deux
    contract = (
        db.query(LeasingContract)
        .filter(LeasingContract.id == contract_id, LeasingContract.company_id == company_id)
        .populate_existing()
        .first()
    )
    if not contract:
        raise ValueError("Contrat de crédit-bail introuvable.")
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .populate_existing()
        .first()
    )
    if not fy:
        raise ValueError("Exercice introuvable.")

    sched_summary = compute_leasing_schedule_summary(contract, fy)
    row = next((r for r in sched_summary["schedule"] if r["installment"] == installment_num), None)
    if not row:
        raise ValueError("Échéance de crédit-bail introuvable.")
    piece_ref = f"CB-{contract.id}-E{installment_num:02d}"
    _refuse_booked_installment(db, company_id, piece_ref, installment_num)

    if row.get("due_date"):
        try:
            dt = date.fromisoformat(str(row["due_date"])[:10])
        except Exception:
            yr, mo = [int(x) for x in row["month"].split("-")]
            dt = date(yr, mo, min(28, contract.start_date.day))
    else:
        yr, mo = [int(x) for x in row["month"].split("-")]
        dt = date(yr, mo, min(28, contract.start_date.day))
    acc_num = sched_summary["account_num"]
    acc_tva = sched_summary["account_tva"]
    acc_cp = sched_summary["account_counterparty"]
    j_code = sched_summary["journal_code"]
    tva_rate = sched_summary["tva_rate"]

    lines = [
        {
            "account_num": acc_num,
            "line_label": f"Loyer crédit-bail #{installment_num} ({row['month']}) — {contract.name}",
            "debit": row["rent_ht"],
            "credit": 0.0,
            "tva_rate": tva_rate,
        }
    ]
    if row["tva_amount"] > 0:
        lines.append(
            {
                "account_num": acc_tva,
                "line_label": f"TVA s/ loyer CB #{installment_num} ({tva_rate}%)",
                "debit": row["tva_amount"],
                "credit": 0.0,
                "tva_rate": tva_rate,
            }
        )
    lines.append(
        {
            "account_num": acc_cp,
            "line_label": f"Échéance CB #{installment_num} — {contract.lessor}",
            "debit": 0.0,
            "credit": row["rent_ttc"],
        }
    )

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code=j_code,
            ecriture_date=dt,
            piece_ref=piece_ref,
            piece_date=dt,
            label=f"Loyer crédit-bail #{installment_num} ({row['month']}) — {contract.name}",
            validate_immediately=False,
            source="CREDIT_BAIL",
            lines=lines,
        ),
        commit=False,
    )
    db.commit()
    return {
        "ecriture_num": entry.ecriture_num,
        "installment": installment_num,
        "rent_ht": row["rent_ht"],
        "tva_amount": row["tva_amount"],
        "rent_ttc": row["rent_ttc"],
        "journal_code": j_code,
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
    configured_cb_accounts = {x["account_num"] for x in items}

    balance = compute_trial_balance(db, company_id, fiscal_year_id) if fy else []
    bal_map_debit = {
        r["account_num"]: round(float(r["debit"]) - float(r["credit"]), 2) for r in balance
    }
    bal_612_rows = [
        r for r in balance if r["account_num"].startswith("612") or r["account_num"] in configured_cb_accounts
    ]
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

    # Détection des loyers réellement comptabilisés sur l'exercice (CB-<contract_id>-E<num>)
    booked_cb_map: dict[tuple[int, int], str] = {}
    if fy:
        cb_entries = (
            db.query(JournalEntry)
            .filter(
                JournalEntry.company_id == company_id,
                JournalEntry.fiscal_year_id == fy.id,
                JournalEntry.piece_ref.like("CB-%"),
            )
            .order_by(JournalEntry.id.asc())
            .all()
        )
        for je in cb_entries:
            m = re.match(r"^CB-(\d+)-E(\d+)$", (je.piece_ref or "").strip())
            if m:
                booked_cb_map[(int(m.group(1)), int(m.group(2)))] = je.ecriture_num

    for item in items:
        for row in item.get("schedule", []):
            ecriture_num = booked_cb_map.get((item["id"], int(row["installment"])))
            row["booked"] = bool(ecriture_num)
            row["booked_ecriture_num"] = ecriture_num
        acc_cb = item["account_num"] or "612200"
        same_cb = [x for x in items if (x["account_num"] or "612200") == acc_cb]
        solde_compte = bal_map_debit.get(acc_cb, 0.0)
        loyers_sur_compte = round(sum(float(x["rent_fy"]) for x in same_cb), 2)
        item["solde_comptable_compte"] = solde_compte
        item["shared_account_contracts_count"] = len(same_cb)
        item["loyers_total_sur_compte"] = loyers_sur_compte
        item["ecart_compte"] = round(float(item["rent_fy"]) - solde_compte, 2)
        item["booked_rents_count"] = sum(1 for row in item.get("schedule", []) if row.get("booked"))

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
