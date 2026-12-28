"""
Lecture d'un fichier TXT, CSV ou Excel dont les colonnes varient d'un logiciel à l'autre, pour la banque et les immobilisations.

Une colonne est trouvée par son titre, sinon déduite du contenu, sinon indiquée par l'utilisateur. Une colonne absente reçoit une
valeur par défaut, toujours montrée avant l'enregistrement. Un montant ou une date ne s'invente pas : ils sont demandés.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from fastapi import HTTPException
from pydantic import ValidationError

from ..schemas import ApiModel
from .payroll_import import (
    HEADER_SEARCH_ROWS,
    SHOWN_PROBLEMS,
    FixedWidth,
    blank_cuts,
    cut_lines,
    decode_text,
    find_columns,
    parse_amount,
    parse_date,
    read_sheets,
    removed_columns,
    text_of,
    title_of,
)

SHOWN_ROWS = 100
Rows = List[List[Any]]


class FileOptions(ApiModel):
    """Choix de l'utilisateur, renvoyés avec le fichier à chaque contrôle puis à l'enregistrement."""

    sheet: Optional[int] = None
    header_row: Optional[int] = None  # rang de la ligne de titres ; -1 : le fichier n'en a pas
    columns: Optional[Dict[str, int]] = None  # rôle -> rang de colonne
    cuts: Optional[List[int]] = None  # texte à largeur fixe : position du premier caractère de chaque colonne, à partir de 1
    cents: bool = False  # montants écrits en centimes, sans virgule
    defaults: Dict[str, str] = {}  # rôle -> valeur des cellules vides ou de la colonne absente


@dataclass(frozen=True)
class Layout:
    """Ce qu'un type de fichier attend : ses colonnes, leurs titres possibles et celles sans lesquelles rien n'est lisible."""

    names: Dict[str, str]  # rôle -> nom montré à l'utilisateur
    titles: Dict[str, Tuple[str, ...]]
    loose: tuple
    excluded: "re.Pattern[str]"
    amounts: Tuple[str, ...]
    dates: Tuple[str, ...]
    is_complete: Callable[[Dict[str, int]], bool]
    guess: Callable[[Rows], Dict[str, int]]
    not_kept: Tuple[str, ...] = ()  # colonnes lues pour un avertissement, mais non reprises
    missing: str = ""  # message quand une colonne indispensable n'est pas trouvée


class CommaSeparated(list):
    """Lignes d'un fichier séparé par des virgules : un montant « 12,50 » sans guillemets y décale les colonnes."""


@dataclass
class Table:
    rows: Rows
    header: int
    columns: Dict[str, int]
    preview: dict
    problems: List[str] = field(default_factory=list)

    @property
    def warnings(self) -> List[str]:
        return self.preview["warnings"]

    def lines(self) -> Iterator[Tuple[int, List[Any]]]:
        """Lignes de données non vides, avec leur numéro dans le fichier."""
        titles = [title_of(c) for c in self.rows[self.header]] if self.header >= 0 else None
        for number, row in enumerate(self.rows[self.header + 1:], start=self.header + 2):
            if not any(text_of(c) for c in row) or [title_of(c) for c in row] == titles:
                continue
            if titles and isinstance(self.rows, CommaSeparated) and any(text_of(c) for c in row[len(titles):]):
                self.problems.append(f"ligne {number} (une virgule en trop décale les colonnes)")
                continue
            yield number, row

    def cell(self, row: List[Any], role: str) -> Any:
        index = self.columns.get(role)
        return row[index] if index is not None and index < len(row) else None

    def text(self, row: List[Any], role: str) -> str:
        value = self.cell(row, role)
        return value.strip() if isinstance(value, str) else text_of(value)

    def finish(self) -> dict:
        self.preview["problems"], self.preview["problems_count"] = self.problems[:SHOWN_PROBLEMS], len(self.problems)
        return self.preview


def parse_options(raw: str, model=FileOptions):
    try:
        return model.model_validate_json(raw or "{}")
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail="Réglages de l'import illisibles.") from exc


def refuse_problems(preview: dict) -> None:
    if preview["problems"]:
        more = preview["problems_count"] - 5
        raise HTTPException(
            status_code=400,
            detail=f"Rien n'est importé : {', '.join(preview['problems'][:5])}{f' et {more} autres' if more > 0 else ''}.",
        )


