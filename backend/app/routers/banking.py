from datetime import datetime, timedelta
import json
import secrets
from typing import List, Optional
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import BankConnection, BankRule, BankTransaction, Company
from ..schemas import ApiModel
from ..services.banking import (
    apply_bank_rules_to_pending,
    book_bank_transaction,
    book_bank_transactions_batch,
    build_powens_webview_url,
    detect_and_parse_bank_statement,
    detect_bank_format,
    exchange_powens_auth_code,
    get_bank_reconciliation_state,
    ingest_bank_transactions,
    normalize_iban,
    preview_statement_file,
    process_powens_webhook,
    statement_target,
    sync_ebics_jedeclare_gateway,
    sync_powens_gateway,
    unreconcile_bank_transaction,
    verify_powens_hmac,
)
from ..services.file_import import parse_options
from ..services.imports_mass import decode_fec_bytes
from ..services.pdf_engine import _eur, build_table_pdf

router = APIRouter(prefix="/api/companies/{company_id}/banking", tags=["Banque (Powens & EBICS jedeclare)"])


class ConnectionCreate(ApiModel):
    provider: str  # POWENS, EBICS_JEDECLARE
    mode: str = "SIMULATOR"  # SIMULATOR, LIVE
    bank_name: str
    iban: str
    bic: str = ""
    account_num: str = "512000"
    config_domain: str = ""
    config_client_id: str = ""
    config_client_secret: str = ""
    access_token: str = ""
    powens_account_id: str = ""
    redirect_uri: str = ""
    webhook_secret: str = ""  # vide : un secret propre à la connexion est tiré au sort


class ConnectionUpdate(ApiModel):
    mode: Optional[str] = None
    bank_name: Optional[str] = None
    iban: Optional[str] = None
    bic: Optional[str] = None
    account_num: Optional[str] = None
    config_domain: Optional[str] = None
    config_client_id: Optional[str] = None
    config_client_secret: Optional[str] = None
    access_token: Optional[str] = None
    powens_account_id: Optional[str] = None
    redirect_uri: Optional[str] = None
    webhook_secret: Optional[str] = None


class PowensExchangeCodeRequest(ApiModel):
    code: str


class RuleCreate(ApiModel):
    keyword: str
    target_account: str
    tva_rate: float = 20.0
    label_override: str = ""


class BatchBookItem(ApiModel):
    tx_id: int
    target_account: Optional[str] = None
    matched_doc_id: Optional[int] = None
    matched_ged_id: Optional[int] = None
    tva_rate: Optional[float] = None


class BatchBookRequest(ApiModel):
    fiscal_year_id: int
    items: List[BatchBookItem]


# Ancien secret par défaut, publié avec le code : il ne prouve rien
_PUBLIC_WEBHOOK_SECRET = "zlcompta-local-hmac-secret"
_WEBHOOK_MAX_AGE = timedelta(hours=24)


def _private_webhook_secret(raw: str) -> str:
    secret = (raw or "").strip()
    if not secret or secret == _PUBLIC_WEBHOOK_SECRET:
        return secrets.token_urlsafe(32)
    if len(secret) < 16:
        raise HTTPException(status_code=400, detail="Secret du webhook trop court : 16 caractères au moins, ou laissez vide pour en créer un.")
    return secret


def _is_stale(sig_date: str) -> bool:
    """Notification rejouée longtemps après son envoi : elle ramènerait un ancien solde."""
    try:
        sent = datetime.fromisoformat(sig_date.strip().replace("Z", "+00:00"))
    except ValueError:
        return False  # format inconnu : la signature, elle, a été vérifiée
    now = datetime.now(sent.tzinfo) if sent.tzinfo else datetime.utcnow()
    return abs(now - sent) > _WEBHOOK_MAX_AGE


