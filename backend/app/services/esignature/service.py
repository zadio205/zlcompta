"""
Orchestration de la signature électronique OpenSign dans ZLCompta.

Flux :
1. ``send_proposition`` / ``send_ged_document`` : génère/charge le PDF, place les zones de
   signature et crée le document chez OpenSign (les signataires reçoivent l'e-mail d'OpenSign).
2. ``handle_webhook_event`` : OpenSign notifie viewed / signed / completed / declined…
   L'évènement n'est jamais cru sur parole : le document est relu via l'API avant tout
   téléchargement du PDF signé.
3. ``sync_request`` : relecture manuelle du statut (utile pour l'app desktop, sans URL publique
   pour recevoir les webhooks).
4. Une fois signé : le PDF signé est archivé dans la GED (dossier PERMANENT) et une proposition
   d'honoraires / lettre de mission passe automatiquement au statut « acceptée ».
"""
from __future__ import annotations

import io
import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...models import Company, CrmProposition, CrmProspect, GedDocument, SignatureRequest, ThirdParty
from .opensign import (
    FINAL_STATUSES,
    STATUS_RANK,
    EVENT_STATUS_MAP,
    OpenSignClient,
    OpenSignError,
    OpenSignNotConfigured,
    OpenSignSettings,
    certificate_url_from_document,
    signed_file_url_from_document,
    status_from_document,
)

log = logging.getLogger("zlcompta.esignature")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------

def get_status() -> dict:
    s = OpenSignSettings.from_env()
    return {
        "provider": "opensign",
        "configured": s.configured,
        "api_url": s.api_url,
        "webhook_secret_configured": bool(s.webhook_secret),
        "webhook_path": "/api/esignature/opensign/webhook?token=<OPENSIGN_WEBHOOK_SECRET>",
        "default_expiry_days": s.expiry_days,
    }


def _client() -> OpenSignClient:
    try:
        return OpenSignClient()
    except OpenSignNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _now() -> datetime:
    return datetime.utcnow()


def _append_event(req: SignatureRequest, event: str, detail: Optional[dict] = None) -> None:
    try:
        events = json.loads(req.events_json or "[]")
    except ValueError:
        events = []
    events.append({"event": event, "at": _now().isoformat(timespec="seconds"), **(detail or {})})
    req.events_json = json.dumps(events[-50:], ensure_ascii=False)


def _set_status(req: SignatureRequest, new_status: Optional[str]) -> bool:
    """Applique un statut sans régression (un statut final ne bouge plus). Retourne True si changé."""
    if not new_status or new_status == req.status:
        return False
    if req.status in FINAL_STATUSES:
        return False
    if new_status not in FINAL_STATUSES and STATUS_RANK.get(new_status, 0) < STATUS_RANK.get(req.status, 0):
        return False
    req.status = new_status
    return True


