"""« Combien puis-je verser en dividendes ? » : le maximum légal d'après les comptes, puis ce que chaque associé recevrait. Ne modifie rien.

Règles : bénéfice distribuable et réserves (L232-11 du code de commerce), réserve légale (L232-10), paiement dans les neuf mois de la
clôture (L232-13). Prélèvement forfaitaire : 12,8 % et prélèvements sociaux (service-public.gouv.fr, A18796).
"""
from datetime import date
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .accounting import account_totals
from .annual_legal import SARL_FORMS, LegalCase, _equity_below_half, add_months
from .cash_forecast import cash_forecast
from .closing import allocation_entry, balance_by_auxiliary, plan_allocation
from .tax_forms import compute_all_tax_forms
from .third_party_returns.capital_income import INCOME_TAX_RATE, social_rate


def _unbooked_tax(db: Session, case: LegalCase) -> float:
    """IS de l'exercice, net de crédits d'impôt, que les comptes 695 et 698 ne portent pas encore."""
    if not case.is_tax:
        return 0.0
    cells = next(f for f in compute_all_tax_forms(db, case.company.id, case.fy.id)["forms"] if f["code"] == "2572-SD")["cells"]
    tax = cells["APRES_C"] + cells["03"] + cells["A0"]
    booked = sum(t["debit"] - t["credit"] for num, t in account_totals(db, case.company.id, case.fy.id).items() if num.startswith(("695", "698", "699")))
    # Un écart d'arrondi à l'euro n'est pas un impôt oublié
    return round(tax - booked, 2) if tax - booked >= 1 else 0.0


def _simulation(case: LegalCase, amount: float, ceiling: float, year: int) -> dict:
    rate = INCOME_TAX_RATE + social_rate(year) if case.is_tax else None
    out = {
        "montant": amount, "possible": amount <= ceiling + 0.009, "depassement": round(max(0.0, amount - ceiling), 2),
        "taux": round(rate * 100, 1) if rate else None,
        "prelevements": round(amount * rate, 2) if rate else None, "net": round(amount - round(amount * rate, 2), 2) if rate else None, "associes": [],
    }
    if case.associates and abs(sum(float(a.get("shares_pct") or 0) for a in case.associates) - 100) < 0.01:
        for a in case.associates:
            gross = round(amount * float(a["shares_pct"]) / 100, 2)
            out["associes"].append({"associe": a["name"], "part": float(a["shares_pct"]), "brut": gross, "net": round(gross - round(gross * rate, 2), 2) if rate else None})
    return out