def _serialize_conn(c: BankConnection) -> dict:
    return {
        "id": c.id,
        "provider": c.provider,
        "mode": c.mode,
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


@router.get("/state")
def get_state(
    company_id: int,
    fiscal_year_id: int = Query(...),
    include_all_years: bool = Query(False),
    db: Session = Depends(get_db),
):
    return get_bank_reconciliation_state(db, company_id, fiscal_year_id, include_all_years=include_all_years)


@router.post("/connections")
def create_connection(company_id: int, payload: ConnectionCreate, db: Session = Depends(get_db)):
    data = payload.model_dump()
    data["iban"] = normalize_iban(data["iban"])
    data["provider"] = data["provider"].strip().upper()
    if data["provider"] not in ("POWENS", "EBICS_JEDECLARE"):
        raise HTTPException(status_code=400, detail="Fournisseur bancaire invalide (POWENS ou EBICS_JEDECLARE).")
    data["mode"] = data["mode"].strip().upper() if data["mode"] else "SIMULATOR"
    data["account_num"] = (data["account_num"] or "512000").strip()
    data["webhook_secret"] = _private_webhook_secret(data["webhook_secret"])
    conn = BankConnection(company_id=company_id, **data)
    db.add(conn)
    db.commit()
    db.refresh(conn)
    return _serialize_conn(conn)


@router.patch("/connections/{connection_id}")
def update_connection(company_id: int, connection_id: int, payload: ConnectionUpdate, db: Session = Depends(get_db)):
    conn = db.query(BankConnection).filter(BankConnection.id == connection_id, BankConnection.company_id == company_id).first()
    if not conn:
        raise HTTPException(status_code=404, detail="Connexion bancaire introuvable.")
    for k, v in payload.model_dump(exclude_unset=True).items():
        if v is None:
            continue
        if k == "iban":
            conn.iban = normalize_iban(v)
        elif k == "mode":
            conn.mode = v.strip().upper()
        elif k == "webhook_secret":
            if v.strip() != conn.webhook_secret:
                conn.webhook_secret = _private_webhook_secret(v)
        elif k in ("config_client_secret", "access_token"):
            # Do not overwrite stored secret/token with empty string unless explicit
            if v.strip():
                setattr(conn, k, v.strip())
        else:
            setattr(conn, k, v.strip() if isinstance(v, str) else v)
    db.commit()
    db.refresh(conn)
    return _serialize_conn(conn)


@router.delete("/connections/{connection_id}")
def delete_connection(company_id: int, connection_id: int, db: Session = Depends(get_db)):
    conn = db.query(BankConnection).filter(BankConnection.id == connection_id, BankConnection.company_id == company_id).first()
    if not conn:
        raise HTTPException(status_code=404, detail="Connexion bancaire introuvable.")
    # Detach existing transactions so no accounting/bank history is lost
    db.query(BankTransaction).filter(
        BankTransaction.company_id == company_id,
        BankTransaction.connection_id == connection_id,
    ).update({"connection_id": None})
    db.delete(conn)
    db.commit()
    return {"status": "deleted", "id": connection_id}


@router.get("/connections/{connection_id}/powens-webview-url")
def get_powens_webview(company_id: int, connection_id: int, db: Session = Depends(get_db)):
    conn = db.query(BankConnection).filter(BankConnection.id == connection_id, BankConnection.company_id == company_id).first()
    if not conn or conn.provider != "POWENS":
        raise HTTPException(status_code=404, detail="Connexion Powens introuvable.")
    return {"webview_url": build_powens_webview_url(conn), "mode": conn.mode}


@router.post("/connections/{connection_id}/powens-exchange-code")
def post_powens_exchange_code(
    company_id: int,
    connection_id: int,
    payload: PowensExchangeCodeRequest,
    db: Session = Depends(get_db),
):
    return exchange_powens_auth_code(db, company_id, connection_id, payload.code)


@router.post("/connections/{connection_id}/sync")
def trigger_sync(company_id: int, connection_id: int, db: Session = Depends(get_db)):
    conn = db.query(BankConnection).filter(BankConnection.id == connection_id, BankConnection.company_id == company_id).first()
    if not conn:
        raise HTTPException(status_code=404, detail="Connexion bancaire introuvable.")
    if conn.provider == "POWENS":
        return sync_powens_gateway(db, company_id, connection_id)
    return sync_ebics_jedeclare_gateway(db, company_id, connection_id)


@router.post("/preview-statement")
def preview_statement(
    company_id: int,
    format_type: str = Query("AUTO"),
    bank_account: str = Query("512000", pattern=r"^512[0-9A-Za-z]{0,9}$"),
    connection_id: Optional[int] = Query(None),
    file: UploadFile = File(...),
    options: str = Form("{}"),
    db: Session = Depends(get_db),
):
    """Aperçu d'un relevé TXT ou CSV. Les formats bancaires normalisés n'ont pas de colonnes à régler : ils s'importent directement."""
    raw = file.file.read()
    detected = detect_bank_format(raw, file.filename or "releve", format_type)
    if detected != "CSV":
        return {"format": detected, "preview": None}
    return {"format": detected, "preview": preview_statement_file(db, company_id, raw, parse_options(options), bank_account, connection_id)}


@router.post("/import-statement")
async def import_statement(
    company_id: int,
    format_type: str = Query("AUTO"),  # AUTO, CFONB120, CAMT053, MT940, OFX, CSV, XLSX
    bank_account: str = Query("512000", pattern=r"^512[0-9A-Za-z]{0,9}$"),
    connection_id: Optional[int] = Query(None),
    file: UploadFile = File(...),
    options: str = Form("{}"),
    db: Session = Depends(get_db),
):
    raw_bytes = await file.read()
    txs, report = detect_and_parse_bank_statement(raw_bytes, file.filename or "releve", format_type, parse_options(options))
    if not txs:
        raise HTTPException(status_code=400, detail=f"Aucun mouvement reconnu : vérifiez que le fichier est bien au format {format_type}.")
    target_conn, iban = statement_target(db, company_id, connection_id)
    res = ingest_bank_transactions(db, company_id, target_conn.id if target_conn else None, iban, txs, bank_account)

    if target_conn and report.get("has_closing_balance") and report.get("new_balance_eur") is not None:
        target_conn.bank_balance = round(float(report["new_balance_eur"]), 2)
        target_conn.last_sync_at = datetime.utcnow()
        db.commit()
        report["updated_connection_balance"] = target_conn.bank_balance
    return {"report": report, **res}


@router.post("/transactions/{tx_id}/book")
def post_book_tx(
    company_id: int,
    tx_id: int,
    fiscal_year_id: int = Query(...),
    target_account: Optional[str] = None,
    matched_doc_id: Optional[int] = None,
    matched_ged_id: Optional[int] = None,
    tva_rate: Optional[float] = None,
    db: Session = Depends(get_db),
):
    return book_bank_transaction(
        db,
        company_id,
        tx_id,
        fiscal_year_id,
        target_account=target_account,
        matched_doc_id=matched_doc_id,
        matched_ged_id=matched_ged_id,
        tva_rate_override=tva_rate,
    )


@router.post("/transactions/{tx_id}/unreconcile")
def post_unreconcile_tx(company_id: int, tx_id: int, db: Session = Depends(get_db)):
    return unreconcile_bank_transaction(db, company_id, tx_id)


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
    # Un dossier peut avoir plusieurs banques : la signature dit laquelle écrit
    conn = next(
        (
            c
            for c in db.query(BankConnection).filter(BankConnection.company_id == company_id, BankConnection.provider == "POWENS")
            if c.webhook_secret and verify_powens_hmac("POST", request.url.path, bi_signature_date, raw_body, c.webhook_secret, bi_signature)
        ),
        None,
    )
    if conn is None or _is_stale(bi_signature_date):
        raise HTTPException(status_code=401, detail="Signature HMAC-SHA256 Powens (BI-Signature) invalide.")
    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return process_powens_webhook(db, company_id, payload, conn)


@router.get("/reconciliation/pdf")
def download_reconciliation_pdf(company_id: int, fiscal_year_id: int = Query(...), db: Session = Depends(get_db)):
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    state = get_bank_reconciliation_state(db, company_id, fiscal_year_id)
    acct_summary = ", ".join(f"{a['account_num']}" for a in state.get("accounts_512_detail", [])) or "512000"
    rows = [
        [f"Solde comptable ({acct_summary})", _eur(state["solde_comptable_512"]), ""],
    ]
    for a in state.get("accounts_512_detail", []):
        rows.append([f"  Détail {a['account_num']} — {a['label'][:40]}", _eur(a["solde"]), "Compta"])
    rows.extend([
        ["Solde relevé bancaire (Powens / EBICS)", _eur(state["solde_releve_bancaire"]), ""],
        ["Opérations en suspens non comptabilisées", _eur(state["montant_suspens"]), f"{state['mouvements_en_suspens_count']} ligne(s)"],
        ["Écart de rapprochement", _eur(state["ecart_rapprochement"]), "OK" if abs(state["ecart_rapprochement"]) < 0.05 else "À justifier"],
    ])
    for t in state["transactions"][:40]:
        rows.append([f"{t['booking_date']} — {t['label'][:55]}", _eur(t["amount_eur"]), "Rapproché" if t["reconciled"] else ("En cours" if t["is_pending"] else "Suspens")])
    pdf = build_table_pdf(
        title="ÉTAT DE RAPPROCHEMENT BANCAIRE",
        subtitle="Passerelles actives : Powens Open Banking & EBICS jedeclare.com",
        company_header=f"{company.name} • SIREN {company.siren} • IBAN {company.iban}",
        headers=["Libellé / Poste", "Montant", "Statut"],
        rows=rows,
    )
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="etat-rapprochement-bancaire.pdf"'})
