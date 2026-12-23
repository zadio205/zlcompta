from datetime import date
from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, TypeAdapter
from sqlalchemy.orm import Session
from ..auth.context import require_validation_right
from ..database import get_db
from ..models import Account, Journal, JournalEntry
from ..schemas import (
    AccountCreate,
    AccountOut,
    GuidedInvoiceCreate,
    JournalCreate,
    JournalEntryCreate,
    JournalEntryOut,
    JournalEntryUpdate,
    JournalOut,
    LettrageRequest,
)
from ..services.accounting import (
    ACCOUNT_NUMBER,
    apply_lettrage,
    compute_auxiliary_and_aged_balance,
    compute_general_ledger,
    compute_trial_balance,
    create_guided_invoice_entry,
    create_journal_entry,
    delete_open_entry,
    extourne_entry,
    infer_account_meta,
    entries_page,
    list_entries_data,
    shorten_ledger,
    usual_accounts,
    unlettrage_lines,
    update_open_entry,
    validate_entry,
)

router = APIRouter(prefix="/api/companies/{company_id}", tags=["Comptabilité & Saisie"])


@router.get("/accounts", response_model=List[AccountOut])
def list_accounts(company_id: int, db: Session = Depends(get_db)):
    return (
        db.query(Account)
        .filter(Account.company_id == company_id)
        .order_by(Account.number.asc())
        .all()
    )


