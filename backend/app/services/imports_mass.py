"""
Imports & Actions de Masse Cabinet (MyUnisoft / Fulll / ACD / Pennylane) :
- Import FEC 18 colonnes (TAB ou |) pour reprise de dossier N-1 ou migration
- Import OD de Paie (Silae / DSN simplifié)
- Lettrage Automatique en Masse sur 401/411 (match par auxiliaire & montant exact)
- Réimputation Comptable en Masse sur Écritures Ouvertes
"""
from collections import defaultdict
from datetime import date
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..models import EntryLine, FiscalYear, JournalEntry
from ..schemas import JournalEntryCreate
from .accounting import create_journal_entry


def import_fec_file(db: Session, company_id: int, fiscal_year_id: int, raw_text: str) -> dict:
    lines = [l for l in raw_text.splitlines() if l.strip()]
    if len(lines) < 2:
        raise HTTPException(status_code=400, detail="Fichier FEC vide ou invalide.")

    sep = "\t" if "\t" in lines[0] else "|"
    headers = [h.strip() for h in lines[0].split(sep)]
    if len(headers) < 13 or "JournalCode" not in headers or "CompteNum" not in headers:
        raise HTTPException(status_code=400, detail="En-têtes FEC non conformes aux 18 colonnes DGFiP.")

    col = {name: idx for idx, name in enumerate(headers)}
    grouped = defaultdict(list)
    for row_str in lines[1:]:
        parts = row_str.split(sep)
        if len(parts) < 13:
            continue
        key = (parts[col["JournalCode"]].strip(), parts[col["EcritureNum"]].strip())
        grouped[key].append(parts)

    imported_entries = 0
    imported_lines = 0
    skipped = 0

    for (jcode, enum), rows in grouped.items():
        first = rows[0]
        dt_raw = first[col["EcritureDate"]].strip()
        try:
            e_date = date(int(dt_raw[0:4]), int(dt_raw[4:6]), int(dt_raw[6:8]))
        except Exception:
            e_date = date.today()
        piece_ref = first[col["PieceRef"]].strip() or enum
        e_label = first[col["EcritureLib"]].strip() or f"Import FEC {enum}"

        entry_lines = []
        for r in rows:
            d = float((r[col["Debit"]].strip() or "0").replace(",", "."))
            c = float((r[col["Credit"]].strip() or "0").replace(",", "."))
            acc_num = r[col["CompteNum"]].strip()
            if acc_num.startswith("79"):
                acc_num = "708000"  # Reclassement automatique ANC 2022-06 lors de la reprise FEC
            entry_lines.append({
                "account_num": acc_num,
                "account_label": r[col["CompteLib"]].strip() if "CompteLib" in col else None,
                "comp_aux_num": r[col["CompAuxNum"]].strip() if "CompAuxNum" in col and col["CompAuxNum"] < len(r) else "",
                "comp_aux_lib": r[col["CompAuxLib"]].strip() if "CompAuxLib" in col and col["CompAuxLib"] < len(r) else "",
                "line_label": r[col["EcritureLib"]].strip() or e_label,
                "debit": d,
                "credit": c,
            })

        try:
            create_journal_entry(
                db,
                company_id,
                JournalEntryCreate(
                    fiscal_year_id=fiscal_year_id,
                    journal_code=jcode or "OD",
                    ecriture_date=e_date,
                    piece_ref=piece_ref,
                    piece_date=e_date,
                    label=f"[FEC] {e_label}",
                    validate_immediately=False,
                    source="IMPORT_FEC",
                    lines=entry_lines,
                ),
            )
            imported_entries += 1
            imported_lines += len(entry_lines)
        except Exception:
            skipped += 1

    return {
        "imported_entries": imported_entries,
        "imported_lines": imported_lines,
        "skipped_entries": skipped,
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
