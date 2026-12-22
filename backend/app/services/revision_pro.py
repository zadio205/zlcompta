"""
Extensions Révision & TVA niveau Pennylane / MyUnisoft :
- Cadrage TVA périodique (M01..M12, T1..T4, Annuel CA12), exigibilité Débits vs Encaissements, verrouillage de période
- Seuil de signification paramétrable par dossier
- Cut-off prorata temporis (CCA/PCA/FNP/FAE) avec extourne automatique au 01/01/N+1
- Feuille de travail Créances Douteuses (416 / 491 / 68174)
- Export PDF consolidé du Dossier de Révision complet (tous cycles A->J)
"""
from __future__ import annotations

import calendar
import json
import re
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..millesimes import get_millesime
from ..models import (
    Account,
    AccountRevisionState,
    BankTransaction,
    Company,
    CompanyRevisionSetting,
    EdiConfiguration,
    EntryLine,
    FiscalYear,
    GedDocument,
    JournalEntry,
    TvaPeriodLock,
)
from ..schemas import JournalEntryCreate
from .accounting import compute_trial_balance, create_journal_entry
from .paf import append_audit_block
from .revision import (
    LEGAL_FRENCH_TVA_RATES,
    TVA_BLOCKING_THRESHOLD,
    TVA_TOLERANCE_OK,
    _infer_revenue_tva_rate,
    _infer_tva_account_rate,
    _round_euro_half_up,
    compute_detailed_tva_cadrage,
    is_tva_liquidation_entry,
)


def _ensure_acc(db: Session, company_id: int, number: str, label: str, category: str = "TIERS") -> None:
    if not db.query(Account).filter(Account.company_id == company_id, Account.number == number).first():
        cls = int(number[0]) if number and number[0].isdigit() else 4
        db.add(Account(company_id=company_id, number=number, label=label, account_class=cls, category=category))
        db.flush()


def resolve_tva_period_bounds(fy: FiscalYear, period_code: str) -> Tuple[date, date, str]:
    code = (period_code or "ANNUEL").strip().upper()
    fy_start = fy.start_date
    fy_end = fy.end_date
    year = fy.millesime
    if code == "ANNUEL":
        return fy_start, fy_end, f"Exercice {year} (CA12 / Annuel)"
    if code.startswith("M") and len(code) == 3 and code[1:].isdigit():
        m = int(code[1:])
        if 1 <= m <= 12:
            if fy_start and fy_end and fy_start.month != 1:
                target_year = fy_start.year if m >= fy_start.month else fy_end.year
            else:
                target_year = fy_start.year if fy_start else year
            last_day = calendar.monthrange(target_year, m)[1]
            d_start = date(target_year, m, 1)
            d_end = date(target_year, m, last_day)
            if fy_start and d_start < fy_start:
                d_start = fy_start
            if fy_end and d_end > fy_end:
                d_end = fy_end
            return d_start, d_end, f"Mois {m:02d}/{target_year} (CA3)"
    if code in ("T1", "T2", "T3", "T4"):
        q = int(code[1])
        m_start = (q - 1) * 3 + 1
        m_end = m_start + 2
        if fy_start and fy_end and fy_start.month != 1:
            target_year = fy_start.year if m_start >= fy_start.month else fy_end.year
        else:
            target_year = fy_start.year if fy_start else year
        last_day = calendar.monthrange(target_year, m_end)[1]
        d_start = date(target_year, m_start, 1)
        d_end = date(target_year, m_end, last_day)
        if fy_start and d_start < fy_start:
            d_start = fy_start
        if fy_end and d_end > fy_end:
            d_end = fy_end
        return d_start, d_end, f"Trimestre {q} {target_year} (CA3)"
    raise HTTPException(status_code=400, detail=f"Code période TVA invalide : {period_code}")


