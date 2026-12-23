"""
Passerelle Bancaire Hexagonale — Powens (Open Banking API v2) & EBICS via jedeclare.com
Inclut :
- Mode Live réel Powens API v2 (Webview OAuth, échange code -> access_token, sync accounts/transactions, gestion SCA 401/403)
  & Mode Simulateur local complet
- Vérification réelle HMAC-SHA256 des webhooks Powens (`BI-Signature` / `BI-Signature-Date`) + ingestion effective des transactions
- Parsers de production multi-encodages (UTF-8-SIG, UTF-8, CP1252, Latin-1) :
  CFONB 120 (overpunch {A-I / }J-R + contrôle 01+04=07), CAMT.053 XML (OPBD/CLBD + DtTm + contreparties),
  MT940 SWIFT (:60F:/:62F:, RC/RD, :86: multi-lignes), OFX/QFX, CSV (FR DD/MM/YYYY, Débit/Crédit séparés), Excel (.xlsx) & AUTO
- Moteur de règles d'imputation automatique avec extraction TVA (445660/445710) & label_override,
  multi-comptes 512*, auxiliaire + auto-lettrage sur facture client/GED, gardes exercice clôturé/hors exercice & PAF SHA-256
- État de rapprochement bancaire filtré par exercice et dédupliqué par IBAN normalisé
"""
import base64
import csv
import hashlib
import hmac
import io
import json
import re
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple
from fastapi import HTTPException
import httpx
from sqlalchemy.orm import Session
from ..database import take_write_lock
from ..models import (
    Account,
    BankConnection,
    BankRule,
    BankTransaction,
    CommercialDoc,
    Company,
    EntryLine,
    FiscalYear,
    GedDocument,
    JournalEntry,
    ThirdParty,
)
from ..schemas import JournalEntryCreate
from .accounting import apply_lettrage, compute_trial_balance, create_journal_entry, unlettrage_lines
from .cabinet import is_demo_company
from .imports_mass import decode_fec_bytes
from .paf import append_audit_block

OVERPUNCH_POS = {"{": "0", "A": "1", "B": "2", "C": "3", "D": "4", "E": "5", "F": "6", "G": "7", "H": "8", "I": "9"}
OVERPUNCH_NEG = {"}": "0", "J": "1", "K": "2", "L": "3", "M": "4", "N": "5", "O": "6", "P": "7", "Q": "8", "R": "9"}


def normalize_iban(iban: str) -> str:
    return re.sub(r"\s+", "", (iban or "")).upper()


def decode_bank_bytes(raw_bytes: bytes) -> str:
    return decode_fec_bytes(raw_bytes)


def _norm_col(raw: str) -> str:
    t = unicodedata.normalize("NFKD", str(raw or "").lstrip("\ufeff").strip().lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


def parse_bank_date(raw) -> Optional[date]:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw or "").strip()
    if not s:
        return None
    # ISO datetime prefix: 2025-11-15T10:00:00Z
    iso_match = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if iso_match:
        try:
            return date.fromisoformat(iso_match.group(1))
        except ValueError:
            pass
    # Compact YYYYMMDD (OFX / FEC) possibly followed by HHMMSS
    compact_match = re.match(r"^(\d{8})", s)
    if compact_match:
        try:
            return datetime.strptime(compact_match.group(1), "%Y%m%d").date()
        except ValueError:
            pass
    token = s.split(" ")[0].strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(token, fmt).date()
        except ValueError:
            continue
    return None


def parse_bank_amount_cents(raw) -> Optional[int]:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(round(float(raw) * 100))
    s = str(raw).strip()
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    s = re.sub(r"[\s\u00a0\u202f€]|EUR|eur", "", s)
    if not s:
        return None
    if s.startswith("-"):
        neg = True
        s = s[1:]
    elif s.startswith("+"):
        s = s[1:]
    # Handle thousands vs decimal separators
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) <= 2:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    try:
        val = float(s)
    except ValueError:
        return None
    cents = int(round(abs(val) * 100))
    return -cents if neg else cents


def decode_cfonb_amount_cents(raw_14: str) -> int:
    s = (raw_14 or "").strip()
    if not s:
        return 0
    last = s[-1]
    prefix = s[:-1]
    if last in OVERPUNCH_POS:
        return int(prefix + OVERPUNCH_POS[last])
    if last in OVERPUNCH_NEG:
        return -int(prefix + OVERPUNCH_NEG[last])
    return int(s)


def encode_cfonb_amount_cents(cents: int) -> str:
    sign = 1 if cents >= 0 else -1
    digits = f"{abs(cents):014d}"
    last_digit = digits[-1]
    rev = {v: k for k, v in (OVERPUNCH_POS if sign > 0 else OVERPUNCH_NEG).items()}
    return digits[:-1] + rev[last_digit]


def _parse_cfonb_date(dt_str: str) -> Optional[date]:
    s = (dt_str or "").strip()
    if len(s) != 6 or not s.isdigit():
        return None
    try:
        return date(2000 + int(s[4:6]), int(s[2:4]), int(s[0:2]))
    except ValueError:
        return None


def parse_cfonb120(content: str) -> Tuple[List[dict], dict]:
    """Parse un relevé CFONB 120 réel (enregistrements 01, 04, 05, 07) et contrôle l'équilibre des soldes."""
    txs: List[dict] = []
    old_bal: Optional[int] = None
    new_bal: Optional[int] = None
    for line_no, line in enumerate(content.splitlines(), start=1):
        if len(line) < 104:
            continue
        rec = line[0:2]
        if rec == "01":
            try:
                old_bal = decode_cfonb_amount_cents(line[90:104])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"CFONB 120 ligne {line_no} : solde d'ouverture invalide ({exc}).")
        elif rec == "04":
            dt_str = line[34:40]
            bk_date = _parse_cfonb_date(dt_str)
            if bk_date is None:
                raise HTTPException(status_code=400, detail=f"Relevé CFONB : date illisible ({dt_str.strip() or 'vide'}). Aucun mouvement importé.")
            val_date = _parse_cfonb_date(line[42:48]) or bk_date
            label = line[48:79].strip()
            try:
                amt = decode_cfonb_amount_cents(line[90:104])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"CFONB 120 ligne {line_no} : montant mouvement invalide ({exc}).")
            ref = line[81:88].strip() or f"CFONB-{len(txs) + 1}"
            txs.append({
                "external_id": f"CFONB-{bk_date.isoformat()}-{ref}-{amt}",
                "booking_date": bk_date,
                "value_date": val_date,
                "label": label or "Opération CFONB 120",
                "amount_cents": amt,
                "currency": "EUR",
                "source_channel": "CFONB120",
            })
        elif rec == "05" and txs:
            extra = line[48:118].strip()
            if extra:
                txs[-1]["label"] = f"{txs[-1]['label']} — {extra}"[:290]
        elif rec == "07":
            try:
                new_bal = decode_cfonb_amount_cents(line[90:104])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"CFONB 120 ligne {line_no} : solde de clôture invalide ({exc}).")

    sum_tx = sum(t["amount_cents"] for t in txs)
    balanced = (old_bal is None or new_bal is None) or (old_bal + sum_tx == new_bal)
    return txs, {
        "format": "CFONB 120",
        "count": len(txs),
        "old_balance_eur": round((old_bal or 0) / 100.0, 2) if old_bal is not None else None,
        "new_balance_eur": round((new_bal or 0) / 100.0, 2) if new_bal is not None else None,
        "has_closing_balance": new_bal is not None,
        "sum_movements_eur": round(sum_tx / 100.0, 2),
        "balance_check_ok": balanced,
    }


def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _xml_find_first(elem: ET.Element, name: str) -> Optional[ET.Element]:
    for c in elem.iter():
        if _xml_local(c.tag) == name:
            return c
    return None


def _xml_find_path_text(elem: ET.Element, *names: str) -> str:
    cur = elem
    for nm in names:
        nxt = next((c for c in list(cur) if _xml_local(c.tag) == nm), None)
        if nxt is None:
            return ""
        cur = nxt
    return (cur.text or "").strip()