def _is_value(cell: Any) -> bool:
    for parse in (parse_amount, parse_date):
        try:
            if parse(cell):
                return True
        except ValueError:
            continue
    return False


def _find_header(rows: Rows, layout: Layout) -> Tuple[int, Dict[str, int]]:
    """Première ligne de titres complète, sinon celle qui en reconnaît le plus (deux au moins)."""
    best: Tuple[int, Dict[str, int]] = (-1, {})
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        if any(_is_value(c) for c in row):  # une ligne de données n'est pas une ligne de titres
            continue
        columns = find_columns(row, layout.titles, layout.loose, layout.excluded)
        if len(columns) >= 2 and layout.is_complete(columns):
            return index, columns
        if len(columns) >= 2 and len(columns) > len(best[1]):
            best = index, columns
    return best


def _is_sound(rows: Rows, header: int, columns: Dict[str, int], layout: Layout) -> bool:
    """Un texte découpé aux espaces n'est retenu que si les montants et les dates s'y lisent, quelques lignes de total mises à part."""
    seen = wrong = 0
    body = [r for r in rows[header + 1:] if any(text_of(c) for c in r)]
    for row in body:
        for role, index in columns.items():
            value = row[index] if index < len(row) else None
            if role in layout.amounts or role in layout.dates:
                try:
                    parsed = parse_amount(value) if role in layout.amounts else parse_date(value)
                except ValueError:
                    wrong += 1
                    break
                seen += bool(parsed) and role in layout.amounts
    return seen > 0 and wrong * 4 <= len(body)


def _guess(rows: Rows, layout: Layout) -> Tuple[int, Dict[str, int]]:
    """Rang de la ligne qui précède les données et colonnes déduites du contenu, quelques lignes de tête ou de fin mises à part."""
    filled = [i for i, r in enumerate(rows) if any(text_of(c) for c in r)]
    for start in range(min(10, len(filled))):
        for end in range(len(filled), max(start, len(filled) - 4), -1):
            columns = layout.guess([rows[i] for i in filled[start:end]])
            if columns:
                return filled[start] - 1, columns
    return -1, {}


def _text_rows(raw: bytes, cuts: Optional[List[int]], layout: Layout) -> Rows:
    lines = re.split(r"\r\n|\r|\n", decode_text(raw))
    if cuts:
        return cut_lines(lines, cuts)
    readings: List[Rows] = []
    for separator in ("\t", ";", "|", ","):
        try:
            rows = [list(r) for r in csv.reader(io.StringIO("\n".join(lines), newline=""), delimiter=separator)]
        except csv.Error:
            continue
        if any(len(r) > 1 for r in rows):
            readings.append(CommaSeparated(rows) if separator == "," else rows)
    aligned: List[Rows] = []
    for gap in (2, 1):  # un seul espace peut séparer les milliers d'un montant : essayé en dernier
        for start in range(6):
            found = blank_cuts(lines[start:], gap)
            if len(found) > 1:
                rows = cut_lines(lines, found)
                header, columns = _find_header(rows, layout)
                if (layout.is_complete(columns) and _is_sound(rows, header, columns, layout)) or _guess(rows, layout)[1]:
                    aligned.append(rows)
    for rows in (*readings, *aligned):
        if layout.is_complete(_find_header(rows, layout)[1]):
            return rows
    for rows in (*readings, *aligned):
        if _guess(rows, layout)[1]:
            return rows
    # Rien de sûr : le séparateur qui découpe le plus de lignes de la même façon
    regular = max(readings, key=lambda rows: max(Counter(len(r) for r in rows if len(r) > 1).values()), default=None)
    return regular if regular is not None else cut_lines(lines, blank_cuts(lines))