def compute_periodic_tva_cadrage(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    period_code: str = "ANNUEL",
    exigibilite: str = "DEBITS",
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")

    start_dt, end_dt, period_label = resolve_tva_period_bounds(fy, period_code)
    exig = (exigibilite or "DEBITS").strip().upper()
    if exig not in ("DEBITS", "ENCAISSEMENTS"):
        exig = "DEBITS"

    accounts_by_num = {
        a.number: a
        for a in db.query(Account).filter(Account.company_id == company_id).all()
    }

    all_fy_entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
        )
        .all()
    )

    # Index des dates de règlement des lettres clients 411* (CGI art. 269-2-c : fait générateur = encaissement)
    let_settlement_dates: Dict[str, date] = {}
    if exig == "ENCAISSEMENTS":
        for e in all_fy_entries:
            if is_tva_liquidation_entry(e):
                continue
            has_cash = any(
                str(l.account_num or "").startswith(("512", "53"))
                for l in e.lines
            )
            for l in e.lines:
                let_code = str(l.ecriture_let or "").strip()
                if not let_code:
                    continue
                if str(l.account_num or "").startswith("411") and (float(l.credit or 0.0) > float(l.debit or 0.0) or has_cash):
                    prev_d = let_settlement_dates.get(let_code)
                    cand_d = e.ecriture_date
                    if prev_d is None or cand_d > prev_d:
                        let_settlement_dates[let_code] = cand_d

    # Cadrage des encaissements TTC 411 sur la période (Solde 411 début + Ventes TTC - Solde 411 fin)
    solde_411_debut = 0.0
    ventes_ttc_periode = 0.0
    solde_411_fin = 0.0
    encaissements_411_credits = 0.0
    for e in all_fy_entries:
        if is_tva_liquidation_entry(e):
            continue
        in_period = start_dt <= e.ecriture_date <= end_dt
        for l in e.lines:
            if not str(l.account_num or "").startswith("411"):
                continue
            delta_411 = round(float(l.debit or 0.0) - float(l.credit or 0.0), 2)
            if e.ecriture_date < start_dt:
                solde_411_debut = round(solde_411_debut + delta_411, 2)
            if e.ecriture_date <= end_dt:
                solde_411_fin = round(solde_411_fin + delta_411, 2)
            if in_period:
                if e.journal_code == "VE":
                    ventes_ttc_periode = round(ventes_ttc_periode + delta_411, 2)
                else:
                    encaissements_411_credits = round(encaissements_411_credits + (float(l.credit or 0.0) - float(l.debit or 0.0)), 2)

    encaissements_ttc_theoriques = round(solde_411_debut + ventes_ttc_periode - solde_411_fin, 2)
    cadrage_encaissements_411 = {
        "solde_411_debut": solde_411_debut,
        "ventes_ttc_periode": ventes_ttc_periode,
        "solde_411_fin": solde_411_fin,
        "encaissements_ttc_theoriques": encaissements_ttc_theoriques,
        "encaissements_411_credits": encaissements_411_credits,
    }

    rates_buckets: Dict[float, dict] = {
        20.0: {"rate": 20.0, "label": "Taux normal 20 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        13.0: {"rate": 13.0, "label": "Taux Corse pétrole 13 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        10.0: {"rate": 10.0, "label": "Taux intermédiaire 10 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        8.5: {"rate": 8.5, "label": "Taux normal DOM 8,5 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        5.5: {"rate": 5.5, "label": "Taux réduit 5,5 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        2.1: {"rate": 2.1, "label": "Taux particulier 2,1 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        1.75: {"rate": 1.75, "label": "Taux particulier DOM 1,75 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        1.05: {"rate": 1.05, "label": "Taux super-réduit DOM 1,05 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        0.9: {"rate": 0.9, "label": "Taux super-réduit Corse 0,9 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
        0.0: {"rate": 0.0, "label": "Exonéré / Export / Intra 0 %", "base_ht": 0.0, "tva_theorique": 0.0, "tva_comptabilisee": 0.0},
    }

    def _ensure_bucket(rate_val: float) -> float:
        r_val = round(float(rate_val), 2)
        if r_val not in rates_buckets:
            rates_buckets[r_val] = {
                "rate": r_val,
                "label": f"Taux {r_val:g} %",
                "base_ht": 0.0,
                "tva_theorique": 0.0,
                "tva_comptabilisee": 0.0,
            }
        return r_val

    tva_collectee_total = 0.0
    tva_intracom_4452 = 0.0
    tva_attente_fae_44587 = 0.0
    tva_attente_fae_cumul = 0.0
    tva_ded_abs = 0.0
    tva_ded_immo = 0.0
    tva_declaree_4455 = 0.0
    tva_credit_44567 = 0.0
    tva_acomptes_44581 = 0.0
    excluded_unpaid_ca = 0.0
    retained_entries = 0
    collected_account_nums: set[str] = set()

    for e in all_fy_entries:
        is_ca3_liq = is_tva_liquidation_entry(e)
        in_period = start_dt <= e.ecriture_date <= end_dt

        # En mode DEBITS, seules les écritures de la période sont analysées
        if exig == "DEBITS":
            if not in_period:
                continue
            if is_ca3_liq:
                # 44551 déjà déclaré / soldes CA3 restent visibles dans tva_deja_declaree_4455 sans fausser la collectée/déductible
                for l in e.lines:
                    if str(l.account_num or "").startswith("4455"):
                        tva_declaree_4455 = round(tva_declaree_4455 + (float(l.credit or 0.0) - float(l.debit or 0.0)), 2)
                continue
        else:
            # Mode ENCAISSEMENTS (CGI art. 269-2-c) :
            if is_ca3_liq:
                if in_period:
                    for l in e.lines:
                        if str(l.account_num or "").startswith("4455"):
                            tva_declaree_4455 = round(tva_declaree_4455 + (float(l.credit or 0.0) - float(l.debit or 0.0)), 2)
                continue

            if e.journal_code == "VE":
                has_cash = any(str(l.account_num or "").startswith(("512", "53")) for l in e.lines)
                c411_lines = [l for l in e.lines if str(l.account_num or "").startswith("411")]
                enc_date: Optional[date] = None
                if has_cash:
                    enc_date = e.ecriture_date
                elif c411_lines and all(bool(str(l.ecriture_let or "").strip()) for l in c411_lines):
                    cand_dates: List[date] = []
                    for l in c411_lines:
                        let_code = str(l.ecriture_let or "").strip()
                        d_s = let_settlement_dates.get(let_code) or getattr(l, "date_let", None) or e.ecriture_date
                        cand_dates.append(d_s)
                    enc_date = max(cand_dates) if cand_dates else None

                if enc_date is None or not (start_dt <= enc_date <= end_dt):
                    if in_period:
                        excluded_unpaid_ca = round(
                            excluded_unpaid_ca + sum(max(0.0, float(l.credit or 0.0) - float(l.debit or 0.0)) for l in e.lines if str(l.account_num or "").startswith("70")),
                            2,
                        )
                    continue
            elif not in_period:
                continue

        retained_entries += 1
        entry_rev_rates: List[float] = []
        for l in e.lines:
            acc = str(l.account_num or "")
            if acc.startswith("70") or (acc.startswith(("71", "72", "75")) and l.tva_rate is not None and float(l.tva_rate) > 0):
                acc_obj = accounts_by_num.get(acc)
                r_rev = _infer_revenue_tva_rate(l, acc_obj)
                if r_rev not in entry_rev_rates:
                    entry_rev_rates.append(r_rev)

        for l in e.lines:
            acc = str(l.account_num or "")
            acc_obj = accounts_by_num.get(acc)
            if acc.startswith("70") or (acc.startswith(("71", "72", "75")) and l.tva_rate is not None and float(l.tva_rate) > 0):
                net_ht = round(float(l.credit or 0.0) - float(l.debit or 0.0), 2)
                rate = _ensure_bucket(_infer_revenue_tva_rate(l, acc_obj))
                rates_buckets[rate]["base_ht"] = round(rates_buckets[rate]["base_ht"] + net_ht, 2)
            elif acc.startswith("4457"):
                collected_account_nums.add(acc)
                net_tva = round(float(l.credit or 0.0) - float(l.debit or 0.0), 2)
                tva_collectee_total = round(tva_collectee_total + net_tva, 2)
                inferred = (
                    round(float(l.tva_rate), 2)
                    if l.tva_rate is not None
                    else _infer_tva_account_rate(acc, l.account_label or (acc_obj.label if acc_obj else ""))
                )
                if inferred is None and len(entry_rev_rates) == 1:
                    inferred = entry_rev_rates[0]
                rate = _ensure_bucket(inferred if inferred is not None else 20.0)
                rates_buckets[rate]["tva_comptabilisee"] = round(rates_buckets[rate]["tva_comptabilisee"] + net_tva, 2)
            elif acc.startswith("4452"):
                collected_account_nums.add(acc)
                tva_intracom_4452 = round(tva_intracom_4452 + (float(l.credit or 0.0) - float(l.debit or 0.0)), 2)
            elif acc.startswith("44587"):
                net_fae = round(float(l.credit or 0.0) - float(l.debit or 0.0), 2)
                tva_attente_fae_44587 = round(tva_attente_fae_44587 + net_fae, 2)
                tva_attente_fae_cumul = round(tva_attente_fae_cumul + net_fae, 2)
            elif acc.startswith("44562"):
                tva_ded_immo = round(tva_ded_immo + (float(l.debit or 0.0) - float(l.credit or 0.0)), 2)
            elif acc.startswith("44566") or acc.startswith("44564"):
                tva_ded_abs = round(tva_ded_abs + (float(l.debit or 0.0) - float(l.credit or 0.0)), 2)
            elif acc.startswith("44567"):
                tva_credit_44567 = round(tva_credit_44567 + (float(l.debit or 0.0) - float(l.credit or 0.0)), 2)
            elif acc.startswith("44581"):
                tva_acomptes_44581 = round(tva_acomptes_44581 + (float(l.debit or 0.0) - float(l.credit or 0.0)), 2)
            elif acc.startswith("4455"):
                tva_declaree_4455 = round(tva_declaree_4455 + (float(l.credit or 0.0) - float(l.debit or 0.0)), 2)

    by_rate = []
    total_base = 0.0
    total_theo = 0.0
    for r_key in sorted(rates_buckets.keys(), reverse=True):
        b = rates_buckets[r_key]
        theo = round(b["base_ht"] * r_key / 100.0, 2)
        ecart = round(b["tva_comptabilisee"] - theo, 2)
        b["tva_theorique"] = theo
        b["ecart"] = ecart
        total_base = round(total_base + b["base_ht"], 2)
        total_theo = round(total_theo + theo, 2)
        if abs(b["base_ht"]) > 0.01 or abs(b["tva_comptabilisee"]) > 0.01 or r_key == 20.0:
            by_rate.append(b)

    tva_brute_totale = round(tva_collectee_total + tva_intracom_4452, 2)
    tva_ded_total = round(tva_ded_abs + tva_ded_immo + max(0.0, tva_credit_44567) + max(0.0, tva_acomptes_44581), 2)
    tva_nette = round(tva_brute_totale - tva_ded_total, 2)
    ecart_global = round((tva_collectee_total + tva_attente_fae_cumul) - total_theo, 2)

    locks = (
        db.query(TvaPeriodLock)
        .filter(TvaPeriodLock.company_id == company_id, TvaPeriodLock.fiscal_year_id == fiscal_year_id)
        .order_by(TvaPeriodLock.start_date.asc())
        .all()
    )
    active_lock = next((lk for lk in locks if lk.period_code == period_code.upper()), None)

    return {
        "period_code": period_code.upper(),
        "period_label": period_label,
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "exigibilite": exig,
        "excluded_unpaid_ca": round(excluded_unpaid_ca, 2),
        "cadrage_encaissements_411": cadrage_encaissements_411,
        "entries_count": retained_entries,
        "collected_account_nums": sorted(collected_account_nums),
        "by_rate": by_rate,
        "totals": {
            "ca_ht": total_base,
            "tva_theorique": total_theo,
            "tva_collectee": tva_collectee_total,
            "tva_intracom_due_4452": tva_intracom_4452,
            "tva_brute_totale": tva_brute_totale,
            "tva_attente_fae_44587": tva_attente_fae_44587,
            "ecart_collectee": ecart_global,
            "tva_deductible_abs": tva_ded_abs,
            "tva_deductible_immo": tva_ded_immo,
            "credit_tva_reporte": tva_credit_44567,
            "acomptes_ca12_44581": tva_acomptes_44581,
            "tva_deductible_totale": tva_ded_total,
            "tva_nette_a_payer": max(0.0, tva_nette),
            "credit_tva_degage": abs(min(0.0, tva_nette)),
            "tva_deja_declaree_4455": tva_declaree_4455,
            "tva_collectee_arrondie_euro": _round_euro_half_up(tva_collectee_total),
            "tva_deductible_arrondie_euro": _round_euro_half_up(tva_ded_total),
            "tva_nette_a_payer_arrondie_euro": max(0, _round_euro_half_up(max(0.0, tva_nette))),
            "credit_tva_arrondi_euro": max(0, _round_euro_half_up(abs(min(0.0, tva_nette)))),
        },
        "is_locked": active_lock is not None,
        "active_lock": {
            "id": active_lock.id,
            "period_code": active_lock.period_code,
            "locked_by": active_lock.locked_by,
            "locked_at": active_lock.locked_at.isoformat() if active_lock.locked_at else None,
        }
        if active_lock
        else None,
        "locks": [
            {
                "id": lk.id,
                "period_code": lk.period_code,
                "start_date": lk.start_date.isoformat(),
                "end_date": lk.end_date.isoformat(),
                "exigibilite": lk.exigibilite,
                "tva_collectee": lk.tva_collectee,
                "tva_deductible": lk.tva_deductible,
                "tva_nette": lk.tva_nette,
                "locked_by": lk.locked_by,
                "locked_at": lk.locked_at.isoformat() if lk.locked_at else None,
            }
            for lk in locks
        ],
    }


def lock_tva_period(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    period_code: str,
    exigibilite: str = "DEBITS",
    actor: str = "Cabinet",
) -> dict:
    existing = (
        db.query(TvaPeriodLock)
        .filter(
            TvaPeriodLock.company_id == company_id,
            TvaPeriodLock.fiscal_year_id == fiscal_year_id,
            TvaPeriodLock.period_code == period_code.upper(),
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail=f"La période TVA {period_code.upper()} est déjà verrouillée.")

    calc = compute_periodic_tva_cadrage(db, company_id, fiscal_year_id, period_code, exigibilite)
    lock = TvaPeriodLock(
        company_id=company_id,
        fiscal_year_id=fiscal_year_id,
        period_code=calc["period_code"],
        start_date=date.fromisoformat(calc["start_date"]),
        end_date=date.fromisoformat(calc["end_date"]),
        exigibilite=calc["exigibilite"],
        tva_collectee=calc["totals"]["tva_collectee"],
        tva_deductible=calc["totals"]["tva_deductible_totale"],
        tva_nette=round(calc["totals"]["tva_collectee"] - calc["totals"]["tva_deductible_totale"], 2),
        locked_by=actor,
    )
    db.add(lock)
    db.flush()
    append_audit_block(
        db,
        company_id,
        event_type="TVA_PERIOD_LOCKED",
        reference=f"TVA-{calc['period_code']}",
        payload={"period_code": calc["period_code"], "tva_nette": lock.tva_nette, "exigibilite": lock.exigibilite},
        actor_name=actor,
    )
    db.commit()
    db.refresh(lock)
    return {
        "id": lock.id,
        "period_code": lock.period_code,
        "message": f"Période TVA {lock.period_code} verrouillée : toute modification rétroactive est désormais bloquée.",
    }


def unlock_tva_period(
    db: Session,
    company_id: int,
    lock_id: int,
    actor: str = "Cabinet",
    role: Optional[str] = None,
) -> dict:
    if role is not None and str(role).strip():
        role_u = str(role).strip().upper()
        if role_u not in ("EXPERT_COMPTABLE", "EC", "ADMIN", "ASSOCIE", "SIGNATAIRE"):
            raise HTTPException(
                status_code=403,
                detail="Droits insuffisants : seul l'Expert-Comptable peut déverrouiller une période TVA clôturée.",
            )
    lock = db.query(TvaPeriodLock).filter(TvaPeriodLock.id == lock_id, TvaPeriodLock.company_id == company_id).first()
    if not lock:
        raise HTTPException(status_code=404, detail="Verrou TVA introuvable.")
    code = lock.period_code
    db.delete(lock)
    append_audit_block(
        db,
        company_id,
        event_type="TVA_PERIOD_UNLOCKED",
        reference=f"TVA-{code}",
        payload={"period_code": code},
        actor_name=actor,
    )
    db.commit()
    return {"status": "unlocked", "period_code": code}


# ---------------------------------------------------------------------------
# Seuil de signification (Materiality) par dossier
# ---------------------------------------------------------------------------

def get_or_create_revision_settings(db: Session, company_id: int) -> CompanyRevisionSetting:
    s = db.query(CompanyRevisionSetting).filter(CompanyRevisionSetting.company_id == company_id).first()
    if not s:
        s = CompanyRevisionSetting(company_id=company_id, materiality_amount=500.0, materiality_pct_ca=1.0)
        db.add(s)
        db.commit()
        db.refresh(s)
    return s


# ---------------------------------------------------------------------------
# Cut-off Prorata Temporis + Extourne Automatique N+1 (Pennylane)
# ---------------------------------------------------------------------------

def _next_fiscal_year_bounds(fy: FiscalYear) -> Tuple[date, date]:
    next_start = fy.end_date + timedelta(days=1)
    try:
        next_end = next_start.replace(year=next_start.year + 1) - timedelta(days=1)
    except ValueError:
        next_end = date(next_start.year + 1, next_start.month, next_start.day - 1) - timedelta(days=1)
    return next_start, next_end


def generate_cutoff_prorata_with_extourne(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    cutoff_type: str,  # CCA | PCA | FNP | FAE
    base_account: str,
    label: str,
    total_amount_ht: float,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
    tva_rate: float = 0.0,
    auto_extourne_n1: bool = True,
    comp_aux_num: Optional[str] = None,
    comp_aux_lib: Optional[str] = None,
    actor: str = "Cabinet",
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")

    ct = (cutoff_type or "").strip().upper()
    if ct not in ("CCA", "PCA", "FNP", "FAE"):
        raise HTTPException(status_code=400, detail="Type de cut-off invalide (CCA, PCA, FNP, FAE).")

    base_acc = (base_account or "").strip()
    if not base_acc:
        raise HTTPException(status_code=400, detail="Le compte comptable est obligatoire.")
    if ct in ("CCA", "FNP") and not base_acc.startswith(("6", "2")):
        raise HTTPException(status_code=400, detail=f"Pour une {ct}, le compte doit être un compte de charges (6xx) ou d'immobilisation (2xx).")
    if ct in ("PCA", "FAE") and not base_acc.startswith("7"):
        raise HTTPException(status_code=400, detail=f"Pour une {ct}, le compte doit être un compte de produits (7xx).")

    # Calcul prorata temporis exact pour CCA/PCA si période fournie
    prorata_days_total = 0
    prorata_days_n1 = 0
    cutoff_ht = round(float(total_amount_ht), 2)
    if ct in ("CCA", "PCA") and (period_start or period_end):
        if not (period_start and period_end):
            raise HTTPException(status_code=400, detail="Les deux dates (début et fin) sont requises pour un prorata CCA/PCA.")
        if period_end <= period_start:
            raise HTTPException(status_code=400, detail="La date de fin de période doit être strictement postérieure à la date de début.")
        prorata_days_total = (period_end - period_start).days + 1
        if period_end > fy.end_date:
            start_n1 = max(period_start, fy.end_date + timedelta(days=1))
            prorata_days_n1 = max(0, (period_end - start_n1).days + 1)
            cutoff_ht = round(total_amount_ht * (prorata_days_n1 / prorata_days_total), 2)
        else:
            raise HTTPException(
                status_code=400,
                detail="La date de fin de période est antérieure à la clôture : aucun prorata à constater d'avance sur N+1.",
            )

    if cutoff_ht <= 0:
        raise HTTPException(status_code=400, detail="Le montant HT de régularisation doit être positif.")

    tva_rate_clean = round(float(tva_rate or 0.0), 2)
    tva = round(cutoff_ht * (tva_rate_clean / 100.0), 2) if ct in ("FNP", "FAE") else 0.0
    ttc = round(cutoff_ht + tva, 2)

    _ensure_acc(db, company_id, base_acc, f"Compte {base_acc}", "CHARGES" if base_acc.startswith("6") else "PRODUITS")
    aux_num = (comp_aux_num or "").strip()
    aux_lib = (comp_aux_lib or "").strip()

    if ct == "CCA":
        _ensure_acc(db, company_id, "486000", "Charges constatées d'avance", "TIERS")
        lines = [
            {"account_num": "486000", "line_label": f"CCA — {label}", "debit": cutoff_ht, "credit": 0.0},
            {"account_num": base_acc, "line_label": f"CCA — {label}", "debit": 0.0, "credit": cutoff_ht},
        ]
    elif ct == "PCA":
        _ensure_acc(db, company_id, "487000", "Produits constatés d'avance", "TIERS")
        lines = [
            {"account_num": base_acc, "line_label": f"PCA — {label}", "debit": cutoff_ht, "credit": 0.0},
            {"account_num": "487000", "line_label": f"PCA — {label}", "debit": 0.0, "credit": cutoff_ht},
        ]
    elif ct == "FNP":
        _ensure_acc(db, company_id, "408100", "Fournisseurs — Factures non parvenues", "TIERS")
        lines = [{"account_num": base_acc, "line_label": f"FNP — {label}", "debit": cutoff_ht, "credit": 0.0}]
        if tva > 0:
            _ensure_acc(db, company_id, "445860", "TVA sur factures non parvenues", "TIERS")
            lines.append({"account_num": "445860", "line_label": f"TVA FNP — {label}", "debit": tva, "credit": 0.0, "tva_rate": tva_rate_clean})
        lines.append({"account_num": "408100", "comp_aux_num": aux_num, "comp_aux_lib": aux_lib, "line_label": f"FNP — {label}", "debit": 0.0, "credit": ttc})
    else:  # FAE
        _ensure_acc(db, company_id, "418100", "Clients — Produits non encore facturés", "TIERS")
        lines = [
            {"account_num": "418100", "comp_aux_num": aux_num, "comp_aux_lib": aux_lib, "line_label": f"FAE — {label}", "debit": ttc, "credit": 0.0},
            {"account_num": base_acc, "line_label": f"FAE — {label}", "debit": 0.0, "credit": cutoff_ht, "tva_rate": tva_rate_clean},
        ]
        if tva > 0:
            _ensure_acc(db, company_id, "445870", "TVA sur factures à établir", "TIERS")
            lines.append({"account_num": "445870", "line_label": f"TVA FAE — {label}", "debit": 0.0, "credit": tva, "tva_rate": tva_rate_clean})

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fy.id,
            journal_code="OD",
            ecriture_date=fy.end_date,
            piece_ref=f"{ct}-{fy.millesime}",
            piece_date=fy.end_date,
            label=f"OD Cut-Off {ct} — {label}",
            validate_immediately=False,
            source="REVISION_CUTOFF",
            lines=lines,
        ),
    )
    append_audit_block(
        db=db,
        company_id=company_id,
        event_type="REVISION_CUTOFF",
        reference=entry.ecriture_num,
        payload={
            "cutoff_type": ct,
            "base_account": base_acc,
            "cutoff_ht": cutoff_ht,
            "tva": tva,
            "auto_extourne_n1": bool(auto_extourne_n1),
        },
        actor_name=actor,
    )

    extourne_num = None
    next_fy_label = None
    extourne_date = None
    if auto_extourne_n1:
        next_start, next_end = _next_fiscal_year_bounds(fy)
        next_fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.company_id == company_id, FiscalYear.start_date == next_start)
            .first()
        )
        if not next_fy and fy.start_date.month == 1:
            next_fy = (
                db.query(FiscalYear)
                .filter(FiscalYear.company_id == company_id, FiscalYear.millesime == next_end.year)
                .first()
            )
        if not next_fy:
            next_fy = FiscalYear(
                company_id=company_id,
                label=f"Exercice {next_end.year}",
                millesime=next_end.year,
                start_date=next_start,
                end_date=next_end,
                is_closed=False,
                pcg_version=get_millesime(next_end.year)["pcg_version"],
            )
            db.add(next_fy)
            db.flush()

        reversed_lines = [
            {
                "account_num": l["account_num"],
                "comp_aux_num": l.get("comp_aux_num") or "",
                "comp_aux_lib": l.get("comp_aux_lib") or "",
                "line_label": f"Extourne {l['line_label']}",
                "debit": l["credit"],
                "credit": l["debit"],
                "tva_rate": l.get("tva_rate"),
            }
            for l in lines
        ]
        ext_entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=next_fy.id,
                journal_code="OD",
                ecriture_date=next_fy.start_date,
                piece_ref=f"EXT-{ct}-{fy.millesime}-{entry.ecriture_num}",
                piece_date=next_fy.start_date,
                label=f"Extourne auto {ct} N-1 — {label}",
                validate_immediately=False,
                source="REVISION_CUTOFF_EXTOURNE",
                lines=reversed_lines,
            ),
        )
        extourne_num = ext_entry.ecriture_num
        next_fy_label = next_fy.label
        extourne_date = next_fy.start_date.isoformat()

    db.commit()
    return {
        "cutoff_type": ct,
        "ecriture_num": entry.ecriture_num,
        "cutoff_ht": cutoff_ht,
        "tva": tva,
        "prorata_days_total": prorata_days_total,
        "prorata_days_n1": prorata_days_n1,
        "extourne_ecriture_num": extourne_num,
        "extourne_date": extourne_date,
        "next_fiscal_year_label": next_fy_label,
    }


_MONTH_NAMES_FR = {
    1: r"janvier|janv",
    2: r"f[ée]vrier|f[ée]v",
    3: r"mars",
    4: r"avril|avr",
    5: r"mai",
    6: r"juin",
    7: r"juillet|juil",
    8: r"ao[ûu]t",
    9: r"septembre|sept",
    10: r"octobre|oct",
    11: r"novembre|nov",
    12: r"d[ée]cembre|d[ée]c",
}


def _add_months(d: date, months: int) -> date:
    total = (d.year * 12 + (d.month - 1)) + months
    ny = total // 12
    nm = (total % 12) + 1
    nd = min(d.day, calendar.monthrange(ny, nm)[1])
    return date(ny, nm, nd)


def _extract_text_for_entry(entry: JournalEntry, line: EntryLine, ged_by_entry: Dict[int, str]) -> str:
    parts = [entry.label or "", line.line_label or "", entry.piece_ref or ""]
    if entry.id in ged_by_entry:
        parts.append(ged_by_entry[entry.id])
    return " | ".join(p.strip() for p in parts if p and p.strip())


def _parse_date_token(tok: str) -> Optional[date]:
    s = tok.strip()
    try:
        if "/" in s:
            dd, mm_, yyyy = s.split("/")
            return date(int(yyyy), int(mm_), int(dd))
        if "-" in s and len(s) == 10 and s[4] == "-":
            yyyy, mm_, dd = s.split("-")
            return date(int(yyyy), int(mm_), int(dd))
    except ValueError:
        return None
    return None


def _extract_explicit_date_range(text: str) -> Optional[Tuple[date, date]]:
    if not text:
        return None
    sep = r"(?:\s*(?:au|[àa]|->|→|-)\s*)"
    pat_fr = re.compile(rf"(\d{{2}}/\d{{2}}/20\d{{2}}){sep}(\d{{2}}/\d{{2}}/20\d{{2}})")
    pat_iso = re.compile(rf"(20\d{{2}}-\d{{2}}-\d{{2}}){sep}(20\d{{2}}-\d{{2}}-\d{{2}})")
    for pat in (pat_fr, pat_iso):
        for m in pat.finditer(text):
            d1 = _parse_date_token(m.group(1))
            d2 = _parse_date_token(m.group(2))
            if d1 and d2 and d2 > d1:
                return d1, d2
    return None


def _extract_year_span(text: str, fy_end: date) -> Optional[Tuple[int, int]]:
    if not text:
        return None
    for m in re.finditer(r"(?<!\d)(20\d{2})\s*[-/]\s*(20\d{2})(?!\d)", text):
        y1, y2 = int(m.group(1)), int(m.group(2))
        if y2 == y1 + 1 and y2 > fy_end.year:
            return y1, y2
    return None


def _infer_entry_tva_rate_for_side(entry: JournalEntry, is_purchase: bool) -> float:
    base_prefix = ("6", "2") if is_purchase else ("7",)
    tva_prefix = "4456" if is_purchase else "4457"
    base_amt = 0.0
    tva_amt = 0.0
    for ln in entry.lines or []:
        acc = str(ln.account_num or "")
        if acc.startswith(base_prefix):
            if ln.tva_rate is not None and float(ln.tva_rate) >= 0:
                return _snap_tva_rate(float(ln.tva_rate))
            base_amt += (float(ln.debit or 0.0) - float(ln.credit or 0.0)) if is_purchase else (float(ln.credit or 0.0) - float(ln.debit or 0.0))
        elif acc.startswith(tva_prefix):
            if ln.tva_rate is not None and float(ln.tva_rate) >= 0:
                return _snap_tva_rate(float(ln.tva_rate))
            tva_amt += (float(ln.debit or 0.0) - float(ln.credit or 0.0)) if is_purchase else (float(ln.credit or 0.0) - float(ln.debit or 0.0))
    if base_amt > 0.01 and tva_amt >= 0.0:
        return _snap_tva_rate((tva_amt / base_amt) * 100.0)
    return 20.0


def _build_already_booked_cutoff_map(db: Session, company_id: int, fiscal_year_id: int) -> Tuple[Dict[Tuple[str, str], float], set[str]]:
    cutoff_entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
        )
        .all()
    )
    booked_ht: Dict[Tuple[str, str], float] = {}
    booked_refs: set[str] = set()
    for e in cutoff_entries:
        is_cut_src = e.source in ("REVISION_CUTOFF", "CUTOFF")
        line_accs = [str(l.account_num or "") for l in e.lines or []]
        has_cut_acc = any(a.startswith(("486", "487", "4081", "4181")) for a in line_accs)
        if not is_cut_src and not (e.journal_code == "OD" and has_cut_acc):
            continue
        if e.source == "REVISION_CUTOFF_EXTOURNE":
            continue

        ctype = None
        if any(a.startswith("486") for a in line_accs):
            ctype = "CCA"
        elif any(a.startswith("487") for a in line_accs):
            ctype = "PCA"
        elif any(a.startswith("4081") for a in line_accs):
            ctype = "FNP"
        elif any(a.startswith("4181") for a in line_accs):
            ctype = "FAE"
        if not ctype:
            continue

        for ln in e.lines or []:
            acc = str(ln.account_num or "")
            amt = round(abs(float(ln.debit or 0.0) - float(ln.credit or 0.0)), 2)
            if amt <= 0.01:
                continue
            if ctype in ("CCA", "FNP") and acc.startswith(("6", "2")):
                booked_ht[(ctype, acc)] = round(booked_ht.get((ctype, acc), 0.0) + amt, 2)
            elif ctype in ("PCA", "FAE") and acc.startswith("7"):
                booked_ht[(ctype, acc)] = round(booked_ht.get((ctype, acc), 0.0) + amt, 2)
        if e.label:
            booked_refs.add(e.label.upper())
        if e.piece_ref:
            booked_refs.add(e.piece_ref.upper())
    return booked_ht, booked_refs


