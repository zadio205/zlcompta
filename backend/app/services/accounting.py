import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional
from fastapi import HTTPException
from sqlalchemy import Integer, cast, func, or_, select
from sqlalchemy.orm import Session, lazyload
from ..auth.context import may_validate, require_validation_right
from ..database import fold_text, take_write_lock
from ..pcg_data import DEFAULT_JOURNALS
from ..models import Account, CommercialDoc, EntryLine, FacturXInvoice, FiscalYear, GedDocument, Journal, JournalEntry, PurchaseInvoice, ThirdParty, entry_version
from ..schemas import GuidedInvoiceCreate, JournalEntryCreate
from .paf import EVENT_RENUMBERING, EVENT_VALIDATION, append_audit_block, append_audit_blocks, entry_seal_payload
from .tva import find_vat_lock, is_vat_neutral

# Le règlement ANC 2022-06 (comptes 79 supprimés) vise les exercices ouverts à partir de cette date
PCG_2025_START = date(2025, 1, 1)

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


def _draft_num(entry: JournalEntry) -> str:
    """Numéro provisoire : la suite définitive n'avance qu'à la validation."""
    return f"{entry.journal_code}-{DRAFT_NUM_MARK}-{entry.id:05d}"


def infer_account_meta(number: str) -> tuple[int, str]:
    """Classe et catégorie d'un compte créé automatiquement."""
    digits = re.sub(r"\D", "", number)
    cls = int(digits[0]) if digits else 4
    return cls, {1: "CAPITAUX", 2: "IMMOBILISATIONS", 3: "STOCKS", 4: "TIERS", 5: "TRESORERIE", 6: "CHARGES", 7: "PRODUITS"}.get(cls, "AUTRE")


ACCOUNT_NUMBER = re.compile(r"[1-9][0-9A-Za-z]{2,19}")


def _book_accounts(db: Session, company_id: int, lines, create_missing: bool) -> Dict[str, Account]:
    """
    Comptes des lignes, tous présents au plan comptable du dossier.

    Les écritures calculées par l'application créent ceux qui manquent. Dans une saisie, humaine ou de l'IA, un compte
    inconnu est d'abord une faute de frappe : elle est refusée.
    """
    for line in lines:
        line.account_num = (line.account_num or "").strip()
        if not ACCOUNT_NUMBER.fullmatch(line.account_num):
            raise HTTPException(
                status_code=400, detail=f"Numéro de compte invalide : « {line.account_num} ». Il commence par 1 à 9 et compte 3 à 20 caractères."
            )
        if _cents(line.debit) and _cents(line.credit):
            raise HTTPException(status_code=400, detail=f"Compte {line.account_num} : une ligne se passe au débit ou au crédit, pas aux deux.")
    accounts = {a.number: a for a in db.query(Account).filter(Account.company_id == company_id)}
    missing = {l.account_num: l.account_label for l in lines if l.account_num not in accounts}
    if missing and not create_missing:
        raise HTTPException(
            status_code=400, detail=f"Compte absent du plan comptable : {', '.join(sorted(missing))}. Corrigez le numéro ou créez le compte."
        )
    for number, label in missing.items():
        cls, category = infer_account_meta(number)
        account = Account(company_id=company_id, number=number, label=label or f"Compte {number}", account_class=cls, category=category)
        db.add(account)
        accounts[number] = account
    if missing:
        db.flush()
    return accounts


def _book_journal(db: Session, company_id: int, code: str) -> Journal:
    """Journal du dossier. Ceux du plan standard sont ajoutés à un dossier repris qui ne les a pas."""
    code = (code or "").strip().upper()
    journal = db.query(Journal).filter(Journal.company_id == company_id, func.upper(Journal.code) == code).first()
    if journal:
        return journal
    standard = next(((c, label, kind) for c, label, kind in DEFAULT_JOURNALS if c == code), None)
    if not standard:
        raise HTTPException(status_code=400, detail=f"Le journal « {code} » n'existe pas dans ce dossier. Créez-le ou choisissez-en un autre.")
    journal = Journal(company_id=company_id, code=standard[0], label=standard[1], journal_type=standard[2])
    db.add(journal)
    db.flush()
    return journal


def _ensure_acc_exists(db: Session, company_id: int, number: str, label: str, category: str = "TIERS") -> None:
    if not db.query(Account).filter(Account.company_id == company_id, Account.number == number).first():
        cls = int(number[0]) if number and number[0].isdigit() else 4
        db.add(Account(company_id=company_id, number=number, label=label, account_class=cls, category=category))
        db.flush()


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


def _refuse_locked_vat_period(db: Session, fy: FiscalYear, day: date, lines, refusal: str) -> None:
    """Protège une TVA déjà déclarée. Les écritures d'inventaire, qui n'y changent rien, restent possibles."""
    lock = find_vat_lock(db, fy.company_id, fy.id, day)
    if lock and not is_vat_neutral(lines):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Période de TVA {lock.period_code} verrouillée ({lock.start_date:%d/%m/%Y} au {lock.end_date:%d/%m/%Y}) : "
                f"{refusal} pour une facture, un règlement ou un compte de TVA."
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


def _cents(amount: Optional[float]) -> int:
    """Montant tel qu'il est enregistré (au centime), en centimes entiers : une somme exacte, sans reste flottant."""
    return round(round(amount or 0.0, 2) * 100)


def _check_balanced(lines, *, name: str = "Écriture") -> None:
    """Contrôle l'équilibre des montants enregistrés, au centime près, et non des montants saisis avant arrondi."""
    if len(lines) < 2:
        raise HTTPException(status_code=400, detail="Une écriture doit contenir au moins 2 lignes.")
    if any(_cents(l.debit) < 0 or _cents(l.credit) < 0 for l in lines):
        raise HTTPException(status_code=400, detail="Les montants débit/crédit ne peuvent pas être négatifs.")
    debit, credit = sum(_cents(l.debit) for l in lines), sum(_cents(l.credit) for l in lines)
    if debit != credit:
        detail = f"{name} déséquilibrée : Débit ({debit / 100:.2f} €) ≠ Crédit ({credit / 100:.2f} €)."
        if any(abs((v or 0.0) - round(v or 0.0, 2)) > 1e-6 for l in lines for v in (l.debit, l.credit)):
            detail += " Saisissez des montants au centime : chaque ligne est arrondie."
        raise HTTPException(status_code=400, detail=detail)
    if debit <= 0:
        raise HTTPException(status_code=400, detail=f"{name} : le montant total doit être positif.")