def _pdf_layout(pdf_bytes: bytes) -> tuple[int, float, float]:
    """(nombre de pages, largeur, hauteur) de la dernière page, en points PDF."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        pages = len(reader.pages)
        box = reader.pages[-1].mediabox
        return pages, float(box.width), float(box.height)
    except Exception as exc:  # PDF illisible
        raise HTTPException(status_code=400, detail=f"PDF illisible : {exc}") from exc


def _default_widgets(pdf_bytes: bytes, slot: int) -> List[Dict[str, Any]]:
    """Zones signature + date en bas de la dernière page (origine en haut à gauche, comme OpenSign).

    slot 0 = colonne de droite (client), slot 1 = colonne de gauche (cabinet), etc.
    """
    pages, width, height = _pdf_layout(pdf_bytes)
    col_w = 190.0
    x = width - 50 - col_w - slot * (col_w + 30)
    x = max(30.0, x)
    y = height - 150
    return [
        {"type": "name", "page": pages, "x": round(x), "y": round(y - 22), "w": 160, "h": 16, "options": {"required": True, "name": "Nom"}},
        {"type": "signature", "page": pages, "x": round(x), "y": round(y), "w": 170, "h": 50},
        {"type": "date", "page": pages, "x": round(x), "y": round(y + 56), "w": 110, "h": 18, "options": {"required": True, "format": "dd/MM/yyyy", "name": "Date"}},
    ]


def _normalize_signers(raw: List[Dict[str, Any]], pdf_bytes: bytes) -> List[Dict[str, Any]]:
    signers: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for i, s in enumerate(raw):
        email = str(s.get("email") or "").strip()
        name = str(s.get("name") or "").strip()
        if not _EMAIL_RE.match(email):
            raise HTTPException(status_code=400, detail=f"E-mail du signataire invalide : « {email or '—'} ».")
        if email.lower() in seen:
            raise HTTPException(status_code=400, detail=f"Signataire en double : {email}.")
        seen.add(email.lower())
        widgets = s.get("widgets") or _default_widgets(pdf_bytes, slot=i)
        signers.append(
            {
                "role": str(s.get("role") or f"Signataire {i + 1}")[:60],
                "name": name or email.split("@")[0],
                "email": email,
                "phone": str(s.get("phone") or ""),
                "widgets": widgets,
            }
        )
    if not signers:
        raise HTTPException(status_code=400, detail="Au moins un signataire (nom + e-mail) est requis.")
    return signers


def serialize_request(req: SignatureRequest) -> dict:
    try:
        signers = json.loads(req.signers_json or "[]")
    except ValueError:
        signers = []
    try:
        events = json.loads(req.events_json or "[]")
    except ValueError:
        events = []
    return {
        "id": req.id,
        "provider": req.provider,
        "source_type": req.source_type,
        "source_id": req.source_id,
        "title": req.title,
        "external_id": req.external_id,
        "status": req.status,
        "signers": [{k: v for k, v in s.items() if k != "widgets"} for s in signers],
        "signing_url": req.signing_url or "",
        "certificate_url": req.certificate_url or "",
        "signed_ged_document_id": req.signed_ged_document_id,
        "events": events,
        "error_message": req.error_message or "",
        "created_by": req.created_by,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "updated_at": req.updated_at.isoformat() if req.updated_at else None,
        "completed_at": req.completed_at.isoformat() if req.completed_at else None,
    }


def _active_request(db: Session, company_id: int, source_type: str, source_id: int) -> Optional[SignatureRequest]:
    return (
        db.query(SignatureRequest)
        .filter(
            SignatureRequest.company_id == company_id,
            SignatureRequest.source_type == source_type,
            SignatureRequest.source_id == source_id,
            SignatureRequest.status.in_(["ENVOYE", "VU", "SIGNE_PARTIEL"]),
        )
        .first()
    )


# ---------------------------------------------------------------------------
# Envoi en signature
# ---------------------------------------------------------------------------

def _create(
    db: Session,
    company_id: int,
    source_type: str,
    source_id: int,
    title: str,
    pdf_bytes: bytes,
    raw_signers: List[Dict[str, Any]],
    note: str,
    expiry_days: Optional[int],
    actor: str,
) -> SignatureRequest:
    if _active_request(db, company_id, source_type, source_id):
        raise HTTPException(status_code=409, detail="Une demande de signature est déjà en cours pour ce document.")
    signers = _normalize_signers(raw_signers, pdf_bytes)
    client = _client()

    req = SignatureRequest(
        company_id=company_id,
        provider="opensign",
        source_type=source_type,
        source_id=source_id,
        title=title[:250],
        status="BROUILLON",
        signers_json=json.dumps(signers, ensure_ascii=False),
        created_by=actor[:120],
    )
    db.add(req)
    db.flush()
    try:
        result = client.create_document(
            pdf_bytes,
            title=title,
            signers=signers,
            note=note,
            description=f"ZLCompta — {source_type.lower()} #{source_id}",
            expiry_days=expiry_days,
        )
    except OpenSignError as exc:
        req.status = "ERREUR"
        req.error_message = str(exc)[:1000]
        _append_event(req, "error", {"message": str(exc)[:300]})
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    req.external_id = str(result.get("objectId") or result.get("document_id") or result.get("id") or "") or None
    req.signing_url = str(result.get("url") or "")
    req.status = "ENVOYE"
    req.error_message = ""
    _append_event(req, "created", {"external_id": req.external_id})
    db.commit()
    db.refresh(req)
    return req


def _default_proposition_signer(db: Session, pr: CrmProposition) -> Optional[Dict[str, Any]]:
    if pr.third_party_id:
        tp = db.query(ThirdParty).filter(ThirdParty.id == pr.third_party_id).first()
        if tp and tp.email:
            return {"name": tp.contact_name or tp.name, "email": tp.email, "phone": tp.phone or "", "role": "Client"}
    if pr.prospect_id:
        p = db.query(CrmProspect).filter(CrmProspect.id == pr.prospect_id).first()
        if p and (p.contact_email or p.email):
            return {"name": p.contact_nom or p.raison_sociale, "email": p.contact_email or p.email, "phone": p.telephone or "", "role": "Client"}
    return None


def send_proposition(
    db: Session,
    company_id: int,
    prop_id: int,
    signers: Optional[List[Dict[str, Any]]] = None,
    cosign_cabinet: bool = False,
    note: str = "",
    expiry_days: Optional[int] = None,
    actor: str = "Cabinet",
) -> SignatureRequest:
    """Envoie une proposition d'honoraires / lettre de mission du CRM en signature."""
    from ..crm_mzc import generate_proposition_pdf

    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    pr = db.query(CrmProposition).filter(CrmProposition.id == prop_id, CrmProposition.company_id == company_id).first()
    if not pr:
        raise HTTPException(status_code=404, detail="Proposition introuvable.")
    if pr.statut in ("acceptee", "refusee"):
        raise HTTPException(status_code=400, detail="Cette proposition a déjà été décidée.")

    raw = list(signers or [])
    if not raw:
        default = _default_proposition_signer(db, pr)
        if not default:
            raise HTTPException(status_code=400, detail="Aucun e-mail client connu : renseignez le signataire.")
        raw.append(default)
    if cosign_cabinet:
        if not company.director_email:
            raise HTTPException(status_code=400, detail="E-mail du dirigeant du cabinet manquant pour la contre-signature.")
        raw.append({"name": company.director_name or company.name, "email": company.director_email, "role": "Cabinet"})

    pdf_bytes = generate_proposition_pdf(db, company, pr)
    req = _create(
        db, company_id, "PROPOSITION", prop_id, pr.titre, pdf_bytes, raw,
        note or f"Merci de signer électroniquement : {pr.titre}", expiry_days, actor,
    )
    if pr.statut == "brouillon":
        pr.statut = "envoyee"
        pr.envoyee_le = _now()
        db.commit()
    return req