def compute_cutoff_proposals(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """
    Détecte automatiquement les factures et écritures nécessitant une régularisation Cut-Off
    (CCA 486 / PCA 487 / FNP 4081 / FAE 4181) conformément au principe d'indépendance des exercices
    (PCG art. 512-4, Code de commerce art. L.123-21).
    """
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice comptable introuvable.")

    # Textes OCR GED rattachés aux écritures
    ged_by_entry: Dict[int, str] = {}
    ged_rows = (
        db.query(GedDocument)
        .filter(GedDocument.company_id == company_id, GedDocument.linked_entry_id.isnot(None))
        .all()
    )
    for gd in ged_rows:
        if gd.linked_entry_id:
            extra = [gd.filename or ""]
            if gd.ocr_summary:
                try:
                    parsed = json.loads(gd.ocr_summary)
                    if isinstance(parsed, dict):
                        for k in ("label", "description", "raw_text", "text", "notes", "period", "invoice_ref"):
                            if parsed.get(k):
                                extra.append(str(parsed[k]))
                    else:
                        extra.append(str(gd.ocr_summary))
                except Exception:
                    extra.append(str(gd.ocr_summary))
            ged_by_entry[int(gd.linked_entry_id)] = " ".join(extra)

    already_booked_map, booked_refs = _build_already_booked_cutoff_map(db, company_id, fiscal_year_id)

    entries_n = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fy.id,
        )
        .all()
    )

    raw_proposals: List[dict] = []
    seen_dedup: set[Tuple[str, str, str, float]] = set()
    cca_periodic_prefixes = ("613", "615", "616", "618", "626", "628", "651")
    pca_periodic_prefixes = ("706", "708")

    # 1. Détection CCA (486) et PCA (487) sur l'exercice N
    for e in entries_n:
        if (e.journal_code or "").upper() in ("AN", "OD") or e.source in ("REVISION_CUTOFF", "REVISION_CUTOFF_EXTOURNE", "CUTOFF"):
            continue
        inv_date = min(e.piece_date, e.ecriture_date) if e.piece_date else e.ecriture_date
        party_name = ""
        for ln in e.lines or []:
            if (ln.comp_aux_lib or "").strip():
                party_name = ln.comp_aux_lib.strip()
                break

        for ln in e.lines or []:
            acc = str(ln.account_num or "")
            is_cca = acc.startswith("6") and float(ln.debit or 0.0) - float(ln.credit or 0.0) > 10.0
            is_pca = acc.startswith("7") and float(ln.credit or 0.0) - float(ln.debit or 0.0) > 10.0
            if not (is_cca or is_pca):
                continue

            ctype = "CCA" if is_cca else "PCA"
            total_ht = round(
                (float(ln.debit or 0.0) - float(ln.credit or 0.0)) if is_cca else (float(ln.credit or 0.0) - float(ln.debit or 0.0)),
                2,
            )
            text = _extract_text_for_entry(e, ln, ged_by_entry)
            low = text.lower()

            p_start: Optional[date] = None
            p_end: Optional[date] = None
            confidence = "HAUTE"
            reason = ""

            explicit = _extract_explicit_date_range(text)
            if explicit:
                d1, d2 = explicit
                if d2 > fy.end_date:
                    p_start, p_end = d1, d2
                    reason = f"Période explicite {d1:%d/%m/%Y} → {d2:%d/%m/%Y}"
            else:
                yspan = _extract_year_span(text, fy.end_date)
                if yspan:
                    p_start = inv_date
                    p_end = _add_months(inv_date, 12) - timedelta(days=1)
                    if p_end > fy.end_date:
                        reason = f"Libellé à cheval ({yspan[0]}-{yspan[1]})"
                    else:
                        p_start = p_end = None
                elif (is_cca and acc.startswith(cca_periodic_prefixes)) or (is_pca and acc.startswith(pca_periodic_prefixes)):
                    months_span = 0
                    dur_lbl = ""
                    if re.search(r"\b(annuel(?:le)?|12\s*mois|1\s*an)\b", low):
                        months_span, dur_lbl = 12, "annuelle"
                    elif re.search(r"\b(semestriel(?:le)?|6\s*mois)\b", low):
                        months_span, dur_lbl = 6, "semestrielle"
                    elif re.search(r"\b(trimestriel(?:le)?|3\s*mois)\b", low):
                        months_span, dur_lbl = 3, "trimestrielle"
                    if months_span > 0:
                        cand_end = _add_months(inv_date, months_span) - timedelta(days=1)
                        if cand_end > fy.end_date:
                            p_start, p_end = inv_date, cand_end
                            confidence = "MOYENNE"
                            reason = f"Facture périodique ({dur_lbl}) dépassant la clôture"

            if not (p_start and p_end and p_end > fy.end_date and p_end > p_start):
                continue

            days_total = (p_end - p_start).days + 1
            start_n1 = max(p_start, fy.end_date + timedelta(days=1))
            days_n1 = max(0, (p_end - start_n1).days + 1)
            cutoff_ht = round(total_ht * (days_n1 / days_total), 2)
            if cutoff_ht < 10.0:
                continue

            pref = (e.piece_ref or e.ecriture_num or "").strip()
            dedup_key = (ctype, acc, pref.upper(), total_ht)
            if dedup_key in seen_dedup:
                continue
            seen_dedup.add(dedup_key)

            raw_proposals.append({
                "id": f"{ctype}-{e.id}-{ln.id}",
                "cutoff_type": ctype,
                "base_account": acc,
                "piece_ref": pref,
                "ecriture_num": e.ecriture_num,
                "entry_date": inv_date.isoformat(),
                "third_party": party_name,
                "label": (ln.line_label or e.label or "").strip(),
                "total_amount_ht": total_ht,
                "cutoff_ht": cutoff_ht,
                "tva_rate": 0.0,
                "tva_amount": 0.0,
                "cutoff_ttc": cutoff_ht,
                "period_start": p_start.isoformat(),
                "period_end": p_end.isoformat(),
                "prorata_days_n1": days_n1,
                "prorata_days_total": days_total,
                "confidence": confidence,
                "reason": reason,
            })

    # 2. Détection FNP (4081) et FAE (4181) via factures comptabilisées début N+1 rattachées à N
    next_start, _ = _next_fiscal_year_bounds(fy)
    next_fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.start_date == next_start)
        .first()
    )
    if not next_fy and fy.start_date.month == 1:
        next_fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.company_id == company_id, FiscalYear.millesime == fy.millesime + 1)
            .first()
        )
    if next_fy:
        win_end = next_fy.start_date + timedelta(days=90)
        entries_n1 = (
            db.query(JournalEntry)
            .filter(
                JournalEntry.company_id == company_id,
                JournalEntry.fiscal_year_id == next_fy.id,
                JournalEntry.ecriture_date <= win_end,
            )
            .all()
        )
        m_pat = _MONTH_NAMES_FR.get(fy.end_date.month, "")
        end_yr = fy.end_date.year
        closing_ref_pat = re.compile(
            rf"(?:\b(?:exercice|cl[ôo]ture|bilan|t4|q4)\s*[-/]?\s*{end_yr}\b|\b(?:{m_pat})\s*{end_yr}\b|\b{fy.end_date.month:02d}/{end_yr}\b)",
            re.IGNORECASE,
        )
        for e in entries_n1:
            if (e.journal_code or "").upper() in ("AN", "OD") or e.source in ("REVISION_CUTOFF", "REVISION_CUTOFF_EXTOURNE", "CUTOFF"):
                continue
            party_name = ""
            for ln in e.lines or []:
                if (ln.comp_aux_lib or "").strip():
                    party_name = ln.comp_aux_lib.strip()
                    break
            for ln in e.lines or []:
                acc = str(ln.account_num or "")
                is_fnp = acc.startswith("6") and float(ln.debit or 0.0) - float(ln.credit or 0.0) > 10.0
                is_fae = acc.startswith("7") and float(ln.credit or 0.0) - float(ln.debit or 0.0) > 10.0
                if not (is_fnp or is_fae):
                    continue
                ctype = "FNP" if is_fnp else "FAE"
                total_ht = round(
                    (float(ln.debit or 0.0) - float(ln.credit or 0.0)) if is_fnp else (float(ln.credit or 0.0) - float(ln.debit or 0.0)),
                    2,
                )
                text = _extract_text_for_entry(e, ln, ged_by_entry)
                explicit = _extract_explicit_date_range(text)
                cutoff_ht = 0.0
                reason = ""
                if explicit and explicit[0] <= fy.end_date:
                    d1, d2 = explicit
                    if d2 <= fy.end_date:
                        cutoff_ht = total_ht
                        reason = f"Facture N+1 sur période N ({d1:%d/%m/%Y} → {d2:%d/%m/%Y})"
                    else:
                        days_tot = (d2 - d1).days + 1
                        start_n = max(d1, fy.start_date)
                        days_n = max(0, (fy.end_date - start_n).days + 1)
                        cutoff_ht = round(total_ht * (days_n / days_tot), 2)
                        reason = f"Facture N+1 à cheval ({d1:%d/%m/%Y} → {d2:%d/%m/%Y})"
                elif closing_ref_pat.search(text):
                    cutoff_ht = total_ht
                    reason = f"Facture saisie en N+1 rattachée à l'exercice {end_yr}"

                if cutoff_ht < 10.0:
                    continue

                pref = (e.piece_ref or e.ecriture_num or "").strip()
                dedup_key = (ctype, acc, pref.upper(), total_ht)
                if dedup_key in seen_dedup:
                    continue
                seen_dedup.add(dedup_key)

                tva_rate = _infer_entry_tva_rate_for_side(e, is_purchase=is_fnp)
                tva_amt = round(cutoff_ht * tva_rate / 100.0, 2)
                raw_proposals.append({
                    "id": f"{ctype}-{e.id}-{ln.id}",
                    "cutoff_type": ctype,
                    "base_account": acc,
                    "piece_ref": pref,
                    "ecriture_num": e.ecriture_num,
                    "entry_date": e.ecriture_date.isoformat(),
                    "third_party": party_name,
                    "label": (ln.line_label or e.label or "").strip(),
                    "total_amount_ht": cutoff_ht,
                    "cutoff_ht": cutoff_ht,
                    "tva_rate": tva_rate,
                    "tva_amount": tva_amt,
                    "cutoff_ttc": round(cutoff_ht + tva_amt, 2),
                    "period_start": None,
                    "period_end": None,
                    "prorata_days_n1": 0,
                    "prorata_days_total": 0,
                    "confidence": "HAUTE",
                    "reason": reason,
                })

    # 3. Détection FNP / FAE par rupture de récurrence mensuelle ou trimestrielle en fin d'exercice N
    fy_months: List[Tuple[int, int]] = []
    cur_m = date(fy.start_date.year, fy.start_date.month, 1)
    end_m = date(fy.end_date.year, fy.end_date.month, 1)
    while cur_m <= end_m and len(fy_months) < 24:
        fy_months.append((cur_m.year, cur_m.month))
        cur_m = _add_months(cur_m, 1)

    fnp_rec_prefixes = ("6061", "6063", "613", "615", "6226", "626", "651")
    fae_rec_prefixes = ("706", "708")
    rec_groups: Dict[Tuple[str, str, str], dict] = {}
    rec_entry_dedup: set[Tuple[str, str, str, str, float]] = set()

    for e in entries_n:
        if (e.journal_code or "").upper() not in ("AC", "VE", "ACH", "VTE"):
            continue
        if e.source in ("REVISION_CUTOFF", "REVISION_CUTOFF_EXTOURNE", "CUTOFF"):
            continue
        for ln in e.lines or []:
            acc = str(ln.account_num or "")
            is_fnp = acc.startswith(fnp_rec_prefixes) and float(ln.debit or 0.0) - float(ln.credit or 0.0) > 10.0
            is_fae = acc.startswith(fae_rec_prefixes) and float(ln.credit or 0.0) - float(ln.debit or 0.0) > 10.0
            if not (is_fnp or is_fae):
                continue
            ctype = "FNP" if is_fnp else "FAE"
            amt = round(
                (float(ln.debit or 0.0) - float(ln.credit or 0.0)) if is_fnp else (float(ln.credit or 0.0) - float(ln.debit or 0.0)),
                2,
            )
            pkey, plbl = _party_key_for_line(ln)
            pref = (e.piece_ref or e.ecriture_num or "").strip().upper()
            ed_key = (ctype, acc, pkey, pref, amt)
            if ed_key in rec_entry_dedup:
                continue
            rec_entry_dedup.add(ed_key)
            grp = rec_groups.setdefault(
                (ctype, acc, pkey),
                {"third_party": plbl, "by_ym": {}, "tva_rate": _infer_entry_tva_rate_for_side(e, is_purchase=is_fnp)},
            )
            ym = (e.ecriture_date.year, e.ecriture_date.month)
            grp["by_ym"][ym] = round(grp["by_ym"].get(ym, 0.0) + amt, 2)
            grp["last_date"] = max(grp.get("last_date", e.ecriture_date), e.ecriture_date)

    if fy_months:
        last_ym = fy_months[-1]
        for (ctype, acc, pkey), grp in rec_groups.items():
            by_ym: Dict[Tuple[int, int], float] = grp["by_ym"]
            amts = [v for v in by_ym.values() if v > 0]
            if not amts:
                continue
            mean_amt = sum(amts) / len(amts)
            max_rel_spread = max(abs(a - mean_amt) / mean_amt for a in amts) if mean_amt > 0 else 1.0
            miss_count = 0
            reason = ""
            est_unit = round(mean_amt, 2)

            if 6 <= len(by_ym) <= len(fy_months) - 1 and last_ym not in by_ym and max_rel_spread <= 0.35:
                for ym in reversed(fy_months):
                    if ym not in by_ym and miss_count < 2:
                        miss_count += 1
                    else:
                        break
                last_ym_key = max(by_ym.keys())
                est_unit = round(by_ym[last_ym_key], 2)
                reason = f"Récurrence mensuelle ({len(by_ym)}/{len(fy_months)} mois comptabilisés — fin d'exercice manquante)"
            elif len(fy_months) == 12 and len(by_ym) == 3 and max_rel_spread <= 0.15:
                q_present = {fy_months.index(ym) // 3 for ym in by_ym if ym in fy_months}
                if q_present == {0, 1, 2}:
                    miss_count = 1
                    est_unit = round(mean_amt, 2)
                    reason = "Récurrence trimestrielle (T1–T3 comptabilisés — T4 manquant à la clôture)"

            if miss_count <= 0:
                continue

            cutoff_ht = round(est_unit * miss_count, 2)
            if cutoff_ht < 10.0:
                continue

            # Évite doublon si déjà proposé via N+1 sur le même compte et même montant
            if any(p["cutoff_type"] == ctype and p["base_account"] == acc and abs(p["cutoff_ht"] - cutoff_ht) <= 1.0 for p in raw_proposals):
                continue

            tva_rate = float(grp.get("tva_rate", 20.0))
            tva_amt = round(cutoff_ht * tva_rate / 100.0, 2)
            tp = str(grp.get("third_party") or acc)
            raw_proposals.append({
                "id": f"REC-{ctype}-{acc}-{pkey}",
                "cutoff_type": ctype,
                "base_account": acc,
                "piece_ref": f"REC-{fy.millesime}",
                "ecriture_num": "Récurrence",
                "entry_date": grp["last_date"].isoformat(),
                "third_party": tp,
                "label": f"{ctype} estimée — {tp}" if tp != acc else f"{ctype} récurrence {acc}",
                "total_amount_ht": cutoff_ht,
                "cutoff_ht": cutoff_ht,
                "tva_rate": tva_rate,
                "tva_amount": tva_amt,
                "cutoff_ttc": round(cutoff_ht + tva_amt, 2),
                "period_start": None,
                "period_end": None,
                "prorata_days_n1": 0,
                "prorata_days_total": 0,
                "confidence": "MOYENNE",
                "reason": reason,
            })

    # Application anti-doublon DEJA_TRAITE vs OD de cut-off déjà passées sur N
    proposals: List[dict] = []
    remaining_booked = dict(already_booked_map)
    for item in raw_proposals:
        key = (item["cutoff_type"], item["base_account"])
        avail = round(remaining_booked.get(key, 0.0), 2)
        pref_up = str(item.get("piece_ref") or "").upper()
        matched_ref = bool(pref_up and not pref_up.startswith("REC-") and any(pref_up in r for r in booked_refs))
        if matched_ref or avail >= item["cutoff_ht"] - 0.05:
            status = "DEJA_TRAITE"
            actionable = False
            booked_val = min(avail, item["cutoff_ht"]) if avail > 0 else item["cutoff_ht"]
            if avail >= item["cutoff_ht"] - 0.05:
                remaining_booked[key] = round(max(0.0, avail - item["cutoff_ht"]), 2)
        else:
            status = "A_TRAITER"
            actionable = True
            booked_val = avail
        item["already_booked_ht"] = round(booked_val, 2)
        item["status"] = status
        item["actionable"] = actionable
        proposals.append(item)

    proposals.sort(key=lambda x: (0 if x["actionable"] else 1, 0 if x["confidence"] == "HAUTE" else 1, -x["cutoff_ht"]))
    counts_by_type = {t: sum(1 for p in proposals if p["cutoff_type"] == t and p["actionable"]) for t in ("CCA", "PCA", "FNP", "FAE")}
    actionable_count = sum(1 for p in proposals if p["actionable"])

    return {
        "company_id": company_id,
        "fiscal_year_id": fiscal_year_id,
        "cutoff_date": fy.end_date.isoformat(),
        "count": len(proposals),
        "actionable_count": actionable_count,
        "counts_by_type": counts_by_type,
        "total_actionable_ht": round(sum(p["cutoff_ht"] for p in proposals if p["actionable"]), 2),
        "normative_basis": "PCG art. 512-4 & Code de commerce art. L.123-21 (séparation des exercices)",
        "proposals": proposals,
    }


# ---------------------------------------------------------------------------
# Créances douteuses & dépréciations (416 / 491 / 68174 / 78174 / 654)
# ---------------------------------------------------------------------------

def post_doubtful_receivable_od(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    client_name: str,
    amount_ttc: float,
    tva_rate: float = 20.0,
    provision_pct: float = 50.0,
    comp_aux_num: Optional[str] = None,
    action: str = "RECLASS_AND_PROVISION",
    client_account: str = "411000",
    actor: str = "Cabinet",
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    c_name = (client_name or "").strip()
    if not c_name:
        raise HTTPException(status_code=400, detail="Le nom du client est obligatoire.")

    act = (action or "RECLASS_AND_PROVISION").strip().upper()
    if act not in ("RECLASS_AND_PROVISION", "PROVISION_ONLY", "REPRISE", "IRRECOUVRABLE"):
        raise HTTPException(status_code=400, detail=f"Action créance douteuse invalide : {action}")

    if amount_ttc <= 0:
        raise HTTPException(status_code=400, detail="Montant TTC positif requis.")
    if act != "IRRECOUVRABLE" and not (0 < provision_pct <= 100):
        raise HTTPException(status_code=400, detail="Taux de dépréciation (1..100%) requis.")

    cli_acc = (client_account or "411000").strip()
    if not cli_acc.startswith("41"):
        raise HTTPException(status_code=400, detail="Le compte client doit appartenir à la classe 41 (ex. 411000).")

    amount_ht = round(amount_ttc / (1.0 + tva_rate / 100.0), 2)
    tva_amt = round(round(amount_ttc, 2) - amount_ht, 2)
    depreciation = round(amount_ht * (provision_pct / 100.0), 2)

    _ensure_acc(db, company_id, cli_acc, "Clients", "TIERS")
    _ensure_acc(db, company_id, "416000", "Clients douteux ou litigieux", "TIERS")
    _ensure_acc(db, company_id, "491000", "Dépréciations des comptes de clients", "TIERS")

    aux_num_cd = (comp_aux_num or "").strip()
    reclass_num = None
    depr_num = None

    if act == "RECLASS_AND_PROVISION":
        e_reclass = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"CD-416-{fy.millesime}",
                piece_date=fy.end_date,
                label=f"Reclassement créance douteuse — {c_name}",
                validate_immediately=False,
                source="REVISION_CREANCE_DOUTEUSE",
                lines=[
                    {"account_num": "416000", "comp_aux_num": aux_num_cd, "comp_aux_lib": c_name, "line_label": f"Client douteux {c_name}", "debit": round(amount_ttc, 2), "credit": 0.0},
                    {"account_num": cli_acc, "comp_aux_num": aux_num_cd, "comp_aux_lib": c_name, "line_label": f"Virement 416 {c_name}", "debit": 0.0, "credit": round(amount_ttc, 2)},
                ],
            ),
        )
        reclass_num = e_reclass.ecriture_num

    if act in ("RECLASS_AND_PROVISION", "PROVISION_ONLY"):
        _ensure_acc(db, company_id, "681740", "Dotations aux dépréciations des créances", "CHARGES")
        e_depr = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"DEP-491-{fy.millesime}",
                piece_date=fy.end_date,
                label=f"Dépréciation {provision_pct:.0f}% créance HT — {c_name}",
                validate_immediately=False,
                source="REVISION_CREANCE_DOUTEUSE",
                lines=[
                    {"account_num": "681740", "line_label": f"Dotation dépréciation {c_name} ({provision_pct:.0f}%)", "debit": depreciation, "credit": 0.0},
                    {"account_num": "491000", "comp_aux_num": aux_num_cd, "comp_aux_lib": c_name, "line_label": f"Dépréciation client {c_name}", "debit": 0.0, "credit": depreciation},
                ],
            ),
        )
        depr_num = e_depr.ecriture_num
    elif act == "REPRISE":
        _ensure_acc(db, company_id, "781740", "Reprises sur dépréciations des créances", "PRODUITS")
        e_rep = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"REP-491-{fy.millesime}",
                piece_date=fy.end_date,
                label=f"Reprise dépréciation {provision_pct:.0f}% créance — {c_name}",
                validate_immediately=False,
                source="REVISION_CREANCE_DOUTEUSE",
                lines=[
                    {"account_num": "491000", "comp_aux_num": aux_num_cd, "comp_aux_lib": c_name, "line_label": f"Reprise dépréciation {c_name}", "debit": depreciation, "credit": 0.0},
                    {"account_num": "781740", "line_label": f"Reprise dépréciation créance {c_name}", "debit": 0.0, "credit": depreciation},
                ],
            ),
        )
        depr_num = e_rep.ecriture_num
    elif act == "IRRECOUVRABLE":
        _ensure_acc(db, company_id, "654000", "Pertes sur créances irrécouvrables", "CHARGES")
        irrec_lines = [
            {"account_num": "654000", "line_label": f"Perte créance irrécouvrable {c_name}", "debit": amount_ht, "credit": 0.0},
        ]
        if tva_amt > 0:
            _ensure_acc(db, company_id, "445710", "TVA collectée à régulariser", "TIERS")
            irrec_lines.append({"account_num": "445710", "line_label": f"TVA récupérée créance irrécouvrable {c_name}", "debit": tva_amt, "credit": 0.0, "tva_rate": round(float(tva_rate), 2)})
        irrec_lines.append({"account_num": "416000", "comp_aux_num": aux_num_cd, "comp_aux_lib": c_name, "line_label": f"Solde client irrécouvrable {c_name}", "debit": 0.0, "credit": round(amount_ttc, 2)})
        e_irr = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"IRR-654-{fy.millesime}",
                piece_date=fy.end_date,
                label=f"Créance irrécouvrable (654/44571/416) — {c_name}",
                validate_immediately=False,
                source="REVISION_CREANCE_DOUTEUSE",
                lines=irrec_lines,
            ),
        )
        depr_num = e_irr.ecriture_num

    append_audit_block(
        db=db,
        company_id=company_id,
        event_type="REVISION_CREANCE_DOUTEUSE",
        reference=depr_num or reclass_num or "416000",
        payload={
            "action": act,
            "client_name": c_name,
            "amount_ttc": round(amount_ttc, 2),
            "amount_ht": amount_ht,
            "depreciation_ht": depreciation,
            "provision_pct": provision_pct,
        },
        actor_name=actor,
    )
    db.commit()

    return {
        "action": act,
        "reclass_ecriture_num": reclass_num,
        "depreciation_ecriture_num": depr_num,
        "amount_ttc": round(amount_ttc, 2),
        "amount_ht": amount_ht,
        "depreciation_ht": depreciation,
        "provision_pct": provision_pct,
    }


