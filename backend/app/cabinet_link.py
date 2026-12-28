"""Application installée chez un client : relaie l'espace ouvert par son cabinet.

L'interface reste celle du poste. Seuls ses appels partent vers le cabinet, par une connexion chiffrée dont la clé est comparée à
celle du code d'accès. Rien n'est recopié ici : fermer l'accès au cabinet suffit pour que le client ne voie plus rien. Les
dossiers tenus sur ce poste ne changent pas, on y revient d'un clic.
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import threading
from email.utils import parsedate_to_datetime
from http.cookies import CookieError, SimpleCookie
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from .access_code import AccessCode, key_pin
from .auth.context import client_door_var
from .database import DATA_DIR
from .secret_store import UnreadableSecret, decrypt_secret, encrypt_secret

LINK_PREFIX = "/api/acces-cabinet"
_FILE = DATA_DIR / "acces-cabinet.json"
_RELAYED = ("/api/", "/portail/api/")
_LOCAL = {"/api/health"}  # interrogé par la fenêtre Mac ou Windows pour savoir si le moteur local répond
_SENT = ("accept", "content-type", "content-length", "range")
_RETURNED = ("content-type", "content-length", "content-disposition", "content-range", "cache-control", "retry-after")
_ACTIVE_CONTENT = {"text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/xml"}
_TIMEOUT = httpx.Timeout(300, connect=8)
_UNREACHABLE = (
    "Votre cabinet ne répond pas. Son ordinateur est peut-être éteint, ou votre appareil n'est pas relié au même réseau que lui. "
    "Réessayez plus tard ou prévenez votre cabinet."
)


class CabinetUnreachable(RuntimeError):
    pass


_lock = threading.RLock()
_link: dict | None = None  # {site, pin, active, cookies}
_loaded = False
_client: httpx.AsyncClient | None = None


# --- Accès enregistré sur ce poste -------------------------------------------------
def current() -> dict | None:
    global _link, _loaded
    with _lock:
        if not _loaded:
            _loaded = True
            try:
                saved = json.loads(_FILE.read_text(encoding="utf-8"))
                _link = {"site": saved["site"], "pin": saved["pin"], "active": bool(saved["active"]), "cookies": {}}
                _link["cookies"] = json.loads(decrypt_secret(saved["cookies"]) or "{}")
            except FileNotFoundError:
                _link = None
            except (OSError, ValueError, KeyError, TypeError, UnreadableSecret):
                pass  # l'appareil ne sera plus reconnu : le cabinet donnera un nouveau code
        return _link


def _save() -> None:
    draft = _FILE.with_suffix(".tmp")
    fd = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump({**_link, "cookies": encrypt_secret(json.dumps(_link["cookies"]))}, out)
    os.replace(draft, _FILE)


def is_active() -> bool:
    link = current()
    return bool(link and link["active"])


def set_active(active: bool) -> None:
    with _lock:
        if current():
            _link["active"] = active
            _save()


def forget() -> None:
    global _link, _client
    with _lock:
        current()
        _link, _client = None, None
        _FILE.unlink(missing_ok=True)


def _keep_cookies(answer: httpx.Response) -> None:
    """Les jetons de l'appareil restent dans le moteur local, chiffrés : la page ne les voit jamais."""
    received = answer.headers.get_list("set-cookie")
    if not received:
        return
    with _lock:
        if _link is None:
            return
        before = dict(_link["cookies"])
        for line in received:
            try:
                cookies = SimpleCookie(line)
            except CookieError:
                continue
            for name, morsel in cookies.items():
                if morsel["max-age"] == "0" or _is_past(morsel["expires"]):
                    _link["cookies"].pop(name, None)
                else:
                    _link["cookies"][name] = morsel.value
        if _link["cookies"] != before:
            _save()


def _is_past(expires: str) -> bool:
    try:
        return bool(expires) and parsedate_to_datetime(expires) < datetime.now(timezone.utc)
    except (ValueError, TypeError):
        return False


