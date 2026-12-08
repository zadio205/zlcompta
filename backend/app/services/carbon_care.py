"""
Comptabilité Carbone intégrée (méthode EEIO — Environmentally-Extended Input-Output)
& Comptabilité CARE (Comprehensive Accounting in Respect of Ecology — multi-capitaux).
"""
from sqlalchemy.orm import Session
from ..models import Account, CareCapitalItem
from .accounting import compute_financial_statements, compute_trial_balance

CARBON_PRICE_EUR_PER_TON = 85.0  # Prix interne du carbone (€ / tCO2e)


def compute_carbon_and_care(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    accounts_map = {
        a.number: a for a in db.query(Account).filter(Account.company_id == company_id).all()
    }
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    ca = max(1.0, stmts["compte_de_resultat"]["chiffre_affaires"])

    breakdown = []
    total_kg_co2 = 0.0
    for r in balance:
        if r["account_num"].startswith(("60", "61", "62", "64", "21")):
            acc = accounts_map.get(r["account_num"])
            factor = acc.co2_factor_kg_per_eur if acc else 0.15
            spend = max(0.0, r["debit"] - r["credit"])
            if spend > 0 and factor > 0:
                kg = round(spend * factor, 2)
                total_kg_co2 += kg
                breakdown.append({
                    "account_num": r["account_num"],
                    "account_label": r["account_label"],
                    "spend_eur": round(spend, 2),
                    "factor_kg_per_eur": factor,
                    "co2_kg": kg,
                    "co2_tons": round(kg / 1000.0, 3),
                })

    breakdown.sort(key=lambda x: x["co2_kg"], reverse=True)
    total_tons = round(total_kg_co2 / 1000.0, 2)
    carbon_intensity = round(total_kg_co2 / (ca / 1000.0), 2)  # kgCO2e / k€ CA
    shadow_carbon_cost = round(total_tons * CARBON_PRICE_EUR_PER_TON, 2)

    # CARE Multi-capital items
    care_items = (
        db.query(CareCapitalItem)
        .filter(CareCapitalItem.company_id == company_id, CareCapitalItem.fiscal_year_id == fiscal_year_id)
        .all()
    )
    natural_debt = sum(max(0.0, c.preservation_cost - c.actual_spent) for c in care_items if c.capital_type == "NATUREL")
    human_debt = sum(max(0.0, c.preservation_cost - c.actual_spent) for c in care_items if c.capital_type == "HUMAIN")
    total_eco_social_debt = round(natural_debt + human_debt + shadow_carbon_cost, 2)

    net_financial = stmts["compte_de_resultat"]["resultat_net"]
    care_adjusted_profit = round(net_financial - total_eco_social_debt, 2)

    return {
        "carbon": {
            "total_kg_co2": round(total_kg_co2, 2),
            "total_tons_co2": total_tons,
            "intensity_kg_per_keur_ca": carbon_intensity,
            "shadow_carbon_price_eur_per_ton": CARBON_PRICE_EUR_PER_TON,
            "shadow_carbon_liability_eur": shadow_carbon_cost,
            "breakdown": breakdown,
        },
        "care_multi_capital": {
            "financial_net_result": net_financial,
            "natural_capital_debt": round(natural_debt + shadow_carbon_cost, 2),
            "human_capital_debt": round(human_debt, 2),
            "total_ecological_social_debt": total_eco_social_debt,
            "care_sustainable_result": care_adjusted_profit,
            "items": [
                {
                    "id": c.id,
                    "capital_type": c.capital_type,
                    "label": c.label,
                    "preservation_cost": c.preservation_cost,
                    "actual_spent": c.actual_spent,
                    "ecological_debt": round(max(0.0, c.preservation_cost - c.actual_spent), 2),
                    "unit_indicator": c.unit_indicator,
                }
                for c in care_items
            ],
        },
    }