def _resolve_stock_variation_account(stock_account: str) -> str:
    """Résout le compte PCG de variation de stock (603x ou 713x) selon la nature 31..37."""
    stk_acc = (stock_account or "").strip()
    if stk_acc.startswith("31"):
        return "603100"
    if stk_acc.startswith("32"):
        return "603200"
    if stk_acc.startswith("33"):
        return "713300"
    if stk_acc.startswith("34"):
        return "713400"
    if stk_acc.startswith("35"):
        return "713500"
    if stk_acc.startswith("37"):
        return "603700"
    raise HTTPException(
        status_code=400,
        detail="Compte de stock invalide : utilisez un compte 31x, 32x, 33x, 34x, 35x ou 37x (38x/39x non autorisés).",
    )


def _resolve_stock_depreciation_account(stock_account: str) -> str:
    """Résout le compte PCG de dépréciation des stocks (391..397) selon la nature 31..37 (PCG art. 943-39)."""
    stk_acc = (stock_account or "").strip()
    mapping = {
        "31": "391000",
        "32": "392000",
        "33": "393000",
        "34": "394000",
        "35": "395000",
        "37": "397000",
    }
    prefix = stk_acc[:2]
    if prefix in mapping:
        return mapping[prefix]
    raise HTTPException(
        status_code=400,
        detail="Impossible de déduire un compte de dépréciation 39x pour ce compte de stock.",
    )


