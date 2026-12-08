"""
Générateur et Validateur FEC (Fichier des Écritures Comptables)
Conforme à l'Article L.47 A I & A.47 A-1 du Livre des Procédures Fiscales (18 colonnes obligatoires).
"""
from typing import Tuple
from sqlalchemy.orm import Session
from ..models import Company, FiscalYear, JournalEntry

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


def generate_fec(db: Session, company_id: int, fiscal_year_id: int, separator: str = "\t") -> Tuple[str, str, dict]:
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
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

    for entry in entries:
        e_debit = round(sum(l.debit for l in entry.lines), 2)
        e_credit = round(sum(l.credit for l in entry.lines), 2)
        if abs(e_debit - e_credit) > 0.009:
            errors.append(f"Écriture {entry.ecriture_num} déséquilibrée ({e_debit} vs {e_credit}).")
        if entry.status != "VALIDE" or not entry.valid_date:
            warnings.append(f"Écriture {entry.ecriture_num} en brouillard (ValidDate absente — à valider avant contrôle fiscal).")
        if entry.ecriture_date < fy.start_date or entry.ecriture_date > fy.end_date:
            errors.append(f"Écriture {entry.ecriture_num} hors dates d'exercice ({entry.ecriture_date}).")

        for l in entry.lines:
            line_count += 1
            total_debit += l.debit
            total_credit += l.credit
            row = [
                entry.journal_code,
                entry.journal_label,
                entry.ecriture_num,
                _fmt_date(entry.ecriture_date),
                l.account_num,
                l.account_label,
                l.comp_aux_num or "",
                l.comp_aux_lib or "",
                entry.piece_ref,
                _fmt_date(entry.piece_date),
                l.line_label.replace("\t", " ").replace("|", " "),
                _fmt_amount(l.debit),
                _fmt_amount(l.credit),
                l.ecriture_let or "",
                _fmt_date(l.date_let),
                _fmt_date(entry.valid_date),
                _fmt_amount(l.montant_devise) if l.montant_devise is not None else "",
                l.idevise or "",
            ]
            lines_out.append(separator.join(row))

    filename = f"{company.siren}FEC{fy.end_date.strftime('%Y%m%d')}.txt"
    content = "\r\n".join(lines_out)

    validation_report = {
        "filename": filename,
        "standard": "Article A.47 A-1 du LPF (18 colonnes, séparateur TAB, UTF-8)",
        "columns_count": len(FEC_HEADERS),
        "entries_count": len(entries),
        "lines_count": line_count,
        "total_debit": round(total_debit, 2),
        "total_credit": round(total_credit, 2),
        "is_balanced": abs(total_debit - total_credit) < 0.01,
        "dgfip_compliant": len(errors) == 0,
        "errors": errors,
        "warnings": warnings[:15],
        "warnings_count": len(warnings),
    }
    return filename, content, validation_report