@router.post("/accounts", response_model=AccountOut)
def create_account(company_id: int, payload: AccountCreate, db: Session = Depends(get_db)):
    payload.number = (payload.number or "").strip()
    if not ACCOUNT_NUMBER.fullmatch(payload.number):
        raise HTTPException(status_code=400, detail="Numéro de compte invalide : 3 à 20 chiffres ou lettres, en commençant par 1 à 9.")
    existing = (
        db.query(Account)
        .filter(Account.company_id == company_id, Account.number == payload.number)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Ce numéro de compte existe déjà.")
    acc_class, category = infer_account_meta(payload.number)
    acc = Account(
        company_id=company_id,
        number=payload.number,
        label=payload.label,
        account_class=acc_class,
        category=payload.category or category,
        ifrs_code=payload.ifrs_code,
        ifrs_label=payload.ifrs_label,
        co2_factor_kg_per_eur=payload.co2_factor_kg_per_eur,
        tva_default_rate=payload.tva_default_rate,
    )
    db.add(acc)
    db.commit()
    db.refresh(acc)
    return acc


@router.get("/journals", response_model=List[JournalOut])
def list_journals(company_id: int, db: Session = Depends(get_db)):
    return db.query(Journal).filter(Journal.company_id == company_id).order_by(Journal.code.asc()).all()


# Types des journaux du plan standard, écrits autrement que dans le formulaire
_JOURNAL_TYPE_ALIASES = {"ACHATS": "ACHAT", "VENTES": "VENTE", "TRESORERIE": "BANQUE"}


@router.post("/journals", response_model=JournalOut)
def create_journal(company_id: int, payload: JournalCreate, db: Session = Depends(get_db)):
    import re

    code = (payload.code or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{2,10}", code):
        raise HTTPException(status_code=400, detail="Code journal invalide (2 à 10 caractères alphanumériques majuscules).")
    jtype = (payload.journal_type or "OD").strip().upper()
    jtype = _JOURNAL_TYPE_ALIASES.get(jtype, jtype)
    if jtype not in ("ACHAT", "VENTE", "BANQUE", "CAISSE", "OD", "AN"):
        raise HTTPException(status_code=400, detail="Type de journal invalide (ACHAT, VENTE, BANQUE, CAISSE, OD, AN).")
    existing = db.query(Journal).filter(Journal.company_id == company_id, Journal.code == code).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Le journal {code} existe déjà.")
    label = (payload.label or "").strip()
    if not label:
        raise HTTPException(status_code=400, detail="Le libellé du journal est obligatoire.")
    j = Journal(company_id=company_id, code=code, label=label[:120], journal_type=jtype)
    db.add(j)
    db.commit()
    db.refresh(j)
    return j


@router.put("/journals/{code}", response_model=JournalOut)
def update_journal(company_id: int, code: str, payload: JournalCreate, db: Session = Depends(get_db)):
    j = db.query(Journal).filter(Journal.company_id == company_id, Journal.code == code.upper()).first()
    if not j:
        raise HTTPException(status_code=404, detail="Journal introuvable.")
    jtype = (payload.journal_type or j.journal_type).strip().upper()
    jtype = _JOURNAL_TYPE_ALIASES.get(jtype, jtype)
    if jtype not in ("ACHAT", "VENTE", "BANQUE", "CAISSE", "OD", "AN"):
        raise HTTPException(status_code=400, detail="Type de journal invalide.")
    if payload.label and payload.label.strip():
        j.label = payload.label.strip()[:120]
    j.journal_type = jtype
    db.commit()
    db.refresh(j)
    return j


@router.delete("/journals/{code}")
def delete_journal(company_id: int, code: str, db: Session = Depends(get_db)):
    jcode = code.upper()
    j = db.query(Journal).filter(Journal.company_id == company_id, Journal.code == jcode).first()
    if not j:
        raise HTTPException(status_code=404, detail="Journal introuvable.")
    used = db.query(JournalEntry).filter(JournalEntry.company_id == company_id, JournalEntry.journal_code == jcode).count()
    if used > 0:
        raise HTTPException(status_code=400, detail=f"Impossible de supprimer le journal {jcode} : {used} écriture(s) l'utilisent.")
    db.delete(j)
    db.commit()
    return {"deleted": True, "code": jcode}


_ROWS_JSON = TypeAdapter(List[dict])
_PAGE_JSON = TypeAdapter(dict)


@router.get("/entries", response_model=List[JournalEntryOut])
def list_entries(
    company_id: int,
    fiscal_year_id: int = Query(...),
    journal_code: Optional[str] = None,
    db: Session = Depends(get_db),
):
    # Réponse directe : le contrôle de chaque ligne par le schéma coûterait plus que la lecture elle-même
    return Response(_ROWS_JSON.dump_json(list_entries_data(db, company_id, fiscal_year_id, journal_code)), media_type="application/json")


@router.get("/entries/page")
def get_entries_page(
    company_id: int,
    fiscal_year_id: int = Query(...),
    journal_code: str = Query("", max_length=10),
    month: str = Query("", pattern=r"^(\d{4}-\d{2})?$"),
    status: str = Query("", pattern="^(VALIDE|OUVERTE)?$"),
    search: str = Query("", max_length=200),
    limit: int = Query(100, ge=1, le=5000),
    db: Session = Depends(get_db),
):
    page = entries_page(db, company_id, fiscal_year_id, limit=limit, journal_code=journal_code, month=month, status=status, search=search)
    return Response(_PAGE_JSON.dump_json(page), media_type="application/json")


@router.get("/entries/usual-accounts")
def get_usual_accounts(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return usual_accounts(db, company_id, fiscal_year_id)


_SCREEN_SOURCES = ("MANUEL", "SAISIE_GUIDEE", "OCR_GUIDEE", "MODE_PIECE")


@router.post("/entries", response_model=JournalEntryOut)
def post_entry(company_id: int, payload: JournalEntryCreate, db: Session = Depends(get_db)):
    if payload.source not in _SCREEN_SOURCES:
        payload.source = "MANUEL"  # les autres origines (clôture, banque, reprise…) sont réservées à l'application
    return create_journal_entry(db, company_id, payload, create_missing_accounts=False)


@router.get("/entries/{entry_id}", response_model=JournalEntryOut)
def get_entry(company_id: int, entry_id: int, db: Session = Depends(get_db)):
    entry = db.query(JournalEntry).filter(JournalEntry.id == entry_id, JournalEntry.company_id == company_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Écriture introuvable.")
    return entry


@router.put("/entries/{entry_id}", response_model=JournalEntryOut)
def put_entry(company_id: int, entry_id: int, payload: JournalEntryUpdate, db: Session = Depends(get_db)):
    return update_open_entry(db, company_id, entry_id, payload, payload.expected_version)


@router.delete("/entries/{entry_id}")
def del_entry(company_id: int, entry_id: int, expected_version: Optional[str] = None, db: Session = Depends(get_db)):
    return delete_open_entry(db, company_id, entry_id, expected_version)


@router.post("/entries/guided", response_model=JournalEntryOut)
def post_guided_entry(company_id: int, payload: GuidedInvoiceCreate, db: Session = Depends(get_db)):
    return create_guided_invoice_entry(db, company_id, payload)


class ExtourneReq(BaseModel):
    extourne_date: date
    validate_immediately: bool = False


class ValidateBatchReq(BaseModel):
    entry_ids: List[int]
    versions: Dict[int, str] = {}  # version affichée de chaque écriture : celle qui a changé depuis n'est pas validée


@router.post("/entries/{entry_id}/validate", response_model=JournalEntryOut)
def post_validate_entry(company_id: int, entry_id: int, expected_version: Optional[str] = None, db: Session = Depends(get_db)):
    return validate_entry(db, company_id, entry_id, expected_version=expected_version)


@router.post("/entries/{entry_id}/extourne", response_model=JournalEntryOut)
def post_extourne_entry(company_id: int, entry_id: int, payload: ExtourneReq, db: Session = Depends(get_db)):
    return extourne_entry(db, company_id, entry_id, payload.extourne_date, payload.validate_immediately)


def _validate_in_order(db: Session, company_id: int, *criteria, versions: Optional[Dict[int, str]] = None) -> dict:
    """Valide par ordre de date : la suite des numéros définitifs suit alors la chronologie."""
    require_validation_right("Validation des écritures")
    ids = [
        entry_id
        for (entry_id,) in db.query(JournalEntry.id)
        .filter(JournalEntry.company_id == company_id, *criteria)
        .order_by(JournalEntry.ecriture_date.asc(), JournalEntry.id.asc())
    ]
    validated, errors = 0, []
    for entry_id in ids:
        try:
            validate_entry(db, company_id, entry_id, expected_version=(versions or {}).get(entry_id))
            validated += 1
        except HTTPException as exc:
            db.rollback()
            errors.append({"entry_id": entry_id, "detail": exc.detail})
    return {"validated_count": validated, "errors": errors}


@router.post("/entries/validate-batch")
def post_validate_batch(company_id: int, payload: ValidateBatchReq, db: Session = Depends(get_db)):
    return _validate_in_order(
        db, company_id, JournalEntry.id.in_(payload.entry_ids), JournalEntry.status != "VALIDE", versions=payload.versions
    )


@router.post("/entries/validate-all")
def validate_all_drafts(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return _validate_in_order(db, company_id, JournalEntry.fiscal_year_id == fiscal_year_id, JournalEntry.status != "VALIDE")


@router.post("/lettrage")
def post_lettrage(company_id: int, payload: LettrageRequest, db: Session = Depends(get_db)):
    return apply_lettrage(db, company_id, payload.line_ids, payload.letter_code)


class UnlettrageReq(BaseModel):
    line_ids: Optional[List[int]] = None
    letter_code: Optional[str] = None


@router.post("/unlettrage")
def post_unlettrage(company_id: int, payload: UnlettrageReq, db: Session = Depends(get_db)):
    return unlettrage_lines(db, company_id, payload.line_ids, payload.letter_code)


@router.get("/auxiliary-balance")
def get_auxiliary_balance(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return compute_auxiliary_and_aged_balance(db, company_id, fiscal_year_id)


@router.get("/trial-balance")
def get_trial_balance(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    rows = compute_trial_balance(db, company_id, fiscal_year_id)
    anomalies = [r for r in rows if r.get("anomaly")]
    return {
        "rows": rows,
        "total_debit": round(sum(r["debit"] for r in rows), 2),
        "total_credit": round(sum(r["credit"] for r in rows), 2),
        "total_solde_debiteur": round(sum(r["solde_debiteur"] for r in rows), 2),
        "total_solde_crediteur": round(sum(r["solde_crediteur"] for r in rows), 2),
        "anomalies_count": len(anomalies),
    }


@router.get("/general-ledger")
def get_general_ledger(
    company_id: int,
    fiscal_year_id: int = Query(...),
    account_prefix: Optional[str] = None,
    search: str = Query("", max_length=200),
    unmatched_only: bool = False,
    rows_per_account: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
):
    rows = compute_general_ledger(db, company_id, fiscal_year_id, account_prefix)
    if search or unmatched_only or rows_per_account:
        rows = shorten_ledger(rows, search=search, unmatched_only=unmatched_only, rows_per_account=rows_per_account)
    return Response(_ROWS_JSON.dump_json(rows), media_type="application/json")
