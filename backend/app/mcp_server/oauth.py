"""Serveur d'autorisation OAuth 2.1 intégré au serveur MCP.

Claude, ChatGPT, Gemini et Mistral Le Chat savent s'enregistrer seuls (enregistrement dynamique
RFC 7591) puis ouvrir une page de consentement. Ici, le consentement se fait en collant une clé
personnelle ZLCompta (zlc_pat_…) créée par le cabinet : les jetons émis héritent de ses droits
(périmètres, dossiers autorisés, nom d'auteur) et sont révoqués avec elle.
"""
from __future__ import annotations

import html
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from ..database import SessionLocal
from ..models import McpAccessToken, McpOAuthClient, McpOAuthCode
from .security import (
    ACCESS_PREFIX,
    REFRESH_PREFIX,
    SCOPE_LECTURE,
    SCOPES,
    ZlcAccessToken,
    find_active_token,
    generate_secret,
    hash_secret,
    revoke_token,
    to_access_token,
    utc_timestamp,
)

ACCESS_TTL_SECONDS = 3600
REFRESH_TTL_DAYS = 30
CODE_TTL_SECONDS = 300
PENDING_TTL_SECONDS = 600
MAX_CONSENT_ATTEMPTS = 5


class ZlcAuthorizationCode(AuthorizationCode):
    pat_id: int


class ZlcRefreshToken(RefreshToken):
    token_id: int


@dataclass
class _PendingAuthorization:
    client_id: str
    client_name: str
    params: AuthorizationParams
    created: float
    attempts: int = 0