# --- Connexion au cabinet -------------------------------------------------------------
def _trusted(site: str, pin: str) -> ssl.SSLContext | bool:
    """Avec une empreinte, seule la machine qui détient la clé du cabinet est acceptée. Rien n'est envoyé avant ce contrôle."""
    if not pin:
        return True
    parts = urlsplit(site)
    probe = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    probe.check_hostname, probe.verify_mode = False, ssl.CERT_NONE
    try:
        with socket.create_connection((parts.hostname, parts.port or 443), timeout=8) as raw, probe.wrap_socket(raw, server_hostname=parts.hostname) as tls:
            certificate = tls.getpeercert(binary_form=True)
    except OSError:
        raise CabinetUnreachable(_UNREACHABLE) from None
    if not certificate or key_pin(certificate) != pin:
        raise CabinetUnreachable("La machine qui répond n'est pas celle de votre cabinet. Rien ne lui a été envoyé. Demandez un nouveau code à votre cabinet.")
    # Ce certificat exact devient la seule autorité de la connexion : une autre machine ne peut pas prendre le relais ensuite
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.load_verify_locations(cadata=certificate)
    return context


def _new_client(site: str, pin: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=site, verify=_trusted(site, pin), timeout=_TIMEOUT)


async def _connection(link: dict) -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = await run_in_threadpool(_new_client, link["site"], link["pin"])
    return _client


async def _drop_connection() -> None:
    """Le certificat du cabinet a pu être renouvelé : la clé sera comparée de nouveau à la prochaine demande."""
    global _client
    old, _client = _client, None
    if old is not None:
        await old.aclose()


async def join(code: AccessCode) -> None:
    """Relie ce poste au cabinet, après avoir vérifié qu'il répond. Un accès précédent est remplacé."""
    global _link, _loaded
    client = await run_in_threadpool(_new_client, code.site, code.pin)
    try:
        async with client:
            status = (await client.get("/api/auth/status")).json()
        if not status.get("by_invitation"):
            raise ValueError
    except httpx.TransportError:
        raise CabinetUnreachable(_UNREACHABLE) from None
    except (ValueError, AttributeError):
        raise CabinetUnreachable("L'adresse de ce code répond, mais ce n'est pas un espace ZLCompta ouvert sur invitation.") from None
    await _drop_connection()
    with _lock:
        known = current()
        same = known is not None and (known["site"], known["pin"]) == (code.site, code.pin)
        _link, _loaded = {"site": code.site, "pin": code.pin, "active": True, "cookies": known["cookies"] if same else {}}, True
        _save()


# --- Relais ---------------------------------------------------------------------------
class CabinetLinkMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if (
            scope["type"] != "http" or not path.startswith(_RELAYED) or path in _LOCAL or path.startswith(LINK_PREFIX)
            or client_door_var.get() or not is_active()
        ):
            await self.app(scope, receive, send)
            return
        try:
            response = await self._relay(Request(scope, receive), path)
        except ClientDisconnect:
            return
        await response(scope, receive, send)

    async def _relay(self, request: Request, path: str):
        link = current()
        is_status = path == "/api/auth/status"
        try:
            client = await _connection(link)
            headers = {k: request.headers[k] for k in _SENT if k in request.headers}
            headers["accept-encoding"] = "identity"
            headers["user-agent"] = f"{request.headers.get('user-agent', '')} ZLComptaApp"
            if link["cookies"]:
                headers["cookie"] = "; ".join(f"{k}={v}" for k, v in link["cookies"].items())
            target = httpx.URL(link["site"]).copy_with(raw_path=scope_target(request.scope))
            has_body = "content-length" in request.headers or "transfer-encoding" in request.headers
            answer = await client.send(client.build_request(request.method, target, headers=headers, content=request.stream() if has_body else None), stream=True)
            await run_in_threadpool(_keep_cookies, answer)
            if is_status:
                await answer.aread()
                return JSONResponse({**answer.json(), "through_app": True}, headers={"Cache-Control": "no-store"})
        except (httpx.TransportError, CabinetUnreachable, ValueError, TypeError) as exc:
            await _drop_connection()
            detail = str(exc) if isinstance(exc, CabinetUnreachable) else _UNREACHABLE
            if is_status:
                return JSONResponse({"server_mode": True, "by_invitation": True, "setup_required": False, "user": None, "through_app": True, "unreachable": detail})
            return JSONResponse({"detail": detail}, status_code=502)
        returned = {k: answer.headers[k] for k in _RETURNED if k in answer.headers}
        returned["X-Content-Type-Options"] = "nosniff"
        if returned.get("content-type", "").split(";")[0].strip().lower() in _ACTIVE_CONTENT:
            returned["Content-Security-Policy"] = "sandbox"  # une page venue du cabinet n'agit pas sur ce poste
        return StreamingResponse(answer.aiter_raw(), status_code=answer.status_code, headers=returned, background=BackgroundTask(answer.aclose))


def scope_target(scope) -> bytes:
    query = scope.get("query_string") or b""
    return scope["raw_path"].split(b"?")[0] + (b"?" + query if query else b"")
