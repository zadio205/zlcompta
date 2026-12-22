import re
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional
from fastapi import HTTPException
from sqlalchemy import Integer, cast, func
from sqlalchemy.orm import Session
from ..database import take_write_lock
from ..models import Account, EntryLine, FiscalYear, GedDocument, Journal, JournalEntry, TvaPeriodLock
from ..schemas import GuidedInvoiceCreate, JournalEntryCreate
from .paf import EVENT_RENUMBERING, append_audit_block, entry_seal_payload

# Repère des numéros provisoires de brouillard (ex. AC-BR-00042)
DRAFT_NUM_MARK = "BR"


def _definitive_prefix(entry: JournalEntry, fy: FiscalYear) -> str:
    return f"{entry.journal_code}-{fy.millesime}-"


def _assign_definitive_num(db: Session, entry: JournalEntry, fy: FiscalYear) -> str:
    """
    Numéro définitif d'une écriture que l'on valide : une suite continue par journal et par exercice
    (art. A47 A-1 du LPF). Les brouillards n'en ont pas, donc en supprimer un ne crée ni trou ni doublon.
    L'appelant doit tenir le verrou d'écriture (`take_write_lock`).
    """
    prefix = _definitive_prefix(entry, fy)
    validated = db.query(JournalEntry).filter(
        JournalEntry.company_id == entry.company_id,
        JournalEntry.fiscal_year_id == fy.id,
        JournalEntry.journal_code == entry.journal_code,
        JournalEntry.status == "VALIDE",
        JournalEntry.id != (entry.id or 0),
    )
    # Brouillard d'une ancienne version : son numéro est déjà au format définitif, on le garde s'il est libre
    if re.fullmatch(re.escape(prefix) + r"\d{5,}", entry.ecriture_num or ""):
        if validated.filter(JournalEntry.ecriture_num == entry.ecriture_num).first() is None:
            return entry.ecriture_num
    last = (
        validated.filter(JournalEntry.ecriture_num.like(f"{prefix}%"))
        .with_entities(func.max(cast(func.substr(JournalEntry.ecriture_num, len(prefix) + 1), Integer)))
        .scalar()
    )
    return f"{prefix}{int(last or 0) + 1:05d}"


def _check_entry_date(fy: FiscalYear, entry_date: date) -> None:
    if fy.start_date <= entry_date <= fy.end_date:
        return
    raise HTTPException(
        status_code=400,
        detail=(
            f"La date du {entry_date:%d/%m/%Y} est hors de l'exercice {fy.label} "
            f"({fy.start_date:%d/%m/%Y} au {fy.end_date:%d/%m/%Y})."
        ),
    )


def renumber_duplicate_entries(db: Session, company_id: int, *, apply: bool) -> dict:
    """
    Repère les numéros portés par plusieurs écritures validées (défaut d'une ancienne version).

    Avec `apply`, la plus ancienne garde son numéro et les autres reçoivent le suivant de la suite, avec une
    trace dans la piste d'audit. Un exercice clôturé n'est jamais modifié.
    """
    fixable: List[str] = []
    closed: List[str] = []
    seen = set()
    if apply:
        take_write_lock(db, company_id)
    rows = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.status == "VALIDE")
        .order_by(JournalEntry.id.asc())
    )
    for entry in rows.all():
        key = (entry.fiscal_year_id, entry.journal_code, entry.ecriture_num)
        if key not in seen:
            seen.add(key)
            continue
        fy = entry.fiscal_year
        if fy.is_closed:
            closed.append(entry.ecriture_num)
            continue
        fixable.append(entry.ecriture_num)
        if not apply:
            continue
        old_num = entry.ecriture_num
        entry.ecriture_num = _assign_definitive_num(db, entry, fy)
        db.flush()
        append_audit_block(
            db,
            company_id=company_id,
            event_type=EVENT_RENUMBERING,
            reference=entry.ecriture_num,
            payload={**entry_seal_payload(db, entry), "ancien_numero": old_num},
        )
    return {"fixable": fixable, "closed": closed}


def _seal_entry(db: Session, entry: JournalEntry) -> None:
    """Scelle l'écriture validée, lignes comprises, dans la piste d'audit."""
    block = append_audit_block(
        db,
        company_id=entry.company_id,
        event_type="VALIDATION_ECRITURE",
        reference=entry.ecriture_num,
        payload=entry_seal_payload(db, entry),
    )
    entry.paf_hash = block.block_hash


def _lock_entry(db: Session, company_id: int, entry_id: int) -> JournalEntry:
    """Prend le verrou d'écriture, puis lit l'écriture : son statut ne peut plus changer jusqu'au commit."""
    take_write_lock(db, company_id)
    entry = (
        db.query(JournalEntry)
        .filter(JournalEntry.id == entry_id, JournalEntry.company_id == company_id)
        .populate_existing()
        .first()
    )
    if not entry:
        raise HTTPException(status_code=404, detail="Écriture introuvable.")
    return entry


