"""
Imports & Actions de Masse Cabinet (MyUnisoft / Fulll / ACD / Pennylane) :
- Analyse & Import FEC 18 colonnes (TAB, | ou ; — UTF-8 / ISO-8859-15)
- Reprise complète d'un nouveau dossier depuis un fichier FEC (création Société + Exercice + PCG + Journaux + Tiers + Écritures)
- Attachement automatique de pièces justificatives GED (fichiers multiples ou archive .zip)
  sous condition stricte : nom du document (sans extension) == numéro de pièce (PieceRef) sur le FEC
- Import OD de Paie (Silae / DSN simplifié)
- Lettrage Automatique en Masse sur 401/411 (match par auxiliaire & montant exact)
- Réimputation Comptable en Masse sur Écritures Ouvertes
"""
from __future__ import annotations

import io
import json
import math
import mimetypes
import re
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session, lazyload, selectinload

from ..auth.dossiers import refuse_hidden_siren
from ..database import DATA_DIR, take_write_lock
from ..millesimes import get_millesime
from ..models import (
    Account,
    Company,
    EntryLine,
    FiscalYear,
    FixedAsset,
    GedDocument,
    Journal,
    JournalEntry,
    LeasingContract,
    Loan,
    ThirdParty,
)
from ..pcg_data import DEFAULT_JOURNALS, PCG_2025_ACCOUNTS
from ..schemas import JournalEntryCreate
from .accounting import PCG_2025_START, create_journal_entry, release_lettrage, validate_entry
from .crm_billing import lookup_siren_insee
from .paf import append_audit_block
from .storage import get_dossier_ged_dir

GED_DIR = DATA_DIR / "ged"
GED_DIR.mkdir(parents=True, exist_ok=True)


def decode_fec_bytes(raw_bytes: bytes) -> str:
    """Décode un fichier FEC UTF-8 (avec ou sans BOM), ISO-8859-15 ou Windows-1252."""
    for enc in ("utf-8-sig", "utf-8", "cp1252", "iso-8859-15"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="ignore")


def extract_siren_from_fec_filename(filename: Optional[str]) -> str:
    """Extrait le SIREN 9 chiffres d'un nom de fichier normé DGFiP (ex: 552100554FEC20251231.txt)."""
    if not filename:
        return ""
    base = Path(filename).name
    m = re.match(r"^(\d{9})[_\-\s]*FEC", base, flags=re.IGNORECASE)
    if m:
        return m.group(1)
    m2 = re.search(r"\b(\d{9})\b", base)
    return m2.group(1) if m2 else ""


def _parse_fec_date(raw: str) -> Optional[date]:
    s = (raw or "").strip()
    if not s:
        return None
    if len(s) == 8 and s.isdigit():
        try:
            return date(int(s[0:4]), int(s[4:6]), int(s[6:8]))
        except ValueError:
            return None
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            return date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
        except ValueError:
            return None
    if len(s) == 10 and s[2] == "/" and s[5] == "/":
        try:
            return date(int(s[6:10]), int(s[3:5]), int(s[0:2]))
        except ValueError:
            return None
    return None


def _parse_fec_amount(raw: str) -> float:
    s = (raw or "").strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
    if not s:
        return 0.0
    try:
        value = round(float(s), 2)
    except ValueError:
        return 0.0
    return value if math.isfinite(value) else 0.0


def _normalize_piece_key(raw: str) -> str:
    """Clé canonique pour comparer un PieceRef du FEC au nom d'un document (sans extension)."""
    return re.sub(r"\s+", " ", (raw or "").strip()).lower()


def _infer_account_meta(account_num: str) -> Tuple[int, str]:
    digits = "".join(ch for ch in account_num if ch.isdigit())
    cls = int(digits[0]) if digits and digits[0].isdigit() else 4
    cat_map = {
        1: "CAPITAUX",
        2: "IMMOBILISATIONS",
        3: "STOCKS",
        4: "TIERS",
        5: "TRESORERIE",
        6: "CHARGES",
        7: "PRODUITS",
    }
    return cls, cat_map.get(cls, "AUTRE")


def _infer_journal_type(jcode: str, jlib: str = "") -> str:
    up = f"{jcode} {jlib}".upper()
    if jcode.upper() in ("AN", "RAN") or "NOUVEAU" in up:
        return "AN"
    if jcode.upper().startswith(("AC", "HA", "ACH")) or "ACHAT" in up:
        return "ACHAT"
    if jcode.upper().startswith(("VE", "VT", "VTE")) or "VENTE" in up:
        return "VENTE"
    if jcode.upper().startswith(("BQ", "BN", "CA", "TR")) or "BANQ" in up or "CAISSE" in up:
        return "BANQUE"
    return "OD"


DEFAULT_SUPPLIER_ROOTS = ("09", "08", "F", "FRN", "FOU")
DEFAULT_CLIENT_ROOTS = ("01", "C", "CLI", "CLT")
SUPPLIER_PCG_PREFIXES = ("401", "404", "409")
CLIENT_PCG_PREFIXES = ("411", "416", "419")
ALL_THIRD_PARTY_PCG_PREFIXES = SUPPLIER_PCG_PREFIXES + CLIENT_PCG_PREFIXES

COLLECTIVE_ROOT_MAP: Dict[str, Tuple[str, str]] = {
    "401": ("401000", "Fournisseurs"),
    "404": ("404000", "Fournisseurs d'immobilisations"),
    "409": ("409100", "Fournisseurs - Avances et acomptes versés"),
    "411": ("411000", "Clients"),
    "416": ("416000", "Clients douteux ou litigieux"),
    "419": ("419100", "Clients - Avances et acomptes reçus"),
}

_GENERIC_SUBCOLLECTIVES = {
    "4011", "40110", "401100", "4017", "40170", "401700",
    "4041", "40410", "404100", "4047", "40470", "404700",
    "4091", "40910", "409100", "4096", "40960", "409600", "4097", "409700", "4098", "409800",
    "4111", "41110", "411100", "4117", "41170", "411700",
    "4161", "4162", "416000",
    "4191", "41910", "419100", "4196", "419600", "4197", "419700", "4198", "419800",
}

_GENERIC_COLLECTIVE_KEYWORDS = (
    "fournisseur", "client", "collectif", "retenue", "avance", "acompte",
    "divers", "emballage", "rabais", "groupe", "facture", "avoir", "douteux", "litigieux",
)


def _parse_roots_csv(raw: Optional[str], defaults: Tuple[str, ...]) -> List[str]:
    text = raw if raw is not None and raw.strip() else ",".join(defaults)
    cleaned: List[str] = []
    seen = set()
    for part in re.split(r"[,;\s]+", text):
        token = part.strip().upper()
        if not token or token in seen:
            continue
        seen.add(token)
        cleaned.append(token)
    cleaned.sort(key=lambda r: (-len(r), r))
    return cleaned


def _is_collective_general_account(acc_num: str, acc_lib: str = "") -> bool:
    """Distinguishes pure collective PCG accounts (401000, 411000, 409100…) from individual tier subaccounts (401OVH, 40100012…)."""
    if not acc_num.startswith(ALL_THIRD_PARTY_PCG_PREFIXES):
        return False
    suffix = acc_num[3:]
    if not suffix or all(ch == "0" for ch in suffix):
        return True
    if acc_num in _GENERIC_SUBCOLLECTIVES:
        low = (acc_lib or "").strip().lower()
        if not low or any(kw in low for kw in _GENERIC_COLLECTIVE_KEYWORDS):
            return True
    return False


def _match_external_root(code: str, roots: List[str], allow_pcg_digits: bool = True) -> Optional[str]:
    """Matches an external third-party root prefix (sorted longest-first). Never matches PCG class 1-8 on CompteNum."""
    up = (code or "").strip().upper()
    if not up:
        return None
    if not allow_pcg_digits and up[0] in "12345678":
        return None
    for r in roots:
        if up == r or (up.startswith(r) and len(up) > len(r)):
            return r
    return None