def post_stock_variation_od(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    stock_account: str,
    initial_stock: float,
    final_stock: float,
    label: str = "Inventaire physique des stocks",
    variation_account: Optional[str] = None,
    initial_depreciation: float = 0.0,
    final_depreciation: float = 0.0,
    depreciation_account: Optional[str] = None,
    actor: str = "Cabinet",
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")

    stk_acc = (stock_account or "").strip()
    default_var_acc = _resolve_stock_variation_account(stk_acc)
    default_depr_acc = _resolve_stock_depreciation_account(stk_acc)

    si = round(float(initial_stock or 0.0), 2)
    sf = round(float(final_stock or 0.0), 2)
    dep_i = round(float(initial_depreciation or 0.0), 2)
    dep_f = round(float(final_depreciation or 0.0), 2)

    if si < 0 or sf < 0 or dep_i < 0 or dep_f < 0:
        raise HTTPException(status_code=400, detail="Les montants de stocks et dépréciations doivent être positifs ou nuls.")
    if si == 0 and sf == 0 and dep_i == 0 and dep_f == 0:
        raise HTTPException(status_code=400, detail="Saisissez au moins un stock ou une dépréciation strictement positif(ve).")

    var_acc = (variation_account or "").strip() or default_var_acc
    expected_var_prefix = "713" if stk_acc.startswith(("33", "34", "35")) else "603"
    if not var_acc.startswith(expected_var_prefix):
        raise HTTPException(
            status_code=400,
            detail=f"Incohérence PCG : le compte {stk_acc} exige un compte de variation {expected_var_prefix}* (fourni : {var_acc}).",
        )

    depr_acc = (depreciation_account or "").strip() or default_depr_acc
    if not depr_acc.startswith("39"):
        raise HTTPException(
            status_code=400,
            detail=f"Incohérence PCG : le compte de dépréciation de stock doit appartenir à la racine 39* (fourni : {depr_acc}).",
        )

    # Plafond légal PCG art. 214-22 / CGI art. 38-3 : dépréciation finale <= valeur brute du stock
    if dep_f > 0:
        if si > 0 or sf > 0:
            if dep_f > sf + 0.005:
                raise HTTPException(
                    status_code=400,
                    detail="La dépréciation finale ne peut pas excéder la valeur brute du stock final (PCG art. 214-22).",
                )
        else:
            bal = compute_trial_balance(db, company_id, fiscal_year_id)
            stk_brut = round(
                sum(float(r.get("debit", 0.0)) - float(r.get("credit", 0.0)) for r in bal if r.get("account_num") == stk_acc),
                2,
            )
            if dep_f > max(0.0, stk_brut) + 0.01:
                raise HTTPException(
                    status_code=400,
                    detail=f"La dépréciation finale ({dep_f:.2f} €) excède la valeur brute comptabilisée du stock {stk_acc} ({max(0.0, stk_brut):.2f} €, PCG art. 214-22).",
                )

    variation_entry = None
    if si > 0 or sf > 0:
        _ensure_acc(db, company_id, stk_acc, f"Stock {stk_acc}", "ACTIF")
        _ensure_acc(db, company_id, var_acc, f"Variation de stock {var_acc}", "CHARGES" if var_acc.startswith("6") else "PRODUITS")

        lines = []
        if si > 0:
            lines.append({"account_num": var_acc, "line_label": f"Annulation stock initial — {label}", "debit": si, "credit": 0.0})
            lines.append({"account_num": stk_acc, "line_label": f"Annulation stock initial — {label}", "debit": 0.0, "credit": si})
        if sf > 0:
            lines.append({"account_num": stk_acc, "line_label": f"Constatation stock final — {label}", "debit": sf, "credit": 0.0})
            lines.append({"account_num": var_acc, "line_label": f"Constatation stock final — {label}", "debit": 0.0, "credit": sf})

        variation_entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"STK-{fy.millesime}",
                piece_date=fy.end_date,
                label=f"OD Variation de stock ({stk_acc}) — {label}",
                validate_immediately=False,
                source="REVISION_STOCK",
                lines=lines,
            ),
        )
        append_audit_block(
            db=db,
            company_id=company_id,
            event_type="REVISION_STOCK",
            reference=variation_entry.ecriture_num,
            payload={
                "stock_account": stk_acc,
                "variation_account": var_acc,
                "initial_stock": si,
                "final_stock": sf,
                "net_variation": round(sf - si, 2),
            },
            actor_name=actor,
        )

    depr_entry = None
    if dep_i > 0 or dep_f > 0:
        _ensure_acc(db, company_id, depr_acc, f"Dépréciation stock {stk_acc}", "ACTIF")
        depr_lines = []
        if dep_i > 0:
            _ensure_acc(db, company_id, "781730", "Reprises sur dépréciations des stocks et en-cours", "PRODUITS")
            depr_lines.append({"account_num": depr_acc, "line_label": f"Reprise dépréciation stock initial — {label}", "debit": dep_i, "credit": 0.0})
            depr_lines.append({"account_num": "781730", "line_label": f"Reprise dépréciation stock initial — {label}", "debit": 0.0, "credit": dep_i})
        if dep_f > 0:
            _ensure_acc(db, company_id, "681730", "Dotations aux dépréciations des stocks et en-cours", "CHARGES")
            depr_lines.append({"account_num": "681730", "line_label": f"Dotation dépréciation stock final — {label}", "debit": dep_f, "credit": 0.0})
            depr_lines.append({"account_num": depr_acc, "line_label": f"Dotation dépréciation stock final — {label}", "debit": 0.0, "credit": dep_f})

        depr_entry = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="OD",
                ecriture_date=fy.end_date,
                piece_ref=f"DEP-STK-{fy.millesime}",
                piece_date=fy.end_date,
                label=f"OD Dépréciation stock ({depr_acc}) — {label}",
                validate_immediately=False,
                source="REVISION_STOCK_DEPRECIATION",
                lines=depr_lines,
            ),
        )
        append_audit_block(
            db=db,
            company_id=company_id,
            event_type="REVISION_STOCK_DEPRECIATION",
            reference=depr_entry.ecriture_num,
            payload={
                "stock_account": stk_acc,
                "depreciation_account": depr_acc,
                "initial_depreciation": dep_i,
                "final_depreciation": dep_f,
                "net_depreciation_variation": round(dep_f - dep_i, 2),
            },
            actor_name=actor,
        )

    db.commit()
    var_num = variation_entry.ecriture_num if variation_entry else None
    dep_num = depr_entry.ecriture_num if depr_entry else None
    return {
        "ecriture_num": var_num or dep_num,
        "variation_ecriture_num": var_num,
        "depreciation_ecriture_num": dep_num,
        "stock_account": stk_acc,
        "variation_account": var_acc,
        "depreciation_account": depr_acc,
        "initial_stock": si,
        "final_stock": sf,
        "net_variation": round(sf - si, 2),
        "initial_depreciation": dep_i,
        "final_depreciation": dep_f,
        "net_depreciation_variation": round(dep_f - dep_i, 2),
        "net_final_stock": round(sf - dep_f, 2) if sf > 0 else None,
    }