def create_journal_entry(db: Session, company_id: int, data: JournalEntryCreate, *, commit: bool = True) -> JournalEntry:
    """Avec `commit=False`, l'appelant enregistre lui-même l'écriture et ce qui en dépend, en une seule fois."""
    take_write_lock(db, company_id)  # avant de lire l'exercice : une clôture peut être en cours
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == data.fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : écritures interdites.")
    _check_entry_date(fy, data.ecriture_date)

    locked_tva = (
        db.query(TvaPeriodLock)
        .filter(
            TvaPeriodLock.company_id == company_id,
            TvaPeriodLock.fiscal_year_id == fy.id,
            TvaPeriodLock.start_date <= data.ecriture_date,
            TvaPeriodLock.end_date >= data.ecriture_date,
        )
        .first()
    )
    if locked_tva:
        raise HTTPException(
            status_code=400,
            detail=f"Période de TVA {locked_tva.period_code} verrouillée ({locked_tva.start_date} au {locked_tva.end_date}) : saisie interdite sur cette période.",
        )

    if len(data.lines) < 2:
        raise HTTPException(status_code=400, detail="Une écriture doit contenir au moins 2 lignes.")

    total_debit = round(sum(line.debit for line in data.lines), 2)
    total_credit = round(sum(line.credit for line in data.lines), 2)
    if abs(total_debit - total_credit) > 0.009:
        raise HTTPException(
            status_code=400,
            detail=f"Écriture déséquilibrée : Débit ({total_debit:.2f} €) ≠ Crédit ({total_credit:.2f} €).",
        )
    if total_debit <= 0:
        raise HTTPException(status_code=400, detail="Le montant total de l'écriture doit être positif.")

    journal = (
        db.query(Journal)
        .filter(Journal.company_id == company_id, Journal.code == data.journal_code)
        .first()
    )
    journal_label = journal.label if journal else f"Journal {data.journal_code}"

    # Check PCG 2025 ANC 2022-06 rule on deprecated 79x accounts
    accounts_map = {
        a.number: a
        for a in db.query(Account).filter(Account.company_id == company_id).all()
    }
    if fy.millesime >= 2025:
        for l in data.lines:
            if l.account_num.startswith("79"):
                raise HTTPException(
                    status_code=400,
                    detail="Conformité PCG 2025 (ANC 2022-06) : les comptes 79x (transferts de charges) sont supprimés dès le millésime 2025. Utilisez 649000 ou 708000.",
                )

    entry = JournalEntry(
        company_id=company_id,
        fiscal_year_id=fy.id,
        journal_code=data.journal_code,
        journal_label=journal_label,
        ecriture_num="",
        ecriture_date=data.ecriture_date,
        piece_ref=data.piece_ref,
        piece_date=data.piece_date or data.ecriture_date,
        label=data.label,
        status="OUVERTE",
        source=data.source,
    )
    if data.validate_immediately:
        entry.ecriture_num = _assign_definitive_num(db, entry, fy)
        entry.status = "VALIDE"
        entry.valid_date = date.today()  # jour de la validation, jamais la date de l'écriture
    db.add(entry)
    db.flush()
    if not data.validate_immediately:
        # Numéro provisoire : la suite définitive n'avance qu'à la validation
        entry.ecriture_num = f"{entry.journal_code}-{DRAFT_NUM_MARK}-{entry.id:05d}"

    for l in data.lines:
        acc = accounts_map.get(l.account_num)
        acc_label = l.account_label or (acc.label if acc else f"Compte {l.account_num}")
        db.add(
            EntryLine(
                entry_id=entry.id,
                account_num=l.account_num,
                account_label=acc_label,
                comp_aux_num=l.comp_aux_num,
                comp_aux_lib=l.comp_aux_lib,
                line_label=l.line_label,
                debit=round(l.debit, 2),
                credit=round(l.credit, 2),
                montant_devise=l.montant_devise,
                idevise=l.idevise,
                tva_rate=l.tva_rate,
            )
        )

    if data.validate_immediately:
        db.flush()
        _seal_entry(db, entry)

    db.commit() if commit else db.flush()
    db.refresh(entry)
    return entry


def validate_entry(db: Session, company_id: int, entry_id: int, *, commit: bool = True) -> JournalEntry:
    entry = _lock_entry(db, company_id, entry_id)
    if entry.status == "VALIDE":
        return entry
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
    if fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : validation interdite.")
    _check_entry_date(fy, entry.ecriture_date)
    total_debit = round(sum(l.debit or 0.0 for l in entry.lines), 2)
    total_credit = round(sum(l.credit or 0.0 for l in entry.lines), 2)
    if len(entry.lines) < 2 or abs(total_debit - total_credit) > 0.009:
        raise HTTPException(status_code=400, detail=f"Écriture {entry.ecriture_num} déséquilibrée : validation impossible.")
    entry.ecriture_num = _assign_definitive_num(db, entry, fy)
    entry.status = "VALIDE"
    entry.valid_date = date.today()
    db.flush()
    _seal_entry(db, entry)
    db.commit() if commit else db.flush()
    db.refresh(entry)
    return entry


