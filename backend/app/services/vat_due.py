"""« Combien de TVA dois-je payer ? » : la déclaration d'une période, avec ce qui peut changer la réponse. Ne modifie rien."""
from datetime import date, timedelta
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import Company, FiscalYear, JournalEntry, TvaPeriodLock
from .edi import compute_tva_declaration
from .missions.etude import lire_pieces
from .payment_forms import vat_form
from .tva import (
    QUARTERLY_LIMIT_CURRENT, QUARTERLY_LIMIT_PREVIOUS, compute_vat, default_period_code, is_vat_settlement, normal_vat_rate, quarter_codes,
    resolve_tva_period_bounds, vat_is_annual, vat_regime, vat_territory,
)


def _check_period(company: Company, fy: FiscalYear, code: str) -> None:
    """La période demandée est celle que ce dossier déclare."""
    regime = vat_regime(company, fy)
    if regime.startswith("FRANCHISE") or vat_territory(company) == "SANS_TVA" or normal_vat_rate(company) == 0.0:
        raise HTTPException(status_code=400, detail="Aucune TVA à payer : dossier en franchise, ou établi en Guyane ou à Mayotte.")
    if vat_is_annual(company, fy):
        if code != "ANNUEL":
            raise HTTPException(status_code=400, detail="Régime simplifié : pas de déclaration au mois ni au trimestre. Demandez periode=ANNUEL (CA12) ; en cours d'année, seuls les acomptes de juillet et de décembre se paient.")
    elif "TRIM" in regime:
        if "T" not in code:
            raise HTTPException(status_code=400, detail="Cet exercice se déclare au trimestre : demandez " + ", ".join(quarter_codes(fy)) + ".")
    elif code == "ANNUEL" or "T" in code:
        raise HTTPException(status_code=400, detail="Ce dossier déclare au mois : demandez la période au format AAAA-MM.")


def _earlier_periods(fy: FiscalYear, quarterly: bool, before: date) -> List[tuple]:
    """Périodes de l'exercice déjà finies avant cette date : code, début, fin."""
    codes = quarter_codes(fy) if quarterly else [f"{y}-{m:02d}" for y in range(fy.start_date.year, fy.end_date.year + 1) for m in range(1, 13)]
    out = []
    for code in codes:
        try:
            start, end, _label = resolve_tva_period_bounds(fy, code)
        except HTTPException:
            continue
        if end < before:
            out.append((end, code))
    return sorted(out)


def _credit_carried(db: Session, company: Company, fy: FiscalYear, start: date, exigibilite: str) -> Optional[float]:
    """Crédit laissé par les périodes sans OD de TVA qui précèdent, ou None si la dernière est liquidée."""
    settlements = [
        e.ecriture_date for e in db.query(JournalEntry).filter(
            JournalEntry.company_id == company.id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.piece_ref.like("CA3-%") | (JournalEntry.source == "TVA_CA3"),
        ) if is_vat_settlement(e)
    ]
    periods = _earlier_periods(fy, "TRIM" in vat_regime(company, fy), start)
    # Une OD datée du dernier jour liquide sa période ; datée du mois suivant, elle liquide la période d'avant
    settled = max((end for end, _code in periods if any(end <= d for d in settlements)), default=None)
    left = [code for end, code in periods if settled is None or end > settled]
    if not left:
        return None
    carried = None
    for code in left:
        vat = compute_vat(db, company.id, fy.id, code, exigibilite)
        credit = vat["credit_reporte"] if carried is None else carried
        carried = max(0.0, round(vat["tva_deductible_abs"] + vat["tva_deductible_immo"] + credit - vat["tva_collectee"], 2))
    return carried


def _turnover(vat: dict) -> float:
    """Chiffre d'affaires et acquisitions taxables, sans les cessions d'immobilisations."""
    return round(sum(r["base_ht"] - r["disposals_base"] for r in vat["by_rate"]), 2)


