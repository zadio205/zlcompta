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
import math
import re
from datetime import date, datetime, timedelta
from typing import List, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..database import take_write_lock
from ..models import Account, Company, EntryLine, FixedAsset, FiscalYear, JournalEntry
from ..schemas import JournalEntryCreate
from .accounting import compute_trial_balance, create_journal_entry
from .imports_mass import decode_fec_bytes
from .paf import append_audit_block
from .tva import normal_vat_rate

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


def _elapsed_years(start: date, day: date) -> float:
    """Durée écoulée à la fin du jour `day`, en années de 360 jours (usage fiscal du prorata temporis)."""
    if day < start:
        return 0.0
    end = day + timedelta(days=1)
    return ((end.year - start.year) * 360 + (end.month - start.month) * 30 + min(end.day, 30) - min(start.day, 30)) / 360.0


def linear_cumul(asset: FixedAsset, day: date) -> float:
    """Amortissement linéaire cumulé à la fin de ce jour : jamais plus que la base, quelle que soit l'ancienneté du bien."""
    if is_non_depreciable_account(asset.asset_account, asset.method):
        return 0.0
    base = max(0.0, asset.acquisition_value - asset.residual_value)
    return round(base * min(1.0, _elapsed_years(asset.acquisition_date, day) / max(1, asset.useful_life_years)), 2)


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def build_asset_multiyear_plan(asset: FixedAsset, closing_month: int = 12) -> List[dict]:
    """Plan d'amortissement, une ligne par exercice clos à la fin de `closing_month`, jusqu'à la dernière dotation."""
    if is_non_depreciable_account(asset.asset_account, asset.method):
        return []
    base = max(0.0, asset.acquisition_value - asset.residual_value)
    if base <= 0:
        return []
    years = max(1, asset.useful_life_years)
    deg_rate = _degressive_coeff(years) / years
    is_degressive = asset.method in ("DEGRESSIF", "DEROGATOIRE") and years >= 3

    acq = asset.acquisition_date
    first_end = _month_end(acq.year if acq.month <= closing_month else acq.year + 1, closing_month)

    plan = []
    cumul_eco = cumul_fisc = 0.0
    for i in range(years + 1):
        end = _month_end(first_end.year + i, closing_month)
        dot_eco = round(linear_cumul(asset, end) - cumul_eco, 2)
        dot_fisc = dot_eco
        if is_degressive:
            vnc_fisc = round(base - cumul_fisc, 2)
            if i >= years - 1:
                dot_fisc = vnc_fisc
            else:
                rate = max(deg_rate, 1.0 / (years - i))
                # Le dégressif part du premier jour du mois d'acquisition
                months = (end.year - acq.year) * 12 + end.month - acq.month + 1 if i == 0 else 12
                dot_fisc = round(min(vnc_fisc, vnc_fisc * rate * months / 12.0), 2)
        # Le dégressif est comptabilisé tel quel ; le dérogatoire garde le linéaire et passe l'écart en 145
        if asset.method == "DEGRESSIF" and is_degressive:
            dot_eco = dot_fisc
        if i and dot_eco < 0.005 and dot_fisc < 0.005:
            break
        gap = round(dot_fisc - dot_eco, 2) if asset.method == "DEROGATOIRE" and is_degressive else 0.0
        cumul_eco = round(cumul_eco + dot_eco, 2)
        cumul_fisc = round(cumul_fisc + dot_fisc, 2)
        plan.append({
            "year": end.year,
            "end_date": str(end),
            "dotation_economique": dot_eco,
            "dotation_fiscale": dot_fisc,
            "dotation_derogatoire": max(0.0, gap),
            "reprise_derogatoire": max(0.0, -gap),
            "cumul_economique": cumul_eco,
            "cumul_derogatoire": round(cumul_fisc - cumul_eco, 2) if asset.method == "DEROGATOIRE" else 0.0,
            "vnc_fin": round(max(asset.residual_value, asset.acquisition_value - cumul_eco), 2),
        })
    return plan


def _held_two_years(acquired: date, sold: date) -> bool:
    try:
        return sold >= acquired.replace(year=acquired.year + 2)
    except ValueError:  # acquis un 29 février
        return sold >= date(acquired.year + 2, 3, 1)