def extourne_entry(
    db: Session,
    company_id: int,
    entry_id: int,
    extourne_date: date,
    validate_immediately: bool = False,
) -> JournalEntry:
    """Passe une écriture d'extourne (contre-passation exacte débit <-> crédit) pour corriger une écriture validée."""
    orig = (
        db.query(JournalEntry)
        .filter(JournalEntry.id == entry_id, JournalEntry.company_id == company_id)
        .first()
    )
    if not orig:
        raise HTTPException(status_code=404, detail="Écriture introuvable.")
    if not orig.lines:
        raise HTTPException(status_code=400, detail="Écriture sans lignes comptables.")

    # L'extourne appartient à l'exercice de sa propre date, souvent le suivant
    target_fy = (
        db.query(FiscalYear)
        .filter(
            FiscalYear.company_id == company_id,
            FiscalYear.start_date <= extourne_date,
            FiscalYear.end_date >= extourne_date,
        )
        .first()
    )
    if not target_fy:
        raise HTTPException(status_code=400, detail=f"Aucun exercice ouvert ne contient la date du {extourne_date:%d/%m/%Y}.")

    rev_lines = [
        {
            "account_num": l.account_num,
            "comp_aux_num": l.comp_aux_num or "",
            "comp_aux_lib": l.comp_aux_lib or "",
            "line_label": f"Extourne — {l.line_label or orig.label}",
            "debit": round(float(l.credit or 0.0), 2),
            "credit": round(float(l.debit or 0.0), 2),
            "tva_rate": l.tva_rate,
        }
        for l in orig.lines
    ]
    payload = JournalEntryCreate(
        fiscal_year_id=target_fy.id,
        journal_code=orig.journal_code,
        ecriture_date=extourne_date,
        piece_ref=f"EXT-{orig.piece_ref}"[:40],
        piece_date=extourne_date,
        label=f"Extourne {orig.ecriture_num} — {orig.label}"[:200],
        validate_immediately=validate_immediately,
        source="EXTOURNE",
        lines=rev_lines,
    )
    return create_journal_entry(db, company_id, payload)


def create_guided_invoice_entry(db: Session, company_id: int, data: GuidedInvoiceCreate) -> JournalEntry:
    tva_amount = round(data.amount_ht * (data.tva_rate / 100.0), 2)
    ttc = round(data.amount_ht + tva_amount, 2)
    lines = []
    if data.operation_type == "ACHAT":
        journal_code = "AC"
        lines.append({
            "account_num": data.base_account,
            "line_label": data.description,
            "debit": data.amount_ht,
            "credit": 0.0,
            "tva_rate": data.tva_rate,
        })
        if tva_amount > 0:
            tva_acc = "445620" if data.base_account.startswith("2") else "445660"
            lines.append({
                "account_num": tva_acc,
                "line_label": f"TVA {data.tva_rate}% — {data.description}",
                "debit": tva_amount,
                "credit": 0.0,
                "tva_rate": data.tva_rate,
            })
        lines.append({
            "account_num": "401000",
            "comp_aux_num": data.counterparty_aux or f"F-{data.counterparty_name[:6].upper().replace(' ', '')}",
            "comp_aux_lib": data.counterparty_name,
            "line_label": f"Fournisseur {data.counterparty_name} — {data.piece_ref}",
            "debit": 0.0,
            "credit": ttc,
        })
    elif data.operation_type == "VENTE":
        journal_code = "VE"
        lines.append({
            "account_num": "411000",
            "comp_aux_num": data.counterparty_aux or f"C-{data.counterparty_name[:6].upper().replace(' ', '')}",
            "comp_aux_lib": data.counterparty_name,
            "line_label": f"Client {data.counterparty_name} — {data.piece_ref}",
            "debit": ttc,
            "credit": 0.0,
        })
        lines.append({
            "account_num": data.base_account,
            "line_label": data.description,
            "debit": 0.0,
            "credit": data.amount_ht,
            "tva_rate": data.tva_rate,
        })
        if tva_amount > 0:
            lines.append({
                "account_num": "445710",
                "line_label": f"TVA collectée {data.tva_rate}% — {data.description}",
                "debit": 0.0,
                "credit": tva_amount,
                "tva_rate": data.tva_rate,
            })
    else:
        journal_code = "BQ"
        lines.append({
            "account_num": "512000",
            "line_label": f"Règlement {data.counterparty_name} — {data.piece_ref}",
            "debit": ttc if data.base_account.startswith("411") else 0.0,
            "credit": 0.0 if data.base_account.startswith("411") else ttc,
        })
        lines.append({
            "account_num": data.base_account,
            "comp_aux_num": data.counterparty_aux,
            "comp_aux_lib": data.counterparty_name,
            "line_label": data.description,
            "debit": 0.0 if data.base_account.startswith("411") else ttc,
            "credit": ttc if data.base_account.startswith("411") else 0.0,
        })

    payload = JournalEntryCreate(
        fiscal_year_id=data.fiscal_year_id,
        journal_code=journal_code,
        ecriture_date=data.ecriture_date,
        piece_ref=data.piece_ref,
        piece_date=data.ecriture_date,
        label=f"{data.counterparty_name} — {data.description}",
        validate_immediately=data.validate_immediately,
        source="MANUEL",
        lines=lines,
    )
    return create_journal_entry(db, company_id, payload)


def apply_lettrage(db: Session, company_id: int, line_ids: List[int], letter_code: Optional[str] = None) -> dict:
    lines = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(JournalEntry.company_id == company_id, EntryLine.id.in_(line_ids))
        .all()
    )
    if len(lines) < 2:
        raise HTTPException(status_code=400, detail="Sélectionnez au moins 2 lignes à lettrer.")
    accounts = {l.account_num for l in lines}
    if len(accounts) > 1:
        raise HTTPException(status_code=400, detail="Toutes les lignes lettrées doivent appartenir au même compte.")
    total_d = round(sum(l.debit for l in lines), 2)
    total_c = round(sum(l.credit for l in lines), 2)
    if abs(total_d - total_c) > 0.009:
        raise HTTPException(
            status_code=400,
            detail=f"Lettrage déséquilibré : Débit {total_d:.2f} € ≠ Crédit {total_c:.2f} €.",
        )
    code = letter_code or f"L{lines[0].id:03d}"
    today = date.today()
    for l in lines:
        l.ecriture_let = code
        l.date_let = today
    db.commit()
    return {"letter_code": code, "date_let": str(today), "matched_lines": len(lines), "amount": total_d}