def _strip_external_prefix(
    raw_code: str,
    ptype: str,
    sup_roots: List[str],
    cli_roots: List[str],
) -> Tuple[str, Optional[str]]:
    """Strips an external root (or 401/411… PCG root) from an auxiliary/subaccount code, keeping a non-empty stem."""
    s = (raw_code or "").strip()
    if not s:
        return "", None
    up = s.upper()
    roots = sup_roots if ptype == "FOURNISSEUR" else cli_roots
    matched = _match_external_root(s, roots, allow_pcg_digits=True)
    if matched and len(s) > len(matched):
        rest = re.sub(r"^[\-_\s\.]+", "", s[len(matched):]).strip()
        if rest:
            return rest, matched
    pcg_prefixes = SUPPLIER_PCG_PREFIXES if ptype == "FOURNISSEUR" else CLIENT_PCG_PREFIXES
    for px in pcg_prefixes:
        if up.startswith(px) and len(s) > len(px):
            rest = re.sub(r"^[\-_\s\.]+", "", s[len(px):]).strip()
            # Évite de réduire 40100012 à 00012 trop agressivement tout en nettoyant les zéros de bourrage si suivi de texte/chiffres utiles
            if rest:
                return rest, px
    return s, matched


def _detect_software_hint(
    sup_prefixes: List[str],
    cli_prefixes: List[str],
    subaccounts_without_aux: int,
    non_pcg_roots: int,
    total_tiers: int,
) -> str:
    all_px = set(sup_prefixes) | set(cli_prefixes)
    if non_pcg_roots > 0:
        return "Racines externes hors-PCG dans CompteNum (09/08/01/F/C)"
    if subaccounts_without_aux > 0 and not all_px:
        return "Sous-comptes tiers sans CompAuxNum (type EBP / Ciel)"
    if "09" in sup_prefixes and "01" in cli_prefixes:
        return "Racines 09 / 01 (type ACD)"
    if "08" in sup_prefixes and any(p.startswith("0") for p in cli_prefixes):
        return "Racines 08 / 01 (type Quadratus)"
    if any(p in ("F", "FRN", "FOU") for p in sup_prefixes) or any(p in ("C", "CLI", "CLT") for p in cli_prefixes):
        return "Préfixes F / C / FRN / CLI (type Sage / Cegid)"
    if subaccounts_without_aux > 0:
        return "Mixte Collectif + Sous-comptes sans CompAuxNum"
    if total_tiers > 0:
        return "Collectif PCG standard (401 / 411)"
    return "Aucun compte de tiers détecté"


