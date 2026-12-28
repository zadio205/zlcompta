"""
Appels à l'API d'i-Suite Expert, sur le serveur ACD du cabinet.

Une session ACD ne travaille que sur un dossier à la fois : `session()` réserve la connexion et ouvre le dossier demandé.
Une lecture peut être refaite, une création jamais : sans réponse d'ACD, elle a peut-être eu lieu.
"""
from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import re
import threading
import time
import zipfile
from contextlib import contextmanager
from datetime import date
from typing import Any, Iterator, List, Optional
from urllib.parse import quote, urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...models import AcdConnection
from ..imports_mass import decode_fec_bytes

logger = logging.getLogger("zlcompta.acd")

LISTS_KEPT_SECONDS = 300
MAX_FEC_BYTES = 200 * 1024 * 1024
_RETRY_STATUS = {429, 502, 503, 504}
_READ, _FILE, _WRITE = httpx.Timeout(30, connect=10), httpx.Timeout(120, connect=10), httpx.Timeout(60, connect=10)


class AcdError(HTTPException):
    """
    Refus ou panne d'ACD, à montrer tel quel. `uncertain` : la création demandée a peut-être eu lieu.

    Jamais de code 401 : l'interface croirait à une session ZLCompta expirée.
    """

    def __init__(self, detail: str, *, status: int = 502, uncertain: bool = False):
        super().__init__(status_code=status, detail=detail)
        self.uncertain = uncertain


class _SessionExpired(Exception):
    pass


def normalize_url(raw: str) -> str:
    """Adresse de l'API : celle copiée dans ACD, avec ou sans « /cnx » et « /api »."""
    value = (raw or "").strip()
    try:
        parts = urlsplit(value if "://" in value else f"https://{value}")
        host, port = parts.hostname, parts.port
    except ValueError:
        host = None
    if not host:
        raise HTTPException(status_code=400, detail="Adresse du serveur ACD illisible. Copiez-la depuis ACD : Aide, Infrastructure ACD.")
    if parts.scheme != "https":
        raise HTTPException(status_code=400, detail="L'adresse du serveur ACD doit commencer par https:// : le mot de passe y circule.")
    if parts.username or parts.password:
        raise HTTPException(status_code=400, detail="N'écrivez pas d'identifiant dans l'adresse du serveur ACD.")
    path = re.sub(r"/swagger(/.*)?$", "", parts.path.rstrip("/"), flags=re.IGNORECASE) or "/cnx"
    if not path.lower().endswith("/api"):
        path += "/api"
    netloc = f"[{host}]" if ":" in host else host
    return f"https://{netloc}{f':{port}' if port else ''}{path}"


def _reason(response: httpx.Response, secrets: List[str]) -> str:
    """Explication donnée par ACD, sans page HTML, sans trace technique et sans identifiant."""
    try:
        body: Any = response.json()
    except ValueError:
        body = response.text
    if isinstance(body, dict):
        errors = body.get("listeErreurs")
        found = [str(body.get("description") or "")] + [str(e.get("Description") or e.get("Erreur") or "") for e in errors or [] if isinstance(e, dict)]
        if isinstance(body.get("errors"), dict):
            found.append("champs refusés : " + ", ".join(list(body["errors"])[:10]))
        body = " ".join(x for x in found if x) or str(body.get("title") or "")
    text = str(body or "")
    if re.search(r"<(!doctype|html|body)", text, re.IGNORECASE):
        return ""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "…")
    return re.sub(r"\s+", " ", re.split(r"\r?\n\s*(?:at |à |---)", text)[0]).strip()[:300]