def unlettrage_lines(
    db: Session,
    company_id: int,
    line_ids: Optional[List[int]] = None,
    letter_code: Optional[str] = None,
) -> dict:
    """Délettre les lignes sélectionnées ou tout un code de lettrage."""
    q = db.query(EntryLine).join(JournalEntry).filter(JournalEntry.company_id == company_id)
    if letter_code:
        q = q.filter(EntryLine.ecriture_let == letter_code)
    elif line_ids:
        # Si on passe des line_ids, on délettre aussi tous les codes de lettrage portés par ces lignes pour ne pas laisser de lettrage orphelin
        selected = q.filter(EntryLine.id.in_(line_ids)).all()
        codes = {l.ecriture_let for l in selected if l.ecriture_let}
        if not codes:
            raise HTTPException(status_code=400, detail="Aucune ligne lettrée dans la sélection.")
        q = db.query(EntryLine).join(JournalEntry).filter(
            JournalEntry.company_id == company_id,
            EntryLine.ecriture_let.in_(list(codes)),
        )
    else:
        raise HTTPException(status_code=400, detail="Précisez un code de lettrage ou des lignes à délettrer.")

    rows = q.all()
    if not rows:
        raise HTTPException(status_code=404, detail="Aucune ligne lettrée trouvée.")
    for l in rows:
        l.ecriture_let = ""
        l.date_let = None
    db.commit()
    return {"unmatched_lines": len(rows), "letter_code": letter_code}


def _detect_balance_anomaly(account_num: str, solde_net: float) -> Optional[str]:
    if abs(solde_net) < 0.01:
        return None
    if account_num.startswith("471"):
        return "Compte d'attente 471 non soldé"
    if account_num.startswith("512") and solde_net < 0:
        return "Solde bancaire créditeur (découvert)"
    if account_num.startswith("411") and solde_net < 0:
        return "Compte client créditeur (avoir ou trop-perçu)"
    if account_num.startswith("401") and solde_net > 0:
        return "Compte fournisseur débiteur (acompte ou doublon)"
    if account_num.startswith("53") and solde_net < 0:
        return "Caisse créditrice (anomalie grave)"
    return None


def compute_trial_balance(db: Session, company_id: int, fiscal_year_id: int) -> List[dict]:
    entries = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .all()
    )
    accounts_map = {
        a.number: a for a in db.query(Account).filter(Account.company_id == company_id).all()
    }

    # Comparatif N-1 automatique si l'exercice millesime - 1 existe
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    n1_soldes: Dict[str, float] = {}
    if fy:
        prev_fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.company_id == company_id, FiscalYear.millesime == fy.millesime - 1)
            .first()
        )
        if prev_fy:
            prev_entries = (
                db.query(JournalEntry)
                .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == prev_fy.id)
                .all()
            )
            for pe in prev_entries:
                for pl in pe.lines:
                    n1_soldes[pl.account_num] = round(n1_soldes.get(pl.account_num, 0.0) + pl.debit - pl.credit, 2)

    agg: Dict[str, dict] = {}
    for e in entries:
        for l in e.lines:
            if l.account_num not in agg:
                acc = accounts_map.get(l.account_num)
                agg[l.account_num] = {
                    "account_num": l.account_num,
                    "account_label": acc.label if acc else l.account_label,
                    "account_class": int(l.account_num[0]) if l.account_num and l.account_num[0].isdigit() else 0,
                    "category": acc.category if acc else "AUTRE",
                    "ifrs_code": acc.ifrs_code if acc else None,
                    "ifrs_label": acc.ifrs_label if acc else None,
                    "debit": 0.0,
                    "credit": 0.0,
                }
            agg[l.account_num]["debit"] += l.debit
            agg[l.account_num]["credit"] += l.credit

    # Inclure aussi les comptes présents uniquement en N-1 pour une revue analytique complète
    for num, s_n1 in n1_soldes.items():
        if num not in agg and abs(s_n1) > 0.01:
            acc = accounts_map.get(num)
            agg[num] = {
                "account_num": num,
                "account_label": acc.label if acc else f"Compte {num}",
                "account_class": int(num[0]) if num and num[0].isdigit() else 0,
                "category": acc.category if acc else "AUTRE",
                "ifrs_code": acc.ifrs_code if acc else None,
                "ifrs_label": acc.ifrs_label if acc else None,
                "debit": 0.0,
                "credit": 0.0,
            }

    rows = []
    for num in sorted(agg.keys()):
        r = agg[num]
        d = round(r["debit"], 2)
        c = round(r["credit"], 2)
        solde = round(d - c, 2)
        s_n1 = round(n1_soldes.get(num, 0.0), 2)
        var_eur = round(solde - s_n1, 2)
        var_pct = round((var_eur / abs(s_n1)) * 100.0, 1) if abs(s_n1) >= 0.01 else None
        rows.append({
            **r,
            "debit": d,
            "credit": c,
            "solde_debiteur": solde if solde > 0 else 0.0,
            "solde_crediteur": abs(solde) if solde < 0 else 0.0,
            "solde_net": solde,
            "solde_n1": s_n1,
            "variation_eur": var_eur,
            "variation_pct": var_pct,
            "anomaly": _detect_balance_anomaly(num, solde),
        })
    return rows