def _qualify_2059a(tax_system: str, asset: FixedAsset, pv_mv: float, cumul_amort: float) -> dict:
    """
    Qualification fiscale (tableau 2059-A). À l'IS, le résultat de cession est au taux normal, présenté à court terme.
    À l'IR, CGI art. 39 duodecies : au moins deux ans de détention pour le long terme ; la plus-value d'un bien
    amortissable reste à court terme à hauteur des amortissements (2 b), et sa moins-value l'est toujours (4 b).
    La moins-value d'un bien non amortissable détenu au moins deux ans est à long terme (4 a et 5).
    """
    short = {"qualification_2059a": "COURT_TERME", "pv_court_terme": round(pv_mv, 2), "pv_long_terme": 0.0}
    if (tax_system or "IS").upper() == "IS" or not _held_two_years(asset.acquisition_date, asset.disposal_date):
        return short
    if pv_mv < 0:
        if not is_non_depreciable_account(asset.asset_account, asset.method):
            return short
        return {"qualification_2059a": "LONG_TERME", "pv_court_terme": 0.0, "pv_long_terme": round(pv_mv, 2)}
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


def asset_amounts_for_period(asset: FixedAsset, start: date, end: date) -> dict:
    """
    Dotation d'un bien sur un exercice, et cumul à sa clôture. Un bien sorti s'amortit jusqu'à sa date de sortie,
    un bien totalement amorti ne donne plus rien.
    """
    disposed = asset.disposal_date if (not asset.is_active and asset.disposal_date) else None
    day = min(end, disposed) if disposed else end
    before = start - timedelta(days=1)
    zero = {"dotation": 0.0, "derogatoire": 0.0, "reprise_derogatoire": 0.0, "cumul": 0.0, "cumul_derogatoire": 0.0}
    if asset.acquisition_date > day or is_non_depreciable_account(asset.asset_account, asset.method):
        return zero
    if asset.method not in ("DEGRESSIF", "DEROGATOIRE"):
        cumul = linear_cumul(asset, day)
        dotation = round(cumul - linear_cumul(asset, min(before, day)), 2)
        return {**zero, "dotation": max(0.0, dotation), "cumul": cumul}

    plan = build_asset_multiyear_plan(asset, end.month)
    row = next((r for r in plan if r["year"] == end.year), None)
    if row is None:  # plan terminé
        return {**zero, "cumul": plan[-1]["cumul_economique"], "cumul_derogatoire": plan[-1]["cumul_derogatoire"]} if plan else zero
    previous = next((r for r in plan if r["year"] == end.year - 1), None)
    cumul_before = previous["cumul_economique"] if previous else 0.0
    derog_before = previous["cumul_derogatoire"] if previous else 0.0
    if disposed and day < start:
        return {**zero, "cumul": cumul_before, "cumul_derogatoire": derog_before}
    if not disposed:
        return {
            "dotation": row["dotation_economique"],
            "derogatoire": row["dotation_derogatoire"],
            "reprise_derogatoire": row["reprise_derogatoire"],
            "cumul": row["cumul_economique"],
            "cumul_derogatoire": row["cumul_derogatoire"],
        }
    # Sortie en cours d'exercice : dotation au prorata, et l'amortissement dérogatoire antérieur est repris en entier
    if asset.method == "DEROGATOIRE":
        dotation = round(linear_cumul(asset, day) - cumul_before, 2)
    else:
        first = max(start, asset.acquisition_date)
        share = _elapsed_years(first, day) / max(1 / 360, _elapsed_years(first, end))
        dotation = round(row["dotation_economique"] * min(1.0, share), 2)
    return {
        **zero,
        "dotation": max(0.0, dotation),
        "reprise_derogatoire": derog_before,
        "cumul": round(cumul_before + max(0.0, dotation), 2),
    }


def _booked_depreciation(db: Session, fy: FiscalYear, account_num: str, asset_name: str = "") -> float:
    """
    Dotations déjà passées sur l'exercice pour un compte 28 (ou 145), d'où qu'elles viennent : bouton, saisie, FEC.
    Les à-nouveaux et les sorties d'actif ne comptent pas.
    """
    if not account_num:
        return 0.0
    q = (
        db.query(EntryLine.debit, EntryLine.credit, JournalEntry.source)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == fy.company_id,
            JournalEntry.fiscal_year_id == fy.id,
            JournalEntry.journal_code.notin_(("AN", "RAN")),
            EntryLine.account_num == account_num,
        )
    )
    if asset_name:
        q = q.filter(EntryLine.line_label.endswith(f"Amortissement cumulé {asset_name}", autoescape=True))
    # Un débit ne réduit les dotations que s'il les annule : extourne ou régularisation de cette même fonction
    return round(sum((c or 0.0) - ((d or 0.0) if src in ("EXTOURNE", "AMORTISSEMENT") else 0.0) for d, c, src in q.all()), 2)