def parse_fec_content(
    raw_text: str,
    filename: str = "",
    third_party_mode: str = "COLLECTIVE_ONLY",
    supplier_roots: Optional[str] = None,
    client_roots: Optional[str] = None,
    target_supplier_prefix: str = "",
    target_client_prefix: str = "",
    remap_79: Optional[bool] = None,
) -> dict:
    """Parse un FEC (18 colonnes DGFiP, séparateur TAB/|/;) avec détection & normalisation multi-logiciels des racines Tiers."""
    lines = [l for l in raw_text.splitlines() if l.strip()]
    if len(lines) < 2:
        raise HTTPException(status_code=400, detail="Fichier FEC vide ou invalide (moins de 2 lignes).")

    mode = (third_party_mode or "COLLECTIVE_ONLY").strip().upper()
    if mode not in ("AUTO_NORMALIZE", "COLLECTIVE_ONLY", "KEEP_RAW"):
        mode = "COLLECTIVE_ONLY"

    sup_roots = _parse_roots_csv(supplier_roots, DEFAULT_SUPPLIER_ROOTS)
    cli_roots = _parse_roots_csv(client_roots, DEFAULT_CLIENT_ROOTS)
    tgt_sup_px = (target_supplier_prefix or "").strip().upper()[:10]
    tgt_cli_px = (target_client_prefix or "").strip().upper()[:10]

    header_line = lines[0]
    sep_candidates = [("\t", header_line.count("\t")), ("|", header_line.count("|")), (";", header_line.count(";"))]
    sep_candidates.sort(key=lambda x: x[1], reverse=True)
    sep = sep_candidates[0][0] if sep_candidates[0][1] > 0 else "\t"

    headers_raw = [h.strip() for h in header_line.split(sep)]
    col = {h.lower(): idx for idx, h in enumerate(headers_raw)}

    if len(headers_raw) < 10 or "journalcode" not in col or "comptenum" not in col:
        raise HTTPException(
            status_code=400,
            detail="En-têtes FEC non conformes aux colonnes DGFiP (JournalCode, CompteNum, EcritureNum, EcritureDate requis).",
        )

    def _get(parts: List[str], name: str, default: str = "") -> str:
        idx = col.get(name.lower())
        if idx is None or idx >= len(parts):
            return default
        return parts[idx].strip()

    grouped: Dict[Tuple[str, str], List[dict]] = defaultdict(list)
    journals_seen: Dict[str, str] = {}
    accounts_seen: Dict[str, str] = {}
    auxiliaries_seen: Dict[Tuple[str, str], str] = {}
    dates_seen: List[date] = []
    piece_refs_set = set()
    total_debit = 0.0
    total_credit = 0.0

    # Tracking analyse & anti-collision des racines Tiers
    sup_prefixes_detected = set()
    cli_prefixes_detected = set()
    subaccounts_without_aux_keys = set()
    non_pcg_root_accounts = set()
    unclassified_non_pcg_accounts = set()
    remapped_lines_count = 0
    mapping_samples_seen = set()
    mapping_samples: List[dict] = []

    raw_to_norm_code: Dict[Tuple[str, str], str] = {}
    used_norm_codes: Dict[str, Dict[str, str]] = {"FOURNISSEUR": {}, "CLIENT": {}}

    def _allocate_non_colliding_code(ptype: str, raw_key: str, candidate: str) -> str:
        lookup_key = (ptype, raw_key.lower())
        if lookup_key in raw_to_norm_code:
            return raw_to_norm_code[lookup_key]
        base = (candidate or raw_key)[:26]
        taken = used_norm_codes[ptype]
        final_code = base[:30]
        if final_code.lower() in taken and taken[final_code.lower()] != raw_key.lower():
            idx = 2
            while f"{base}_{idx}".lower() in taken:
                idx += 1
            final_code = f"{base}_{idx}"[:30]
        raw_to_norm_code[lookup_key] = final_code
        taken[final_code.lower()] = raw_key.lower()
        return final_code

    # Les comptes 79 ne sont supprimés que pour les exercices ouverts à partir du 1er janvier 2025
    bad_rows: List[str] = []
    remapped_79 = 0
    if remap_79 is None:
        dates = [d for d in (_parse_fec_date(_get(l.split(sep), "EcritureDate")) for l in lines[1:]) if d]
        remap_79 = bool(dates) and min(dates) >= PCG_2025_START

    asset_lines_count = 0
    loan_accounts_164 = set()
    leasing_accounts_612 = set()

    for row_idx, row_str in enumerate(lines[1:], start=2):
        parts = row_str.split(sep)
        if len(parts) < 8:
            continue
        jcode = (_get(parts, "JournalCode") or "OD")[:10]
        jlib = _get(parts, "JournalLib") or f"Journal {jcode}"
        enum = _get(parts, "EcritureNum") or f"FEC-{row_idx}"
        edate = _parse_fec_date(_get(parts, "EcritureDate"))
        if edate is None:
            bad_rows.append(f"ligne {row_idx} (date « {_get(parts, 'EcritureDate')} »)")
            continue
        pdate = _parse_fec_date(_get(parts, "PieceDate")) or edate
        piece_ref = _get(parts, "PieceRef") or enum
        raw_acc_num = _get(parts, "CompteNum")
        if not raw_acc_num:
            continue
        raw_acc_lib = _get(parts, "CompteLib") or f"Compte {raw_acc_num}"
        raw_comp_aux_num = _get(parts, "CompAuxNum")
        raw_comp_aux_lib = _get(parts, "CompAuxLib")
        elib = _get(parts, "EcritureLib") or f"Écriture {enum}"
        elet = _get(parts, "EcritureLet")
        dlet = _parse_fec_date(_get(parts, "DateLet"))

        if "debit" in col and "credit" in col:
            debit = _parse_fec_amount(_get(parts, "Debit"))
            credit = _parse_fec_amount(_get(parts, "Credit"))
        elif "montant" in col and "sens" in col:
            mnt = abs(_parse_fec_amount(_get(parts, "Montant")))
            sens = _get(parts, "Sens").upper()
            debit = mnt if sens in ("D", "DEBIT", "+") else 0.0
            credit = mnt if sens in ("C", "CREDIT", "-") else 0.0
        else:
            debit, credit = 0.0, 0.0

        # Reclassement automatique ANC 2022-06 (suppression comptes 79x)
        acc_num = raw_acc_num
        if remap_79 and raw_acc_num.startswith("79"):
            acc_num = "708000"
            remapped_79 += 1
        acc_lib = raw_acc_lib
        comp_aux_num = raw_comp_aux_num
        comp_aux_lib = raw_comp_aux_lib

        detected_ptype: Optional[str] = None
        detected_pcg_prefix: Optional[str] = None
        detected_tier_label = ""

        if acc_num.startswith(ALL_THIRD_PARTY_PCG_PREFIXES):
            detected_pcg_prefix = acc_num[:3]
            detected_ptype = "FOURNISSEUR" if detected_pcg_prefix in SUPPLIER_PCG_PREFIXES else "CLIENT"

            if raw_comp_aux_num:
                # Cas A : Collectif PCG + CompAuxNum renseigné
                roots_for_type = sup_roots if detected_ptype == "FOURNISSEUR" else cli_roots
                matched_px = _match_external_root(raw_comp_aux_num, roots_for_type, allow_pcg_digits=True)
                if matched_px:
                    if detected_ptype == "FOURNISSEUR":
                        sup_prefixes_detected.add(matched_px)
                    else:
                        cli_prefixes_detected.add(matched_px)

                detected_tier_label = raw_comp_aux_lib or raw_comp_aux_num
                if mode == "AUTO_NORMALIZE":
                    stripped, _ = _strip_external_prefix(raw_comp_aux_num, detected_ptype, sup_roots, cli_roots)
                    tgt_px = tgt_sup_px if detected_ptype == "FOURNISSEUR" else tgt_cli_px
                    candidate = f"{tgt_px}{stripped}" if tgt_px else stripped
                    comp_aux_num = _allocate_non_colliding_code(detected_ptype, raw_comp_aux_num, candidate)
                    if not _is_collective_general_account(acc_num, acc_lib):
                        coll_num, coll_lib = COLLECTIVE_ROOT_MAP[detected_pcg_prefix]
                        acc_num, acc_lib = coll_num, coll_lib
                    if comp_aux_num != raw_comp_aux_num or acc_num != raw_acc_num:
                        remapped_lines_count += 1
                else:
                    comp_aux_num = raw_comp_aux_num
            else:
                # Cas B : Sans CompAuxNum — distinguer collectif générique vs sous-compte individuel (EBP/Ciel)
                if not _is_collective_general_account(acc_num, acc_lib):
                    subaccounts_without_aux_keys.add(raw_acc_num)
                    detected_tier_label = raw_acc_lib or raw_acc_num
                    if mode == "COLLECTIVE_ONLY":
                        coll_num, coll_lib = COLLECTIVE_ROOT_MAP[detected_pcg_prefix]
                        acc_num, acc_lib = coll_num, coll_lib
                        comp_aux_num = raw_acc_num
                        comp_aux_lib = raw_acc_lib
                        remapped_lines_count += 1
                    elif mode == "AUTO_NORMALIZE":
                        coll_num, coll_lib = COLLECTIVE_ROOT_MAP[detected_pcg_prefix]
                        stripped, _ = _strip_external_prefix(raw_acc_num, detected_ptype, sup_roots, cli_roots)
                        tgt_px = tgt_sup_px if detected_ptype == "FOURNISSEUR" else tgt_cli_px
                        candidate = f"{tgt_px}{stripped}" if tgt_px else stripped
                        comp_aux_num = _allocate_non_colliding_code(detected_ptype, raw_acc_num, candidate)
                        comp_aux_lib = raw_acc_lib
                        acc_num, acc_lib = coll_num, coll_lib
                        remapped_lines_count += 1
                    else:
                        # KEEP_RAW : garde CompteNum mais enregistre quand même la fiche ThirdParty
                        comp_aux_num = ""
                        comp_aux_lib = raw_acc_lib
        else:
            # Cas C & D : Compte hors 401/404/409/411/416/419 — vérifier si racine externe non-PCG
            sup_match = _match_external_root(raw_acc_num, sup_roots, allow_pcg_digits=False)
            cli_match = _match_external_root(raw_acc_num, cli_roots, allow_pcg_digits=False) if not sup_match else None
            if sup_match or cli_match:
                non_pcg_root_accounts.add(raw_acc_num)
                if sup_match:
                    detected_ptype = "FOURNISSEUR"
                    detected_pcg_prefix = "401"
                    sup_prefixes_detected.add(sup_match)
                else:
                    detected_ptype = "CLIENT"
                    detected_pcg_prefix = "411"
                    cli_prefixes_detected.add(cli_match or "")

                src_aux_or_acc = raw_comp_aux_num or raw_acc_num
                detected_tier_label = raw_comp_aux_lib or raw_acc_lib or src_aux_or_acc

                if mode == "COLLECTIVE_ONLY":
                    coll_num, coll_lib = COLLECTIVE_ROOT_MAP[detected_pcg_prefix]
                    acc_num, acc_lib = coll_num, coll_lib
                    comp_aux_num = src_aux_or_acc
                    comp_aux_lib = raw_comp_aux_lib or raw_acc_lib
                    remapped_lines_count += 1
                elif mode == "AUTO_NORMALIZE":
                    coll_num, coll_lib = COLLECTIVE_ROOT_MAP[detected_pcg_prefix]
                    stripped, _ = _strip_external_prefix(src_aux_or_acc, detected_ptype, sup_roots, cli_roots)
                    tgt_px = tgt_sup_px if detected_ptype == "FOURNISSEUR" else tgt_cli_px
                    candidate = f"{tgt_px}{stripped}" if tgt_px else stripped
                    comp_aux_num = _allocate_non_colliding_code(detected_ptype, src_aux_or_acc, candidate)
                    comp_aux_lib = raw_comp_aux_lib or raw_acc_lib
                    acc_num, acc_lib = coll_num, coll_lib
                    remapped_lines_count += 1
            elif raw_acc_num and raw_acc_num[0] not in "12345678":
                unclassified_non_pcg_accounts.add(raw_acc_num)

        journals_seen.setdefault(jcode, jlib)
        accounts_seen.setdefault(acc_num, acc_lib)

        if acc_num.startswith(("20", "21", "23")) and not acc_num.startswith("28") and debit > 0:
            asset_lines_count += 1
        elif acc_num.startswith("164"):
            loan_accounts_164.add(acc_num)
        elif acc_num.startswith("612"):
            leasing_accounts_612.add(acc_num)

        if detected_ptype and detected_pcg_prefix:
            aux_key_code = comp_aux_num or (raw_acc_num if not _is_collective_general_account(raw_acc_num, raw_acc_lib) else "")
            if aux_key_code:
                auxiliaries_seen.setdefault((detected_pcg_prefix, aux_key_code), detected_tier_label or aux_key_code)
                sample_key = (raw_acc_num, raw_comp_aux_num, acc_num, comp_aux_num, detected_ptype)
                if sample_key not in mapping_samples_seen and len(mapping_samples) < 25:
                    mapping_samples_seen.add(sample_key)
                    mapping_samples.append(
                        {
                            "from_account": raw_acc_num,
                            "from_aux": raw_comp_aux_num,
                            "to_account": acc_num,
                            "to_aux": comp_aux_num or aux_key_code,
                            "party_type": detected_ptype,
                            "label": detected_tier_label or aux_key_code,
                        }
                    )

        dates_seen.append(edate)
        if piece_ref:
            piece_refs_set.add(piece_ref)
        total_debit = round(total_debit + debit, 2)
        total_credit = round(total_credit + credit, 2)

        grouped[(jcode, enum)].append(
            {
                "journal_code": jcode,
                "journal_label": jlib,
                "ecriture_num": enum,
                "ecriture_date": edate,
                "piece_date": pdate,
                "piece_ref": piece_ref,
                "account_num": acc_num,
                "account_label": acc_lib,
                "comp_aux_num": comp_aux_num,
                "comp_aux_lib": comp_aux_lib,
                "line_label": elib,
                "debit": debit,
                "credit": credit,
                "ecriture_let": elet,
                "date_let": dlet,
                "valid_date": _parse_fec_date(_get(parts, "ValidDate")),
            }
        )

    if bad_rows:
        more = f" et {len(bad_rows) - 5} autres" if len(bad_rows) > 5 else ""
        raise HTTPException(status_code=400, detail=f"FEC refusé, dates illisibles : {', '.join(bad_rows[:5])}{more}. Rien n'a été importé.")
    if not grouped:
        raise HTTPException(status_code=400, detail="Aucune écriture comptable exploitable trouvée dans ce fichier FEC.")

    suppliers_detected_count = sum(1 for (px, _k) in auxiliaries_seen if px in SUPPLIER_PCG_PREFIXES)
    clients_detected_count = sum(1 for (px, _k) in auxiliaries_seen if px in CLIENT_PCG_PREFIXES)
    sup_px_sorted = sorted(sup_prefixes_detected)
    cli_px_sorted = sorted(cli_prefixes_detected)

    third_party_analysis = {
        "mode_applied": mode,
        "detected_software_hint": _detect_software_hint(
            sup_px_sorted,
            cli_px_sorted,
            len(subaccounts_without_aux_keys),
            len(non_pcg_root_accounts),
            suppliers_detected_count + clients_detected_count,
        ),
        "supplier_roots_used": sup_roots,
        "client_roots_used": cli_roots,
        "supplier_aux_prefixes_detected": sup_px_sorted,
        "client_aux_prefixes_detected": cli_px_sorted,
        "subaccounts_without_aux_count": len(subaccounts_without_aux_keys),
        "non_pcg_root_accounts_count": len(non_pcg_root_accounts),
        "remapped_lines_count": remapped_lines_count,
        "accounts_79_remapped_count": remapped_79,
        "suppliers_detected_count": suppliers_detected_count,
        "clients_detected_count": clients_detected_count,
        "unclassified_non_pcg_accounts": sorted(unclassified_non_pcg_accounts)[:25],
        "mapping_samples": mapping_samples,
    }

    post_import_hints = {
        "asset_lines_count": asset_lines_count,
        "loan_accounts_164": sorted(loan_accounts_164),
        "leasing_accounts_612": sorted(leasing_accounts_612),
    }

    min_date = min(dates_seen)
    max_date = max(dates_seen)
    detected_millesime = max_date.year
    detected_siren = extract_siren_from_fec_filename(filename)

    return {
        "separator": sep,
        "columns_count": len(headers_raw),
        "detected_siren": detected_siren,
        "start_date": min_date,
        "end_date": max_date,
        "millesime": detected_millesime,
        "entries_count": len(grouped),
        "lines_count": sum(len(v) for v in grouped.values()),
        "total_debit": total_debit,
        "total_credit": total_credit,
        "is_balanced": abs(total_debit - total_credit) < 0.05,
        "journals": journals_seen,
        "accounts": accounts_seen,
        "auxiliaries": auxiliaries_seen,
        "piece_refs": sorted(piece_refs_set),
        "grouped_entries": grouped,
        "third_party_analysis": third_party_analysis,
        "post_import_hints": post_import_hints,
    }


