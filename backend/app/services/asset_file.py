"""Import d'un fichier d'immobilisations TXT, CSV ou Excel, quels que soient ses titres de colonnes."""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from ..database import take_write_lock
from ..models import Account, FixedAsset
from .assets import create_fixed_asset, is_non_depreciable_account
from .file_import import (
    SHOWN_ROWS,
    FileOptions,
    Layout,
    Rows,
    amount_columns,
    default_date,
    default_entry,
    grid,
    is_date_column,
    listed,
    read_amount,
    read_table,
    refuse_problems,
    text_column,
)
from .imports_mass import default_asset_life_years
from .payroll_import import parse_date, text_of, title_of

DEFAULT_ACCOUNT = "218300"
DEFAULT_LOCATION = "Siège social"
MAX_YEARS = 50
_ACCOUNT = re.compile(r"2[0-9]{1,9}")
_METHODS = {"LINEAIRE": "Linéaire", "DEGRESSIF": "Dégressif", "DEROGATOIRE": "Dérogatoire", "NON_AMORTISSABLE": "Non amortissable"}


def _guess(rows: Rows) -> Dict[str, int]:
    cells = grid(rows)
    account = next((i for i, c in enumerate(cells) if all(re.fullmatch(r"2\d{2,9}", text_of(v)) for v in c)), None)
    day = next((i for i, c in enumerate(cells) if i != account and is_date_column(c, 1950)), None)
    if account is None and day is None:
        return {}
    columns = {role: i for role, i in (("account", account), ("date", day)) if i is not None}
    amounts = amount_columns(cells, list(columns.values()))

    def is_years(index: int) -> bool:
        return all(re.fullmatch(r"\d{1,2}", text_of(v)) and 1 <= int(text_of(v)) <= MAX_YEARS for v in cells[index])

    years = [i for i in range(len(cells)) if i not in columns.values() and is_years(i)]
    values = [i for i in amounts if i not in years]
    if len(values) != 1:  # valeur d'origine, cumul ou valeur nette : seul l'utilisateur peut trancher
        return {}
    columns["value"] = values[0]
    if len(years) == 1:
        columns["years"] = years[0]
    name = text_column(cells, list(columns.values()))
    if name is not None:
        columns["name"] = name
    return columns


ASSETS = Layout(
    names={
        "name": "Libellé", "account": "Compte d'immobilisation", "date": "Date de mise en service", "value": "Valeur d'origine HT",
        "years": "Durée (années)", "months": "Durée (mois)", "rate": "Taux d'amortissement", "method": "Mode d'amortissement",
        "residual": "Valeur résiduelle", "serial": "Numéro de série", "location": "Localisation", "disposal": "Date de sortie",
        "cumulated": "Amortissements cumulés",
    },
    titles={
        "name": (
            "libelle", "designation", "nom", "nom du bien", "libelle du bien", "libelle immobilisation", "libelle de l immobilisation", "bien",
            "intitule", "description", "immobilisation", "nature", "name", "asset name", "label",
        ),
        "account": (
            "compte immo", "compte d immobilisation", "compte immobilisation", "compte", "numero de compte", "n compte", "n de compte", "num compte",
            "compte general", "compte comptable", "comptenum", "asset account", "account",
        ),
        "date": (
            "date de mise en service", "date mise en service", "mise en service", "date acquisition", "date d acquisition", "date d achat",
            "date achat", "date d entree", "date entree", "acquisition date", "purchase date", "date",
        ),
        "value": (
            "valeur origine ht", "valeur d origine ht", "valeur origine", "valeur d origine", "valeur brute", "valeur d acquisition",
            "valeur acquisition", "valeur d achat", "valeur achat", "montant ht", "valeur ht", "prix d achat ht", "prix d achat", "prix achat",
            "prix d acquisition", "cout d acquisition", "prix ht", "prix", "montant", "brut", "valeur", "acquisition value", "acquisition cost", "cost",
        ),
        "months": ("duree mois", "duree en mois", "nombre de mois", "nb mois"),
        "years": (
            "duree ans", "duree en annees", "duree annees", "duree", "duree d amortissement", "duree amortissement", "duree d utilisation", "annees",
            "ans", "nombre d annees", "useful life years", "useful life",
        ),
        "rate": ("taux", "taux d amortissement", "taux amortissement", "taux amort", "taux lineaire", "rate"),
        "method": ("mode", "mode d amortissement", "mode amortissement", "methode", "methode d amortissement", "type d amortissement", "type amortissement", "method"),
        "residual": ("valeur residuelle", "vr", "residual value"),
        "serial": ("numero de serie", "numero serie", "n de serie", "n serie", "serie", "serial", "serial number"),
        "location": ("localisation", "emplacement", "lieu", "site", "location"),
        "disposal": ("date de sortie", "date sortie", "date de cession", "date cession", "date de mise au rebut", "disposal date"),
        "cumulated": ("amortissements cumules", "cumul amortissements", "cumul des amortissements", "amortissements anterieurs", "amortissement cumule"),
    },
    loose=(
        ("disposal", re.compile(r"date\b.*\b(sortie|cession|rebut)\b.*")),
        ("cumulated", re.compile(r"(?=.*\bamort)(?=.*\b(cumul|anterieur|deja)).*")),
        ("months", re.compile(r"duree\b.*\bmois\b.*")),
        ("years", re.compile(r"duree\b.*")),
        ("rate", re.compile(r"taux\b.*")),
        ("method", re.compile(r"(mode|methode|type)\b.*\bamort\w*")),
        ("residual", re.compile(r"val\w*\b.*\bresid\w*")),
        ("date", re.compile(r"(date|dt)\b.*")),
        ("value", re.compile(r"(valeur|val|montant|mt|prix|cout|base)\b.*")),
        ("account", re.compile(r"((n|no|num|numero|code) )?((de|du) )?(compte|cpte|cpt)\b.*")),
        ("name", re.compile(r"(lib\w*|designation|description|intitule)\b.*")),
    ),
    excluded=re.compile(r"\b(nette?|vnc|dotations?|tva|ttc|fiscale?|fin|exercice|fournisseur|facture|28|amortissable)\b"),
    amounts=("value",),
    dates=("date",),
    is_complete=lambda columns: "value" in columns and len(columns) > 1,
    guess=_guess,
    not_kept=("cumulated",),
    missing="Colonnes non reconnues : indiquez au moins la valeur d'origine HT, et si possible le libellé, le compte et la date.",
)


