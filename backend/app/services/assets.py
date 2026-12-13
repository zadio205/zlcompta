"""
Module Complet des Immobilisations & Amortissements :
- Amortissement Linéaire, Dégressif fiscal (1,25 / 1,75 / 2,25) et Dérogatoire (145 / 68725 / 78725)
- Cessions & Mises au rebut conformes PCG 2025 (657000 / 757000) + calcul PV/MV CT vs LT (2059-A)
- État des dotations, Inventaire, Plan pluriannuel, Tableau des cessions
- État de rapprochement Immobilisations <-> Comptabilité Générale (20x/21x/28x/681x)
"""
import csv
import io
import re
from datetime import date, datetime
from typing import List, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..models import FixedAsset, FiscalYear
from ..schemas import JournalEntryCreate
from .accounting import compute_trial_balance, create_journal_entry
from .imports_mass import decode_fec_bytes


def _degressive_coeff(years: int) -> float:
    if years <= 4:
        return 1.25
    if years <= 6:
        return 1.75
    return 2.25


def build_asset_multiyear_plan(asset: FixedAsset) -> List[dict]:
    base = max(0.0, asset.acquisition_value - asset.residual_value)
    years = max(1, asset.useful_life_years)
    linear_rate = 1.0 / years
    deg_rate = linear_rate * _degressive_coeff(years)

    plan = []
    cumul_eco = 0.0
    cumul_fisc = 0.0
    vnc_fisc = base
    start_year = asset.acquisition_date.year

    for i in range(years):
        yr = start_year + i
        remaining_years = years - i
        # Amortissement économique (linéaire)
        if i == 0:
            days_y1 = (date(yr, 12, 31) - asset.acquisition_date).days + 1
            prorata = min(1.0, days_y1 / 365.0)
            dot_eco = round(base * linear_rate * prorata, 2)
        elif i == years - 1:
            dot_eco = round(max(0.0, base - cumul_eco), 2)
        else:
            dot_eco = round(min(base - cumul_eco, base * linear_rate), 2)

        # Amortissement fiscal (linéaire ou dégressif)
        if asset.method in ("DEGRESSIF", "DEROGATOIRE"):
            lin_rem = 1.0 / remaining_years
            applied_rate = max(deg_rate, lin_rem)
            if i == 0:
                months_y1 = 12 - asset.acquisition_date.month + 1
                dot_fisc = round(min(vnc_fisc, vnc_fisc * applied_rate * (months_y1 / 12.0)), 2)
            elif i == years - 1:
                dot_fisc = round(max(0.0, base - cumul_fisc), 2)
            else:
                dot_fisc = round(min(vnc_fisc, vnc_fisc * applied_rate), 2)
        else:
            dot_fisc = dot_eco

        derog_dot = round(max(0.0, dot_fisc - dot_eco), 2) if asset.method == "DEROGATOIRE" else 0.0
        derog_rep = round(max(0.0, dot_eco - dot_fisc), 2) if asset.method == "DEROGATOIRE" else 0.0

        cumul_eco = round(cumul_eco + dot_eco, 2)
        cumul_fisc = round(cumul_fisc + dot_fisc, 2)
        vnc_fisc = round(max(0.0, base - cumul_fisc), 2)

        plan.append({
            "year": yr,
            "dotation_economique": dot_eco,
            "dotation_fiscale": dot_fisc,
            "dotation_derogatoire": derog_dot,
            "reprise_derogatoire": derog_rep,
            "cumul_economique": cumul_eco,
            "vnc_fin": round(max(asset.residual_value, asset.acquisition_value - cumul_eco), 2),
        })
    return plan