def _snap_tva_rate(raw_rate: float) -> float:
    for legal in LEGAL_FRENCH_TVA_RATES:
        if abs(raw_rate - legal) <= 0.35:
            return float(legal)
    return round(raw_rate, 2)


def _infer_invoice_tva_rate_from_entry(entry: JournalEntry) -> Tuple[float, bool]:
    """Détermine le taux de TVA d'une facture à partir de ses lignes 70x/71x/75x ou 4457x (CGI art. 39-1-5°)."""
    rev_ht = 0.0
    tva_amt = 0.0
    for ln in entry.lines or []:
        acc = str(ln.account_num or "")
        if acc.startswith(("70", "71", "75")):
            if ln.tva_rate is not None:
                return _snap_tva_rate(float(ln.tva_rate)), True
            rev_ht += float(ln.credit or 0.0) - float(ln.debit or 0.0)
        elif acc.startswith("4457"):
            tva_amt += float(ln.credit or 0.0) - float(ln.debit or 0.0)
    if rev_ht > 0.01 and tva_amt >= 0.0:
        return _snap_tva_rate((tva_amt / rev_ht) * 100.0), True
    return 20.0, False


def _party_key_for_line(ln: EntryLine) -> Tuple[str, str]:
    """Clé tierce stable (AUX > LIB > ACC) et libellé brut pour regrouper 411/416 et 491."""
    aux = (ln.comp_aux_num or "").strip()
    lib = (ln.comp_aux_lib or "").strip()
    if aux:
        return f"AUX:{aux.upper()}", (lib or aux)
    if lib:
        return f"LIB:{lib.upper()}", lib
    return f"ACC:{ln.account_num}", str(ln.account_num or "")


