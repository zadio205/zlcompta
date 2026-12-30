"""Textes venus des dossiers (tiers, libellés, noms de fichiers) dans un fichier ouvert par un tableur."""
from __future__ import annotations

import re

_NUMBER = re.compile(r"[-+]?[\d\s.,]+")


def plain_text(value):
    """Un tableur exécuterait, dans un CSV, un texte qui commence comme une formule."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") and not _NUMBER.fullmatch(value):
        return f"'{value}"
    return value


def without_formulas(workbook) -> None:
    """openpyxl transforme en formule tout texte qui commence par « = » : il redevient du texte."""
    for sheet in workbook:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
