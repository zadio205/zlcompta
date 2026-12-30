"""
Générateur et Validateur FEC (Fichier des Écritures Comptables)
Conforme à l'Article L.47 A I & A.47 A-1 du Livre des Procédures Fiscales (18 colonnes obligatoires).
"""
import csv
import io
import re
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..models import Company, FiscalYear, GedDocument, JournalEntry
from .spreadsheet import plain_text
from .storage import resolve_ged_path

FEC_HEADERS = [
    "JournalCode",
    "JournalLib",
    "EcritureNum",
    "EcritureDate",
    "CompteNum",
    "CompteLib",
    "CompAuxNum",
    "CompAuxLib",
    "PieceRef",
    "PieceDate",
    "EcritureLib",
    "Debit",
    "Credit",
    "EcritureLet",
    "DateLet",
    "ValidDate",
    "Montantdevise",
    "Idevise",
]


def _fmt_date(d) -> str:
    return d.strftime("%Y%m%d") if d else ""


def _fmt_amount(val: float) -> str:
    return f"{val:.2f}".replace(".", ",")


def _clean_field(value: object, separator: str) -> str:
    """Un champ ne peut contenir ni séparateur ni saut de ligne : ils décaleraient les 18 colonnes."""
    text = re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029]+", " ", str(value or ""))
    return text.replace(separator, " ").replace("|", " ").strip()


def _numbering_issues(entries: List[JournalEntry]) -> Tuple[List[str], List[str]]:
    """Doublons (bloquants) et ruptures (à justifier) dans la suite des numéros validés de chaque journal."""
    errors: List[str] = []
    warnings: List[str] = []
    numbers: Dict[str, Dict[int, str]] = {}
    seen: Dict[Tuple[str, str], int] = {}
    for e in entries:
        if e.status != "VALIDE":
            continue
        key = (e.journal_code, e.ecriture_num)
        seen[key] = seen.get(key, 0) + 1
        match = re.fullmatch(r"(.+-)(\d+)", e.ecriture_num or "")
        if match:
            numbers.setdefault(match.group(1), {})[int(match.group(2))] = e.ecriture_num
    for (_, num), count in seen.items():
        if count > 1:
            errors.append(f"Numéro {num} utilisé par {count} écritures validées.")
    for prefix, used in numbers.items():
        missing = [n for n in range(1, max(used) + 1) if n not in used]
        if missing:
            sample = ", ".join(f"{prefix}{n:05d}" for n in missing[:5])
            more = f" et {len(missing) - 5} autre(s)" if len(missing) > 5 else ""
            warnings.append(f"Rupture de numérotation : {sample}{more} absent(s) de la suite.")
    return errors, warnings


def _sanitize_archive_stem(raw: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (raw or "").strip())
    cleaned = cleaned.replace("..", "_")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")
    return cleaned[:140]


def _extract_safe_ext(doc: GedDocument) -> str:
    for candidate in (doc.filename, doc.file_path):
        if candidate:
            ext = Path(candidate).suffix.lower()
            if re.fullmatch(r"\.[a-z0-9]{1,10}", ext):
                return ext
    if (doc.mime_type or "").lower() == "application/pdf":
        return ".pdf"
    return ""


def _collect_fec_attached_documents(
    db: Session,
    company_id: int,
    entries: List[JournalEntry],
) -> List[Tuple[GedDocument, JournalEntry]]:
    """Récupère les justificatifs GED rattachés aux écritures de l'exercice sans clause IN massive."""
    if not entries:
        return []
    entry_by_id: Dict[int, JournalEntry] = {e.id: e for e in entries}
    docs = (
        db.query(GedDocument)
        .filter(
            GedDocument.company_id == company_id,
            GedDocument.linked_entry_id.isnot(None),
        )
        .order_by(GedDocument.linked_entry_id.asc(), GedDocument.id.asc())
        .all()
    )
    return [
        (doc, entry_by_id[doc.linked_entry_id])
        for doc in docs
        if doc.linked_entry_id in entry_by_id
    ]