class AcdClient:
    def __init__(self, api_url: str, auth_mode: str, login: str, secret: str, transport: Optional[httpx.BaseTransport] = None):
        self.auth_mode, self.login, self.secret = auth_mode, login, secret
        # Pas de redirection suivie : le mot de passe ne part que vers l'adresse choisie par le cabinet
        self.http = httpx.Client(base_url=api_url, follow_redirects=False, transport=transport)
        self.headers: dict = {}
        self.dossier: Optional[str] = None
        self._lists: dict = {}
        self._refused = ""

    def close(self) -> None:
        self.http.close()

    # --- Transport ------------------------------------------------------------------
    def _send(self, method: str, path: str, *, write: bool, timeout: httpx.Timeout, **kwargs) -> httpx.Response:
        for attempt in range(1 if write else 3):
            if attempt:
                time.sleep(0.5 * attempt)
            last = write or attempt == 2
            try:
                response = self.http.request(method, path, headers=self.headers, timeout=timeout, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                if last:
                    logger.warning("ACD injoignable : %s", type(exc).__name__)
                    certificate = "certificate" in str(exc).lower()
                    raise AcdError(
                        "Le certificat de sécurité du serveur ACD est refusé. Prévenez votre prestataire informatique." if certificate
                        else "Le serveur ACD ne répond pas. Vérifiez son adresse et qu'il est allumé et joignable depuis ce poste."
                    ) from None
                continue
            except httpx.HTTPError as exc:
                if last:
                    logger.warning("Échange avec ACD interrompu : %s", type(exc).__name__)
                    raise AcdError("ACD n'a pas répondu à temps.", uncertain=write) from None
                continue
            if response.is_success:
                return response
            if response.status_code == 401:
                raise _SessionExpired
            reason = _reason(response, [self.secret, *self.headers.values()])
            # ACD répond « Semaphore » quand deux traitements se gênent
            busy = response.status_code in _RETRY_STATUS or (response.status_code == 400 and "semaphore" in reason.lower())
            if busy and not last:
                continue
            if response.is_redirect:
                raise AcdError("Cette adresse renvoie vers une autre. Indiquez l'adresse directe de l'API ACD.", status=400)
            if response.status_code == 403:
                raise AcdError(f"ACD refuse cette action au compte utilisé. Vérifiez ses droits dans ACD. {reason}".strip(), status=409)
            raise AcdError(
                f"ACD a refusé la demande : {reason}" if reason else f"ACD a répondu une erreur {response.status_code}.",
                status=502 if response.status_code >= 500 else 422,
                uncertain=write and response.status_code >= 500,
            )
        raise AssertionError("inatteignable")

    def connect(self) -> None:
        """ACD bloque le compte après quelques mots de passe refusés : après un refus, on attend de nouveaux identifiants."""
        if self._refused:
            raise AcdError(self._refused, status=409)
        self.headers, self.dossier, self._lists = {}, None, {}
        key = self.auth_mode == "API_KEY"
        path = "/v1/authentification/cle-api" if key else "/v1/authentification"
        body = {"CleAPI": self.secret} if key else {"Identifiant": self.login, "MotDePasse": self.secret}
        try:
            response = self._send("POST", path, write=True, timeout=_READ, json=body)
        except _SessionExpired:
            self._refused = "ACD refuse ces identifiants. Corrigez la connexion à ACD."
            raise AcdError(self._refused, status=409) from None
        except AcdError as exc:
            exc.uncertain = False
            if exc.status_code in (409, 422):
                self._refused = f"{exc.detail} Corrigez la connexion à ACD."
            raise
        if key:
            self.headers = {"X-API-KEY": self.secret}
            return
        data = _json(response)
        uuid = data.get("UUID") if isinstance(data, dict) else None
        if not uuid:
            raise AcdError("ACD n'a pas ouvert de session. Vérifiez l'adresse de l'API.")
        self.headers = {"UUID": str(uuid)}

    def call(self, method: str, path: str, *, write: bool = False, timeout: Optional[httpx.Timeout] = None, **kwargs) -> httpx.Response:
        timeout = timeout or (_WRITE if write else _READ)
        if not self.headers:
            self._reconnect()
        try:
            return self._send(method, path, write=write, timeout=timeout, **kwargs)
        except _SessionExpired:  # refusée avant tout traitement : on peut la refaire, même pour une création
            self._reconnect()
            try:
                return self._send(method, path, write=write, timeout=timeout, **kwargs)
            except _SessionExpired:
                raise AcdError("ACD a fermé la session. Vérifiez les droits du compte utilisé.", status=409) from None

    def _reconnect(self) -> None:
        dossier = self.dossier
        self.connect()
        if dossier:
            self.open_dossier(dossier)

    # --- Dossier --------------------------------------------------------------------
    def dossiers(self) -> List[dict]:
        return _rows(self.call("GET", "/v1/dossiers"))

    def open_dossier(self, code: str) -> None:
        if self.dossier == code:
            return
        self.dossier = None
        data = _json(self.call("POST", "/v1/sessions/dossier", json=code))
        if not isinstance(data, dict) or data.get("Code") != code:
            raise AcdError(f"ACD n'a pas ouvert le dossier {code}. Vérifiez qu'il est partagé sur i-Suite Expert.", status=409)
        self.dossier = code

    def _listed(self, name: str, path: str) -> List[dict]:
        kept = self._lists.get((self.dossier, name))
        if kept and time.monotonic() - kept[0] < LISTS_KEPT_SECONDS:
            return kept[1]
        rows = _rows(self.call("GET", path))
        self._lists[(self.dossier, name)] = (time.monotonic(), rows)
        return rows

    def forget_lists(self) -> None:
        """Comptes, journaux et FEC seront relus. Un seul dossier est gardé en mémoire à la fois."""
        self._lists.clear()

    def journals(self) -> List[dict]:
        return self._listed("journaux", "/v1/compta/journal")

    def general_accounts(self) -> List[dict]:
        return self._listed("generaux", "/v1/compta/comptes/generaux")

    def suppliers(self) -> List[dict]:
        return self._listed("fournisseurs", "/v1/compta/comptes/fournisseurs")

    def customers(self) -> List[dict]:
        return self._listed("clients", "/v1/compta/comptes/clients")

    def fec(self, start: date, end: date, *, fresh: bool = True) -> str:
        key = (self.dossier, "fec", start, end)
        kept = self._lists.get(key)
        if fresh or not kept or time.monotonic() - kept[0] >= LISTS_KEPT_SECONDS:
            body = {"DateDebut": f"{start}T00:00:00", "DateFin": f"{end}T00:00:00"}
            kept = (time.monotonic(), read_fec_answer(self.call("POST", "/v1/compta/fec", timeout=_FILE, json=body).content))
            self._lists[key] = kept
        return kept[1]

    # --- Créations : jamais refaites -------------------------------------------------
    def create_party(self, kind: str, code: str, label: str, collective: str) -> None:
        path = "/v1/compta/comptes/client" if kind == "CLIENT" else "/v1/compta/comptes/fournisseur"
        body = {"Code": code, "Lib": label[:50], "CptCptCol": collective}
        _refuse_errors(_json(self.call("POST", path, write=True, json=body)))
        self._lists.pop((self.dossier, "clients" if kind == "CLIENT" else "fournisseurs"), None)

    def filing_branch(self, journal: str) -> int:
        """Rubrique de la GED où ACD classe les pièces de ce journal. 0 : aucune."""
        kept = self._lists.setdefault((self.dossier, "classement"), (0, {}))[1]
        if journal not in kept:
            value = _json(self.call("GET", f"/v1/compta/planClassementEcriture/{quote(journal, safe='')}"))
            kept[journal] = value if isinstance(value, int) and value > 0 else 0
        return kept[journal]

    def add_document(self, name: str, content: bytes, mime: str, branch: int, day: date) -> int:
        data = _json(
            self.call(
                "POST", "/v1/ged/documents", write=True, timeout=_FILE,
                files={"file": (name, content, mime)},
                data={"idArboged": str(branch), "CodeDossier": self.dossier, "DateExercice": f"{day}T00:00:00", "Diffusable": "false"},
            )
        )
        ident = data.get("Id") if isinstance(data, dict) else None
        if not isinstance(ident, int) or ident <= 0:
            raise AcdError("ACD n'a pas confirmé le dépôt de la pièce.")
        return ident

    def create_entry(self, body: dict) -> int:
        data = _json(self.call("POST", "/v1/compta/ecriture", write=True, params={"codeDossier": self.dossier}, json=body), uncertain=True)
        _refuse_errors(data)
        ident = data.get("codeEcriture") if isinstance(data, dict) else None
        if not isinstance(ident, int) or ident <= 0:
            raise AcdError("ACD n'a pas confirmé la création de l'écriture.", uncertain=True)
        return ident


def _json(response: httpx.Response, *, uncertain: bool = False) -> Any:
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        raise AcdError("Réponse d'ACD illisible. Vérifiez l'adresse de l'API.", uncertain=uncertain) from None


def _rows(response: httpx.Response) -> List[dict]:
    data = _json(response)
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _refuse_errors(data: Any) -> None:
    """ACD peut répondre « réussi » avec une liste d'erreurs : rien n'a alors été créé."""
    errors = data.get("listeErreurs") if isinstance(data, dict) else None
    if errors:
        found = [str(e.get("Description") or e.get("Erreur") or "") for e in errors if isinstance(e, dict)]
        raise AcdError("Refus d'ACD : " + (" ".join(x for x in found if x)[:300] or "raison non précisée."), status=422)


def read_fec_answer(raw: bytes) -> str:
    """Selon les installations, ACD rend le FEC en texte, en archive ZIP, ou l'un des deux en base64 dans du JSON."""
    unreadable = AcdError("Le FEC rendu par ACD est illisible.")
    if raw[:1] == b'"':
        try:
            value = json.loads(raw)
            raw = value.encode() if value.startswith("JournalCode") else base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error):
            raise unreadable from None
    elif raw[:2] != b"PK" and re.fullmatch(rb"[A-Za-z0-9+/\r\n]{40,}={0,2}\s*", raw):
        try:
            raw = base64.b64decode(re.sub(rb"\s", b"", raw), validate=True)
        except binascii.Error:
            raise unreadable from None
    if raw[:2] != b"PK":
        return decode_fec_bytes(raw)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            files = [i for i in archive.infolist() if re.search(r"\.(txt|fec|csv)$", i.filename, re.IGNORECASE)]
            if not files or sum(i.file_size for i in files) > MAX_FEC_BYTES:
                raise unreadable
            texts = [decode_fec_bytes(archive.read(i)) for i in files]
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise unreadable from None
    # Un fichier par exercice : les en-têtes suivants sont ignorés à la lecture
    return "\n".join(texts)