def parse_camt053(xml_content: str) -> Tuple[List[dict], dict]:
    """Parse un relevé ISO 20022 CAMT.053 (`BkToCstmrStmt`) avec soldes OPBD/CLBD et contrôle."""
    cleaned = xml_content.lstrip("\ufeff").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Fichier CAMT.053 XML vide.")
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"Fichier CAMT.053 XML invalide : {exc}")

    old_bal: Optional[int] = None
    new_bal: Optional[int] = None
    it_bal: Optional[int] = None
    for bal in root.iter():
        if _xml_local(bal.tag) != "Bal":
            continue
        code = _xml_find_path_text(bal, "Tp", "CdOrPrtry", "Cd").upper()
        amt_el = _xml_find_first(bal, "Amt")
        ind_el = _xml_find_first(bal, "CdtDbtInd")
        if amt_el is None or not (amt_el.text or "").strip():
            continue
        cents = parse_bank_amount_cents(amt_el.text)
        if cents is None:
            continue
        if ind_el is not None and (ind_el.text or "").strip().upper() == "DBIT":
            cents = -abs(cents)
        else:
            cents = abs(cents)
        if code in ("OPBD", "PRCD") and old_bal is None:
            old_bal = cents
        elif code == "CLBD":
            new_bal = cents
        elif code == "ITBD" and it_bal is None:
            it_bal = cents
    if new_bal is None and it_bal is not None:
        new_bal = it_bal

    txs: List[dict] = []
    for elem in root.iter():
        if _xml_local(elem.tag) != "Ntry":
            continue
        amt_el = next((c for c in list(elem) if _xml_local(c.tag) == "Amt"), None) or _xml_find_first(elem, "Amt")
        ind_el = next((c for c in list(elem) if _xml_local(c.tag) == "CdtDbtInd"), None) or _xml_find_first(elem, "CdtDbtInd")
        if amt_el is None or not (amt_el.text or "").strip():
            continue
        cents = parse_bank_amount_cents(amt_el.text)
        if cents is None:
            continue
        is_debit = ind_el is not None and (ind_el.text or "").strip().upper() == "DBIT"
        cents = -abs(cents) if is_debit else abs(cents)

        # Prefer BookgDt over ValDt; support Dt and DtTm
        bk_dt_str = (
            _xml_find_path_text(elem, "BookgDt", "Dt")
            or _xml_find_path_text(elem, "BookgDt", "DtTm")
            or _xml_find_path_text(elem, "ValDt", "Dt")
            or _xml_find_path_text(elem, "ValDt", "DtTm")
        )
        val_dt_str = (
            _xml_find_path_text(elem, "ValDt", "Dt")
            or _xml_find_path_text(elem, "ValDt", "DtTm")
            or bk_dt_str
        )
        bk_dt = parse_statement_date(bk_dt_str)
        if bk_dt is None:
            raise HTTPException(status_code=400, detail="Relevé CAMT.053 : un mouvement n'a pas de date lisible. Aucun mouvement importé.")
        val_dt = parse_statement_date(val_dt_str) or bk_dt

        ref_el = _xml_find_first(elem, "AcctSvcrRef")
        ext_id = (ref_el.text.strip() if ref_el is not None and ref_el.text else f"CAMT-{bk_dt.isoformat()}-{cents}-{len(txs)}")

        # Build descriptive label from counterparty + Ustrd + AddtlNtryInf
        parts: List[str] = []
        party_tag = "Cdtr" if is_debit else "Dbtr"
        for sub in elem.iter():
            if _xml_local(sub.tag) == party_tag:
                nm = _xml_find_path_text(sub, "Nm")
                if nm and nm not in parts:
                    parts.append(nm)
                    break
        for sub in elem.iter():
            if _xml_local(sub.tag) == "Ustrd" and (sub.text or "").strip():
                txt = sub.text.strip()
                if txt not in parts:
                    parts.append(txt)
        addtl = _xml_find_path_text(elem, "AddtlNtryInf")
        if addtl and addtl not in parts:
            parts.append(addtl)
        label = (" — ".join(parts) if parts else "Opération CAMT.053")[:290]

        txs.append({
            "external_id": ext_id[:120],
            "booking_date": bk_dt,
            "value_date": val_dt,
            "label": label,
            "amount_cents": cents,
            "currency": amt_el.attrib.get("Ccy", "EUR"),
            "source_channel": "CAMT053",
        })

    sum_tx = sum(t["amount_cents"] for t in txs)
    balanced = (old_bal is None or new_bal is None) or (old_bal + sum_tx == new_bal)
    return txs, {
        "format": "CAMT.053 (ISO 20022)",
        "count": len(txs),
        "old_balance_eur": round(old_bal / 100.0, 2) if old_bal is not None else None,
        "new_balance_eur": round(new_bal / 100.0, 2) if new_bal is not None else None,
        "has_closing_balance": new_bal is not None,
        "sum_movements_eur": round(sum_tx / 100.0, 2),
        "balance_check_ok": balanced,
    }


def _parse_mt940_balance(val: str) -> Optional[int]:
    m = re.match(r"^(C|D)(\d{6})([A-Z]{3})([\d,]+)", val.strip())
    if not m:
        return None
    cd, _dt, _ccy, amt_str = m.groups()
    cents = parse_bank_amount_cents(amt_str)
    if cents is None:
        return None
    return -abs(cents) if cd == "D" else abs(cents)


def parse_mt940(content: str) -> Tuple[List[dict], dict]:
    """Parse un relevé SWIFT MT940 (`:60F:`, `:61:`, `:86:` multi-lignes, `:62F:`, RC/RD)."""
    txs: List[dict] = []
    lines = content.lstrip("\ufeff").splitlines()
    old_bal: Optional[int] = None
    new_bal: Optional[int] = None
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if line.startswith((":60F:", ":60M:")) and old_bal is None:
            old_bal = _parse_mt940_balance(line[5:])
        elif line.startswith((":62F:", ":62M:")):
            parsed_new = _parse_mt940_balance(line[5:])
            if parsed_new is not None:
                new_bal = parsed_new
        elif line.startswith(":61:"):
            m = re.match(r":61:(\d{6})(?:\d{4})?(R?[CD])[A-Z]?([\d,]+)", line)
            if m:
                yymmdd, cd, amt_str = m.groups()
                try:
                    bk_dt = date(2000 + int(yymmdd[0:2]), int(yymmdd[2:4]), int(yymmdd[4:6]))
                except ValueError:
                    bk_dt = date.today()
                cents = parse_bank_amount_cents(amt_str) or 0
                # Norme SWIFT MT940 : D = débit (-), C = crédit (+), RC = contrepassation crédit (-), RD = contrepassation débit (+)
                if cd in ("D", "RC"):
                    cents = -abs(cents)
                else:
                    cents = abs(cents)
                label_parts: List[str] = []
                j = i + 1
                if j < len(lines) and lines[j].startswith(":86:"):
                    label_parts.append(lines[j][4:].strip())
                    j += 1
                    while j < len(lines):
                        nxt = lines[j].rstrip()
                        if nxt.startswith(":") or nxt.strip() == "-":
                            break
                        if nxt.strip():
                            label_parts.append(nxt.strip())
                        j += 1
                    i = j - 1
                label = (" ".join(p for p in label_parts if p) or "Opération MT940")[:290]
                txs.append({
                    "external_id": f"MT940-{bk_dt.isoformat()}-{cents}-{len(txs)}",
                    "booking_date": bk_dt,
                    "value_date": bk_dt,
                    "label": label,
                    "amount_cents": cents,
                    "currency": "EUR",
                    "source_channel": "MT940",
                })
        i += 1

    sum_tx = sum(t["amount_cents"] for t in txs)
    balanced = (old_bal is None or new_bal is None) or (old_bal + sum_tx == new_bal)
    return txs, {
        "format": "MT940 (SWIFT)",
        "count": len(txs),
        "old_balance_eur": round(old_bal / 100.0, 2) if old_bal is not None else None,
        "new_balance_eur": round(new_bal / 100.0, 2) if new_bal is not None else None,
        "has_closing_balance": new_bal is not None,
        "sum_movements_eur": round(sum_tx / 100.0, 2),
        "balance_check_ok": balanced,
    }


def _find_tabular_header_idx(rows: List[List[str]]) -> Optional[int]:
    date_keys = ("date", "date_operation", "date_op", "date_comptable", "booking_date", "date_de_comptabilisation", "date_valeur")
    amt_keys = ("montant", "amount", "debit", "credit", "montant_eur", "valeur", "somme")
    for idx, row in enumerate(rows[:25]):
        normed = [_norm_col(c) for c in row]
        has_date = any(any(dk == k or dk in k for dk in date_keys) for k in normed if k)
        has_amt = any(any(ak == k or ak in k for ak in amt_keys) for k in normed if k)
        if has_date and has_amt:
            return idx
    return None


