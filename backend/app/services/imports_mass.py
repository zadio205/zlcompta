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
import mimetypes
import re
import uuid
import zipfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..database import DATA_DIR
from ..millesimes import get_millesime
from ..models import (
    Account,
    Company,
    EntryLine,
    FiscalYear,
    GedDocument,
    Journal,
    JournalEntry,
    ThirdParty,
)
from ..pcg_data import DEFAULT_JOURNALS, PCG_2025_ACCOUNTS
from ..schemas import JournalEntryCreate
from .accounting import create_journal_entry
from .crm_billing import lookup_siren_insee
from .paf import append_audit_block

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
        return round(float(s), 2)
    except ValueError:
        return 0.0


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


def parse_fec_content(raw_text: str, filename: str = "") -> dict:
    """Parse un FEC (18 colonnes DGFiP, séparateur TAB/|/;) en structure normalisée sans écriture DB."""
    lines = [l for l in raw_text.splitlines() if l.strip()]
    if len(lines) < 2:
        raise HTTPException(status_code=400, detail="Fichier FEC vide ou invalide (moins de 2 lignes).")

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

    for row_idx, row_str in enumerate(lines[1:], start=2):
        parts = row_str.split(sep)
        if len(parts) < 8:
            continue
        jcode = (_get(parts, "JournalCode") or "OD")[:10]
        jlib = _get(parts, "JournalLib") or f"Journal {jcode}"
        enum = _get(parts, "EcritureNum") or f"FEC-{row_idx}"
        edate = _parse_fec_date(_get(parts, "EcritureDate")) or date.today()
        pdate = _parse_fec_date(_get(parts, "PieceDate")) or edate
        piece_ref = _get(parts, "PieceRef") or enum
        acc_num = _get(parts, "CompteNum")
        if not acc_num:
            continue
        acc_lib = _get(parts, "CompteLib") or f"Compte {acc_num}"
        comp_aux_num = _get(parts, "CompAuxNum")
        comp_aux_lib = _get(parts, "CompAuxLib")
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
        if acc_num.startswith("79"):
            acc_num = "708000"

        journals_seen.setdefault(jcode, jlib)
        accounts_seen.setdefault(acc_num, acc_lib)
        if comp_aux_num and acc_num.startswith(("401", "411")):
            auxiliaries_seen.setdefault((acc_num[:3], comp_aux_num), comp_aux_lib or comp_aux_num)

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
            }
        )

    if not grouped:
        raise HTTPException(status_code=400, detail="Aucune écriture comptable exploitable trouvée dans ce fichier FEC.")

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
    }


def preview_fec_bytes(raw_bytes: bytes, filename: str = "") -> dict:
    """Prévisualise un fichier FEC avant import/reprise et enrichit automatiquement via INSEE si un SIREN est détecté."""
    text = decode_fec_bytes(raw_bytes)
    parsed = parse_fec_content(text, filename=filename)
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
                    is_auxiliary=acc_num.startswith(("401", "411")) and len(acc_num) > 6,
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
        ptype = "FOURNISSEUR" if prefix == "401" else "CLIENT"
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

    comp_ged_dir = GED_DIR / str(company_id)
    comp_ged_dir.mkdir(parents=True, exist_ok=True)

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
            file_path=str(dest_path),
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


def import_fec_file(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    raw_text: str,
    documents: Optional[List[Tuple[str, bytes, str]]] = None,
    attach_documents: bool = False,
    fec_filename: str = "",
) -> dict:
    """Importe un FEC dans un dossier/exercice existant, crée les comptes/journaux manquants et attache les pièces GED par PieceRef."""
    parsed = parse_fec_content(raw_text, filename=fec_filename)
    master_stats = _ensure_fec_master_data(db, company_id, parsed)

    imported_entries = 0
    imported_lines = 0
    skipped = 0
    piece_ref_to_entries: Dict[str, List[JournalEntry]] = defaultdict(list)

    for (jcode, enum), rows in parsed["grouped_entries"].items():
        first = rows[0]
        e_date = first["ecriture_date"]
        p_date = first["piece_date"]
        piece_ref = first["piece_ref"]
        e_label = first["line_label"] or f"Import FEC {enum}"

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
            # Préserver les codes de lettrage FEC d'origine sur les lignes importées
            let_changed = False
            for line_obj, src_row in zip(entry.lines, rows):
                if src_row["ecriture_let"]:
                    line_obj.ecriture_let = src_row["ecriture_let"][:15]
                    line_obj.date_let = src_row["date_let"] or e_date
                    let_changed = True
            if let_changed:
                db.flush()

            imported_entries += 1
            imported_lines += len(entry_lines)
            if piece_ref:
                piece_ref_to_entries[_normalize_piece_key(piece_ref)].append(entry)
        except Exception:
            skipped += 1

    db.commit()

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
        "skipped_entries": skipped,
        "millesime": parsed["millesime"],
        "start_date": str(parsed["start_date"]),
        "end_date": str(parsed["end_date"]),
        "total_debit": parsed["total_debit"],
        "total_credit": parsed["total_credit"],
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
) -> dict:
    """
    Reprise complète d'un dossier comptable à partir d'un fichier FEC (+ justificatifs GED optionnels par PieceRef) :
    1. Parse le FEC, détecte la période d'exercice et le SIREN (si présent dans le nom du fichier)
    2. Enrichit automatiquement les informations manquantes via INSEE (SIREN)
    3. Crée la Société (ou réutilise le dossier si demandé) + l'Exercice correspondant + PCG + Journaux
    4. Importe toutes les écritures du FEC et rattache automatiquement les documents dont le nom == PieceRef
    """
    raw_text = decode_fec_bytes(fec_bytes)
    parsed = parse_fec_content(raw_text, filename=fec_filename)

    clean_siren = "".join(ch for ch in (siren or parsed["detected_siren"] or "") if ch.isdigit())[:9]
    if len(clean_siren) != 9:
        raise HTTPException(
            status_code=400,
            detail="SIREN introuvable dans le nom du fichier FEC : veuillez saisir un SIREN à 9 chiffres pour créer le dossier.",
        )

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
        final_cp = (postal_code or insee.get("postal_code") or "75008").strip()
        final_city = (city or insee.get("city") or "Paris").strip()
        final_ape = (ape_code or insee.get("ape_code") or "6201Z").strip()
        final_dir = (director_name or insee.get("director_name") or "").strip()
        final_siret = str(insee.get("siret") or f"{clean_siren}00018")[:14]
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
    unlettred = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            EntryLine.ecriture_let == "",
        )
        .all()
    )
    debits = defaultdict(list)
    credits = defaultdict(list)
    for l in unlettred:
        if not l.account_num.startswith(("401", "411")):
            continue
        key_base = (l.account_num, l.comp_aux_num or "")
        if l.debit > 0:
            debits[(key_base, round(l.debit, 2))].append(l)
        elif l.credit > 0:
            credits[(key_base, round(l.credit, 2))].append(l)

    matched_pairs = 0
    matched_amount = 0.0
    today = date.today()
    seq = 1

    for key, d_list in debits.items():
        c_list = credits.get(key, [])
        while d_list and c_list:
            dl = d_list.pop(0)
            cl = c_list.pop(0)
            code = f"A{seq:03d}"
            dl.ecriture_let = code
            dl.date_let = today
            cl.ecriture_let = code
            cl.date_let = today
            matched_pairs += 1
            matched_amount += dl.debit
            seq += 1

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
    for l in lines:
        l.account_num = to_account
    db.commit()
    return {"reclassified_lines": len(lines), "from_account": from_account, "to_account": to_account}
