"""
Module Complet des Immobilisations & Amortissements :
- Helpers PCG : dérivation 28x strictement à 6 chiffres & détection des comptes non amortissables (211/207/23/26/27)
- Amortissement Linéaire (PCG art. 214-13 : prorata exact + années+1 si acquis en cours d'année),
  Dégressif fiscal (CGI art. 39 A : 1,25 / 1,75 / 2,25, prorata en mois entiers année 1, éligibilité >= 3 ans)
  et Dérogatoire (145000 / 687250 / 787250 strictement soldé à 0,00 € en fin de plan)
- Cessions & Mises au rebut conformes PCG 2025 (462000 / 657000 / 757000 + dotation complémentaire + reprise 145)
  + qualification PV/MV Court Terme vs Long Terme (2059-A, CGI art. 39 duodecies IS vs IR/BIC)
- État des dotations, Inventaire, Plan pluriannuel, Tableau des cessions
- État de rapprochement Immobilisations <-> Comptabilité Générale (20x/21x, 28x, 681x, 145000)
"""
import calendar
import csv
import io
import re
from datetime import date, datetime
from typing import List, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..models import Account, Company, FixedAsset, FiscalYear, JournalEntry
from ..schemas import JournalEntryCreate
from .accounting import compute_trial_balance, create_journal_entry
from .imports_mass import decode_fec_bytes
from .paf import append_audit_block

NON_DEPRECIABLE_PREFIXES = ("211", "207", "23", "26", "27")


def is_non_depreciable_account(asset_account: str, method: str = "LINEAIRE") -> bool:
    acc = (asset_account or "").strip()
    if (method or "").upper() == "NON_AMORTISSABLE":
        return True
    return acc.startswith(NON_DEPRECIABLE_PREFIXES)


def derive_depreciation_account(asset_account: str, method: str = "LINEAIRE") -> str:
    """Dérive le compte PCG 28x à 6 chiffres (ex. 218300 -> 281830, 205000 -> 280500)."""
    acc = re.sub(r"\s+", "", (asset_account or "").strip())
    if not acc or not acc.startswith("2") or is_non_depreciable_account(acc, method):
        return ""
    if len(acc) < 2:
        return "281830"
    cand = f"28{acc[1:]}"
    if len(cand) > 6 and cand.endswith("0"):
        cand = cand[:-1]
    elif len(cand) > 6:
        cand = cand[:6]
    return cand


def _days_in_year(year: int) -> int:
    return 366 if calendar.isleap(year) else 365


def _degressive_coeff(years: int) -> float:
    if years <= 4:
        return 1.25
    if years <= 6:
        return 1.75
    return 2.25


def _ensure_asset_account(db: Session, company_id: int, number: str, label: str, category: str = "IMMO") -> None:
    if not number:
        return
    if not db.query(Account).filter(Account.company_id == company_id, Account.number == number).first():
        cls = int(number[0]) if number[0].isdigit() else 2
        db.add(Account(company_id=company_id, number=number, label=label, account_class=cls, category=category))
        db.flush()