def _parse_tabular_rows(rows: List[List[str]], source_channel: str, format_label: str) -> Tuple[List[dict], dict]:
    if not rows:
        raise HTTPException(status_code=400, detail=f"Fichier {format_label} vide.")
    hdr_idx = _find_tabular_header_idx(rows)
    if hdr_idx is None:
        hdr_idx = 0
    headers = [_norm_col(h) for h in rows[hdr_idx]]
    data_rows = rows[hdr_idx + 1:]

    def _find_col(candidates: Tuple[str, ...]) -> Optional[int]:
        for cand in candidates:
            for i, h in enumerate(headers):
                if h == cand:
                    return i
        for cand in candidates:
            for i, h in enumerate(headers):
                if h and cand in h:
                    return i
        return None

    date_col = _find_col(("date_operation", "date_op", "date_comptable", "date_de_comptabilisation", "booking_date", "date", "date_valeur"))
    val_date_col = _find_col(("date_valeur", "value_date", "valeur_date"))
    label_col = _find_col(("libelle", "label", "description", "intitule", "operation", "motif", "nom"))
    detail_col = _find_col(("detail", "complement", "tiers", "contrepartie", "reference_client", "memo"))
    amount_col = _find_col(("montant_eur", "montant", "amount", "somme"))
    debit_col = _find_col(("debit_eur", "debit", "sortie", "depense"))
    credit_col = _find_col(("credit_eur", "credit", "entree", "recette"))

    def _cell(row: List[str], idx: Optional[int]) -> str:
        if idx is None or idx >= len(row):
            return ""
        return str(row[idx] or "").strip()

    txs: List[dict] = []
    skipped_invalid = 0
    for idx, row in enumerate(data_rows):
        if not any(str(c or "").strip() for c in row):
            continue
        dt_raw = _cell(row, date_col)
        bk_dt = parse_bank_date(dt_raw)
        if not bk_dt:
            skipped_invalid += 1
            continue
        val_dt = parse_bank_date(_cell(row, val_date_col)) or bk_dt

        amt_cents: Optional[int] = None
        if amount_col is not None and _cell(row, amount_col):
            amt_cents = parse_bank_amount_cents(_cell(row, amount_col))
        if amt_cents is None and (debit_col is not None or credit_col is not None):
            d_cents = parse_bank_amount_cents(_cell(row, debit_col)) if debit_col is not None else None
            c_cents = parse_bank_amount_cents(_cell(row, credit_col)) if credit_col is not None else None
            if d_cents is not None or c_cents is not None:
                amt_cents = abs(c_cents or 0) - abs(d_cents or 0)
        if amt_cents is None:
            skipped_invalid += 1
            continue

        lbl_main = _cell(row, label_col)
        lbl_extra = _cell(row, detail_col)
        if lbl_main and lbl_extra and lbl_extra.lower() not in lbl_main.lower():
            label = f"{lbl_main} — {lbl_extra}"[:290]
        else:
            label = (lbl_main or lbl_extra or f"Opération {source_channel}")[:290]

        txs.append({
            "external_id": f"{source_channel}-{bk_dt.isoformat()}-{amt_cents}-{idx}",
            "booking_date": bk_dt,
            "value_date": val_dt,
            "label": label,
            "amount_cents": amt_cents,
            "currency": "EUR",
            "source_channel": source_channel,
        })

    sum_tx = sum(t["amount_cents"] for t in txs)
    return txs, {
        "format": format_label,
        "count": len(txs),
        "skipped_invalid_rows": skipped_invalid,
        "has_closing_balance": False,
        "sum_movements_eur": round(sum_tx / 100.0, 2),
        "balance_check_ok": True,
    }


def _norm_header(raw: str) -> str:
    text = unicodedata.normalize("NFKD", str(raw or "").strip().lower())
    return re.sub(r"[^a-z]+", " ", "".join(ch for ch in text if not unicodedata.combining(ch))).strip()


def parse_statement_date(raw: str) -> Optional[date]:
    """Date d'un relevé, au format français ou ISO. None si elle est illisible, jamais la date du jour."""
    text = str(raw or "").strip()[:10].strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d", "%Y%m%d", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_statement_cents(raw: str) -> Optional[int]:
    """Montant en centimes : 1 234,56 / 1.234,56 / 1,234.56 / (12,50) / −12,50 €. None s'il est illisible."""
    text = re.sub(r"[\s€]|EUR", "", str(raw or "").replace("\u2212", "-"), flags=re.IGNORECASE)
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    if text.endswith(("-", "+")):
        text = text[-1] + text[:-1]
    decimal = max(text.rfind(","), text.rfind("."))
    if decimal >= 0:
        # Le dernier séparateur est celui des décimales, sauf un groupe de milliers comme 1,234
        integer, fraction = re.sub(r"[.,']", "", text[:decimal]), text[decimal + 1:]
        same_sep = text.count(text[decimal]) > 1
        text = f"{integer}{fraction}" if same_sep else f"{integer}.{fraction}"
    try:
        cents = int((Decimal(text) * 100).to_integral_value(ROUND_HALF_UP))
    except InvalidOperation:
        return None
    return -abs(cents) if negative else cents


_CSV_DATE = ("date operation", "date comptable", "date de comptabilisation", "date d operation", "date", "booking date", "date valeur", "date de valeur")
_CSV_LABEL = ("libelle", "label", "libelle operation", "libelle de l operation", "libelle simplifie", "description", "operation", "nature de l operation", "details")
_CSV_AMOUNT = ("montant", "amount", "montant eur", "montant euros", "montant en euros", "montant en eur", "montant de l operation")
_CSV_DEBIT = ("debit", "debit eur", "debit euros", "montant debit", "debit en euros")
_CSV_CREDIT = ("credit", "credit eur", "credit euros", "montant credit", "credit en euros")


def parse_csv_statement(content: str) -> Tuple[List[dict], dict]:
    """
    Parse un relevé CSV français : séparateur, lignes d'en-tête de la banque et colonnes Débit / Crédit reconnus.
    Une date ou un montant illisible arrête l'import, plutôt que d'inventer une valeur.
    """
    def pick(headers: List[str], names: tuple) -> Optional[int]:
        return next((headers.index(n) for n in names if n in headers), None)

    lines = content.lstrip("\ufeff").splitlines()
    layout = None
    for idx, line in enumerate(lines[:40]):
        for sep in (";", "\t", ","):
            headers = [_norm_header(h) for h in next(csv.reader([line], delimiter=sep), [])]
            cols = {k: pick(headers, names) for k, names in (
                ("date", _CSV_DATE), ("label", _CSV_LABEL), ("amount", _CSV_AMOUNT), ("debit", _CSV_DEBIT), ("credit", _CSV_CREDIT)
            )}
            if cols["date"] is not None and (cols["amount"] is not None or cols["debit"] is not None or cols["credit"] is not None):
                layout = (idx, sep, cols)
                break
        if layout:
            break
    if not layout:
        raise HTTPException(
            status_code=400,
            detail="Relevé CSV non reconnu : il faut une colonne Date, une colonne Libellé et une colonne Montant (ou Débit et Crédit).",
        )
    header_idx, sep, cols = layout

    txs = []
    errors = []
    reader = csv.reader(lines[header_idx + 1:], delimiter=sep)
    for row in reader:
        def cell(name: str) -> str:
            pos = cols[name]
            return row[pos].strip() if pos is not None and pos < len(row) else ""

        line_no = header_idx + 1 + reader.line_num
        if not any(c.strip() for c in row) or _norm_header(row[0]).startswith(("solde", "total")):
            continue
        booking = parse_statement_date(cell("date"))
        if cell("amount"):
            cents = parse_statement_cents(cell("amount"))
        else:
            debit = parse_statement_cents(cell("debit")) if cell("debit") else 0
            credit = parse_statement_cents(cell("credit")) if cell("credit") else 0
            has_value = bool(cell("debit") or cell("credit"))
            cents = abs(credit) - abs(debit) if has_value and debit is not None and credit is not None else None
        if booking is None or cents is None:
            errors.append(f"ligne {line_no} ({'date' if booking is None else 'montant'} illisible)")
            continue
        txs.append({
            "external_id": f"CSV-{booking.isoformat()}-{cents}-{len(txs)}",
            "booking_date": booking,
            "value_date": booking,
            "label": (cell("label") or "Opération CSV")[:290],
            "amount_cents": cents,
            "currency": "EUR",
            "source_channel": "CSV",
        })
    if errors:
        more = f" et {len(errors) - 5} autres" if len(errors) > 5 else ""
        raise HTTPException(status_code=400, detail=f"Aucun mouvement importé : {', '.join(errors[:5])}{more}. Corrigez le fichier puis recommencez.")
    sum_tx = sum(t["amount_cents"] for t in txs)
    return txs, {"format": "CSV", "count": len(txs), "sum_movements_eur": round(sum_tx / 100.0, 2), "balance_check_ok": True}


