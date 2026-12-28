"""Filtre d'accès du mode serveur : toute route /api est refusée sans session, sauf liste explicite."""
from __future__ import annotations

import asyncio
import hmac
import os
import re
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from ..access import SIGNED_WEBHOOK
from .context import current_user_var, is_hosted, is_invitation_mode
from .dossiers import refuse_foreign_dossier
from .service import COOKIE_NAME, resolve_session

PUBLIC_PATHS = {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/api/auth/logout"}
# Accès par invitation : le lien, le code de secours ou l'appareil reconnu tiennent lieu de connexion
INVITATION_PATHS = {
    "/api/auth/invitation/apercu", "/api/auth/invitation/code", "/api/auth/invitation/activer", "/api/auth/secours",
    "/api/auth/appareil/ouvrir", "/api/auth/appareil/deverrouiller", "/api/auth/appareil/oublier",
}
OWN_DEVICE_PATHS = {"/api/auth/appareil/cle", "/api/auth/appareil/cle/options"}  # ouverts aussi à un client du cabinet
INTERNAL_PREFIX = "/api/interne/"  # portail web seulement
PASSWORD_CHANGE_PATHS = {"/api/auth/password"}
CLIENT_PREFIX = "/api/espace-client/"  # seules adresses ouvertes à un client du cabinet, avec son mot de passe
DOC_PATHS = ("/docs", "/redoc", "/openapi.json")
# Message clair pour l'utilisateur ; la protection elle-même est dans auth/dossiers.py
DOSSIER_PATH = re.compile(r"^/api/companies/([0-9]{1,12})(/|$)")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# Remplacent le fichier de base : aucune autre requête ne doit être en cours.
EXCLUSIVE_PATHS = {"/api/system/backup/restore", "/api/system/reset"}
EXCLUSIVE_WAIT_SECONDS = 30

# Réservé à l'expert-comptable : (méthodes ou None pour toutes, chemin).
EC_ONLY = [
    (None, re.compile(r"^/api/system(/|$)")),  # sauvegardes = toute la base, tous dossiers
    (None, re.compile(r"^/api/mcp(/|$)")),  # clés d'accès des assistants IA
    (None, re.compile(r"^/api/auth/users(/|$)")),
    ({"POST"}, re.compile(r"^/api/users/?$")),
    ({"PUT"}, re.compile(r"^/api/edi-edificas/config/?$")),  # identifiants partenaires EDI
    ({"PUT"}, re.compile(r"^/api/ai/config/?$")),  # clés API et adresse du fournisseur IA
    ({"POST"}, re.compile(r"^/api/ai/models/discover/?$")),
    ({"PUT", "DELETE"}, re.compile(r"^/api/acd/connection/?$")),  # identifiants ACD du cabinet
    # Choisir le dossier ACD donne accès à son contenu : un collaborateur pourrait sinon lire un dossier qui ne lui est pas ouvert
    (None, re.compile(r"^/api/acd/dossiers/?$")),
    ({"PUT", "DELETE"}, re.compile(r"^/api/companies/[0-9]+/acd/link/?$")),
]
# Modifie les fichiers de configuration du poste qui héberge le serveur : sans objet à distance.
SERVER_FORBIDDEN = re.compile(r"^/api/mcp/desktop-clients(/|$)")
# Sur le portail web, la machine sert plusieurs cabinets : rien ne s'écrit sur son disque à un endroit choisi à distance
HOSTED_FORBIDDEN = re.compile(r"^/api/(system/backup/external|mcp)(/|$)")


def _json(status: int, detail: str, code: str = "") -> JSONResponse:
    body = {"detail": detail}
    if code:
        body["code"] = code
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def _session_cookie(headers: Headers) -> str | None:
    try:
        morsel = SimpleCookie(headers.get("cookie", "")).get(COOKIE_NAME)
    except CookieError:
        return None
    return morsel.value if morsel else None


def _foreign_origin(headers: Headers) -> bool:
    origin = headers.get("origin")
    return origin is not None and urlsplit(origin).netloc.lower() != headers.get("host", "").lower()


class ServerAuthMiddleware:
    def __init__(self, app):
        self.app = app
        self._inflight = 0
        self._maintenance = False

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        path = scope.get("path", "")
        if scope["type"] != "http" or not (path == "/api" or path.startswith("/api/") or path.startswith(DOC_PATHS)):
            await self.app(scope, receive, send)
            return
        if self._maintenance:
            await _json(503, "Restauration en cours : réessayez dans un instant.")(scope, receive, send)
            return
        self._inflight += 1
        try:
            await self._handle(path, scope, receive, send)
        finally:
            self._inflight -= 1

    async def _handle(self, path, scope, receive, send):
        method = scope["method"]
        headers = Headers(scope=scope)

        if method not in SAFE_METHODS and _foreign_origin(headers):
            await _json(403, "Requête refusée : elle provient d'un autre site.")(scope, receive, send)
            return

        if method == "POST" and SIGNED_WEBHOOK.fullmatch(path):
            # Le partenaire n'a pas de session : la route vérifie elle-même sa signature. Aucun auteur n'est repris des en-têtes
            raw = [(k, v) for k, v in scope["headers"] if k not in (b"x-zl-actor", b"x-zl-role", b"cookie")]
            await self.app({**scope, "headers": raw}, receive, send)
            return

        if path.startswith(INTERNAL_PREFIX):
            secret = os.environ.get("ZLCOMPTA_PORTAL_SECRET", "")
            if not secret or not hmac.compare_digest(headers.get("x-zl-portail", "").encode(), secret.encode()):
                await _json(404, "Endpoint introuvable")(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return

        user = await run_in_threadpool(resolve_session, _session_cookie(headers))
        if path not in PUBLIC_PATHS and not (is_invitation_mode() and path in INVITATION_PATHS):
            refusal = self._refusal(user, method, path)
            if refusal is not None:
                await refusal(scope, receive, send)
                return

        # L'identité vient de la session, jamais des en-têtes envoyés par le navigateur.
        raw = [(k, v) for k, v in scope["headers"] if k not in (b"x-zl-actor", b"x-zl-role")]
        if user is not None:
            raw.append((b"x-zl-actor", user.full_name.encode("latin-1", "replace")))
            raw.append((b"x-zl-role", user.role.encode("latin-1")))
        scope = {**scope, "headers": raw}

        async def send_private(message):
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out["Cache-Control"] = "no-store"
                # Une pièce HTML ou SVG déposée en GED ne doit pas s'exécuter avec la session de l'utilisateur.
                if out.get("content-type", "").split(";")[0].strip().lower() in ("text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/xml") and path.startswith("/api/"):
                    out["Content-Security-Policy"] = "sandbox"
            await send(message)

        ctx = current_user_var.set(user)
        try:
            if method == "POST" and path.rstrip("/") in EXCLUSIVE_PATHS:
                await self._run_alone(scope, receive, send_private)
            else:
                dossier = DOSSIER_PATH.match(path)
                if dossier:
                    try:
                        refuse_foreign_dossier(int(dossier[1]))
                    except HTTPException as exc:
                        await _json(exc.status_code, exc.detail, "forbidden")(scope, receive, send)
                        return
                await self.app(scope, receive, send_private)
        finally:
            current_user_var.reset(ctx)

    @staticmethod
    def _refusal(user, method, path):
        if user is None:
            return _json(401, "Connexion requise.", "auth_required")
        if user.must_change_password and path not in PASSWORD_CHANGE_PATHS:
            return _json(403, "Choisissez d'abord un nouveau mot de passe.", "password_change_required")
        own = PASSWORD_CHANGE_PATHS | (OWN_DEVICE_PATHS if is_invitation_mode() else set())
        if user.is_client and path not in own and not path.startswith(CLIENT_PREFIX):
            return _json(403, "Cette partie est réservée au cabinet.", "forbidden")
        if SERVER_FORBIDDEN.match(path):
            return _json(403, "Indisponible en mode serveur : configurez l'assistant IA sur le poste concerné.")
        if is_hosted() and HOSTED_FORBIDDEN.match(path) and method not in SAFE_METHODS:
            return _json(403, "Indisponible dans la version web. Téléchargez la sauvegarde depuis cet écran pour en garder une copie.")
        if not user.is_admin and any((m is None or method in m) and rx.match(path) for m, rx in EC_ONLY):
            return _json(403, "Action réservée à l'expert-comptable.", "forbidden")
        return None

    async def _run_alone(self, scope, receive, send):
        if self._maintenance:
            await _json(503, "Une restauration est déjà en cours.")(scope, receive, send)
            return
        self._maintenance = True
        try:
            for _ in range(EXCLUSIVE_WAIT_SECONDS * 10):
                if self._inflight == 1:
                    break
                await asyncio.sleep(0.1)
            else:
                await _json(503, "Des collaborateurs travaillent encore : réessayez dans un instant.")(scope, receive, send)
                return

            async def reopen_then_send(message):
                # Le travail est fini quand part la fin de la réponse : rouvrir avant, sinon la requête suivante est refusée
                if message["type"] == "http.response.body" and not message.get("more_body"):
                    self._maintenance = False
                await send(message)

            await self.app(scope, receive, reopen_then_send)
        finally:
            self._maintenance = False
