"""Application de bureau : ouvre l'espace client, et lui seul, aux clients qui ont reçu un code.

L'application du cabinet répond d'habitude à son propre poste seulement. Quand l'expert-comptable active l'accès des clients,
une seconde adresse, chiffrée, s'ouvre sur le réseau. Elle ne connaît que l'entrée par code et l'espace client : la
comptabilité, les réglages et les sauvegardes n'y existent pas. Elle se ferme avec l'application.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

from . import access_code
from .auth.context import client_door_var
from .auth.middleware import CLIENT_PREFIX, INVITATION_PATHS, ServerAuthMiddleware
from .database import DATA_DIR
from .server_mode import _local_addresses, ensure_self_signed_cert

logger = logging.getLogger("zlcompta.clients")

DEFAULT_PORT = 18443
_SETTINGS = DATA_DIR / "acces-clients.json"
_OPEN_PATHS = {"/api/health", "/api/auth/status", "/api/auth/logout"} | (INVITATION_PATHS - {"/api/auth/secours"})


class DoorError(RuntimeError):
    """Ouverture impossible. Le message s'adresse à l'expert-comptable."""


class ClientDoor:
    """Seules les adresses de l'espace client passent, avec les mêmes contrôles que sur le serveur d'un cabinet."""

    def __init__(self, app):
        self.guarded = ServerAuthMiddleware(app)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] == "http" and _paused:
            await JSONResponse({"detail": "Votre cabinet met à jour ses données : réessayez dans un instant."}, status_code=503)(scope, receive, send)
            return
        if scope["type"] == "http" and path not in _OPEN_PATHS and not path.startswith(CLIENT_PREFIX):
            await JSONResponse({"detail": "Adresse introuvable."}, status_code=404)(scope, receive, send)
            return
        token = client_door_var.set(True)
        try:
            await self.guarded(scope, receive, send)
        finally:
            client_door_var.reset(token)


_paused = False
_lock = threading.RLock()
_server = None
_thread: threading.Thread | None = None
_error = ""


def settings() -> dict:
    try:
        saved = json.loads(_SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return {"enabled": bool(saved.get("enabled")), "address": str(saved.get("address") or ""), "port": int(saved.get("port") or DEFAULT_PORT)}


def save_settings(**changes) -> dict:
    values = {**settings(), **changes}
    draft = _SETTINGS.with_suffix(".tmp")
    draft.write_text(json.dumps(values), encoding="utf-8")
    os.replace(draft, _SETTINGS)
    return values


def network_addresses() -> list[str]:
    """Adresses de ce poste sur le réseau du cabinet, la plus probable en premier."""
    found = [a for a in _local_addresses() if ":" not in a and not a.startswith(("127.", "169.254."))]
    return sorted(found, key=lambda a: (not a.startswith("192.168."), not a.startswith("10."), a))


def public_site() -> str:
    """Adresse inscrite dans les codes : celle choisie par le cabinet, sinon celle du poste sur le réseau."""
    values = settings()
    address = values["address"] or next(iter(network_addresses()), "")
    if not address:
        raise DoorError("Ce poste n'est relié à aucun réseau : vos clients ne pourraient pas le joindre.")
    site = access_code.clean_site(address)
    has_port = urlsplit(address if "://" in address else f"https://{address}").port is not None
    return site if has_port else f"{site}:{values['port']}"


def _certificate():
    return ensure_self_signed_cert(DATA_DIR / "tls", [])


def make_code(token: str) -> str:
    certificate, _ = _certificate()
    return access_code.encode(public_site(), token, access_code.key_pin(ssl.PEM_cert_to_DER_cert(certificate.read_text())))


def is_open() -> bool:
    return _server is not None and _server.started and _thread is not None and _thread.is_alive()


def last_error() -> str:
    return _error


def open_door(app) -> None:
    global _server, _thread, _error
    import uvicorn

    with _lock:
        if is_open():
            return
        port = settings()["port"]
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name != "nt":  # sous Windows, cette option laisserait deux programmes prendre le même port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", port))
        except OSError:
            sock.close()
            _error = f"Le port {port} est déjà pris par un autre programme de ce poste."
            raise DoorError(_error) from None
        certificate, key = _certificate()
        server = uvicorn.Server(
            uvicorn.Config(
                ClientDoor(app), ssl_certfile=str(certificate), ssl_keyfile=str(key), lifespan="off", log_config=None, access_log=False,
                proxy_headers=False, server_header=False, timeout_graceful_shutdown=2, limit_concurrency=200,
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, name="zlcompta-clients", daemon=True)
        thread.start()
        deadline = time.monotonic() + 15
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not server.started:
            server.should_exit = True
            _error = "L'accès des clients n'a pas pu s'ouvrir. Redémarrez ZLCompta puis réessayez."
            raise DoorError(_error)
        _server, _thread, _error = server, thread, ""
        logger.info("Accès des clients ouvert sur le port %s", port)


def close_door() -> None:
    global _server, _thread, _error
    with _lock:
        if _server is not None:
            _server.should_exit = True
            if _thread is not None:
                _thread.join(timeout=5)
        _server, _thread, _error = None, None, ""


@contextmanager
def paused():
    """Pendant une restauration, aucun client ne lit ni n'envoie de pièce."""
    global _paused
    _paused = True
    try:
        yield
    finally:
        _paused = False


def open_if_enabled(app) -> None:
    """Au démarrage : un échec n'empêche pas de travailler, l'écran des accès l'explique."""
    if not settings()["enabled"]:
        return
    try:
        open_door(app)
    except DoorError as exc:
        logger.warning("Accès des clients : %s", exc)
