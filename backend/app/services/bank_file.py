"""Lecture d'un relevé bancaire TXT ou CSV, quels que soient sa banque et ses titres de colonnes."""
from __future__ import annotations

import re
from typing import Dict, List, Tuple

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
    text_column,
)
from .payroll_import import parse_date, text_of, title_of

# Libellé des opérations sans libellé. Il entre dans la recherche des doublons : le changer ferait réimporter d'anciens relevés.
DEFAULT_LABEL = "Opération CSV"

_SIGNS = {"d": -1, "debit": -1, "db": -1, "dt": -1, "-": -1, "c": 1, "credit": 1, "cr": 1, "ct": 1, "+": 1}
_BALANCE_LABEL = re.compile(r"(ancien|nouveau) solde\b.*|solde (au|initial|final|crediteur|debiteur|precedent|d ouverture|de cloture)\b.*|total (des|debit|credit|mouvement)s?\b.*")


def _is_complete(columns: Dict[str, int]) -> bool:
    return "amount" in columns or "debit" in columns or "credit" in columns


def _guess(rows: Rows) -> Dict[str, int]:
    cells = grid(rows)
    dates = [i for i, c in enumerate(cells) if is_date_column(c, 2000)]
    if not dates:
        return {}
    columns = {"date": dates[0]}
    if len(dates) > 1:
        columns["value_date"] = dates[1]
    signs = next((i for i, c in enumerate(cells) if all(title_of(v) in _SIGNS or text_of(v) in ("+", "-") for v in c)), None)
    amounts = amount_columns(cells, [*dates, *([signs] if signs is not None else [])])

    def balances(index: int) -> List[int]:
        """Colonnes dont chaque valeur est la précédente plus le mouvement : un solde, dans un sens ou dans l'autre."""
        moves = amounts[index]
        return [
            j for j, b in amounts.items() if j != index and len(b) > 1
            and (all(abs(b[k] - b[k - 1]) == abs(moves[k]) for k in range(1, len(b))) or all(abs(b[k - 1] - b[k]) == abs(moves[k - 1]) for k in range(1, len(b))))
        ]

    pairs = [(i, j) for i in amounts for j in amounts if i < j and all(bool(x) != bool(y) for x, y in zip(amounts[i], amounts[j]))]
    if len(pairs) == 1 and len(amounts) <= 3:
        columns["debit"], columns["credit"] = pairs[0]
        rest = [b for i, b in amounts.items() if i not in pairs[0]]
        if rest and len(rows) > 1:  # le solde dit laquelle des deux colonnes l'augmente
            left, right = (amounts[i] for i in pairs[0])
            moves, balance = [x - y for x, y in zip(left, right)], rest[0]
            if all(balance[k] - balance[k - 1] == moves[k] for k in range(1, len(moves))) or all(balance[k - 1] - balance[k] == moves[k - 1] for k in range(1, len(moves))):
                columns["credit"], columns["debit"] = pairs[0]
    elif len(amounts) == 1:
        columns["amount"] = next(iter(amounts))
    elif len(amounts) == 2:
        moves = [i for i in amounts if balances(i)]
        if len(moves) != 1:
            return {}
        columns["amount"] = moves[0]
    else:
        return {}
    if signs is not None and "amount" in columns:
        columns["sense"] = signs
    label = text_column(cells, list(columns.values()))
    if label is not None:
        columns["label"] = label
    return columns


BANK = Layout(
    names={
        "date": "Date", "label": "Libellé", "amount": "Montant (si une seule colonne)", "debit": "Débit", "credit": "Crédit",
        "sense": "Sens (D ou C)", "value_date": "Date de valeur", "currency": "Devise",
    },
    # L'ordre des titres de date et de libellé compte : il décide du doublon avec un relevé déjà importé
    titles={
        "date": (
            "date operation", "date comptable", "date de comptabilisation", "date d operation", "date de l operation", "date comptabilisation",
            "date", "booking date", "date ecriture", "date mouvement", "transaction date", "completed date", "started date", "jour",
        ),
        "value_date": ("date valeur", "date de valeur", "value date", "valeur"),
        "label": (
            "libelle", "label", "libelle operation", "libelle de l operation", "libelle simplifie", "description", "operation",
            "nature de l operation", "details", "libelle complet", "intitule", "motif", "communication", "objet", "tiers", "contrepartie", "nom",
        ),
        "amount": (
            "montant", "amount", "montant eur", "montant euros", "montant en euros", "montant en eur", "montant de l operation", "debit credit",
            "credit debit", "mouvement",
        ),
        "debit": ("debit", "debit eur", "debit euros", "montant debit", "debit en euros", "sortie", "sorties", "depense", "depenses", "retrait", "retraits"),
        "credit": ("credit", "credit eur", "credit euros", "montant credit", "credit en euros", "entree", "entrees", "recette", "recettes", "versement", "versements"),
        "sense": ("sens", "sens de l operation", "d c", "dc", "c d", "signe"),
        "currency": ("devise", "currency", "monnaie", "code devise"),
    },
    loose=(
        ("value_date", re.compile(r"(date|dt)\b.*\bval(eur)?")),
        ("date", re.compile(r"(date|dt)\b.*")),
        ("debit", re.compile(r"(?!.*\bcredit).*\bdebits?\b.*")),
        ("credit", re.compile(r"(?!.*\bdebit).*\bcredits?\b.*")),
        ("sense", re.compile(r"sens\b.*")),
        ("amount", re.compile(r"(montant|mt|mnt|somme)\b.*|.*\bamount")),
        ("label", re.compile(r"(lib\w*|designation|commentaire|intitule|description)\b.*")),
    ),
    excluded=re.compile(r"\b(solde|balance|devise|frais|commission|tva|taux|origine|numero|compte)\b"),
    amounts=("amount", "debit", "credit"),
    dates=("date", "value_date"),
    is_complete=_is_complete,
    guess=_guess,
    missing="Montants non reconnus : indiquez la colonne du montant, ou celles du débit et du crédit.",
)


