"""
Lecture des écritures de paie exportées par n'importe quel logiciel (Silae, PayFit, Fulll, ACD…), et passage en brouillard.

Chaque logiciel a ses modèles d'export, souvent réglables : il n'existe donc pas un format à reconnaître, mais des
colonnes. Elles sont trouvées par leur titre, sinon déduites de leur contenu, sinon indiquées par l'utilisateur. Rien n'est deviné en silence :
une ligne illisible, un écart ou un compte inconnu est montré avant l'enregistrement.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
import xlrd
from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..database import take_write_lock
from ..models import Account, FiscalYear, Journal, JournalEntry
from ..schemas import ApiModel, JournalEntryCreate
from .accounting import ACCOUNT_NUMBER, PCG_2025_START, create_journal_entry
from .imports_mass import decode_fec_bytes

SOURCE = "IMPORT_PAIE"
HEADER_SEARCH_ROWS = 40
SHOWN_LINES = 300
SHOWN_PROBLEMS = 20

# Titres de colonnes, sans accent ni ponctuation, du plus sûr au moins sûr. Relevés dans le FEC, dans les modèles
# d'export publiés par des utilisateurs de Silae (Pennylane, EC_/LI_) et dans les libellés usuels des exports de paie.
TITLES: Dict[str, Tuple[str, ...]] = {
    "account": (
        "comptenum", "numero de compte", "n de compte", "no de compte", "numero compte", "num compte", "n compte", "numerocompte",
        "li compte", "compte general", "numero de compte general", "compte comptable", "code compte", "compte",
        "account number", "account code", "general account", "account",
    ),
    "account_label": (
        "comptelib", "libelle de compte", "libelle du compte", "libelle compte", "libellecompte", "intitule du compte",
        "intitule de compte", "intitule compte", "nom du compte", "account name", "account label",
    ),
    "date": (
        "ecrituredate", "date d ecriture", "date de l ecriture", "date ecriture", "date comptable", "ec date", "date",
        "date de piece", "date piece", "piecedate", "entry date", "posting date",
    ),
    "journal": ("journalcode", "code journal", "ec code journal", "code du journal", "journal", "journal code"),
    "piece": (
        "pieceref", "numero de piece", "n de piece", "no de piece", "numero piece", "n piece", "li piece", "reference piece",
        "ref piece", "piece", "reference", "document number",
    ),
    "entry_num": ("ecriturenum", "numero d ecriture", "n d ecriture", "numero ecriture", "n ecriture", "ec numero"),
    "label": (
        "ecriturelib", "libelle de l ecriture", "libelle d ecriture", "libelle ecriture", "libelle de ligne", "libelle ligne",
        "li libelle", "libelle", "libelle de piece", "intitule", "description", "label",
    ),
    "debit": ("debit", "montant debit", "montant au debit", "li debit", "debit eur", "debit euros", "debit en euros", "debit amount"),
    "credit": ("credit", "montant credit", "montant au credit", "li credit", "credit eur", "credit euros", "credit en euros", "credit amount"),
    "amount": ("montant", "montant eur", "montant en euros", "amount"),
    "sense": ("sens", "sens de l ecriture", "sens ecriture", "sens d c", "d c", "dc", "debit credit", "direction"),
    "aux": ("compauxnum", "compte auxiliaire", "numero de compte auxiliaire", "code auxiliaire", "auxiliaire", "compte tiers", "code tiers"),
    "aux_label": ("compauxlib", "libelle auxiliaire", "libelle du compte auxiliaire", "libelle tiers", "nom du tiers"),
    "analytic": (
        "section analytique", "code analytique", "code section analytique", "analytique", "axe analytique", "code section", "li anal01",
        "famille de categories", "centre de cout",
    ),
}

# Titres abrégés ou composés, essayés quand aucun des titres ci-dessus ne convient. L'ordre compte : « libellé du compte »
# est un intitulé avant d'être un libellé.
_LOOSE_TITLES = (
    ("account_label", re.compile(r"\b(lib\w*|intitule|nom|designation)\b.*\b(compte|cpte|cpt)\b")),
    ("aux", re.compile(r"\b(aux\w*|tiers)\b")),
    ("account", re.compile(r"((n|no|num|numero|code) )?((de|du) )?(compte|cpte|cpt)( (general|gen|comptable|compta|cpta|imputation|imputes?))?")),
    ("debit", re.compile(r"d|.*\bdebit(s|eur)?\b(?!.*\bcredit).*")),
    ("credit", re.compile(r"c|(?!.*\bdebit).*\bcredit(s|eur)?\b.*")),
    ("sense", re.compile(r"s|sens\b.*")),
    ("amount", re.compile(r"(montant|mt|mnt|somme|valeur)\b.*")),
    ("date", re.compile(r"(date|dt)\b.*|jour|.*\bdate")),
    ("entry_num", re.compile(r"(n|no|num|numero)\b.*\b(ecriture|ecr|mouvement|mvt)")),
    ("piece", re.compile(r".*\b(piece|pce)\b.*")),
    ("journal", re.compile(r".*\b(journal|jal|jnl)\b.*")),
    ("label", re.compile(r"(lib\w*|designation|commentaire)\b.*")),
    ("analytic", re.compile(r".*\b(analytique|section)\b.*")),
)
_NOT_A_COLUMN = re.compile(r"\b(devise|echeance|ech|lettrage|validation|naissance|taux|tva)\b")
_SENSES = {"d": 1, "debit": 1, "db": 1, "dt": 1, "+": 1, "c": -1, "credit": -1, "cr": -1, "ct": -1, "-": -1}


class PayrollFileOptions(ApiModel):
    """Choix de l'utilisateur, renvoyés avec le fichier à chaque contrôle puis à l'enregistrement."""

    sheet: Optional[int] = None
    header_row: Optional[int] = None  # rang de la ligne de titres ; -1 : le fichier n'en a pas
    columns: Optional[Dict[str, int]] = None  # rôle -> rang de colonne
    cuts: Optional[List[int]] = None  # texte à largeur fixe : position du premier caractère de chaque colonne, à partir de 1
    cents: bool = False  # montants écrits en centimes, sans virgule
    journal_code: str = ""
    entry_date: Optional[date] = None  # pour les lignes que le fichier ne date pas
    accounts: Dict[str, str] = {}  # compte du fichier -> compte du dossier
    create_accounts: bool = False
    one_line_per_account: bool = False
    label: str = ""  # libellé et pièce, quand le fichier n'en donne pas
    piece_ref: str = ""


def title_of(cell: Any) -> str:
    text = unicodedata.normalize("NFKD", str(cell if cell is not None else ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def text_of(cell: Any) -> str:
    if cell is None:
        return ""
    if isinstance(cell, float) and cell.is_integer():  # Excel rend 641100 sous la forme 641100.0
        return str(int(cell))
    if isinstance(cell, datetime):
        return f"{cell:%d/%m/%Y}"
    if isinstance(cell, date):
        return f"{cell:%d/%m/%Y}"
    return re.sub(r"\s+", " ", str(cell)).strip()


# === LECTURE DU FICHIER ===
def find_columns(row: List[Any], known: Dict[str, Tuple[str, ...]] = TITLES, loose: tuple = _LOOSE_TITLES, excluded=_NOT_A_COLUMN) -> Dict[str, int]:
    titles: Dict[str, int] = {}
    for index, cell in enumerate(row):
        titles.setdefault(title_of(cell), index)
    found, used = {}, set()
    for role, names in known.items():
        index = next((titles[n] for n in names if n in titles and titles[n] not in used), None)
        if index is not None:
            found[role] = index
            used.add(index)
    for role, pattern in loose:
        if role not in found:
            index = next((i for t, i in titles.items() if i not in used and pattern.fullmatch(t) and not excluded.search(t)), None)
            if index is not None:
                found[role] = index
                used.add(index)
    return found


def removed_columns(rows: List[List[Any]], header: int, used: Any) -> List[dict]:
    """Colonnes remplies du fichier dont ZLCompta n'a pas besoin : leur nom et un exemple, pour que l'utilisateur vérifie qu'elles ne manquent pas."""
    examples: Dict[int, str] = {}
    for row in rows[header + 1:]:
        for index, cell in enumerate(row):
            if index not in examples and index not in used and (text := text_of(cell)):
                examples[index] = text[:40]
    titles = rows[header] if header >= 0 else []
    return [
        {"index": i, "name": (text_of(titles[i]) if i < len(titles) else "")[:60] or f"Colonne {i + 1}", "example": examples[i]} for i in sorted(examples)
    ]