def depreciation_lines(db: Session, fy: FiscalYear, assets: List[FixedAsset], derogatory: bool = True) -> tuple:
    """Lignes de dotation qui restent à passer sur l'exercice : zéro si tout est déjà comptabilisé. `derogatory` : avec le 145."""
    lines: List[dict] = []
    total = 0.0
    by_account: dict = {}
    for a in assets:
        dep_acc = a.depreciation_account or derive_depreciation_account(a.asset_account, a.method)
        if not dep_acc:
            continue
        by_account.setdefault(dep_acc, []).append((a, asset_amounts_for_period(a, fy.start_date, fy.end_date)))

    def add(debit_acc: str, credit_acc: str, amount: float, label: str, cumul_label: str) -> None:
        lines.append({"account_num": debit_acc, "line_label": label[:250], "debit": amount, "credit": 0.0})
        lines.append({"account_num": credit_acc, "line_label": cumul_label[:250], "debit": 0.0, "credit": amount})

    for acc, rows in by_account.items():
        remaining = round(sum(r["dotation"] for _a, r in rows) - _booked_depreciation(db, fy, acc), 2)
        if remaining < 0.01:
            continue
        per_asset = [(a, round(r["dotation"] - _booked_depreciation(db, fy, acc, a.name), 2)) for a, r in rows]
        per_asset = [(a, amt) for a, amt in per_asset if abs(amt) >= 0.01]
        if all(amt > 0 for _a, amt in per_asset) and abs(sum(amt for _a, amt in per_asset) - remaining) < 0.02:
            for a, amt in per_asset:
                add(a.expense_account, acc, amt, f"Dotation amortissement {a.name} ({fy.millesime})", f"Amortissement cumulé {a.name}")
        else:
            add(rows[0][0].expense_account, acc, remaining, f"Complément de dotation {acc} ({fy.millesime})", f"Complément d'amortissement {acc}")
        total = round(total + remaining, 2)

    # Amortissements dérogatoires : écart avec le fiscal en 145
    derog = [asset_amounts_for_period(a, fy.start_date, fy.end_date) for a in assets if derogatory and a.method == "DEROGATOIRE" and a.is_active]
    if derog:
        booked = _derogatory_booked(db, fy)
        net = round(sum(r["derogatoire"] - r["reprise_derogatoire"] for r in derog) - booked, 2)
        if net >= 0.01:
            add("687250", "145000", net, f"Amortissements dérogatoires {fy.millesime}", "Amortissements dérogatoires")
            total = round(total + net, 2)
        elif net <= -0.01:
            add("145000", "787250", -net, "Reprise d'amortissements dérogatoires", f"Reprise d'amortissements dérogatoires {fy.millesime}")
    return lines, total


def _derogatory_booked(db: Session, fy: FiscalYear) -> float:
    rows = (
        db.query(EntryLine.debit, EntryLine.credit)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.fiscal_year_id == fy.id,
            JournalEntry.journal_code.notin_(("AN", "RAN")),
            JournalEntry.source != "CESSION_IMMO",
            EntryLine.account_num.like("145%"),
        )
        .all()
    )
    return round(sum((c or 0.0) - (d or 0.0) for d, c in rows), 2)


