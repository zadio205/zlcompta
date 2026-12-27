"""
Espace client : pièces demandées, dépôts du client et documents que le cabinet met à sa disposition.

Un dépôt entre directement dans la GED, lu par l'OCR comme une pièce ajoutée par le cabinet. L'état d'une demande n'est
pas enregistré : il se déduit de ses dépôts et de l'écriture, pour ne jamais réclamer une facture déjà rattachée ailleurs.
"""
from __future__ import annotations

import logging
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..actor import current_actor_name
from ..auth.context import ROLE_CLIENT
from ..database import take_write_lock
from ..models import ClientDeposit, Company, DocumentRequest, DossierAccess, FacturXInvoice, FiscalYear, GedDocument, JournalEntry, LocalUser, SharedDocument
from .dossier_lifecycle import refuse_if_archived
from .ged_ocr import save_ged_document
from .missions.commun import euros, jour
from .missions.pieces import etudier
from .paf import append_audit_block

logger = logging.getLogger("zlcompta.espace_client")

# État d'une demande
A_FOURNIR, A_VERIFIER, A_RENVOYER, ACCEPTEE, ANNULEE = "A_FOURNIR", "A_VERIFIER", "A_RENVOYER", "ACCEPTEE", "ANNULEE"
RECUE, REFUSEE = "RECUE", "REFUSEE"  # état d'un dépôt, avec ACCEPTEE
WAITING_FOR_CLIENT = (A_FOURNIR, A_RENVOYER)

CATEGORIES = ("ACHATS", "VENTES", "BANQUE", "SOCIAL", "FISCAL", "JURIDIQUE", "AUTRE")
_READ_BY_OCR = ("ACHATS", "VENTES")
MAX_FILE_MB = 25
MAX_DEPOSITS_PER_DAY = 300
_MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()