def build_asset_multiyear_plan(asset: FixedAsset) -> List[dict]:
    """Construit le plan d'amortissement pluriannuel conforme PCG 2025 & CGI art. 39 A."""
    if is_non_depreciable_account(asset.asset_account, asset.method):
        return []
    base = round(max(0.0, float(asset.acquisition_value or 0.0) - float(asset.residual_value or 0.0)), 2)
    if base <= 0:
        return []

    years = max(1, int(asset.useful_life_years or 1))
    method = (asset.method or "LINEAIRE").upper()
    # CGI art. 39 A : dégressif éligible uniquement pour durée >= 3 ans
    effective_method = "LINEAIRE" if (method in ("DEGRESSIF", "DEROGATOIRE") and years < 3) else method

    linear_rate = 1.0 / years
    deg_rate = linear_rate * _degressive_coeff(years)
    start_year = asset.acquisition_date.year
    is_full_first_year = (asset.acquisition_date == date(start_year, 1, 1))
    eco_span = years if is_full_first_year else years + 1

    # Step 1: Economic linear schedule
    eco_dots: List[float] = []
    cumul_lin = 0.0
    for i in range(eco_span):
        yr = start_year + i
        if i == 0:
            if is_full_first_year:
                d = round(min(base, base * linear_rate), 2)
            else:
                days_y1 = (date(yr, 12, 31) - asset.acquisition_date).days + 1
                d = round(min(base, base * linear_rate * (days_y1 / float(_days_in_year(yr)))), 2)
        elif i == eco_span - 1:
            d = round(max(0.0, base - cumul_lin), 2)
        else:
            d = round(min(max(0.0, base - cumul_lin), base * linear_rate), 2)
        eco_dots.append(d)
        cumul_lin = round(cumul_lin + d, 2)

    # Step 2: Fiscal degressive schedule (always exactly `years` calendar years)
    fisc_dots: List[float] = []
    if effective_method in ("DEGRESSIF", "DEROGATOIRE"):
        vnc_fisc = base
        cumul_f = 0.0
        for i in range(eco_span):
            if i >= years:
                fisc_dots.append(0.0)
                continue
            remaining_years = years - i
            lin_rem = 1.0 / remaining_years
            applied_rate = max(deg_rate, lin_rem)
            if i == 0:
                months_y1 = 12 - asset.acquisition_date.month + 1
                d_f = round(min(vnc_fisc, vnc_fisc * applied_rate * (months_y1 / 12.0)), 2)
            elif i == years - 1:
                d_f = round(max(0.0, base - cumul_f), 2)
            else:
                d_f = round(min(vnc_fisc, vnc_fisc * applied_rate), 2)
            fisc_dots.append(d_f)
            cumul_f = round(cumul_f + d_f, 2)
            vnc_fisc = round(max(0.0, base - cumul_f), 2)
    else:
        fisc_dots = list(eco_dots)

    # Step 3: Assemble final plan
    plan: List[dict] = []
    cumul_eco = 0.0
    cumul_derog = 0.0
    for i in range(eco_span):
        yr = start_year + i
        if effective_method == "DEGRESSIF":
            dot_eco = fisc_dots[i]
            dot_fisc = fisc_dots[i]
            dot_derog = 0.0
            rep_derog = 0.0
        elif effective_method == "DEROGATOIRE":
            dot_eco = eco_dots[i]
            dot_fisc = fisc_dots[i]
            diff = round(dot_fisc - dot_eco, 2)
            dot_derog = diff if diff > 0 else 0.0
            rep_derog = -diff if diff < 0 else 0.0
        else:
            dot_eco = eco_dots[i]
            dot_fisc = eco_dots[i]
            dot_derog = 0.0
            rep_derog = 0.0

        cumul_eco = round(cumul_eco + dot_eco, 2)
        cumul_derog = round(cumul_derog + dot_derog - rep_derog, 2)
        # Guard against ±0.01 floating artifact on final year
        if effective_method == "DEROGATOIRE" and i == eco_span - 1 and abs(cumul_derog) <= 0.02:
            if cumul_derog > 0:
                rep_derog = round(rep_derog + cumul_derog, 2)
            elif cumul_derog < 0:
                dot_derog = round(dot_derog - cumul_derog, 2)
            cumul_derog = 0.0

        plan.append({
            "year": yr,
            "dotation_economique": dot_eco,
            "dotation_fiscale": dot_fisc,
            "dotation_derogatoire": dot_derog,
            "reprise_derogatoire": rep_derog,
            "cumul_derogatoire": cumul_derog,
            "cumul_economique": cumul_eco,
            "vnc_fin": round(max(float(asset.residual_value or 0.0), float(asset.acquisition_value) - cumul_eco), 2),
        })
    return plan


