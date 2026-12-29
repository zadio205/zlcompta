"""
Envoi automatique des factures d'une TPE ou PME à son cabinet d'expertise comptable.

L'entreprise se relie avec le code d'accès que lui donne son cabinet (voir `routers/client_codes.py`), puis choisit ce qu'elle
envoie et depuis quelle date. Chaque facture arrive ensuite dans l'espace client du cabinet, comme si elle l'y avait déposée.

- Rien ne part avant l'accord de l'entreprise, ni pendant une suspension.
- Ce qui reste à envoyer n'est pas noté : il se déduit des factures et des envois faits. Un cabinet éteint retarde, sans rien perdre.
- Avant d'envoyer, la liste du cabinet est relue : une réponse perdue en route ne provoque pas de second envoi.
- Le code personnel que demande le cabinet est tiré au sort et gardé chiffré : l'envoi se passe de l'utilisateur.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import List, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..access_code import AccessCode, InvalidCode, decode
from ..actor import UNKNOWN_ACTOR
from ..auth.context import ROLE_CLIENT
from ..auth.devices import check_pin_choice
from ..cabinet_link import UNREACHABLE, CabinetUnreachable, trusted, updated_cookies
from ..database import DATA_DIR, SessionLocal, take_write_lock
from ..models import CabinetSending, CommercialDoc, Company, FacturXInvoice, FiscalYear, GedDocument, PurchaseInvoice, ThirdParty
from ..secret_store import UnreadableSecret, decrypt_secret, encrypt_secret, write_private
from .cabinet import PLACEHOLDER_FULL_NAME
from .logo import get_logo
from .paf import append_audit_block
from .pdf_engine import build_facturx_hybrid_pdf
from .storage import resolve_ged_path
from .usage import ENTREPRISE, get_usage

logger = logging.getLogger("zlcompta.envoi_comptable")

RECUE, ACCEPTEE, REFUSEE, ERREUR = "RECUE", "ACCEPTEE", "REFUSEE", "ERREUR"
_TO_FIX = (REFUSEE, ERREUR)
_FILE = DATA_DIR / "envoi-comptable.json"
_TIMEOUT = httpx.Timeout(60, connect=8)
_UNLOCK_EVERY = timedelta(days=7)  # le cabinet oublie un appareil resté 90 jours sans s'ouvrir
_BUTTON_SECONDS = 20  # au-delà, l'envoi demandé à l'écran se termine en arrière-plan
_SHOWN = 100
_REMOVED = "Votre cabinet ne reconnaît plus cette application. Demandez-lui un nouveau code d'accès."


class AccessRemoved(RuntimeError):
    pass


class Postponed(RuntimeError):
    """Le cabinet répond, mais ne peut rien recevoir pour l'instant. Le message s'adresse à l'entreprise."""


# --- Liaison enregistrée sur ce poste --------------------------------------------------------
_file_lock = threading.RLock()


