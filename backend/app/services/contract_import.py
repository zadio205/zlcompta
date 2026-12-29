"""
Importateur intelligent de contrats & tableaux d'amortissement (Emprunts & Crédit-Bail)
à partir de fichiers Excel (.xlsx), CSV (.csv/.txt) ou PDF (natif via pypdf / scanné via OCR hybride).
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import date, datetime
from typing import Any, Optional

import openpyxl
from openpyxl.styles import Font, PatternFill

from .ocr_engine import extract_raw_text_hybrid, reading_warnings


def _norm(text: Any) -> str:
    s = str(text or "").strip().lower()
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s)


def _parse_amount(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return round(float(val), 2)
    s = str(val).strip()
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    s = s.replace("€", "").replace("EUR", "").replace("eur", "")
    s = re.sub(r"[\s\u00a0\u202f]", "", s)
    if s.startswith("-"):
        neg = True
        s = s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if not s or not any(ch.isdigit() for ch in s):
        return None

    # Garder uniquement chiffres, points et virgules
    s = re.sub(r"[^0-9.,]", "", s)
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        # Si format 1,234,567 -> séparateur milliers US, sinon virgule décimale FR
        if s.count(",") > 1:
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif re.match(r"^\d{1,3}(\.\d{3})+$", s):
        s = s.replace(".", "")

    try:
        v = round(float(s), 2)
        return -v if neg else v
    except ValueError:
        return None


def _parse_date(val: Any) -> tuple[Optional[str], Optional[str]]:
    """Retourne (YYYY-MM-DD, YYYY-MM) ou (None, None)."""
    if val is None or isinstance(val, bool):
        return None, None
    if isinstance(val, datetime):
        d = val.date()
        return d.isoformat(), f"{d.year:04d}-{d.month:02d}"
    if isinstance(val, date):
        return val.isoformat(), f"{val.year:04d}-{val.month:02d}"

    s = str(val).strip()
    if not s:
        return None, None

    # YYYY-MM-DD
    m = re.search(r"\b(19\d{2}|20\d{2})-(\d{2})-(\d{2})\b", s)
    if m:
        yy, mm, dd = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{yy:04d}-{mm:02d}-{dd:02d}", f"{yy:04d}-{mm:02d}"

    # DD/MM/YYYY ou DD-MM-YYYY ou DD.MM.YYYY
    m = re.search(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](19\d{2}|20\d{2})\b", s)
    if m:
        dd, mm, yy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{yy:04d}-{mm:02d}-{dd:02d}", f"{yy:04d}-{mm:02d}"

    # DD/MM/YY
    m = re.search(r"\b(\d{2})[/\-.](\d{2})[/\-.](\d{2})\b", s)
    if m:
        dd, mm, yy = int(m.group(1)), int(m.group(2)), 2000 + int(m.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{yy:04d}-{mm:02d}-{dd:02d}", f"{yy:04d}-{mm:02d}"

    # YYYY-MM ou MM/YYYY
    m = re.search(r"\b(19\d{2}|20\d{2})[/\-](\d{2})\b", s)
    if m:
        yy, mm = int(m.group(1)), int(m.group(2))
        if 1 <= mm <= 12:
            return f"{yy:04d}-{mm:02d}-01", f"{yy:04d}-{mm:02d}"

    m = re.search(r"\b(\d{2})[/\-](19\d{2}|20\d{2})\b", s)
    if m:
        mm, yy = int(m.group(1)), int(m.group(2))
        if 1 <= mm <= 12:
            return f"{yy:04d}-{mm:02d}-01", f"{yy:04d}-{mm:02d}"

    return None, None


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def _decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def _load_tabular_sheets(file_bytes: bytes, filename: str) -> tuple[list[list[list[Any]]], str]:
    low = (filename or "").lower()
    if low.endswith(".xlsx") or low.endswith(".xlsm") or file_bytes[:2] == b"PK":
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        sheets: list[list[list[Any]]] = []
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if any(any(c is not None and str(c).strip() != "" for c in r) for r in rows):
                sheets.append(rows)
        wb.close()
        return sheets, "EXCEL"

    text = _decode_text_bytes(file_bytes)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [], "CSV"
    sample = "\n".join(lines[:10])
    sep = ";"
    if "\t" in sample and sample.count("\t") >= sample.count(";"):
        sep = "\t"
    elif "," in sample and sample.count(";") == 0:
        sep = ","
    reader = csv.reader(io.StringIO(text), delimiter=sep)
    return [[c for c in r] for r in reader], "CSV"


def _classify_loan_header(cell_norm: str) -> Optional[str]:
    if not cell_norm:
        return None
    if any(k in cell_norm for k in ("capital restant", "restant du", "crd", "solde restant", "solde fin")):
        return "remaining"
    if any(k in cell_norm for k in ("date", "mois", "periode")):
        return "date"
    if any(k in cell_norm for k in ("interet", "interets")):
        return "interest"
    if any(k in cell_norm for k in ("assur", "adi")):
        return "insurance"
    if any(k in cell_norm for k in ("total", "mensualite", "echeance montant", "prelev", "annuite", "montant ttc")):
        return "total"
    if any(k in cell_norm for k in ("capital", "amortissement", "principal")):
        return "principal"
    if any(k in cell_norm for k in ("n°", "num", "rang", "echeance")):
        return "installment"
    return None


def _classify_leasing_header(cell_norm: str) -> Optional[str]:
    if not cell_norm:
        return None
    if any(k in cell_norm for k in ("restant", "engagement")):
        return "remaining_ht"
    if any(k in cell_norm for k in ("date", "mois", "periode")):
        return "date"
    if any(k in cell_norm for k in ("ttc", "total ttc", "montant ttc")):
        return "rent_ttc"
    if "tva" in cell_norm and "taux" not in cell_norm:
        return "tva"
    if any(k in cell_norm for k in ("loyer", "redevance", "montant ht", "echeance ht")):
        return "rent_ht"
    if any(k in cell_norm for k in ("n°", "num", "rang", "echeance")):
        return "installment"
    return None


def _extract_kv_metadata(rows: list[list[Any]]) -> dict[str, str]:
    kv: dict[str, str] = {}
    for row in rows:
        non_empty = [(idx, cell) for idx, cell in enumerate(row) if cell is not None and str(cell).strip() != ""]
        for pos, (idx, cell) in enumerate(non_empty):
            s = str(cell).strip()
            if ":" in s and len(s.split(":", 1)[0]) <= 45:
                k, v = s.split(":", 1)
                if v.strip():
                    kv[_norm(k)] = v.strip()
            if pos + 1 < len(non_empty):
                next_idx, next_val = non_empty[pos + 1]
                if next_idx - idx <= 2 and isinstance(cell, str):
                    kn = _norm(cell).rstrip(":").strip()
                    if kn and kn not in kv:
                        kv[kn] = str(next_val).strip() if not isinstance(next_val, (date, datetime)) else next_val.strftime("%Y-%m-%d")
    return kv


def _find_meta_value(kv: dict[str, str], keys: tuple[str, ...]) -> Optional[str]:
    for k, v in kv.items():
        if any(tok in k for tok in keys):
            return v
    return None


_KNOWN_BANKS = (
    "BNP Paribas",
    "Société Générale",
    "Crédit Agricole",
    "Caisse d'Épargne",
    "Caisse d'Epargne",
    "Banque Populaire",
    "Crédit Mutuel",
    "Cic",
    "CIC",
    "LCL",
    "Bpifrance",
    "BPI France",
    "Qonto",
    "Shine",
    "HSBC",
    "La Banque Postale",
    "Boursorama",
    "Crédit du Nord",
)

_KNOWN_LESSORS = (
    "BNP Paribas Lease Group",
    "ALD Automotive",
    "Ayvens",
    "Arval",
    "Natixis Lease",
    "Franfinance",
    "Crédit Mutuel Leasing",
    "CM-CIC Bail",
    "Lixxbail",
    "Star Lease",
    "LeasePlan",
    "Stellantis Finance",
    "Diac Location",
    "Mobilize Financial Services",
    "Sogelease",
    "Mercantile",
)


def _extract_bank_or_lessor(text: str, known: tuple[str, ...], labels: tuple[str, ...], fallback: str) -> str:
    for lbl in labels:
        m = re.search(rf"{lbl}\s*[:\-]\s*([^\n\r;]{{2,80}})", text, re.IGNORECASE)
        if m:
            val = m.group(1).strip(" .:-")
            if val:
                return val
    low = text.lower()
    for name in known:
        if name.lower() in low:
            return name
    return fallback


def _extract_regex_amount(text: str, patterns: tuple[str, ...]) -> Optional[float]:
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            val = _parse_amount(m.group(1))
            if val is not None:
                return val
    return None


def _parse_loan_tabular_rows(rows: list[list[Any]], default_year: int) -> tuple[list[dict], dict[str, Any], list[str]]:
    warnings: list[str] = []
    header_idx = -1
    col_map: dict[str, int] = {}

    for idx, row in enumerate(rows):
        candidate: dict[str, int] = {}
        for col_i, cell in enumerate(row):
            role = _classify_loan_header(_norm(cell))
            if role and role not in candidate:
                candidate[role] = col_i
        if len(candidate) >= 2 and any(r in candidate for r in ("principal", "total", "interest", "remaining")):
            header_idx = idx
            col_map = candidate
            break

    meta_rows = rows[:header_idx] if header_idx >= 0 else rows[:8]
    kv = _extract_kv_metadata(meta_rows)

    parsed_rows: list[dict] = []
    data_start = header_idx + 1 if header_idx >= 0 else 0
    for r in rows[data_start:]:
        if not r or not any(c is not None and str(c).strip() != "" for c in r):
            continue
        joined = _norm(" ".join(str(c or "") for c in r))
        if joined.startswith("total") or "somme" in joined:
            continue

        inst_val = _parse_amount(r[col_map["installment"]]) if "installment" in col_map and col_map["installment"] < len(r) else None
        due_iso, due_ym = (
            _parse_date(r[col_map["date"]]) if "date" in col_map and col_map["date"] < len(r) else (None, None)
        )
        p_part = _parse_amount(r[col_map["principal"]]) if "principal" in col_map and col_map["principal"] < len(r) else None
        i_part = _parse_amount(r[col_map["interest"]]) if "interest" in col_map and col_map["interest"] < len(r) else None
        ins_part = _parse_amount(r[col_map["insurance"]]) if "insurance" in col_map and col_map["insurance"] < len(r) else None
        tot_part = _parse_amount(r[col_map["total"]]) if "total" in col_map and col_map["total"] < len(r) else None
        rem_part = _parse_amount(r[col_map["remaining"]]) if "remaining" in col_map and col_map["remaining"] < len(r) else None

        # Exiger au moins 2 montants numériques ou une date + 1 montant
        nums = [x for x in (p_part, i_part, ins_part, tot_part, rem_part) if x is not None]
        if not nums or (len(nums) < 2 and due_ym is None):
            continue

        ins_v = max(0.0, ins_part or 0.0)
        int_v = max(0.0, i_part or 0.0)
        if p_part is None and tot_part is not None:
            p_part = round(max(0.0, tot_part - int_v - ins_v), 2)
        p_v = max(0.0, p_part or 0.0)
        if tot_part is None:
            tot_part = round(p_v + int_v + ins_v, 2)
        tot_v = round(tot_part, 2)

        parsed_rows.append(
            {
                "installment": int(inst_val) if inst_val and inst_val > 0 else len(parsed_rows) + 1,
                "due_date": due_iso,
                "month": due_ym,
                "principal_part": round(p_v, 2),
                "interest_part": round(int_v, 2),
                "insurance_part": round(ins_v, 2),
                "total_payment": tot_v,
                "remaining_capital": round(max(0.0, rem_part), 2) if rem_part is not None else None,
            }
        )

    # Normalisation dates et capital restant dû si manquant
    meta_start_raw = _find_meta_value(kv, ("date", "debut", "1re", "premiere"))
    meta_start_iso, _ = _parse_date(meta_start_raw)
    base_date_str = meta_start_iso or (parsed_rows[0]["due_date"] if parsed_rows and parsed_rows[0]["due_date"] else f"{default_year}-01-15")
    base_dt = date.fromisoformat(base_date_str)

    for idx, row in enumerate(parsed_rows):
        row["installment"] = idx + 1
        if not row["month"] or not row["due_date"]:
            yy, mm = _add_months(base_dt.year, base_dt.month, idx)
            dd = min(28, base_dt.day)
            row["month"] = row["month"] or f"{yy:04d}-{mm:02d}"
            row["due_date"] = row["due_date"] or f"{yy:04d}-{mm:02d}-{dd:02d}"

    principal_sum = round(sum(r["principal_part"] for r in parsed_rows), 2)
    meta_principal = _parse_amount(_find_meta_value(kv, ("capital emprunte", "montant emprunte", "capital", "principal")))
    principal = meta_principal if (meta_principal and meta_principal > 0) else principal_sum

    if parsed_rows and any(r["remaining_capital"] is None for r in parsed_rows):
        rem = principal
        for r in parsed_rows:
            if r["remaining_capital"] is None:
                rem = round(max(0.0, rem - r["principal_part"]), 2)
                r["remaining_capital"] = rem
            else:
                rem = r["remaining_capital"]

    meta_rate = _parse_amount(_find_meta_value(kv, ("taux", "interet nominal")))
    if meta_rate is None and principal > 0 and parsed_rows and parsed_rows[0]["interest_part"] > 0:
        meta_rate = round((parsed_rows[0]["interest_part"] * 12.0 / principal) * 100.0, 2)

    meta_name = _find_meta_value(kv, ("nom du contrat", "nom emprunt", "intitule", "objet", "libelle"))
    meta_lender = _find_meta_value(kv, ("banque", "preteur", "etablissement", "organisme"))
    meta_dur = _parse_amount(_find_meta_value(kv, ("duree", "mois", "echeances")))
    meta_ins = _parse_amount(_find_meta_value(kv, ("assurance",)))

    if not parsed_rows:
        warnings.append("Aucune ligne d'échéancier détectée dans le tableau.")

    contract = {
        "name": meta_name or f"Emprunt {meta_lender or 'importé'}",
        "lender": meta_lender or "Banque",
        "principal": round(float(principal or 0.0), 2),
        "annual_rate": round(float(meta_rate or 0.0), 3),
        "duration_months": len(parsed_rows) if parsed_rows else int(meta_dur or 60),
        "start_date": parsed_rows[0]["due_date"] if parsed_rows else base_date_str,
        "monthly_insurance": round(
            float(
                meta_ins
                if meta_ins is not None
                else (sum(r["insurance_part"] for r in parsed_rows) / len(parsed_rows) if parsed_rows else 0.0)
            ),
            2,
        ),
    }
    return parsed_rows, contract, warnings


def _extract_loan_rows_from_pdf_text(text: str, default_year: int) -> tuple[list[dict], dict[str, Any], list[str]]:
    warnings: list[str] = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    # Recherche ligne d'en-tête dans le texte PDF
    col_order: list[str] = []
    for ln in lines:
        low = _norm(ln)
        hits = []
        for kw, role in (
            ("capital restant", "remaining"),
            ("restant du", "remaining"),
            ("crd", "remaining"),
            ("solde", "remaining"),
            ("amortissement", "principal"),
            ("capital", "principal"),
            ("principal", "principal"),
            ("interet", "interest"),
            ("assur", "insurance"),
            ("mensualite", "total"),
            ("total", "total"),
            ("prelev", "total"),
        ):
            pos = low.find(kw)
            if pos >= 0 and role not in [r for _, r in hits]:
                # Eviter que "capital" match l'intérieur de "capital restant"
                if kw == "capital" and ("capital restant" in low and pos == low.find("capital restant")):
                    continue
                hits.append((pos, role))
        if len(hits) >= 3:
            hits.sort(key=lambda x: x[0])
            col_order = [r for _, r in hits]
            break

    date_pat = re.compile(r"\b(\d{2}[/\-.]\d{2}[/\-.](?:19\d{2}|20\d{2}|\d{2})|(?:19\d{2}|20\d{2})-\d{2}-\d{2}|\d{2}/(?:19\d{2}|20\d{2}))\b")
    num_pat = re.compile(r"(?<![A-Za-z0-9/.\-])(?:\d{1,3}(?:[\s\u00a0\u202f]\d{3})+|\d+)(?:[.,]\d{2})(?!\d)")

    raw_records: list[tuple[Optional[int], str, str, list[float]]] = []
    for ln in lines:
        dm = date_pat.search(ln)
        if not dm:
            continue
        due_iso, due_ym = _parse_date(dm.group(1))
        if not due_iso or not due_ym:
            continue
        before_date = ln[: dm.start()].strip()
        after_date = ln[dm.end() :].strip()
        nums_raw = num_pat.findall(after_date)
        if len(nums_raw) < 2:
            continue
        vals = [_parse_amount(nr) for nr in nums_raw]
        clean_vals = [v for v in vals if v is not None]
        if len(clean_vals) < 2:
            continue
        inst_m = re.match(r"^(\d{1,4})\b", before_date)
        inst_num = int(inst_m.group(1)) if inst_m else None
        raw_records.append((inst_num, due_iso, due_ym, clean_vals))

    schedule_rows: list[dict] = []
    if raw_records:
        max_cols = max(len(r[3]) for r in raw_records)
        if not col_order or len(col_order) != max_cols:
            # Inférence intelligente de l'ordre des colonnes si l'en-tête PDF était scindé
            if max_cols >= 5:
                col_order = ["principal", "interest", "insurance", "total", "remaining"]
            elif max_cols == 4:
                # Tester [principal, interest, total, remaining] vs [total, interest, principal, remaining]
                first_vals = raw_records[0][3]
                if abs((first_vals[0] + first_vals[1]) - first_vals[2]) <= 0.1:
                    col_order = ["principal", "interest", "total", "remaining"]
                elif abs((first_vals[1] + first_vals[2]) - first_vals[0]) <= 0.1:
                    col_order = ["total", "interest", "principal", "remaining"]
                else:
                    col_order = ["principal", "interest", "total", "remaining"]
            elif max_cols == 3:
                col_order = ["principal", "interest", "total"]
            else:
                col_order = ["principal", "interest"]

        for idx, (inst_num, due_iso, due_ym, vals) in enumerate(raw_records):
            mapped = {role: vals[i] for i, role in enumerate(col_order) if i < len(vals)}
            p_v = max(0.0, mapped.get("principal", 0.0))
            i_v = max(0.0, mapped.get("interest", 0.0))
            ins_v = max(0.0, mapped.get("insurance", 0.0))
            tot_v = mapped.get("total", round(p_v + i_v + ins_v, 2))
            rem_v = mapped.get("remaining")
            schedule_rows.append(
                {
                    "installment": inst_num or (idx + 1),
                    "due_date": due_iso,
                    "month": due_ym,
                    "principal_part": round(p_v, 2),
                    "interest_part": round(i_v, 2),
                    "insurance_part": round(ins_v, 2),
                    "total_payment": round(tot_v, 2),
                    "remaining_capital": round(max(0.0, rem_v), 2) if rem_v is not None else None,
                }
            )

    lender = _extract_bank_or_lessor(
        text,
        _KNOWN_BANKS,
        ("banque", "prêteur", "preteur", "établissement", "etablissement"),
        "Banque",
    )
    name_m = re.search(r"(?:objet|contrat|intitul[ée]|pr[êe]t|emprunt)\s*[:\-]\s*([^\n\r]{3,80})", text, re.IGNORECASE)
    contract_name = name_m.group(1).strip() if name_m else f"Emprunt {lender}"

    principal = _extract_regex_amount(
        text,
        (
            r"(?:capital\s+emprunt[ée]|montant\s+(?:du\s+pr[êe]t|emprunt[ée]|total\s+financé)|principal)\s*[:\-]?\s*([0-9\s\u00a0.,]+)\s*(?:€|EUR)?",
        ),
    )
    if (principal is None or principal <= 0) and schedule_rows:
        principal = round(sum(r["principal_part"] for r in schedule_rows), 2)

    rate_m = re.search(
        r"(?:taux\s*(?:annuel|nominal|fixe|d['’]int[ée]r[êe]t)?|teg|taeg)\s*[:\-]?\s*(\d+(?:[.,]\d+)?)\s*%",
        text,
        re.IGNORECASE,
    )
    annual_rate = float(rate_m.group(1).replace(",", ".")) if rate_m else None
    if annual_rate is None and principal and principal > 0 and schedule_rows and schedule_rows[0]["interest_part"] > 0:
        annual_rate = round((schedule_rows[0]["interest_part"] * 12.0 / principal) * 100.0, 2)

    dur_m = re.search(r"dur[ée]e\s*[:\-]?\s*(\d{1,3})\s*(mois|ans?)", text, re.IGNORECASE)
    duration_months = len(schedule_rows) if schedule_rows else (
        int(dur_m.group(1)) * (12 if dur_m.group(2).lower().startswith("an") else 1) if dur_m else 60
    )

    ins_monthly = _extract_regex_amount(
        text,
        (r"assurance(?:\s+mensuelle)?\s*[:\-]?\s*([0-9\s\u00a0.,]+)\s*(?:€|EUR)",),
    )
    if ins_monthly is None and schedule_rows:
        ins_monthly = round(sum(r["insurance_part"] for r in schedule_rows) / len(schedule_rows), 2)

    start_date = schedule_rows[0]["due_date"] if schedule_rows else None
    if not start_date:
        sd_m = re.search(r"(?:1re|premi[èe]re|date\s+de\s+d[ée]but|mise\s+[àa]\s+disposition)[^\d\n]{0,25}(\d{2}[/\-.]\d{2}[/\-.]20\d{2}|20\d{2}-\d{2}-\d{2})", text, re.IGNORECASE)
        if sd_m:
            start_date, _ = _parse_date(sd_m.group(1))
    start_date = start_date or f"{default_year}-01-15"

    if schedule_rows and any(r["remaining_capital"] is None for r in schedule_rows):
        rem = float(principal or 0.0)
        for r in schedule_rows:
            if r["remaining_capital"] is None:
                rem = round(max(0.0, rem - r["principal_part"]), 2)
                r["remaining_capital"] = rem
            else:
                rem = r["remaining_capital"]

    if not schedule_rows:
        warnings.append("Aucun tableau d'échéances structuré détecté dans le PDF ; vérifiez les paramètres extraits.")

    contract = {
        "name": contract_name,
        "lender": lender,
        "principal": round(float(principal or 0.0), 2),
        "annual_rate": round(float(annual_rate or 0.0), 3),
        "duration_months": duration_months,
        "start_date": start_date,
        "monthly_insurance": round(float(ins_monthly or 0.0), 2),
    }
    return schedule_rows, contract, warnings


def parse_loan_document(file_bytes: bytes, filename: str, default_year: int = 2026) -> dict:
    low = (filename or "").lower()
    is_tabular = low.endswith((".xlsx", ".xlsm", ".csv", ".txt")) and file_bytes[:5] != b"%PDF-"

    if is_tabular:
        sheets, fmt = _load_tabular_sheets(file_bytes, filename)
        best_rows: list[dict] = []
        best_contract: dict[str, Any] = {}
        best_warnings: list[str] = []
        for sheet in sheets:
            rows, contract, warns = _parse_loan_tabular_rows(sheet, default_year)
            if len(rows) > len(best_rows) or not best_contract:
                best_rows, best_contract, best_warnings = rows, contract, warns
        return {
            "source_format": fmt,
            "filename": filename,
            "confidence": 0.96 if best_rows else 0.55,
            "warnings": best_warnings,
            "schedule_detected": len(best_rows) > 0,
            "rows_count": len(best_rows),
            "contract": {
                **best_contract,
                "account_loan": "164000",
                "account_interest": "661100",
                "account_insurance": "616000",
                "account_bank": "512000",
                "account_icne": "168840",
                "journal_code": "BQ",
                "icne_journal_code": "OD",
            },
            "schedule_rows": best_rows,
        }

    text, conf, engine = extract_raw_text_hybrid(file_bytes, filename)
    rows, contract, warns = _extract_loan_rows_from_pdf_text(text, default_year)
    warns += reading_warnings(engine)
    if not text.strip():
        warns.insert(0, "Texte illisible ou PDF protégé : vérifiez les valeurs saisies.")
    return {
        "source_format": f"PDF ({engine})",
        "filename": filename,
        "confidence": conf if rows else round(min(conf, 0.72), 2),
        "warnings": warns,
        "schedule_detected": len(rows) > 0,
        "rows_count": len(rows),
        "contract": {
            **contract,
            "account_loan": "164000",
            "account_interest": "661100",
            "account_insurance": "616000",
            "account_bank": "512000",
            "account_icne": "168840",
            "journal_code": "BQ",
            "icne_journal_code": "OD",
        },
        "schedule_rows": rows,
    }


def _parse_leasing_tabular_rows(rows: list[list[Any]], default_year: int) -> tuple[list[dict], dict[str, Any], list[str]]:
    warnings: list[str] = []
    header_idx = -1
    col_map: dict[str, int] = {}

    for idx, row in enumerate(rows):
        candidate: dict[str, int] = {}
        for col_i, cell in enumerate(row):
            role = _classify_leasing_header(_norm(cell))
            if role and role not in candidate:
                candidate[role] = col_i
        if len(candidate) >= 2 and any(r in candidate for r in ("rent_ht", "rent_ttc", "tva")):
            header_idx = idx
            col_map = candidate
            break

    meta_rows = rows[:header_idx] if header_idx >= 0 else rows[:8]
    kv = _extract_kv_metadata(meta_rows)

    meta_tva = _parse_amount(_find_meta_value(kv, ("taux tva", "tva %", "taux de tva")))
    tva_rate = float(meta_tva if meta_tva is not None else 20.0)

    parsed_rows: list[dict] = []
    data_start = header_idx + 1 if header_idx >= 0 else 0
    for r in rows[data_start:]:
        if not r or not any(c is not None and str(c).strip() != "" for c in r):
            continue
        joined = _norm(" ".join(str(c or "") for c in r))
        if joined.startswith("total") or "somme" in joined:
            continue

        inst_val = _parse_amount(r[col_map["installment"]]) if "installment" in col_map and col_map["installment"] < len(r) else None
        due_iso, due_ym = (
            _parse_date(r[col_map["date"]]) if "date" in col_map and col_map["date"] < len(r) else (None, None)
        )
        ht = _parse_amount(r[col_map["rent_ht"]]) if "rent_ht" in col_map and col_map["rent_ht"] < len(r) else None
        tva = _parse_amount(r[col_map["tva"]]) if "tva" in col_map and col_map["tva"] < len(r) else None
        ttc = _parse_amount(r[col_map["rent_ttc"]]) if "rent_ttc" in col_map and col_map["rent_ttc"] < len(r) else None

        if ht is None and ttc is not None:
            ht = round(ttc - tva, 2) if tva is not None else round(ttc / (1.0 + tva_rate / 100.0), 2)
        if ht is None:
            continue
        if tva is None:
            tva = round(ttc - ht, 2) if ttc is not None else round(ht * (tva_rate / 100.0), 2)
        if ttc is None:
            ttc = round(ht + tva, 2)

        parsed_rows.append(
            {
                "installment": int(inst_val) if inst_val and inst_val > 0 else len(parsed_rows) + 1,
                "due_date": due_iso,
                "month": due_ym,
                "rent_ht": round(max(0.0, ht), 2),
                "tva_amount": round(max(0.0, tva), 2),
                "rent_ttc": round(max(0.0, ttc), 2),
            }
        )

    meta_start_iso, _ = _parse_date(_find_meta_value(kv, ("date", "debut", "1er", "premier")))
    base_date_str = meta_start_iso or (parsed_rows[0]["due_date"] if parsed_rows and parsed_rows[0]["due_date"] else f"{default_year}-01-01")
    base_dt = date.fromisoformat(base_date_str)

    n = len(parsed_rows)
    for idx, row in enumerate(parsed_rows):
        row["installment"] = idx + 1
        if not row["month"] or not row["due_date"]:
            yy, mm = _add_months(base_dt.year, base_dt.month, idx)
            dd = min(28, base_dt.day)
            row["month"] = row["month"] or f"{yy:04d}-{mm:02d}"
            row["due_date"] = row["due_date"] or f"{yy:04d}-{mm:02d}-{dd:02d}"

    for idx, row in enumerate(parsed_rows):
        row["remaining_months"] = max(0, n - (idx + 1))
        row["remaining_rents_ht"] = round(sum(r["rent_ht"] for r in parsed_rows[idx + 1 :]), 2)

    meta_name = _find_meta_value(kv, ("bien", "nom", "objet", "materiel", "vehicule", "contrat"))
    meta_lessor = _find_meta_value(kv, ("bailleur", "loueur", "organisme", "leasor"))
    meta_type_raw = _norm(_find_meta_value(kv, ("type", "nature")) or "")
    is_immo = "immo" in meta_type_raw or "immo" in _norm(meta_name or "")
    contract_type = "IMMOBILIER" if is_immo else "MOBILIER"
    meta_orig = _parse_amount(_find_meta_value(kv, ("origine", "valeur neuve", "prix comptant", "valeur bien")))
    meta_opt = _parse_amount(_find_meta_value(kv, ("option", "valeur residuelle", "rachat")))
    meta_dep = _parse_amount(_find_meta_value(kv, ("depot", "garantie", "caution")))
    meta_rent = _parse_amount(_find_meta_value(kv, ("loyer mensuel", "loyer ht")))
    if meta_rent is None and parsed_rows:
        # Loyer courant = médiane ou dernier loyer (gère un 1er loyer majoré)
        sorted_rents = sorted(r["rent_ht"] for r in parsed_rows)
        meta_rent = sorted_rents[len(sorted_rents) // 2]

    if not parsed_rows:
        warnings.append("Aucune ligne de loyer détectée dans le tableau.")

    contract = {
        "name": meta_name or f"Crédit-bail {meta_lessor or 'importé'}",
        "lessor": meta_lessor or "Crédit-Bailleur",
        "contract_type": contract_type,
        "account_num": "612500" if contract_type == "IMMOBILIER" else "612200",
        "account_tva": "445660",
        "account_counterparty": "401000",
        "account_deposit": "275000",
        "account_option_asset": "213000" if contract_type == "IMMOBILIER" else "218200",
        "tva_rate": tva_rate,
        "journal_code": "AC",
        "asset_original_value": round(float(meta_orig or 0.0), 2),
        "start_date": parsed_rows[0]["due_date"] if parsed_rows else base_date_str,
        "duration_months": len(parsed_rows) if parsed_rows else 48,
        "monthly_rent_ht": round(float(meta_rent or 0.0), 2),
        "residual_purchase_option": round(float(meta_opt or 0.0), 2),
        "deposit_amount": round(float(meta_dep or 0.0), 2),
        "is_active": True,
    }
    return parsed_rows, contract, warnings


def _extract_leasing_rows_from_pdf_text(text: str, default_year: int) -> tuple[list[dict], dict[str, Any], list[str]]:
    warnings: list[str] = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    lessor = _extract_bank_or_lessor(
        text,
        _KNOWN_LESSORS,
        ("bailleur", "loueur", "crédit-bailleur", "credit-bailleur", "organisme"),
        "Crédit-Bailleur",
    )
    name_m = re.search(r"(?:bien\s+financ[ée]|objet|mat[ée]riel|v[ée]hicule|contrat)\s*[:\-]\s*([^\n\r]{3,80})", text, re.IGNORECASE)
    contract_name = name_m.group(1).strip() if name_m else f"Contrat CB {lessor}"
    is_immo = bool(re.search(r"\b(?:immobilier|entrep[ôo]t|b[âa]timent|local|6125)\b", text, re.IGNORECASE))
    contract_type = "IMMOBILIER" if is_immo else "MOBILIER"

    tva_m = re.search(r"(?:taux\s+(?:de\s+)?tva|tva)\s*[:\-]?\s*(\d+(?:[.,]\d+)?)\s*%", text, re.IGNORECASE)
    tva_rate = float(tva_m.group(1).replace(",", ".")) if tva_m else 20.0

    orig_val = _extract_regex_amount(text, (r"(?:valeur\s+d['’]origine|prix\s+d['’]achat|valeur\s+du\s+bien|montant\s+financé)\s*[:\-]?\s*([0-9\s\u00a0.,]+)\s*(?:€|EUR)?",))
    option_val = _extract_regex_amount(text, (r"(?:option\s+d['’]achat|valeur\s+r[ée]siduelle|prix\s+de\s+rachat)\s*[:\-]?\s*([0-9\s\u00a0.,]+)\s*(?:€|EUR)?",))
    deposit_val = _extract_regex_amount(text, (r"(?:d[ée]p[ôo]t\s+de\s+garantie|caution)\s*[:\-]?\s*([0-9\s\u00a0.,]+)\s*(?:€|EUR)?",))
    rent_meta = _extract_regex_amount(text, (r"(?:loyer\s+(?:mensuel\s+)?ht|redevance\s+mensuelle(?:\s+ht)?)\s*[:\-]?\s*([0-9\s\u00a0.,]+)\s*(?:€|EUR)?",))

    date_pat = re.compile(r"\b(\d{2}[/\-.]\d{2}[/\-.](?:19\d{2}|20\d{2}|\d{2})|(?:19\d{2}|20\d{2})-\d{2}-\d{2}|\d{2}/(?:19\d{2}|20\d{2}))\b")
    num_pat = re.compile(r"(?<![A-Za-z0-9/.\-])(?:\d{1,3}(?:[\s\u00a0\u202f]\d{3})+|\d+)(?:[.,]\d{2})(?!\d)")

    parsed_rows: list[dict] = []
    for ln in lines:
        dm = date_pat.search(ln)
        if not dm:
            continue
        due_iso, due_ym = _parse_date(dm.group(1))
        if not due_iso or not due_ym:
            continue
        vals = [v for v in (_parse_amount(nr) for nr in num_pat.findall(ln[dm.end() :])) if v is not None]
        if not vals:
            continue
        ht = vals[0]
        if len(vals) >= 3:
            tva_amt, ttc_amt = vals[1], vals[2]
        elif len(vals) == 2:
            if abs(vals[0] + vals[1] - round(vals[0] * (1.0 + tva_rate / 100.0), 2)) < 1.0:
                tva_amt = vals[1]
                ttc_amt = round(ht + tva_amt, 2)
            else:
                ttc_amt = vals[1]
                tva_amt = round(max(0.0, ttc_amt - ht), 2)
        else:
            tva_amt = round(ht * (tva_rate / 100.0), 2)
            ttc_amt = round(ht + tva_amt, 2)

        parsed_rows.append(
            {
                "installment": len(parsed_rows) + 1,
                "due_date": due_iso,
                "month": due_ym,
                "rent_ht": round(ht, 2),
                "tva_amount": round(tva_amt, 2),
                "rent_ttc": round(ttc_amt, 2),
            }
        )

    n = len(parsed_rows)
    for idx, row in enumerate(parsed_rows):
        row["remaining_months"] = max(0, n - (idx + 1))
        row["remaining_rents_ht"] = round(sum(r["rent_ht"] for r in parsed_rows[idx + 1 :]), 2)

    dur_m = re.search(r"dur[ée]e\s*[:\-]?\s*(\d{1,3})\s*(mois|ans?)", text, re.IGNORECASE)
    duration_months = len(parsed_rows) if parsed_rows else (
        int(dur_m.group(1)) * (12 if dur_m.group(2).lower().startswith("an") else 1) if dur_m else 48
    )

    if rent_meta is None and parsed_rows:
        sorted_rents = sorted(r["rent_ht"] for r in parsed_rows)
        rent_meta = sorted_rents[len(sorted_rents) // 2]

    start_date = parsed_rows[0]["due_date"] if parsed_rows else None
    if not start_date:
        sd_m = re.search(r"(?:date\s+de\s+d[ée]but|1er\s+loyer|prise\s+d['’]effet)[^\d\n]{0,25}(\d{2}[/\-.]\d{2}[/\-.]20\d{2}|20\d{2}-\d{2}-\d{2})", text, re.IGNORECASE)
        if sd_m:
            start_date, _ = _parse_date(sd_m.group(1))
    start_date = start_date or f"{default_year}-01-01"

    if not parsed_rows:
        warnings.append("Aucun échéancier mensuel détaillé détecté dans le PDF ; vérifiez les champs contractuels.")

    contract = {
        "name": contract_name,
        "lessor": lessor,
        "contract_type": contract_type,
        "account_num": "612500" if contract_type == "IMMOBILIER" else "612200",
        "account_tva": "445660",
        "account_counterparty": "401000",
        "account_deposit": "275000",
        "account_option_asset": "213000" if contract_type == "IMMOBILIER" else "218200",
        "tva_rate": tva_rate,
        "journal_code": "AC",
        "asset_original_value": round(float(orig_val or 0.0), 2),
        "start_date": start_date,
        "duration_months": duration_months,
        "monthly_rent_ht": round(float(rent_meta or 0.0), 2),
        "residual_purchase_option": round(float(option_val or 0.0), 2),
        "deposit_amount": round(float(deposit_val or 0.0), 2),
        "is_active": True,
    }
    return parsed_rows, contract, warnings


def parse_leasing_document(file_bytes: bytes, filename: str, default_year: int = 2026) -> dict:
    low = (filename or "").lower()
    is_tabular = low.endswith((".xlsx", ".xlsm", ".csv", ".txt")) and file_bytes[:5] != b"%PDF-"

    if is_tabular:
        sheets, fmt = _load_tabular_sheets(file_bytes, filename)
        best_rows: list[dict] = []
        best_contract: dict[str, Any] = {}
        best_warnings: list[str] = []
        for sheet in sheets:
            rows, contract, warns = _parse_leasing_tabular_rows(sheet, default_year)
            if len(rows) > len(best_rows) or not best_contract:
                best_rows, best_contract, best_warnings = rows, contract, warns
        return {
            "source_format": fmt,
            "filename": filename,
            "confidence": 0.96 if best_rows else 0.55,
            "warnings": best_warnings,
            "schedule_detected": len(best_rows) > 0,
            "rows_count": len(best_rows),
            "contract": best_contract,
            "schedule_rows": best_rows,
        }

    text, conf, engine = extract_raw_text_hybrid(file_bytes, filename)
    rows, contract, warns = _extract_leasing_rows_from_pdf_text(text, default_year)
    warns += reading_warnings(engine)
    if not text.strip():
        warns.insert(0, "Texte illisible ou PDF protégé : vérifiez les champs contractuels.")
    return {
        "source_format": f"PDF ({engine})",
        "filename": filename,
        "confidence": conf if rows else round(min(conf, 0.72), 2),
        "warnings": warns,
        "schedule_detected": len(rows) > 0,
        "rows_count": len(rows),
        "contract": contract,
        "schedule_rows": rows,
    }


def build_loan_excel_template() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Tableau Amortissement Emprunt"

    header_fill = PatternFill(start_color="14291A", end_color="14291A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    meta_font = Font(bold=True, color="14291A")

    meta = [
        ("Nom du contrat", "Prêt Équipement Bancaire"),
        ("Banque", "BNP Paribas"),
        ("Capital emprunté", 12000.0),
        ("Taux annuel (%)", 3.6),
        ("Durée (mois)", 4),
        ("Date 1re échéance", "2026-01-15"),
        ("Assurance mensuelle", 15.0),
    ]
    for r_i, (k, v) in enumerate(meta, start=1):
        c1 = ws.cell(row=r_i, column=1, value=k)
        c1.font = meta_font
        ws.cell(row=r_i, column=2, value=v)

    start_row = 9
    headers = ["N°", "Date", "Capital", "Intérêts", "Assurance", "Total", "Capital Restant Dû"]
    for c_i, h in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=c_i, value=h)
        cell.fill = header_fill
        cell.font = header_font

    sample_rows = [
        (1, "2026-01-15", 2986.52, 36.00, 15.00, 3037.52, 9013.48),
        (2, "2026-02-15", 2995.48, 27.04, 15.00, 3037.52, 6018.00),
        (3, "2026-03-15", 3004.47, 18.05, 15.00, 3037.52, 3013.53),
        (4, "2026-04-15", 3013.53, 9.04, 15.00, 3037.57, 0.00),
    ]
    for offset, row_vals in enumerate(sample_rows, start=1):
        for c_i, v in enumerate(row_vals, start=1):
            ws.cell(row=start_row + offset, column=c_i, value=v)

    for col in ws.columns:
        col_letter = col[0].column_letter
        ws.column_dimensions[col_letter].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_leasing_excel_template() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Echéancier Crédit-Bail"

    header_fill = PatternFill(start_color="14291A", end_color="14291A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    meta_font = Font(bold=True, color="14291A")

    meta = [
        ("Bien financé", "Véhicule Utilitaire Électrique"),
        ("Bailleur", "BNP Paribas Lease Group"),
        ("Type", "MOBILIER"),
        ("Valeur d'origine", 32000.0),
        ("Option d'achat", 320.0),
        ("Dépôt de garantie", 1500.0),
        ("Taux TVA (%)", 20.0),
    ]
    for r_i, (k, v) in enumerate(meta, start=1):
        c1 = ws.cell(row=r_i, column=1, value=k)
        c1.font = meta_font
        ws.cell(row=r_i, column=2, value=v)

    start_row = 9
    headers = ["N°", "Date", "Loyer HT", "TVA", "Loyer TTC"]
    for c_i, h in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=c_i, value=h)
        cell.fill = header_fill
        cell.font = header_font

    sample_rows = [
        (1, "2026-01-01", 2500.00, 500.00, 3000.00),
        (2, "2026-02-01", 550.00, 110.00, 660.00),
        (3, "2026-03-01", 550.00, 110.00, 660.00),
        (4, "2026-04-01", 550.00, 110.00, 660.00),
    ]
    for offset, row_vals in enumerate(sample_rows, start=1):
        for c_i, v in enumerate(row_vals, start=1):
            ws.cell(row=start_row + offset, column=c_i, value=v)

    for col in ws.columns:
        col_letter = col[0].column_letter
        ws.column_dimensions[col_letter].width = 24

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