def compute_asset_year_values(asset: FixedAsset, fy_start: date, fy_end: date, as_of_date: Optional[date] = None) -> dict:
    """Calcule les dotations, cumuls et VNC exacts d'une immobilisation sur un exercice donné, incluant cession en cours d'exercice."""
    acq_val = round(float(asset.acquisition_value or 0.0), 2)
    res_val = round(float(asset.residual_value or 0.0), 2)

    if asset.acquisition_date > fy_end:
        return {
            "exists_in_fy": False,
            "disposed_before_fy": False,
            "disposed_in_fy": False,
            "dotation_economique": 0.0,
            "dotation_fiscale": 0.0,
            "dotation_derogatoire": 0.0,
            "reprise_derogatoire": 0.0,
            "cumul_economique": 0.0,
            "cumul_derogatoire": 0.0,
            "vnc": 0.0,
            "plan": build_asset_multiyear_plan(asset),
        }

    if asset.disposal_date and asset.disposal_date < fy_start:
        plan = build_asset_multiyear_plan(asset)
        return {
            "exists_in_fy": False,
            "disposed_before_fy": True,
            "disposed_in_fy": False,
            "dotation_economique": 0.0,
            "dotation_fiscale": 0.0,
            "dotation_derogatoire": 0.0,
            "reprise_derogatoire": 0.0,
            "cumul_economique": 0.0,
            "cumul_derogatoire": 0.0,
            "vnc": 0.0,
            "plan": plan,
        }

    plan = build_asset_multiyear_plan(asset)
    if not plan:
        return {
            "exists_in_fy": True,
            "disposed_before_fy": False,
            "disposed_in_fy": bool(asset.disposal_date and fy_start <= asset.disposal_date <= fy_end),
            "dotation_economique": 0.0,
            "dotation_fiscale": 0.0,
            "dotation_derogatoire": 0.0,
            "reprise_derogatoire": 0.0,
            "cumul_economique": 0.0,
            "cumul_derogatoire": 0.0,
            "vnc": acq_val,
            "plan": [],
        }

    yr = fy_end.year
    prior_rows = [p for p in plan if p["year"] < yr]
    yr_row = next((p for p in plan if p["year"] == yr), None)

    cumul_eco_prev = prior_rows[-1]["cumul_economique"] if prior_rows else 0.0
    cumul_derog_prev = prior_rows[-1]["cumul_derogatoire"] if prior_rows else 0.0

    # Check if disposed or explicitly cut at `as_of_date` inside this year
    effective_stop = None
    disposed_in_fy = False
    if as_of_date is not None and as_of_date < fy_end:
        effective_stop = as_of_date
    elif asset.disposal_date and fy_start <= asset.disposal_date <= fy_end:
        effective_stop = asset.disposal_date
        disposed_in_fy = True

    if yr_row is None:
        # Fully depreciated in prior years
        return {
            "exists_in_fy": True,
            "disposed_before_fy": False,
            "disposed_in_fy": disposed_in_fy,
            "dotation_economique": 0.0,
            "dotation_fiscale": 0.0,
            "dotation_derogatoire": 0.0,
            "reprise_derogatoire": 0.0,
            "cumul_economique": cumul_eco_prev,
            "cumul_derogatoire": cumul_derog_prev,
            "vnc": round(max(res_val, acq_val - cumul_eco_prev), 2),
            "plan": plan,
        }

    if effective_stop is not None and effective_stop < date(yr, 12, 31):
        # Prorata temporis complementary dotation from max(Jan 1, acq_date) to effective_stop
        active_start = max(date(yr, 1, 1), asset.acquisition_date)
        full_end = date(yr, 12, 31)
        if effective_stop < active_start:
            ratio = 0.0
        else:
            total_active_days = (full_end - active_start).days + 1
            held_days = (effective_stop - active_start).days + 1
            ratio = min(1.0, held_days / float(max(1, total_active_days)))
        dot_eco = round(yr_row["dotation_economique"] * ratio, 2)
        dot_fisc = round(yr_row["dotation_fiscale"] * ratio, 2)
        dot_derog = round(yr_row["dotation_derogatoire"] * ratio, 2)
        rep_derog = round(yr_row["reprise_derogatoire"] * ratio, 2)
        cumul_eco = round(min(max(0.0, acq_val - res_val), cumul_eco_prev + dot_eco), 2)
        cumul_derog = round(cumul_derog_prev + dot_derog - rep_derog, 2)
    else:
        dot_eco = yr_row["dotation_economique"]
        dot_fisc = yr_row["dotation_fiscale"]
        dot_derog = yr_row["dotation_derogatoire"]
        rep_derog = yr_row["reprise_derogatoire"]
        cumul_eco = yr_row["cumul_economique"]
        cumul_derog = yr_row["cumul_derogatoire"]

    vnc = round(max(res_val, acq_val - cumul_eco), 2)
    return {
        "exists_in_fy": True,
        "disposed_before_fy": False,
        "disposed_in_fy": disposed_in_fy,
        "dotation_economique": dot_eco,
        "dotation_fiscale": dot_fisc,
        "dotation_derogatoire": dot_derog,
        "reprise_derogatoire": rep_derog,
        "cumul_economique": cumul_eco,
        "cumul_derogatoire": cumul_derog,
        "vnc": vnc,
        "plan": plan,
    }


def _qualify_2059a(tax_system: str, held_days: int, pv_mv: float, cumul_amort: float) -> dict:
    """Qualification fiscale CGI art. 39 duodecies (tableau 2059-A) : IS vs IR/BIC."""
    if (tax_system or "IS").upper() == "IS":
        return {
            "qualification_2059a": "COURT_TERME",
            "pv_court_terme": round(pv_mv, 2),
            "pv_long_terme": 0.0,
        }
    if held_days < 730 or pv_mv <= 0:
        return {
            "qualification_2059a": "COURT_TERME",
            "pv_court_terme": round(pv_mv, 2),
            "pv_long_terme": 0.0,
        }
    ct = round(min(pv_mv, max(0.0, cumul_amort)), 2)
    lt = round(max(0.0, pv_mv - ct), 2)
    if ct > 0 and lt > 0:
        qual = "MIXTE_CT_LT"
    elif lt > 0:
        qual = "LONG_TERME"
    else:
        qual = "COURT_TERME"
    return {
        "qualification_2059a": qual,
        "pv_court_terme": ct,
        "pv_long_terme": lt,
    }