def _recommended_provision_pct(age_days: int) -> float:
    """Barème indicatif OEC / usage cabinet selon l'ancienneté de l'impayé à la clôture."""
    if age_days > 730:
        return 100.0
    if age_days > 540:
        return 75.0
    if age_days >= 365:
        return 50.0
    if age_days >= 180:
        return 25.0
    return 20.0


def compute_doubtful_receivable_proposals(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    min_age_days: int = 365,
) -> dict:
    """
    Identifie les factures clients (411* / 416*) non soldées (non lettrées et résiduelles après
    imputation FIFO des règlements/avoirs non lettrés) dépassant `min_age_days` à la clôture,
    et calcule les propositions normatives (PCG art. 214-24 / 944-41 & CGI art. 39-1-5°).
    """
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice comptable introuvable.")

    min_age = max(0, int(min_age_days))
    cutoff_date = fy.end_date

    # Vérifie si l'exercice N contient déjà une reprise d'à-nouveaux sur 411*/416* pour éviter tout double comptage
    current_41x = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fy.id,
            JournalEntry.ecriture_date <= cutoff_date,
            EntryLine.account_num.like("41%"),
        )
        .all()
    )
    has_an_41x = any(
        (str(ln.account_num or "").startswith(("411", "416")))
        and (
            (e.journal_code or "").strip().upper() == "AN"
            or str(e.piece_ref or "").strip().upper().startswith("AN")
        )
        for ln, e in current_41x
    )

    fy_ids = [fy.id]
    if not has_an_41x:
        prior_fys = (
            db.query(FiscalYear)
            .filter(FiscalYear.company_id == company_id, FiscalYear.end_date < fy.start_date)
            .all()
        )
        fy_ids.extend([pf.id for pf in prior_fys])

    rows_41x = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id.in_(fy_ids),
            JournalEntry.ecriture_date <= cutoff_date,
            (EntryLine.account_num.like("411%") | EntryLine.account_num.like("416%")),
        )
        .all()
    )

    # Collecte des dépréciations 491* existantes à la clôture (N, ou N + antérieurs si pas d'AN 491)
    rows_491_curr = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fy.id,
            JournalEntry.ecriture_date <= cutoff_date,
            EntryLine.account_num.like("491%"),
        )
        .all()
    )
    has_an_491 = any(
        (e.journal_code or "").strip().upper() == "AN" or str(e.piece_ref or "").strip().upper().startswith("AN")
        for _, e in rows_491_curr
    )
    if has_an_491:
        rows_491 = rows_491_curr
    else:
        rows_491 = (
            db.query(EntryLine, JournalEntry)
            .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
            .filter(
                JournalEntry.company_id == company_id,
                JournalEntry.fiscal_year_id.in_(fy_ids),
                JournalEntry.ecriture_date <= cutoff_date,
                EntryLine.account_num.like("491%"),
            )
            .all()
        )

    existing_491_by_party: Dict[str, float] = {}
    for ln, _ in rows_491:
        pkey, _ = _party_key_for_line(ln)
        net_credit = float(ln.credit or 0.0) - float(ln.debit or 0.0)
        existing_491_by_party[pkey] = round(existing_491_by_party.get(pkey, 0.0) + net_credit, 2)

    # Meilleur libellé client connu par party_key
    party_labels: Dict[str, str] = {}
    for ln, _ in rows_41x:
        pkey, lbl = _party_key_for_line(ln)
        if (ln.comp_aux_lib or "").strip():
            party_labels[pkey] = ln.comp_aux_lib.strip()
        elif pkey not in party_labels:
            party_labels[pkey] = lbl

    # Regroupement des écritures non lettrées par (compte 411*/416*, tiers) pour imputation FIFO (Code civil art. 1342-10)
    buckets: Dict[Tuple[str, str], dict] = {}
    for ln, e in rows_41x:
        if (ln.ecriture_let or "").strip():
            continue
        acc = str(ln.account_num or "")
        pkey, _ = _party_key_for_line(ln)
        inv_date = min(e.piece_date, e.ecriture_date) if e.piece_date else e.ecriture_date
        b = buckets.setdefault((acc, pkey), {"debits": [], "credits": 0.0})
        debit = round(float(ln.debit or 0.0), 2)
        credit = round(float(ln.credit or 0.0), 2)
        if debit > 0.0:
            b["debits"].append((inv_date, e.ecriture_date, e.id, ln.id, debit, ln, e))
        if credit > 0.0:
            b["credits"] = round(b["credits"] + credit, 2)

    open_invoices: List[dict] = []
    for (acc, pkey), bucket in buckets.items():
        debits = sorted(bucket["debits"], key=lambda item: (item[0], item[1], item[2], item[3]))
        rem_credit = round(bucket["credits"], 2)
        for inv_date, _, _, _, orig_ttc, ln, e in debits:
            if rem_credit > 0.005:
                absorbed = min(orig_ttc, rem_credit)
                rem_ttc = round(orig_ttc - absorbed, 2)
                rem_credit = round(rem_credit - absorbed, 2)
            else:
                rem_ttc = round(orig_ttc, 2)
            if rem_ttc <= 0.01:
                continue

            age_days = (cutoff_date - inv_date).days
            if age_days < min_age:
                continue

            tva_rate, tva_inferred = _infer_invoice_tva_rate_from_entry(e)
            rem_ht = round(rem_ttc / (1.0 + (tva_rate / 100.0)), 2) if tva_rate >= 0 else rem_ttc
            rec_pct = _recommended_provision_pct(age_days)
            rec_prov_ht = round(rem_ht * rec_pct / 100.0, 2)
            cname = party_labels.get(pkey) or (ln.comp_aux_lib or "").strip() or (ln.comp_aux_num or "").strip() or (e.label or "").strip() or acc

            open_invoices.append({
                "entry_id": e.id,
                "ecriture_num": e.ecriture_num,
                "piece_ref": (e.piece_ref or "").strip() or e.ecriture_num,
                "invoice_date": inv_date.isoformat(),
                "age_days": age_days,
                "account_num": acc,
                "comp_aux_num": (ln.comp_aux_num or "").strip(),
                "client_name": cname,
                "label": (ln.line_label or e.label or "").strip(),
                "original_ttc": round(orig_ttc, 2),
                "paid_ttc": round(orig_ttc - rem_ttc, 2),
                "remaining_ttc": rem_ttc,
                "tva_rate": tva_rate,
                "tva_inferred": tva_inferred,
                "remaining_ht": rem_ht,
                "recommended_pct": rec_pct,
                "recommended_provision_ht": rec_prov_ht,
                "_party_key": pkey,
            })

    # Affectation de la provision 491* déjà comptabilisée (priorité aux créances les plus anciennes)
    open_invoices.sort(key=lambda x: (-x["age_days"], -x["remaining_ttc"], x["invoice_date"]))
    remaining_491_pool = dict(existing_491_by_party)

    proposals: List[dict] = []
    for item in open_invoices:
        pkey = item.pop("_party_key")
        avail_491 = max(0.0, round(remaining_491_pool.get(pkey, 0.0), 2))
        rec_prov = item["recommended_provision_ht"]
        already_cov = min(rec_prov, avail_491)
        remaining_491_pool[pkey] = round(avail_491 - already_cov, 2)
        additional_ht = round(max(0.0, rec_prov - already_cov), 2)

        is_411 = item["account_num"].startswith("411")
        if not is_411 and additional_ht <= 0.05:
            status = "DEJA_PROVISIONNE"
            rec_action = "NONE"
        elif is_411:
            status = "A_RECLASSER_ET_DEPRECIER"
            rec_action = "RECLASS_AND_PROVISION"
        else:
            status = "COMPLEMENT_DEPRECIATION" if already_cov > 0.05 else "A_DEPRECIER"
            rec_action = "PROVISION_ONLY"

        item["already_provisioned_ht"] = round(already_cov, 2)
        item["additional_provision_ht"] = additional_ht
        item["recommended_action"] = rec_action
        item["status"] = status
        proposals.append(item)

    total_rem_ttc = round(sum(p["remaining_ttc"] for p in proposals), 2)
    total_rem_ht = round(sum(p["remaining_ht"] for p in proposals), 2)
    total_rec_prov = round(sum(p["recommended_provision_ht"] for p in proposals), 2)
    total_add_prov = round(sum(p["additional_provision_ht"] for p in proposals), 2)
    actionable_count = sum(1 for p in proposals if p["recommended_action"] != "NONE")

    return {
        "company_id": company_id,
        "fiscal_year_id": fiscal_year_id,
        "cutoff_date": cutoff_date.isoformat(),
        "min_age_days": min_age,
        "count": len(proposals),
        "actionable_count": actionable_count,
        "total_remaining_ttc": total_rem_ttc,
        "total_remaining_ht": total_rem_ht,
        "total_recommended_provision_ht": total_rec_prov,
        "total_additional_provision_ht": total_add_prov,
        "normative_basis": "PCG art. 214-24 / 944-41 & CGI art. 39-1-5° (dépréciation individuelle sur la fraction HT impayée)",
        "proposals": proposals,
    }


def list_inventory_cutoff_entries(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    sources = ("REVISION_CUTOFF", "CUTOFF", "REVISION_CREANCE_DOUTEUSE", "REVISION_STOCK", "REVISION_STOCK_DEPRECIATION")
    entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.source.in_(sources),
        )
        .order_by(JournalEntry.id.desc())
        .all()
    )
    ext_entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.source == "REVISION_CUTOFF_EXTOURNE",
        )
        .all()
    )
    ext_by_num = {}
    ext_by_label = {}
    for ex in ext_entries:
        ref = str(ex.piece_ref or "")
        ext_by_label[str(ex.label or "")] = ex
        for part in ref.split("-"):
            if part.startswith("OD"):
                ext_by_num[part] = ex

    items = []
    for e in entries:
        tot = round(sum(float(l.debit or 0.0) for l in e.lines), 2)
        accounts = sorted({str(l.account_num) for l in e.lines if l.account_num})
        matched_ext = None
        if e.source == "REVISION_CUTOFF":
            for ex in ext_entries:
                if e.ecriture_num and e.ecriture_num in str(ex.piece_ref or ""):
                    matched_ext = ex
                    break
            if not matched_ext:
                raw_lbl = str(e.label or "").replace("OD Cut-Off ", "")
                for ex_lbl, ex in ext_by_label.items():
                    if raw_lbl and raw_lbl.split("—")[-1].strip() in ex_lbl:
                        matched_ext = ex
                        break
        items.append({
            "id": e.id,
            "ecriture_num": e.ecriture_num,
            "ecriture_date": e.ecriture_date.isoformat(),
            "piece_ref": e.piece_ref,
            "label": e.label,
            "source": e.source,
            "status": e.status,
            "amount": tot,
            "accounts": accounts,
            "extourne_ecriture_num": matched_ext.ecriture_num if matched_ext else None,
            "extourne_date": matched_ext.ecriture_date.isoformat() if matched_ext else None,
        })
    return {"items": items, "count": len(items)}


# ---------------------------------------------------------------------------
# Export PDF Consolidé du Dossier de Révision Complet (OEC / NP 2300)
# ---------------------------------------------------------------------------

def build_full_revision_dossier_pdf(db: Session, company_id: int, fiscal_year_id: int) -> bytes:
    from .revision_dossier_pdf import build_complete_revision_dossier_pdf
    return build_complete_revision_dossier_pdf(db, company_id, fiscal_year_id)


# ---------------------------------------------------------------------------
# Centre d'Anomalies Bloquantes & Alertes (agrégateur temps réel multi-modules)
# ---------------------------------------------------------------------------