def _is_complete(columns: Dict[str, int]) -> bool:
    return "account" in columns and ({"debit", "credit"} <= columns.keys() or "amount" in columns)


def _find_header(rows: List[List[Any]]) -> Tuple[int, Dict[str, int]]:
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        columns = find_columns(row)
        if _is_complete(columns):
            return index, columns
    return -1, {}


class FixedWidth(list):
    """Lignes d'un fichier à largeur fixe, remises en colonnes titrées : une par ligne du fichier, pour citer la bonne."""

    layout = "à largeur fixe"
    lines: List[str] = []  # texte d'origine, montré quand le découpage est à régler
    cuts: List[int] = []
    first_line = 1  # numéro, dans le fichier, de la ligne qui porte ici les titres ; 0 si elle est ajoutée


_FIXED_TITLES = [
    "Numéro de compte", "Intitulé du compte", "Compte auxiliaire", "Code journal", "Date", "Libellé", "Numéro de pièce", "Sens", "Montant",
    "Section analytique",
]
_UNREADABLE = ["?"] + [None] * 7 + ["illisible", None]

# Quadra, ligne « M » : compte (2-9), journal (10-11), folio, date JJMMAA (15-20), libellé (22-41), sens (42), montant signé
# en centimes (43-55), pièce (100-107), journal sur 3 (111-113), libellé long (117-146).
_QUADRA = re.compile(r"M(.{8})(.{2}).{3}(\d{6}).(.{20})([DC])([+\- 0]\d{12})")
# Sage PNM : journal, date JJMMAA, type de pièce, compte, type de compte, auxiliaire, référence, libellé, mode de paiement,
# échéance, sens, montant. La première ligne est le nom de la société.
_PNM = re.compile(r"(.{3})(\d{6}).{2}(.{13})(.)(.{13})(.{13})(.{25}).(?:\d{6}| {6})([DC])([ \d.,-]{20})")

# Ciel (XIMPORT) : numéro, journal, date AAAAMMJJ, échéance, pièce, compte, libellé, montant, sens, pointage et analytique,
# intitulé du compte.
_CIEL = re.compile(r"(.{5})(.{2})(\d{8})(?:\d{8}| {8})(.{12})(.{11})(.{25})([ \d.,-]{13})([DC])(?:.{18}(.{0,34}))?")


def _quadra_rows(lines: List[str]) -> Optional[FixedWidth]:
    entries = [l for l in lines if l.startswith("M")]
    if not entries or sum(bool(_QUADRA.match(l)) for l in entries) * 2 <= len(entries):
        return None
    labels = {l[1:9].strip(): l[9:39].strip() for l in lines if l.startswith("C")}
    rows = FixedWidth([_FIXED_TITLES])
    rows.layout, rows.first_line = "Quadra (ASCII)", 0
    for line in lines:
        match = _QUADRA.match(line)
        if match:
            account, journal, day, label, sense, cents = (g.strip() for g in match.groups())
            amount = Decimal(cents) / 100
            rows.append([
                account, labels.get(account), None, line[110:113].strip() or journal, day, line[116:146].strip() or label,
                line[99:107].strip(), sense, f"{amount:.2f}", None,
            ])
        elif line.startswith("M"):
            rows.append(list(_UNREADABLE))
        else:
            rows.append([])
            if line.startswith("I") and rows[-2]:  # répartition analytique de la ligne qui précède
                rows[-2][-1] = line[19:29].strip()
    return rows


