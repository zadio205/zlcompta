"""
Règles fiscales calculées, avec leur source officielle. Une règle = une fonction sans base de données, vérifiée par
`tests/test_tax_rules.py` sur les exemples de l'administration.
"""
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from ..millesimes import compute_corporate_tax_is


def year_share(start: date, end: date) -> float:
    """Durée d'un exercice en années (mois de trente jours). BOI-IS-LIQ-20-10 : du 1er janvier au 15 septembre, 8,5/12."""
    stop = end + timedelta(days=1)
    return max(1, (stop.year - start.year) * 360 + (stop.month - start.month) * 30 + min(stop.day, 30) - min(start.day, 30)) / 360


def corporate_tax(result: float, millesime: int, *, turnover: float, share: float, small_owner: bool) -> dict:
    """
    IS (CGI art. 219 I). Taux réduit : chiffre d'affaires ramené à douze mois de 10 M€ au plus, capital libéré et détenu
    à 75 % au moins par des personnes physiques. Son plafond suit la durée de l'exercice.
    """
    reduced = small_owner and turnover / share <= 10_000_000
    return {**compute_corporate_tax_is(result, millesime, reduced, share), "reduced_rate_applies": reduced}


def reduced_rate_cap(millesime: int, *, turnover: float, share: float, small_owner: bool) -> float:
    """Bénéfice imposable au plus au taux réduit, 0 si l'entreprise n'y a pas droit (mêmes conditions que `corporate_tax`)."""
    return corporate_tax(1e12, millesime, turnover=turnover, share=share, small_owner=small_owner)["tranche_reduite_15"]


def social_contribution(tax: float, *, turnover: float, share: float, small_owner: bool) -> float:
    """Contribution de 3,3 % (CGI art. 235 ter ZC), abattement et seuil par période de douze mois."""
    if small_owner and turnover / share < 7_630_000:
        return 0.0
    return round(0.033 * max(0.0, tax - 763_000 * share), 2)


# BOI-CVAE-LIQ-10 du 19/11/2025, § 40 et 170 : taux (%) aux paliers, puis dégrèvement
_CVAE_HIGH = (0.094, 0.169, 0.263, 0.019, 0.28)
_CVAE_LOW = (0.063, 0.113, 0.175, 0.013, 0.19)
_CVAE = {
    2024: (*_CVAE_HIGH, 188), 2025: (*_CVAE_LOW, 125), 2026: (*_CVAE_HIGH, 188), 2027: (*_CVAE_HIGH, 188),
    2028: (*_CVAE_LOW, 125), 2029: (0.031, 0.056, 0.087, 0.006, 0.09, 63),
}


def cvae(value_added: float, millesime: int, *, turnover: float, share: float) -> dict:
    """CVAE due. Le chiffre d'affaires est ramené à une année pleine pour le taux et le dégrèvement ; supprimée en 2030."""
    yearly = turnover / share
    if millesime >= 2030 or yearly < 500_000:
        return {"rate": 0.0, "gross": 0.0, "relief": 0.0, "net": 0.0, "extra": 0.0, "total": 0.0}
    a, b, c, d, top, relief = _CVAE.get(millesime, _CVAE[2024])
    if yearly <= 3_000_000:
        percent = a * (yearly - 500_000) / 2_500_000
    elif yearly <= 10_000_000:
        percent = a + b * (yearly - 3_000_000) / 7_000_000
    elif yearly <= 50_000_000:
        percent = c + d * (yearly - 10_000_000) / 40_000_000
    else:
        percent = top
    percent = float(Decimal(str(round(percent, 9))).quantize(Decimal("0.01"), ROUND_HALF_UP))  # arrondi au centième le plus proche
    # Valeur ajoutée retenue dans la limite de 80 % ou 85 % du chiffre d'affaires (CGI art. 1586 sexies)
    base = min(max(0.0, value_added), turnover * (0.80 if yearly <= 7_600_000 else 0.85))
    gross = round(base * percent / 100, 2)
    relief = min(gross, float(relief)) if yearly < 2_000_000 else 0.0
    net = round(gross - relief, 2)
    if net <= 63:
        net = 0.0
    extra = round(net * 0.474, 2) if millesime == 2025 else 0.0
    return {"rate": percent, "gross": gross, "relief": relief, "net": net, "extra": extra, "total": round(net + extra, 2)}


def sponsorship_reduction(gifts: float, turnover: float) -> float:
    """Mécénat (CGI art. 238 bis) : 60 % jusqu'à 2 M€, 40 % au-delà, dans la limite de 20 000 € ou 5 ‰ du chiffre d'affaires."""
    kept = min(max(0.0, gifts), max(20_000.0, turnover * 0.005))
    return round(min(kept, 2_000_000) * 0.60 + max(0.0, kept - 2_000_000) * 0.40, 2)