def preview_fec_bytes(
    raw_bytes: bytes,
    filename: str = "",
    third_party_mode: str = "COLLECTIVE_ONLY",
    supplier_roots: Optional[str] = None,
    client_roots: Optional[str] = None,
    target_supplier_prefix: str = "",
    target_client_prefix: str = "",
) -> dict:
    """Prévisualise un fichier FEC avant import/reprise, analyse les racines Tiers et enrichit via INSEE."""
    text = decode_fec_bytes(raw_bytes)
    parsed = parse_fec_content(
        text,
        filename=filename,
        third_party_mode=third_party_mode,
        supplier_roots=supplier_roots,
        client_roots=client_roots,
        target_supplier_prefix=target_supplier_prefix,
        target_client_prefix=target_client_prefix,
    )
    insee_info = lookup_siren_insee(parsed["detected_siren"]) if len(parsed["detected_siren"]) == 9 else None
    return {
        "filename": filename,
        "separator": "TAB" if parsed["separator"] == "\t" else parsed["separator"],
        "columns_count": parsed["columns_count"],
        "detected_siren": parsed["detected_siren"],
        "insee": insee_info,
        "start_date": str(parsed["start_date"]),
        "end_date": str(parsed["end_date"]),
        "millesime": parsed["millesime"],
        "entries_count": parsed["entries_count"],
        "lines_count": parsed["lines_count"],
        "total_debit": parsed["total_debit"],
        "total_credit": parsed["total_credit"],
        "is_balanced": parsed["is_balanced"],
        "journals_count": len(parsed["journals"]),
        "journals": [{"code": k, "label": v} for k, v in sorted(parsed["journals"].items())],
        "accounts_count": len(parsed["accounts"]),
        "auxiliaries_count": len(parsed["auxiliaries"]),
        "piece_refs_count": len(parsed["piece_refs"]),
        "piece_refs": parsed["piece_refs"][:500],
        "third_party_analysis": parsed["third_party_analysis"],
        "post_import_hints": parsed["post_import_hints"],
    }


def _expand_uploaded_documents(documents: Optional[List[Tuple[str, bytes, str]]]) -> List[Tuple[str, bytes, str]]:
    """Décompresse les éventuelles archives .zip et renvoie une liste plate de (filename, bytes, mime_type)."""
    expanded: List[Tuple[str, bytes, str]] = []
    for fname, content, ctype in (documents or []):
        if not fname or not content:
            continue
        if fname.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        inner_name = Path(info.filename).name
                        if not inner_name or inner_name.startswith(".") or "__MACOSX" in info.filename:
                            continue
                        inner_bytes = zf.read(info)
                        guessed_mime = mimetypes.guess_type(inner_name)[0] or "application/octet-stream"
                        expanded.append((inner_name, inner_bytes, guessed_mime))
            except Exception:
                continue
        else:
            clean_name = Path(fname).name
            if clean_name.startswith("."):
                continue
            mime = ctype or mimetypes.guess_type(clean_name)[0] or "application/octet-stream"
            expanded.append((clean_name, content, mime))
    return expanded


def _ensure_fec_master_data(db: Session, company_id: int, parsed: dict) -> dict:
    """Crée automatiquement les journaux, comptes PCG et tiers auxiliaires présents dans le FEC s'ils manquent."""
    existing_journals = {j.code.upper() for j in db.query(Journal).filter(Journal.company_id == company_id).all()}
    journals_created = 0
    for jcode, jlib in parsed["journals"].items():
        if jcode.upper() not in existing_journals:
            db.add(
                Journal(
                    company_id=company_id,
                    code=jcode[:10],
                    label=jlib[:120],
                    journal_type=_infer_journal_type(jcode, jlib),
                )
            )
            existing_journals.add(jcode.upper())
            journals_created += 1

    existing_accounts = {a.number for a in db.query(Account).filter(Account.company_id == company_id).all()}
    accounts_created = 0
    for acc_num, acc_lib in parsed["accounts"].items():
        if acc_num not in existing_accounts:
            cls, cat = _infer_account_meta(acc_num)
            db.add(
                Account(
                    company_id=company_id,
                    number=acc_num[:20],
                    label=acc_lib[:250],
                    account_class=cls,
                    category=cat,
                    is_auxiliary=acc_num.startswith(ALL_THIRD_PARTY_PCG_PREFIXES) and not _is_collective_general_account(acc_num, acc_lib),
                    pcg_2025_status="ACTIVE",
                )
            )
            existing_accounts.add(acc_num)
            accounts_created += 1

    existing_parties = {
        (tp.party_type, tp.code_aux.strip().lower())
        for tp in db.query(ThirdParty).filter(ThirdParty.company_id == company_id).all()
    }
    parties_created = 0
    for (prefix, aux_num), aux_lib in parsed["auxiliaries"].items():
        ptype = "FOURNISSEUR" if prefix in SUPPLIER_PCG_PREFIXES else "CLIENT"
        code_aux_clean = (aux_num or "")[:30]
        display_name = (aux_lib or aux_num)[:200]
        if code_aux_clean and (ptype, code_aux_clean.strip().lower()) not in existing_parties:
            db.add(
                ThirdParty(
                    company_id=company_id,
                    party_type=ptype,
                    code_aux=code_aux_clean,
                    name=display_name,
                    siren="",
                    tva_intracom="",
                    email="",
                    payment_terms_days=30,
                )
            )
            existing_parties.add((ptype, code_aux_clean.strip().lower()))
            parties_created += 1

    db.flush()
    return {
        "journals_created": journals_created,
        "accounts_created": accounts_created,
        "third_parties_created": parties_created,
    }