def _pnm_rows(lines: List[str]) -> Optional[FixedWidth]:
    entries = [l for l in lines[1:] if l.strip()]
    if not entries or sum(bool(_PNM.match(l)) for l in entries) * 2 <= len(entries):
        return None
    rows = FixedWidth([_FIXED_TITLES])
    rows.layout = "Sage (PNM)"
    if _PNM.match(lines[0]):  # fichier sans le nom de la société
        rows.first_line, lines = 0, ["", *lines]
    for line in lines[1:]:
        match = _PNM.match(line)
        if match:
            journal, day, account, kind, aux, reference, label, sense, amount = (g.strip() for g in match.groups())
            if kind == "A":  # ligne analytique : elle répète un montant déjà passé en comptabilité générale
                rows.append([])
                if len(rows) > 2 and rows[-2]:
                    rows[-2][-1] = aux or "analytique"
                continue
            rows.append([account, None, aux, journal, day, label, reference or line[105:112].strip(), sense, amount, None])
        else:
            rows.append(list(_UNREADABLE) if line.strip() else [])
    return rows


def _ciel_rows(lines: List[str]) -> Optional[FixedWidth]:
    entries = [l for l in lines if l.strip()]
    if not entries or sum(bool(_CIEL.match(l)) for l in entries) * 2 <= len(entries):
        return None
    rows = FixedWidth([_FIXED_TITLES])
    rows.layout, rows.first_line = "Ciel (XIMPORT)", 0
    for line in lines:
        match = _CIEL.match(line)
        if match:
            _number, journal, day, piece, account, label, amount, sense, name = ((g or "").strip() for g in match.groups())
            rows.append([account, name, None, journal, day, label, piece, sense, amount, None])
        else:
            rows.append(list(_UNREADABLE) if line.strip() else [])
    return rows


def cut_lines(lines: List[str], cuts: List[int]) -> FixedWidth:
    starts = sorted({max(1, c) for c in cuts})[:100] or [1]
    ends = [*(c - 1 for c in starts[1:]), None]
    rows = FixedWidth([l[a - 1:b].strip() for a, b in zip(starts, ends)] if l.strip() else [] for l in lines)
    rows.lines, rows.cuts = lines, starts
    return rows


def blank_cuts(lines: List[str], gap: int = 1) -> List[int]:
    """Début des colonnes d'un texte aligné : là où finit un blanc commun à toutes les lignes, large d'au moins `gap`."""
    filled = [l for l in lines[:2000] if l.strip()]  # le découpage est ensuite vérifié sur tout le fichier
    width = max((len(l) for l in filled), default=0)
    used = [any(i < len(l) and l[i] != " " for l in filled) for i in range(min(width, 2000))]
    return [i + 1 for i, u in enumerate(used) if u and not any(used[max(0, i - gap):i])]


def _amounts_of(rows: List[List[Any]], index: int) -> Optional[List[Decimal]]:
    try:
        amounts = [parse_amount(r[index] if index < len(r) else None) for r in rows]
    except ValueError:
        return None
    return amounts if any(amounts) else None


_ACCOUNT_CELL = re.compile(r"[4-7]\d{2}[0-9A-Za-z]{0,17}")


def _shows_accounts(rows: List[List[Any]]) -> bool:
    width = max((len(r) for r in rows), default=0)
    return any(all(i < len(r) and _ACCOUNT_CELL.fullmatch(text_of(r[i])) for r in rows) for i in range(width))


def _guess_in(rows: List[List[Any]]) -> Dict[str, int]:
    """
    Colonnes d'un tableau sans titres, d'après son contenu. Les montants ne sont retenus que si une seule lecture équilibre
    l'ensemble ; dans le doute, rien n'est proposé.
    """
    width = max(len(r) for r in rows)
    cells = [[text_of(r[i]) if i < len(r) else "" for r in rows] for i in range(width)]

    def is_day(value: str) -> bool:
        try:
            day = parse_date(value)
        except ValueError:
            return False
        return day is not None and 2000 <= day.year < 2100

    account = next((i for i, c in enumerate(cells) if len(set(c)) > 1 and all(_ACCOUNT_CELL.fullmatch(v) for v in c)), None)
    if account is None:
        return {}
    columns = {"account": account}
    day = next((i for i, c in enumerate(cells) if i != account and all(is_day(v) for v in c)), None)
    if day is not None:
        columns["date"] = day
    sense = next((i for i, c in enumerate(cells) if {_SENSES.get(title_of(v) or v) for v in c} == {1, -1}), None)
    amounts = {i: a for i in range(width) if i not in (account, day, sense) and (a := _amounts_of(rows, i))}
    with_cents = {i: a for i, a in amounts.items() if any(re.search(r"[.,]\d{1,2}\D*$", v) for v in cells[i])}
    amounts = with_cents or amounts  # un numéro de ligne ou d'écriture n'a pas de centimes

    found: List[Tuple[Dict[str, int], List[Decimal]]] = []
    costs = [v[0] == "6" for v in cells[account]]
    for i, left in amounts.items():
        for j, right in amounts.items():
            if i < j and sum(left) == sum(right) and not any(x and y for x, y in zip(left, right)):
                signed = [x - y for x, y in zip(left, right)]
                # Les charges sont au débit : c'est ce qui dit laquelle des deux colonnes est le débit
                charged = sum(v for v, cost in zip(signed, costs) if cost)
                if charged > 0:
                    found.append(({"debit": i, "credit": j}, signed))
                elif charged < 0:
                    found.append(({"debit": j, "credit": i}, [-v for v in signed]))
    for i, values in amounts.items():
        if sense is not None:
            signed = [_SENSES[title_of(v) or v] * n for v, n in zip(cells[sense], values)]
            if not sum(signed):
                found.append(({"sense": sense, "amount": i}, signed))
        elif not sum(values):
            found.append(({"amount": i}, values))
    # Un même montant peut figurer deux fois (débit et crédit, puis montant et sens) : ce n'est pas un doute
    if not found or any(signed != found[0][1] for _c, signed in found):
        return {}
    columns.update(found[0][0])
    texts = [i for i, c in enumerate(cells) if i not in columns.values() and any(re.search(r"[^\W\d_]{2}", v) for v in c)]
    if texts:
        columns["label"] = max(texts, key=lambda i: sum(len(v) for v in cells[i]))
    return columns