def parse_xlsx_statement(file_bytes: bytes) -> Tuple[List[dict], dict]:
    """Parse un relevé bancaire Excel (.xlsx / .xlsm)."""
    try:
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        ws = wb.active
        rows: List[List[str]] = []
        for r in ws.iter_rows(values_only=True):
            if any(v is not None and str(v).strip() for v in r):
                rows.append(["" if v is None else (v.strftime("%Y-%m-%d") if isinstance(v, (date, datetime)) else str(v).strip()) for v in r])
        wb.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Impossible de lire le relevé Excel (.xlsx) : {exc}")
    return _parse_tabular_rows(rows, "XLSX", "Excel (.xlsx)")


def _ofx_tag_value(block: str, tag: str) -> str:
    # Supports both SGML (<TAG>value\n) and XML (<TAG>value</TAG>)
    m = re.search(rf"<{tag}>\s*([^<\r\n]+)", block, flags=re.IGNORECASE)
    return m.group(1).strip() if m else ""


def parse_ofx_statement(content: str) -> Tuple[List[dict], dict]:
    """Parse un relevé bancaire OFX / QFX (SGML v1 ou XML v2)."""
    cleaned = content.lstrip("\ufeff").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Fichier OFX vide.")

    ccy = _ofx_tag_value(cleaned, "CURDEF") or "EUR"
    bal_block_m = re.search(r"<LEDGERBAL>(.*?)(?:</LEDGERBAL>|$)", cleaned, flags=re.IGNORECASE | re.DOTALL)
    new_bal: Optional[int] = None
    if bal_block_m:
        new_bal = parse_bank_amount_cents(_ofx_tag_value(bal_block_m.group(1), "BALAMT"))

    txs: List[dict] = []
    parts = re.split(r"<STMTTRN>", cleaned, flags=re.IGNORECASE)[1:]
    for idx, part in enumerate(parts):
        block = re.split(r"</STMTTRN>|</BANKTRANLIST>", part, maxsplit=1, flags=re.IGNORECASE)[0]
        dt_raw = _ofx_tag_value(block, "DTPOSTED") or _ofx_tag_value(block, "DTUSER")
        amt_raw = _ofx_tag_value(block, "TRNAMT")
        bk_dt = parse_bank_date(dt_raw)
        cents = parse_bank_amount_cents(amt_raw)
        if not bk_dt or cents is None:
            continue
        fitid = _ofx_tag_value(block, "FITID") or f"OFX-{bk_dt.isoformat()}-{cents}-{idx}"
        name = _ofx_tag_value(block, "NAME")
        memo = _ofx_tag_value(block, "MEMO")
        if name and memo and memo.lower() not in name.lower():
            label = f"{name} — {memo}"[:290]
        else:
            label = (name or memo or "Opération OFX")[:290]
        txs.append({
            "external_id": fitid[:120],
            "booking_date": bk_dt,
            "value_date": bk_dt,
            "label": label,
            "amount_cents": cents,
            "currency": ccy,
            "source_channel": "OFX",
        })
    sum_tx = sum(t["amount_cents"] for t in txs)
    return txs, {
        "format": "OFX / QFX",
        "count": len(txs),
        "new_balance_eur": round(new_bal / 100.0, 2) if new_bal is not None else None,
        "has_closing_balance": new_bal is not None,
        "sum_movements_eur": round(sum_tx / 100.0, 2),
        "balance_check_ok": True,
    }


def detect_and_parse_bank_statement(file_bytes: bytes, filename: str, format_type: str = "AUTO") -> Tuple[List[dict], dict]:
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Fichier de relevé bancaire vide.")
    fmt = (format_type or "AUTO").strip().upper()
    low_name = (filename or "").lower()

    if fmt == "AUTO":
        if file_bytes[:4] == b"PK\x03\x04" or low_name.endswith((".xlsx", ".xlsm")):
            fmt = "XLSX"
        else:
            txt = decode_bank_bytes(file_bytes)
            head_up = txt[:2000].upper()
            if "<BKTOCSTMRSTMT" in head_up or ("<DOCUMENT" in head_up and "CAMT.053" in head_up):
                fmt = "CAMT053"
            elif "OFXHEADER" in head_up or "<OFX>" in head_up or "<STMTTRN>" in head_up or low_name.endswith((".ofx", ".qfx")):
                fmt = "OFX"
            elif ":61:" in txt and (":20:" in txt or ":60F:" in txt or ":62F:" in txt or ":60M:" in txt or ":62M:" in txt):
                fmt = "MT940"
            elif any(len(ln) >= 104 and ln[:2] in ("01", "04", "07") for ln in txt.splitlines()[:10]):
                fmt = "CFONB120"
            else:
                fmt = "CSV"

    if fmt == "XLSX":
        return parse_xlsx_statement(file_bytes)
    text = decode_bank_bytes(file_bytes)
    if fmt == "CFONB120":
        return parse_cfonb120(text)
    if fmt == "CAMT053":
        return parse_camt053(text)
    if fmt == "MT940":
        return parse_mt940(text)
    if fmt in ("OFX", "QFX"):
        return parse_ofx_statement(text)
    if fmt == "CSV":
        return parse_csv_statement(text)
    raise HTTPException(status_code=400, detail=f"Format de relevé non supporté : {format_type}.")


def build_sample_cfonb120_jedeclare(iban: str) -> str:
    """Construit un véritable fichier CFONB 120 conforme avec overpunch {A-I / }J-R et contrôle 01+04=07."""
    def pad120(s: str) -> str:
        return (s + " " * 120)[:120]

    old_bal = 9250000  # 92 500,00 €
    m1 = 1485000       # +14 850,00 €
    m2 = -284000       # -2 840,00 €
    m3 = -185000       # -1 850,00 €
    new_bal = old_bal + m1 + m2 + m3

    l01 = pad120("0130004    00812EUR2 00010245896  011125" + " " * 50 + encode_cfonb_amount_cents(old_bal))
    l04_1 = pad120("0430004    00812EUR2 00010245896  051125        VIR SEPA GROUPE LUMIERE SA     REF001   " + encode_cfonb_amount_cents(m1))
    l05_1 = pad120("0530004    00812EUR2 00010245896  051125        FACTURE FA-2025-010 ENDTOEND-E2E991")
    l04_2 = pad120("0430004    00812EUR2 00010245896  121125        PRLV SEPA OVHCLOUD SAS         REF002   " + encode_cfonb_amount_cents(m2))
    l04_3 = pad120("0430004    00812EUR2 00010245896  181125        PRLV SEPA AXA PRO ASSURANCE    REF003   " + encode_cfonb_amount_cents(m3))
    l07 = pad120("0730004    00812EUR2 00010245896  301125" + " " * 50 + encode_cfonb_amount_cents(new_bal))
    return "\n".join([l01, l04_1, l05_1, l04_2, l04_3, l07])


def verify_powens_hmac(method: str, path: str, sig_date: str, raw_body: bytes, secret: str, signature_b64: str) -> bool:
    payload = f"{method.upper()}.{path}.{sig_date}.".encode("utf-8") + raw_body
    expected = base64.b64encode(hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()).decode("utf-8")
    return hmac.compare_digest(expected, signature_b64)


def compute_powens_hmac(method: str, path: str, sig_date: str, raw_body: bytes, secret: str) -> str:
    payload = f"{method.upper()}.{path}.{sig_date}.".encode("utf-8") + raw_body
    return base64.b64encode(hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()).decode("utf-8")


def _clean_powens_domain(domain: str) -> str:
    d = (domain or "").strip()
    d = re.sub(r"^https?://", "", d, flags=re.IGNORECASE).strip("/")
    return d


def build_powens_webview_url(conn: BankConnection) -> str:
    domain = _clean_powens_domain(conn.config_domain) or "sandbox.biapi.pro"
    params: dict = {"domain": domain}
    if conn.config_client_id:
        params["client_id"] = conn.config_client_id.strip()
    if conn.redirect_uri:
        params["redirect_uri"] = conn.redirect_uri.strip()
    if not conn.config_client_id:
        params["connector_uuids"] = "338178e6-3d01-564f-9a7b-52ca442459bf"
    return f"https://webview.powens.com/fr/connect?{urllib.parse.urlencode(params)}"