def _generate_fec_core(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    separator: str = "\t",
) -> Tuple[str, str, dict, List[Tuple[GedDocument, JournalEntry]]]:
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

    entries = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .order_by(JournalEntry.ecriture_date.asc(), JournalEntry.id.asc())
        .all()
    )

    lines_out = [separator.join(FEC_HEADERS)]
    total_debit = 0.0
    total_credit = 0.0
    errors = []
    warnings = []
    line_count = 0
    draft_count = 0

    num_errors, num_warnings = _numbering_issues(entries)
    errors.extend(num_errors)
    warnings.extend(num_warnings)

    issues: Dict[str, dict] = {}

    def _warn(kind: str, reference: str, message: str) -> None:
        """Une nature d'anomalie = un total et quelques exemples, pour qu'aucune n'en masque une autre."""
        warnings.append(message)
        issue = issues.setdefault(kind, {"count": 0, "examples": []})
        issue["count"] += 1
        if len(issue["examples"]) < 10:
            issue["examples"].append(reference)

    def _clean_fec(val: str) -> str:
        return (val or "").replace("\t", " ").replace("|", " ").replace("\r", " ").replace("\n", " ").strip()

    seen_nums = set()
    for entry in entries:
        e_debit = round(sum(l.debit for l in entry.lines), 2)
        e_credit = round(sum(l.credit for l in entry.lines), 2)
        if abs(e_debit - e_credit) > 0.009:
            errors.append(f"Écriture {entry.ecriture_num} déséquilibrée ({e_debit} vs {e_credit}).")
        if entry.ecriture_num in seen_nums:
            errors.append(f"Numéro d'écriture FEC en doublon : {entry.ecriture_num}.")
        seen_nums.add(entry.ecriture_num)
        if not (entry.piece_ref or "").strip():
            _warn("PIECE_REF_VIDE", entry.ecriture_num, f"Écriture {entry.ecriture_num} sans référence de pièce (PieceRef vide).")
        if entry.journal_code in ("AN", "RAN") and entry.ecriture_date != fy.start_date:
            _warn("A_NOUVEAU_TARDIF", entry.ecriture_num, f"À-nouveau {entry.ecriture_num} daté du {entry.ecriture_date} : à expliquer dans le descriptif.")
        if entry.status != "VALIDE" or not entry.valid_date:
            draft_count += 1
            _warn("BROUILLARD", entry.ecriture_num, f"Écriture {entry.ecriture_num} en brouillard (ValidDate absente — à valider avant contrôle fiscal).")
        if entry.ecriture_date < fy.start_date or entry.ecriture_date > fy.end_date:
            errors.append(f"Écriture {entry.ecriture_num} hors dates d'exercice ({entry.ecriture_date}).")

        for l in entry.lines:
            line_count += 1
            total_debit += l.debit
            total_credit += l.credit
            if not re.match(r"[1-8]\d\d", l.account_num or ""):
                _warn("COMPTE_HORS_PCG", l.account_num or entry.ecriture_num, f"Compte {l.account_num} hors plan comptable sur {entry.ecriture_num}.")
            if (l.ecriture_let or "") and not l.date_let:
                _warn("LETTRAGE_SANS_DATE", entry.ecriture_num, f"Ligne lettrée ({l.ecriture_let}) sans DateLet sur {entry.ecriture_num}.")
            row = [
                _clean_fec(entry.journal_code),
                _clean_fec(entry.journal_label),
                _clean_fec(entry.ecriture_num),
                _fmt_date(entry.ecriture_date),
                _clean_fec(l.account_num),
                _clean_fec(l.account_label),
                _clean_fec(l.comp_aux_num or ""),
                _clean_fec(l.comp_aux_lib or ""),
                _clean_fec(entry.piece_ref),
                _fmt_date(entry.piece_date),
                _clean_fec(l.line_label or entry.label),
                _fmt_amount(l.debit),
                _fmt_amount(l.credit),
                _clean_fec(l.ecriture_let or ""),
                _fmt_date(l.date_let),
                _fmt_date(entry.valid_date),
                _fmt_amount(l.montant_devise) if l.montant_devise is not None else "",
                _clean_fec(l.idevise or ""),
            ]
            lines_out.append(separator.join(_clean_field(v, separator) for v in row))

    clean_siren = re.sub(r"\D", "", company.siren or "") or "000000000"
    filename = f"{clean_siren}FEC{fy.end_date.strftime('%Y%m%d')}.txt"
    content = "\r\n".join(lines_out)

    attached_pairs = _collect_fec_attached_documents(db, company_id, entries)
    attached_documents_count = 0
    missing_documents_count = 0
    attached_entries_ids = set()
    attached_documents_total_bytes = 0

    for doc, entry in attached_pairs:
        file_path = resolve_ged_path(doc.file_path, company_id)
        if file_path and file_path.is_file():
            attached_documents_count += 1
            attached_entries_ids.add(entry.id)
            try:
                attached_documents_total_bytes += file_path.stat().st_size
            except OSError:
                pass
        else:
            missing_documents_count += 1

    validation_report = {
        "filename": filename,
        "standard": "Article A.47 A-1 du LPF (18 colonnes, séparateur TAB, UTF-8)",
        "columns_count": len(FEC_HEADERS),
        "entries_count": len(entries),
        "lines_count": line_count,
        "total_debit": round(total_debit, 2),
        "total_credit": round(total_credit, 2),
        "is_balanced": abs(total_debit - total_credit) < 0.01,
        # Conforme = remettable tel quel : ni erreur, ni rupture de numéros, ni brouillard
        "dgfip_compliant": not errors and not num_warnings and draft_count == 0,
        "draft_entries_count": draft_count,
        "errors": errors,
        "warnings": warnings[:15],
        "warnings_count": len(warnings),
        "numbering_gaps": num_warnings,
        "warnings_by_type": issues,
        "attached_documents_count": attached_documents_count,
        "attached_entries_count": len(attached_entries_ids),
        "missing_documents_count": missing_documents_count,
        "attached_documents_total_bytes": attached_documents_total_bytes,
    }
    return filename, content, validation_report, attached_pairs