def _guess_columns(rows: List[List[Any]]) -> Tuple[int, Dict[str, int]]:
    """Rang de la dernière ligne avant les écritures (-1 si aucune) et colonnes déduites du contenu."""
    useful = [any(text_of(c) for c in r) and not any(isinstance(c, str) and "total" in c.lower() and "total" in title_of(c).split() for c in r) for r in rows]
    for start in range(min(10, len(rows))):
        body = [r for r, keep in zip(rows[start:], useful[start:]) if keep]
        if len(body) < 2 or not _shows_accounts(body[:max(2, min(50, len(body) - 3))]):
            continue
        for end in range(len(body), max(1, len(body) - 4), -1):  # quelques lignes de fin sans écriture
            columns = _guess_in(body[:end])
            if columns:
                return start - 1, columns
        break
    return -1, {}


def _is_sound(rows: List[List[Any]]) -> bool:
    """Le découpage donne des colonnes titrées et des montants équilibrés, ou des colonnes que le contenu désigne."""
    header, columns = _find_header(rows)
    if not columns:
        return bool(_guess_columns(rows)[1])
    read = _read_lines(rows, header + 1, columns, PayrollFileOptions())
    return bool(read["lines"]) and not read["problems"] and not _gap(read["lines"])


def decode_text(raw: bytes) -> str:
    text = raw.decode("utf-16", errors="replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else decode_fec_bytes(raw)
    if "\x00" in text:
        raise HTTPException(status_code=400, detail="Ce fichier n'est ni un tableur ni un fichier texte lisible.")
    return text.lstrip("\ufeff")


def _text_rows(raw: bytes, cuts: Optional[List[int]]) -> List[List[Any]]:
    text = decode_text(raw)
    lines = re.split(r"\r\n|\r|\n", text)
    if cuts:
        return cut_lines(lines, cuts)
    fixed = _quadra_rows(lines) or _pnm_rows(lines) or _ciel_rows(lines)
    if fixed:
        return fixed
    readings = []
    for separator in ("\t", ";", "|", ","):
        try:
            readings.append([list(r) for r in csv.reader(io.StringIO(text, newline=""), delimiter=separator)])
        except csv.Error:
            continue
    # Texte aligné par des espaces, avec au besoin quelques lignes de présentation au-dessus
    # Un blanc de deux caractères d'abord : un seul peut séparer les milliers d'un montant
    aligned, tried = [], set()
    for gap in (2, 1):
        for start in range(6):
            found = tuple(blank_cuts(lines[start:], gap))
            if len(found) > 2 and found not in tried:
                tried.add(found)
                rows = cut_lines(lines, list(found))
                if _is_sound(rows):
                    aligned.append(rows)
    for understand in (_find_header, _guess_columns):
        for rows in (*readings, *aligned):
            if understand(rows)[1]:
                return rows
    widest = max(readings, key=lambda rows: max((len(r) for r in rows), default=0), default=[])
    return widest if max((len(r) for r in widest), default=0) > 1 else cut_lines(lines, blank_cuts(lines))


def _xls_cell(cell, datemode: int) -> Any:
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate_as_datetime(cell.value, datemode)
        except (ValueError, OverflowError):
            return cell.value
    return None if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR) else cell.value


def read_sheets(raw: bytes, cuts: Optional[List[int]] = None, text_rows=_text_rows) -> List[Tuple[str, List[List[Any]]]]:
    """Feuilles non vides du fichier. Le contenu fait foi, pas l'extension : un « .xls » est souvent du texte."""
    try:
        if raw[:4] == b"\xd0\xcf\x11\xe0":  # ancien Excel, celui que produisent les modèles d'export de Silae
            book = xlrd.open_workbook(file_contents=raw)
            sheets = [(s.name, [[_xls_cell(c, book.datemode) for c in s.row(i)] for i in range(s.nrows)]) for s in book.sheets()]
        elif raw[:2] == b"PK":
            workbook = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            sheets = [(s.title, [list(r) for r in s.iter_rows(values_only=True)]) for s in workbook.worksheets]
            workbook.close()
        elif raw[:4] == b"%PDF":
            raise HTTPException(status_code=400, detail="Un PDF ne contient pas les écritures. Exportez-les en Excel, en CSV ou au format FEC.")
        elif raw.lstrip(b"\xef\xbb\xbf \r\n\t")[:1] == b"<":
            raise HTTPException(status_code=400, detail="Ce fichier est une page web ou du XML. Ouvrez-le dans Excel et enregistrez-le en .xlsx.")
        else:
            sheets = [("", text_rows(raw, cuts))]
    except HTTPException:
        raise
    except Exception as exc:  # fichier abîmé ou protégé : les bibliothèques lèvent des erreurs très diverses
        raise HTTPException(status_code=400, detail="Classeur illisible : il est abîmé ou protégé par un mot de passe.") from exc
    sheets = [(name, rows) for name, rows in sheets if any(text_of(c) for r in rows for c in r)]
    if not sheets:
        raise HTTPException(status_code=400, detail="Le fichier est vide.")
    return sheets


