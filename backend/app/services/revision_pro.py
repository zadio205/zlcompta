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
import io
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from ..database import get_or_create, take_write_lock
from ..millesimes import get_millesime
from ..models import (
    Account,
    AccountRevisionState,
    BankTransaction,
    Company,
    CompanyRevisionSetting,
    EdiConfiguration,
    FiscalYear,
    GedDocument,
    JournalEntry,
    TvaPeriodLock,
)
from ..schemas import JournalEntryCreate
from .accounting import compute_trial_balance, create_journal_entry
from .paf import append_audit_block
from .revision import compute_detailed_tva_cadrage, get_revision_dossier


def _ensure_acc(db: Session, company_id: int, number: str, label: str, category: str = "TIERS") -> None:
    if not db.query(Account).filter(Account.company_id == company_id, Account.number == number).first():
        cls = int(number[0]) if number and number[0].isdigit() else 4
        db.add(Account(company_id=company_id, number=number, label=label, account_class=cls, category=category))
        db.flush()


def resolve_tva_period_bounds(fy: FiscalYear, period_code: str) -> Tuple[date, date, str]:
    code = (period_code or "ANNUEL").strip().upper()
    year = fy.millesime
    if code == "ANNUEL":
        return fy.start_date, fy.end_date, f"Exercice {year} (CA12 / Annuel)"
    if code.startswith("M") and len(code) == 3 and code[1:].isdigit():
        m = int(code[1:])
        if 1 <= m <= 12:
            last_day = calendar.monthrange(year, m)[1]
            return date(year, m, 1), date(year, m, last_day), f"Mois {m:02d}/{year} (CA3)"
    if code in ("T1", "T2", "T3", "T4"):
        q = int(code[1])
        m_start = (q - 1) * 3 + 1
        m_end = m_start + 2
        last_day = calendar.monthrange(year, m_end)[1]
        return date(year, m_start, 1), date(year, m_end, last_day), f"Trimestre {q} {year} (CA3)"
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

    entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.ecriture_date >= start_dt,
            JournalEntry.ecriture_date <= end_dt,
        )
        .all()
    )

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

    def _bucket_for_rate(raw_rate: Optional[float]) -> float:
        r_val = round(float(raw_rate), 2) if raw_rate is not None else 20.0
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
    tva_ded_abs = 0.0
    tva_ded_immo = 0.0
    tva_declaree_4455 = 0.0
    tva_credit_44567 = 0.0
    excluded_unpaid_ca = 0.0

    for e in entries:
        # En mode ENCAISSEMENTS, pour les factures de ventes (VE), ne retenir que les écritures réglées (512 ou 411 lettré)
        if exig == "ENCAISSEMENTS" and e.journal_code == "VE":
            has_cash = any(l.account_num.startswith("512") or l.account_num.startswith("53") for l in e.lines)
            c411_lines = [l for l in e.lines if l.account_num.startswith("411")]
            is_settled = has_cash or (bool(c411_lines) and all(bool(l.ecriture_let) for l in c411_lines))
            if not is_settled:
                excluded_unpaid_ca += sum(max(0.0, l.credit - l.debit) for l in e.lines if l.account_num.startswith("70"))
                continue

        for l in e.lines:
            acc = l.account_num
            if acc.startswith("70"):
                net_ht = round(l.credit - l.debit, 2)
                rate = _bucket_for_rate(l.tva_rate)
                rates_buckets[rate]["base_ht"] = round(rates_buckets[rate]["base_ht"] + net_ht, 2)
            elif acc.startswith("4457"):
                net_tva = round(l.credit - l.debit, 2)
                tva_collectee_total = round(tva_collectee_total + net_tva, 2)
                rate = _bucket_for_rate(l.tva_rate)
                rates_buckets[rate]["tva_comptabilisee"] = round(rates_buckets[rate]["tva_comptabilisee"] + net_tva, 2)
            elif acc.startswith("44562"):
                tva_ded_immo = round(tva_ded_immo + (l.debit - l.credit), 2)
            elif acc.startswith("44566") or acc.startswith("44564"):
                tva_ded_abs = round(tva_ded_abs + (l.debit - l.credit), 2)
            elif acc.startswith("44567"):
                tva_credit_44567 = round(tva_credit_44567 + (l.debit - l.credit), 2)
            elif acc.startswith("4455"):
                tva_declaree_4455 = round(tva_declaree_4455 + (l.credit - l.debit), 2)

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

    tva_ded_total = round(tva_ded_abs + tva_ded_immo + tva_credit_44567, 2)
    tva_nette = round(tva_collectee_total - tva_ded_total, 2)
    ecart_global = round(tva_collectee_total - total_theo, 2)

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
        "entries_count": len(entries),
        "by_rate": by_rate,
        "totals": {
            "ca_ht": total_base,
            "tva_theorique": total_theo,
            "tva_collectee": tva_collectee_total,
            "ecart_collectee": ecart_global,
            "tva_deductible_abs": tva_ded_abs,
            "tva_deductible_immo": tva_ded_immo,
            "credit_tva_reporte": tva_credit_44567,
            "tva_deductible_totale": tva_ded_total,
            "tva_nette_a_payer": max(0.0, tva_nette),
            "credit_tva_degage": abs(min(0.0, tva_nette)),
            "tva_deja_declaree_4455": tva_declaree_4455,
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
    take_write_lock(db, company_id)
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


def unlock_tva_period(db: Session, company_id: int, lock_id: int, actor: str = "Cabinet") -> dict:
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
    query = db.query(CompanyRevisionSetting).filter(CompanyRevisionSetting.company_id == company_id)
    return get_or_create(
        db,
        company_id,
        query,
        lambda: CompanyRevisionSetting(company_id=company_id, materiality_amount=500.0, materiality_pct_ca=1.0),
    )


# ---------------------------------------------------------------------------
# Cut-off Prorata Temporis + Extourne Automatique au 01/01/N+1 (Pennylane)
# ---------------------------------------------------------------------------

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
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")

    ct = cutoff_type.upper()
    if ct not in ("CCA", "PCA", "FNP", "FAE"):
        raise HTTPException(status_code=400, detail="Type de cut-off invalide (CCA, PCA, FNP, FAE).")

    # Calcul prorata temporis exact pour CCA/PCA si période fournie
    prorata_days_total = 0
    prorata_days_n1 = 0
    cutoff_ht = round(float(total_amount_ht), 2)
    if ct in ("CCA", "PCA") and period_start and period_end and period_end > period_start:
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

    tva = round(cutoff_ht * (tva_rate / 100.0), 2) if ct in ("FNP", "FAE") else 0.0
    ttc = round(cutoff_ht + tva, 2)

    if ct == "CCA":
        _ensure_acc(db, company_id, "486000", "Charges constatées d'avance", "TIERS")
        lines = [
            {"account_num": "486000", "line_label": f"CCA — {label}", "debit": cutoff_ht, "credit": 0.0},
            {"account_num": base_account, "line_label": f"CCA — {label}", "debit": 0.0, "credit": cutoff_ht},
        ]
    elif ct == "PCA":
        _ensure_acc(db, company_id, "487000", "Produits constatés d'avance", "TIERS")
        lines = [
            {"account_num": base_account, "line_label": f"PCA — {label}", "debit": cutoff_ht, "credit": 0.0},
            {"account_num": "487000", "line_label": f"PCA — {label}", "debit": 0.0, "credit": cutoff_ht},
        ]
    elif ct == "FNP":
        _ensure_acc(db, company_id, "408100", "Fournisseurs — Factures non parvenues", "TIERS")
        lines = [{"account_num": base_account, "line_label": f"FNP — {label}", "debit": cutoff_ht, "credit": 0.0}]
        if tva > 0:
            _ensure_acc(db, company_id, "445860", "TVA sur factures non parvenues", "TIERS")
            lines.append({"account_num": "445860", "line_label": f"TVA FNP — {label}", "debit": tva, "credit": 0.0})
        lines.append({"account_num": "408100", "line_label": f"FNP — {label}", "debit": 0.0, "credit": ttc})
    else:  # FAE
        _ensure_acc(db, company_id, "418100", "Clients — Produits non encore facturés", "TIERS")
        lines = [{"account_num": "418100", "line_label": f"FAE — {label}", "debit": ttc, "credit": 0.0}]
        lines.append({"account_num": base_account, "line_label": f"FAE — {label}", "debit": 0.0, "credit": cutoff_ht})
        if tva > 0:
            _ensure_acc(db, company_id, "445870", "TVA sur factures à établir", "TIERS")
            lines.append({"account_num": "445870", "line_label": f"TVA FAE — {label}", "debit": 0.0, "credit": tva})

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

    extourne_num = None
    next_fy_label = None
    if auto_extourne_n1:
        next_year = fy.millesime + 1
        next_fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.company_id == company_id, FiscalYear.millesime == next_year)
            .first()
        )
        if not next_fy:
            next_fy = FiscalYear(
                company_id=company_id,
                label=f"Exercice {next_year}",
                millesime=next_year,
                start_date=date(next_year, 1, 1),
                end_date=date(next_year, 12, 31),
                is_closed=False,
                pcg_version=get_millesime(next_year)["pcg_version"],
            )
            db.add(next_fy)
            db.flush()

        reversed_lines = [
            {
                "account_num": l["account_num"],
                "line_label": f"Extourne {l['line_label']}",
                "debit": l["credit"],
                "credit": l["debit"],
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
                piece_ref=f"EXT-{ct}-{fy.millesime}",
                piece_date=next_fy.start_date,
                label=f"Extourne auto {ct} N-1 — {label}",
                validate_immediately=False,
                source="REVISION_CUTOFF_EXTOURNE",
                lines=reversed_lines,
            ),
        )
        extourne_num = ext_entry.ecriture_num
        next_fy_label = next_fy.label

    return {
        "cutoff_type": ct,
        "ecriture_num": entry.ecriture_num,
        "cutoff_ht": cutoff_ht,
        "tva": tva,
        "prorata_days_total": prorata_days_total,
        "prorata_days_n1": prorata_days_n1,
        "extourne_ecriture_num": extourne_num,
        "next_fiscal_year_label": next_fy_label,
    }