def compute_company_anomalies(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """Agrège toutes les anomalies bloquantes et alertes du dossier avec liens de correction directe."""
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

    items: List[dict] = []

    # 1. Écritures déséquilibrées (BLOQUANT) & écritures en brouillard non scellées (ALERTE)
    entries = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .all()
    )
    draft_count = 0
    for e in entries:
        if e.status == "OUVERTE":
            draft_count += 1
        td = round(sum(float(l.debit or 0.0) for l in e.lines), 2)
        tc = round(sum(float(l.credit or 0.0) for l in e.lines), 2)
        if abs(td - tc) > 0.01:
            items.append({
                "id": f"ENTRY-UNBAL-{e.id}",
                "severity": "BLOCKING",
                "category": "COMPTABILITE",
                "code": e.ecriture_num,
                "title": f"Écriture déséquilibrée {e.ecriture_num}",
                "detail": f"{e.label} — Débit {td:,.2f} € vs Crédit {tc:,.2f} € (écart {td - tc:+,.2f} €).".replace(",", " "),
                "amount": round(abs(td - tc), 2),
                "action_label": "Corriger en Saisie",
                "target_page": "saisie",
                "target_tab": None,
                "target_account": None,
                "target_aux": None,
            })

    if draft_count > 0:
        items.append({
            "id": "ENTRIES-DRAFT",
            "severity": "WARNING",
            "category": "COMPTABILITE",
            "code": "BROUILLARD",
            "title": f"{draft_count} écriture(s) en brouillard non scellée(s)",
            "detail": "Les écritures ouvertes doivent être validées/scellées PAF avant clôture et export FEC définitif.",
            "amount": None,
            "action_label": "Valider les brouillards",
            "target_page": "saisie",
            "target_tab": None,
            "target_account": None,
            "target_aux": None,
        })

    # 2. Balance : comptes 471 non soldés, caisses créditrices (BLOQUANT) et sens inversés (ALERTE)
    balance_rows = compute_trial_balance(db, company_id, fiscal_year_id)
    for row in balance_rows:
        anom = row.get("anomaly")
        if not anom:
            continue
        acc_num = row["account_num"]
        solde = float(row.get("solde_net", 0.0))
        is_blocking = acc_num.startswith("471") or acc_num.startswith("53")
        items.append({
            "id": f"BAL-{acc_num}",
            "severity": "BLOCKING" if is_blocking else "WARNING",
            "category": "COMPTABILITE",
            "code": acc_num,
            "title": f"{acc_num} — {anom}",
            "detail": f"{row['account_label']} : solde net de {solde:,.2f} €.".replace(",", " "),
            "amount": round(abs(solde), 2),
            "action_label": f"Ouvrir {acc_num} en Révision",
            "target_page": "revision",
            "target_tab": "CONSOLE",
            "target_account": acc_num,
            "target_aux": None,
        })

    # 3. Cadrage TVA (écart collectée vs théorique)
    try:
        tva = compute_detailed_tva_cadrage(db, company_id, fiscal_year_id)
        ecart_tva = float(tva.get("ecart_collectee", 0.0) or 0.0)
        if abs(ecart_tva) >= TVA_TOLERANCE_OK:
            items.append({
                "id": "TVA-ECART",
                "severity": "BLOCKING" if abs(ecart_tva) >= TVA_BLOCKING_THRESHOLD else "WARNING",
                "category": "TVA",
                "code": "4457 / Cl.7",
                "title": f"Écart de cadrage TVA collectée ({ecart_tva:+,.2f} €)".replace(",", " "),
                "detail": (
                    f"TVA collectée {tva.get('tva_collectee_total', 0.0):,.2f} € vs "
                    f"TVA théorique {tva.get('tva_theorique_total', 0.0):,.2f} €. "
                    "Vérifiez les taux ou générez l'OD de régularisation."
                ).replace(",", " "),
                "amount": round(abs(ecart_tva), 2),
                "action_label": "Ouvrir Cadrage TVA",
                "target_page": "revision",
                "target_tab": "TVA",
                "target_account": None,
                "target_aux": None,
            })
    except Exception:
        pass

    # 4. Contrôles pré-envoi fiscaux & EDI (SIREN, SIRET, ROF, Actif == Passif, Résultat Bilan == CR)
    try:
        from .edi.validator import EdiValidatorService

        cfg = db.query(EdiConfiguration).filter(EdiConfiguration.company_id == company_id).first()
        edi_report = EdiValidatorService().validate_tdfc(db, company_id, fiscal_year_id, config=cfg)
        for err in edi_report.get("blocking_errors", []):
            code = str(err.get("code", "EDI"))
            is_identity = code.startswith("ID-")
            items.append({
                "id": f"EDI-{code}",
                "severity": "BLOCKING",
                "category": "FISCAL_EDI",
                "code": code,
                "title": err.get("label") or f"Contrôle fiscal bloquant ({code})",
                "detail": err.get("message") or "",
                "amount": None,
                "action_label": "Compléter Fiche Client" if is_identity else "Ouvrir Liasse & EDI",
                "target_page": "fiche_client" if is_identity else "plaquette",
                "target_tab": None,
                "target_account": None,
                "target_aux": None,
            })
    except Exception:
        pass

    # 5. Révision : comptes marqués "À justifier" ou avec question dirigeant ouverte
    rev_states = (
        db.query(AccountRevisionState)
        .filter(
            AccountRevisionState.company_id == company_id,
            AccountRevisionState.fiscal_year_id == fiscal_year_id,
        )
        .all()
    )
    for st in rev_states:
        has_open_q = bool((st.client_question or "").strip()) and not bool((st.client_answer or "").strip())
        if st.status == "A_JUSTIFIER" or has_open_q:
            if "::" in st.account_num:
                parts = st.account_num.split("::", 1)
            elif ":" in st.account_num:
                parts = st.account_num.split(":", 1)
            else:
                parts = [st.account_num]
            acc = parts[0]
            aux = parts[1] if len(parts) > 1 else None
            label_acc = f"{acc} ({aux})" if aux else acc
            items.append({
                "id": f"REV-{st.id}",
                "severity": "BLOCKING" if st.status == "A_JUSTIFIER" else "WARNING",
                "category": "REVISION",
                "code": label_acc,
                "title": (
                    f"Compte {label_acc} marqué « À justifier »"
                    if st.status == "A_JUSTIFIER"
                    else f"Question dirigeant ouverte sur {label_acc}"
                ),
                "detail": (st.client_question or st.note or "Justificatif ou réponse client attendu avant validation.").strip(),
                "amount": None,
                "action_label": f"Réviser {label_acc}",
                "target_page": "revision",
                "target_tab": "CONSOLE",
                "target_account": acc,
                "target_aux": aux,
            })

    # 6. Production : pièces GED à comptabiliser & suspens bancaires
    ged_pending = (
        db.query(GedDocument)
        .filter(GedDocument.company_id == company_id, GedDocument.status == "A_COMPTABILISER")
        .count()
    )
    if ged_pending > 0:
        items.append({
            "id": "PROD-GED",
            "severity": "WARNING",
            "category": "PRODUCTION",
            "code": "GED",
            "title": f"{ged_pending} pièce(s) GED en attente de comptabilisation",
            "detail": "Des factures déposées en OCR/GED ne sont pas encore passées en écritures comptables.",
            "amount": None,
            "action_label": "Traiter en GED / OCR",
            "target_page": "ged_ocr",
            "target_tab": None,
            "target_account": None,
            "target_aux": None,
        })

    bank_pending = (
        db.query(BankTransaction)
        .filter(
            BankTransaction.company_id == company_id,
            BankTransaction.reconciled.is_(False),
            BankTransaction.is_pending.is_(False),
        )
        .count()
    )
    if bank_pending > 0:
        items.append({
            "id": "PROD-BANK",
            "severity": "WARNING",
            "category": "PRODUCTION",
            "code": "BANQUE",
            "title": f"{bank_pending} mouvement(s) bancaire(s) à rapprocher",
            "detail": "Des lignes bancaires importées ne sont pas encore affectées ou rapprochées.",
            "amount": None,
            "action_label": "Rapprocher en Banque",
            "target_page": "banque",
            "target_tab": None,
            "target_account": None,
            "target_aux": None,
        })

    # 7. Inventaire : créances clients non soldées depuis plus d'un an (> 365 j)
    try:
        aged_proposals = compute_doubtful_receivable_proposals(db, company_id, fiscal_year_id, min_age_days=365)
        act_cnt = int(aged_proposals.get("actionable_count", 0))
        if act_cnt > 0:
            tot_ttc = float(aged_proposals.get("total_remaining_ttc", 0.0))
            tot_prov = float(aged_proposals.get("total_additional_provision_ht", 0.0))
            items.append({
                "id": "CREANCES-ANCIENNES-365J",
                "severity": "WARNING",
                "category": "INVENTAIRE",
                "code": "411-416-365J",
                "title": f"{act_cnt} facture(s) client non soldée(s) depuis plus d'un an ({tot_ttc:,.2f} € TTC)".replace(",", " "),
                "detail": (
                    f"Des créances anciennes (> 365 jours à la clôture) restent impayées. "
                    f"Dotation complémentaire suggérée sur base HT (CGI art. 39-1-5°) : {tot_prov:,.2f} €."
                ).replace(",", " "),
                "amount": round(tot_ttc, 2),
                "action_label": "Traiter en Inventaire & Cut-Off",
                "target_page": "revision",
                "target_tab": "INVENTAIRE",
                "target_account": "416000",
                "target_aux": None,
            })
    except Exception:
        pass

    # 8. Inventaire : propositions de cut-off à régulariser (CCA / PCA / FNP / FAE)
    try:
        cut_props = compute_cutoff_proposals(db, company_id, fiscal_year_id)
        cut_cnt = int(cut_props.get("actionable_count", 0))
        if cut_cnt > 0:
            cut_ht = float(cut_props.get("total_actionable_ht", 0.0))
            by_t = cut_props.get("counts_by_type", {})
            parts = [f"{by_t[t]} {t}" for t in ("CCA", "PCA", "FNP", "FAE") if by_t.get(t, 0) > 0]
            items.append({
                "id": "CUTOFF-A-REGULARISER",
                "severity": "WARNING",
                "category": "INVENTAIRE",
                "code": "CUTOFF-486-408",
                "title": f"{cut_cnt} écriture(s) Cut-Off à régulariser ({cut_ht:,.2f} € HT)".replace(",", " "),
                "detail": (
                    f"Régularisations détectées ({', '.join(parts)}) selon le principe d'indépendance des exercices (PCG art. 512-4)."
                ),
                "amount": round(cut_ht, 2),
                "action_label": "Traiter en Inventaire & Cut-Off",
                "target_page": "revision",
                "target_tab": "INVENTAIRE",
                "target_account": None,
                "target_aux": None,
            })
    except Exception:
        pass

    # Tri : bloquantes en premier, puis alertes
    items.sort(key=lambda x: (0 if x["severity"] == "BLOCKING" else 1, x["category"], x["code"]))

    blocking_count = sum(1 for x in items if x["severity"] == "BLOCKING")
    warning_count = sum(1 for x in items if x["severity"] == "WARNING")
    by_cat: Dict[str, int] = {}
    for x in items:
        by_cat[x["category"]] = by_cat.get(x["category"], 0) + 1

    return {
        "company_id": company_id,
        "fiscal_year_id": fiscal_year_id,
        "blocking_count": blocking_count,
        "warning_count": warning_count,
        "total_count": len(items),
        "status": "BLOQUANT" if blocking_count > 0 else ("ATTENTION" if warning_count > 0 else "CONFORME"),
        "categories": by_cat,
        "items": items,
    }