def parse_amount(cell: Any) -> Decimal:
    """Montant au centime. Lève ValueError plutôt que de lire zéro ou d'arrondir un nombre mal compris."""
    if cell is None:
        return Decimal(0)
    if isinstance(cell, bool):
        raise ValueError
    if isinstance(cell, (int, float)):  # reste de calcul d'Excel : 0.1 + 0.2
        value = Decimal(repr(cell))
        if not value.is_finite():
            raise ValueError
        return value.quantize(Decimal("0.01"))
    text = re.sub(r"[\s€'’]|EUR", "", str(cell).replace("\u2212", "-"), flags=re.I)
    if text in ("", "-"):
        return Decimal(0)
    negative = text[0] == "-" or text[-1] == "-" or (text[0] == "(" and text[-1] == ")")
    text = text.strip("()+-")
    if "," in text and "." in text:
        thousands = "." if text.rfind(",") > text.rfind(".") else ","
        text = text.replace(thousands, "")
    elif text.count(".") > 1 or text.count(",") > 1:
        text = text.replace(".", "").replace(",", "")
    if not re.fullmatch(r"\d+(?:[.,]\d*)?|[.,]\d+", text):
        raise ValueError
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError from exc
    cents = value.quantize(Decimal("0.01"))
    if cents != value:  # « 1,234 » : mille ou un virgule deux ?
        raise ValueError
    return -cents if negative else cents


def parse_date(cell: Any) -> Optional[date]:
    """Date de la cellule, None si elle est vide. Lève ValueError si elle est illisible."""
    if isinstance(cell, datetime):
        return cell.date()
    if isinstance(cell, date):
        return cell
    text = text_of(cell)
    if not text:
        return None
    if isinstance(cell, (int, float)) and 36526 <= cell < 73051:  # date d'Excel restée au format nombre
        return date(1899, 12, 30) + timedelta(days=int(cell))
    text, _space, time = text.replace("T", " ", 1).partition(" ")
    if time and not re.fullmatch(r"[\d:.,h+ -]+(Z|UTC|GMT|CET)?", time):  # une date suivie d'un libellé n'est pas une colonne de dates
        raise ValueError
    for pattern, order in (
        (r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", "ymd"),
        (r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})", "dmy"),
        (r"((?:19|20)\d{2})(0[1-9]|1[0-2])(\d{2})", "ymd"),
        (r"(\d{2})(\d{2})(\d{4}|\d{2})", "dmy"),
    ):
        match = re.fullmatch(pattern, text)
        if match:
            parts = dict(zip(order, (int(p) for p in match.groups())))
            return date(parts["y"] + (2000 if parts["y"] < 100 else 0), parts["m"], parts["d"])
    raise ValueError


def _line_amounts(cell, columns: Dict[str, int], cents: bool) -> Tuple[Decimal, Decimal]:
    if "debit" in columns and "credit" in columns:
        debit, credit = parse_amount(cell("debit")), parse_amount(cell("credit"))
    else:
        amount = parse_amount(cell("amount"))
        sense = title_of(cell("sense")) or text_of(cell("sense"))
        if "sense" in columns and amount:
            if sense not in _SENSES:
                raise ValueError
            amount *= _SENSES[sense]
        debit, credit = max(amount, Decimal(0)), max(-amount, Decimal(0))
    if cents:
        if debit % 1 or credit % 1:
            raise ValueError
        debit, credit = debit / 100, credit / 100
    # Un débit négatif est un crédit : une écriture n'enregistre que des montants positifs
    return max(debit, Decimal(0)) + max(-credit, Decimal(0)), max(credit, Decimal(0)) + max(-debit, Decimal(0))


def _read_lines(rows: List[List[Any]], first: int, columns: Dict[str, int], options: PayrollFileOptions) -> dict:
    lines, problems = [], []
    totals = undated = 0
    for number, row in enumerate(rows[first:], start=first + (rows.first_line if isinstance(rows, FixedWidth) else 1)):
        if not any(text_of(c) for c in row):
            continue

        def cell(role: str) -> Any:
            index = columns.get(role)
            return row[index] if index is not None and 0 <= index < len(row) else None

        account = re.sub(r"[\s.]", "", text_of(cell("account")))
        if title_of(account).startswith(("total", "soustotal", "sous total")):
            totals += 1
            continue
        if title_of(cell("account")) in TITLES["account"]:  # titres répétés en haut de page
            continue
        try:
            debit, credit = _line_amounts(cell, columns, options.cents)
        except ValueError:
            problems.append(f"Ligne {number} : montant ou sens illisible.")
            continue
        if not account:
            if any("total" in title_of(c).split() for c in row):
                totals += 1
            elif debit or credit:
                problems.append(f"Ligne {number} : montant sans numéro de compte.")
            continue
        if not debit and not credit:
            continue
        try:
            day = parse_date(cell("date"))
        except ValueError:
            problems.append(f"Ligne {number} : date « {text_of(cell('date'))} » illisible.")
            continue
        if day is None:
            undated += 1
            day = options.entry_date
        common = {
            "day": day, "source": account, "account_label": text_of(cell("account_label"))[:200], "label": text_of(cell("label"))[:250],
            "piece": text_of(cell("piece"))[:80], "entry_num": text_of(cell("entry_num")), "journal": text_of(cell("journal")).upper(),
            "aux": text_of(cell("aux"))[:30], "aux_label": text_of(cell("aux_label"))[:150], "analytic": bool(text_of(cell("analytic"))),
        }
        # Une même ligne au débit et au crédit : deux lignes d'écriture
        if debit:
            lines.append({**common, "debit": debit, "credit": Decimal(0)})
        if credit:
            lines.append({**common, "debit": Decimal(0), "credit": credit})
    return {"lines": lines, "problems": problems, "totals": totals, "undated": undated}