def _finalize_entry(db: Session, entry: JournalEntry, fy: FiscalYear) -> None:
    """Valide une écriture déjà enregistrée en brouillard : équilibre, numéro définitif, scellement."""
    _check_balanced(entry.lines, name=f"Écriture {entry.ecriture_num}")
    entry.ecriture_num = _assign_definitive_num(db, entry, fy)
    entry.status = "VALIDE"
    entry.valid_date = date.today()  # jour de la validation, jamais la date de l'écriture
    db.flush()
    _seal_entry(db, entry)


def _seal_entry(db: Session, entry: JournalEntry) -> None:
    """Scelle l'écriture validée, lignes comprises, dans la piste d'audit."""
    block = append_audit_block(
        db,
        company_id=entry.company_id,
        event_type=EVENT_VALIDATION,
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


def _refuse_outdated(entry: JournalEntry, expected_version: Optional[str]) -> None:
    """Refuse d'agir sur une écriture qu'un collègue a modifiée depuis son affichage. À appeler après `_lock_entry`."""
    if expected_version and entry.version != expected_version:
        raise HTTPException(
            status_code=409,
            detail=f"L'écriture {entry.ecriture_num} a été modifiée entre-temps, par un collègue ou dans une autre fenêtre. Rien n'a été enregistré.",
        )


def create_journal_entry(
    db: Session, company_id: int, data: JournalEntryCreate, *, commit: bool = True, ignore_vat_lock: bool = False,
    create_missing_accounts: bool = True,
) -> JournalEntry:
    """
    Avec `commit=False`, l'appelant enregistre lui-même l'écriture et ce qui en dépend, en une seule fois.

    `ignore_vat_lock` est réservé aux écritures calculées par l'application qui reprennent une TVA déjà déclarée sans la
    changer : à-nouveaux de clôture et liquidation de TVA.
    """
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

    if not ignore_vat_lock:
        _refuse_locked_vat_period(db, fy, data.ecriture_date, data.lines, "saisie interdite")

    _check_balanced(data.lines)

    journal = _book_journal(db, company_id, data.journal_code)
    accounts_map = _book_accounts(db, company_id, data.lines, create_missing_accounts)

    # Check PCG 2025 ANC 2022-06 rule on deprecated 79x accounts
    if fy.start_date >= PCG_2025_START:
        for l in data.lines:
            if l.account_num.startswith("79"):
                raise HTTPException(
                    status_code=400,
                    detail="Conformité PCG 2025 (ANC 2022-06) : les comptes 79x (transferts de charges) sont supprimés dès le millésime 2025. Utilisez 649000 ou 708000.",
                )

    entry = JournalEntry(
        company_id=company_id,
        fiscal_year_id=fy.id,
        journal_code=journal.code,
        journal_label=journal.label,
        ecriture_num="",
        ecriture_date=data.ecriture_date,
        piece_ref=data.piece_ref,
        piece_date=data.piece_date or data.ecriture_date,
        label=data.label,
        status="OUVERTE",
        source=data.source,
    )
    db.add(entry)
    db.flush()
    entry.ecriture_num = _draft_num(entry)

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

    db.flush()
    if data.validate_immediately and may_validate():  # sinon l'écriture reste en brouillard, à valider par qui en a le droit
        db.refresh(entry, ["lines"])
        _finalize_entry(db, entry, fy)

    db.commit() if commit else db.flush()
    db.refresh(entry)
    return entry


def validate_entry(
    db: Session, company_id: int, entry_id: int, *, commit: bool = True, expected_version: Optional[str] = None
) -> JournalEntry:
    entry = _lock_entry(db, company_id, entry_id)
    require_validation_right("Validation d'une écriture")
    if entry.status == "VALIDE":
        return entry
    _refuse_outdated(entry, expected_version)
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id, FiscalYear.company_id == company_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : validation interdite.")
    if fy:
        _check_entry_date(fy, entry.ecriture_date)
    # Une période de TVA verrouillée n'empêche pas de valider : figer un brouillard ne change pas ce qui est déclaré
    _finalize_entry(db, entry, fy)
    db.commit() if commit else db.flush()
    db.refresh(entry)
    return entry


def validate_all_open_entries(db: Session, fy: FiscalYear) -> int:
    """
    Valide d'un bloc tous les brouillards d'un exercice, sans enregistrer : la clôture le fait elle-même. Même résultat
    que `validate_entry` sur chacun, par ordre de date, mais avec quelques requêtes au lieu de plusieurs par écriture :
    le verrou d'écriture de la base n'est tenu que quelques secondes, même sur un gros dossier.
    """
    require_validation_right("Clôture de l'exercice")
    take_write_lock(db, fy.company_id)
    entries = (
        db.query(JournalEntry)
        .filter(JournalEntry.company_id == fy.company_id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.status != "VALIDE")
        .order_by(JournalEntry.ecriture_date.asc(), JournalEntry.id.asc())
        .populate_existing()
        .all()
    )
    if not entries:
        return 0
    used: Dict[str, set] = defaultdict(set)
    last: Dict[str, int] = defaultdict(int)
    for journal, num in db.query(JournalEntry.journal_code, JournalEntry.ecriture_num).filter(
        JournalEntry.company_id == fy.company_id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.status == "VALIDE"
    ):
        used[journal].add(num)
        rank = re.match(re.escape(f"{journal}-{fy.millesime}-") + r"(\d+)", num or "")
        last[journal] = max(last[journal], int(rank.group(1)) if rank else 0)

    today = date.today()
    seals = []
    for entry in entries:
        _check_entry_date(fy, entry.ecriture_date)
        _check_balanced(entry.lines, name=f"Écriture {entry.ecriture_num}")
        journal, prefix = entry.journal_code, _definitive_prefix(entry, fy)
        # Brouillard d'une ancienne version, déjà au format définitif : son numéro est gardé s'il est libre
        kept = re.fullmatch(re.escape(prefix) + r"(\d{5,})", entry.ecriture_num or "")
        if kept and entry.ecriture_num not in used[journal]:
            last[journal] = max(last[journal], int(kept.group(1)))
        else:
            last[journal] += 1
            entry.ecriture_num = f"{prefix}{last[journal]:05d}"
        used[journal].add(entry.ecriture_num)
        entry.status = "VALIDE"
        entry.valid_date = today
        seals.append((entry.ecriture_num, entry_seal_payload(db, entry, entry.lines)))
    for entry, block in zip(entries, append_audit_blocks(db, fy.company_id, EVENT_VALIDATION, seals)):
        entry.paf_hash = block.block_hash
    db.flush()
    return len(entries)


def extourne_entry(
    db: Session,
    company_id: int,
    entry_id: int,
    extourne_date: date,
    validate_immediately: bool = False,
) -> JournalEntry:
    """Passe une écriture d'extourne (contre-passation exacte débit <-> crédit) pour corriger une écriture validée."""
    take_write_lock(db, company_id)  # deux demandes simultanées ne doivent pas l'extourner deux fois
    orig = (
        db.query(JournalEntry)
        .filter(JournalEntry.id == entry_id, JournalEntry.company_id == company_id)
        .first()
    )
    if not orig:
        raise HTTPException(status_code=404, detail="Écriture introuvable.")
    if not orig.lines:
        raise HTTPException(status_code=400, detail="Écriture sans lignes comptables.")
    if orig.status != "VALIDE":
        raise HTTPException(status_code=400, detail="Écriture en brouillard : modifiez-la ou supprimez-la, l'extourne corrige une écriture validée.")
    done = db.query(JournalEntry).filter(JournalEntry.company_id == company_id, JournalEntry.reversal_of_id == orig.id).first()
    if done:
        raise HTTPException(status_code=400, detail=f"L'écriture {orig.ecriture_num} est déjà extournée par {done.ecriture_num}.")
    if extourne_date < orig.ecriture_date:
        raise HTTPException(
            status_code=400,
            detail=f"La date d'extourne ({extourne_date}) doit être ≥ à la date de l'écriture d'origine ({orig.ecriture_date}).",
        )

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
    if not target_fy or target_fy.is_closed:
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
    entry = create_journal_entry(db, company_id, payload, commit=False)
    entry.reversal_of_id = orig.id
    db.commit()
    db.refresh(entry)
    return entry


def vat_amount(amount_ht: float, rate: float) -> float:
    """TVA au centime, demi-centime arrondi vers le haut, calculée en décimal : 1,00 € à 5,5 % fait toujours 0,06 €."""
    exact = Decimal(str(amount_ht)) * Decimal(str(rate)) / 100
    return float(exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def create_guided_invoice_entry(db: Session, company_id: int, data: GuidedInvoiceCreate, *, commit: bool = True) -> JournalEntry:
    amount_ht = round(data.amount_ht, 2)
    tva_amount = vat_amount(amount_ht, data.tva_rate)
    ttc = round(amount_ht + tva_amount, 2)
    lines = []
    if data.operation_type == "ACHAT":
        journal_code = "AC"
        lines.append({
            "account_num": data.base_account,
            "line_label": data.description,
            "debit": amount_ht,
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
        supplier_acc = "404000" if data.base_account.startswith("2") else "401000"
        if supplier_acc == "404000":
            _ensure_acc_exists(db, company_id, "404000", "Fournisseurs d'immobilisations", "TIERS")
        lines.append({
            "account_num": supplier_acc,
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
            "credit": amount_ht,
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
    return create_journal_entry(db, company_id, payload, commit=commit)


def _refuse_closed_lettrage(db: Session, lines: List[EntryLine]) -> None:
    """Le lettrage figure dans le FEC : celui d'un exercice clôturé ne change plus."""
    closed = (
        db.query(FiscalYear.label)
        .join(JournalEntry, JournalEntry.fiscal_year_id == FiscalYear.id)
        .filter(JournalEntry.id.in_({l.entry_id for l in lines}), FiscalYear.is_closed.is_(True))
        .first()
    )
    if closed:
        raise HTTPException(status_code=400, detail=f"{closed[0]} est clôturé : son lettrage ne peut plus être modifié.")


def _lettrage_group(db: Session, company_id: int, line: EntryLine) -> List[EntryLine]:
    """
    Lignes lettrées avec celle-ci. D'anciens lettrages et des FEC importés réutilisent un même code pour des tiers ou
    des années différents : seules celles du même compte, du même tiers et du même exercice sont liées.
    """
    code = line.ecriture_let
    q = (
        db.query(EntryLine)
        .join(JournalEntry)
        .filter(JournalEntry.company_id == company_id, EntryLine.account_num == line.account_num, EntryLine.ecriture_let == code)
    )
    if not (code[:1] == "L" and code[1:].isdigit()):
        q = q.filter(JournalEntry.fiscal_year_id == line.entry.fiscal_year_id)
    rows = q.all()
    same_party = [l for l in rows if (l.comp_aux_num or "") == (line.comp_aux_num or "")]
    if abs(sum((l.debit or 0.0) - (l.credit or 0.0) for l in same_party)) < 0.01:
        return same_party
    return rows


def release_lettrage(db: Session, company_id: int, lines: List[EntryLine], *, together: bool = False) -> None:
    """
    Délettre les groupes de ces lignes, qui vont disparaître ou changer : sinon l'autre côté paraîtrait encore soldé.

    Avec `together`, un groupe entièrement compris dans ces lignes reste lettré.
    """
    ids = {l.id for l in lines}
    for line in lines:
        if not line.ecriture_let:
            continue
        group = _lettrage_group(db, company_id, line)
        if together and ids.issuperset(l.id for l in group):
            continue
        _refuse_closed_lettrage(db, group)
        for l in group:
            l.ecriture_let, l.date_let = "", None
        db.flush()


def _line_key(l) -> tuple:
    """Ce qui doit rester identique pour qu'une ligne modifiée garde son lettrage et son pointage."""
    return l.account_num, l.comp_aux_num or "", round(l.debit or 0.0, 2), round(l.credit or 0.0, 2)


def apply_lettrage(db: Session, company_id: int, line_ids: List[int], letter_code: Optional[str] = None, *, commit: bool = True) -> dict:
    """Avec `commit=False`, l'appelant enregistre lui-même le lettrage avec l'écriture qui le permet."""
    take_write_lock(db, company_id)  # une des écritures peut être en cours de suppression
    rows_check = (
        db.query(EntryLine, FiscalYear)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .join(FiscalYear, JournalEntry.fiscal_year_id == FiscalYear.id)
        .filter(JournalEntry.company_id == company_id, EntryLine.id.in_(line_ids))
        .all()
    )
    lines = [ln for ln, _ in rows_check]
    if any(fy.is_closed for _, fy in rows_check):
        raise HTTPException(status_code=400, detail="Exercice clôturé : lettrage interdit.")
    if len(lines) < 2:
        raise HTTPException(status_code=400, detail="Sélectionnez au moins 2 lignes à lettrer.")
    accounts = {l.account_num for l in lines}
    if len(accounts) > 1:
        raise HTTPException(status_code=400, detail="Toutes les lignes lettrées doivent appartenir au même compte.")
    if len({l.comp_aux_num for l in lines if l.comp_aux_num}) > 1:
        raise HTTPException(status_code=400, detail="Les lignes à lettrer doivent appartenir au même tiers.")
    _refuse_closed_lettrage(db, lines)
    if any(l.ecriture_let for l in lines):
        raise HTTPException(status_code=400, detail="Une des lignes est déjà lettrée : délettrez-la d'abord.")
    total_d = round(sum(l.debit for l in lines), 2)
    total_c = round(sum(l.credit for l in lines), 2)
    if abs(total_d - total_c) > 0.009:
        raise HTTPException(
            status_code=400,
            detail=f"Lettrage déséquilibré : Débit {total_d:.2f} € ≠ Crédit {total_c:.2f} €.",
        )
    code = letter_code or f"L{min(l.id for l in lines):03d}"
    if letter_code and (
        db.query(EntryLine.id)
        .join(JournalEntry)
        .filter(
            JournalEntry.company_id == company_id,
            EntryLine.account_num == lines[0].account_num,
            EntryLine.ecriture_let == letter_code,
        )
        .first()
    ):
        raise HTTPException(status_code=400, detail=f"Le code de lettrage {letter_code} est déjà utilisé sur ce compte.")
    today = date.today()
    for l in lines:
        l.ecriture_let = code
        l.date_let = today
    db.commit() if commit else db.flush()
    return {"letter_code": code, "date_let": str(today), "matched_lines": len(lines), "amount": total_d}


def unlettrage_lines(
    db: Session,
    company_id: int,
    line_ids: Optional[List[int]] = None,
    letter_code: Optional[str] = None,
) -> dict:
    """Délettre le groupe des lignes sélectionnées, ou celui d'un code de lettrage."""
    take_write_lock(db, company_id)
    q = db.query(EntryLine).join(JournalEntry).filter(JournalEntry.company_id == company_id, EntryLine.ecriture_let != "")
    if line_ids:
        selected = q.filter(EntryLine.id.in_(line_ids)).all()
        if not selected:
            raise HTTPException(status_code=400, detail="Aucune ligne lettrée dans la sélection.")
    elif letter_code:
        selected = q.filter(EntryLine.ecriture_let == letter_code).all()
        if not selected:
            raise HTTPException(status_code=404, detail="Aucune ligne lettrée trouvée.")
    else:
        raise HTTPException(status_code=400, detail="Précisez un code de lettrage ou des lignes à délettrer.")

    rows: Dict[int, EntryLine] = {}
    groups = 0
    for line in selected:
        if line.id not in rows:
            groups += 1
            rows.update({l.id: l for l in _lettrage_group(db, company_id, line)})
    if letter_code and not line_ids and groups > 1:
        raise HTTPException(
            status_code=400,
            detail=f"Le code {letter_code} sert à {groups} lettrages différents : sélectionnez une ligne de celui à défaire.",
        )
    _refuse_closed_lettrage(db, list(rows.values()))
    for l in rows.values():
        l.ecriture_let = ""
        l.date_let = None
    db.commit()
    return {"unmatched_lines": len(rows), "letter_code": letter_code}


def _detect_balance_anomaly(account_num: str, solde_net: float) -> Optional[str]:
    if abs(solde_net) < 0.01:
        return None
    if account_num.startswith("471"):
        return "Compte d'attente 471 non soldé"
    if account_num.startswith("472"):
        return "Compte transitoire 472 non soldé"
    if account_num.startswith("58"):
        return "Compte de virements internes 58 non soldé"
    if account_num.startswith("455") and solde_net > 0:
        return "Compte courant associé débiteur (interdit SARL/SAS, art. L.223-21 / L.225-43 C.com)"
    if account_num.startswith("512") and solde_net < 0:
        return "Solde bancaire créditeur (découvert)"
    if account_num.startswith("411") and solde_net < 0:
        return "Compte client créditeur (avoir ou trop-perçu)"
    if account_num.startswith("401") and solde_net > 0:
        return "Compte fournisseur débiteur (acompte ou doublon)"
    if account_num.startswith("53") and solde_net < 0:
        return "Caisse créditrice (anomalie grave)"
    return None


def account_totals(db: Session, company_id: int, fiscal_year_id: int) -> Dict[str, dict]:
    """Débit, crédit et libellé de chaque compte mouvementé, additionnés par la base (un FEC de 10 000 écritures reste rapide)."""
    rows = (
        db.query(
            EntryLine.account_num,
            func.min(EntryLine.account_label),
            func.coalesce(func.sum(EntryLine.debit), 0.0),
            func.coalesce(func.sum(EntryLine.credit), 0.0),
        )
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id)
        .group_by(EntryLine.account_num)
        .all()
    )
    return {num: {"label": label, "debit": round(d, 2), "credit": round(c, 2)} for num, label, d, c in rows}


def opening_totals(db: Session, company_id: int, fiscal_year_id: int) -> Dict[str, tuple]:
    """Débit et crédit passés par le journal d'à-nouveaux, par compte : la situation à l'ouverture de l'exercice."""
    rows = (
        db.query(EntryLine.account_num, func.coalesce(func.sum(EntryLine.debit), 0.0), func.coalesce(func.sum(EntryLine.credit), 0.0))
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            func.upper(JournalEntry.journal_code).in_(("AN", "RAN")),
        )
        .group_by(EntryLine.account_num)
        .all()
    )
    return {num: (round(d, 2), round(c, 2)) for num, d, c in rows}


def compute_liasse_balance(db: Session, company_id: int, fiscal_year_id: int) -> List[dict]:
    """Balance avec l'ouverture de chaque compte, pour les tableaux de mouvements de la liasse (2054, 2055, 2056, 2033-C, 2033-D)."""
    opening = opening_totals(db, company_id, fiscal_year_id)
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    for row in balance:
        row["opening_debit"], row["opening_credit"] = opening.get(row["account_num"], (0.0, 0.0))
    return balance


def compute_trial_balance(db: Session, company_id: int, fiscal_year_id: int) -> List[dict]:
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
            n1_soldes = {
                num: round(t["debit"] - t["credit"], 2)
                for num, t in account_totals(db, company_id, prev_fy.id).items()
            }

    agg: Dict[str, dict] = {}
    for num, t in account_totals(db, company_id, fiscal_year_id).items():
        acc = accounts_map.get(num)
        agg[num] = {
            "account_num": num,
            "account_label": acc.label if acc else t["label"],
            "account_class": int(num[0]) if num and num[0].isdigit() else 0,
            "category": acc.category if acc else "AUTRE",
            "ifrs_code": acc.ifrs_code if acc else None,
            "ifrs_label": acc.ifrs_label if acc else None,
            "debit": t["debit"],
            "credit": t["credit"],
        }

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
    """
    Balance auxiliaire 411/401 + Balance Âgée (Non échu, 0-30j, 31-60j, 61-90j, >90j), en jours de retard sur l'échéance.

    Échéance d'une facture : celle de la facture liée, sinon la date de pièce plus le délai du tiers (30 jours par défaut,
    art. L441-10 du Code de commerce). Un règlement, un avoir ou un à-nouveau non lettré garde sa propre date.
    """
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    ref_date = min(date.today(), fy.end_date) if fy else date.today()

    q = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .options(lazyload(JournalEntry.lines))
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            EntryLine.account_num.like("40%") | EntryLine.account_num.like("41%"),
        )
        .all()
    )

    due_dates: Dict[int, date] = {}
    for model in (FacturXInvoice, CommercialDoc, PurchaseInvoice):
        linked = db.query(model.linked_entry_id, model.due_date).filter(model.company_id == company_id, model.linked_entry_id.is_not(None))
        due_dates.update(linked.all())
    terms = {
        (kind, (code or "").strip().upper()): 30 if days is None else days
        for kind, code, days in db.query(ThirdParty.party_type, ThirdParty.code_aux, ThirdParty.payment_terms_days).filter(ThirdParty.company_id == company_id)
    }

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
            due = entry.piece_date or entry.ecriture_date
            if open_amt > 0 and (entry.journal_code or "").upper() not in ("AN", "RAN"):
                delay = terms.get(("CLIENT" if is_client else "FOURNISSEUR", (line.comp_aux_num or "").strip().upper()), 30)
                due = due_dates.get(entry.id) or due + timedelta(days=delay)
            age = (ref_date - due).days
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


def _like(text_value: str) -> str:
    escaped = re.sub(r"([\\%_])", r"\\\1", fold_text(text_value).strip())
    return f"%{escaped}%"


def _entry_filters(company_id: int, fiscal_year_id: int, journal_code: str = "", month: str = "", status: str = "", search: str = "") -> list:
    where = [JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id]
    if journal_code:
        where.append(JournalEntry.journal_code == journal_code)
    if month:
        where.append(func.strftime("%Y-%m", JournalEntry.ecriture_date) == month)
    if status:
        where.append(JournalEntry.status == "VALIDE" if status == "VALIDE" else JournalEntry.status != "VALIDE")
    if search.strip():
        head = JournalEntry.ecriture_num + " " + func.coalesce(JournalEntry.piece_ref, "") + " " + func.coalesce(JournalEntry.label, "")
        line = EntryLine.account_num + " " + func.coalesce(EntryLine.comp_aux_num, "") + " " + func.coalesce(EntryLine.line_label, "")
        found = [func.fold_text(head).like(_like(search), escape="\\"), func.fold_text(line).like(_like(search), escape="\\")]
        amount = re.sub(r"[\s\u202f€]", "", search).replace(",", ".")
        if re.fullmatch(r"\d+(\.\d*)?", amount):  # « 1 200,50 » comme il est affiché
            found.append(func.printf("%.2f", EntryLine.debit + EntryLine.credit).like(f"%{amount}%"))
        lines = select(EntryLine.entry_id).join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        lines = lines.where(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id, or_(*found[1:]))
        where.append(or_(found[0], JournalEntry.id.in_(lines)))
    return where


def entries_page(db: Session, company_id: int, fiscal_year_id: int, *, limit: int, **filters) -> dict:
    """Les premières écritures d'une recherche, et de quoi afficher les totaux sans lire le reste."""
    where = _entry_filters(company_id, fiscal_year_id, **filters)
    year = _entry_filters(company_id, fiscal_year_id)
    month = func.strftime("%Y-%m", JournalEntry.ecriture_date)
    by_journal = dict(db.query(JournalEntry.journal_code, func.count()).filter(*year).group_by(JournalEntry.journal_code).all())
    return {
        "entries": list_entries_data(db, company_id, fiscal_year_id, limit=limit, where=where),
        "total": db.query(func.count(JournalEntry.id)).filter(*where).scalar(),
        "open_ids": [i for (i,) in db.query(JournalEntry.id).filter(*where, JournalEntry.status != "VALIDE")],
        "months": [m for (m,) in db.query(month).filter(*year).distinct().order_by(month.desc())],
        "by_journal": by_journal,
        "year_total": sum(by_journal.values()),
        "year_open": db.query(func.count(JournalEntry.id)).filter(*year, JournalEntry.status != "VALIDE").scalar(),
    }


def usual_accounts(db: Session, company_id: int, fiscal_year_id: int) -> Dict[str, List[dict]]:
    """Par tiers, les derniers comptes de charge, de produit et d'immobilisation utilisés, du plus récent au plus ancien."""
    where = _entry_filters(company_id, fiscal_year_id)
    parties = defaultdict(list)
    named = db.query(EntryLine.entry_id, EntryLine.comp_aux_num).join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
    for entry_id, code in named.filter(*where, EntryLine.comp_aux_num != "").distinct():
        parties[entry_id].append(code.strip().upper())
    rows = (
        db.query(EntryLine.entry_id, EntryLine.account_num, EntryLine.tva_rate, JournalEntry.piece_ref)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(*where, func.substr(EntryLine.account_num, 1, 1).in_(("2", "6", "7")))
        .order_by(JournalEntry.ecriture_date.desc(), JournalEntry.id.desc(), EntryLine.id.asc())
    )
    usual: Dict[str, List[dict]] = defaultdict(list)
    for entry_id, account, rate, piece in rows:
        for code in parties.get(entry_id, ()):
            if all(known["account_num"][0] != account[0] for known in usual[code]):
                usual[code].append({"account_num": account, "tva_rate": rate, "piece_ref": piece})
    return usual


def list_entries_data(
    db: Session, company_id: int, fiscal_year_id: int, journal_code: Optional[str] = None, *, limit: Optional[int] = None, where: Optional[list] = None
) -> List[dict]:
    """Écritures et lignes d'un exercice, lues par colonnes : bien plus rapide que des objets pour un gros dossier."""
    entry_cols = [c for c in JournalEntry.__table__.columns if c.name != "created_at"]
    line_cols = [c for c in EntryLine.__table__.columns if c.name != "is_pointed"]
    if where is None:
        where = _entry_filters(company_id, fiscal_year_id, journal_code or "")
    entries = [
        {**row._mapping, "lines": []}
        for row in db.query(*[getattr(JournalEntry, c.name) for c in entry_cols])
        .filter(*where)
        .order_by(JournalEntry.ecriture_date.desc(), JournalEntry.id.desc())
        .limit(limit)
    ]
    by_id = {e["id"]: e for e in entries}
    if limit is not None:
        page = db.query(JournalEntry.id).filter(*where).order_by(JournalEntry.ecriture_date.desc(), JournalEntry.id.desc()).limit(limit)
        where = [JournalEntry.id.in_(page.scalar_subquery())]
    lines = (
        db.query(*[getattr(EntryLine, c.name) for c in line_cols])
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(*where)
        .order_by(EntryLine.id.asc())
    )
    for row in lines:
        line = dict(row._mapping)
        for key in ("comp_aux_num", "comp_aux_lib", "ecriture_let", "idevise"):
            line[key] = line[key] or ""
        entry = by_id.get(line.pop("entry_id"))
        if entry is not None:  # écriture ajoutée par un collègue entre les deux lectures
            entry["lines"].append(line)
    for entry in entries:
        entry["version"] = entry_version(entry, entry["lines"])
    return entries


def shorten_ledger(accounts: List[dict], *, search: str = "", unmatched_only: bool = False, rows_per_account: Optional[int] = None) -> List[dict]:
    """Grand livre réduit à ce que l'écran affiche. Totaux, soldes et cumuls restent ceux du compte entier."""
    wanted = fold_text(search).strip()
    kept = []
    for acc in accounts:
        whole = wanted in fold_text(f"{acc['account_num']} {acc['account_label']}")
        moves = [
            m
            for m in acc["movements"]
            if not (unmatched_only and m["ecriture_let"]) and (whole or wanted in fold_text(f"{m['piece_ref']} {m['line_label']}"))
        ]
        if moves:
            kept.append({**acc, "movement_count": len(moves), "movements": moves[:rows_per_account]})
    return kept


def compute_general_ledger(db: Session, company_id: int, fiscal_year_id: int, account_prefix: Optional[str] = None) -> List[dict]:
    q = (
        db.query(
            EntryLine.id,
            EntryLine.account_num,
            EntryLine.account_label,
            EntryLine.line_label,
            EntryLine.comp_aux_num,
            EntryLine.comp_aux_lib,
            EntryLine.debit,
            EntryLine.credit,
            EntryLine.ecriture_let,
            JournalEntry.id.label("entry_id"),
            JournalEntry.ecriture_num,
            JournalEntry.journal_code,
            JournalEntry.ecriture_date,
            JournalEntry.piece_ref,
            JournalEntry.status,
        )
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
    for row in q.all():
        labels[row.account_num] = row.account_label
        ged_info = ged_by_entry.get(row.entry_id)
        grouped[row.account_num].append({
            "line_id": row.id,
            "entry_id": row.entry_id,
            "ecriture_num": row.ecriture_num,
            "journal_code": row.journal_code,
            "ecriture_date": str(row.ecriture_date),
            "piece_ref": row.piece_ref,
            "line_label": row.line_label,
            "comp_aux_num": row.comp_aux_num or "",
            "comp_aux_lib": row.comp_aux_lib or "",
            "debit": row.debit,
            "credit": row.credit,
            "ecriture_let": row.ecriture_let or "",
            "status": row.status,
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


# Rubrique du bilan pour chaque compte des classes 1 à 5 : le préfixe le plus long l'emporte.
# Un préfixe d'un seul chiffre sert de filet : aucun compte ne peut disparaître du bilan.
_BALANCE_SHEET_GROUPS: Dict[str, str] = {
    "1": "capital", "106": "reserves", "109": "capital_non_appele", "11": "report_nouveau", "12": "report_nouveau",
    "13": "subventions_invest", "14": "provisions_reglementees", "15": "provisions",
    "16": "dettes_financieres", "17": "dettes_financieres", "18": "autres_tiers",
    "2": "immo_corp", "20": "immo_incorp", "26": "immo_fin", "27": "immo_fin", "269": "fournisseurs", "279": "fournisseurs",
    "28": "amort_corp", "280": "amort_incorp", "29": "amort_corp", "290": "amort_incorp", "296": "amort_fin", "297": "amort_fin",
    "3": "stocks",
    "4": "autres_tiers", "40": "fournisseurs", "409": "avances_fournisseurs", "41": "clients", "419": "avances_clients",
    "42": "social", "43": "social", "44": "fiscal", "4456": "tva_deductible", "44583": "tva_deductible", "44586": "tva_deductible",
    "455": "comptes_associes", "476": "regul_actif", "477": "regul_passif",
    "481": "regul_actif", "486": "regul_actif", "487": "regul_passif",
    "49": "depreciation_autres_tiers", "491": "depreciation_clients",
    "5": "tresorerie", "519": "concours_bancaires", "58": "autres_tiers", "59": "depreciation_tresorerie",
}


def balance_sheet_group(account_num: str) -> Optional[str]:
    """Rubrique du bilan d'un compte, ou None pour un compte de gestion ou hors plan comptable."""
    for size in range(len(account_num), 0, -1):
        group = _BALANCE_SHEET_GROUPS.get(account_num[:size])
        if group:
            return group
    return None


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
    production_stockee = sum_prefix(["71"], credit_minus_debit=True)
    production_immobilisee = sum_prefix(["72"], credit_minus_debit=True)
    subventions = sum_prefix(["74"], credit_minus_debit=True)
    # 78 hors reprises financières (786) et exceptionnelles (787)
    autres_prod_exploit = round(
        sum_prefix(["73", "75", "78", "79"], credit_minus_debit=True) - sum_prefix(["786", "787"], credit_minus_debit=True), 2
    )
    produits_exploitation = round(ca_ventes + production_stockee + production_immobilisee + subventions + autres_prod_exploit, 2)

    achats_conso = sum_prefix(["60"], credit_minus_debit=False)
    autres_charges_ext = sum_prefix(["61", "62"], credit_minus_debit=False)
    impots_taxes = sum_prefix(["63"], credit_minus_debit=False)
    charges_personnel = sum_prefix(["64"], credit_minus_debit=False)
    autres_charges_exploit = sum_prefix(["65"], credit_minus_debit=False)
    dotations_amort = round(sum_prefix(["68"], credit_minus_debit=False) - sum_prefix(["686", "687"], credit_minus_debit=False), 2)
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
    valeur_ajoutee = round(ca_ventes + production_stockee + production_immobilisee - achats_conso - autres_charges_ext, 2)
    ebe = round(valeur_ajoutee + subventions - impots_taxes - charges_personnel, 2)
    dotations_toutes = sum_prefix(["681", "686", "687"], credit_minus_debit=False)
    reprises_toutes = sum_prefix(["781", "786", "787"], credit_minus_debit=True)
    vnc_cessions = sum_prefix(["657", "675"], credit_minus_debit=False)
    prod_cessions = sum_prefix(["757", "775"], credit_minus_debit=True)
    caf = round(resultat_net + dotations_toutes - reprises_toutes + vnc_cessions - prod_cessions, 2)

    # Bilan avant répartition : chaque compte des classes 1 à 5 va dans une rubrique, et une seule
    groups: Dict[str, float] = defaultdict(float)  # solde débiteur net par rubrique
    disponibilites = 0.0
    decouvert_banque = 0.0
    comptes_non_classes = []
    for r in balance:
        net = round(r["debit"] - r["credit"], 2)
        if r["account_class"] in (6, 7) or abs(net) < 0.005:
            continue
        group = balance_sheet_group(r["account_num"])
        if group is None:
            comptes_non_classes.append({"account_num": r["account_num"], "account_label": r["account_label"], "solde_net": net})
        elif group == "tresorerie":
            # Une banque à découvert ne se compense pas avec une autre banque créditrice
            if net > 0:
                disponibilites += net
            else:
                decouvert_banque -= net
        else:
            groups[group] += net

    def actif(group: str) -> float:
        return round(max(0.0, groups[group]), 2)

    def passif(group: str) -> float:
        return round(max(0.0, -groups[group]), 2)

    immo_incorp_brut = round(groups["immo_incorp"], 2)
    immo_corp_brut = round(groups["immo_corp"], 2)
    immo_fin_brut = round(groups["immo_fin"], 2)
    amort_incorp = round(-groups["amort_incorp"], 2)
    amort_corp = round(-groups["amort_corp"], 2)
    amort_fin = round(-groups["amort_fin"], 2)
    immo_incorp_net = round(immo_incorp_brut - amort_incorp, 2)
    immo_corp_net = round(immo_corp_brut - amort_corp, 2)
    immo_fin_net = round(immo_fin_brut - amort_fin, 2)
    actif_immobilise_net = round(immo_incorp_net + immo_corp_net + immo_fin_net, 2)

    capital_non_appele = round(groups["capital_non_appele"], 2)
    stocks = round(groups["stocks"], 2)
    creances_clients = round(actif("clients") + groups["depreciation_clients"], 2)
    creances_fiscales = round(
        actif("tva_deductible")
        + actif("fiscal")
        + actif("social")
        + actif("fournisseurs")
        + actif("avances_fournisseurs")
        + actif("avances_clients")
        + actif("comptes_associes")
        + actif("autres_tiers")
        + groups["depreciation_autres_tiers"],
        2,
    )
    cca = round(actif("regul_actif") + actif("regul_passif"), 2)
    tresorerie_actif = round(disponibilites + groups["depreciation_tresorerie"] + actif("concours_bancaires"), 2)
    decouvert_banque = round(decouvert_banque + passif("concours_bancaires"), 2)
    actif_circulant = round(stocks + creances_clients + creances_fiscales + cca + tresorerie_actif, 2)
    total_actif = round(capital_non_appele + actif_immobilise_net + actif_circulant, 2)

    # Passif
    capital = round(-groups["capital"], 2)
    reserves = round(-groups["reserves"], 2)
    report_nouveau = round(-groups["report_nouveau"], 2)
    subventions_invest = round(-groups["subventions_invest"], 2)
    provisions_reglementees = round(-groups["provisions_reglementees"], 2)
    capitaux_propres = round(
        capital + reserves + report_nouveau + resultat_net + subventions_invest + provisions_reglementees, 2
    )
    provisions = round(-groups["provisions"], 2)
    dettes_financieres = round(-groups["dettes_financieres"] + passif("comptes_associes"), 2)
    dettes_fournisseurs = round(passif("fournisseurs") + passif("avances_fournisseurs"), 2)
    dettes_sociales = passif("social")
    dettes_fiscales = round(
        passif("fiscal") + passif("tva_deductible") + passif("clients") + passif("avances_clients") + passif("autres_tiers"), 2
    )
    pca = round(passif("regul_passif") + passif("regul_actif"), 2)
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
                "capital_souscrit_non_appele": capital_non_appele,
                "immobilisations_incorporelles": {"brut": immo_incorp_brut, "amort": amort_incorp, "net": immo_incorp_net},
                "immobilisations_corporelles": {"brut": immo_corp_brut, "amort": amort_corp, "net": immo_corp_net},
                "immobilisations_financieres": {"brut": immo_fin_brut, "amort": amort_fin, "net": immo_fin_net},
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
                "subventions_investissement": subventions_invest,
                "provisions_reglementees": provisions_reglementees,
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
            "comptes_non_classes": comptes_non_classes,
        },
        "compte_de_resultat": {
            "chiffre_affaires": ca_ventes,
            "production_stockee": production_stockee,
            "production_immobilisee": production_immobilisee,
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


def update_open_entry(db: Session, company_id: int, entry_id: int, data: JournalEntryCreate, expected_version: Optional[str] = None) -> JournalEntry:
    entry = _lock_entry(db, company_id, entry_id)
    if entry.status == "VALIDE":
        raise HTTPException(
            status_code=400,
            detail="Intangibilité PAF/FEC : une écriture validée ne peut plus être modifiée (passez une contre-passation).",
        )
    _refuse_outdated(entry, expected_version)
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : modification interdite.")
    if fy:
        _check_entry_date(fy, data.ecriture_date)
    _check_balanced(data.lines)
    if fy:
        _refuse_locked_vat_period(db, fy, entry.ecriture_date, entry.lines, "modification interdite")
        _refuse_locked_vat_period(db, fy, data.ecriture_date, data.lines, "modification interdite")

    if fy and fy.start_date >= PCG_2025_START:
        for l in data.lines:
            if l.account_num.startswith("79"):
                raise HTTPException(
                    status_code=400,
                    detail="Conformité PCG 2025 (ANC 2022-06) : les comptes 79x sont supprimés dès 2025.",
                )

    accounts_map = _book_accounts(db, company_id, data.lines, False)
    journal = _book_journal(db, company_id, data.journal_code or entry.journal_code)
    if journal.code != entry.journal_code:
        entry.journal_code = journal.code
        entry.journal_label = journal.label
        entry.ecriture_num = _draft_num(entry)
    entry.ecriture_date = data.ecriture_date
    entry.piece_ref = data.piece_ref
    entry.piece_date = data.piece_date or data.ecriture_date
    entry.label = data.label

    # Les lignes sont remplacées ; celles qui gardent compte, tiers et montant gardent lettrage et pointage
    wanted = Counter(_line_key(l) for l in data.lines)
    kept, changed = defaultdict(list), []
    for old in sorted(entry.lines, key=lambda l: not l.ecriture_let):
        if wanted[_line_key(old)] > len(kept[_line_key(old)]):
            kept[_line_key(old)].append(old)
        else:
            changed.append(old)
    release_lettrage(db, company_id, changed)
    marks = {
        key: [{"ecriture_let": o.ecriture_let, "date_let": o.date_let, "is_pointed": o.is_pointed} for o in olds]
        for key, olds in kept.items()
    }
    db.query(EntryLine).filter(EntryLine.entry_id == entry.id).delete()
    for l in data.lines:
        same = marks.get(_line_key(l))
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
                **(same.pop(0) if same else {}),
            )
        )
    db.commit()
    db.refresh(entry)
    return entry


def delete_open_entry(db: Session, company_id: int, entry_id: int, expected_version: Optional[str] = None) -> dict:
    entry = _lock_entry(db, company_id, entry_id)
    if entry.status == "VALIDE":
        raise HTTPException(
            status_code=400,
            detail="Intangibilité PAF/FEC : une écriture validée ne peut pas être supprimée.",
        )
    _refuse_outdated(entry, expected_version)
    fy = db.query(FiscalYear).filter(FiscalYear.id == entry.fiscal_year_id).first()
    if fy and fy.is_closed:
        raise HTTPException(status_code=400, detail="Exercice clôturé : suppression interdite.")
    if fy:
        _refuse_locked_vat_period(db, fy, entry.ecriture_date, entry.lines, "suppression interdite")
    num = entry.ecriture_num
    # Détacher proprement toute pièce GED liée pour éviter les références orphelines
    linked_docs = db.query(GedDocument).filter(GedDocument.company_id == company_id, GedDocument.linked_entry_id == entry.id).all()
    for gd in linked_docs:
        gd.linked_entry_id = None
        if gd.status in ("RATTACHEE", "COMPTABILISE"):
            gd.status = "A_TRAITER"
    release_lettrage(db, company_id, entry.lines)
    append_audit_block(
        db,
        company_id=company_id,
        event_type="SUPPRESSION_BROUILLARD",
        reference=num,
        payload={"ecriture_num": num, "label": entry.label, "detached_ged_docs": len(linked_docs)},
    )
    db.delete(entry)
    db.commit()
    return {"deleted": True, "ecriture_num": num, "detached_ged_docs": len(linked_docs)}