def _after_simplified_regime(db: Session, company: Company, fy: FiscalYear, vat: dict) -> List[dict]:
    """Ce que le passage automatique de la CA12 à la CA3 ne peut pas régler seul."""
    points: List[dict] = []
    previous = db.query(FiscalYear).filter(FiscalYear.company_id == company.id, FiscalYear.end_date == fy.start_date - timedelta(days=1)).first()
    annual = compute_vat(db, company.id, previous.id, "ANNUEL", vat["exigibilite"]) if previous else None
    if "TRIM" in vat_regime(company, fy):
        last = _turnover(annual) if annual else 0.0
        current = _turnover(compute_vat(db, company.id, fy.id, "ANNUEL", vat["exigibilite"]))
        if last >= QUARTERLY_LIMIT_PREVIOUS or current >= QUARTERLY_LIMIT_CURRENT:
            points.append({
                "code": "SEUIL_TRIMESTRIEL_DEPASSE", "chiffre_affaires_precedent": last, "chiffre_affaires_en_cours": current,
                "libelle": "Chiffre d'affaires au-delà de la limite de la CA3 trimestrielle (1 M€ l'année précédente, 1,1 M€ l'année en cours) : la déclaration est "
                           "mensuelle. Dans la fiche client, choisissez « CA12, puis CA3 mensuelle dès 2027 » : les exercices ouverts avant 2027 restent en CA12.",
            })
    if previous and vat_is_annual(company, previous) and vat["start_date"] == fy.start_date and abs(vat["credit_reporte"]) < 0.01:
        settled = any(is_vat_settlement(e) for e in db.query(JournalEntry).filter(
            JournalEntry.fiscal_year_id == previous.id, JournalEntry.piece_ref.like("CA3-%") | (JournalEntry.source == "TVA_CA3")))
        credit = 0 if settled else vat_form(annual)["credit"]
        if credit:
            points.append({"code": "CREDIT_CA12_NON_REPORTE", "montant": credit,
                           "libelle": "Crédit de la dernière CA12 absent du calcul : son OD de TVA n'est pas passée, ou pas encore reprise en à-nouveaux."})
    return points