# === ÉCRITURES ===
def _gap(lines: List[dict]) -> Decimal:
    return sum((l["debit"] - l["credit"] for l in lines), Decimal(0))


def _split_entries(lines: List[dict]) -> Tuple[List[List[dict]], List[str], List[str]]:
    """
    Écritures du fichier, problèmes et avertissements. Une écriture par date et par numéro d'écriture, ou de pièce si
    chaque pièce est équilibrée.

    Deux écritures numérotées dont les écarts se compensent ne sont pas réunies : ce serait cacher une erreur du fichier.
    """
    by_day: Dict[date, List[dict]] = defaultdict(list)
    for line in lines:
        by_day[line["day"]].append(line)
    entries, problems, warnings = [], [], []
    for day in sorted(by_day):
        numbered, pieces = defaultdict(list), defaultdict(list)
        for line in by_day[day]:
            numbered[line["entry_num"]].append(line)
            pieces[line["piece"]].append(line)
        # Certains modèles de Silae numérotent chaque ligne : ce n'est pas un numéro d'écriture
        if len(numbered) > 1 and any(len(g) > 1 for g in numbered.values()):
            entries.extend(numbered.values())
            wrong = [num or "sans numéro" for num, group in numbered.items() if _gap(group)]
            if wrong and not _gap(by_day[day]):
                problems.append(
                    f"Écriture(s) {', '.join(wrong[:5])} du {day:%d/%m/%Y} déséquilibrée(s), même si le total du jour est juste. "
                    "Si cette colonne n'est pas un numéro d'écriture, mettez « Aucune » dans Colonnes du fichier."
                )
        elif len(pieces) > 1 and not any(_gap(g) for g in pieces.values()):
            entries.extend(pieces.values())
        else:
            entries.append(by_day[day])
            if len(pieces) > 1:
                warnings.append(f"Le {day:%d/%m/%Y}, les pièces ne s'équilibrent pas une à une : elles sont réunies en une seule écriture.")
    return entries, problems, warnings


def _one_line_per_account(lines: List[dict]) -> List[dict]:
    merged: Dict[tuple, dict] = {}
    for line in lines:
        key = (line["account"], bool(line["debit"]))
        if key not in merged:
            merged[key] = {**line, "label": "", "aux": "", "aux_label": ""}
        else:
            merged[key]["debit"] += line["debit"]
            merged[key]["credit"] += line["credit"]
    return list(merged.values())


def _map_accounts(db: Session, company_id: int, fy: FiscalYear, lines: List[dict], chosen: Dict[str, str]) -> List[dict]:
    """Compte du dossier pour chaque compte du fichier : 421 ou 42100000 désignent le 421000 déjà ouvert."""
    known = {number: label for number, label in db.query(Account.number, Account.label).filter(Account.company_id == company_id)}
    by_root: Dict[str, List[str]] = defaultdict(list)
    for number in known:
        by_root[number.rstrip("0")].append(number)
    mapping: Dict[str, dict] = {}
    for line in lines:
        source = line["source"]
        if source not in mapping:
            same = by_root.get(source.rstrip("0"), [])
            note = ""
            if source in known:
                target = source
            elif len(same) == 1:
                target = same[0]
            else:
                target = source.ljust(6, "0") if source.isdigit() else source
            if source.startswith("79") and fy.start_date >= PCG_2025_START:
                target, note = "649000", "Les comptes 79 sont supprimés depuis 2025 (ANC 2022-06). À vérifier."
            target = re.sub(r"\s", "", chosen.get(source, "")) or target
            mapping[source] = {
                "source": source, "target": target, "file_label": line["account_label"], "label": known.get(target) or line["account_label"],
                "exists": target in known, "note": note, "debit": Decimal(0), "credit": Decimal(0),
            }
        mapping[source]["debit"] += line["debit"]
        mapping[source]["credit"] += line["credit"]
        line["account"] = mapping[source]["target"]
    return sorted(mapping.values(), key=lambda a: a["source"])


def _fingerprint(lines) -> dict:
    """Total de chaque compte et de chaque sens, en centimes : le même que les lignes soient regroupées ou non."""
    totals: Dict[tuple, int] = defaultdict(int)
    for account, debit, credit in lines:
        for side, amount in (("D", debit), ("C", credit)):
            if amount:
                totals[(account, side)] += round(amount * 100)
    return dict(totals)


def _already_booked(db: Session, company_id: int, day: date, lines: List[dict]) -> Optional[JournalEntry]:
    """Écriture identique déjà passée ce jour-là, sauf si elle a été extournée : la paie peut alors être reprise."""
    wanted = _fingerprint((l["account"], l["debit"], l["credit"]) for l in lines)
    reversed_ids = db.query(JournalEntry.reversal_of_id).filter(JournalEntry.company_id == company_id, JournalEntry.reversal_of_id.isnot(None))
    booked = db.query(JournalEntry).filter(
        JournalEntry.company_id == company_id, JournalEntry.ecriture_date == day, JournalEntry.id.notin_(reversed_ids)
    )
    return next((e for e in booked if _fingerprint((l.account_num, l.debit, l.credit) for l in e.lines) == wanted), None)


def _payroll_totals(lines: List[dict]) -> List[dict]:
    """Totaux à comparer au livre de paie."""

    def net(*roots: str) -> Decimal:
        return _gap([l for l in lines if l["account"].startswith(roots)])

    rows = [
        ("Rémunérations (641, 644)", net("641", "644")),
        ("Charges sociales patronales (645, 647)", net("645", "647")),
        ("Taxes sur salaires (631, 633)", net("631", "633")),
        ("Net dû au personnel (421)", -net("421")),
        ("Dû aux organismes sociaux (43)", -net("43")),
        ("Prélèvement à la source (4421)", -net("4421")),
    ]
    return [{"label": label, "amount": float(amount)} for label, amount in rows if amount]