def dividend_capacity(db: Session, company_id: int, fiscal_year_id: int, amount: Optional[float] = None, today: Optional[date] = None) -> dict:
    case = LegalCase(db, company_id, fiscal_year_id)  # refuse les formes sans dividendes
    if amount is not None and amount <= 0:
        raise HTTPException(status_code=400, detail="Le montant doit être positif.")
    today = today or date.today()
    balances = balance_by_auxiliary(db, case.fy.id)

    def credit_of(prefix: str) -> float:
        return round(-sum(v["net"] for (num, _aux), v in balances.items() if num.startswith(prefix)), 2)

    points: List[dict] = []

    def point(code: str, label: str, **more) -> None:
        points.append({"code": code, "libelle": label, **more})

    tax = _unbooked_tax(db, case)
    profit = round(case.figures["resultat_net"] - tax, 2)
    capital = float(case.company.capital_social or 0.0)
    plan = plan_allocation(profit, case.form, capital, credit_of)
    reserves = max(0.0, credit_of("1068"))
    retained = plan["ran_anterieur"]
    if profit >= 0:
        # Des pertes plus fortes que le bénéfice s'imputent aussi sur le report et les réserves
        losses_left = round(max(0.0, -credit_of("119")) - plan["pertes_imputees"], 2)
        available = round(plan["distribuable"] + reserves - losses_left, 2)
    else:
        available = round(profit + retained + reserves - max(0.0, -credit_of("119")), 2)
        point("PERTE", "L'exercice est en perte : seuls le report à nouveau et les réserves, une fois la perte absorbée, pourraient être distribués.", montant=profit)
    # Après la distribution, les capitaux propres doivent couvrir le capital et les réserves non distribuables
    locked = sum(max(0.0, credit_of(p)) for p in ("104", "105", "1061", "1062", "1063", "1064", "13", "14")) + plan["reserve_legale"]
    floor = round(case.figures["capitaux_propres"] - tax - capital - locked, 2)
    ceiling = round(max(0.0, min(available, floor)), 2)

    if tax:
        point("IS_NON_COMPTABILISE", "L'impôt calculé n'est pas encore en charge : il est déduit du résultat ici.", montant=tax)
    if not case.fy.is_closed:
        point("COMPTES_PROVISOIRES", "L'exercice n'est pas clôturé : inventaire, amortissements ou impôt peuvent encore changer le résultat.")
    if capital > 0 and credit_of("101") <= 0:
        point("CAPITAL_ABSENT_DES_COMPTES", "Le capital n'est pas au passif de cet exercice : à-nouveaux absents. Ce maximum n'est pas utilisable.")
    if floor < available:
        point("LIMITE_CAPITAUX_PROPRES", "Les capitaux propres limitent la distribution plus que le bénéfice.", montant=floor)
    if _equity_below_half(case):
        point("CAPITAUX_PROPRES_INFERIEURS_MOITIE_CAPITAL", "Capitaux propres inférieurs à la moitié du capital.")
    if abs(case.unallocated) >= 0.01:
        point("RESULTAT_ANTERIEUR_NON_AFFECTE", "Un résultat antérieur reste au compte 12 : il n'est pas compté tant que l'assemblée ne l'a pas affecté.", montant=case.unallocated)
    if credit_of("104") > 0:
        point("PRIMES_NON_COMPTEES", "Primes d'émission, de fusion ou d'apport : distribuables sous conditions, non comptées ici.", montant=credit_of("104"))
    startup = round(sum(v["net"] for (num, _aux), v in balances.items() if num.startswith(("201", "2801"))), 2)
    if startup > 0:
        point("FRAIS_ETABLISSEMENT", "Frais d'établissement non amortis : ils peuvent interdire la distribution si les réserves libres ne les couvrent pas.", montant=startup)
    entry = allocation_entry(db, case.fy)
    if entry:
        point("AFFECTATION_DEJA_PASSEE", "Le résultat est déjà affecté : ce maximum se lit avant cette affectation.",
              ecriture=entry.ecriture_num, dividendes=round(sum(l.credit - l.debit for l in entry.lines if l.account_num.startswith("457")), 2))
    elif case.file.dividends:
        point("DIVIDENDES_DEJA_PREVUS", "Le dossier juridique prévoit déjà des dividendes, compris dans ce maximum.", montant=case.file.dividends)
    if case.form in SARL_FORMS:
        threshold = round((capital + max(0.0, credit_of("104")) + max(0.0, credit_of("455"))) * 0.10, 2)
        point("COTISATIONS_GERANT_MAJORITAIRE", "Gérant majoritaire : la part de ses dividendes au-delà de 10 % du capital, des primes et des comptes courants "
              "supporte des cotisations sociales. Seuil donné pour toute la société, à ramener à sa part.", montant=threshold)
    if not case.is_tax:
        point("SOCIETE_A_L_IR", "Société à l'impôt sur le revenu : les associés sont déjà imposés sur leur part du bénéfice, le prélèvement forfaitaire ne s'applique pas.")
    limit = add_months(case.fy.end_date, 9)
    if today > limit and not case.file.dividends_paid_on:
        point("DELAI_DE_PAIEMENT_DEPASSE", "Neuf mois se sont écoulés depuis la clôture : un paiement demande une prolongation accordée par le président du tribunal.", date=str(limit))
    cash = None
    try:
        forecast = cash_forecast(db, company_id, today, 30)
        cash = {"au": forecast["du"], "solde": forecast["solde_depart"], "point_bas_30_jours": forecast["point_bas"]}
        if (amount or ceiling) > forecast["point_bas"]["solde"]:
            point("TRESORERIE_INSUFFISANTE", "La trésorerie des trente prochains jours ne couvre pas ce montant.", montant=forecast["point_bas"]["solde"])
    except HTTPException:
        point("TRESORERIE_INCONNUE", "Aucun exercice ouvert à ce jour : trésorerie à vérifier.")

    return {
        "exercice": case.fy.label, "forme_juridique": case.form, "maximum": ceiling,
        "resultat_comptable": case.figures["resultat_net"], "is_non_comptabilise": tax, "resultat_retenu": profit,
        "pertes_anterieures_imputees": plan["pertes_imputees"], "reserve_legale_a_doter": plan["reserve_legale"],
        "report_a_nouveau": retained, "reserves_libres": reserves, "plafond_capitaux_propres": floor,
        "date_limite_paiement": str(limit), "tresorerie": cash,
        "simulation": _simulation(case, round(amount, 2), ceiling, today.year) if amount else None, "points_a_regler": points,
    }