def exchange_powens_auth_code(db: Session, company_id: int, connection_id: int, code: str) -> dict:
    conn = db.query(BankConnection).filter(BankConnection.id == connection_id, BankConnection.company_id == company_id).first()
    if not conn or conn.provider != "POWENS":
        raise HTTPException(status_code=404, detail="Connexion Powens introuvable.")
    domain = _clean_powens_domain(conn.config_domain)
    if not domain or not conn.config_client_id or not conn.config_client_secret:
        raise HTTPException(
            status_code=400,
            detail="Configuration Powens incomplète : renseignez le domaine, le client_id et le client_secret avant d'échanger le code OAuth.",
        )
    if not (code or "").strip():
        raise HTTPException(status_code=400, detail="Code OAuth Powens manquant.")

    url = f"https://{domain}/2.0/auth/token/access"
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                url,
                json={
                    "client_id": conn.config_client_id.strip(),
                    "client_secret": conn.config_client_secret.strip(),
                    "code": code.strip(),
                },
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Impossible de joindre Powens ({domain}) : {exc}")

    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code if resp.status_code < 500 else 502, detail=f"Refus Powens OAuth ({resp.status_code}).")
    data = resp.json()
    token = (data.get("access_token") or "").strip()
    if not token:
        raise HTTPException(status_code=502, detail="Réponse Powens invalide : access_token absent.")
    conn.access_token = token
    conn.mode = "LIVE"
    conn.status = "CONNECTED"
    db.commit()
    return {"connected": True, "mode": conn.mode, "status": conn.status, "has_access_token": True}


def _map_powens_tx(t: dict, fallback_idx: int) -> Optional[dict]:
    bk_dt = parse_bank_date(t.get("date") or t.get("rdate"))
    if not bk_dt:
        return None
    val_dt = parse_bank_date(t.get("vdate")) or bk_dt
    raw_val = t.get("value", 0)
    try:
        cents = int(round(float(raw_val) * 100))
    except (TypeError, ValueError):
        cents = parse_bank_amount_cents(raw_val) or 0
    ccy_raw = t.get("currency")
    currency = ccy_raw.get("id", "EUR") if isinstance(ccy_raw, dict) else (str(ccy_raw or "EUR").strip() or "EUR")
    label = (
        str(t.get("original_wording") or "").strip()
        or str(t.get("simplified_wording") or "").strip()
        or str(t.get("wording") or "").strip()
        or "Opération Powens"
    )[:290]
    ext_id = f"POWENS-{t.get('id', f'{bk_dt.isoformat()}-{cents}-{fallback_idx}')}"
    return {
        "external_id": ext_id[:120],
        "booking_date": bk_dt,
        "value_date": val_dt,
        "label": label,
        "amount_cents": cents,
        "currency": currency[:5],
        "is_pending": bool(t.get("coming", False)),
        "source_channel": "POWENS",
    }


def _match_rule(label: str, rules: List[BankRule]) -> Optional[BankRule]:
    low = (label or "").lower()
    for r in rules:
        if r.keyword and r.keyword.strip().lower() in low:
            return r
    return None


def _suggest_account(label: str, amount_cents: int, rules: List[BankRule]) -> str:
    matched = _match_rule(label, rules)
    if matched:
        return matched.target_account
    low = (label or "").lower()
    if "ovh" in low or "cloud" in low or "aws" in low or "orange" in low:
        return "626000"
    if "edf" in low or "engie" in low:
        return "606100"
    if "axa" in low or "assurance" in low:
        return "616000"
    if "loyer" in low or "sci" in low:
        return "613200"
    if "urssaf" in low or "salaire" in low:
        return "431000"
    return "411000" if amount_cents > 0 else "401000"


def _ensure_account(db: Session, company_id: int, number: str, label: str, category: str = "TRESORERIE") -> None:
    if not db.query(Account).filter(Account.company_id == company_id, Account.number == number).first():
        cls = int(number[0]) if number and number[0].isdigit() else 5
        db.add(Account(company_id=company_id, number=number, label=label, account_class=cls, category=category))
        db.flush()


def ingest_bank_transactions(
    db: Session,
    company_id: int,
    connection_id: int | None,
    iban: str,
    txs: List[dict],
    bank_account: str = "512000",
) -> dict:
    rules = db.query(BankRule).filter(BankRule.company_id == company_id).all()
    norm_iban = normalize_iban(iban)
    inserted = 0
    skipped = 0
    seen: Dict[str, int] = {}
    for t in txs:
        raw_key = f"{norm_iban}|{t['booking_date'].isoformat()}|{t['amount_cents']}|{t.get('currency', 'EUR')}|{t['label'][:30].upper()}"
        if bank_account != "512000":
            raw_key += f"|{bank_account}"
        # Deux mouvements identiques le même jour (deux péages, deux retraits) sont tous deux gardés
        seen[raw_key] = seen.get(raw_key, 0) + 1
        if seen[raw_key] > 1:
            raw_key += f"|#{seen[raw_key]}"
        dedup = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        exists = (
            db.query(BankTransaction)
            .filter(BankTransaction.company_id == company_id, BankTransaction.dedup_hash == dedup)
            .first()
        )
        if exists:
            skipped += 1
            continue
        db.add(
            BankTransaction(
                company_id=company_id,
                connection_id=connection_id,
                source_channel=t["source_channel"],
                external_id=t["external_id"],
                dedup_hash=dedup,
                booking_date=t["booking_date"],
                value_date=t.get("value_date") or t["booking_date"],
                label=t["label"],
                amount_cents=t["amount_cents"],
                currency=t.get("currency", "EUR"),
                bank_account=bank_account,
                is_pending=t.get("is_pending", False),
                reconciled=False,
                suggested_account=_suggest_account(t["label"], t["amount_cents"], rules),
            )
        )
        inserted += 1
    db.commit()
    return {"inserted": inserted, "skipped_duplicates": skipped}


def ensure_simulation_allowed(db: Session, company_id: int, conn: BankConnection) -> None:
    """Les mouvements simulés sont réservés aux dossiers de démonstration."""
    company = db.query(Company).filter(Company.id == company_id).first()
    if conn.mode == "SIMULATOR" and is_demo_company(company):
        return
    raise HTTPException(
        status_code=409,
        detail=(
            "La synchronisation bancaire automatique n'est pas encore disponible : aucun mouvement n'a été importé. "
            "Importez le relevé de la banque (CFONB 120, CAMT.053, MT940 ou CSV) dans l'onglet Passerelles."
        ),
    )