def _euros(amount: Decimal) -> str:
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",") + " €"


def _choose_journal(journals: List[Journal], wanted: str, in_file: set) -> str:
    codes = {j.code.upper(): j.code for j in journals}
    if wanted:
        return codes.get(wanted.strip().upper(), wanted.strip())
    if len(in_file) == 1 and (code := codes.get(next(iter(in_file)))):
        return code
    payroll = next((j.code for j in journals if re.search(r"\b(paie|paye|salaires?)\b", title_of(j.label))), None)
    return payroll or "OD"


def _added_values(preview: dict, columns: Dict[str, int], lines: List[dict], options: PayrollFileOptions) -> List[dict]:
    """Colonnes absentes ou incomplètes, avec la valeur qui les remplace."""
    months = {f"{l['day']:%m/%Y}" for l in lines if l["day"]}
    month = months.pop() if len(months) == 1 else ""
    added = []
    for role, name, empty, value, kind in (
        ("date", "Date", preview["undated"], f"{options.entry_date or ''}", "date"),
        ("label", "Libellé", sum(not l["label"] for l in lines), options.label or f"OD de paie {month or 'du mois'}", "text"),
        ("piece", "Pièce", sum(not l["piece"] for l in lines), options.piece_ref or (f"PAIE-{month[3:]}-{month[:2]}" if month else "PAIE-année-mois"), "text"),
        ("journal", "Journal", sum(not l["journal"] for l in lines), preview["journal_code"], "journal"),
    ):
        if empty:
            added.append({"role": role, "name": name, "absent": role not in columns, "lines": empty, "value": value, "kind": kind})
    return added


def _analyse(db: Session, company_id: int, fiscal_year_id: int, raw: bytes, options: PayrollFileOptions) -> Tuple[dict, List[dict]]:
    """Aperçu à montrer, et écritures prêtes à passer s'il ne signale aucun problème."""
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    sheets = read_sheets(raw, options.cuts)
    found = [_find_header(rows) for _name, rows in sheets]
    sheet = options.sheet if options.sheet is not None else next((i for i, (_h, c) in enumerate(found) if c), 0)
    if not 0 <= sheet < len(sheets):
        raise HTTPException(status_code=400, detail="Feuille introuvable dans le classeur.")
    rows = sheets[sheet][1]
    header, columns = found[sheet]
    guessed = False
    if not columns and options.columns is None:
        header, columns = _guess_columns(rows)
        guessed = bool(columns)
    if options.columns is not None:
        width = max(len(r) for r in rows)
        columns = {role: i for role, i in options.columns.items() if role in TITLES and 0 <= i < width}
        header = options.header_row if options.header_row is not None else header
    header = max(-1, min(header, len(rows) - 1))

    journals = db.query(Journal).filter(Journal.company_id == company_id).order_by(Journal.code).all()
    start = max(0, header)
    preview = {
        "sheets": [name for name, _rows in sheets],
        "sheet": sheet,
        "header_row": header,
        "columns": columns,
        "recognised": _is_complete(columns),
        "guessed": guessed,
        "cuts": rows.cuts if isinstance(rows, FixedWidth) else [],
        "raw_lines": [l[:400] for l in rows.lines[start:start + 8]] if isinstance(rows, FixedWidth) else [],
        "layout": rows.layout if isinstance(rows, FixedWidth) else "",
        "sample": [[text_of(c)[:60] for c in r] for r in rows[start:start + 8]],
        "journals": [{"code": j.code, "label": j.label} for j in journals],
        "journal_code": _choose_journal(journals, options.journal_code, set()),
        "needs_date": False,
        "defaults": [],
        "removed": [],
        "accounts": [], "entries": [], "totals": [], "warnings": [], "problems": [], "problems_count": 0,
    }
    problems, warnings = [], preview["warnings"]
    if fy.is_closed:
        problems.append("L'exercice est clôturé : aucune écriture ne peut y être passée.")
    if not preview["recognised"]:
        if preview["cuts"]:
            problems.append("Fichier texte à largeur fixe : indiquez où commence chaque colonne, puis désignez au moins le compte et le montant.")
        else:
            problems.append("Colonnes non reconnues : indiquez au moins le compte, puis le débit et le crédit, ou le montant.")
        preview["problems"], preview["problems_count"] = problems, len(problems)
        return preview, []

    read = _read_lines(rows, header + 1, columns, options)
    lines = read["lines"]
    problems += read["problems"]
    # La répartition analytique est reconnue mais pas reprise
    preview["removed"] = removed_columns(rows, header, {i for role, i in columns.items() if role != "analytic"})
    preview["undated"] = read["undated"]
    preview["needs_date"] = read["undated"] > 0
    preview["journal_code"] = _choose_journal(journals, options.journal_code, {l["journal"] for l in lines if l["journal"]})
    if not lines and not problems:
        problems.append("Aucune ligne d'écriture trouvée dans ce fichier.")
    if read["undated"] and not options.entry_date:
        problems.append(f"{read['undated']} ligne(s) sans date : indiquez la date de l'écriture.")
    if sum(1 for _h, c in found if c) > 1:
        warnings.append(f"Plusieurs feuilles contiennent des écritures. Seule « {sheets[sheet][0]} » est lue.")
    if guessed:
        warnings.append("Ce fichier n'a pas de titres reconnus : les colonnes sont déduites de son contenu. Vérifiez-les.")
    if read["totals"]:
        warnings.append(f"{read['totals']} ligne(s) de total ignorée(s).")
    if any(l["analytic"] for l in lines):
        warnings.append("La répartition analytique du fichier n'est pas reprise.")
    if "amount" in columns and "sense" not in columns and "debit" not in columns:
        warnings.append("Montants signés : un montant positif est lu au débit, un négatif au crédit.")

    preview["defaults"] = _added_values(preview, columns, lines, options)

    preview["accounts"] = _map_accounts(db, company_id, fy, lines, options.accounts)
    for account in preview["accounts"]:
        if not ACCOUNT_NUMBER.fullmatch(account["target"]):
            problems.append(f"Compte « {account['target']} » invalide : indiquez le compte à utiliser.")
        elif account["target"].startswith("79") and fy.start_date >= PCG_2025_START:
            problems.append(f"Compte {account['target']} : les comptes 79 sont supprimés depuis 2025. Utilisez par exemple le 649000.")
    if lines and not any(l["account"].startswith(("641", "421")) for l in lines):
        warnings.append("Ni compte 641 ni compte 421 : vérifiez que ce fichier est bien celui des écritures de paie.")

    ready = []
    groups, split_problems, split_warnings = _split_entries([l for l in lines if l["day"]])
    problems += split_problems
    warnings += split_warnings
    for group in groups:
        day = group[0]["day"]
        labels, pieces = {l["label"] for l in group}, {l["piece"] for l in group}
        label = labels.pop() if len(labels) == 1 else ""
        piece = pieces.pop() if len(pieces) == 1 else ""
        entry = {"day": day, "label": label or options.label.strip()[:250] or f"OD de paie {day:%m/%Y}",
                 "piece": piece or options.piece_ref.strip()[:80] or f"PAIE-{day:%Y-%m}"}
        entry["lines"] = _one_line_per_account(group) if options.one_line_per_account else group
        name = f"Écriture du {day:%d/%m/%Y}"
        gap = _gap(group)
        if gap:
            problems.append(f"{name} déséquilibrée : {_euros(abs(gap))} de trop au {'débit' if gap > 0 else 'crédit'}.")
        if not fy.start_date <= day <= fy.end_date:
            problems.append(f"{name} hors de l'exercice ouvert à l'écran ({fy.start_date:%d/%m/%Y} au {fy.end_date:%d/%m/%Y}).")
        booked = _already_booked(db, company_id, day, group)
        if booked:
            problems.append(f"{name} déjà enregistrée sous le numéro {booked.ecriture_num}.")
        ready.append(entry)

    if not any("déjà enregistrée" in p for p in problems):
        months = {(e["day"].year, e["day"].month) for e in ready}
        earlier = [
            e for e in db.query(JournalEntry).filter(
                JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.source == SOURCE
            ) if (e.ecriture_date.year, e.ecriture_date.month) in months
        ]
        if earlier:
            warnings.append(f"Une autre paie du même mois est déjà importée ({', '.join(e.ecriture_num for e in earlier[:5])}).")

    preview["totals"] = _payroll_totals(lines)
    shown = 0
    for entry in ready:
        kept = entry["lines"][:max(0, SHOWN_LINES - shown)]
        shown += len(kept)
        preview["entries"].append({
            "date": entry["day"], "label": entry["label"], "piece_ref": entry["piece"], "lines_count": len(entry["lines"]),
            "total": float(sum(l["debit"] for l in entry["lines"])),
            "lines": [
                {"account_num": l["account"], "label": l["label"] or options.label.strip()[:250] or l["account_label"] or entry["label"], "debit": float(l["debit"]), "credit": float(l["credit"])}
                for l in kept
            ],
        })
    for account in preview["accounts"]:
        account["debit"], account["credit"] = float(account["debit"]), float(account["credit"])
    preview["problems"], preview["problems_count"] = problems[:SHOWN_PROBLEMS], len(problems)
    return preview, ready