def _attach_documents_by_piece_ref(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    piece_ref_to_entries: Dict[str, List[JournalEntry]],
    documents: Optional[List[Tuple[str, bytes, str]]],
) -> dict:
    """
    Rattache automatiquement les documents dont le nom (sans extension ou nom complet)
    correspond exactement au numéro de pièce (PieceRef) d'une écriture du FEC.
    """
    flat_docs = _expand_uploaded_documents(documents)
    if not flat_docs:
        return {
            "documents_provided": 0,
            "attached_documents_count": 0,
            "attached_details": [],
            "unmatched_documents": [],
        }

    comp_ged_dir = get_dossier_ged_dir(company_id)

    attached_details: List[dict] = []
    unmatched_documents: List[str] = []

    for fname, content, mime in flat_docs:
        stem_key = _normalize_piece_key(Path(fname).stem)
        full_key = _normalize_piece_key(fname)

        matched_entries = piece_ref_to_entries.get(stem_key) or piece_ref_to_entries.get(full_key)
        if not matched_entries:
            unmatched_documents.append(fname)
            continue

        primary_entry = matched_entries[0]
        safe_name = re.sub(r"[^A-Za-z0-9._\-]", "_", fname)[:180] or "piece.pdf"
        dest_path = comp_ged_dir / f"{uuid.uuid4().hex[:10]}_{safe_name}"
        dest_path.write_bytes(content)

        jcode_up = (primary_entry.journal_code or "").upper()
        category = "BANQUE" if jcode_up.startswith(("BQ", "BN")) else "FACTURE"

        ged_doc = GedDocument(
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            folder="ANNUEL",
            category=category,
            filename=fname,
            mime_type=mime,
            file_path=str(dest_path.resolve()),
            ocr_summary=json.dumps(
                {
                    "source": "IMPORT_FEC_PIECE_REF_MATCH",
                    "piece_ref": primary_entry.piece_ref,
                    "ecriture_num": primary_entry.ecriture_num,
                    "matched_entries_ids": [e.id for e in matched_entries],
                },
                ensure_ascii=False,
            ),
            linked_entry_id=primary_entry.id,
            status="COMPTABILISE",
        )
        db.add(ged_doc)
        db.flush()

        attached_details.append(
            {
                "document_id": ged_doc.id,
                "filename": fname,
                "piece_ref": primary_entry.piece_ref,
                "entry_id": primary_entry.id,
                "ecriture_num": primary_entry.ecriture_num,
                "journal_code": primary_entry.journal_code,
            }
        )

    db.commit()
    return {
        "documents_provided": len(flat_docs),
        "attached_documents_count": len(attached_details),
        "attached_details": attached_details,
        "unmatched_documents": unmatched_documents,
    }


def _entry_signature(journal_code: str, day: date, piece_ref: str, lines: List[Tuple[str, float, float]]) -> tuple:
    """
    Contenu d'une écriture : (compte, débit, crédit) par ligne. Le compte est réduit à sa racine, car la reprise peut
    normaliser les comptes de tiers, et les 79 étaient toujours reclassés en 75 par les versions précédentes.
    """
    def root(account: str) -> str:
        return "75" if account[:2] in ("75", "79") else account[:3]

    detail = sorted((root(a), round(d or 0.0, 2), round(c or 0.0, 2)) for a, d, c in lines)
    return ((journal_code or "OD").upper(), day, _normalize_piece_key(piece_ref), tuple(detail))


def _already_imported(db: Session, company_id: int, fiscal_year_id: int) -> Tuple[set, Counter]:
    """Écritures déjà reprises d'un FEC : par numéro d'origine, ou par contenu pour les reprises antérieures à ce numéro."""
    by_num: set = set()
    by_content: Counter = Counter()
    rows = (
        db.query(JournalEntry)
        .options(selectinload(JournalEntry.lines))
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.source == "IMPORT_FEC",
        )
        .all()
    )
    for e in rows:
        signature = _entry_signature(e.journal_code, e.ecriture_date, e.piece_ref, [(l.account_num, l.debit, l.credit) for l in e.lines])
        if e.origin_num:
            by_num.add((e.origin_num, signature))
        else:
            by_content[signature] += 1
    return by_num, by_content


def import_fec_file(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    raw_text: str,
    documents: Optional[List[Tuple[str, bytes, str]]] = None,
    attach_documents: bool = False,
    fec_filename: str = "",
    third_party_mode: str = "COLLECTIVE_ONLY",
    supplier_roots: Optional[str] = None,
    client_roots: Optional[str] = None,
    target_supplier_prefix: str = "",
    target_client_prefix: str = "",
    keep_validated: bool = False,
) -> dict:
    """Importe un FEC dans un dossier/exercice existant, normalise les racines Tiers, crée comptes/journaux et attache les pièces GED."""
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    parsed = parse_fec_content(
        raw_text,
        filename=fec_filename,
        third_party_mode=third_party_mode,
        supplier_roots=supplier_roots,
        client_roots=client_roots,
        target_supplier_prefix=target_supplier_prefix,
        target_client_prefix=target_client_prefix,
        remap_79=fy.start_date >= PCG_2025_START,
    )
    if parsed["start_date"] < fy.start_date or parsed["end_date"] > fy.end_date:
        # Tout ou rien : un import partiel fausserait la balance
        raise HTTPException(
            status_code=400,
            detail=(
                f"Ce FEC va du {parsed['start_date']:%d/%m/%Y} au {parsed['end_date']:%d/%m/%Y}, "
                f"alors que l'exercice {fy.label} va du {fy.start_date:%d/%m/%Y} au {fy.end_date:%d/%m/%Y}. "
                "Aucune écriture n'a été importée : choisissez l'exercice correspondant."
            ),
        )
    master_stats = _ensure_fec_master_data(db, company_id, parsed)

    known_nums, known_contents = _already_imported(db, company_id, fiscal_year_id)
    imported_entries = 0
    validated_entries = 0
    already_present = 0
    imported_lines = 0
    skipped_details: List[dict] = []
    piece_ref_to_entries: Dict[str, List[JournalEntry]] = defaultdict(list)

    for (jcode, enum), rows in parsed["grouped_entries"].items():
        first = rows[0]
        e_date = first["ecriture_date"]
        p_date = first["piece_date"]
        piece_ref = first["piece_ref"]
        e_label = first["line_label"] or f"Import FEC {enum}"

        signature = _entry_signature(jcode, e_date, piece_ref, [(r["account_num"], r["debit"], r["credit"]) for r in rows])
        if (enum[:60], signature) in known_nums or known_contents[signature] > 0:
            if (enum[:60], signature) not in known_nums:
                known_contents[signature] -= 1
            already_present += 1
            skipped_details.append({"journal_code": jcode, "ecriture_num": enum, "reason": "Déjà importée : non reprise une seconde fois."})
            continue

        entry_lines = [
            {
                "account_num": r["account_num"],
                "account_label": r["account_label"],
                "comp_aux_num": r["comp_aux_num"],
                "comp_aux_lib": r["comp_aux_lib"],
                "line_label": r["line_label"] or e_label,
                "debit": r["debit"],
                "credit": r["credit"],
            }
            for r in rows
        ]

        try:
            entry = create_journal_entry(
                db,
                company_id,
                JournalEntryCreate(
                    fiscal_year_id=fiscal_year_id,
                    journal_code=jcode or "OD",
                    ecriture_date=e_date,
                    piece_ref=piece_ref,
                    piece_date=p_date,
                    label=f"[FEC] {e_label}",
                    validate_immediately=False,
                    source="IMPORT_FEC",
                    lines=entry_lines,
                ),
            )
            valid_dates = [r["valid_date"] for r in rows if r["valid_date"]]
            entry.origin_num = enum[:60]
            entry.origin_valid_date = max(valid_dates) if valid_dates else None
            # Préserver les codes de lettrage FEC d'origine sur les lignes importées
            for line_obj, src_row in zip(entry.lines, rows):
                if src_row["ecriture_let"]:
                    line_obj.ecriture_let = src_row["ecriture_let"][:15]
                    line_obj.date_let = src_row["date_let"] or e_date
            db.flush()
            if keep_validated and valid_dates:
                validate_entry(db, company_id, entry.id)
                validated_entries += 1

            imported_entries += 1
            imported_lines += len(entry_lines)
            if piece_ref:
                piece_ref_to_entries[_normalize_piece_key(piece_ref)].append(entry)
        except HTTPException as exc:
            skipped_details.append({"journal_code": jcode, "ecriture_num": enum, "reason": exc.detail})

    db.commit()
    if already_present and already_present == len(parsed["grouped_entries"]) and not (attach_documents and documents):
        raise HTTPException(
            status_code=409,
            detail=f"Ce FEC est déjà importé dans {fy.label} : ses {already_present} écritures y sont toutes. Rien n'a été ajouté.",
        )

    # Aussi indexer les écritures déjà présentes sur l'exercice (au cas où un ré-import ou ajout de pièces est effectué)
    if attach_documents and documents:
        existing_entries = (
            db.query(JournalEntry)
            .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
            .all()
        )
        for ex in existing_entries:
            k = _normalize_piece_key(ex.piece_ref or "")
            if k and k not in piece_ref_to_entries:
                piece_ref_to_entries[k].append(ex)
        doc_report = _attach_documents_by_piece_ref(db, company_id, fiscal_year_id, piece_ref_to_entries, documents)
    else:
        doc_report = {
            "documents_provided": len(documents or []),
            "attached_documents_count": 0,
            "attached_details": [],
            "unmatched_documents": [],
        }

    append_audit_block(
        db=db,
        company_id=company_id,
        event_type="IMPORT_FEC",
        reference=fec_filename or f"FEC-FY{fiscal_year_id}",
        payload={
            "imported_entries": imported_entries,
            "imported_lines": imported_lines,
            "attached_documents_count": doc_report["attached_documents_count"],
        },
    )
    db.commit()

    return {
        "imported_entries": imported_entries,
        "imported_lines": imported_lines,
        "validated_entries": validated_entries,
        "already_present": already_present,
        "accounts_79_remapped": parsed["third_party_analysis"]["accounts_79_remapped_count"],
        "skipped_entries": len(skipped_details),
        "skipped_details": skipped_details[:50],
        "millesime": parsed["millesime"],
        "start_date": str(parsed["start_date"]),
        "end_date": str(parsed["end_date"]),
        "total_debit": parsed["total_debit"],
        "total_credit": parsed["total_credit"],
        "third_party_analysis": parsed["third_party_analysis"],
        **master_stats,
        **doc_report,
    }