def generate_fec(db: Session, company_id: int, fiscal_year_id: int, separator: str = "\t") -> Tuple[str, str, dict]:
    filename, content, validation_report, _ = _generate_fec_core(
        db, company_id, fiscal_year_id, separator=separator
    )
    return filename, content, validation_report


def generate_fec_with_documents_zip(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    separator: str = "\t",
    naming: str = "piece_ref",
) -> Tuple[str, bytes, dict]:
    """Génère une archive ZIP contenant le FEC 18 colonnes, les justificatifs GED attachés et index_pieces.csv."""
    naming_mode = "original" if naming == "original" else "piece_ref"
    fec_filename, fec_content, _, attached_pairs = _generate_fec_core(
        db, company_id, fiscal_year_id, separator=separator
    )
    zip_filename = f"{Path(fec_filename).stem}_avec_pieces.zip"

    used_names = set()
    included_documents = 0
    missing_documents = 0
    included_entry_ids = set()
    index_rows: List[List[str]] = []

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(fec_filename, fec_content.encode("utf-8"))

        for doc, entry in attached_pairs:
            file_path = resolve_ged_path(doc.file_path, company_id)
            entry_label = (entry.label or "").replace("\r", " ").replace("\n", " ")

            if not file_path or not file_path.is_file():
                missing_documents += 1
                index_rows.append(
                    [
                        entry.ecriture_num,
                        _fmt_date(entry.ecriture_date),
                        entry.journal_code,
                        entry.piece_ref,
                        _fmt_date(entry.piece_date),
                        entry_label,
                        "",
                        doc.filename or "",
                        doc.category or "",
                        "FICHIER_MANQUANT",
                    ]
                )
                continue

            ext = _extract_safe_ext(doc)
            if naming_mode == "original":
                base_stem = (
                    _sanitize_archive_stem(Path(doc.filename or "").stem)
                    or _sanitize_archive_stem(entry.piece_ref or "")
                    or _sanitize_archive_stem(entry.ecriture_num or "")
                    or f"piece_{doc.id}"
                )
            else:
                base_stem = (
                    _sanitize_archive_stem(entry.piece_ref or "")
                    or _sanitize_archive_stem(entry.ecriture_num or "")
                    or _sanitize_archive_stem(Path(doc.filename or "").stem)
                    or f"piece_{doc.id}"
                )

            candidate = f"{base_stem}{ext}"
            suffix_idx = 2
            while candidate.lower() in used_names:
                candidate = f"{base_stem}_{suffix_idx}{ext}"
                suffix_idx += 1
            used_names.add(candidate.lower())

            archive_rel_path = f"justificatifs/{candidate}"
            zf.writestr(archive_rel_path, file_path.read_bytes())
            included_documents += 1
            included_entry_ids.add(entry.id)

            index_rows.append(
                [
                    entry.ecriture_num,
                    _fmt_date(entry.ecriture_date),
                    entry.journal_code,
                    entry.piece_ref,
                    _fmt_date(entry.piece_date),
                    entry_label,
                    archive_rel_path,
                    doc.filename or "",
                    doc.category or "",
                    "INCLUS",
                ]
            )

        csv_buf = io.StringIO()
        writer = csv.writer(csv_buf, delimiter=";", lineterminator="\r\n")
        writer.writerow(
            [
                "EcritureNum",
                "EcritureDate",
                "JournalCode",
                "PieceRef",
                "PieceDate",
                "LibelleEcriture",
                "NomFichierArchive",
                "NomFichierOriginal",
                "CategorieGED",
                "StatutFichier",
            ]
        )
        writer.writerows([plain_text(v) for v in row] for row in index_rows)
        zf.writestr("index_pieces.csv", csv_buf.getvalue().encode("utf-8-sig"))

    stats = {
        "fec_filename": fec_filename,
        "zip_filename": zip_filename,
        "naming": naming_mode,
        "included_documents": included_documents,
        "missing_documents": missing_documents,
        "included_entries_count": len(included_entry_ids),
    }
    return zip_filename, buf.getvalue(), stats