class ZlcOAuthProvider:
    """Implémentation de OAuthAuthorizationServerProvider adossée à la base ZLCompta."""

    def __init__(self, issuer_url: str):
        self.issuer_url = issuer_url.rstrip("/")
        self._pending: dict[str, _PendingAuthorization] = {}

    # --- Clients -----------------------------------------------------------------
    async def get_client(self, client_id: str) -> Optional[OAuthClientInformationFull]:
        with SessionLocal() as db:
            row = db.query(McpOAuthClient).filter(McpOAuthClient.client_id == client_id).first()
            return OAuthClientInformationFull.model_validate_json(row.client_info_json) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        with SessionLocal() as db:
            db.add(
                McpOAuthClient(
                    client_id=client_info.client_id,
                    client_name=(client_info.client_name or "")[:200],
                    client_info_json=client_info.model_dump_json(),
                )
            )
            db.commit()

    # --- Autorisation ------------------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        self._purge_pending()
        rid = secrets.token_urlsafe(24)
        self._pending[rid] = _PendingAuthorization(
            client_id=client.client_id,
            client_name=client.client_name or client.client_id,
            params=params,
            created=time.time(),
        )
        return f"{self.issuer_url}/oauth/consent?rid={rid}"

    def _purge_pending(self) -> None:
        now = time.time()
        for k in [k for k, v in self._pending.items() if now - v.created > PENDING_TTL_SECONDS]:
            self._pending.pop(k, None)

    async def consent_page(self, request: Request) -> Response:
        self._purge_pending()
        if request.method == "GET":
            rid = request.query_params.get("rid", "")
            pending = self._pending.get(rid)
            if not pending:
                return _page("Demande expirée", "<p>Cette demande d'autorisation a expiré. Relancez la connexion depuis votre assistant IA.</p>", 400)
            return _consent_form(rid, pending)

        form = await request.form()
        rid = str(form.get("rid", ""))
        pending = self._pending.get(rid)
        if not pending:
            return _page("Demande expirée", "<p>Cette demande d'autorisation a expiré. Relancez la connexion depuis votre assistant IA.</p>", 400)
        redirect_uri = str(pending.params.redirect_uri)
        state = pending.params.state

        if form.get("action") != "approve":
            self._pending.pop(rid, None)
            return RedirectResponse(
                construct_redirect_uri(redirect_uri, error="access_denied", error_description="Accès refusé par l'utilisateur", state=state),
                status_code=302,
            )

        pat_secret = str(form.get("pat", "")).strip()
        with SessionLocal() as db:
            pat = find_active_token(db, pat_secret, kinds=["PAT"])
            if not pat:
                pending.attempts += 1
                if pending.attempts >= MAX_CONSENT_ATTEMPTS:
                    self._pending.pop(rid, None)
                    return _page("Trop de tentatives", "<p>Clé invalide à plusieurs reprises : la demande est annulée.</p>", 403)
                return _consent_form(rid, pending, error="Clé ZLCompta invalide, expirée ou révoquée.")

            requested = pending.params.scopes or list(SCOPES.keys())
            chosen = [str(s) for s in form.getlist("scope")] or requested
            granted = [s for s in chosen if s in requested and s in pat.scopes.split()]
            if SCOPE_LECTURE not in granted and SCOPE_LECTURE in pat.scopes.split():
                granted.insert(0, SCOPE_LECTURE)

            code = secrets.token_urlsafe(32)
            data = {
                "scopes": granted,
                "code_challenge": pending.params.code_challenge,
                "redirect_uri": redirect_uri,
                "redirect_uri_provided_explicitly": pending.params.redirect_uri_provided_explicitly,
                "resource": pending.params.resource,
                "client_name": pending.client_name,
            }
            db.add(
                McpOAuthCode(
                    code_hash=hash_secret(code),
                    client_id=pending.client_id,
                    pat_id=pat.id,
                    data_json=json.dumps(data),
                    expires_at=datetime.utcnow() + timedelta(seconds=CODE_TTL_SECONDS),
                )
            )
            db.commit()
        self._pending.pop(rid, None)
        return RedirectResponse(construct_redirect_uri(redirect_uri, code=code, state=state), status_code=302)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> Optional[ZlcAuthorizationCode]:
        with SessionLocal() as db:
            row = db.query(McpOAuthCode).filter(McpOAuthCode.code_hash == hash_secret(authorization_code)).first()
            if not row or row.used or row.client_id != client.client_id or row.expires_at < datetime.utcnow():
                return None
            d = json.loads(row.data_json)
            return ZlcAuthorizationCode(
                code=authorization_code,
                scopes=d["scopes"],
                expires_at=utc_timestamp(row.expires_at),
                client_id=row.client_id,
                code_challenge=d["code_challenge"],
                redirect_uri=d["redirect_uri"],
                redirect_uri_provided_explicitly=d["redirect_uri_provided_explicitly"],
                resource=d.get("resource"),
                pat_id=row.pat_id,
            )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: ZlcAuthorizationCode
    ) -> OAuthToken:
        with SessionLocal() as db:
            row = db.query(McpOAuthCode).filter(McpOAuthCode.code_hash == hash_secret(authorization_code.code)).first()
            if not row or row.used:
                raise TokenError("invalid_grant", "Code d'autorisation déjà utilisé ou inconnu.")
            row.used = True
            pat = db.query(McpAccessToken).filter(McpAccessToken.id == row.pat_id).first()
            if not pat or pat.revoked_at is not None:
                db.commit()
                raise TokenError("invalid_grant", "La clé ZLCompta d'origine a été révoquée.")
            client_name = json.loads(row.data_json).get("client_name") or client.client_id
            token = self._issue_pair(db, pat, client.client_id, client_name, authorization_code.scopes, authorization_code.resource)
            db.commit()
            return token

    def _issue_pair(self, db, pat: McpAccessToken, client_id: str, client_name: str, scopes: list[str], resource: Optional[str]) -> OAuthToken:
        access = generate_secret(ACCESS_PREFIX)
        refresh = generate_secret(REFRESH_PREFIX)
        common = dict(
            name=f"{pat.name} → {client_name}"[:120],
            scopes=" ".join(scopes),
            company_ids=pat.company_ids,
            actor_name=f"{pat.actor_name} via {client_name}"[:120],
            client_id=client_id,
            parent_id=pat.id,
            resource=resource,
        )
        db.add(
            McpAccessToken(
                kind="OAUTH_ACCESS",
                token_hash=hash_secret(access),
                token_prefix=access[:11],
                expires_at=datetime.utcnow() + timedelta(seconds=ACCESS_TTL_SECONDS),
                **common,
            )
        )
        db.add(
            McpAccessToken(
                kind="OAUTH_REFRESH",
                token_hash=hash_secret(refresh),
                token_prefix=refresh[:11],
                expires_at=datetime.utcnow() + timedelta(days=REFRESH_TTL_DAYS),
                **common,
            )
        )
        return OAuthToken(
            access_token=access,
            token_type="Bearer",
            expires_in=ACCESS_TTL_SECONDS,
            scope=" ".join(scopes),
            refresh_token=refresh,
        )

    # --- Rafraîchissement --------------------------------------------------------
    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> Optional[ZlcRefreshToken]:
        with SessionLocal() as db:
            tok = find_active_token(db, refresh_token, kinds=["OAUTH_REFRESH"])
            if not tok or tok.client_id != client.client_id:
                return None
            return ZlcRefreshToken(
                token=refresh_token,
                client_id=tok.client_id,
                scopes=tok.scopes.split(),
                expires_at=int(utc_timestamp(tok.expires_at)) if tok.expires_at else None,
                resource=tok.resource,
                token_id=tok.id,
            )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: ZlcRefreshToken, scopes: list[str]
    ) -> OAuthToken:
        with SessionLocal() as db:
            old = db.query(McpAccessToken).filter(McpAccessToken.id == refresh_token.token_id).first()
            pat = db.query(McpAccessToken).filter(McpAccessToken.id == old.parent_id).first() if old else None
            if not old or not pat or old.revoked_at is not None or pat.revoked_at is not None:
                raise TokenError("invalid_grant", "Jeton de rafraîchissement invalide.")
            granted = [s for s in (scopes or refresh_token.scopes) if s in refresh_token.scopes]
            old.revoked_at = datetime.utcnow()  # rotation
            client_name = old.actor_name.split(" via ", 1)[-1] if " via " in old.actor_name else client.client_id
            token = self._issue_pair(db, pat, client.client_id, client_name, granted, old.resource)
            db.commit()
            return token

    # --- Vérification / révocation ----------------------------------------------
    async def load_access_token(self, token: str) -> Optional[ZlcAccessToken]:
        with SessionLocal() as db:
            tok = find_active_token(db, token, kinds=["PAT", "OAUTH_ACCESS"])
            if not tok:
                return None
            tok.last_used_at = datetime.utcnow()
            if tok.parent_id:
                parent = db.query(McpAccessToken).filter(McpAccessToken.id == tok.parent_id).first()
                if parent:
                    parent.last_used_at = tok.last_used_at
            db.commit()
            return to_access_token(tok, token)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        with SessionLocal() as db:
            tok = db.query(McpAccessToken).filter(McpAccessToken.token_hash == hash_secret(token.token)).first()
            if tok and tok.kind != "PAT":
                revoke_token(db, tok.id)