def read_bank_file(raw: bytes, options: FileOptions) -> Tuple[dict, List[dict]]:
    """Aperçu à montrer, et mouvements prêts à importer s'il ne signale aucun problème."""
    table = read_table(raw, options, BANK)
    if not table.preview["recognised"]:
        return table.finish(), []
    chosen_day = default_date(options, "date")
    default_label = options.defaults.get("label", "").strip() or DEFAULT_LABEL
    movements: List[dict] = []
    ignored: List[int] = []
    undated = unlabelled = 0
    for number, row in table.lines():
        first = next(title_of(c) for c in row if text_of(c))
        label = table.text(row, "label")
        try:
            day = parse_date(table.cell(row, "date"))
            try:
                value_day = parse_date(table.cell(row, "value_date"))
            except ValueError:  # facultative : elle n'empêche pas l'import si la date de l'opération est lue
                if not day:
                    raise
                value_day = None
            day = day or value_day
            date_error = False
        except ValueError:
            day = value_day = None
            date_error = True
        if (day is None and first.startswith(("solde", "total", "ancien solde", "nouveau solde"))) or _BALANCE_LABEL.fullmatch(title_of(label)):
            ignored.append(number)
            continue
        single, debit, credit = (table.text(row, role) for role in ("amount", "debit", "credit"))
        if day is None and not (single or debit or credit):  # suite d'un libellé, ou ligne de présentation
            ignored.append(number)
            continue
        if date_error:
            table.problems.append(f"ligne {number} (date illisible)")
            continue
        try:
            moved = abs(read_amount(table.cell(row, "credit"), options.cents)) - abs(read_amount(table.cell(row, "debit"), options.cents))
            if moved or not single:  # débit et crédit donnent le signe, qu'une colonne Montant en plus peut ne pas avoir
                if not (debit or credit):
                    raise ValueError
                amount = moved
            else:
                amount = read_amount(table.cell(row, "amount"), options.cents)
                if "sense" in table.columns and amount:
                    sense = table.text(row, "sense")
                    amount = abs(amount) * (_SIGNS.get(title_of(sense)) or _SIGNS[sense])
        except (ValueError, KeyError):
            table.problems.append(f"ligne {number} (montant illisible)")
            continue
        if not amount:
            ignored.append(number)
            continue
        added = []
        if day is None:
            undated += 1
            added.append("date")
            day = chosen_day
        if not label:
            unlabelled += 1
            added.append("label")
        cents = int(amount * 100)
        movements.append({
            "external_id": f"CSV-{day}-{cents}-{len(movements)}",
            "booking_date": day,
            "value_date": value_day or day,
            "label": (label or default_label)[:290],
            "amount_cents": cents,
            "currency": (table.text(row, "currency").upper() or "EUR")[:5],
            "source_channel": "CSV",
            "line": number,
            "added": added,
        })

    preview, warnings = table.preview, table.warnings
    if undated:
        preview["defaults"].append(default_entry(BANK, table, "date", undated, f"{chosen_day or ''}", "date", required=True))
        if not chosen_day:
            table.problems.append(f"{undated} opération(s) sans date : indiquez la date à utiliser")
    if unlabelled:
        preview["defaults"].append(default_entry(BANK, table, "label", unlabelled, default_label))
    if movements and "value_date" not in table.columns:
        preview["defaults"].append(default_entry(BANK, table, "value_date", len(movements), "Date de l'opération", "info"))
    if movements and "currency" not in table.columns:
        preview["defaults"].append(default_entry(BANK, table, "currency", len(movements), "EUR", "info"))
    if not movements and not table.problems:
        table.problems.append("aucune opération trouvée dans ce fichier")
    if ignored:
        warnings.append(f"Lignes de solde, de total ou sans montant ignorées : {listed(ignored)}.")
    if "amount" in table.columns and "sense" not in table.columns and len(movements) > 1:
        if all(m["amount_cents"] > 0 for m in movements):
            warnings.append("Tous les montants sont positifs et aucune colonne ne donne le sens : ils sont lus comme des encaissements.")
    foreign = sorted({m["currency"] for m in movements} - {"EUR", "€"})
    if foreign:
        warnings.append(f"Montants en {', '.join(foreign)} : ils sont repris sans conversion en euros.")
    for movement in movements:
        movement["currency"] = "EUR" if movement["currency"] == "€" else movement["currency"]
    preview["count"] = len(movements)
    preview["total"] = sum(m["amount_cents"] for m in movements) / 100
    preview["table"] = [{"role": role, "name": name} for role, name in (("date", "Date"), ("label", "Libellé"), ("amount", "Montant"))]
    preview["rows"] = [
        {"line": m["line"], "added": m["added"], "duplicate": False,
         "values": {"date": m["booking_date"], "label": m["label"], "amount": m["amount_cents"] / 100}}
        for m in movements[:SHOWN_ROWS]
    ]
    return table.finish(), movements