def assets_csv_template() -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["Libellé", "Compte immo", "Date acquisition", "Valeur origine HT", "Durée (ans)", "Mode", "Valeur résiduelle", "Localisation"])
    writer.writerow(["MacBook Pro M4 Cabinet", "218300", "2025-01-15", "2800.00", "3", "LINEAIRE", "0", "Siège social"])
    writer.writerow(["Véhicule utilitaire Renault", "218200", "2025-03-01", "22500.00", "5", "DEGRESSIF", "0", "Agence"])
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def _day(cell) -> Optional[date]:
    """Une année sur deux chiffres peut être du siècle dernier : 15/03/98 n'est pas un achat de 2098."""
    day = parse_date(cell)
    if day and day.year > date.today().year + 10 and not re.search(r"20\d{2}", text_of(cell)):
        return day.replace(year=day.year - 100)
    return day


def _method(text: str) -> Optional[str]:
    """Mode d'amortissement, vide si la cellule l'est, None s'il n'est pas compris."""
    title = title_of(text)
    if not title:
        return ""
    for start, method in (("non", "NON_AMORTISSABLE"), ("derog", "DEROGATOIRE"), ("degr", "DEGRESSIF"), ("lin", "LINEAIRE")):
        if title.startswith(start) or f" {start}" in title:
            return method
    return {"na": "NON_AMORTISSABLE", "d": "DEGRESSIF", "deg": "DEGRESSIF", "l": "LINEAIRE"}.get(title)


def _years(table, row, method: str) -> Optional[Decimal]:
    """Durée en années d'après la durée, les mois ou le taux linéaire. None si le fichier ne dit rien ; ValueError si c'est illisible."""

    def number(role: str) -> Tuple[Decimal, str]:
        text = title = table.text(row, role)
        title = title_of(text)
        found = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(%|[^\W\d]+\.?)?\s*", text)
        if text and not found:
            raise ValueError
        return (Decimal(found[1].replace(",", ".")) if found else Decimal(0)), title

    years, unit = number("years")
    if years:
        return years / 12 if "mois" in unit else years
    months, _unit = number("months")
    if months:
        return months / 12
    rate, _unit = number("rate")
    if rate and method != "DEGRESSIF":  # un taux dégressif contient un coefficient : il ne donne pas la durée
        if isinstance(table.cell(row, "rate"), float) and rate < 1:  # pourcentage d'Excel
            rate *= 100
        return 100 / rate
    return None


def _signature(name: str, account: str, day, value) -> tuple:
    return name.strip().lower(), account.rstrip("0"), str(day), round(float(value) * 100)