def _compute_fr_tva(siren: str) -> str:
    clean = "".join(ch for ch in (siren or "") if ch.isdigit())
    if len(clean) == 9:
        key = (12 + 3 * (int(clean) % 97)) % 97
        return f"FR{key:02d}{clean}"
    return ""


def reprise_dossier_from_fec(
    db: Session,
    fec_bytes: bytes,
    fec_filename: str,
    siren: str = "",
    name: str = "",
    legal_form: str = "",
    tax_regime: str = "",
    tax_system: str = "",
    tva_regime: str = "",
    address: str = "",
    postal_code: str = "",
    city: str = "",
    ape_code: str = "",
    director_name: str = "",
    reuse_existing_company: bool = False,
    attach_documents: bool = True,
    documents: Optional[List[Tuple[str, bytes, str]]] = None,
    third_party_mode: str = "COLLECTIVE_ONLY",
    supplier_roots: Optional[str] = None,
    client_roots: Optional[str] = None,
    target_supplier_prefix: str = "",
    target_client_prefix: str = "",
    keep_validated: bool = False,
) -> dict:
    """
    Reprise complète d'un dossier comptable à partir d'un fichier FEC (+ justificatifs GED optionnels par PieceRef) :
    1. Parse le FEC, détecte la période d'exercice, les racines Tiers et le SIREN (si présent dans le nom du fichier)
    2. Enrichit automatiquement les informations manquantes via INSEE (SIREN)
    3. Crée la Société (ou réutilise le dossier si demandé) + l'Exercice correspondant + PCG + Journaux
    4. Importe toutes les écritures du FEC (avec normalisation des racines Clients/Fournisseurs) et rattache les documents
    """
    raw_text = decode_fec_bytes(fec_bytes)
    parsed = parse_fec_content(
        raw_text,
        filename=fec_filename,
        third_party_mode=third_party_mode,
        supplier_roots=supplier_roots,
        client_roots=client_roots,
        target_supplier_prefix=target_supplier_prefix,
        target_client_prefix=target_client_prefix,
    )

    clean_siren = "".join(ch for ch in (siren or parsed["detected_siren"] or "") if ch.isdigit())[:9]
    if len(clean_siren) != 9:
        raise HTTPException(
            status_code=400,
            detail="SIREN introuvable dans le nom du fichier FEC : veuillez saisir un SIREN à 9 chiffres pour créer le dossier.",
        )

    refuse_hidden_siren(db, clean_siren)
    existing = db.query(Company).filter(Company.siren == clean_siren).first()
    company_created = False

    if existing and not reuse_existing_company:
        raise HTTPException(
            status_code=400,
            detail=f"Un dossier existe déjà pour le SIREN {clean_siren} ({existing.name}). Cochez « Reprendre dans le dossier existant » ou importez le FEC depuis ce dossier.",
        )

    if existing:
        company = existing
    else:
        insee = lookup_siren_insee(clean_siren)
        final_name = (name or insee.get("name") or f"Dossier SIREN {clean_siren}").strip()
        final_lf = (legal_form or insee.get("legal_form") or "SAS").strip()
        final_regime = (tax_regime or insee.get("tax_regime") or "REEL_NORMAL").strip()
        final_system = (tax_system or insee.get("tax_system") or "IS").strip()
        final_tva_reg = (tva_regime or insee.get("tva_regime") or "CA3_MENSUEL").strip()
        final_addr = (address or insee.get("address") or "").strip()
        final_cp = (postal_code or insee.get("postal_code") or "").strip()
        final_city = (city or insee.get("city") or "").strip()
        final_ape = (ape_code or insee.get("ape_code") or "6201Z").strip()
        final_dir = (director_name or insee.get("director_name") or "").strip()
        final_siret = str(insee.get("siret") or "")[:14]
        rof_is = (
            "BNC1"
            if final_regime == "BNC"
            else ("RF1" if final_regime == "SCI" and final_system == "IR" else ("IS1" if final_system == "IS" else "BIC1"))
        )

        company = Company(
            name=final_name,
            siren=clean_siren,
            siret=final_siret,
            tva_intracom=_compute_fr_tva(clean_siren),
            ape_code=final_ape,
            legal_form=final_lf,
            tax_regime=final_regime,
            tax_system=final_system,
            tva_regime=final_tva_reg,
            address=final_addr,
            postal_code=final_cp,
            city=final_city,
            rcs_city=final_city,
            director_name=final_dir,
            rof_is=rof_is,
        )
        db.add(company)
        db.flush()
        company_created = True

        # Initialiser le socle PCG 2025 + journaux standards
        for num, lbl, cls, cat, st, ifrs_c, ifrs_l, co2, tva in PCG_2025_ACCOUNTS:
            db.add(
                Account(
                    company_id=company.id,
                    number=num,
                    label=lbl,
                    account_class=cls,
                    category=cat,
                    pcg_2025_status=st,
                    ifrs_code=ifrs_c,
                    ifrs_label=ifrs_l,
                    co2_factor_kg_per_eur=co2,
                    tva_default_rate=tva,
                )
            )
        for code, lbl, jtype in DEFAULT_JOURNALS:
            db.add(Journal(company_id=company.id, code=code, label=lbl, journal_type=jtype))
        db.flush()

    # Trouver ou créer l'exercice fiscal correspondant aux dates du FEC
    mill = parsed["millesime"]
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company.id, FiscalYear.millesime == mill)
        .first()
    )
    fy_created = False
    if not fy:
        m_cfg = get_millesime(mill)
        fy = FiscalYear(
            company_id=company.id,
            label=f"Exercice {mill} (Reprise FEC)",
            millesime=mill,
            start_date=date(parsed["start_date"].year, 1, 1) if parsed["start_date"].month == 1 and parsed["start_date"].day <= 5 else parsed["start_date"],
            end_date=date(mill, 12, 31) if parsed["end_date"].month == 12 and parsed["end_date"].day >= 25 else parsed["end_date"],
            is_closed=False,
            pcg_version=m_cfg["pcg_version"],
        )
        db.add(fy)
        db.flush()
        fy_created = True

    db.commit()
    db.refresh(company)
    db.refresh(fy)

    # Import des écritures FEC + attachement automatique GED par PieceRef
    import_res = import_fec_file(
        db=db,
        company_id=company.id,
        fiscal_year_id=fy.id,
        raw_text=raw_text,
        documents=documents,
        attach_documents=attach_documents,
        fec_filename=fec_filename,
        third_party_mode=third_party_mode,
        supplier_roots=supplier_roots,
        client_roots=client_roots,
        target_supplier_prefix=target_supplier_prefix,
        target_client_prefix=target_client_prefix,
        keep_validated=keep_validated,
    )

    db.refresh(company)
    return {
        "company_created": company_created,
        "fiscal_year_created": fy_created,
        "company": company,
        "fiscal_year_id": fy.id,
        "millesime": fy.millesime,
        "import_report": import_res,
    }


