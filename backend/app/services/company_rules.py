"""Règles communes à la création d'un dossier ou d'un exercice, quel que soit l'écran d'où elle vient."""
from datetime import date

from fastapi import HTTPException

from .edi.validator import is_valid_luhn

# L'art. L123-12 du code de commerce prévoit douze mois ; un premier exercice peut aller jusqu'au 31 décembre de l'année suivante
MAX_FISCAL_YEAR_MONTHS = 24


def check_siren(raw: str) -> str:
    """SIREN en neuf chiffres, clé de contrôle comprise : une faute de frappe est refusée tout de suite."""
    siren = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(siren) != 9:
        raise HTTPException(status_code=400, detail="Le SIREN doit contenir exactement 9 chiffres.")
    if not is_valid_luhn(siren):
        raise HTTPException(
            status_code=400, detail=f"Le SIREN {siren} n'existe pas : sa clé de contrôle est fausse. Vérifiez les chiffres saisis."
        )
    return siren


def check_fiscal_year(start: date, end: date, millesime: int) -> None:
    if end <= start:
        raise HTTPException(status_code=400, detail="La fin de l'exercice doit suivre son début.")
    months = (end.year - start.year) * 12 + end.month - start.month + (end.day >= start.day)
    if months > MAX_FISCAL_YEAR_MONTHS:
        raise HTTPException(
            status_code=400,
            detail=f"Un exercice ne peut pas dépasser {MAX_FISCAL_YEAR_MONTHS} mois : vérifiez les dates ({start:%d/%m/%Y} au {end:%d/%m/%Y}).",
        )
    if not start.year <= millesime <= end.year:
        raise HTTPException(status_code=400, detail=f"Le millésime {millesime} ne correspond pas aux dates de l'exercice.")
