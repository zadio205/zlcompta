"""
Taille maximale de ce que le serveur accepte de recevoir.

Les fichiers sont lus en mémoire : sans limite, un seul envoi trop gros arrêterait le serveur pour tout le cabinet.
"""
import os

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from .access import SIGNED_WEBHOOK
from .auth.middleware import CLIENT_PREFIX, INVITATION_PATHS, PUBLIC_PATHS

_MB = 1024 * 1024
_PUBLIC_MB = 5  # appels acceptés sans session
_CLIENT_MB = 26  # une pièce de 25 Mo déposée par un client
_RESTORE_MB = 4096  # toute la base et toutes les pièces
_RESTORE_PATHS = {"/api/system/backup/restore", "/api/system/backup/dossiers/restore"}


def _limit_mb(path: str) -> int:
    if path in PUBLIC_PATHS or path in INVITATION_PATHS or SIGNED_WEBHOOK.fullmatch(path):
        return _PUBLIC_MB
    if path.startswith(CLIENT_PREFIX):
        return _CLIENT_MB
    if path.rstrip("/") in _RESTORE_PATHS:
        return _RESTORE_MB
    try:
        return max(1, int(os.environ.get("ZLCOMPTA_MAX_UPLOAD_MB", "500")))
    except ValueError:
        return 500


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        limit = _limit_mb(scope["path"])
        detail = f"Envoi trop volumineux : {limit} Mo au maximum. Rien n'a été enregistré."
        announced = Headers(scope=scope).get("content-length", "")
        if announced.isdigit() and int(announced) > limit * _MB:
            await JSONResponse({"detail": detail}, status_code=413, headers={"Connection": "close"})(scope, receive, send)
            return
        received = 0

        async def counted():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit * _MB:  # taille non annoncée, ou fausse
                raise HTTPException(status_code=413, detail=detail)
            return message

        await self.app(scope, counted, send)