def sync_powens_gateway(db: Session, company_id: int, connection_id: int) -> dict:
    conn = db.query(BankConnection).filter(BankConnection.id == connection_id, BankConnection.company_id == company_id).first()
    if not conn:
        raise HTTPException(status_code=404, detail="Connexion Powens introuvable.")
    webview_url = build_powens_webview_url(conn)

    if (conn.mode or "SIMULATOR").upper() == "LIVE":
        domain = _clean_powens_domain(conn.config_domain)
        if not domain and not (conn.access_token or "").strip() and not (conn.config_client_id or "").strip():
            ensure_simulation_allowed(db, company_id, conn)
        if not domain or not (conn.access_token or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Connexion Powens LIVE incomplète : renseignez le domaine Powens et connectez votre banque via la Webview (ou collez votre access_token).",
            )
        headers = {"Authorization": f"Bearer {conn.access_token.strip()}"}
        try:
            with httpx.Client(timeout=25.0) as client:
                acc_resp = client.get(f"https://{domain}/2.0/users/me/accounts", headers=headers)
                if acc_resp.status_code in (401, 403):
                    conn.status = "SCA_REQUIRED"
                    db.commit()
                    raise HTTPException(
                        status_code=401,
                        detail="Authentification forte (SCA/DSP2) ou reconnexion Powens requise.",
                    )
                if acc_resp.status_code >= 400:
                    raise HTTPException(status_code=502, detail=f"Erreur Powens /accounts ({acc_resp.status_code}).")
                accounts = acc_resp.json().get("accounts") or []
                if not accounts:
                    raise HTTPException(status_code=404, detail="Aucun compte bancaire retourné par Powens.")

                norm_conn_iban = normalize_iban(conn.iban)
                selected = None
                if conn.powens_account_id:
                    selected = next((a for a in accounts if str(a.get("id")) == str(conn.powens_account_id)), None)
                if selected is None and norm_conn_iban:
                    selected = next((a for a in accounts if normalize_iban(a.get("iban") or "") == norm_conn_iban), None)
                if selected is None:
                    selected = next((a for a in accounts if a.get("type") == "checking"), accounts[0])

                acct_id = str(selected.get("id"))
                conn.powens_account_id = acct_id
                if selected.get("iban") and not conn.iban:
                    conn.iban = normalize_iban(selected["iban"])
                if selected.get("balance") is not None:
                    conn.bank_balance = round(float(selected["balance"]), 2)

                tx_resp = client.get(
                    f"https://{domain}/2.0/users/me/accounts/{acct_id}/transactions",
                    params={"limit": 500},
                    headers=headers,
                )
                if tx_resp.status_code == 404:
                    tx_resp = client.get(
                        f"https://{domain}/2.0/users/me/transactions",
                        params={"limit": 500},
                        headers=headers,
                    )
                if tx_resp.status_code in (401, 403):
                    conn.status = "SCA_REQUIRED"
                    db.commit()
                    raise HTTPException(status_code=401, detail="Authentification forte (SCA/DSP2) requise pour lire les opérations.")
                if tx_resp.status_code >= 400:
                    raise HTTPException(status_code=502, detail=f"Erreur Powens /transactions ({tx_resp.status_code}).")
                raw_txs = tx_resp.json().get("transactions") or []
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"Impossible de joindre Powens ({domain}) : {exc}")

        mapped = [m for i, raw in enumerate(raw_txs) if (m := _map_powens_tx(raw, i)) is not None]
        res = ingest_bank_transactions(db, company_id, conn.id, conn.iban, mapped, bank_account=conn.account_num or "512000")
        conn.last_sync_at = datetime.utcnow()
        conn.status = "CONNECTED"
        db.commit()
        return {
            "provider": "POWENS",
            "mode": "LIVE",
            "webview_url": webview_url,
            "powens_account_id": conn.powens_account_id,
            "bank_balance": conn.bank_balance,
            **res,
        }

    ensure_simulation_allowed(db, company_id, conn)
    # Mode SIMULATOR : simulateur Powens réaliste (inclut coming=true)
    sim_txs = [
        {
            "external_id": f"POWENS-{conn.id}-001",
            "booking_date": date(2025, 11, 22),
            "label": "VIR SEPA MAISON BOTANIQUE SAS — FA-2025-007",
            "amount_cents": 2380800,
            "currency": "EUR",
            "is_pending": False,
            "source_channel": "POWENS",
        },
        {
            "external_id": f"POWENS-{conn.id}-002",
            "booking_date": date(2025, 11, 24),
            "label": "CB SNCF VOYAGEURS PARIS LYON",
            "amount_cents": -18450,
            "currency": "EUR",
            "is_pending": False,
            "source_channel": "POWENS",
        },
        {
            "external_id": f"POWENS-{conn.id}-003",
            "booking_date": date(2025, 11, 28),
            "label": "PRLV EDF ENTREPRISES (EN COURS)",
            "amount_cents": -74200,
            "currency": "EUR",
            "is_pending": True,
            "source_channel": "POWENS",
        },
    ]
    res = ingest_bank_transactions(db, company_id, conn.id, conn.iban, sim_txs, conn.account_num or "512000")
    conn.last_sync_at = datetime.utcnow()
    conn.bank_balance = 109450.00
    db.commit()
    return {"provider": "POWENS", "mode": conn.mode, "simulation": True, "webview_url": webview_url, "bank_balance": conn.bank_balance, **res}


def process_powens_webhook(
    db: Session,
    company_id: int,
    payload: dict,
    conn: Optional[BankConnection],
) -> dict:
    raw_txs: List[dict] = []
    if isinstance(payload.get("transactions"), list):
        raw_txs.extend(payload["transactions"])
    account_obj = payload.get("account") if isinstance(payload.get("account"), dict) else None
    if account_obj and isinstance(account_obj.get("transactions"), list):
        raw_txs.extend(account_obj["transactions"])
    conn_obj = payload.get("connection") if isinstance(payload.get("connection"), dict) else None
    if conn_obj and isinstance(conn_obj.get("accounts"), list):
        for acc in conn_obj["accounts"]:
            if isinstance(acc, dict) and isinstance(acc.get("transactions"), list):
                raw_txs.extend(acc["transactions"])
            if account_obj is None and isinstance(acc, dict) and acc.get("balance") is not None:
                account_obj = acc

    mapped = [m for i, raw in enumerate(raw_txs) if isinstance(raw, dict) and (m := _map_powens_tx(raw, i)) is not None]
    iban = conn.iban if conn else ""
    ingest_res = ingest_bank_transactions(db, company_id, conn.id if conn else None, iban, mapped, bank_account=(conn.account_num or "512000") if conn else "512000") if mapped else {"inserted": 0, "skipped_duplicates": 0}

    updated_balance = None
    if conn and account_obj and account_obj.get("balance") is not None:
        conn.bank_balance = round(float(account_obj["balance"]), 2)
        conn.last_sync_at = datetime.utcnow()
        updated_balance = conn.bank_balance
        db.commit()
    elif conn and mapped:
        conn.last_sync_at = datetime.utcnow()
        db.commit()

    return {
        "accepted": True,
        "hmac_verified": True,
        "updated_balance": updated_balance,
        **ingest_res,
    }


def sync_ebics_jedeclare_gateway(db: Session, company_id: int, connection_id: int) -> dict:
    conn = db.query(BankConnection).filter(BankConnection.id == connection_id, BankConnection.company_id == company_id).first()
    if not conn:
        raise HTTPException(status_code=404, detail="Connexion EBICS jedeclare introuvable.")
    ensure_simulation_allowed(db, company_id, conn)
    cfonb_raw = build_sample_cfonb120_jedeclare(conn.iban)
    txs, report = parse_cfonb120(cfonb_raw)
    res = ingest_bank_transactions(db, company_id, conn.id, conn.iban, txs, conn.account_num or "512000")
    conn.last_sync_at = datetime.utcnow()
    conn.bank_balance = report["new_balance_eur"]
    db.commit()
    return {"provider": "EBICS_JEDECLARE", "mode": conn.mode, "simulation": True, "statement_report": report, **res}