def import_payroll_od(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    period_label: str,
    od_date: date,
    salaires_bruts: float,
    charges_patronales: float,
    charges_salariales: float,
    pas_impot_source: float,
) -> dict:
    net_a_payer = round(salaires_bruts - charges_salariales - pas_impot_source, 2)
    urssaf_total = round(charges_patronales + charges_salariales, 2)
    if net_a_payer < 0:
        raise HTTPException(status_code=400, detail="Les retenues dépassent le salaire brut.")

    lines = [
        {"account_num": "641000", "line_label": f"Salaires bruts — {period_label}", "debit": round(salaires_bruts, 2), "credit": 0.0},
        {"account_num": "645000", "line_label": f"Charges patronales — {period_label}", "debit": round(charges_patronales, 2), "credit": 0.0},
        {"account_num": "421000", "line_label": f"Rémunérations nettes dues — {period_label}", "debit": 0.0, "credit": net_a_payer},
        {"account_num": "431000", "line_label": f"URSSAF & organismes sociaux — {period_label}", "debit": 0.0, "credit": urssaf_total},
    ]
    if pas_impot_source > 0:
        lines.append({"account_num": "442100", "line_label": f"Prélèvement à la source (PAS) — {period_label}", "debit": 0.0, "credit": round(pas_impot_source, 2)})

    entry = create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=fiscal_year_id,
            journal_code="OD",
            ecriture_date=od_date,
            piece_ref=f"PAIE-{period_label.replace(' ', '-')}",
            piece_date=od_date,
            label=f"OD de Paie (Silae / DSN) — {period_label}",
            validate_immediately=False,
            source="IMPORT_PAIE",
            lines=lines,
        ),
    )
    return {"ecriture_num": entry.ecriture_num, "net_a_payer": net_a_payer, "urssaf_total": urssaf_total}


def auto_lettrage_mass(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """Lettrage automatique en masse sur comptes 401 & 411 par (compte, auxiliaire, montant exact)."""
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : lettrage impossible.")
    unlettred = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            (EntryLine.ecriture_let == "") | (EntryLine.ecriture_let.is_(None)),
        )
        .all()
    )
    debits = defaultdict(list)
    credits = defaultdict(list)
    for l in unlettred:
        if not l.account_num.startswith(ALL_THIRD_PARTY_PCG_PREFIXES):
            continue
        key_base = (l.account_num, l.comp_aux_num or "")
        if l.debit > 0:
            debits[(key_base, round(l.debit, 2))].append(l)
        elif l.credit > 0:
            credits[(key_base, round(l.credit, 2))].append(l)

    matched_pairs = 0
    matched_amount = 0.0
    today = date.today()

    for key, d_list in debits.items():
        c_list = credits.get(key, [])
        while d_list and c_list:
            dl = d_list.pop(0)
            cl = c_list.pop(0)
            code = f"L{min(dl.id, cl.id):03d}"  # tiré du numéro de ligne : jamais réutilisé d'un lancement à l'autre
            dl.ecriture_let = code
            dl.date_let = today
            cl.ecriture_let = code
            cl.date_let = today
            matched_pairs += 1
            matched_amount += dl.debit

    db.commit()
    return {"matched_pairs": matched_pairs, "matched_lines": matched_pairs * 2, "matched_amount": round(matched_amount, 2)}


def mass_reclassify_account(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    from_account: str,
    to_account: str,
) -> dict:
    """Réimputation en masse sur Écritures Ouvertes uniquement (intangibilité PAF respectée)."""
    take_write_lock(db, company_id)
    lines = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.status != "VALIDE",
            EntryLine.account_num == from_account,
        )
        .all()
    )
    release_lettrage(db, company_id, lines, together=True)
    for l in lines:
        l.account_num = to_account
    db.commit()
    return {"reclassified_lines": len(lines), "from_account": from_account, "to_account": to_account}


def _default_asset_life_years(acc_num: str) -> int:
    if acc_num.startswith(("205", "208", "2183")):
        return 3
    if acc_num.startswith(("215", "2182")):
        return 5
    if acc_num.startswith(("2181", "2184")):
        return 10
    if acc_num.startswith(("213", "214")):
        return 20
    return 5