# ---------------------------------------------------------------------------
# Créances douteuses & dépréciations (416 / 491 / 68174)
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
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    if amount_ttc <= 0 or not (0 < provision_pct <= 100):
        raise HTTPException(status_code=400, detail="Montant TTC positif et taux de dépréciation (1..100%) requis.")

    amount_ht = round(amount_ttc / (1.0 + tva_rate / 100.0), 2)
    depreciation = round(amount_ht * (provision_pct / 100.0), 2)

    _ensure_acc(db, company_id, "416000", "Clients douteux ou litigieux", "TIERS")
    _ensure_acc(db, company_id, "491000", "Dépréciations des comptes de clients", "TIERS")
    _ensure_acc(db, company_id, "681740", "Dotations aux dépréciations des créances", "CHARGES")

    # 1. Reclassement 411 -> 416 (TTC)
    e_reclass = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fy.id,
            journal_code="OD",
            ecriture_date=fy.end_date,
            piece_ref=f"CD-416-{fy.millesime}",
            piece_date=fy.end_date,
            label=f"Reclassement créance douteuse — {client_name}",
            validate_immediately=False,
            source="REVISION_CREANCE_DOUTEUSE",
            lines=[
                {"account_num": "416000", "comp_aux_num": comp_aux_num, "comp_aux_lib": client_name, "line_label": f"Client douteux {client_name}", "debit": round(amount_ttc, 2), "credit": 0.0},
                {"account_num": "411000", "comp_aux_num": comp_aux_num, "comp_aux_lib": client_name, "line_label": f"Virement 416 {client_name}", "debit": 0.0, "credit": round(amount_ttc, 2)},
            ],
        ),
    )

    # 2. Dotation dépréciation 681740 -> 491000 (HT x %)
    e_depr = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fy.id,
            journal_code="OD",
            ecriture_date=fy.end_date,
            piece_ref=f"DEP-491-{fy.millesime}",
            piece_date=fy.end_date,
            label=f"Dépréciation {provision_pct:.0f}% créance HT — {client_name}",
            validate_immediately=False,
            source="REVISION_CREANCE_DOUTEUSE",
            lines=[
                {"account_num": "681740", "line_label": f"Dotation dépréciation {client_name} ({provision_pct:.0f}%)", "debit": depreciation, "credit": 0.0},
                {"account_num": "491000", "comp_aux_num": comp_aux_num, "comp_aux_lib": client_name, "line_label": f"Dépréciation client {client_name}", "debit": 0.0, "credit": depreciation},
            ],
        ),
    )

    return {
        "reclass_ecriture_num": e_reclass.ecriture_num,
        "depreciation_ecriture_num": e_depr.ecriture_num,
        "amount_ttc": round(amount_ttc, 2),
        "amount_ht": amount_ht,
        "depreciation_ht": depreciation,
        "provision_pct": provision_pct,
    }


