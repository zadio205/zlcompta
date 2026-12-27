"""
Lecture des écritures de paie exportées par Silae, PayFit ou un autre logiciel, et passage en brouillard.

Silae laisse chaque cabinet choisir le modèle de son export : il n'existe donc pas un format à reconnaître, mais des
colonnes. Elles sont trouvées par leur titre et, à défaut, indiquées par l'utilisateur. Rien n'est deviné en silence :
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


class PayrollFileOptions(ApiModel):
    """Choix de l'utilisateur, renvoyés avec le fichier à chaque contrôle puis à l'enregistrement."""

    sheet: Optional[int] = None
    header_row: Optional[int] = None  # rang de la ligne de titres ; -1 : le fichier n'en a pas
    columns: Optional[Dict[str, int]] = None  # rôle -> rang de colonne
    journal_code: str = ""
    entry_date: Optional[date] = None  # pour les lignes que le fichier ne date pas
    accounts: Dict[str, str] = {}  # compte du fichier -> compte du dossier
    create_accounts: bool = False
    one_line_per_account: bool = False


def _title(cell: Any) -> str:
    text = unicodedata.normalize("NFKD", str(cell if cell is not None else ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _text(cell: Any) -> str:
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
def _find_columns(row: List[Any]) -> Dict[str, int]:
    titles: Dict[str, int] = {}
    for index, cell in enumerate(row):
        titles.setdefault(_title(cell), index)
    found, used = {}, set()
    for role, names in TITLES.items():
        index = next((titles[n] for n in names if n in titles and titles[n] not in used), None)
        if index is not None:
            found[role] = index
            used.add(index)
    return found


def _is_complete(columns: Dict[str, int]) -> bool:
    return "account" in columns and ({"debit", "credit"} <= columns.keys() or "amount" in columns)


def _find_header(rows: List[List[Any]]) -> Tuple[int, Dict[str, int]]:
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        columns = _find_columns(row)
        if _is_complete(columns):
            return index, columns
    return -1, {}


def _text_rows(raw: bytes) -> List[List[Any]]:
    text = raw.decode("utf-16", errors="replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else decode_fec_bytes(raw)
    if "\x00" in text:
        raise HTTPException(status_code=400, detail="Ce fichier n'est ni un tableur ni un fichier texte lisible.")
    best: List[List[Any]] = []
    for separator in ("\t", ";", "|", ","):
        try:
            rows = [list(r) for r in csv.reader(io.StringIO(text), delimiter=separator)]
        except csv.Error:
            continue
        if _find_header(rows)[1]:
            return rows
        if max((len(r) for r in rows), default=0) > max((len(r) for r in best), default=0):
            best = rows
    return best


def _xls_cell(cell, datemode: int) -> Any:
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate_as_datetime(cell.value, datemode)
        except (ValueError, OverflowError):
            return cell.value
    return None if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR) else cell.value


def read_sheets(raw: bytes) -> List[Tuple[str, List[List[Any]]]]:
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
            sheets = [("", _text_rows(raw))]
    except HTTPException:
        raise
    except Exception as exc:  # fichier abîmé ou protégé : les bibliothèques lèvent des erreurs très diverses
        raise HTTPException(status_code=400, detail="Classeur illisible : il est abîmé ou protégé par un mot de passe.") from exc
    sheets = [(name, rows) for name, rows in sheets if any(_text(c) for r in rows for c in r)]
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
    text = re.sub(r"[\s€'’]|EUR", "", str(cell), flags=re.I)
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
    text = _text(cell)
    if not text:
        return None
    if isinstance(cell, (int, float)) and 36526 <= cell < 73051:  # date d'Excel restée au format nombre
        return date(1899, 12, 30) + timedelta(days=int(cell))
    text = text.split(" ")[0].split("T")[0]
    for pattern, order in (
        (r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", "ymd"),
        (r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})", "dmy"),
        (r"(20\d{2})(0[1-9]|1[0-2])(\d{2})", "ymd"),
        (r"(\d{2})(\d{2})(\d{4}|\d{2})", "dmy"),
    ):
        match = re.fullmatch(pattern, text)
        if match:
            parts = dict(zip(order, (int(p) for p in match.groups())))
            return date(parts["y"] + (2000 if parts["y"] < 100 else 0), parts["m"], parts["d"])
    raise ValueError


def _line_amounts(cell, columns: Dict[str, int]) -> Tuple[Decimal, Decimal]:
    if "debit" in columns and "credit" in columns:
        debit, credit = parse_amount(cell("debit")), parse_amount(cell("credit"))
    else:
        amount = parse_amount(cell("amount"))
        sense = _title(cell("sense")) or _text(cell("sense"))
        if "sense" in columns and amount:
            if sense in ("c", "credit", "-"):
                amount = -amount
            elif sense not in ("d", "debit", "+"):
                raise ValueError
        debit, credit = max(amount, Decimal(0)), max(-amount, Decimal(0))
    # Un débit négatif est un crédit : une écriture n'enregistre que des montants positifs
    return max(debit, Decimal(0)) + max(-credit, Decimal(0)), max(credit, Decimal(0)) + max(-debit, Decimal(0))


def _read_lines(rows: List[List[Any]], first: int, columns: Dict[str, int], fallback: Optional[date]) -> dict:
    lines, problems = [], []
    totals = undated = 0
    for number, row in enumerate(rows[first:], start=first + 1):
        if not any(_text(c) for c in row):
            continue

        def cell(role: str) -> Any:
            index = columns.get(role)
            return row[index] if index is not None and 0 <= index < len(row) else None

        account = re.sub(r"[\s.]", "", _text(cell("account")))
        if _title(account).startswith(("total", "soustotal", "sous total")):
            totals += 1
            continue
        if _title(cell("account")) in TITLES["account"]:  # titres répétés en haut de page
            continue
        try:
            debit, credit = _line_amounts(cell, columns)
        except ValueError:
            problems.append(f"Ligne {number} : montant ou sens illisible.")
            continue
        if not account:
            if any("total" in _title(c).split() for c in row):
                totals += 1
            elif debit or credit:
                problems.append(f"Ligne {number} : montant sans numéro de compte.")
            continue
        if not debit and not credit:
            continue
        try:
            day = parse_date(cell("date"))
        except ValueError:
            problems.append(f"Ligne {number} : date « {_text(cell('date'))} » illisible.")
            continue
        if day is None:
            undated += 1
            day = fallback
        common = {
            "day": day, "source": account, "account_label": _text(cell("account_label"))[:200], "label": _text(cell("label"))[:250],
            "piece": _text(cell("piece"))[:80], "entry_num": _text(cell("entry_num")), "journal": _text(cell("journal")).upper(),
            "aux": _text(cell("aux"))[:30], "aux_label": _text(cell("aux_label"))[:150], "analytic": bool(_text(cell("analytic"))),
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
    payroll = next((j.code for j in journals if re.search(r"\b(paie|paye|salaires?)\b", _title(j.label))), None)
    return payroll or "OD"


def _analyse(db: Session, company_id: int, fiscal_year_id: int, raw: bytes, options: PayrollFileOptions) -> Tuple[dict, List[dict]]:
    """Aperçu à montrer, et écritures prêtes à passer s'il ne signale aucun problème."""
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    sheets = read_sheets(raw)
    found = [_find_header(rows) for _name, rows in sheets]
    sheet = options.sheet if options.sheet is not None else next((i for i, (_h, c) in enumerate(found) if c), 0)
    if not 0 <= sheet < len(sheets):
        raise HTTPException(status_code=400, detail="Feuille introuvable dans le classeur.")
    rows = sheets[sheet][1]
    header, columns = found[sheet]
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
        "sample": [[_text(c)[:60] for c in r] for r in rows[start:start + 8]],
        "journals": [{"code": j.code, "label": j.label} for j in journals],
        "journal_code": _choose_journal(journals, options.journal_code, set()),
        "needs_date": False,
        "accounts": [], "entries": [], "totals": [], "warnings": [], "problems": [], "problems_count": 0,
    }
    problems, warnings = [], preview["warnings"]
    if fy.is_closed:
        problems.append("L'exercice est clôturé : aucune écriture ne peut y être passée.")
    if not preview["recognised"]:
        problems.append("Colonnes non reconnues : indiquez au moins le compte, puis le débit et le crédit, ou le montant.")
        preview["problems"], preview["problems_count"] = problems, len(problems)
        return preview, []

    read = _read_lines(rows, header + 1, columns, options.entry_date)
    lines = read["lines"]
    problems += read["problems"]
    preview["needs_date"] = read["undated"] > 0
    preview["journal_code"] = _choose_journal(journals, options.journal_code, {l["journal"] for l in lines if l["journal"]})
    if not lines and not problems:
        problems.append("Aucune ligne d'écriture trouvée dans ce fichier.")
    if read["undated"] and not options.entry_date:
        problems.append(f"{read['undated']} ligne(s) sans date : indiquez la date de l'écriture.")
    if sum(1 for _h, c in found if c) > 1:
        warnings.append(f"Plusieurs feuilles contiennent des écritures. Seule « {sheets[sheet][0]} » est lue.")
    if read["totals"]:
        warnings.append(f"{read['totals']} ligne(s) de total ignorée(s).")
    if any(l["analytic"] for l in lines):
        warnings.append("La répartition analytique du fichier n'est pas reprise.")
    if "amount" in columns and "sense" not in columns and "debit" not in columns:
        warnings.append("Montants signés : un montant positif est lu au débit, un négatif au crédit.")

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
        entry = {"day": day, "label": label or f"OD de paie {day:%m/%Y}", "piece": piece or f"PAIE-{day:%Y-%m}"}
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
                {"account_num": l["account"], "label": l["label"] or l["account_label"] or entry["label"], "debit": float(l["debit"]), "credit": float(l["credit"])}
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
                        "line_label": l["label"] or l["account_label"] or entry["label"],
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