def read_table(raw: bytes, options: FileOptions, layout: Layout) -> Table:
    if not raw.strip():
        raise HTTPException(status_code=400, detail="Le fichier est vide.")
    sheets = read_sheets(raw, options.cuts, lambda content, cuts: _text_rows(content, cuts, layout))
    found = [_find_header(rows, layout) for _name, rows in sheets]
    sheet = options.sheet if options.sheet is not None else next((i for i, (_h, c) in enumerate(found) if layout.is_complete(c)), 0)
    if not 0 <= sheet < len(sheets):
        raise HTTPException(status_code=400, detail="Feuille introuvable dans le classeur.")
    rows = sheets[sheet][1]
    header, columns = found[sheet]
    guessed = False
    if options.columns is not None:
        width = max(len(r) for r in rows)
        columns = {role: i for role, i in options.columns.items() if role in layout.names and 0 <= i < width}
        header = options.header_row if options.header_row is not None else header
    elif not layout.is_complete(columns):
        guess_header, guess_columns = _guess(rows, layout)
        if guess_columns:
            header, columns, guessed = guess_header, guess_columns, True
    header = max(-1, min(header, len(rows) - 1))
    recognised = layout.is_complete(columns)
    start = max(0, header)
    fixed = isinstance(rows, FixedWidth)
    preview = {
        "sheets": [name for name, _rows in sheets],
        "sheet": sheet,
        "header_row": header,
        "fields": [{"role": role, "name": name} for role, name in layout.names.items()],
        "columns": columns,
        "recognised": recognised,
        "guessed": guessed,
        "cuts": rows.cuts if fixed else [],
        "raw_lines": [l[:400] for l in rows.lines[start:start + 8]] if fixed else [],
        "sample": [[text_of(c)[:60] for c in r] for r in rows[start:start + 8]],
        "removed": removed_columns(rows, header, {i for role, i in columns.items() if role not in layout.not_kept}) if recognised else [],
        "defaults": [], "table": [], "rows": [], "count": 0, "duplicates": 0, "total": 0.0,
        "warnings": [], "problems": [], "problems_count": 0,
    }
    table = Table(rows, header, columns, preview)
    if not recognised:
        table.problems.append(layout.missing)
    elif guessed:
        table.warnings.append("Ce fichier n'a pas de titres reconnus : les colonnes sont déduites de son contenu. Vérifiez-les.")
    if sum(1 for _h, c in found if layout.is_complete(c)) > 1:
        table.warnings.append(f"Plusieurs feuilles contiennent des données. Seule « {sheets[sheet][0]} » est lue.")
    return table


def read_amount(cell: Any, cents: bool) -> Decimal:
    amount = parse_amount(cell)
    if cents:
        if amount % 1:
            raise ValueError
        amount /= 100
    return amount


def default_date(options: FileOptions, role: str) -> Optional[date]:
    """Date choisie pour les lignes qui n'en ont pas. None tant que l'utilisateur ne l'a pas donnée."""
    try:
        return parse_date(options.defaults.get(role, ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date par défaut illisible.") from exc


def default_entry(layout: Layout, table: Table, role: str, lines: int, value: str, kind: str = "text", note: str = "", required: bool = False,
                  choices: Tuple[str, ...] = ()) -> dict:
    """Colonne ajoutée ou complétée, à montrer. `kind` vaut « info » quand la valeur ne se choisit pas."""
    return {
        "role": role, "name": layout.names[role], "absent": role not in table.columns, "lines": lines, "value": value, "kind": kind,
        "note": note, "required": required, "choices": list(choices),
    }


def listed(numbers: List[int]) -> str:
    return ", ".join(map(str, numbers[:8])) + (f" et {len(numbers) - 8} autres" if len(numbers) > 8 else "")


# === COLONNES D'UN TABLEAU SANS TITRES ===
def grid(rows: Rows) -> List[List[Any]]:
    """Cellules rangées par colonne."""
    return [[r[i] if i < len(r) else None for r in rows] for i in range(max((len(r) for r in rows), default=0))]


def is_date_column(cells: List[Any], first_year: int) -> bool:
    try:
        days = [parse_date(c) for c in cells]
    except ValueError:
        return False
    return all(d is not None and first_year <= d.year <= date.today().year + 1 for d in days)


def amount_columns(cells: List[List[Any]], taken: List[int]) -> Dict[int, List[Decimal]]:
    """Colonnes entièrement numériques. Si certaines ont des centimes, les autres sont des numéros ou des durées."""
    found = {}
    for index, column in enumerate(cells):
        if index in taken:
            continue
        try:
            values = [parse_amount(c) for c in column]
        except ValueError:
            continue
        if any(values):
            found[index] = values
    decimals = {i: v for i, v in found.items() if any(isinstance(c, float) or re.search(r"[.,]\d{1,2}\D*$", text_of(c)) for c in cells[i])}
    return decimals or found


def text_column(cells: List[List[Any]], taken: List[int]) -> Optional[int]:
    texts = [i for i, c in enumerate(cells) if i not in taken and any(re.search(r"[^\W\d_]{2}", text_of(v)) for v in c)]
    return max(texts, key=lambda i: sum(len(text_of(v)) for v in cells[i])) if texts else None