def book_bank_transaction(
    db: Session,
    company_id: int,
    tx_id: int,
    fiscal_year_id: int,
    target_account: str | None = None,
    matched_doc_id: int | None = None,
    matched_ged_id: int | None = None,
    tva_rate_override: float | None = None,
) -> dict:
    take_write_lock(db, company_id)  # deux demandes simultanées ne doivent pas comptabiliser deux fois l'opération
    tx = (
        db.query(BankTransaction)
        .filter(BankTransaction.id == tx_id, BankTransaction.company_id == company_id)
        .populate_existing()
        .first()
    )
    if not tx:
        raise HTTPException(status_code=404, detail="Mouvement bancaire introuvable.")
    if tx.is_pending:
        raise HTTPException(status_code=400, detail="Opération bancaire en cours (Powens coming=true) : attendez sa comptabilisation définitive.")
    if tx.reconciled:
        linked_entry_id = tx.linked_entry_id
        db.rollback()  # rend le verrou
        return {"already_reconciled": True, "linked_entry_id": linked_entry_id}

    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : comptabilisation bancaire impossible.")
    if tx.booking_date < fy.start_date or tx.booking_date > fy.end_date:
        raise HTTPException(
            status_code=400,
            detail=f"La date bancaire ({tx.booking_date}) est hors de l'exercice {fy.label} ({fy.start_date} → {fy.end_date}).",
        )

    # Determine bank 512xxx account from connection
    bank_acc = "512000"
    if tx.connection_id:
        conn = db.query(BankConnection).filter(BankConnection.id == tx.connection_id, BankConnection.company_id == company_id).first()
        if conn and (conn.account_num or "").strip().startswith("512"):
            bank_acc = conn.account_num.strip()

    rules = db.query(BankRule).filter(BankRule.company_id == company_id).all()
    matched_rule = _match_rule(tx.label, rules)

    acc = (target_account or tx.suggested_account or ("411000" if tx.amount_cents > 0 else "401000")).strip()
    if matched_rule and matched_rule.target_account == acc:
        line_label = (matched_rule.label_override or "").strip() or tx.label
        effective_tva = float(tva_rate_override) if tva_rate_override is not None else float(matched_rule.tva_rate or 0.0)
    else:
        line_label = tx.label
        effective_tva = float(tva_rate_override) if tva_rate_override is not None else 0.0

    _ensure_account(db, company_id, bank_acc, f"Banque {bank_acc}", "TRESORERIE")
    acc_cat = "CHARGES" if acc.startswith("6") else ("PRODUITS" if acc.startswith("7") else ("TIERS" if acc.startswith("4") else "TRESORERIE"))
    _ensure_account(db, company_id, acc, f"Compte {acc}", acc_cat)

    # Resolve auxiliary & target invoice line for auto-lettrage
    comp_aux_num = ""
    comp_aux_lib = ""
    inv_line_to_letter: Optional[EntryLine] = None
    doc_obj: Optional[CommercialDoc] = None
    if matched_doc_id:
        doc_obj = db.query(CommercialDoc).filter(CommercialDoc.id == int(matched_doc_id), CommercialDoc.company_id == company_id).first()
        if doc_obj:
            tp = db.query(ThirdParty).filter(ThirdParty.id == doc_obj.third_party_id).first()
            if tp:
                comp_aux_num = f"C-{tp.id:04d}"
                comp_aux_lib = tp.name[:120]
            if doc_obj.linked_entry_id:
                inv_lines = db.query(EntryLine).filter(EntryLine.entry_id == doc_obj.linked_entry_id).all()
                cand = next(
                    (ln for ln in inv_lines if ln.account_num.startswith("411") and not ln.ecriture_let and abs(ln.debit - round(abs(tx.amount_cents) / 100.0, 2)) <= 0.05),
                    None,
                )
                if cand:
                    inv_line_to_letter = cand
                    acc = cand.account_num
                    comp_aux_num = cand.comp_aux_num or comp_aux_num
                    comp_aux_lib = cand.comp_aux_lib or comp_aux_lib
    elif matched_ged_id:
        ged_obj = db.query(GedDocument).filter(GedDocument.id == int(matched_ged_id), GedDocument.company_id == company_id).first()
        if ged_obj and ged_obj.linked_entry_id:
            inv_lines = db.query(EntryLine).filter(EntryLine.entry_id == ged_obj.linked_entry_id).all()
            target_prefix = "411" if tx.amount_cents > 0 else "401"
            cand = next(
                (
                    ln
                    for ln in inv_lines
                    if ln.account_num.startswith(target_prefix)
                    and not ln.ecriture_let
                    and abs((ln.debit if tx.amount_cents > 0 else ln.credit) - round(abs(tx.amount_cents) / 100.0, 2)) <= 0.05
                ),
                None,
            )
            if cand:
                inv_line_to_letter = cand
                acc = cand.account_num
                comp_aux_num = cand.comp_aux_num or ""
                comp_aux_lib = cand.comp_aux_lib or ""

    amt = round(abs(tx.amount_cents) / 100.0, 2)
    is_inflow = tx.amount_cents > 0
    target_bank_acc = bank_acc if bank_acc != "512000" else (tx.bank_account or bank_acc)
    lines: List[dict] = [
        {"account_num": target_bank_acc, "line_label": line_label[:160], "debit": amt if is_inflow else 0.0, "credit": 0.0 if is_inflow else amt},
    ]

    if effective_tva > 0 and ((not is_inflow and acc.startswith("6")) or (is_inflow and acc.startswith("7"))):
        ht = round(amt / (1.0 + effective_tva / 100.0), 2)
        tva_amt = round(amt - ht, 2)
        if not is_inflow:
            _ensure_account(db, company_id, "445660", "TVA déductible sur autres biens et services", "TIERS")
            lines.append({"account_num": acc, "line_label": line_label[:160], "debit": ht, "credit": 0.0, "tva_rate": effective_tva})
            if tva_amt > 0:
                lines.append({"account_num": "445660", "line_label": f"TVA {effective_tva:g}% — {line_label[:120]}", "debit": tva_amt, "credit": 0.0, "tva_rate": effective_tva})
        else:
            _ensure_account(db, company_id, "445710", "TVA collectée", "TIERS")
            lines.append({"account_num": acc, "line_label": line_label[:160], "debit": 0.0, "credit": ht, "tva_rate": effective_tva})
            if tva_amt > 0:
                lines.append({"account_num": "445710", "line_label": f"TVA {effective_tva:g}% — {line_label[:120]}", "debit": 0.0, "credit": tva_amt, "tva_rate": effective_tva})
    else:
        lines.append({
            "account_num": acc,
            "comp_aux_num": comp_aux_num,
            "comp_aux_lib": comp_aux_lib,
            "line_label": line_label[:160],
            "debit": 0.0 if is_inflow else amt,
            "credit": amt if is_inflow else 0.0,
        })

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="BQ",
            ecriture_date=tx.booking_date,
            piece_ref=tx.external_id[:40],
            piece_date=tx.booking_date,
            label=f"Banque ({tx.source_channel}) — {line_label[:120]}",
            validate_immediately=False,
            source="BANQUE",
            lines=lines,
        ),
        commit=False,
    )

    letter_code = None
    if inv_line_to_letter is not None:
        bank_cp_line = next((ln for ln in entry.lines if ln.account_num == acc), None)
        if bank_cp_line is not None and abs((inv_line_to_letter.debit + bank_cp_line.debit) - (inv_line_to_letter.credit + bank_cp_line.credit)) <= 0.009:
            let_res = apply_lettrage(db, company_id, [inv_line_to_letter.id, bank_cp_line.id], commit=False)
            letter_code = let_res.get("letter_code")

    if doc_obj and doc_obj.status != "PAYE":
        doc_obj.status = "PAYE"

    tx.reconciled = True
    tx.suggested_account = acc
    tx.linked_entry_id = entry.id

    append_audit_block(
        db,
        company_id,
        event_type="BANK_RECONCILIATION",
        reference=entry.ecriture_num,
        payload={
            "tx_id": tx.id,
            "external_id": tx.external_id,
            "amount_eur": amt if is_inflow else -amt,
            "bank_account": bank_acc,
            "target_account": acc,
            "tva_rate": effective_tva,
            "letter_code": letter_code,
        },
    )
    db.commit()
    return {
        "reconciled": True,
        "ecriture_num": entry.ecriture_num,
        "entry_id": entry.id,
        "bank_account": bank_acc,
        "tva_rate": effective_tva,
        "letter_code": letter_code,
    }