def get_assets_full_overview(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    company = db.query(Company).filter(Company.id == company_id).first()
    tax_system = company.tax_system if company else "IS"

    assets = db.query(FixedAsset).filter(FixedAsset.company_id == company_id).order_by(FixedAsset.asset_account.asc(), FixedAsset.id.asc()).all()
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    bal_map = {r["account_num"]: r for r in balance}

    existing_amort_entry = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            (JournalEntry.source == "AMORTISSEMENT") | (JournalEntry.piece_ref == f"AMORT-{fy.millesime}"),
        )
        .first()
    )

    dotations_rows = []
    disposals_rows = []
    inventory_rows = []

    immo_brut_by_acc: dict[str, float] = {}
    immo_amort_by_acc: dict[str, float] = {}
    immo_dot_by_acc: dict[str, float] = {}
    total_derog_145 = 0.0
    has_derog = False

    for a in assets:
        vals = compute_asset_year_values(a, fy.start_date, fy.end_date)
        if not vals["exists_in_fy"]:
            # Still show previously disposed assets in disposals history if disposed before this FY
            if vals["disposed_before_fy"] and a.disposal_date:
                d_vals = compute_asset_year_values(a, date(a.disposal_date.year, 1, 1), date(a.disposal_date.year, 12, 31), as_of_date=a.disposal_date)
                pv_mv = round(float(a.disposal_price or 0.0) - d_vals["vnc"], 2)
                q = _qualify_2059a(tax_system, (a.disposal_date - a.acquisition_date).days, pv_mv, d_vals["cumul_economique"])
                disposals_rows.append({
                    "id": a.id,
                    "name": a.name,
                    "asset_account": a.asset_account,
                    "acquisition_date": str(a.acquisition_date),
                    "disposal_date": str(a.disposal_date),
                    "disposal_type": a.disposal_type or "CESSION",
                    "acquisition_value": a.acquisition_value,
                    "cumul_amortissements": d_vals["cumul_economique"],
                    "vnc_cession": d_vals["vnc"],
                    "disposal_price": a.disposal_price or 0.0,
                    "plus_moins_value": pv_mv,
                    **q,
                })
            continue

        dep_acc = a.depreciation_account or derive_depreciation_account(a.asset_account, a.method)
        dot_eco = vals["dotation_economique"]
        dot_derog = vals["dotation_derogatoire"]
        rep_derog = vals["reprise_derogatoire"]
        cumul_eco = vals["cumul_economique"]
        cumul_derog = vals["cumul_derogatoire"]
        vnc = vals["vnc"]
        if (a.method or "").upper() == "DEROGATOIRE":
            has_derog = True

        inventory_rows.append({
            "id": a.id,
            "name": a.name,
            "serial_number": a.serial_number or f"IMM-{a.id:04d}",
            "location": a.location or "Siège social",
            "asset_account": a.asset_account,
            "depreciation_account": dep_acc,
            "expense_account": a.expense_account,
            "acquisition_date": str(a.acquisition_date),
            "acquisition_value": a.acquisition_value,
            "residual_value": float(a.residual_value or 0.0),
            "useful_life_years": a.useful_life_years,
            "method": a.method,
            "is_active": a.is_active and not vals["disposed_in_fy"],
            "disposal_date": str(a.disposal_date) if a.disposal_date else None,
            "disposal_price": a.disposal_price,
            "disposal_type": a.disposal_type,
            "dotation_exercice": dot_eco,
            "dotation_derogatoire": dot_derog,
            "reprise_derogatoire": rep_derog,
            "cumul_derogatoire": cumul_derog,
            "cumul_amortissements": cumul_eco,
            "vnc": vnc,
            "plan": vals["plan"],
        })

        if vals["disposed_in_fy"] and a.disposal_date:
            pv_mv = round(float(a.disposal_price or 0.0) - vnc, 2)
            q = _qualify_2059a(tax_system, (a.disposal_date - a.acquisition_date).days, pv_mv, cumul_eco)
            disposals_rows.append({
                "id": a.id,
                "name": a.name,
                "asset_account": a.asset_account,
                "acquisition_date": str(a.acquisition_date),
                "disposal_date": str(a.disposal_date),
                "disposal_type": a.disposal_type or "CESSION",
                "acquisition_value": a.acquisition_value,
                "cumul_amortissements": cumul_eco,
                "vnc_cession": vnc,
                "disposal_price": a.disposal_price or 0.0,
                "plus_moins_value": pv_mv,
                **q,
            })
            # Dotation complémentaire de l'exercice figure bien en 681x
            if dot_eco > 0:
                immo_dot_by_acc[a.expense_account] = immo_dot_by_acc.get(a.expense_account, 0.0) + dot_eco
        else:
            dotations_rows.append({
                "id": a.id,
                "name": a.name,
                "asset_account": a.asset_account,
                "depreciation_account": dep_acc,
                "method": a.method,
                "acquisition_value": a.acquisition_value,
                "dotation_economique": dot_eco,
                "dotation_derogatoire": dot_derog,
                "reprise_derogatoire": rep_derog,
                "cumul_derogatoire": cumul_derog,
                "cumul_fin": cumul_eco,
                "vnc_fin": vnc,
            })
            immo_brut_by_acc[a.asset_account] = immo_brut_by_acc.get(a.asset_account, 0.0) + a.acquisition_value
            if dep_acc and cumul_eco > 0:
                immo_amort_by_acc[dep_acc] = immo_amort_by_acc.get(dep_acc, 0.0) + cumul_eco
            if dot_eco > 0:
                immo_dot_by_acc[a.expense_account] = immo_dot_by_acc.get(a.expense_account, 0.0) + dot_eco
            total_derog_145 = round(total_derog_145 + cumul_derog, 2)

    # État de rapprochement Immobilisations <-> Comptabilité Générale
    reconciliation_rows = []
    all_asset_accs = sorted(set(list(immo_brut_by_acc.keys()) + [k for k in bal_map if k.startswith(("20", "21"))]))
    for acc in all_asset_accs:
        val_immo = round(immo_brut_by_acc.get(acc, 0.0), 2)
        val_compta = round(bal_map[acc]["solde_debiteur"] - bal_map[acc]["solde_crediteur"], 2) if acc in bal_map else 0.0
        reconciliation_rows.append({
            "type": "BRUT (Classe 20/21)",
            "account_num": acc,
            "montant_fichier_immo": val_immo,
            "montant_comptabilite": val_compta,
            "ecart": round(val_immo - val_compta, 2),
            "status": "OK" if abs(val_immo - val_compta) < 0.05 else "ECART",
        })

    all_amort_accs = sorted(set(list(immo_amort_by_acc.keys()) + [k for k in bal_map if k.startswith("28")]))
    for acc in all_amort_accs:
        val_immo = round(immo_amort_by_acc.get(acc, 0.0), 2)
        val_compta = round(bal_map[acc]["solde_crediteur"] - bal_map[acc]["solde_debiteur"], 2) if acc in bal_map else 0.0
        reconciliation_rows.append({
            "type": "AMORTISSEMENTS (Classe 28)",
            "account_num": acc,
            "montant_fichier_immo": val_immo,
            "montant_comptabilite": val_compta,
            "ecart": round(val_immo - val_compta, 2),
            "status": "OK" if abs(val_immo - val_compta) < 0.05 else "ECART",
        })

    all_dot_accs = sorted(set(list(immo_dot_by_acc.keys()) + [k for k in bal_map if k.startswith("681")]))
    for acc in all_dot_accs:
        val_immo = round(immo_dot_by_acc.get(acc, 0.0), 2)
        val_compta = round(bal_map[acc]["solde_debiteur"] - bal_map[acc]["solde_crediteur"], 2) if acc in bal_map else 0.0
        reconciliation_rows.append({
            "type": "DOTATIONS (Classe 681)",
            "account_num": acc,
            "montant_fichier_immo": val_immo,
            "montant_comptabilite": val_compta,
            "ecart": round(val_immo - val_compta, 2),
            "status": "OK" if abs(val_immo - val_compta) < 0.05 else "ECART",
        })

    derog_compta_accs = [k for k in bal_map if k.startswith("145")]
    if has_derog or derog_compta_accs:
        val_compta_145 = round(
            sum(bal_map[k]["solde_crediteur"] - bal_map[k]["solde_debiteur"] for k in derog_compta_accs),
            2,
        )
        reconciliation_rows.append({
            "type": "DÉROGATOIRE (Compte 145)",
            "account_num": "145000",
            "montant_fichier_immo": total_derog_145,
            "montant_comptabilite": val_compta_145,
            "ecart": round(total_derog_145 - val_compta_145, 2),
            "status": "OK" if abs(total_derog_145 - val_compta_145) < 0.05 else "ECART",
        })

    return {
        "millesime": fy.millesime,
        "summary": {
            "total_brut": round(sum(r["acquisition_value"] for r in dotations_rows), 2),
            "total_dotation_eco": round(sum(r["dotation_economique"] for r in dotations_rows), 2),
            "total_dotation_derog": round(sum(r["dotation_derogatoire"] for r in dotations_rows), 2),
            "total_reprise_derog": round(sum(r["reprise_derogatoire"] for r in dotations_rows), 2),
            "total_cumul_amort": round(sum(r["cumul_fin"] for r in dotations_rows), 2),
            "total_cumul_derog": total_derog_145,
            "total_vnc": round(sum(r["vnc_fin"] for r in dotations_rows), 2),
            "reconciliation_gaps": sum(1 for r in reconciliation_rows if r["status"] == "ECART"),
            "depreciation_already_booked": existing_amort_entry is not None,
            "depreciation_entry_num": existing_amort_entry.ecriture_num if existing_amort_entry else None,
        },
        "inventory": inventory_rows,
        "dotations": dotations_rows,
        "disposals": disposals_rows,
        "reconciliation": reconciliation_rows,
    }