def compute_asset_year_values(asset: FixedAsset, fy_start: date, fy_end: date, as_of_date: Optional[date] = None) -> dict:
    """Compatibilité : expose dotations, cumuls, dérogatoire et VNC pour un exercice donné."""
    effective_end = min(fy_end, as_of_date) if as_of_date is not None and as_of_date < fy_end else fy_end
    plan = build_asset_multiyear_plan(asset, fy_end.month)
    disposed_before = bool(not asset.is_active and asset.disposal_date and asset.disposal_date < fy_start)
    disposed_in_fy = bool(not asset.is_active and asset.disposal_date and fy_start <= asset.disposal_date <= effective_end)
    if asset.acquisition_date > effective_end or disposed_before:
        return {
            "exists_in_fy": False,
            "disposed_before_fy": disposed_before,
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
    amounts = asset_amounts_for_period(asset, fy_start, effective_end)
    dot_eco = amounts["dotation"]
    dot_derog = amounts["derogatoire"]
    rep_derog = amounts["reprise_derogatoire"]
    cumul_eco = amounts["cumul"]
    cumul_derog = amounts["cumul_derogatoire"]
    dot_fisc = round(dot_eco + dot_derog - rep_derog, 2)
    res_val = float(asset.residual_value or 0.0) if asset.is_active else 0.0
    vnc = round(max(res_val, float(asset.acquisition_value or 0.0) - cumul_eco), 2)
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
        plan = build_asset_multiyear_plan(a, fy.end_date.month)
        disposed_before = bool(not a.is_active and a.disposal_date and a.disposal_date < fy.start_date)
        disposed_in_fy = bool(not a.is_active and a.disposal_date and fy.start_date <= a.disposal_date <= fy.end_date)
        amounts = asset_amounts_for_period(a, fy.start_date, fy.end_date)
        if a.acquisition_date > fy.end_date or disposed_before:
            if disposed_before and a.disposal_date:
                pv_mv = round(float(a.disposal_price or 0.0) - max(0.0, a.acquisition_value - amounts["cumul"]), 2)
                q = _qualify_2059a(tax_system, a, pv_mv, amounts["cumul"])
                disposals_rows.append({
                    "id": a.id,
                    "name": a.name,
                    "asset_account": a.asset_account,
                    "acquisition_date": str(a.acquisition_date),
                    "disposal_date": str(a.disposal_date),
                    "disposal_type": a.disposal_type or "CESSION",
                    "acquisition_value": a.acquisition_value,
                    "cumul_amortissements": amounts["cumul"],
                    "vnc_cession": round(max(0.0, a.acquisition_value - amounts["cumul"]), 2),
                    "disposal_price": a.disposal_price or 0.0,
                    "plus_moins_value": pv_mv,
                    **q,
                })
            continue
        dep_acc = a.depreciation_account or derive_depreciation_account(a.asset_account, a.method)
        dot_eco = amounts["dotation"]
        dot_derog = amounts["derogatoire"]
        rep_derog = amounts["reprise_derogatoire"]
        cumul_eco = amounts["cumul"]
        cumul_derog = amounts["cumul_derogatoire"]
        vnc = round(max(a.residual_value if a.is_active else 0.0, a.acquisition_value - cumul_eco), 2)
        if (a.method or "").upper() == "DEROGATOIRE":
            has_derog = True
        vals = {"disposed_in_fy": disposed_in_fy, "plan": plan}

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
            q = _qualify_2059a(tax_system, a, pv_mv, cumul_eco)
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


def create_fixed_asset(db: Session, company_id: int, data: dict) -> FixedAsset:
    """Crée la fiche d'un bien après contrôle ; l'appelant enregistre."""
    data = dict(data)
    acc = (data.get("asset_account") or "").strip()
    if not acc.startswith("2"):
        raise HTTPException(status_code=400, detail="Le compte d'immobilisation doit appartenir à la classe 2.")
    val = float(data.get("acquisition_value") or 0.0)
    res_val = float(data.get("residual_value") or 0.0)
    if val <= 0:
        raise HTTPException(status_code=400, detail="La valeur d'acquisition HT doit être strictement positive.")
    if res_val < 0 or res_val >= val:
        raise HTTPException(status_code=400, detail="La valeur résiduelle doit être comprise entre 0 et la valeur brute.")
    years = int(data.get("useful_life_years") or 5)
    if years < 1 or years > 50:
        raise HTTPException(status_code=400, detail="La durée d'amortissement doit être comprise entre 1 et 50 ans.")
    method = (data.get("method") or "LINEAIRE").upper()
    if method not in ("LINEAIRE", "DEGRESSIF", "DEROGATOIRE", "NON_AMORTISSABLE"):
        raise HTTPException(status_code=400, detail="Mode d'amortissement invalide.")
    if is_non_depreciable_account(acc, method):
        method = "NON_AMORTISSABLE"
    raw_dep = (data.get("depreciation_account") or "").strip()
    if method == "NON_AMORTISSABLE":
        dep_acc = ""
    elif not raw_dep or len(raw_dep) > 6:
        dep_acc = derive_depreciation_account(acc, method)
    else:
        dep_acc = raw_dep
    data["asset_account"] = acc
    data["depreciation_account"] = dep_acc
    data["method"] = method
    data["expense_account"] = (data.get("expense_account") or ("681110" if acc.startswith("20") else "681120")).strip()
    asset = FixedAsset(company_id=company_id, **data)
    db.add(asset)
    db.flush()
    return asset


def dispose_fixed_asset(
    db: Session,
    company_id: int,
    asset_id: int,
    fiscal_year_id: int,
    disposal_date: date,
    disposal_price: float,
    disposal_type: str = "CESSION",
    tva_rate: Optional[float] = None,
) -> dict:
    """
    Sortie d'une immobilisation : dotation jusqu'à la date de sortie, puis écriture de sortie, toutes deux en brouillard.
    `disposal_price` est hors taxes ; sans `tva_rate`, le taux normal du dossier s'applique (8,5 % à La Réunion).
    """
    take_write_lock(db, company_id)  # avant de lire la fiche : un double clic sortirait le bien deux fois
    asset = db.query(FixedAsset).filter(FixedAsset.id == asset_id, FixedAsset.company_id == company_id).populate_existing().first()
    if not asset:
        raise HTTPException(status_code=404, detail="Immobilisation introuvable.")
    if not asset.is_active:
        raise HTTPException(status_code=400, detail="Immobilisation déjà sortie.")
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).populate_existing().first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : sortie impossible.")
    if not fy.start_date <= disposal_date <= fy.end_date:
        raise HTTPException(status_code=400, detail=f"La date de sortie doit être comprise dans l'exercice {fy.label}.")
    if disposal_date < asset.acquisition_date:
        raise HTTPException(status_code=400, detail="La date de sortie précède la date d'acquisition.")
    if disposal_price < 0:
        raise HTTPException(status_code=400, detail="Le prix de cession ne peut pas être négatif.")
    dtype = (disposal_type or "CESSION").upper()
    if dtype == "REBUT":
        disposal_price = 0.0
    company = db.query(Company).filter(Company.id == company_id).first()
    rate = normal_vat_rate(company) if tva_rate is None else float(tva_rate)
    if not 0 <= rate <= 20:
        raise HTTPException(status_code=400, detail="Taux de TVA invalide.")

    asset.is_active = False
    asset.disposal_date = disposal_date
    asset.disposal_price = round(disposal_price, 2)
    asset.disposal_type = dtype
    db.flush()

    amounts = asset_amounts_for_period(asset, fy.start_date, fy.end_date)
    cumul = amounts["cumul"]
    vnc = round(max(0.0, asset.acquisition_value - cumul), 2)
    dep = asset.depreciation_account or derive_depreciation_account(asset.asset_account, asset.method)
    if dep:
        _ensure_asset_account(db, company_id, dep, f"Amortissements {asset.asset_account}", "IMMO")
    _ensure_asset_account(db, company_id, asset.expense_account, f"Dotations {asset.expense_account}", "CHARGES")
    _ensure_asset_account(db, company_id, asset.asset_account, f"Immobilisation {asset.asset_account}", "IMMO")
    _ensure_asset_account(db, company_id, "657000", "VNC des immobilisations incorporelles et corporelles cédées", "CHARGES")

    # Dotation de l'exercice jusqu'à la sortie, ou reprise de l'excédent si l'année entière était déjà passée
    complement = round(amounts["dotation"] - _booked_depreciation(db, fy, dep, asset.name), 2) if dep else 0.0
    dotation_entry = None
    if dep and abs(complement) >= 0.01:
        amt = abs(complement)
        charge = {"account_num": asset.expense_account, "line_label": f"Dotation amortissement {asset.name} jusqu'au {disposal_date:%d/%m/%Y}"}
        amort = {"account_num": dep, "line_label": f"Amortissement cumulé {asset.name}"}
        up = complement > 0
        dotation_entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="OD",
                ecriture_date=disposal_date,
                piece_ref=f"CESS-IMM-{asset.id}",
                piece_date=disposal_date,
                label=f"Dotation jusqu'à la sortie — {asset.name}"[:250],
                validate_immediately=False,
                source="AMORTISSEMENT",
                lines=[
                    {**charge, "debit": amt if up else 0.0, "credit": 0.0 if up else amt},
                    {**amort, "debit": 0.0 if up else amt, "credit": amt if up else 0.0},
                ],
            ),
            commit=False,
        )

    # Écriture de sortie PCG 2025 (ANC 2022-06 : 657000 VNC / 757000 Produit cession)
    lines = []
    if cumul > 0 and dep:
        lines.append({"account_num": dep, "line_label": f"Solde amort. {asset.name}", "debit": cumul, "credit": 0.0})
    if vnc > 0:
        lines.append({"account_num": "657000", "line_label": f"VNC immobilisation cédée (ANC 2022-06) {asset.name}", "debit": vnc, "credit": 0.0})
    lines.append({"account_num": asset.asset_account, "line_label": f"Sortie actif {asset.name}", "debit": 0.0, "credit": asset.acquisition_value})
    derog = amounts["reprise_derogatoire"]
    if asset.method == "DEROGATOIRE":
        base_q = (
            db.query(EntryLine.debit, EntryLine.credit, EntryLine.line_label)
            .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
            .filter(
                JournalEntry.company_id == company_id,
                JournalEntry.fiscal_year_id == fy.id,
                JournalEntry.source != "CESSION_IMMO",
                EntryLine.account_num.like("145%"),
            )
            .all()
        )
        matched = [(d, c) for d, c, lbl in base_q if asset.name in (lbl or "")]
        if not matched:
            derog_count = (
                db.query(FixedAsset)
                .filter(FixedAsset.company_id == company_id, FixedAsset.method == "DEROGATOIRE")
                .count()
            )
            if derog_count == 1:
                matched = [(d, c) for d, c, _lbl in base_q]
        curr_derog = round(sum((c or 0.0) - (d or 0.0) for d, c in matched), 2)
        derog = round(max(0.0, derog + curr_derog), 2)
    if derog > 0:
        _ensure_asset_account(db, company_id, "145000", "Amortissements dérogatoires", "PASSIF")
        _ensure_asset_account(db, company_id, "787250", "Reprises sur amortissements dérogatoires", "PRODUITS")
        lines.append({"account_num": "145000", "line_label": f"Reprise dérogatoire {asset.name}", "debit": derog, "credit": 0.0})
        lines.append({"account_num": "787250", "line_label": f"Reprise dérogatoire {asset.name}", "debit": 0.0, "credit": derog})

    tva = round(disposal_price * rate / 100.0, 2)
    if disposal_price > 0:
        _ensure_asset_account(db, company_id, "462000", "Créances sur cessions d'immobilisations", "TIERS")
        _ensure_asset_account(db, company_id, "757000", "Produits des cessions d'immobilisations (ANC 2022-06)", "PRODUITS")
        lines.append({"account_num": "462000", "line_label": f"Créance cession {asset.name}", "debit": round(disposal_price + tva, 2), "credit": 0.0})
        lines.append({"account_num": "757000", "line_label": f"Produit cession immo (ANC 2022-06) {asset.name}", "debit": 0.0, "credit": round(disposal_price, 2), "tva_rate": rate})
        if tva > 0:
            _ensure_asset_account(db, company_id, "445710", "TVA collectée", "TIERS")
            lines.append({"account_num": "445710", "line_label": f"TVA collectée cession {asset.name}", "debit": 0.0, "credit": tva, "tva_rate": rate})

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="OD",
            ecriture_date=disposal_date,
            piece_ref=f"CESS-IMM-{asset.id}",
            piece_date=disposal_date,
            label=f"Sortie / {dtype} {asset.name} (PCG 2025)"[:250],
            validate_immediately=False,
            source="CESSION_IMMO",
            lines=lines,
        ),
        commit=False,
    )

    pv_mv = round(disposal_price - vnc, 2)
    q = _qualify_2059a(company.tax_system if company else "IS", asset, pv_mv, cumul)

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
            "tva_rate": rate,
            "dotation_complementaire": complement,
            "cumul_amortissements": cumul,
            "reprise_derogatoire_145": derog,
            "vnc": vnc,
            "plus_moins_value": pv_mv,
            **q,
        },
    )
    db.commit()
    return {
        "asset_id": asset.id,
        "ecriture_num": entry.ecriture_num,
        "dotation_ecriture_num": dotation_entry.ecriture_num if dotation_entry else None,
        "dotation_complementaire": complement,
        "reprise_derogatoire": derog,
        "cumul_amortissements": cumul,
        "vnc": vnc,
        "disposal_price": disposal_price,
        "tva_rate": rate,
        "tva": tva,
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
    s = re.sub(r"[\s\u00a0€]", "", str(raw or "")).replace(",", ".")
    if not s:
        return default
    try:
        value = round(float(s), 2)
    except ValueError:
        return default
    return value if math.isfinite(value) else default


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