# Le type vient de l'extension, jamais du navigateur : une page web déguisée en facture ne s'ouvre pas au cabinet
FILE_TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".xml": "application/xml",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
_SIGNATURES = {".pdf": (b"%PDF-",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",), ".png": (b"\x89PNG",), ".webp": (b"RIFF",)}


def get_company(db: Session, company_id: int) -> Company:
    company = db.query(Company).filter(Company.id == company_id).first()
    if company is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    return company


def _find(db: Session, model, company_id: int, row_id: int, missing: str):
    row = db.query(model).filter(model.id == row_id, model.company_id == company_id).populate_existing().first()
    if row is None:
        raise HTTPException(status_code=404, detail=missing)
    return row


def _year(db: Session, company_id: int, fiscal_year_id: Optional[int]) -> Optional[FiscalYear]:
    if fiscal_year_id is None:
        return None
    return _find(db, FiscalYear, company_id, fiscal_year_id, "Exercice introuvable.")


def _year_of(db: Session, company_id: int, day: date) -> Optional[FiscalYear]:
    return (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.start_date <= day, FiscalYear.end_date >= day)
        .first()
    )


# --- Lecture -----------------------------------------------------------------------


def _state(request: DocumentRequest, deposits: List[ClientDeposit], justified: set) -> str:
    if request.closed_as:
        return request.closed_as
    if request.linked_entry_id in justified:
        return ACCEPTEE
    if any(d.status == RECUE for d in deposits):
        return A_VERIFIER
    # Une demande rouverte après une acceptation redevient à fournir
    return A_RENVOYER if deposits and deposits[-1].status == REFUSEE else A_FOURNIR


def _load(db: Session, company_ids: Optional[List[int]] = None):
    """Demandes avec leur état, et dépôts, d'un ou de plusieurs dossiers."""
    requests, deposits = db.query(DocumentRequest), db.query(ClientDeposit)
    linked = [
        db.query(t.linked_entry_id).join(DocumentRequest, DocumentRequest.linked_entry_id == t.linked_entry_id) for t in (GedDocument, FacturXInvoice)
    ]
    if company_ids is not None:
        requests = requests.filter(DocumentRequest.company_id.in_(company_ids))
        deposits = deposits.filter(ClientDeposit.company_id.in_(company_ids))
        linked = [q.filter(DocumentRequest.company_id.in_(company_ids)) for q in linked]
    deposits = deposits.order_by(ClientDeposit.id).all()
    by_request: Dict[int, List[ClientDeposit]] = defaultdict(list)
    for d in deposits:
        by_request[d.request_id].append(d)
    justified = {i for q in linked for (i,) in q}
    return [(r, _state(r, by_request[r.id], justified)) for r in requests.order_by(DocumentRequest.id)], deposits


def _is_late(request: DocumentRequest, state: str) -> bool:
    return state in WAITING_FOR_CLIENT and request.due_on is not None and request.due_on < date.today()


def _is_visible(request: DocumentRequest) -> bool:
    return request.available_on is None or request.available_on <= date.today()


def _request_out(r: DocumentRequest, state: str) -> dict:
    return {
        "id": r.id,
        "title": r.title,
        "detail": r.detail,
        "category": r.category,
        "due_on": r.due_on.isoformat() if r.due_on else None,
        "state": state,
        "late": _is_late(r, state),
    }


def _deposit_out(d: ClientDeposit) -> dict:
    return {
        "id": d.id,
        "request_id": d.request_id,
        "filename": d.filename,
        "comment": d.comment,
        "status": d.status,
        "refusal_reason": d.refusal_reason,
        "deposited_at": f"{d.deposited_at.isoformat()}Z",
        "deposited_by": d.deposited_by,
        "has_file": d.ged_document_id is not None,
    }


def _shared_out(db: Session, company_id: int) -> List[dict]:
    rows = (
        db.query(SharedDocument, GedDocument)
        .join(GedDocument, GedDocument.id == SharedDocument.ged_document_id)
        .filter(SharedDocument.company_id == company_id, GedDocument.company_id == company_id)
        .order_by(SharedDocument.id.desc())
    )
    return [
        {"id": s.id, "ged_document_id": g.id, "label": s.label or g.filename, "filename": g.filename, "shared_at": f"{s.shared_at.isoformat()}Z"}
        for s, g in rows
    ]


def cabinet_view(db: Session, company_id: int) -> dict:
    company = get_company(db, company_id)
    requests, deposits = _load(db, [company_id])
    clients = (
        db.query(LocalUser)
        .join(DossierAccess, DossierAccess.user_id == LocalUser.id)
        .filter(DossierAccess.company_id == company_id, LocalUser.role == ROLE_CLIENT, LocalUser.is_active.is_(True))
        .order_by(LocalUser.full_name)
    )
    return {
        "company_id": company_id,
        "requests": [
            {
                **_request_out(r, state),
                "linked_entry_id": r.linked_entry_id,
                "available_on": r.available_on.isoformat() if r.available_on else None,
                "upcoming": not _is_visible(r),
                "created_by": r.created_by,
            }
            for r, state in requests
        ],
        "deposits": [{**_deposit_out(d), "ged_document_id": d.ged_document_id} for d in reversed(deposits)],
        "shared": _shared_out(db, company_id),
        "clients": [c.full_name for c in clients],
        "reminder": reminder_text(company, requests),
    }


def client_view(db: Session, company_id: int) -> dict:
    """Ce que voit le client : ni numéro d'écriture, ni demande annulée ou à venir, ni nom des collaborateurs."""
    company = get_company(db, company_id)
    requests, deposits = _load(db, [company_id])
    return {
        "company_id": company_id,
        "name": company.name,
        "requests": [_request_out(r, state) for r, state in requests if state != ANNULEE and _is_visible(r)],
        "deposits": [_deposit_out(d) for d in reversed(deposits)],
        "shared": [{k: s[k] for k in ("id", "label", "filename", "shared_at")} for s in _shared_out(db, company_id)],
        "max_file_mb": MAX_FILE_MB,
        "accepted_types": sorted(FILE_TYPES),
        "read_only": company.archived_at is not None,
    }


def overview(db: Session) -> List[dict]:
    """Avancement de la collecte dans tous les dossiers visibles."""
    companies = db.query(Company).filter(Company.archived_at.is_(None)).order_by(Company.name).all()
    requests, deposits = _load(db)
    counts = {c.id: {"company_id": c.id, "name": c.name, "waiting": 0, "late": 0, "to_check": 0} for c in companies}
    for r, state in requests:
        if r.company_id in counts and state in WAITING_FOR_CLIENT and _is_visible(r):
            counts[r.company_id]["waiting"] += 1
            counts[r.company_id]["late"] += _is_late(r, state)
    for d in deposits:
        if d.company_id in counts and d.status == RECUE:
            counts[d.company_id]["to_check"] += 1
    return [c for c in counts.values() if c["waiting"] or c["to_check"]]


def reminder_text(company: Company, requests: list) -> str:
    """Relance prête à copier dans un e-mail ou un SMS : ZLCompta n'envoie rien lui-même."""
    waiting = [r for r, state in requests if state in WAITING_FOR_CLIENT and _is_visible(r)]
    if not waiting:
        return ""
    waiting.sort(key=lambda r: (r.due_on or date.max, r.id))
    lines = [f"- {r.title}" + (f" (avant le {jour(r.due_on)})" if r.due_on else "") for r in waiting]
    return (
        f"Bonjour,\n\nPour tenir la comptabilité de {company.name}, il nous manque {len(waiting)} pièce{'s' if len(waiting) > 1 else ''} :\n\n"
        + "\n".join(lines)
        + "\n\nVous pouvez les déposer dans votre espace client. Une photo lisible ou le PDF suffit.\n\nMerci d'avance."
    )


# --- Demandes ----------------------------------------------------------------------


def _new_request(db: Session, company_id: int, **values) -> DocumentRequest:
    if values.get("category") not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Type de pièce inconnu.")
    request = DocumentRequest(company_id=company_id, created_by=current_actor_name(), **values)
    db.add(request)
    return request


def _clean_title(title: str) -> str:
    title = title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Indiquez la pièce demandée.")
    return title[:200]


def create_request(
    db: Session, company_id: int, *, title: str, detail: str, category: str, fiscal_year_id: Optional[int], due_on: Optional[date]
) -> None:
    get_company(db, company_id)
    _year(db, company_id, fiscal_year_id)
    _new_request(db, company_id, title=_clean_title(title), detail=detail.strip(), category=category, fiscal_year_id=fiscal_year_id, due_on=due_on)
    db.commit()


def create_monthly_requests(
    db: Session, company_id: int, *, title: str, detail: str, category: str, first_month: date, last_month: date, due_day: int
) -> int:
    """Une demande par mois, visible du client une fois le mois terminé. Renvoie le nombre de demandes ajoutées."""
    get_company(db, company_id)
    title = _clean_title(title)[:170]
    count = (last_month.year - first_month.year) * 12 + last_month.month - first_month.month + 1
    if not 1 <= count <= 24:
        raise HTTPException(status_code=400, detail="Choisissez une période de 1 à 24 mois.")
    take_write_lock(db, company_id)
    existing = {t for (t,) in db.query(DocumentRequest.title).filter(DocumentRequest.company_id == company_id, DocumentRequest.closed_as != ANNULEE)}
    created = 0
    for i in range(count):
        year, month = divmod(first_month.year * 12 + first_month.month - 1 + i, 12)
        month_title = f"{title}, {_MONTHS[month]} {year}"
        if month_title in existing:
            continue
        month_end = date(year, month + 1, monthrange(year, month + 1)[1])
        available = month_end + timedelta(days=1)
        fy = _year_of(db, company_id, month_end)
        _new_request(
            db, company_id, title=month_title, detail=detail.strip(), category=category, fiscal_year_id=fy.id if fy else None, available_on=available,
            due_on=available.replace(day=min(due_day, monthrange(available.year, available.month)[1])),
        )
        created += 1
    db.commit()
    return created


def _missing(db: Session, company_id: int, fiscal_year_id: int) -> list:
    company, fy = get_company(db, company_id), _year(db, company_id, fiscal_year_id)
    asked = {
        i for (i,) in db.query(DocumentRequest.linked_entry_id).filter(DocumentRequest.company_id == company_id, DocumentRequest.closed_as != ANNULEE)
    }
    return [m for m in etudier(db, company, fy)[1] if m.ecriture.id not in asked]


def missing_invoices(db: Session, company_id: int, fiscal_year_id: int) -> List[dict]:
    """Écritures sans facture, absentes de la GED et pas encore demandées. Celles qui portent de la TVA viennent d'abord."""
    return [
        {
            "entry_id": m.ecriture.id,
            "date": (m.ecriture.piece_date or m.ecriture.ecriture_date).isoformat(),
            "party": m.tiers,
            "piece_ref": m.ecriture.piece_ref or "",
            "amount": m.ttc / 100,
            "vat": max(m.tva, 0) / 100,
        }
        for m in _missing(db, company_id, fiscal_year_id)
    ]


def request_missing_invoices(db: Session, company_id: int, fiscal_year_id: int, entry_ids: List[int], due_on: Optional[date]) -> int:
    wanted = set(entry_ids)
    take_write_lock(db, company_id)  # deux clics ou deux collaborateurs ne demandent pas deux fois la même facture
    chosen = [m for m in _missing(db, company_id, fiscal_year_id) if m.ecriture.id in wanted]
    for m in chosen:
        e = m.ecriture
        _new_request(
            db, company_id, title=f"Facture {m.tiers[:120]}, {euros(m.ttc)}", category="ACHATS", fiscal_year_id=fiscal_year_id, due_on=due_on, linked_entry_id=e.id,
            detail=f"Opération du {jour(e.piece_date or e.ecriture_date)}" + (f", référence {e.piece_ref}" if e.piece_ref else ""),
        )
    db.commit()
    return len(chosen)


def close_request(db: Session, company_id: int, request_id: int, closed_as: str) -> None:
    """Pièce reçue autrement, demande annulée, ou demande rouverte (`closed_as` vide)."""
    if closed_as not in ("", ACCEPTEE, ANNULEE):
        raise HTTPException(status_code=400, detail="État inconnu.")
    _find(db, DocumentRequest, company_id, request_id, "Demande introuvable.").closed_as = closed_as
    db.commit()


# --- Dépôts ------------------------------------------------------------------------


def _checked_type(filename: str, content: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in FILE_TYPES:
        raise HTTPException(status_code=400, detail="Format non accepté. Envoyez un PDF, une photo (JPG ou PNG), un tableur ou un document Word.")
    if not content:
        raise HTTPException(status_code=400, detail="Ce fichier est vide.")
    if len(content) > MAX_FILE_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Fichier trop volumineux : {MAX_FILE_MB} Mo au maximum.")
    if suffix in _SIGNATURES and not content.startswith(_SIGNATURES[suffix]):
        raise HTTPException(status_code=400, detail="Ce fichier est abîmé ou son contenu ne correspond pas à son nom.")
    return FILE_TYPES[suffix]


def _open_request(db: Session, company_id: int, request_id: int) -> DocumentRequest:
    requests, _ = _load(db, [company_id])
    found = next(((r, s) for r, s in requests if r.id == request_id and s != ANNULEE and _is_visible(r)), None)
    if found is None:
        raise HTTPException(status_code=404, detail="Cette demande n'existe plus.")
    if found[1] == ACCEPTEE:
        raise HTTPException(status_code=409, detail="Le cabinet a déjà reçu cette pièce.")
    return found[0]


def deposit(
    db: Session, company_id: int, *, request_id: Optional[int], category: str, comment: str, filename: str = "", content: Optional[bytes] = None
) -> dict:
    get_company(db, company_id)
    refuse_if_archived(db, company_id)
    comment = comment.strip()[:2000]
    request = _open_request(db, company_id, request_id) if request_id is not None else None
    if content is None and not (request and comment):
        raise HTTPException(status_code=400, detail="Joignez un fichier, ou expliquez pourquoi vous n'avez pas la pièce.")
    category = request.category if request else category
    if category not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Type de pièce inconnu.")
    since = datetime.utcnow() - timedelta(days=1)
    if db.query(ClientDeposit).filter(ClientDeposit.company_id == company_id, ClientDeposit.deposited_at > since).count() >= MAX_DEPOSITS_PER_DAY:
        raise HTTPException(status_code=429, detail="Trop d'envois aujourd'hui. Réessayez demain ou contactez le cabinet.")

    doc = None
    if content is not None:
        filename = Path(filename.replace("\\", "/")).name[-200:]
        mime_type = _checked_type(filename, content)
        # Une demande sans exercice (relevé d'un mois hors des exercices du dossier) n'est pas rangée dans celui d'aujourd'hui
        fy = _year(db, company_id, request.fiscal_year_id) if request else _year_of(db, company_id, date.today())
        # Sans exercice ouvert, la pièce reste visible au cabinet dans tous les exercices
        fy_id = fy.id if fy and not fy.is_closed else None
        store = dict(db=db, company_id=company_id, fiscal_year_id=fy_id, folder="ANNUEL", category=category, filename=filename, mime_type=mime_type, file_bytes=content)
        try:
            doc = save_ged_document(**store, run_ocr=category in _READ_BY_OCR)
        except HTTPException:
            raise
        except Exception:
            # Le client a fait sa part : une pièce que l'OCR ne sait pas lire est gardée, à saisir à la main
            logger.exception("Lecture OCR impossible pour un dépôt client du dossier %s", company_id)
            db.rollback()
            doc = save_ged_document(**store, run_ocr=False)

    row = ClientDeposit(
        company_id=company_id, request_id=request_id, ged_document_id=doc.id if doc else None, filename=filename if doc else "", comment=comment, deposited_by=current_actor_name(),
    )
    db.add(row)
    db.flush()
    append_audit_block(db, company_id, "CLIENT_DEPOT", f"DEPOT-{row.id}", {"fichier": row.filename, "demande": request_id, "ged": row.ged_document_id})
    db.commit()
    return _deposit_out(row)


def accept_deposit(db: Session, company_id: int, deposit_id: int) -> dict:
    """Accepte l'envoi, clôt la demande et rattache la pièce à l'écriture qui l'attendait."""
    row = _pending(db, company_id, deposit_id)
    row.status = ACCEPTEE
    attached = False
    if row.request_id:
        request = _find(db, DocumentRequest, company_id, row.request_id, "Demande introuvable.")
        if not request.closed_as:
            request.closed_as = ACCEPTEE
        attached = _attach(db, request, row)
    append_audit_block(db, company_id, "CLIENT_DEPOT_ACCEPTE", f"DEPOT-{row.id}", {"fichier": row.filename, "rattachee": attached})
    db.commit()
    return {"attached": attached}


def _attach(db: Session, request: DocumentRequest, row: ClientDeposit) -> bool:
    if not request.linked_entry_id or not row.ged_document_id:
        return False
    doc = _find(db, GedDocument, request.company_id, row.ged_document_id, "Pièce introuvable.")
    entry = _find(db, JournalEntry, request.company_id, request.linked_entry_id, "Écriture introuvable.")
    fy = db.get(FiscalYear, entry.fiscal_year_id)
    if doc.linked_entry_id or (fy and fy.is_closed):
        return False
    doc.linked_entry_id = entry.id
    doc.status = "RATTACHEE"
    append_audit_block(db, request.company_id, "GED_ATTACH", entry.ecriture_num, {"doc_id": doc.id, "filename": doc.filename, "entry_id": entry.id})
    return True


def refuse_deposit(db: Session, company_id: int, deposit_id: int, reason: str) -> Optional[GedDocument]:
    """Refuse l'envoi, avec un motif que lit le client. Renvoie la pièce à retirer de la GED, s'il y en a une."""
    reason = reason.strip()
    if not reason:
        raise HTTPException(status_code=400, detail="Indiquez au client pourquoi sa pièce est refusée.")
    row = _pending(db, company_id, deposit_id)
    doc = db.query(GedDocument).filter(GedDocument.id == row.ged_document_id, GedDocument.company_id == company_id).first() if row.ged_document_id else None
    if doc and doc.linked_entry_id:
        raise HTTPException(status_code=409, detail="Cette pièce justifie déjà une écriture : détachez-la dans la GED avant de la refuser.")
    row.status, row.refusal_reason, row.ged_document_id = REFUSEE, reason[:1000], None
    append_audit_block(db, company_id, "CLIENT_DEPOT_REFUSE", f"DEPOT-{row.id}", {"fichier": row.filename, "motif": reason[:200]})
    fy = db.get(FiscalYear, doc.fiscal_year_id) if doc and doc.fiscal_year_id else None
    return None if fy and fy.is_closed else doc  # les archives d'un exercice clôturé ne se suppriment pas


def _pending(db: Session, company_id: int, deposit_id: int) -> ClientDeposit:
    take_write_lock(db, company_id)
    row = _find(db, ClientDeposit, company_id, deposit_id, "Envoi introuvable.")
    if row.status != RECUE:
        raise HTTPException(status_code=409, detail="Un collègue a déjà traité cet envoi.")
    return row


# --- Documents partagés ------------------------------------------------------------


def share(db: Session, company_id: int, ged_document_id: int, label: str) -> None:
    doc = _find(db, GedDocument, company_id, ged_document_id, "Pièce introuvable.")
    take_write_lock(db, company_id)
    if not db.query(SharedDocument.id).filter(SharedDocument.company_id == company_id, SharedDocument.ged_document_id == doc.id).first():
        db.add(SharedDocument(company_id=company_id, ged_document_id=doc.id, label=label.strip()[:200], shared_by=current_actor_name()))
        append_audit_block(db, company_id, "CLIENT_PARTAGE", f"GED-{doc.id}", {"fichier": doc.filename})
    db.commit()


def unshare(db: Session, company_id: int, shared_id: int) -> None:
    row = _find(db, SharedDocument, company_id, shared_id, "Document introuvable.")
    append_audit_block(db, company_id, "CLIENT_PARTAGE_RETIRE", f"GED-{row.ged_document_id}", {})
    db.delete(row)
    db.commit()


def client_file(db: Session, company_id: int, *, deposit_id: Optional[int] = None, shared_id: Optional[int] = None) -> GedDocument:
    """Pièce que le client peut télécharger : un de ses envois, ou un document partagé. Rien d'autre de la GED."""
    missing = "Ce document n'est plus disponible."
    row = _find(db, ClientDeposit, company_id, deposit_id, missing) if deposit_id is not None else _find(db, SharedDocument, company_id, shared_id, missing)
    if row.ged_document_id is None:
        raise HTTPException(status_code=404, detail=missing)
    return _find(db, GedDocument, company_id, row.ged_document_id, missing)
