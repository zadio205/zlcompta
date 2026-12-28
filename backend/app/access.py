"""
Qui a le droit d'appeler l'API locale.

L'API n'a pas de mot de passe en mode poste : elle ne répond donc qu'à l'interface de ZLCompta. Sans ce
filtre, n'importe quel site ouvert dans le navigateur pourrait lire les dossiers ou y écrire.

- l'adresse demandée (Host) doit être celle du poste, ce qui bloque aussi le « DNS rebinding » ;
- une requête émise par une autre page web que l'interface est refusée.

Les appels hors navigateur (scripts, serveur MCP) n'envoient pas ces en-têtes : ce filtre ne protège pas
d'un programme déjà installé sur le poste.
"""
import os
import re
from typing import Optional
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from .auth.context import client_door_var

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DEV_ORIGIN = re.compile(r"http://(localhost|127\.0\.0\.1):(517[3-9]|4173)")
# Appelés par des serveurs partenaires, ils vérifient eux-mêmes une signature
SIGNED_WEBHOOK = re.compile(r"/api/(edi/webhook|companies/\d+/banking/webhooks/[a-z]+)/?")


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


class LocalAccessMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # L'accès des clients a déjà fait ses propres contrôles (session, dossier, espace client seulement)
        if scope["type"] == "http" and not client_door_var.get():
            reason = refusal_reason(scope["path"], Headers(scope=scope))
            if reason:
                await JSONResponse({"detail": reason}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