def dispose_fixed_asset(
    db: Session,
    company_id: int,
    asset_id: int,
    fiscal_year_id: int,
    disposal_date: date,
    disposal_price: float,
    disposal_type: str = "CESSION",
    tva_rate: float = 20.0,
) -> dict:
    asset = db.query(FixedAsset).filter(FixedAsset.id == asset_id, FixedAsset.company_id == company_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Immobilisation introuvable.")
    if not asset.is_active:
        raise HTTPException(status_code=400, detail="Immobilisation déjà sortie.")

    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : sortie d'immobilisation interdite.")
    if disposal_date < fy.start_date or disposal_date > fy.end_date:
        raise HTTPException(
            status_code=400,
            detail=f"La date de sortie ({disposal_date}) est hors de l'exercice {fy.label} ({fy.start_date} → {fy.end_date}).",
        )
    if disposal_date < asset.acquisition_date:
        raise HTTPException(status_code=400, detail="La date de sortie ne peut pas être antérieure à la date d'acquisition.")
    if disposal_price < 0:
        raise HTTPException(status_code=400, detail="Le prix de cession ne peut pas être négatif.")

    dtype = (disposal_type or "CESSION").upper()
    if dtype == "REBUT":
        disposal_price = 0.0
    disposal_price = round(float(disposal_price), 2)
    eff_tva_rate = max(0.0, float(tva_rate or 0.0))

    vals = compute_asset_year_values(asset, fy.start_date, fy.end_date, as_of_date=disposal_date)
    dot_comp = vals["dotation_economique"]
    cumul = vals["cumul_economique"]
    cumul_derog = vals["cumul_derogatoire"]
    acq_val = round(float(asset.acquisition_value), 2)
    vnc = round(max(0.0, acq_val - cumul), 2)

    dep_acc = asset.depreciation_account or derive_depreciation_account(asset.asset_account, asset.method)
    if dep_acc:
        _ensure_asset_account(db, company_id, dep_acc, f"Amortissements {asset.asset_account}", "IMMO")
    _ensure_asset_account(db, company_id, asset.expense_account, f"Dotations {asset.expense_account}", "CHARGES")
    _ensure_asset_account(db, company_id, asset.asset_account, f"Immobilisation {asset.asset_account}", "IMMO")
    _ensure_asset_account(db, company_id, "657000", "VNC des immobilisations incorporelles et corporelles cédées", "CHARGES")

    # Check if annual depreciation was already booked on this FY so we don't double-book dot_comp
    already_amort = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            (JournalEntry.source == "AMORTISSEMENT") | (JournalEntry.piece_ref == f"AMORT-{fy.millesime}"),
        )
        .first()
    )

    lines: List[dict] = []
    # 1. Dotation complémentaire prorata temporis jusqu'à la date de cession
    if dot_comp > 0 and dep_acc and not already_amort:
        lines.append({"account_num": asset.expense_account, "line_label": f"Dotation complémentaire cession {asset.name}", "debit": dot_comp, "credit": 0.0})
        lines.append({"account_num": dep_acc, "line_label": f"Amort. complémentaire cession {asset.name}", "debit": 0.0, "credit": dot_comp})

    # 2. Sortie d'actif PCG 2025 (ANC 2022-06 : 657000 VNC / 757000 Produit cession)
    if cumul > 0 and dep_acc:
        lines.append({"account_num": dep_acc, "line_label": f"Solde amort. {asset.name}", "debit": cumul, "credit": 0.0})
    if vnc > 0:
        lines.append({"account_num": "657000", "line_label": f"VNC immobilisation cédée (ANC 2022-06) {asset.name}", "debit": vnc, "credit": 0.0})
    lines.append({"account_num": asset.asset_account, "line_label": f"Sortie actif {asset.name}", "debit": 0.0, "credit": acq_val})

    # 3. Reprise obligatoire du solde d'amortissements dérogatoires (145000 -> 787250)
    if cumul_derog > 0:
        _ensure_asset_account(db, company_id, "145000", "Amortissements dérogatoires", "PASSIF")
        _ensure_asset_account(db, company_id, "787250", "Reprises sur amortissements dérogatoires", "PRODUITS")
        lines.append({"account_num": "145000", "line_label": f"Reprise amort. dérog. sortie {asset.name}", "debit": cumul_derog, "credit": 0.0})
        lines.append({"account_num": "787250", "line_label": f"Reprise amort. dérog. sortie {asset.name}", "debit": 0.0, "credit": cumul_derog})

    # 4. Produit de cession (462000 créance cession / 757000 produit / 445710 TVA collectée)
    if dtype == "CESSION" and disposal_price > 0:
        _ensure_asset_account(db, company_id, "462000", "Créances sur cessions d'immobilisations", "TIERS")
        _ensure_asset_account(db, company_id, "757000", "Produits des cessions d'immobilisations (ANC 2022-06)", "PRODUITS")
        tva = round(disposal_price * (eff_tva_rate / 100.0), 2)
        ttc = round(disposal_price + tva, 2)
        lines.append({"account_num": "462000", "line_label": f"Créance cession {asset.name}", "debit": ttc, "credit": 0.0})
        lines.append({"account_num": "757000", "line_label": f"Produit cession immo (ANC 2022-06) {asset.name}", "debit": 0.0, "credit": disposal_price, "tva_rate": eff_tva_rate if tva > 0 else None})
        if tva > 0:
            _ensure_asset_account(db, company_id, "445710", "TVA collectée", "TIERS")
            lines.append({"account_num": "445710", "line_label": f"TVA {eff_tva_rate:g}% cession {asset.name}", "debit": 0.0, "credit": tva, "tva_rate": eff_tva_rate})

    asset.is_active = False
    asset.disposal_date = disposal_date
    asset.disposal_price = disposal_price
    asset.disposal_type = dtype

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="OD",
            ecriture_date=disposal_date,
            piece_ref=f"CESS-IMM-{asset.id}",
            piece_date=disposal_date,
            label=f"Sortie / {dtype} {asset.name} (PCG 2025)",
            validate_immediately=True,
            source="CONTINUOUS",
            lines=lines,
        ),
    )

    company = db.query(Company).filter(Company.id == company_id).first()
    pv_mv = round(disposal_price - vnc, 2)
    q = _qualify_2059a(company.tax_system if company else "IS", (disposal_date - asset.acquisition_date).days, pv_mv, cumul)

    append_audit_block(
        db,
        company_id,
        event_type="ASSET_DISPOSAL",
        reference=entry.ecriture_num,
        payload={
            "asset_id": asset.id,
            "name": asset.name,
            "disposal_type": dtype,
            "disposal_date": str(disposal_date),
            "disposal_price": disposal_price,
            "tva_rate": eff_tva_rate,
            "dotation_complementaire": dot_comp if not already_amort else 0.0,
            "cumul_amortissements": cumul,
            "reprise_derogatoire_145": cumul_derog,
            "vnc": vnc,
            "plus_moins_value": pv_mv,
            **q,
        },
    )
    db.commit()
    return {
        "asset_id": asset.id,
        "ecriture_num": entry.ecriture_num,
        "dotation_complementaire": dot_comp if not already_amort else 0.0,
        "reprise_derogatoire": cumul_derog,
        "cumul_amortissements": cumul,
        "vnc": vnc,
        "disposal_price": disposal_price,
        "tva_rate": eff_tva_rate,
        "plus_moins_value": pv_mv,
        **q,
    }