def preview_payroll_file(db: Session, company_id: int, fiscal_year_id: int, raw: bytes, options: PayrollFileOptions) -> dict:
    return _analyse(db, company_id, fiscal_year_id, raw, options)[0]


def import_payroll_file(db: Session, company_id: int, fiscal_year_id: int, raw: bytes, options: PayrollFileOptions) -> dict:
    """Passe les écritures du fichier en brouillard : toutes, ou aucune."""
    take_write_lock(db, company_id)  # avant de chercher un doublon : un double envoi ne passe la paie qu'une fois
    preview, entries = _analyse(db, company_id, fiscal_year_id, raw, options)
    if preview["problems"]:
        raise HTTPException(status_code=400, detail=" ".join(preview["problems"][:3]))
    missing = {a["target"]: a["file_label"] for a in preview["accounts"] if not a["exists"]}
    if missing and not options.create_accounts:
        raise HTTPException(status_code=400, detail=f"Compte absent du plan comptable : {', '.join(sorted(missing))}.")
    created = []
    for entry in entries:
        booked = create_journal_entry(
            db,
            company_id,
            JournalEntryCreate(
                fiscal_year_id=fiscal_year_id,
                journal_code=preview["journal_code"],
                ecriture_date=entry["day"],
                piece_ref=entry["piece"],
                label=entry["label"],
                source=SOURCE,
                lines=[
                    {
                        "account_num": l["account"], "account_label": missing.get(l["account"]) or None,
                        "comp_aux_num": l["aux"], "comp_aux_lib": l["aux_label"],
                        "line_label": l["label"] or options.label.strip()[:250] or l["account_label"] or entry["label"],
                        "debit": float(l["debit"]), "credit": float(l["credit"]),
                    }
                    for l in entry["lines"]
                ],
            ),
            commit=False,
        )
        created.append({"id": booked.id, "ecriture_num": booked.ecriture_num, "date": booked.ecriture_date, "lines_count": len(entry["lines"])})
    db.commit()
    return {"entries": created, "accounts_created": sorted(missing), "journal_code": preview["journal_code"], "warnings": preview["warnings"]}