# --- Connexion du cabinet, partagée par tous les dossiers ---------------------------
_lock = threading.Lock()
_current: Optional[tuple] = None  # (réglages, client)
_BUSY_SECONDS = 60
transport_for_tests: Optional[httpx.BaseTransport] = None


def saved_connection(db: Session) -> Optional[AcdConnection]:
    return db.query(AcdConnection).order_by(AcdConnection.id).first()


def open_client(api_url: str, auth_mode: str, login: str, secret: str) -> AcdClient:
    return AcdClient(api_url, auth_mode, login, secret, transport_for_tests)


@contextmanager
def session(db: Session, dossier: Optional[str] = None) -> Iterator[AcdClient]:
    """Connexion à ACD, réservée à un seul travail à la fois, placée sur `dossier`."""
    global _current
    saved = saved_connection(db)
    if saved is None:
        raise HTTPException(status_code=409, detail="ZLCompta n'est pas encore connecté à ACD.")
    if not saved.secret:
        raise HTTPException(status_code=409, detail="Le mot de passe ACD n'est plus lisible sur ce poste : saisissez-le de nouveau.")
    settings = (saved.api_url, saved.auth_mode, saved.login, saved.secret)
    db.commit()  # rien ne reste ouvert dans la base pendant les échanges
    if not _lock.acquire(timeout=_BUSY_SECONDS):
        raise HTTPException(status_code=409, detail="Un autre échange avec ACD est en cours. Réessayez dans un instant.")
    try:
        if _current is None or _current[0] != settings:
            if _current:
                _current[1].close()
            _current = (settings, open_client(*settings))
        client = _current[1]
        if dossier:
            client.open_dossier(dossier)
        yield client
    finally:
        _lock.release()


def reset() -> None:
    """Oublie la session ouverte, après un changement d'identifiants."""
    global _current
    with _lock:
        if _current:
            _current[1].close()
        _current = None