def compute_auxiliary_and_aged_balance(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """Balance auxiliaire 411/401 + Balance Âgée (Non échu, 0-30j, 31-60j, 61-90j, >90j)."""
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    ref_date = min(date.today(), fy.end_date) if fy else date.today()

    q = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
        )
        .all()
    )

    clients_map: Dict[str, dict] = {}
    suppliers_map: Dict[str, dict] = {}

    for line, entry in q:
        is_client = line.account_num.startswith(("411", "416", "419"))
        is_supplier = line.account_num.startswith(("401", "404", "409"))
        if not (is_client or is_supplier):
            continue
        bucket_map = clients_map if is_client else suppliers_map
        is_subaccount = len(line.account_num) > 3 and not all(ch == "0" for ch in line.account_num[3:])
        aux_key = (line.comp_aux_num or "").strip() or (line.account_num if is_subaccount else f"{line.account_num}-GEN")
        aux_lib = (line.comp_aux_lib or "").strip() or line.account_label or ("Clients divers" if is_client else "Fournisseurs divers")

        if aux_key not in bucket_map:
            bucket_map[aux_key] = {
                "code_aux": aux_key,
                "label": aux_lib,
                "account_num": line.account_num,
                "debit": 0.0,
                "credit": 0.0,
                "solde": 0.0,
                "non_echu": 0.0,
                "d0_30": 0.0,
                "d31_60": 0.0,
                "d61_90": 0.0,
                "d90_plus": 0.0,
                "unmatched_count": 0,
            }
        rec = bucket_map[aux_key]
        rec["debit"] = round(rec["debit"] + line.debit, 2)
        rec["credit"] = round(rec["credit"] + line.credit, 2)

        # Seules les lignes non lettrées alimentent les tranches d'ancienneté
        if not line.ecriture_let:
            rec["unmatched_count"] += 1
            open_amt = round(line.debit - line.credit, 2) if is_client else round(line.credit - line.debit, 2)
            age = (ref_date - entry.ecriture_date).days
            if age <= 0:
                rec["non_echu"] = round(rec["non_echu"] + open_amt, 2)
            elif age <= 30:
                rec["d0_30"] = round(rec["d0_30"] + open_amt, 2)
            elif age <= 60:
                rec["d31_60"] = round(rec["d31_60"] + open_amt, 2)
            elif age <= 90:
                rec["d61_90"] = round(rec["d61_90"] + open_amt, 2)
            else:
                rec["d90_plus"] = round(rec["d90_plus"] + open_amt, 2)

    def _finalize(m: Dict[str, dict], is_client: bool) -> List[dict]:
        res = []
        for rec in m.values():
            rec["solde"] = round(rec["debit"] - rec["credit"], 2) if is_client else round(rec["credit"] - rec["debit"], 2)
            res.append(rec)
        res.sort(key=lambda x: abs(x["solde"]), reverse=True)
        return res

    clients = _finalize(clients_map, True)
    suppliers = _finalize(suppliers_map, False)
    return {
        "ref_date": ref_date.isoformat(),
        "clients": clients,
        "suppliers": suppliers,
        "totals": {
            "clients_solde": round(sum(c["solde"] for c in clients), 2),
            "clients_d90_plus": round(sum(c["d90_plus"] for c in clients), 2),
            "suppliers_solde": round(sum(s["solde"] for s in suppliers), 2),
            "suppliers_d90_plus": round(sum(s["d90_plus"] for s in suppliers), 2),
        },
    }


def compute_general_ledger(db: Session, company_id: int, fiscal_year_id: int, account_prefix: Optional[str] = None) -> List[dict]:
    q = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .order_by(EntryLine.account_num.asc(), JournalEntry.ecriture_date.asc(), JournalEntry.id.asc())
    )
    if account_prefix:
        q = q.filter(EntryLine.account_num.startswith(account_prefix))

    # Indexer les pièces GED liées aux écritures pour accès justificatif 1 clic (Pennylane / MyUnisoft)
    ged_by_entry = {
        g.linked_entry_id: {"id": g.id, "filename": g.filename}
        for g in db.query(GedDocument)
        .filter(GedDocument.company_id == company_id, GedDocument.linked_entry_id.isnot(None))
        .all()
    }

    grouped = defaultdict(list)
    labels = {}
    for line, entry in q.all():
        labels[line.account_num] = line.account_label
        ged_info = ged_by_entry.get(entry.id)
        grouped[line.account_num].append({
            "line_id": line.id,
            "entry_id": entry.id,
            "ecriture_num": entry.ecriture_num,
            "journal_code": entry.journal_code,
            "ecriture_date": str(entry.ecriture_date),
            "piece_ref": entry.piece_ref,
            "line_label": line.line_label,
            "comp_aux_num": line.comp_aux_num,
            "comp_aux_lib": line.comp_aux_lib,
            "debit": line.debit,
            "credit": line.credit,
            "ecriture_let": line.ecriture_let,
            "status": entry.status,
            "ged_doc_id": ged_info["id"] if ged_info else None,
            "ged_filename": ged_info["filename"] if ged_info else None,
        })

    result = []
    for acc_num in sorted(grouped.keys()):
        movs = grouped[acc_num]
        running = 0.0
        for m in movs:
            running = round(running + m["debit"] - m["credit"], 2)
            m["solde_cumule"] = running
        result.append({
            "account_num": acc_num,
            "account_label": labels[acc_num],
            "total_debit": round(sum(m["debit"] for m in movs), 2),
            "total_credit": round(sum(m["credit"] for m in movs), 2),
            "solde_final": running,
            "movements": movs,
        })
    return result