def detect_fec_post_import_suggestions(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """
    Analyse les écritures comptables / FEC d'un exercice pour proposer la pré-création en 1 clic :
    - Immobilisations (20x / 21x / 23x hors 28x, débits > 0)
    - Emprunts (sous-comptes 164* avec CRD et intérêts 661* détectés)
    - Crédits-bails (comptes 612* mobilier/immobilier avec loyer mensuel estimé)
    """
    rows = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .options(lazyload(JournalEntry.lines))
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .order_by(JournalEntry.ecriture_date.asc(), EntryLine.id.asc())
        .all()
    )

    existing_assets = db.query(FixedAsset).filter(FixedAsset.company_id == company_id).all()
    existing_asset_sigs = {
        (a.asset_account.strip(), round(float(a.acquisition_value), 2))
        for a in existing_assets
    }
    existing_asset_names = {a.name.strip().lower() for a in existing_assets}

    existing_loans = db.query(Loan).filter(Loan.company_id == company_id).all()
    existing_loan_accounts = {(l.account_loan or "164000").strip() for l in existing_loans}

    existing_leasings = db.query(LeasingContract).filter(LeasingContract.company_id == company_id).all()
    existing_leasing_sigs = {((c.account_num or "612200").strip(), (c.lessor or "").strip().lower()) for c in existing_leasings}
    existing_leasing_accs = {(c.account_num or "612200").strip() for c in existing_leasings}

    asset_suggestions: List[dict] = []
    loan_buckets: Dict[str, dict] = {}
    leasing_buckets: Dict[Tuple[str, str], dict] = {}
    total_661_interest = 0.0

    for line, entry in rows:
        acc = (line.account_num or "").strip()
        jcode_up = (entry.journal_code or "").upper()
        is_an = jcode_up in ("AN", "RAN")

        if acc.startswith("661"):
            total_661_interest = round(total_661_interest + max(0.0, float(line.debit) - float(line.credit)), 2)

        # 1. Immobilisations (20x, 21x, 23x)
        if acc.startswith(("20", "21", "23")) and not acc.startswith("28") and float(line.debit) > 0:
            val = round(float(line.debit), 2)
            raw_name = (line.line_label or line.account_label or f"Immobilisation {acc}").strip()[:180]
            clean_name = re.sub(r"^\[FEC\]\s*", "", raw_name).strip() or f"Immobilisation {acc}"
            if (acc, val) in existing_asset_sigs or clean_name.lower() in existing_asset_names:
                continue
            existing_asset_sigs.add((acc, val))
            from .assets import derive_depreciation_account
            asset_suggestions.append({
                "key": f"AST-{line.id}",
                "origin": "A_NOUVEAU" if is_an else "ACQUISITION",
                "name": clean_name,
                "asset_account": acc,
                "depreciation_account": derive_depreciation_account(acc),
                "expense_account": "681110" if acc.startswith("20") else "681120",
                "acquisition_date": str(entry.ecriture_date),
                "acquisition_value": val,
                "useful_life_years": _default_asset_life_years(acc),
                "method": "LINEAIRE",
                "piece_ref": entry.piece_ref or "",
            })

        # 2. Emprunts (164*)
        elif acc.startswith("164"):
            b = loan_buckets.setdefault(
                acc,
                {
                    "account_loan": acc,
                    "label": (line.account_label or f"Emprunt {acc}").strip(),
                    "credit_total": 0.0,
                    "debit_total": 0.0,
                    "first_date": entry.ecriture_date,
                    "entries_count": 0,
                    "lender_hint": (line.comp_aux_lib or line.account_label or "Banque").strip(),
                },
            )
            b["credit_total"] = round(b["credit_total"] + float(line.credit), 2)
            b["debit_total"] = round(b["debit_total"] + float(line.debit), 2)
            b["entries_count"] += 1
            if entry.ecriture_date < b["first_date"]:
                b["first_date"] = entry.ecriture_date

        # 3. Crédits-bails (612*)
        elif acc.startswith("612") and float(line.debit) > 0:
            lessor_key = (line.comp_aux_lib or line.comp_aux_num or "").strip()
            b = leasing_buckets.setdefault(
                (acc, lessor_key),
                {
                    "account_num": acc,
                    "account_label": (line.account_label or f"Crédit-bail {acc}").strip(),
                    "lessor": lessor_key or "Crédit-Bailleur",
                    "name_hint": re.sub(r"^\[FEC\]\s*", "", (line.line_label or line.account_label or f"Contrat {acc}")).strip(),
                    "total_rent": 0.0,
                    "rents_list": [],
                    "first_date": entry.ecriture_date,
                },
            )
            amt = round(float(line.debit), 2)
            b["total_rent"] = round(b["total_rent"] + amt, 2)
            b["rents_list"].append(amt)
            if entry.ecriture_date < b["first_date"]:
                b["first_date"] = entry.ecriture_date

    loan_suggestions: List[dict] = []
    for acc, b in sorted(loan_buckets.items()):
        if acc in existing_loan_accounts:
            continue
        crd = round(max(0.0, b["credit_total"] - b["debit_total"]), 2)
        est_principal = round(max(b["credit_total"], crd), 2)
        if est_principal <= 0:
            continue
        loan_suggestions.append({
            "key": f"LOAN-{acc}",
            "account_loan": acc,
            "name": b["label"][:180],
            "lender": b["lender_hint"][:120],
            "principal": est_principal,
            "crd_comptable": crd,
            "annual_rate": 3.5,
            "duration_months": 60,
            "start_date": str(b["first_date"]),
            "monthly_insurance": 0.0,
            "interest_661_detected": total_661_interest,
        })

    leasing_suggestions: List[dict] = []
    for (acc, lessor_key), b in sorted(leasing_buckets.items()):
        if (acc, b["lessor"].lower()) in existing_leasing_sigs or (not lessor_key and acc in existing_leasing_accs):
            continue
        rents = b["rents_list"]
        avg_rent = round(sum(rents) / max(1, len(rents)), 2)
        ctype = "IMMOBILIER" if acc.startswith("6125") else "MOBILIER"
        leasing_suggestions.append({
            "key": f"CB-{acc}-{lessor_key or 'STD'}",
            "account_num": acc,
            "contract_type": ctype,
            "name": (b["name_hint"] or b["account_label"])[:180],
            "lessor": b["lessor"][:120],
            "total_rent_fy": b["total_rent"],
            "installments_count": len(rents),
            "monthly_rent_ht": avg_rent,
            "duration_months": 180 if ctype == "IMMOBILIER" else 48,
            "asset_original_value": round(avg_rent * (120 if ctype == "IMMOBILIER" else 42), 2),
            "residual_purchase_option": round(avg_rent, 2),
            "start_date": str(b["first_date"]),
        })

    return {
        "assets": asset_suggestions,
        "loans": loan_suggestions,
        "leasings": leasing_suggestions,
    }


def apply_fec_post_import_suggestions(
    db: Session,
    company_id: int,
    assets_items: List[dict],
    loans_items: List[dict],
    leasings_items: List[dict],
) -> dict:
    """Crée en 1 clic les fiches FixedAsset, Loan et LeasingContract validées depuis l'assistant post-FEC."""
    existing_assets = {
        (a.asset_account.strip(), round(float(a.acquisition_value), 2), a.name.strip().lower())
        for a in db.query(FixedAsset).filter(FixedAsset.company_id == company_id).all()
    }
    existing_loans = {(l.account_loan or "164000").strip() for l in db.query(Loan).filter(Loan.company_id == company_id).all()}
    existing_leasings = {
        ((c.account_num or "612200").strip(), (c.name or "").strip().lower())
        for c in db.query(LeasingContract).filter(LeasingContract.company_id == company_id).all()
    }

    assets_created = 0
    for it in assets_items:
        acc = str(it.get("asset_account") or "218300").strip()[:20]
        val = round(float(it.get("acquisition_value") or 0.0), 2)
        name = str(it.get("name") or f"Immobilisation {acc}").strip()[:200]
        if val <= 0 or (acc, val, name.lower()) in existing_assets:
            continue
        dt = _parse_fec_date(str(it.get("acquisition_date") or "")) or date.today()
        from .assets import derive_depreciation_account
        raw_dep = str(it.get("depreciation_account") or "").strip()
        dep_acc = derive_depreciation_account(acc) if (not raw_dep or len(raw_dep) > 6) else raw_dep[:20]
        exp_acc = str(it.get("expense_account") or ("681110" if acc.startswith("20") else "681120")).strip()[:20]
        years = max(1, int(it.get("useful_life_years") or 5))
        method = str(it.get("method") or "LINEAIRE").upper()
        if method not in ("LINEAIRE", "DEGRESSIF", "DEROGATOIRE"):
            method = "LINEAIRE"
        db.add(FixedAsset(
            company_id=company_id,
            name=name,
            asset_account=acc,
            depreciation_account=dep_acc,
            expense_account=exp_acc,
            acquisition_date=dt,
            acquisition_value=val,
            useful_life_years=years,
            method=method,
            is_active=True,
        ))
        existing_assets.add((acc, val, name.lower()))
        assets_created += 1

    loans_created = 0
    for it in loans_items:
        acc_loan = str(it.get("account_loan") or "164000").strip()[:20]
        principal = round(float(it.get("principal") or 0.0), 2)
        if principal <= 0 or acc_loan in existing_loans:
            continue
        dt = _parse_fec_date(str(it.get("start_date") or "")) or date.today()
        db.add(Loan(
            company_id=company_id,
            name=str(it.get("name") or f"Emprunt {acc_loan}")[:200],
            lender=str(it.get("lender") or "Banque")[:150],
            principal=principal,
            annual_rate=float(it.get("annual_rate") or 3.5),
            duration_months=max(1, int(it.get("duration_months") or 60)),
            start_date=dt,
            monthly_insurance=float(it.get("monthly_insurance") or 0.0),
            account_loan=acc_loan,
        ))
        existing_loans.add(acc_loan)
        loans_created += 1

    leasings_created = 0
    for it in leasings_items:
        acc_cb = str(it.get("account_num") or "612200").strip()[:20]
        name = str(it.get("name") or f"Contrat {acc_cb}").strip()[:200]
        if (acc_cb, name.lower()) in existing_leasings:
            continue
        dt = _parse_fec_date(str(it.get("start_date") or "")) or date.today()
        ctype = str(it.get("contract_type") or ("IMMOBILIER" if acc_cb.startswith("6125") else "MOBILIER")).upper()
        db.add(LeasingContract(
            company_id=company_id,
            name=name,
            lessor=str(it.get("lessor") or "Crédit-Bailleur")[:150],
            contract_type=ctype if ctype in ("MOBILIER", "IMMOBILIER") else "MOBILIER",
            account_num=acc_cb,
            asset_original_value=round(float(it.get("asset_original_value") or 0.0), 2),
            start_date=dt,
            duration_months=max(1, int(it.get("duration_months") or 48)),
            monthly_rent_ht=round(float(it.get("monthly_rent_ht") or 0.0), 2),
            residual_purchase_option=round(float(it.get("residual_purchase_option") or 0.0), 2),
            deposit_amount=round(float(it.get("deposit_amount") or 0.0), 2),
            is_active=True,
        ))
        existing_leasings.add((acc_cb, name.lower()))
        leasings_created += 1

    db.commit()
    return {
        "assets_created": assets_created,
        "loans_created": loans_created,
        "leasings_created": leasings_created,
    }
