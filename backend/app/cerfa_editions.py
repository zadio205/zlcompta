"""
Éditions des formulaires officiels de la liasse, de la TVA et du solde d'IS.

Le millésime de ZLCompta est l'année de l'exercice (taux, seuils, plan comptable). L'édition est l'année imprimée sur le
formulaire, celle de la campagne de dépôt : un exercice clos le 31 décembre 2025 se déclare sur l'édition 2026.
"""
from datetime import date
from typing import Dict, Optional

# Éditions relevées sur impots.gouv.fr, avec le numéro Cerfa imprimé sur chaque formulaire
CERFA_NUMBERS: Dict[int, Dict[str, str]] = {
    2024: {
        "11084": "11084*25", "11085": "11085*26", "15949": "15949*06", "15948": "15948*06",
        "11176": "11176*26", "15945": "15945*06", "14349": "14349*14",
        "10963": "10963*29", "11417": "11417*25", "12404": "12404*21",
    },
    2025: {
        "11084": "11084*26", "11085": "11085*27", "15949": "15949*07", "15948": "15948*07",
        "11176": "11176*27", "15945": "15945*07", "14349": "14349*15",
        "10963": "10963*30", "11417": "11417*26", "12404": "12404*22",
    },
    2026: {
        "11084": "11084*28", "11085": "11085*28", "15949": "15949*08", "15948": "15948*08",
        "11176": "11176*28", "15945": "15945*08", "14349": "14349*16",
        "10963": "10963*31", "11417": "11417*27", "12404": "12404*23",
    },
}
OFFICIAL_EDITIONS = tuple(sorted(CERFA_NUMBERS))
FIRST_EDITION, LAST_EDITION = OFFICIAL_EDITIONS[0], OFFICIAL_EDITIONS[-1]

# Formulaire → numéro Cerfa sans révision. Le 2072-S est imprimé sans numéro Cerfa.
FORM_CERFA_BASE: Dict[str, str] = {
    **{f"2033-{x}-SD": "15948" for x in "ABCDEFG"},
    **{f"{n}-SD": "15949" for n in (2050, 2051, 2052, 2053, 2054, 2055, 2056, 2057)},
    "2054-bis-SD": "15949",
    **{f"2058-{x}-SD": "15949" for x in "ABC"},
    **{f"2059-{x}-SD": "15949" for x in "ABCDEFG"},
    "2065-SD": "11084", "2065-bis-SD": "11084", "2031-SD": "11085",
    "2035-SD": "11176", "2035-A-SD": "15945", "2035-B-SD": "15945", "2035-E-SD": "15945",
    "2072-S-SD": "", "2072-S-A1-SD": "", "2072-S-A2-SD": "", "2072-C-SD": "14349",
    "3310-CA3-SD": "10963", "3517-S-SD": "11417", "2572-SD": "12404",
}
# Mois entre la fin de la période et le dépôt : la CA3 le mois suivant, la CA12 dans les trois mois, le 2572 le 15 du quatrième
FILING_DELAY = {"3310-CA3-SD": 1, "3517-S-SD": 3, "2572-SD": 4}


def natural_edition(end_date: date, tax_system: str) -> int:
    """
    Édition de la campagne où l'exercice se dépose. À l'impôt sur les sociétés, une clôture en cours d'année se dépose dans
    la campagne de la même année ; à l'impôt sur le revenu, le résultat se déclare toujours l'année suivante.
    """
    closes_with_year = (end_date.month, end_date.day) == (12, 31)
    return end_date.year + (1 if closes_with_year or (tax_system or "").upper() != "IS" else 0)


def edition_info(wanted: int) -> dict:
    """Édition utilisable la plus proche, et ce qu'il faut dire à l'utilisateur quand ce n'est pas la bonne."""
    edition = min(max(wanted, FIRST_EDITION), LAST_EDITION)
    if wanted > LAST_EDITION:
        status, label = "PROVISOIRE", f"Édition {edition}, provisoire : l'édition {wanted} n'est pas dans cette version de ZLCompta"
    elif wanted < FIRST_EDITION:
        status, label = "ANCIENNE", f"Édition {edition} : l'édition {wanted} n'est pas dans ZLCompta"
    else:
        status, label = "OFFICIELLE", f"Édition {edition}"
    return {"edition": edition, "wanted": wanted, "status": status, "label": label}


def edition_for_year(end_date: date, tax_system: str, fy_millesime: int, millesime: Optional[int] = None) -> dict:
    """Édition d'un exercice ; un millésime choisi à la main la décale d'autant."""
    shift = int(millesime) - int(fy_millesime) if millesime else 0
    return edition_info(natural_edition(end_date, tax_system) + shift)


def filing_edition(form_code: str, end_date: date, shift: int = 0) -> dict:
    """Édition d'une déclaration de TVA ou d'un relevé de solde : celle de l'année où il se dépose."""
    return edition_info(end_date.year + (end_date.month - 1 + FILING_DELAY[form_code]) // 12 + shift)


def form_edition(millesime_cfg: dict) -> int:
    """Édition à appliquer aux cases ; sans exercice connu, celle d'une clôture au 31 décembre."""
    known = millesime_cfg.get("form_edition")
    return int(known) if known else edition_info(int(millesime_cfg.get("millesime") or LAST_EDITION) + 1)["edition"]


def cerfa_label(form_code: str, edition: int) -> Optional[str]:
    """Numéro Cerfa et édition d'un formulaire officiel, ou None pour un formulaire hors de cette liste."""
    if form_code not in FORM_CERFA_BASE:
        return None
    number = CERFA_NUMBERS[edition].get(FORM_CERFA_BASE[form_code])
    return f"Cerfa {number} (édition {edition})" if number else f"N° {form_code} (édition {edition})"


def cerfa_number(form_code: str, edition: int, cerfa_base: str = "", revisions: Optional[dict] = None) -> Optional[str]:
    """Numéro Cerfa d'un formulaire : celui de l'imprimé pour la liasse, celui du millésime pour les autres."""
    if form_code in FORM_CERFA_BASE:
        return CERFA_NUMBERS[edition].get(FORM_CERFA_BASE[form_code])
    return (revisions or {}).get(cerfa_base, cerfa_base) or None