def compute_financial_statements(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")

    balance = compute_trial_balance(db, company_id, fiscal_year_id)

    def sum_prefix(prefixes: List[str], credit_minus_debit: bool = False) -> float:
        total = 0.0
        for r in balance:
            if any(r["account_num"].startswith(p) for p in prefixes):
                total += (r["credit"] - r["debit"]) if credit_minus_debit else (r["debit"] - r["credit"])
        return round(total, 2)

    # Compte de Résultat (PCG 2025 ANC 2022-06 — en liste)
    ca_ventes = sum_prefix(["70"], credit_minus_debit=True)
    subventions = sum_prefix(["74"], credit_minus_debit=True)
    autres_prod_exploit = sum_prefix(["75", "781", "79"], credit_minus_debit=True)
    produits_exploitation = round(ca_ventes + subventions + autres_prod_exploit, 2)

    achats_conso = sum_prefix(["60"], credit_minus_debit=False)
    autres_charges_ext = sum_prefix(["61", "62"], credit_minus_debit=False)
    impots_taxes = sum_prefix(["63"], credit_minus_debit=False)
    charges_personnel = sum_prefix(["64"], credit_minus_debit=False)
    autres_charges_exploit = sum_prefix(["65"], credit_minus_debit=False)
    dotations_amort = sum_prefix(["681"], credit_minus_debit=False)
    charges_exploitation = round(
        achats_conso + autres_charges_ext + impots_taxes + charges_personnel + autres_charges_exploit + dotations_amort,
        2,
    )
    resultat_exploitation = round(produits_exploitation - charges_exploitation, 2)

    produits_financiers = sum_prefix(["76", "786"], credit_minus_debit=True)
    charges_financieres = sum_prefix(["66", "686"], credit_minus_debit=False)
    resultat_financier = round(produits_financiers - charges_financieres, 2)
    resultat_courant = round(resultat_exploitation + resultat_financier, 2)

    produits_exceptionnels = sum_prefix(["77", "787"], credit_minus_debit=True)
    charges_exceptionnelles = sum_prefix(["67", "687"], credit_minus_debit=False)
    resultat_exceptionnel = round(produits_exceptionnels - charges_exceptionnelles, 2)

    impot_benefices = sum_prefix(["69"], credit_minus_debit=False)
    resultat_net = round(resultat_courant + resultat_exceptionnel - impot_benefices, 2)

    # SIG (Soldes Intermédiaires de Gestion)
    valeur_ajoutee = round(ca_ventes - achats_conso - autres_charges_ext, 2)
    ebe = round(valeur_ajoutee + subventions - impots_taxes - charges_personnel, 2)
    caf = round(resultat_net + dotations_amort, 2)

    # Bilan (PCG 2025 — Avant répartition, couverture intégrale classes 1 à 5)
    immo_incorp_brut = sum_prefix(["20"], credit_minus_debit=False)
    immo_corp_brut = sum_prefix(["21", "22", "23"], credit_minus_debit=False)
    immo_fin_brut = sum_prefix(["26", "27"], credit_minus_debit=False)
    amort_incorp = sum_prefix(["280", "290"], credit_minus_debit=True)
    amort_corp = sum_prefix(["281", "291"], credit_minus_debit=True)

    immo_incorp_net = round(immo_incorp_brut - amort_incorp, 2)
    immo_corp_net = round(immo_corp_brut - amort_corp, 2)
    actif_immobilise_net = round(immo_incorp_net + immo_corp_net + immo_fin_brut, 2)

    stocks = max(0.0, sum_prefix(["3"], credit_minus_debit=False))
    net_clients = sum_prefix(["41"], credit_minus_debit=False)
    creances_clients = max(0.0, net_clients)
    clients_crediteurs = max(0.0, -net_clients)

    net_fournisseurs = sum_prefix(["40"], credit_minus_debit=True)
    dettes_fournisseurs = max(0.0, net_fournisseurs)
    fournisseurs_debiteurs = max(0.0, -net_fournisseurs)

    net_social = sum_prefix(["42", "43"], credit_minus_debit=True)
    dettes_sociales = max(0.0, net_social)
    creances_sociales = max(0.0, -net_social)

    # Créances fiscales (TVA déductible, crédit TVA, acomptes IS) vs Dettes fiscales (PAS 442, IS 444, TVA coll/à décaisser, autres impôts 447/448)
    creances_tva_brut = sum_prefix(["4456", "44586"], credit_minus_debit=False)
    dettes_fisc_brut = sum_prefix(["442", "444", "4455", "4457", "44587", "447", "448"], credit_minus_debit=True)
    autres_tiers_net = sum_prefix(["45", "46", "471", "472", "58"], credit_minus_debit=False) - sum_prefix(["455"], credit_minus_debit=False)
    creances_fiscales = round(
        max(0.0, creances_tva_brut)
        + max(0.0, -dettes_fisc_brut)
        + creances_sociales
        + fournisseurs_debiteurs
        + max(0.0, autres_tiers_net),
        2,
    )
    ecart_conv_actif = max(0.0, sum_prefix(["476"], credit_minus_debit=False))
    cca = round(max(0.0, sum_prefix(["486"], credit_minus_debit=False)) + ecart_conv_actif, 2)
    net_treso = sum_prefix(["50", "51", "53"], credit_minus_debit=False)
    tresorerie_actif = max(0.0, net_treso)
    actif_circulant = round(stocks + creances_clients + creances_fiscales + cca + tresorerie_actif, 2)
    total_actif = round(actif_immobilise_net + actif_circulant, 2)

    # Passif
    capital = sum_prefix(["101", "104", "105", "108"], credit_minus_debit=True)
    reserves = sum_prefix(["106"], credit_minus_debit=True)
    report_nouveau = sum_prefix(["11", "12"], credit_minus_debit=True)
    capitaux_propres = round(capital + reserves + report_nouveau + resultat_net, 2)

    provisions = sum_prefix(["15"], credit_minus_debit=True)
    dettes_financieres = sum_prefix(["16", "17", "455"], credit_minus_debit=True)
    dettes_fiscales = round(
        max(0.0, dettes_fisc_brut)
        + max(0.0, -creances_tva_brut)
        + clients_crediteurs
        + max(0.0, -autres_tiers_net),
        2,
    )
    ecart_conv_passif = max(0.0, sum_prefix(["477"], credit_minus_debit=True))
    pca = round(max(0.0, sum_prefix(["487"], credit_minus_debit=True)) + ecart_conv_passif, 2)
    decouvert_banque = max(0.0, -net_treso)
    total_dettes = round(dettes_financieres + dettes_fournisseurs + dettes_sociales + dettes_fiscales + pca + decouvert_banque, 2)
    total_passif = round(capitaux_propres + provisions + total_dettes, 2)

    # Dual-Ledger IFRS (retraitements simulés IFRS 16 + présentation IAS 1)
    loyers_annuels = sum_prefix(["6132"], credit_minus_debit=False)
    ifrs16_rou_asset = round(loyers_annuels * 2.4, 2)  # Droit d'utilisation estimé 3 ans actualisé
    ifrs16_lease_liability = ifrs16_rou_asset
    ifrs_ebitda = round(ebe + loyers_annuels, 2)
    ifrs_operating_profit = round(resultat_exploitation + resultat_exceptionnel, 2)  # IAS 1 interdit la rubrique "exceptionnel"

    return {
        "fiscal_year": {
            "id": fy.id,
            "label": fy.label,
            "millesime": fy.millesime,
            "pcg_version": fy.pcg_version,
            "start_date": str(fy.start_date),
            "end_date": str(fy.end_date),
        },
        "bilan": {
            "actif": {
                "immobilisations_incorporelles": {"brut": immo_incorp_brut, "amort": amort_incorp, "net": immo_incorp_net},
                "immobilisations_corporelles": {"brut": immo_corp_brut, "amort": amort_corp, "net": immo_corp_net},
                "immobilisations_financieres": {"brut": immo_fin_brut, "amort": 0.0, "net": immo_fin_brut},
                "total_actif_immobilise": actif_immobilise_net,
                "stocks": stocks,
                "creances_clients": creances_clients,
                "creances_fiscales_sociales": creances_fiscales,
                "charges_constatees_avance": cca,
                "disponibilites": tresorerie_actif,
                "total_actif_circulant": actif_circulant,
                "total_actif": total_actif,
            },
            "passif": {
                "capital_social": capital,
                "reserves": reserves,
                "report_a_nouveau": report_nouveau,
                "resultat_exercice": resultat_net,
                "total_capitaux_propres": capitaux_propres,
                "provisions_risques_charges": provisions,
                "dettes_financieres": dettes_financieres,
                "dettes_fournisseurs": dettes_fournisseurs,
                "dettes_sociales": dettes_sociales,
                "dettes_fiscales": dettes_fiscales,
                "produits_constates_avance": pca,
                "concours_bancaires": decouvert_banque,
                "total_dettes": total_dettes,
                "total_passif": total_passif,
            },
            "ecart_equilibre": round(total_actif - total_passif, 2),
        },
        "compte_de_resultat": {
            "chiffre_affaires": ca_ventes,
            "subventions_exploitation": subventions,
            "autres_produits_exploitation": autres_prod_exploit,
            "total_produits_exploitation": produits_exploitation,
            "achats_consommes": achats_conso,
            "autres_achats_charges_externes": autres_charges_ext,
            "impots_taxes": impots_taxes,
            "charges_personnel": charges_personnel,
            "autres_charges_exploitation": autres_charges_exploit,
            "dotations_amortissements": dotations_amort,
            "total_charges_exploitation": charges_exploitation,
            "resultat_exploitation": resultat_exploitation,
            "produits_financiers": produits_financiers,
            "charges_financieres": charges_financieres,
            "resultat_financier": resultat_financier,
            "resultat_courant_avant_impots": resultat_courant,
            "produits_exceptionnels": produits_exceptionnels,
            "charges_exceptionnelles": charges_exceptionnelles,
            "resultat_exceptionnel": resultat_exceptionnel,
            "impot_sur_benefices": impot_benefices,
            "resultat_net": resultat_net,
        },
        "sig": {
            "chiffre_affaires": ca_ventes,
            "valeur_ajoutee": valeur_ajoutee,
            "ebe": ebe,
            "resultat_exploitation": resultat_exploitation,
            "resultat_courant": resultat_courant,
            "resultat_net": resultat_net,
            "caf": caf,
            "taux_marge_ebe": round((ebe / ca_ventes) * 100, 1) if ca_ventes > 0 else 0.0,
        },
        "ifrs_dual_ledger": {
            "standard": "IFRS / IAS 1 & IFRS 16 (Vue parallèle automatique)",
            "revenue_ifrs15": ca_ventes,
            "ebitda_ifrs16": ifrs_ebitda,
            "ebit_ias1": ifrs_operating_profit,
            "net_income_ifrs": resultat_net,
            "right_of_use_asset_ifrs16": ifrs16_rou_asset,
            "lease_liability_ifrs16": ifrs16_lease_liability,
            "total_assets_ifrs": round(total_actif + ifrs16_rou_asset, 2),
            "total_equity_ifrs": capitaux_propres,
            "reclassifications": [
                {
                    "rule": "IAS 1 — Suppression du résultat exceptionnel",
                    "impact": resultat_exceptionnel,
                    "detail": "Reclassement des produits/charges exceptionnels en Résultat Opérationnel (EBIT).",
                },
                {
                    "rule": "IFRS 16 — Activation des contrats de location immobilière (6132)",
                    "impact": ifrs16_rou_asset,
                    "detail": "Reconnaissance d'un Droit d'Utilisation (Actif) et d'une Dette locative (Passif) + amélioration EBITDA.",
                },
            ],
        },
    }


def update_open_entry(db: Session, company_id: int, entry_id: int, data: JournalEntryCreate) -> JournalEntry:
    entry = _lock_entry(db, company_id, entry_id)
    if entry.status == "VALIDE":
        raise HTTPException(
            status_code=400,
            detail="Intangibilité PAF/FEC : une écriture validée ne peut plus être modifiée (passez une contre-passation).",
        )
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : modification interdite.")
    if fy:
        _check_entry_date(fy, data.ecriture_date)
    for check_dt in {entry.ecriture_date, data.ecriture_date}:
        locked = (
            db.query(TvaPeriodLock)
            .filter(
                TvaPeriodLock.company_id == company_id,
                TvaPeriodLock.fiscal_year_id == entry.fiscal_year_id,
                TvaPeriodLock.start_date <= check_dt,
                TvaPeriodLock.end_date >= check_dt,
            )
            .first()
        )
        if locked:
            raise HTTPException(
                status_code=400,
                detail=f"Période de TVA {locked.period_code} verrouillée : modification interdite.",
            )

    total_debit = round(sum(line.debit for line in data.lines), 2)
    total_credit = round(sum(line.credit for line in data.lines), 2)
    if abs(total_debit - total_credit) > 0.009 or total_debit <= 0:
        raise HTTPException(status_code=400, detail="Écriture déséquilibrée ou montant nul.")

    if fy and fy.millesime >= 2025:
        for l in data.lines:
            if l.account_num.startswith("79"):
                raise HTTPException(
                    status_code=400,
                    detail="Conformité PCG 2025 (ANC 2022-06) : les comptes 79x sont supprimés dès 2025.",
                )

    accounts_map = {a.number: a for a in db.query(Account).filter(Account.company_id == company_id).all()}
    entry.ecriture_date = data.ecriture_date
    entry.piece_ref = data.piece_ref
    entry.piece_date = data.piece_date or data.ecriture_date
    entry.label = data.label

    # Replace lines cleanly
    db.query(EntryLine).filter(EntryLine.entry_id == entry.id).delete()
    for l in data.lines:
        acc = accounts_map.get(l.account_num)
        acc_label = l.account_label or (acc.label if acc else f"Compte {l.account_num}")
        db.add(
            EntryLine(
                entry_id=entry.id,
                account_num=l.account_num,
                account_label=acc_label,
                comp_aux_num=l.comp_aux_num,
                comp_aux_lib=l.comp_aux_lib,
                line_label=l.line_label,
                debit=round(l.debit, 2),
                credit=round(l.credit, 2),
                montant_devise=l.montant_devise,
                idevise=l.idevise,
                tva_rate=l.tva_rate,
            )
        )
    db.commit()
    db.refresh(entry)
    return entry


def delete_open_entry(db: Session, company_id: int, entry_id: int) -> dict:
    entry = _lock_entry(db, company_id, entry_id)
    if entry.status == "VALIDE":
        raise HTTPException(
            status_code=400,
            detail="Intangibilité PAF/FEC : une écriture validée ne peut pas être supprimée.",
        )
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : suppression interdite.")
    locked = (
        db.query(TvaPeriodLock)
        .filter(
            TvaPeriodLock.company_id == company_id,
            TvaPeriodLock.fiscal_year_id == entry.fiscal_year_id,
            TvaPeriodLock.start_date <= entry.ecriture_date,
            TvaPeriodLock.end_date >= entry.ecriture_date,
        )
        .first()
    )
    if locked:
        raise HTTPException(
            status_code=400,
            detail=f"Période de TVA {locked.period_code} verrouillée : suppression interdite.",
        )
    num = entry.ecriture_num
    db.delete(entry)
    db.commit()
    return {"deleted": True, "ecriture_num": num}