# --- Pages HTML ------------------------------------------------------------------

_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f4f6fb;color:#1c2333;margin:0}
main{max-width:520px;margin:48px auto;background:#fff;border-radius:14px;box-shadow:0 6px 24px rgba(20,30,60,.08);padding:28px 32px}
h1{font-size:20px;margin:0 0 6px} p.sub{color:#5b6478;margin:0 0 20px}
label{display:block;font-weight:600;margin:14px 0 6px} input[type=password]{width:100%;box-sizing:border-box;padding:10px 12px;border:1px solid #cdd3e0;border-radius:8px;font-size:15px}
.scope{display:flex;gap:10px;align-items:flex-start;font-weight:400;margin:8px 0} .scope small{color:#5b6478;display:block}
.err{background:#fdecec;color:#a11;padding:10px 12px;border-radius:8px} .row{display:flex;gap:10px;margin-top:22px}
button{flex:1;padding:11px;border-radius:8px;border:0;font-size:15px;cursor:pointer} .ok{background:#2f5bea;color:#fff} .no{background:#e8ebf2;color:#1c2333}
.note{font-size:13px;color:#5b6478;margin-top:18px}
"""


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><html lang='fr'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)} — ZLCompta</title><style>{_CSS}</style></head><body><main><h1>{html.escape(title)}</h1>{body}</main></body></html>",
        status_code=status,
        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


def _consent_form(rid: str, pending: _PendingAuthorization, error: str = "") -> HTMLResponse:
    requested = pending.params.scopes or list(SCOPES.keys())
    scopes_html = "".join(
        f"<label class='scope'><input type='checkbox' name='scope' value='{html.escape(s)}' checked>"
        f"<span>{html.escape(s)}<small>{html.escape(SCOPES.get(s, ''))}</small></span></label>"
        for s in requested
        if s in SCOPES
    )
    body = (
        f"<p class='sub'><b>{html.escape(pending.client_name)}</b> demande l'accès à votre comptabilité ZLCompta.</p>"
        + (f"<p class='err'>{html.escape(error)}</p>" if error else "")
        + "<form method='post' action='consent'>"
        f"<input type='hidden' name='rid' value='{html.escape(rid)}'>"
        "<label for='pat'>Clé d'accès ZLCompta (zlc_pat_…)</label>"
        "<input id='pat' type='password' name='pat' autocomplete='off' required autofocus>"
        f"<label>Droits accordés</label>{scopes_html}"
        "<div class='row'><button class='no' name='action' value='deny' formnovalidate>Refuser</button>"
        "<button class='ok' name='action' value='approve'>Autoriser</button></div>"
        "<p class='note'>Les droits effectifs ne dépassent jamais ceux de la clé (périmètres et dossiers autorisés). "
        "Les écritures créées par l'IA restent en brouillard jusqu'à validation humaine. "
        "Révoquez la clé dans ZLCompta pour couper l'accès immédiatement.</p></form>"
    )
    return _page("Autoriser un assistant IA", body)
