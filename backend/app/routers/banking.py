from typing import List, Optional
from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import BankConnection, BankRule, Company
from ..services.banking import (
    apply_bank_rules_to_pending,
    book_bank_transaction,
    book_bank_transactions_batch,
    get_bank_reconciliation_state,
    ingest_bank_transactions,
    parse_camt053,
    parse_cfonb120,
    parse_csv_statement,
    parse_mt940,
    sync_ebics_jedeclare_gateway,
    sync_powens_gateway,
    verify_powens_hmac,
)
from ..services.imports_mass import decode_fec_bytes
from ..services.pdf_engine import _eur, build_table_pdf

router = APIRouter(prefix="/api/companies/{company_id}/banking", tags=["Banque (Powens & EBICS jedeclare)"])


class ConnectionCreate(BaseModel):
    provider: str  # POWENS, EBICS_JEDECLARE
    mode: str = "SIMULATOR"  # SIMULATOR, LIVE
    bank_name: str
    iban: str
    bic: str = ""
    config_domain: str = ""
    config_client_id: str = ""


class RuleCreate(BaseModel):
    keyword: str
    target_account: str
    tva_rate: float = 20.0
    label_override: str = ""


class BatchBookItem(BaseModel):
    tx_id: int
    target_account: Optional[str] = None
    matched_doc_id: Optional[int] = None


class BatchBookRequest(BaseModel):
    fiscal_year_id: int
    items: List[BatchBookItem]