def get_assets_full_overview(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")

    assets = db.query(FixedAsset).filter(FixedAsset.company_id == company_id).order_by(FixedAsset.asset_account.asc()).all()
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    bal_map = {r["account_num"]: r for r in balance}

    dotations_rows = []
    disposals_rows = []
    inventory_rows = []

    immo_brut_by_acc = {}
    immo_amort_by_acc = {}
    immo_dot_by_acc = {}

    for a in assets:
        plan = build_asset_multiyear_plan(a)
        yr_row = next((p for p in plan if p["year"] == fy.millesime), None)
        dot_eco = yr_row["dotation_economique"] if (yr_row and a.is_active) else 0.0
        dot_derog = yr_row["dotation_derogatoire"] if (yr_row and a.is_active) else 0.0
        rep_derog = yr_row["reprise_derogatoire"] if (yr_row and a.is_active) else 0.0
        cumul_eco = yr_row["cumul_economique"] if yr_row else (plan[-1]["cumul_economique"] if plan else 0.0)
        vnc = round(max(a.residual_value, a.acquisition_value - cumul_eco), 2)

        inventory_rows.append({
            "id": a.id,
            "name": a.name,
            "serial_number": a.serial_number or f"IMM-{a.id:04d}",
            "location": a.location or "Siège social",
            "asset_account": a.asset_account,
            "depreciation_account": a.depreciation_account,
            "expense_account": a.expense_account,
            "acquisition_date": str(a.acquisition_date),
            "acquisition_value": a.acquisition_value,
            "useful_life_years": a.useful_life_years,
            "method": a.method,
            "is_active": a.is_active,
            "dotation_exercice": dot_eco,
            "dotation_derogatoire": dot_derog,
            "reprise_derogatoire": rep_derog,
            "cumul_amortissements": cumul_eco,
            "vnc": vnc,
            "plan": plan,
        })

        if a.is_active:
            dotations_rows.append({
                "id": a.id,
                "name": a.name,
                "asset_account": a.asset_account,
                "method": a.method,
                "acquisition_value": a.acquisition_value,
                "dotation_economique": dot_eco,
                "dotation_derogatoire": dot_derog,
                "reprise_derogatoire": rep_derog,
                "cumul_fin": cumul_eco,
                "vnc_fin": vnc,
            })
            immo_brut_by_acc[a.asset_account] = immo_brut_by_acc.get(a.asset_account, 0.0) + a.acquisition_value
            immo_amort_by_acc[a.depreciation_account] = immo_amort_by_acc.get(a.depreciation_account, 0.0) + cumul_eco
            immo_dot_by_acc[a.expense_account] = immo_dot_by_acc.get(a.expense_account, 0.0) + dot_eco
        elif a.disposal_date:
            pv_mv = round((a.disposal_price or 0.0) - vnc, 2)
            held_days = (a.disposal_date - a.acquisition_date).days
            ct_lt = "COURT_TERME" if held_days < 730 or pv_mv <= cumul_eco else "LONG_TERME"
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
                "qualification_2059a": ct_lt,
            })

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

    return {
        "millesime": fy.millesime,
        "summary": {
            "total_brut": round(sum(r["acquisition_value"] for r in dotations_rows), 2),
            "total_dotation_eco": round(sum(r["dotation_economique"] for r in dotations_rows), 2),
            "total_dotation_derog": round(sum(r["dotation_derogatoire"] for r in dotations_rows), 2),
            "total_cumul_amort": round(sum(r["cumul_fin"] for r in dotations_rows), 2),
            "total_vnc": round(sum(r["vnc_fin"] for r in dotations_rows), 2),
            "reconciliation_gaps": sum(1 for r in reconciliation_rows if r["status"] == "ECART"),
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
) -> dict:
    asset = db.query(FixedAsset).filter(FixedAsset.id == asset_id, FixedAsset.company_id == company_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Immobilisation introuvable.")
    if not asset.is_active:
        raise HTTPException(status_code=400, detail="Immobilisation déjà sortie.")

    plan = build_asset_multiyear_plan(asset)
    yr_row = next((p for p in plan if p["year"] == disposal_date.year), plan[-1])
    cumul = yr_row["cumul_economique"]
    vnc = round(max(0.0, asset.acquisition_value - cumul), 2)

    asset.is_active = False
    asset.disposal_date = disposal_date
    asset.disposal_price = round(disposal_price, 2)
    asset.disposal_type = disposal_type

    # Écriture de sortie PCG 2025 (ANC 2022-06 : 657000 VNC / 757000 Produit cession)
    lines = [
        {"account_num": asset.depreciation_account, "line_label": f"Solde amort. {asset.name}", "debit": cumul, "credit": 0.0},
    ]
    if vnc > 0:
        lines.append({"account_num": "657000", "line_label": f"VNC immobilisation cédée (ANC 2022-06) {asset.name}", "debit": vnc, "credit": 0.0})
    lines.append({"account_num": asset.asset_account, "line_label": f"Sortie actif {asset.name}", "debit": 0.0, "credit": asset.acquisition_value})

    if disposal_price > 0:
        tva = round(disposal_price * 0.20, 2)
        ttc = round(disposal_price + tva, 2)
        lines.append({"account_num": "411000", "line_label": f"Créance cession {asset.name}", "debit": ttc, "credit": 0.0})
        lines.append({"account_num": "757000", "line_label": f"Produit cession immo (ANC 2022-06) {asset.name}", "debit": 0.0, "credit": disposal_price})
        lines.append({"account_num": "445710", "line_label": f"TVA collectée cession {asset.name}", "debit": 0.0, "credit": tva})

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="OD",
            ecriture_date=disposal_date,
            piece_ref=f"CESS-IMM-{asset.id}",
            piece_date=disposal_date,
            label=f"Sortie / {disposal_type} {asset.name} (PCG 2025)",
            validate_immediately=True,
            source="CONTINUOUS",
            lines=lines,
        ),
    )
    return {
        "asset_id": asset.id,
        "ecriture_num": entry.ecriture_num,
        "vnc": vnc,
        "disposal_price": disposal_price,
        "plus_moins_value": round(disposal_price - vnc, 2),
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
                    rows.append(["" if v is None else str(v).strip() for v in r])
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
        method = "DEGRESSIF" if "DEGR" in raw_mode else ("DEROGATOIRE" if "DEROG" in raw_mode else "LINEAIRE")
        res_val = _parse_asset_float(_pick(row, ("valeur_residuelle", "residual_value"), "0"), 0.0)
        serial = _pick(row, ("numero_serie", "serie", "serial"), "")[:80]
        loc = _pick(row, ("localisation", "emplacement", "location"), "Siège social")[:120]

        dep_acc = f"28{acc[1:]}" if len(acc) > 1 else "281830"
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
        imported.append({"id": asset.id, "name": asset.name, "asset_account": asset.asset_account, "acquisition_value": asset.acquisition_value})

    db.commit()
    return {
        "imported_count": len(imported),
        "skipped_count": skipped_count,
        "errors": errors[:20],
        "assets": imported,
    }