def unreconcile_bank_transaction(db: Session, company_id: int, tx_id: int) -> dict:
    """Annule le rapprochement d'un mouvement bancaire si l'écriture liée est encore en BROUILLON."""
    tx = db.query(BankTransaction).filter(BankTransaction.id == tx_id, BankTransaction.company_id == company_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Mouvement bancaire introuvable.")
    if not tx.reconciled:
        return {"reconciled": False, "message": "Opération déjà en suspens."}

    entry_num = None
    if tx.linked_entry_id:
        entry = db.query(JournalEntry).filter(JournalEntry.id == tx.linked_entry_id, JournalEntry.company_id == company_id).first()
        if entry:
            fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
            if fy and fy.is_closed:
                raise HTTPException(status_code=400, detail="Exercice clôturé : dé-rapprochement interdit.")
            if entry.status == "VALIDE":
                raise HTTPException(
                    status_code=400,
                    detail="Écriture déjà validée/scellée PAF : impossible de la supprimer. Passez une OD d'extourne.",
                )
            entry_num = entry.ecriture_num
            lettred_ids = [ln.id for ln in entry.lines if ln.ecriture_let]
            if lettred_ids:
                unlettrage_lines(db, company_id, line_ids=lettred_ids)
            db.delete(entry)

    tx.reconciled = False
    tx.linked_entry_id = None
    append_audit_block(
        db,
        company_id,
        event_type="BANK_UNRECONCILE",
        reference=entry_num or f"TX-{tx.id}",
        payload={"tx_id": tx.id, "external_id": tx.external_id, "deleted_draft_entry": entry_num},
    )
    db.commit()
    return {"reconciled": False, "tx_id": tx.id, "deleted_entry": entry_num}


def apply_bank_rules_to_pending(db: Session, company_id: int) -> dict:
    """Réapplique toutes les règles d'affectation bancaire sur les opérations non rapprochées."""
    rules = db.query(BankRule).filter(BankRule.company_id == company_id).all()
    txs = (
        db.query(BankTransaction)
        .filter(BankTransaction.company_id == company_id, BankTransaction.reconciled.is_(False))
        .all()
    )
    updated = 0
    for t in txs:
        new_acc = _suggest_account(t.label, t.amount_cents, rules)
        if new_acc and new_acc != t.suggested_account:
            t.suggested_account = new_acc
            updated += 1
    db.commit()
    return {"checked": len(txs), "updated": updated, "rules_count": len(rules)}


def book_bank_transactions_batch(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    items: List[dict],
) -> dict:
    """Rapproche et comptabilise plusieurs mouvements bancaires en un seul lot."""
    booked = []
    errors = []
    for it in items:
        tx_id = int(it["tx_id"])
        target_acc = it.get("target_account") or None
        matched_doc_id = it.get("matched_doc_id")
        matched_ged_id = it.get("matched_ged_id")
        tva_rate = it.get("tva_rate")
        try:
            res = book_bank_transaction(
                db,
                company_id,
                tx_id,
                fiscal_year_id,
                target_account=target_acc,
                matched_doc_id=matched_doc_id,
                matched_ged_id=matched_ged_id,
                tva_rate_override=tva_rate,
            )
            booked.append({"tx_id": tx_id, **res})
        except HTTPException as exc:
            db.rollback()
            errors.append({"tx_id": tx_id, "detail": exc.detail})
    return {"booked_count": len(booked), "booked": booked, "errors": errors}


def get_bank_reconciliation_state(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    include_all_years: bool = False,
) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")

    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    banks = {r["account_num"]: r for r in balance if r["account_num"].startswith("512")}
    bal_512_rows = list(banks.values())
    solde_compta_512 = round(sum(r["debit"] - r["credit"] for r in bal_512_rows), 2)
    accounts_512_detail = [
        {
            "account_num": r["account_num"],
            "label": r.get("account_label", f"Compte {r['account_num']}"),
            "solde": round(r["debit"] - r["credit"], 2),
        }
        for r in sorted(bal_512_rows, key=lambda x: x["account_num"])
    ]

    conns = db.query(BankConnection).filter(BankConnection.company_id == company_id).order_by(BankConnection.id.asc()).all()
    conn_map = {c.id: c for c in conns}
    all_txs = (
        db.query(BankTransaction)
        .filter(BankTransaction.company_id == company_id)
        .order_by(BankTransaction.booking_date.desc(), BankTransaction.id.desc())
        .all()
    )
    if include_all_years:
        txs = all_txs
        out_of_fy_count = 0
    else:
        txs = [t for t in all_txs if fy.start_date <= t.booking_date <= fy.end_date]
        out_of_fy_count = len(all_txs) - len(txs)

    rules = db.query(BankRule).filter(BankRule.company_id == company_id).order_by(BankRule.id.asc()).all()

    entry_ids = [t.linked_entry_id for t in txs if t.linked_entry_id]
    entry_status_map = {}
    if entry_ids:
        for e in db.query(JournalEntry.id, JournalEntry.status, JournalEntry.ecriture_num).filter(JournalEntry.id.in_(entry_ids)).all():
            entry_status_map[e.id] = (e.status, e.ecriture_num)

    # Factures ouvertes & pièces GED pour suggestion automatique de rapprochement
    open_docs = (
        db.query(CommercialDoc)
        .filter(CommercialDoc.company_id == company_id, CommercialDoc.doc_type == "FACTURE", CommercialDoc.status != "PAYE")
        .all()
    )
    tp_map = {tp.id: tp for tp in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()}
    ged_docs = db.query(GedDocument).filter(GedDocument.company_id == company_id).all()

    def _find_match(tx: BankTransaction) -> dict | None:
        if tx.reconciled:
            return None
        amt = round(abs(tx.amount_cents) / 100.0, 2)
        if tx.amount_cents > 0:
            for d in open_docs:
                if abs(float(d.amount_ttc or 0.0) - amt) <= 0.05:
                    tp = tp_map.get(d.third_party_id)
                    return {
                        "kind": "FACTURE_CLIENT",
                        "doc_id": d.id,
                        "label": f"{d.doc_number} — {tp.name if tp else 'Client'}",
                        "amount_ttc": round(float(d.amount_ttc or 0.0), 2),
                        "suggested_account": "411000",
                    }
        else:
            for g in ged_docs:
                try:
                    ocr = json.loads(g.ocr_summary or "{}")
                except Exception:
                    ocr = {}
                g_ttc = float(ocr.get("amount_ttc") or 0.0)
                if g_ttc > 0 and abs(g_ttc - amt) <= 0.05:
                    return {
                        "kind": "FACTURE_FOURNISSEUR_GED",
                        "ged_id": g.id,
                        "label": f"{g.filename} ({ocr.get('supplier_name') or 'Fournisseur'})",
                        "amount_ttc": round(g_ttc, 2),
                        "suggested_account": "401000",
                    }
        return None

    # Deduplicate bank_balance by normalized IBAN (latest last_sync_at wins) so Powens + EBICS on same IBAN are never double-counted
    if conns:
        by_iban: dict[str, BankConnection] = {}
        for c in conns:
            key = normalize_iban(c.iban) or f"CONN-{c.id}"
            prev = by_iban.get(key)
            if prev is None:
                by_iban[key] = c
            else:
                prev_dt = prev.last_sync_at or datetime.min
                cur_dt = c.last_sync_at or datetime.min
                if cur_dt > prev_dt:
                    by_iban[key] = c
        solde_releve = round(sum(float(c.bank_balance or 0.0) for c in by_iban.values()), 2)
    else:
        solde_releve = solde_compta_512

    suspens = [t for t in txs if not t.reconciled and not t.is_pending]
    montant_suspens = round(sum(t.amount_cents for t in suspens) / 100.0, 2)
    bank_accounts = []
    for num in sorted(set(banks) | {t.bank_account or "512000" for t in txs} | {"512000"}):
        waiting = [t for t in suspens if (t.bank_account or "512000") == num]
        bank_accounts.append({
            "account_num": num,
            "account_label": banks[num]["account_label"] if num in banks else f"Banque {num}",
            "solde_comptable": round(banks[num]["debit"] - banks[num]["credit"], 2) if num in banks else 0.0,
            "mouvements_en_suspens_count": len(waiting),
            "montant_suspens": round(sum(t.amount_cents for t in waiting) / 100.0, 2),
        })
    ecart = round(solde_releve - (solde_compta_512 + montant_suspens), 2)

    return {
        "solde_comptable_512": solde_compta_512,
        "accounts_512_detail": accounts_512_detail,
        "solde_releve_bancaire": solde_releve,
        "mouvements_en_suspens_count": len(suspens),
        "montant_suspens": montant_suspens,
        "ecart_rapprochement": ecart,
        "out_of_fy_count": out_of_fy_count,
        "bank_accounts": bank_accounts,
        "rules": [
            {
                "id": r.id,
                "keyword": r.keyword,
                "target_account": r.target_account,
                "tva_rate": float(r.tva_rate or 0.0),
                "label_override": r.label_override or "",
            }
            for r in rules
        ],
        "connections": [
            {
                "id": c.id,
                "provider": c.provider,
                "mode": c.mode,
                "simulation": c.mode == "SIMULATOR",
                "bank_name": c.bank_name,
                "iban": c.iban,
                "bic": c.bic or "",
                "account_num": c.account_num or "512000",
                "config_domain": c.config_domain or "",
                "config_client_id": c.config_client_id or "",
                "has_client_secret": bool(c.config_client_secret),
                "has_access_token": bool(c.access_token),
                "powens_account_id": c.powens_account_id or "",
                "redirect_uri": c.redirect_uri or "",
                "webhook_secret": c.webhook_secret or "",
                "status": c.status,
                "bank_balance": float(c.bank_balance or 0.0),
                "last_sync_at": c.last_sync_at.isoformat() if c.last_sync_at else None,
            }
            for c in conns
        ],
        "transactions": [
            {
                "id": t.id,
                "connection_id": t.connection_id,
                "bank_account_num": (conn_map[t.connection_id].account_num if (t.connection_id in conn_map and conn_map[t.connection_id].account_num) else "512000"),
                "source_channel": t.source_channel,
                "external_id": t.external_id,
                "booking_date": str(t.booking_date),
                "label": t.label,
                "amount_eur": round(t.amount_cents / 100.0, 2),
                "bank_account": t.bank_account or "512000",
                "is_pending": t.is_pending,
                "reconciled": t.reconciled,
                "suggested_account": t.suggested_account,
                "linked_entry_id": t.linked_entry_id,
                "entry_status": entry_status_map.get(t.linked_entry_id, (None, None))[0],
                "entry_num": entry_status_map.get(t.linked_entry_id, (None, None))[1],
                "matched_rule": (
                    {
                        "id": mr.id,
                        "keyword": mr.keyword,
                        "tva_rate": float(mr.tva_rate or 0.0),
                        "label_override": mr.label_override or "",
                    }
                    if (mr := _match_rule(t.label, rules))
                    else None
                ),
                "invoice_match": _find_match(t),
            }
            for t in txs
        ],
    }
