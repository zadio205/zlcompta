"""
Qui a le droit d'appeler l'API locale.

L'API n'a pas de mot de passe en mode poste : elle ne répond donc qu'à l'interface de ZLCompta. Sans ce
filtre, n'importe quel site ouvert dans le navigateur pourrait lire les dossiers ou y écrire.

- l'adresse demandée (Host) doit être celle du poste, ce qui bloque aussi le « DNS rebinding » ;
- une requête émise par une autre page web que l'interface est refusée.

- dans l'application installée, la fenêtre et le moteur partagent une clé tirée à chaque lancement. Sans elle, une autre
  session Windows ou macOS ouverte sur le même ordinateur (bureau à distance, poste partagé) n'obtient rien. La fenêtre
  la présente une fois, à l'adresse /ouvrir, et reçoit un cookie.

Un programme lancé par la même personne sur le même poste a déjà accès à ses fichiers : ce filtre ne l'arrête pas.
"""
import hmac
import logging
import os
import re
from http.cookies import CookieError, SimpleCookie
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from starlette.datastructures import Headers
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from .auth.context import client_door_var

logger = logging.getLogger("zlcompta.poste")

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DEV_ORIGIN = re.compile(r"http://(localhost|127\.0\.0\.1):(517[3-9]|4173)")
# Appelés par des serveurs partenaires, ils vérifient eux-mêmes une signature
SIGNED_WEBHOOK = re.compile(r"/api/(edi/webhook|companies/\d+/banking/webhooks/[a-z]+)/?")

# Donnée par la fenêtre Mac ou Windows ; absente en développement. Retirée de l'environnement : les programmes
# lancés par le moteur (OCR, aperçu des PDF) n'ont pas à la recevoir
_launch_key = os.environ.pop("ZLCOMPTA_LAUNCH_KEY", "").strip()
_window_linked = False
OPEN_PATH = "/ouvrir"
LAUNCH_COOKIE = "zlcompta_poste"
_CLOSED = "Ouvrez ZLCompta depuis son application. Pour travailler dans un navigateur, utilisez son menu « Ouvrir dans le navigateur »."
_CLOSED_PAGE = (
    '<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>ZLCompta</title></head>'
    '<body style="font-family:system-ui,sans-serif;background:#fafbf8;color:#14291a;max-width:34rem;margin:20vh auto;padding:0 1rem">'
    f"<h1 style=\"font-size:1.3rem\">Cette page n'est plus reliée à ZLCompta</h1><p>{_CLOSED}</p></body></html>"
)


def _is_dev() -> bool:
    return os.environ.get("ZLCOMPTA_ENV", "development").strip().lower() != "production"


def dev_origin_regex() -> Optional[str]:
    """Interface Vite servie sur un autre port pendant le développement, jamais dans l'application installée."""
    return _DEV_ORIGIN.pattern if _is_dev() else None


def _allowed_hosts() -> frozenset:
    extra = os.environ.get("ZLCOMPTA_ALLOWED_HOSTS", "")
    return LOOPBACK_HOSTS | {h.strip().lower() for h in extra.split(",") if h.strip()}


def _hostname(host_header: str) -> str:
    try:
        return (urlsplit(f"//{host_header}").hostname or "").lower()
    except ValueError:
        return ""


def refusal_reason(path: str, headers: Headers) -> Optional[str]:
    if SIGNED_WEBHOOK.fullmatch(path):
        return None
    host = headers.get("host", "")
    if _hostname(host) not in _allowed_hosts():
        return (
            "Adresse non autorisée. ZLCompta répond seulement sur ce poste. Pour une autre adresse, "
            "ajoutez-la à la variable ZLCOMPTA_ALLOWED_HOSTS."
        )
    if not path.startswith("/api"):
        return None

    source = headers.get("origin") or ""
    if not source and headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        # Lien ou image : pas d'Origin, la page d'origine est dans Referer (absente = refus)
        parts = urlsplit(headers.get("referer") or "")
        source = f"{parts.scheme}://{parts.netloc}" if parts.netloc else "null"
    if not source or source.lower() in (f"http://{host}".lower(), f"https://{host}".lower()):
        return None
    if _is_dev() and _DEV_ORIGIN.fullmatch(source):
        return None
    return "Requête refusée : elle ne vient pas de l'interface ZLCompta."


def _is_launch_key(value: str) -> bool:
    return hmac.compare_digest(value.encode("utf-8", "replace"), _launch_key.encode())


def _launch_answer(scope, headers: Headers):
    """Réponse à donner à la place de l'application, ou None si la demande vient bien de la fenêtre de ce lancement."""
    global _window_linked
    path = scope["path"]
    if path == OPEN_PATH:
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        if not _is_launch_key(query.get("cle", [""])[0]):
            return HTMLResponse(_CLOSED_PAGE, status_code=403)
        target = query.get("vers", ["/"])[0]
        if not re.fullmatch(r"/(?![/\\])[^\x00-\x20\\]*", target):
            target = "/"
        answer = RedirectResponse(target, status_code=303, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
        answer.set_cookie(LAUNCH_COOKIE, _launch_key, httponly=True, samesite="lax", path="/")
        return answer
    if path == "/api/health" or SIGNED_WEBHOOK.fullmatch(path):
        return None
    is_api = path == "/api" or path.startswith("/api/")
    if not is_api and "." in path.rsplit("/", 1)[-1]:
        return None  # fichiers de l'interface, publics
    try:
        cookie = SimpleCookie(headers.get("cookie", "")).get(LAUNCH_COOKIE)
    except CookieError:
        cookie = None
    if cookie and _is_launch_key(cookie.value):
        if is_api and not _window_linked:
            _window_linked = True
            logger.info("Fenêtre reliée au moteur")  # cherché par les essais Mac et Windows
        return None
    return JSONResponse({"detail": _CLOSED}, status_code=403) if is_api else HTMLResponse(_CLOSED_PAGE, status_code=403)


class LocalAccessMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # L'accès des clients a déjà fait ses propres contrôles (session, dossier, espace client seulement)
        if scope["type"] == "http" and not client_door_var.get():
            headers = Headers(scope=scope)
            reason = refusal_reason(scope["path"], headers)
            answer = JSONResponse({"detail": reason}, status_code=403) if reason else _launch_answer(scope, headers) if _launch_key else None
            if answer is not None:
                await answer(scope, receive, send)
                return
        await self.app(scope, receive, send)