def send_ged_document(
    db: Session,
    company_id: int,
    doc_id: int,
    signers: List[Dict[str, Any]],
    note: str = "",
    expiry_days: Optional[int] = None,
    actor: str = "Cabinet",
) -> SignatureRequest:
    """Envoie une pièce PDF de la GED (statuts, PV d'AG, liasse, attestation…) en signature."""
    from pathlib import Path

    doc = db.query(GedDocument).filter(GedDocument.id == doc_id, GedDocument.company_id == company_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Pièce GED introuvable.")
    path = Path(doc.file_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Fichier GED absent du disque.")
    pdf_bytes = path.read_bytes()
    if not pdf_bytes.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Seuls les documents PDF peuvent être envoyés en signature.")
    title = Path(doc.filename).stem or f"Document {doc_id}"
    return _create(db, company_id, "GED_DOCUMENT", doc_id, title, pdf_bytes, signers, note, expiry_days, actor)


# ---------------------------------------------------------------------------
# Suivi du statut (webhook + synchronisation)
# ---------------------------------------------------------------------------

def _on_completed(db: Session, req: SignatureRequest, client: OpenSignClient, remote: Dict[str, Any]) -> None:
    from ..ged_ocr import save_ged_document

    req.completed_at = req.completed_at or _now()
    req.signed_file_url = signed_file_url_from_document(remote) or req.signed_file_url
    req.certificate_url = certificate_url_from_document(remote) or req.certificate_url

    if not req.signed_ged_document_id and req.signed_file_url:
        try:
            pdf = client.download(req.signed_file_url)
        except OpenSignError as exc:
            req.error_message = f"PDF signé non archivé : {exc}"[:1000]
            _append_event(req, "archive_failed", {"message": str(exc)[:300]})
        else:
            safe_title = re.sub(r"[^\w.-]+", "_", req.title, flags=re.UNICODE).strip("_")[:80] or "document"
            category = "LETTRE_MISSION" if req.source_type == "PROPOSITION" else "DOCUMENT_SIGNE"
            ged = save_ged_document(
                db, req.company_id, None, "PERMANENT", category,
                f"{safe_title}_signe.pdf", "application/pdf", pdf, run_ocr=False,
            )
            ged.status = "SIGNE"
            req.signed_ged_document_id = ged.id
            req.error_message = ""
            _append_event(req, "archived", {"ged_document_id": ged.id})

    if req.source_type == "PROPOSITION":
        from ..crm_mzc import decide_proposition

        pr = db.query(CrmProposition).filter(CrmProposition.id == req.source_id).first()
        if pr and pr.statut not in ("acceptee", "refusee"):
            decide_proposition(db, req.company_id, pr.id, True, actor="Signature électronique OpenSign")


def _on_declined(db: Session, req: SignatureRequest, reason: str) -> None:
    if req.source_type == "PROPOSITION":
        from ..crm_mzc import decide_proposition

        pr = db.query(CrmProposition).filter(CrmProposition.id == req.source_id).first()
        if pr and pr.statut not in ("acceptee", "refusee"):
            decide_proposition(
                db, req.company_id, pr.id, False,
                motif_refus=reason or "Signature refusée via OpenSign", actor="Signature électronique OpenSign",
            )


def _apply_remote(db: Session, req: SignatureRequest, client: OpenSignClient, remote: Dict[str, Any], hint: Optional[str] = None, reason: str = "") -> None:
    # Statut lu via l'API, affiné par l'évènement webhook (authentifié par secret) : « inprogress »
    # côté API ne distingue pas « vu » de « signé par un des signataires ». Jamais de régression.
    changed = _set_status(req, status_from_document(remote))
    changed = _set_status(req, hint) or changed
    if req.status == "SIGNE" and (changed or not req.signed_ged_document_id):
        _on_completed(db, req, client, remote)
    elif req.status == "REFUSE" and changed:
        _on_declined(db, req, reason or str(remote.get("DeclineReason") or remote.get("declineReason") or ""))


def sync_request(db: Session, company_id: int, req_id: int) -> SignatureRequest:
    req = db.query(SignatureRequest).filter(SignatureRequest.id == req_id, SignatureRequest.company_id == company_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Demande de signature introuvable.")
    if not req.external_id:
        raise HTTPException(status_code=400, detail="Cette demande n'a pas été transmise à OpenSign.")
    client = _client()
    try:
        remote = client.get_document(req.external_id)
    except OpenSignError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    _apply_remote(db, req, client, remote)
    _append_event(req, "sync", {"status": req.status})
    db.commit()
    db.refresh(req)
    return req


def revoke_request(db: Session, company_id: int, req_id: int, actor: str = "Cabinet") -> SignatureRequest:
    req = db.query(SignatureRequest).filter(SignatureRequest.id == req_id, SignatureRequest.company_id == company_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Demande de signature introuvable.")
    if req.status in FINAL_STATUSES:
        raise HTTPException(status_code=400, detail="Cette demande est déjà clôturée.")
    if req.external_id:
        try:
            _client().revoke_document(req.external_id)
        except OpenSignError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    req.status = "ANNULE"
    _append_event(req, "revoked", {"by": actor[:120]})
    db.commit()
    db.refresh(req)
    return req


def handle_webhook_event(db: Session, payload: Dict[str, Any]) -> dict:
    """Traite un évènement webhook OpenSign. Retourne un accusé de réception."""
    event = str(payload.get("event") or payload.get("type") or "").strip().lower()
    external_id = str(payload.get("objectId") or payload.get("document_id") or payload.get("documentId") or "").strip()
    if not external_id:
        return {"ok": True, "ignored": "objectId manquant"}
    req = db.query(SignatureRequest).filter(SignatureRequest.external_id == external_id).first()
    if not req:
        # Document créé hors ZLCompta : on accuse réception pour éviter les relances.
        return {"ok": True, "ignored": "document inconnu"}

    actor = payload.get("signer") or payload.get("viewedBy") or payload.get("declinedBy") or ""
    if isinstance(actor, dict):
        actor = actor.get("email") or actor.get("name") or ""
    _append_event(req, event or "unknown", {"by": str(actor)[:150]} if actor else None)

    hint = EVENT_STATUS_MAP.get(event)
    try:
        client = OpenSignClient()
        remote = client.get_document(external_id)
    except OpenSignError as exc:
        # API momentanément indisponible : on n'applique que les statuts intermédiaires.
        log.warning("Webhook OpenSign : relecture du document %s impossible (%s)", external_id, exc)
        if hint and hint not in FINAL_STATUSES:
            _set_status(req, hint)
        db.commit()
        return {"ok": True, "status": req.status, "verified": False}

    reason = str(payload.get("reason") or payload.get("declineReason") or payload.get("declinedReason") or "")
    _apply_remote(db, req, client, remote, hint=hint, reason=reason)
    db.commit()
    return {"ok": True, "status": req.status, "verified": True}