def _other_part(db: Session, company: Company, fy: FiscalYear, code: str, start: date, end: date) -> Optional[str]:
    """Trimestre civil à cheval sur deux exercices en CA3 : dates de la part tenue dans l'autre exercice."""
    first = date(start.year, (start.month - 1) // 3 * 3 + 1, 1)
    last = (date(first.year, first.month + 2, 28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    parts = []
    if start > first:
        before = db.query(FiscalYear).filter(FiscalYear.company_id == company.id, FiscalYear.end_date == start - timedelta(days=1)).first()
        if before and not vat_is_annual(company, before):
            parts.append((first, start - timedelta(days=1)))
    if end < last:
        parts.append((end + timedelta(days=1), last))
    return " et ".join(f"du {a:%d/%m/%Y} au {b:%d/%m/%Y}" for a, b in parts) or None


def vat_due(db: Session, company_id: int, fiscal_year_id: int, period: Optional[str] = None, exigibilite: Optional[str] = None, today: Optional[date] = None) -> dict:
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")
    today = today or date.today()
    code = (period or default_period_code(company, fy, today)).strip().upper()
    _check_period(company, fy, code)
    basis = exigibilite or "DEBITS"
    declaration = compute_tva_declaration(db, company_id, fiscal_year_id, code, basis)
    vat = compute_vat(db, company_id, fiscal_year_id, code, basis)
    start, end = vat["start_date"], vat["end_date"]
    points: List[dict] = []

    def point(name: str, label: str, **more) -> None:
        points.append({"code": name, "libelle": label, **more})

    if end >= today:
        point("PERIODE_EN_COURS", "La période n'est pas terminée : le montant est provisoire.")
    other = None
    if exigibilite is None and any(a["account_num"].startswith(("704", "705", "706", "708")) for r in vat["by_rate"] for a in r["accounts"]):
        cash = compute_tva_declaration(db, company_id, fiscal_year_id, code, "ENCAISSEMENTS")
        other = {"exigibilite": "ENCAISSEMENTS", "a_payer": cash["total_a_payer"], "credit_a_reporter": cash["credit_a_reporter"], "avertissements": cash["warnings"]}
        point("EXIGIBILITE_A_CONFIRMER", "Prestations de services : la TVA est due à l'encaissement, sauf option pour les débits. Les deux montants sont donnés.")
    if not vat_is_annual(company, fy):
        if (company.tva_regime or "").upper().startswith("CA12"):
            points += _after_simplified_regime(db, company, fy, vat)
        other_part = _other_part(db, company, fy, code, start, end) if "T" in code else None
        if other_part:
            point("TRIMESTRE_SUR_DEUX_EXERCICES", f"Le trimestre civil est à cheval sur deux exercices : ajoutez la part {other_part}, tenue dans l'autre exercice.")
        carried = _credit_carried(db, company, fy, start, basis)
        gap = round(carried - vat["credit_reporte"], 2) if carried is not None else 0.0
        if gap >= 0.01:
            point("CREDIT_PRECEDENT_NON_REPORTE", "Crédit de TVA des périodes précédentes absent du calcul : leur OD de TVA n'est pas passée.", montant=gap)
        elif gap <= -0.01:
            point("CREDIT_PRECEDENT_DEJA_UTILISE", "Le crédit repris a déjà servi, au moins en partie, sur les périodes précédentes : leur OD de TVA n'est pas passée.", montant=-gap)

    drafts = db.query(JournalEntry.id).filter(
        JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id, JournalEntry.status != "VALIDE",
        JournalEntry.ecriture_date >= start, JournalEntry.ecriture_date <= end,
    ).count()
    if drafts:
        point("BROUILLARD", "Écritures de la période non validées : le montant peut encore bouger.", nombre=drafts)
    waiting = [d for d in lire_pieces(db, company_id) if not d.ecriture_id and d.categorie == "FACTURE" and d.date and start <= d.date <= end]
    if waiting:
        point("FACTURES_NON_SAISIES", "Factures déposées pour cette période et pas encore saisies.", nombre=len(waiting), tva=sum(d.tva for d in waiting) / 100)

    net = round(vat["tva_collectee"] - vat["tva_deductible_totale"], 2)
    lock = db.query(TvaPeriodLock).filter(
        TvaPeriodLock.company_id == company_id, TvaPeriodLock.fiscal_year_id == fiscal_year_id, TvaPeriodLock.start_date == start, TvaPeriodLock.end_date == end,
    ).first()
    if lock and lock.exigibilite != basis:
        locked_vat = compute_vat(db, company_id, fiscal_year_id, code, lock.exigibilite)
        net = round(locked_vat["tva_collectee"] - locked_vat["tva_deductible_totale"], 2)
    return {
        "periode": vat["period_label"], "du": str(start), "au": str(end), "periode_terminee": end < today,
        "regime_tva": vat_regime(company, fy), "formulaire": declaration["form"], "exigibilite": basis,
        "a_payer": declaration["total_a_payer"], "credit_a_reporter": declaration["credit_a_reporter"],
        "tva_collectee": vat["tva_collectee"], "tva_deductible": round(vat["tva_deductible_abs"] + vat["tva_deductible_immo"], 2),
        "dont_immobilisations": vat["tva_deductible_immo"], "credit_reporte": vat["credit_reporte"], "acomptes_payes": vat["acomptes_44581"],
        "par_taux": [{"taux": r["rate"], "base_ht": r["base_ht"], "tva": r["tva_comptabilisee"]} for r in vat["by_rate"] if r["base_ht"] or r["tva_comptabilisee"]],
        "lignes_declaration": declaration["lines"], "autre_exigibilite": other,
        "deja_declaree": {"le": str(lock.locked_at.date()), "exigibilite": lock.exigibilite, "tva_nette": lock.tva_nette, "ecart": round(net - lock.tva_nette, 2)} if lock else None,
        "avertissements": declaration["warnings"], "points_a_regler": points,
    }