def _parse_asset_date(raw) -> Optional[date]:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y%m%d", "%d/%m/%y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _parse_asset_float(raw, default: float = 0.0) -> float:
    if isinstance(raw, (int, float)):
        return round(float(raw), 2)
    s = re.sub(r"[\s\u00a0€]", "", str(raw or "")).replace(",", ".")
    if not s:
        return default
    try:
        return round(float(s), 2)
    except ValueError:
        return default


def _norm_col(raw: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKD", str(raw or "").strip().lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


def generate_assets_csv_template() -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Libellé", "Compte immo", "Date acquisition", "Valeur origine HT", "Durée (ans)", "Mode", "Valeur résiduelle", "Localisation"])
    writer.writerow(["MacBook Pro M4 Cabinet", "218300", "2025-01-15", "2800.00", "3", "LINEAIRE", "0", "Siège social"])
    writer.writerow(["Véhicule utilitaire Renault", "218200", "2025-03-01", "22500.00", "5", "DEGRESSIF", "0", "Agence"])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def import_assets_from_tabular_file(db: Session, company_id: int, file_bytes: bytes, filename: str) -> dict:
    """Importe un fichier d'immobilisations (.csv ou .xlsx) dans FixedAsset en évitant les doublons exacts."""
    low = (filename or "").lower()
    rows: List[List[str]] = []

    if low.endswith((".xlsx", ".xlsm")):
        try:
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
            ws = wb.active
            for r in ws.iter_rows(values_only=True):
                if any(v is not None and str(v).strip() for v in r):
                    rows.append(["" if v is None else (v.strftime("%Y-%m-%d") if isinstance(v, (date, datetime)) else str(v).strip()) for v in r])
            wb.close()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Impossible de lire le fichier Excel : {exc}")
    else:
        text = decode_fec_bytes(file_bytes)
        non_empty = [ln for ln in text.splitlines() if ln.strip()]
        if not non_empty:
            raise HTTPException(status_code=400, detail="Fichier CSV d'immobilisations vide.")
        hdr = non_empty[0]
        delim = max([";", ",", "\t"], key=lambda d: hdr.count(d))
        reader = csv.reader(io.StringIO("\n".join(non_empty)), delimiter=delim)
        rows = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]

    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="Le fichier doit contenir au moins un en-tête et une ligne d'immobilisation.")

    col_idx = {_norm_col(h): i for i, h in enumerate(rows[0])}

    def _pick(row: List[str], candidates: tuple, default: str = "") -> str:
        for cand in candidates:
            for k, i in col_idx.items():
                if k == cand or cand in k:
                    if i < len(row) and str(row[i]).strip():
                        return str(row[i]).strip()
        return default

    existing = {
        (
            a.name.strip().lower(),
            a.asset_account.strip(),
            str(a.acquisition_date),
            round(float(a.acquisition_value), 2),
        )
        for a in db.query(FixedAsset).filter(FixedAsset.company_id == company_id).all()
    }

    imported = []
    skipped_count = 0
    errors = []

    for r_num, row in enumerate(rows[1:], start=2):
        name = _pick(row, ("libelle", "nom", "designation", "name", "intitule", "bien"))
        acc = re.sub(r"\s+", "", _pick(row, ("compte_immo", "compte", "asset_account", "account"), "218300"))[:20]
        raw_val = _pick(row, ("valeur_origine", "valeur_brute", "valeur", "montant", "brut", "acquisition_value", "prix"))
        val = _parse_asset_float(raw_val, 0.0)
        if not name or val <= 0:
            errors.append(f"Ligne {r_num} ignorée (libellé ou valeur ≤ 0)")
            continue
        if not acc.startswith("2"):
            acc = "218300"

        acq_dt = _parse_asset_date(_pick(row, ("date_acquisition", "date_mise_en_service", "acquisition_date", "date"))) or date.today()
        years_raw = _pick(row, ("duree", "annees", "ans", "useful_life_years"), "5")
        try:
            years = max(1, min(50, int(float(years_raw.replace(",", ".")))))
        except ValueError:
            years = 5

        raw_mode = _pick(row, ("mode", "methode", "method"), "LINEAIRE").upper()
        if "NON" in raw_mode or is_non_depreciable_account(acc):
            method = "NON_AMORTISSABLE"
        elif "DEGR" in raw_mode:
            method = "DEGRESSIF"
        elif "DEROG" in raw_mode:
            method = "DEROGATOIRE"
        else:
            method = "LINEAIRE"

        res_val = _parse_asset_float(_pick(row, ("valeur_residuelle", "residual_value"), "0"), 0.0)
        if res_val >= val:
            res_val = 0.0
        serial = _pick(row, ("numero_serie", "serie", "serial"), "")[:80]
        loc = _pick(row, ("localisation", "emplacement", "location"), "Siège social")[:120]

        dep_acc = derive_depreciation_account(acc, method)
        exp_acc = "681110" if acc.startswith("20") else "681120"

        sig = (name.lower(), acc, str(acq_dt), round(val, 2))
        if sig in existing:
            skipped_count += 1
            continue

        asset = FixedAsset(
            company_id=company_id,
            name=name[:200],
            serial_number=serial,
            location=loc,
            asset_account=acc,
            depreciation_account=dep_acc[:20],
            expense_account=exp_acc,
            acquisition_date=acq_dt,
            acquisition_value=val,
            residual_value=res_val,
            useful_life_years=years,
            method=method,
            is_active=True,
        )
        db.add(asset)
        db.flush()
        existing.add(sig)
        imported.append({"id": asset.id, "name": asset.name, "asset_account": asset.asset_account, "depreciation_account": asset.depreciation_account, "acquisition_value": asset.acquisition_value})

    db.commit()
    return {
        "imported_count": len(imported),
        "skipped_count": skipped_count,
        "errors": errors[:20],
        "assets": imported,
    }