# ---------------------------------------------------------------------------
# Export PDF Consolidé du Dossier de Révision Complet (MyUnisoft-style)
# ---------------------------------------------------------------------------

def build_full_revision_dossier_pdf(db: Session, company_id: int, fiscal_year_id: int) -> bytes:
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

    dossier = get_revision_dossier(db, company_id, fiscal_year_id)
    settings = get_or_create_revision_settings(db, company_id)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm)
    styles = getSampleStyleSheet()
    title_st = ParagraphStyle("RevTitle", parent=styles["Heading1"], fontSize=16, textColor=colors.HexColor("#14291a"), spaceAfter=4)
    sub_st = ParagraphStyle("RevSub", parent=styles["Normal"], fontSize=9, textColor=colors.HexColor("#5c7361"), spaceAfter=10)
    h2_st = ParagraphStyle("RevH2", parent=styles["Heading2"], fontSize=11.5, textColor=colors.HexColor("#14291a"), spaceBefore=10, spaceAfter=4)
    cell_st = ParagraphStyle("RevCell", parent=styles["Normal"], fontSize=8.5, leading=11)

    cycles = dossier.get("cycles", [])
    val_count = sum(1 for c in cycles if c.get("status") in ("REVISE", "VALIDE_EC", "VALIDE"))
    pct = round((val_count / len(cycles)) * 100.0, 1) if cycles else 0.0

    story = [
        Paragraph(f"DOSSIER DE RÉVISION COMPTABLE — {company.name}", title_st),
        Paragraph(
            f"SIREN {company.siren} • Exercice {fy.millesime} ({fy.start_date.strftime('%d/%m/%Y')} au {fy.end_date.strftime('%d/%m/%Y')}) • "
            f"Seuil de signification : {settings.materiality_amount:,.0f} € • Avancement : {val_count}/{len(cycles)} cycles validés ({pct} %)".replace(",", " "),
            sub_st,
        ),
        Paragraph("1. Synthèse des cycles de révision (A → J)", h2_st),
    ]

    summary_rows = [["Cycle", "Intitulé", "Statut", "Comptes", "Diligences", "Solde net"]]
    for c in cycles:
        total_net = sum(float(ls.get("solde_net", 0.0)) for ls in c.get("lead_sheet", []))
        summary_rows.append([
            c.get("cycle_code", ""),
            Paragraph(str(c.get("label") or c.get("cycle_label") or ""), cell_st),
            c.get("status", "A_REVISER"),
            str(len(c.get("lead_sheet", []))),
            f"{c.get('guide_completed_count', 0)}/{c.get('guide_total_count', 0)}",
            f"{total_net:,.2f} €".replace(",", " ").replace(".", ","),
        ])

    tbl = Table(summary_rows, colWidths=[16 * mm, 64 * mm, 26 * mm, 18 * mm, 20 * mm, 34 * mm])
    tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#14291a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dfe8d5")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fbf6")]),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ])
    )
    story.append(tbl)
    story.append(Spacer(1, 8))

    story.append(Paragraph("2. Notes de révision & Questions en suspens", h2_st))
    notes_rows = [["Cycle", "Commentaire réviseur", "Question client"]]
    for c in cycles:
        if c.get("reviewer_comment") or c.get("client_question"):
            notes_rows.append([
                c.get("cycle_code", ""),
                Paragraph(str(c.get("reviewer_comment") or "—"), cell_st),
                Paragraph(str(c.get("client_question") or "—"), cell_st),
            ])
    if len(notes_rows) == 1:
        story.append(Paragraph("Aucun point en suspens ou commentaire bloquant consigné sur les cycles.", cell_st))
    else:
        ntbl = Table(notes_rows, colWidths=[18 * mm, 80 * mm, 80 * mm])
        ntbl.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f4f7f0")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dfe8d5")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ])
        )
        story.append(ntbl)

    story.append(Spacer(1, 10))
    story.append(
        Paragraph(
            f"Document édité par ZLCompta le {datetime.now().strftime('%d/%m/%Y à %H:%M')} — Dossier de travail conforme NEP / PCG 2025.",
            sub_st,
        )
    )
    doc.build(story)
    return buf.getvalue()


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
        if abs(ecart_tva) >= 1.0:
            items.append({
                "id": "TVA-ECART",
                "severity": "BLOCKING" if abs(ecart_tva) >= 50.0 else "WARNING",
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
            parts = st.account_num.split("::", 1)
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