def _read(db: Session, company_id: int, raw: bytes, options: FileOptions) -> Tuple[dict, List[dict]]:
    """Aperçu à montrer, et fiches prêtes à créer s'il ne signale aucun problème."""
    table = read_table(raw, options, ASSETS)
    if not table.preview["recognised"]:
        return table.finish(), []
    preview, warnings, problems = table.preview, table.warnings, table.problems
    chosen = {role: options.defaults.get(role, "").strip() for role in ("name", "account", "years", "method", "location")}
    chosen_day = default_date(options, "date")
    default_account = re.sub(r"\s", "", chosen["account"]) or DEFAULT_ACCOUNT
    default_method = chosen["method"] if chosen["method"] in _METHODS else "LINEAIRE"
    if not _ACCOUNT.fullmatch(default_account) or default_account.startswith(("28", "29")):
        problems.append(f"Compte par défaut « {default_account} » : un compte d'immobilisation commence par 20 à 27")
    if chosen["years"] and not (chosen["years"].isdigit() and 1 <= int(chosen["years"]) <= MAX_YEARS):
        problems.append(f"Durée par défaut « {chosen['years']} » : indiquez un nombre d'années de 1 à {MAX_YEARS}")
        chosen["years"] = ""

    known = dict(db.query(Account.number, Account.label).filter(Account.company_id == company_id))
    existing = Counter(
        _signature(a.name, a.asset_account, a.acquisition_date, a.acquisition_value)
        for a in db.query(FixedAsset).filter(FixedAsset.company_id == company_id)
    )
    seen: Counter = Counter()
    sheets: List[dict] = []
    empty: Counter = Counter()  # rôle -> lignes complétées par défaut
    without_value, disposed, rounded, untold = [], [], [], []
    for number, row in table.lines():
        name = table.text(row, "name")
        first = next(title_of(c) for c in row if text_of(c))
        if first.startswith(("total", "sous total")) or title_of(name).startswith(("total", "sous total")):
            without_value.append(number)
            continue
        try:
            value = read_amount(table.cell(row, "value"), options.cents)
        except ValueError:
            problems.append(f"ligne {number} (valeur illisible)")
            continue
        if value <= 0:
            without_value.append(number)
            continue
        if table.text(row, "disposal"):
            disposed.append(number)
            continue
        added = []
        try:
            day = _day(table.cell(row, "date"))
        except ValueError:
            problems.append(f"ligne {number} (date illisible)")
            continue
        if day is None:
            added.append("date")
            day = chosen_day
        account = re.sub(r"[\s.]", "", table.text(row, "account"))
        if not account:
            added.append("account")
            account = default_account
        elif not _ACCOUNT.fullmatch(account) or account.startswith(("28", "29")):
            problems.append(f"ligne {number} (compte {account[:20]} : ce n'est pas un compte d'immobilisation)")
            continue
        account = account.ljust(6, "0")
        method = _method(table.text(row, "method"))
        if method is None:
            untold.append(number)
        if is_non_depreciable_account(account):
            method = "NON_AMORTISSABLE"
        elif not method:
            added.append("method")
            method = default_method
        try:
            years = _years(table, row, method)
            residual = read_amount(table.cell(row, "residual"), options.cents)
        except ValueError:
            problems.append(f"ligne {number} (durée, taux ou valeur résiduelle illisible)")
            continue
        if years is None:
            if method != "NON_AMORTISSABLE":
                added.append("years")
            years = Decimal(chosen["years"] or default_asset_life_years(account))
        whole = int(years.quantize(Decimal(1), ROUND_HALF_UP))
        if method == "NON_AMORTISSABLE":
            whole = min(max(whole, 1), MAX_YEARS)
        elif not 1 <= whole <= MAX_YEARS:
            problems.append(f"ligne {number} (durée de {whole} ans : est-elle en mois ?)")
            continue
        if abs(years - whole) > Decimal("0.02"):  # 33,33 % donne 3 ans
            rounded.append(number)
        if not 0 <= residual < value:
            problems.append(f"ligne {number} (la valeur résiduelle doit être inférieure à la valeur d'origine)")
            continue
        if not name:
            added.append("name")
            name = f"{chosen['name'] or 'Immobilisation'} {account} (ligne {number})"
        location = table.text(row, "location")
        if not location:
            added.append("location")
            location = chosen["location"] or DEFAULT_LOCATION
        empty.update(added)
        signature = _signature(name[:200], account, day, value)
        seen[signature] += 1  # deux biens identiques d'un même fichier sont gardés tous les deux
        sheets.append({
            "line": number, "added": added, "duplicate": seen[signature] <= existing[signature],
            "data": {
                "name": name[:200], "serial_number": table.text(row, "serial")[:80], "location": location[:120], "asset_account": account,
                "acquisition_date": day, "acquisition_value": float(value), "residual_value": float(residual), "useful_life_years": whole, "method": method,
            },
        })

    if empty["date"] and not chosen_day:
        problems.append(f"{empty['date']} bien(s) sans date : indiquez la date de mise en service")
    if not sheets and not problems:
        problems.append("aucun bien trouvé dans ce fichier")
    for role, value, kind, note in (
        ("date", f"{chosen_day or ''}", "date", "Elle décide du départ de l'amortissement."),
        ("account", default_account, "text", ""),
        ("name", chosen["name"] or "Immobilisation", "text", "Suivi du compte et du numéro de ligne."),
        ("years", chosen["years"], "number", "Vide : 3 ans pour logiciels et informatique, 5 ans pour matériel et véhicules, 10 ans pour mobilier et agencements, 20 ans pour constructions."),
        ("method", default_method, "choice", ""),
        ("location", chosen["location"] or DEFAULT_LOCATION, "text", ""),
    ):
        if empty[role]:
            preview["defaults"].append(default_entry(ASSETS, table, role, empty[role], value, kind, note, role == "date", tuple(_METHODS) if kind == "choice" else ()))
    if sheets and "residual" not in table.columns:
        preview["defaults"].append(default_entry(ASSETS, table, "residual", len(sheets), "0,00 €", "info"))
    if without_value:
        warnings.append(f"Lignes de total ou sans valeur ignorées : {listed(without_value)}.")
    if disposed:
        warnings.append(f"Biens déjà sortis, non importés : lignes {listed(disposed)}.")
    if rounded:
        warnings.append(f"Durée arrondie à l'année entière : lignes {listed(rounded)}.")
    if untold:
        warnings.append(f"Mode d'amortissement non compris, remplacé par la valeur par défaut : lignes {listed(untold)}.")
    if "cumulated" in table.columns:
        warnings.append("Les amortissements cumulés du fichier ne sont pas repris : ZLCompta les recalcule. Comparez-les après l'import.")
    absent = sorted({s["data"]["asset_account"] for s in sheets} - known.keys())
    if absent:
        warnings.append(f"Comptes absents du plan comptable du dossier : {', '.join(absent[:8])}.")
    preview["count"] = len(sheets)
    preview["duplicates"] = sum(s["duplicate"] for s in sheets)
    preview["total"] = round(sum(s["data"]["acquisition_value"] for s in sheets), 2)
    preview["table"] = [{"role": role, "name": name} for role, name in (
        ("name", "Libellé"), ("account", "Compte"), ("date", "Mise en service"), ("years", "Durée"), ("method", "Mode"), ("value", "Valeur HT"))]
    preview["rows"] = [
        {"line": s["line"], "added": s["added"], "duplicate": s["duplicate"], "values": {
            "name": d["name"], "account": d["asset_account"], "date": d["acquisition_date"], "value": d["acquisition_value"],
            "years": "" if d["method"] == "NON_AMORTISSABLE" else f"{d['useful_life_years']} an{'s' if d['useful_life_years'] > 1 else ''}", "method": _METHODS[d["method"]],
        }}
        for s in sheets[:SHOWN_ROWS] for d in (s["data"],)
    ]
    return table.finish(), sheets


def preview_assets_file(db: Session, company_id: int, raw: bytes, options: FileOptions) -> dict:
    return _read(db, company_id, raw, options)[0]


def import_assets_file(db: Session, company_id: int, raw: bytes, options: FileOptions) -> dict:
    """Crée les fiches du fichier, sauf celles qui existent déjà : toutes, ou aucune si une ligne est illisible."""
    take_write_lock(db, company_id)
    preview, sheets = _read(db, company_id, raw, options)
    refuse_problems(preview)
    created = [create_fixed_asset(db, company_id, s["data"]) for s in sheets if not s["duplicate"]]
    db.commit()
    return {
        "imported_count": len(created),
        "skipped_count": preview["duplicates"],
        "warnings": preview["warnings"],
        "defaults": preview["defaults"],
        "assets": [
            {"id": a.id, "name": a.name, "asset_account": a.asset_account, "depreciation_account": a.depreciation_account, "acquisition_value": a.acquisition_value}
            for a in created
        ],
    }