@router.get("/state")
def get_state(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    return get_bank_reconciliation_state(db, company_id, fiscal_year_id)


@router.post("/connections")
def create_connection(company_id: int, payload: ConnectionCreate, db: Session = Depends(get_db)):
    conn = BankConnection(company_id=company_id, **payload.model_dump())
    db.add(conn)
    db.commit()
    db.refresh(conn)
    return {"id": conn.id, "provider": conn.provider, "bank_name": conn.bank_name, "mode": conn.mode}


@router.post("/connections/{connection_id}/sync")
def trigger_sync(company_id: int, connection_id: int, db: Session = Depends(get_db)):
    conn = db.query(BankConnection).filter(BankConnection.id == connection_id, BankConnection.company_id == company_id).first()
    if not conn:
        raise HTTPException(status_code=404, detail="Connexion bancaire introuvable.")
    if conn.provider == "POWENS":
        return sync_powens_gateway(db, company_id, connection_id)
    return sync_ebics_jedeclare_gateway(db, company_id, connection_id)


@router.post("/import-statement")
async def import_statement(
    company_id: int,
    format_type: str = Query("CFONB120"),  # CFONB120, CAMT053, MT940, CSV
    bank_account: str = Query("512000", pattern=r"^512[0-9A-Za-z]{0,9}$"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    raw = decode_fec_bytes(await file.read())  # UTF-8 ou Windows-1252 : les accents des banques françaises sont gardés
    if format_type == "CFONB120":
        txs, report = parse_cfonb120(raw)
    elif format_type == "CAMT053":
        txs, report = parse_camt053(raw)
    elif format_type == "MT940":
        txs, report = parse_mt940(raw)
    else:
        txs, report = parse_csv_statement(raw)
    if not txs:
        raise HTTPException(status_code=400, detail=f"Aucun mouvement reconnu : vérifiez que le fichier est bien au format {format_type}.")
    company = db.query(Company).filter(Company.id == company_id).first()
    res = ingest_bank_transactions(db, company_id, None, company.iban if company else "", txs, bank_account)
    return {"report": report, **res}


@router.post("/transactions/{tx_id}/book")
def post_book_tx(
    company_id: int,
    tx_id: int,
    fiscal_year_id: int = Query(...),
    target_account: Optional[str] = None,
    db: Session = Depends(get_db),
):
    return book_bank_transaction(db, company_id, tx_id, fiscal_year_id, target_account)


@router.post("/transactions/book-batch")
def post_book_tx_batch(company_id: int, payload: BatchBookRequest, db: Session = Depends(get_db)):
    return book_bank_transactions_batch(
        db,
        company_id,
        payload.fiscal_year_id,
        [i.model_dump() for i in payload.items],
    )


@router.get("/rules")
def list_rules(company_id: int, db: Session = Depends(get_db)):
    rows = db.query(BankRule).filter(BankRule.company_id == company_id).order_by(BankRule.id.asc()).all()
    return [
        {
            "id": r.id,
            "keyword": r.keyword,
            "target_account": r.target_account,
            "tva_rate": float(r.tva_rate or 0.0),
            "label_override": r.label_override or "",
        }
        for r in rows
    ]


@router.post("/rules")
def create_rule(company_id: int, payload: RuleCreate, db: Session = Depends(get_db)):
    rule = BankRule(company_id=company_id, **payload.model_dump())
    db.add(rule)
    db.commit()
    db.refresh(rule)
    apply_bank_rules_to_pending(db, company_id)
    return {
        "id": rule.id,
        "keyword": rule.keyword,
        "target_account": rule.target_account,
        "tva_rate": float(rule.tva_rate or 0.0),
        "label_override": rule.label_override or "",
    }


@router.put("/rules/{rule_id}")
def update_rule(company_id: int, rule_id: int, payload: RuleCreate, db: Session = Depends(get_db)):
    rule = db.query(BankRule).filter(BankRule.id == rule_id, BankRule.company_id == company_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Règle bancaire introuvable.")
    for k, v in payload.model_dump().items():
        setattr(rule, k, v)
    db.commit()
    apply_bank_rules_to_pending(db, company_id)
    return {"id": rule.id, "keyword": rule.keyword, "target_account": rule.target_account}


@router.delete("/rules/{rule_id}")
def delete_rule(company_id: int, rule_id: int, db: Session = Depends(get_db)):
    rule = db.query(BankRule).filter(BankRule.id == rule_id, BankRule.company_id == company_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Règle bancaire introuvable.")
    db.delete(rule)
    db.commit()
    return {"status": "deleted"}


@router.post("/rules/apply")
def apply_rules(company_id: int, db: Session = Depends(get_db)):
    return apply_bank_rules_to_pending(db, company_id)


@router.post("/webhooks/powens")
async def powens_webhook(
    company_id: int,
    request: Request,
    bi_signature: str = Header(default="", alias="BI-Signature"),
    bi_signature_date: str = Header(default="", alias="BI-Signature-Date"),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    conn = (
        db.query(BankConnection)
        .filter(BankConnection.company_id == company_id, BankConnection.provider == "POWENS")
        .first()
    )
    ok = bool(conn and conn.webhook_secret) and verify_powens_hmac("POST", request.url.path, bi_signature_date, raw_body, conn.webhook_secret, bi_signature)
    if not ok:
        raise HTTPException(status_code=401, detail="Signature HMAC-SHA256 Powens (BI-Signature) invalide.")
    return {"accepted": True, "hmac_verified": True}


@router.get("/reconciliation/pdf")
def download_reconciliation_pdf(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    state = get_bank_reconciliation_state(db, company_id, fiscal_year_id)
    rows = [
        ["Solde comptable (Compte 512000)", _eur(state["solde_comptable_512"]), ""],
        ["Solde relevé bancaire (Powens / EBICS)", _eur(state["solde_releve_bancaire"]), ""],
        ["Opérations en suspens non comptabilisées", _eur(state["montant_suspens"]), f"{state['mouvements_en_suspens_count']} ligne(s)"],
        ["Écart de rapprochement", _eur(state["ecart_rapprochement"]), "OK" if abs(state["ecart_rapprochement"]) < 0.05 else "À justifier"],
    ]
    for t in state["transactions"][:30]:
        rows.append([f"{t['booking_date']} — {t['label'][:55]}", _eur(t["amount_eur"]), "Rapproché" if t["reconciled"] else ("En cours" if t["is_pending"] else "Suspens")])
    pdf = build_table_pdf(
        title="ÉTAT DE RAPPROCHEMENT BANCAIRE",
        subtitle=f"Passerelles actives : Powens Open Banking & EBICS jedeclare.com",
        company_header=f"{company.name} • SIREN {company.siren} • IBAN {company.iban}",
        headers=["Libellé / Poste", "Montant", "Statut"],
        rows=rows,
    )
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="etat-rapprochement-bancaire.pdf"'})