def _load() -> Optional[dict]:
    with _file_lock:
        try:
            link = json.loads(_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            link["secret"] = json.loads(decrypt_secret(link["secret"]))
        except (ValueError, KeyError, TypeError, UnreadableSecret):  # clé de ce poste changée
            link.update(secret={"cookies": {}, "pin": ""}, removed=True, problem=_REMOVED)
        return link


def _store(link: dict) -> None:
    with _file_lock:
        write_private(_FILE, json.dumps({**link, "secret": encrypt_secret(json.dumps(link["secret"]))}, ensure_ascii=False))


def _update(link_id: str, **changes) -> None:
    """Ne touche que ces valeurs : un réglage changé pendant un envoi n'est pas écrasé, une liaison retirée ne revient pas."""
    with _file_lock:
        link = _load()
        if link and link["id"] == link_id:
            _store({**link, **changes})


def _link_of(company: Company) -> Optional[dict]:
    """Le SIREN est comparé : après une restauration, le même numéro de dossier peut désigner une autre entreprise."""
    link = _load()
    return link if link and (link["company_id"], link["siren"]) == (company.id, company.siren) else None


def _destination(link: dict) -> str:
    return f"{link['pin'] or link['site']}/{link['dossier_id']}"


# --- Échanges avec le cabinet ----------------------------------------------------------------
class _Cabinet:
    """Connexion au cabinet, dont la clé est vérifiée. Rouvre seule la session quand elle a expiré."""

    def __init__(self, code: AccessCode, cookies: dict, pin: str = ""):
        self.cookies, self.pin = dict(cookies), pin
        self.http = httpx.Client(base_url=code.site, verify=trusted(code.site, code.pin), timeout=_TIMEOUT)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.http.close()

    def _send(self, method: str, path: str, **kw) -> httpx.Response:
        system = {"darwin": "Mac OS X", "win32": "Windows"}.get(sys.platform, "Linux")
        headers = {"user-agent": f"ZLComptaApp ({system})"}
        if self.cookies:
            headers["cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        try:
            answer = self.http.request(method, path, headers=headers, **kw)
        except httpx.HTTPError:
            raise CabinetUnreachable(UNREACHABLE) from None
        self.cookies = updated_cookies(self.cookies, answer)
        if answer.status_code >= 500:
            raise CabinetUnreachable(UNREACHABLE)
        return answer

    def unlock(self) -> None:
        answer = self._send("POST", "/api/auth/appareil/deverrouiller", json={"pin": self.pin})
        if answer.status_code == 429:
            raise Postponed(_detail(answer))
        if answer.status_code != 200:
            raise AccessRemoved(_REMOVED)

    def call(self, method: str, path: str, **kw) -> httpx.Response:
        answer = self._send(method, path, **kw)
        if answer.status_code == 401:
            self.unlock()
            answer = self._send(method, path, **kw)
        if answer.status_code == 401:
            raise AccessRemoved(_REMOVED)
        return answer

    def enter(self, code: AccessCode) -> None:
        """Avant l'activation : vérifie que c'est bien un cabinet, et l'indique au portail s'il en sert plusieurs."""
        if "." in code.token:
            _read(self._send("POST", "/portail/api/entrer", json={"space": code.token.split(".")[0]}))
        if not _read(self._send("GET", "/api/auth/status")).get("by_invitation"):
            raise CabinetUnreachable("L'adresse de ce code répond, mais ce n'est pas un espace ZLCompta ouvert sur invitation.")

    def ask(self, path: str, **body) -> dict:
        return _read(self._send("POST", path, json=body))


def _detail(answer: httpx.Response) -> str:
    try:
        detail = answer.json()["detail"]
    except (ValueError, KeyError, TypeError):
        detail = None
    return detail if isinstance(detail, str) else "Votre cabinet a refusé la demande."


def _read(answer: httpx.Response):
    """Refus du cabinet pendant la liaison : son message est montré tel quel."""
    if answer.status_code >= 400:
        raise HTTPException(status_code=400, detail=_detail(answer))
    try:
        return answer.json()
    except ValueError:
        raise CabinetUnreachable(UNREACHABLE) from None


@contextmanager
def _explained():
    try:
        yield
    except InvalidCode as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except CabinetUnreachable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except (AccessRemoved, Postponed) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


# --- Se relier -------------------------------------------------------------------------------
def check_code(text: str) -> dict:
    """Première étape : à qui mène ce code, et comment arrive le code d'activation. Ne le consomme pas."""
    with _explained():
        code = decode(text)
        with _Cabinet(code, {}) as cabinet:
            cabinet.enter(code)
            person = cabinet.ask("/api/auth/invitation/apercu", token=code.token)
            if person["role"] != ROLE_CLIENT:
                raise HTTPException(status_code=400, detail="Ce code est celui d'un collaborateur du cabinet. Demandez un code d'accès client.")
            activation = cabinet.ask("/api/auth/invitation/code", token=code.token)
    giver = "" if person["invited_by"] in (PLACEHOLDER_FULL_NAME, UNKNOWN_ACTOR) else person["invited_by"]
    return {"full_name": person["full_name"], "invited_by": giver, "by_mail": activation["by_mail"], "email": activation.get("email", "")}


def _random_pin() -> str:
    while True:
        try:
            return check_pin_choice(f"{secrets.randbelow(10**6):06d}")
        except HTTPException:
            continue


def connect(db: Session, company_id: int, text: str, activation_code: str) -> dict:
    """Relie l'entreprise. Avec un nouveau code du même cabinet, les réglages et les envois déjà faits sont gardés."""
    company = db.get(Company, company_id)
    company_id, siren, since = company.id, company.siren, _year_start(db, company_id)
    db.commit()  # rien ne reste ouvert en base pendant les échanges
    pin = _random_pin()
    with _explained():
        code = decode(text)
        with _Cabinet(code, {}, pin) as cabinet:
            cabinet.enter(code)
            if cabinet.ask("/api/auth/invitation/apercu", token=code.token)["role"] != ROLE_CLIENT:
                raise HTTPException(status_code=400, detail="Ce code est celui d'un collaborateur du cabinet. Demandez un code d'accès client.")
            cabinet.ask("/api/auth/invitation/activer", token=code.token, code=activation_code, pin=pin)
            dossiers = _read(cabinet.call("GET", "/api/espace-client/dossiers"))
            cookies = cabinet.cookies
    with _file_lock:
        former = _load()
        if not former or (former["company_id"], former["siren"], former["site"], former["pin"]) != (company_id, siren, code.site, code.pin):
            former = {"dossier_id": None, "since": since.isoformat(), "purchases": True, "sales": True, "active": False, "last_success_at": None}
        if former["dossier_id"] not in {d["id"] for d in dossiers}:
            former.update(dossier_id=dossiers[0]["id"] if len(dossiers) == 1 else None, active=False)
        _store({
            **former, "id": secrets.token_hex(8), "company_id": company_id, "siren": siren, "site": code.site, "pin": code.pin, "dossiers": dossiers,
            "secret": {"cookies": cookies, "pin": pin}, "unlocked_at": datetime.utcnow().isoformat(), "problem": "", "removed": False,
        })
    wake()
    return state(db, company_id)


def _year_start(db: Session, company_id: int) -> date:
    today = date.today()
    current = db.query(FiscalYear.start_date).filter(FiscalYear.company_id == company_id, FiscalYear.start_date <= today, FiscalYear.end_date >= today).first()
    return current[0] if current else date(today.year, 1, 1)


def _needed(db: Session, company_id: int) -> dict:
    link = _link_of(db.get(Company, company_id))
    if link is None:
        raise HTTPException(status_code=409, detail="Reliez d'abord votre entreprise à votre cabinet.")
    return link


def configure(db: Session, company_id: int, *, dossier_id: Optional[int], since: date, purchases: bool, sales: bool, active: bool) -> dict:
    link = _needed(db, company_id)
    if dossier_id is not None and dossier_id not in {d["id"] for d in link["dossiers"]}:
        raise HTTPException(status_code=400, detail="Ce dossier n'est pas ouvert à votre entreprise.")
    if active and dossier_id is None:
        raise HTTPException(status_code=400, detail="Choisissez le dossier de votre entreprise chez votre cabinet.")
    if active and not (purchases or sales):
        raise HTTPException(status_code=400, detail="Choisissez au moins un type de facture à envoyer.")
    _update(link["id"], dossier_id=dossier_id, since=since.isoformat(), purchases=purchases, sales=sales, active=active)
    wake()
    return state(db, company_id)


def disconnect(db: Session, company_id: int) -> dict:
    """Le cabinet garde ce qu'il a reçu. S'il ne répond pas, il pourra retirer l'accès de son côté."""
    link = _needed(db, company_id)
    with _file_lock:
        _FILE.unlink(missing_ok=True)
    db.commit()
    try:
        with _Cabinet(AccessCode(link["site"], "", link["pin"]), link["secret"]["cookies"]) as cabinet:
            cabinet.ask("/api/auth/appareil/oublier")
    except (CabinetUnreachable, HTTPException):
        logger.info("Cabinet non prévenu de la fin de la liaison")
    return state(db, company_id)


# --- Ce qui part -----------------------------------------------------------------------------
@dataclass(frozen=True)
class Outgoing:
    kind: str  # ACHAT ou VENTE
    source_id: int  # pièce de la GED, ou facture Factur-X
    party: str
    number: str
    issue_date: date
    amount_ttc: float

    @property
    def label(self) -> str:
        return f"{self.party}, {self.number}"

    @property
    def comment(self) -> str:
        """Lu par le cabinet. Sert aussi à reconnaître un envoi déjà reçu."""
        amount = f"{self.amount_ttc:,.2f}".replace(",", " ").replace(".", ",")
        nature = "facture d'achat" if self.kind == "ACHAT" else "facture de vente"
        return f"Envoi automatique : {nature} {self.number}, {self.party}, du {self.issue_date:%d/%m/%Y}, {amount} € TTC"

    @property
    def row_key(self) -> dict:
        return {"ged_document_id" if self.kind == "ACHAT" else "facturx_invoice_id": self.source_id}

    def out(self) -> dict:
        return {"kind": self.kind, "label": self.label, "issue_date": self.issue_date.isoformat(), "amount_ttc": self.amount_ttc}


def _purchases(db: Session, link: dict):
    return db.query(PurchaseInvoice).filter(PurchaseInvoice.company_id == link["company_id"], PurchaseInvoice.issue_date >= date.fromisoformat(link["since"]))


def _waiting(db: Session, link: dict) -> List[Outgoing]:
    """Factures choisies par l'entreprise et pas encore envoyées à ce cabinet, de la plus ancienne à la plus récente."""
    company_id = link["company_id"]
    done = db.query(CabinetSending).filter(CabinetSending.company_id == company_id, CabinetSending.destination == _destination(link)).all()
    files, invoices = {s.ged_document_id for s in done}, {s.facturx_invoice_id for s in done}
    found = []
    if link["purchases"]:
        rows = _purchases(db, link).filter(PurchaseInvoice.ged_document_id.is_not(None)).join(ThirdParty, ThirdParty.id == PurchaseInvoice.third_party_id)
        found += [Outgoing("ACHAT", p.ged_document_id, name, p.number, p.issue_date, p.amount_ttc) for p, name in rows.add_columns(ThirdParty.name) if p.ged_document_id not in files]
    if link["sales"]:
        rows = db.query(FacturXInvoice).filter(
            FacturXInvoice.company_id == company_id, FacturXInvoice.direction == "SORTANTE", FacturXInvoice.issue_date >= date.fromisoformat(link["since"])
        )
        found += [Outgoing("VENTE", f.id, f.counterparty_name, f.invoice_number, f.issue_date, f.amount_ttc) for f in rows if f.id not in invoices]
    return sorted(found, key=lambda o: (o.issue_date, o.kind, o.source_id))


_KINDS = ((b"%PDF", "pdf", "application/pdf"), (b"\x89PNG", "png", "image/png"), (b"\xff\xd8\xff", "jpg", "image/jpeg"))


def _file_of(db: Session, company_id: int, item: Outgoing) -> tuple:
    """Nom, contenu et type du fichier. Une `ValueError` dit à l'entreprise pourquoi il ne peut pas partir."""
    if item.kind == "ACHAT":
        doc = db.query(GedDocument).filter(GedDocument.id == item.source_id, GedDocument.company_id == company_id).first()
        path = resolve_ged_path(doc.file_path, company_id) if doc else None
        if path is None:
            raise ValueError("Le fichier de cette facture est introuvable sur ce poste. Ajoutez-le de nouveau à la facture d'achat.")
        content = path.read_bytes()
    else:
        invoice = db.query(FacturXInvoice).filter(FacturXInvoice.id == item.source_id, FacturXInvoice.company_id == company_id).one()
        content = build_facturx_hybrid_pdf(invoice.xml_payload, get_logo(db, company_id))
    _start, extension, mime = next((k for k in _KINDS if content.startswith(k[0])), _KINDS[0])
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", f"{item.issue_date.isoformat()} {item.party[:80]} {item.number}").strip(" .-")
    return f"{name}.{extension}", content, mime


def _record(db: Session, link: dict, item: Outgoing, status: str, reason: str = "", remote_id: Optional[int] = None) -> None:
    take_write_lock(db, link["company_id"])
    row = CabinetSending(
        company_id=link["company_id"], destination=_destination(link), kind=item.kind, label=item.label[:300], issue_date=item.issue_date, amount_ttc=item.amount_ttc,
        status=status, reason=reason[:1000], remote_id=remote_id, **item.row_key,
    )
    db.add(row)
    if status != ERREUR:
        append_audit_block(db, link["company_id"], "ENVOI_COMPTABLE", item.number, {"facture": item.label, "envoi": remote_id}, actor_name="Envoi automatique")
    db.commit()


def _refresh(db: Session, link: dict, deposits: list) -> dict:
    """Reprend la réponse du cabinet à chaque envoi. Rend ceux qu'il a reçus sans que ce poste l'ait noté."""
    sent = db.query(CabinetSending).filter(CabinetSending.company_id == link["company_id"], CabinetSending.destination == _destination(link), CabinetSending.remote_id.is_not(None))
    ours, theirs = {s.remote_id: s for s in sent}, {d["id"]: d for d in deposits}
    for remote_id, row in ours.items():
        answer = theirs.get(remote_id)
        if answer and (row.status, row.reason) != (answer["status"], answer["refusal_reason"]):
            row.status, row.reason = answer["status"], answer["refusal_reason"]
    db.commit()
    return {d["comment"]: d for d in deposits if d["id"] not in ours and d["status"] != REFUSEE}


# --- Envoi -----------------------------------------------------------------------------------
_sending = threading.Lock()


def _still_agreed(link: dict) -> bool:
    now = _load()
    keys = ("id", "active", "dossier_id", "since", "purchases", "sales")
    return bool(now and all(now[k] == link[k] for k in keys))


def _exchange(db: Session, link: dict, cabinet: _Cabinet, deadline: Optional[float]) -> None:
    if datetime.utcnow() - datetime.fromisoformat(link["unlocked_at"]) > _UNLOCK_EVERY:
        cabinet.unlock()
        _update(link["id"], unlocked_at=datetime.utcnow().isoformat())
    root = f"/api/espace-client/dossiers/{link['dossier_id']}"
    answer = cabinet.call("GET", root)
    if answer.status_code != 200:
        raise Postponed("Votre cabinet n'ouvre plus ce dossier à votre entreprise. Voyez avec lui.")
    view = answer.json()
    received = _refresh(db, link, view["deposits"])
    waiting = _waiting(db, link)
    if waiting and view["read_only"]:
        raise Postponed("Votre cabinet a archivé ce dossier : il ne reçoit plus de document. Voyez avec lui.")
    for item in waiting:
        if _stopping.is_set() or not _still_agreed(link) or (deadline and time.monotonic() > deadline):
            return
        known = received.pop(item.comment, None)
        if known:
            _record(db, link, item, known["status"], remote_id=known["id"])
            continue
        try:
            file = _file_of(db, link["company_id"], item)
        except Exception as exc:
            if not isinstance(exc, ValueError):
                logger.exception("Facture impossible à préparer pour le cabinet")
            _record(db, link, item, ERREUR, str(exc) if type(exc) is ValueError else "Le fichier de cette facture n'a pas pu être préparé.")
            continue
        db.commit()  # pas de lecture ouverte pendant l'envoi, qui peut être long
        answer = cabinet.call("POST", f"{root}/envois", data={"category": "ACHATS" if item.kind == "ACHAT" else "VENTES", "comment": item.comment}, files={"file": file})
        if answer.status_code == 200:
            _record(db, link, item, RECUE, remote_id=answer.json()["id"])
        elif answer.status_code in (400, 413, 422):  # ce fichier-là ne passera pas, les autres si
            _record(db, link, item, ERREUR, _detail(answer))
        else:
            raise Postponed(_detail(answer))


def _sync(db: Session, link: dict, seconds: Optional[float] = None) -> None:
    """Un échange complet. Tout échec est noté dans la liaison, pour l'écran, et sera réessayé."""
    changes = {}
    cabinet = None
    try:
        cabinet = _Cabinet(AccessCode(link["site"], "", link["pin"]), link["secret"]["cookies"], link["secret"]["pin"])
        with cabinet:
            _exchange(db, link, cabinet, time.monotonic() + seconds if seconds else None)
        changes = {"problem": "", "last_success_at": f"{datetime.utcnow().isoformat(timespec='seconds')}Z"}
    except AccessRemoved as exc:
        changes = {"problem": str(exc), "removed": True}
    except (CabinetUnreachable, Postponed) as exc:
        changes = {"problem": str(exc)}
    except (ValueError, KeyError, TypeError):
        logger.exception("Réponse illisible du cabinet")
        changes = {"problem": UNREACHABLE}
    finally:
        db.rollback()
        if cabinet and cabinet.cookies != link["secret"]["cookies"]:
            changes["secret"] = {**link["secret"], "cookies": cabinet.cookies}
        _update(link["id"], **changes)


def _ready(link: Optional[dict]) -> bool:
    return bool(link and link["active"] and link["dossier_id"] is not None and not link["removed"])


def send_now(db: Session, company_id: int) -> dict:
    link = _needed(db, company_id)
    if link["removed"]:
        raise HTTPException(status_code=409, detail=_REMOVED)
    if not _ready(link):
        raise HTTPException(status_code=409, detail="L'envoi est suspendu : activez-le d'abord.")
    # Un envoi déjà en cours fait le même travail : l'écran en montre l'avancement
    if _sending.acquire(timeout=_BUTTON_SECONDS):
        try:
            _sync(db, _needed(db, company_id), _BUTTON_SECONDS)
        finally:
            _sending.release()
    wake()
    return state(db, company_id)


def send_again(db: Session, company_id: int, sending_id: int) -> dict:
    """Document refusé ou non parti : il redevient à envoyer."""
    link = _needed(db, company_id)
    take_write_lock(db, company_id)
    row = db.query(CabinetSending).filter(CabinetSending.id == sending_id, CabinetSending.company_id == company_id, CabinetSending.destination == _destination(link)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Envoi introuvable.")
    if row.status not in _TO_FIX:
        raise HTTPException(status_code=409, detail="Votre cabinet a déjà ce document.")
    db.delete(row)
    db.commit()
    wake()
    return state(db, company_id)


# --- Écran -----------------------------------------------------------------------------------
def _to_fix(db: Session, link: dict):
    """Un document remplacé ou supprimé depuis son refus n'attend plus rien."""
    return db.query(CabinetSending).filter(
        CabinetSending.company_id == link["company_id"], CabinetSending.destination == _destination(link), CabinetSending.status.in_(_TO_FIX),
        CabinetSending.ged_document_id.is_not(None) | CabinetSending.facturx_invoice_id.is_not(None),
    )


def summary(db: Session, company_id: int) -> dict:
    """Pour le tableau de bord : ce qui demande un geste de l'entreprise."""
    link = _link_of(db.get(Company, company_id))
    if link is None:
        return {"to_fix": 0, "stopped": False}
    return {"to_fix": _to_fix(db, link).count(), "stopped": link["removed"]}


def state(db: Session, company_id: int) -> dict:
    company = db.get(Company, company_id)
    link = _link_of(company)
    if link is None:
        other = _load()
        changed = other is not None and other["company_id"] == company_id
        return {
            "linked": False, "active": False, "access_removed": False, "cabinet": "", "dossiers": [], "dossier_id": None, "dossier_name": "",
            "since": _year_start(db, company_id).isoformat(), "purchases": True, "sales": True, "last_success_at": None,
            "problem": "Le SIREN de votre entreprise a changé. Reliez-la de nouveau à votre cabinet." if changed else "",
            "waiting": [], "waiting_count": 0, "without_file": 0, "credit_notes": 0, "sent": [], "to_fix": 0,
        }
    since = date.fromisoformat(link["since"])
    waiting, fixable = _waiting(db, link), {s.id for s in _to_fix(db, link)}
    rows = db.query(CabinetSending).filter(CabinetSending.company_id == company_id, CabinetSending.destination == _destination(link))
    shown = [s for s in rows.order_by(CabinetSending.id.desc()) if s.status not in _TO_FIX or s.id in fixable]
    shown.sort(key=lambda s: s.id not in fixable)  # ce qui demande un geste d'abord
    printed = db.query(FacturXInvoice.invoice_number).filter(FacturXInvoice.company_id == company_id, FacturXInvoice.direction == "SORTANTE")
    credit_notes = db.query(CommercialDoc.id).filter(
        CommercialDoc.company_id == company_id, CommercialDoc.doc_type == "AVOIR", CommercialDoc.issue_date >= since, CommercialDoc.doc_number.not_in(printed)
    )
    return {
        "linked": True, "active": link["active"], "access_removed": link["removed"], "cabinet": urlsplit(link["site"]).hostname or "",
        "dossiers": link["dossiers"], "dossier_id": link["dossier_id"],
        "dossier_name": next((d["name"] for d in link["dossiers"] if d["id"] == link["dossier_id"]), ""),
        "since": link["since"], "purchases": link["purchases"], "sales": link["sales"], "last_success_at": link["last_success_at"], "problem": link["problem"],
        "waiting": [item.out() for item in waiting[:_SHOWN]], "waiting_count": len(waiting),
        "without_file": _purchases(db, link).filter(PurchaseInvoice.ged_document_id.is_(None)).count() if link["purchases"] else 0,
        "credit_notes": credit_notes.count() if link["sales"] else 0,  # avoirs d'avant la facture électronique : sans fichier à envoyer
        "sent": [
            {
                "id": s.id, "kind": s.kind, "label": s.label, "issue_date": s.issue_date.isoformat(),
                "amount_ttc": s.amount_ttc, "status": s.status, "reason": s.reason, "sent_at": f"{s.sent_at.isoformat(timespec='seconds')}Z", "can_resend": s.id in fixable,
            }
            for s in shown[:_SHOWN]
        ],
        "to_fix": len(fixable),
    }


# --- En arrière-plan -------------------------------------------------------------------------
_thread: Optional[threading.Thread] = None
_stopping, _woken = threading.Event(), threading.Event()


def wake() -> None:
    _woken.set()


def _pace() -> float:
    """Secondes entre deux passages. Un passage sans rien à envoyer ne contacte pas le cabinet."""
    try:
        return max(0.1, float(os.environ.get("ZLCOMPTA_ENVOI_SECONDES", "60")))
    except ValueError:
        return 60.0


def _pass(last_contact: float) -> float:
    """Un passage. Rend l'heure du dernier échange avec le cabinet, relu au moins toutes les heures pour ses réponses."""
    link = _load()
    if not _ready(link) or not _sending.acquire(blocking=False):
        return last_contact
    db = SessionLocal()
    try:
        company = db.get(Company, link["company_id"])
        if company is None or company.archived_at is not None or _link_of(company) is None or get_usage(db) != ENTREPRISE:
            return last_contact
        if not _waiting(db, link) and time.monotonic() - last_contact < 60 * _pace():
            return last_contact
        _sync(db, link)
        return time.monotonic()
    finally:
        db.close()
        _sending.release()


def _loop() -> None:
    last_contact = float("-inf")
    while not _stopping.is_set():
        _woken.clear()
        try:
            last_contact = _pass(last_contact)
        except Exception:
            logger.exception("Envoi automatique au cabinet interrompu")
        # Cabinet éteint ou fermé : cinq fois moins souvent, sauf si l'utilisateur agit
        _woken.wait(_pace() * (5 if (_load() or {}).get("problem") else 1))


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stopping.clear()
    _thread = threading.Thread(target=_loop, name="zlcompta-envoi-comptable", daemon=True)
    _thread.start()


def stop() -> None:
    _stopping.set()
    wake()
    if _thread:
        _thread.join(timeout=5)


@contextmanager
def paused():
    """Pendant une restauration, aucune facture ne part : le dossier change sous les pieds de l'envoi."""
    if not _sending.acquire(timeout=90):
        raise HTTPException(status_code=409, detail="Des factures partent vers votre cabinet : réessayez dans une minute.")
    try:
        yield
    finally:
        _sending.release()
