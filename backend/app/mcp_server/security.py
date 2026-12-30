"""Jetons d'accès MCP, périmètres (scopes) et identité de l'appelant."""
from __future__ import annotations

import contextvars
import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from mcp.server.auth.provider import AccessToken
from sqlalchemy.orm import Session

from ..models import McpAccessToken, McpOAuthCode

SCOPE_LECTURE = "zlcompta:lecture"
SCOPE_REVISION = "zlcompta:revision"
SCOPE_SAISIE = "zlcompta:saisie"

SCOPES: dict[str, str] = {
    SCOPE_LECTURE: "Lecture : dossiers, plan comptable, écritures, balances, grand livre, pièces, banque, révision.",
    SCOPE_REVISION: "Révision : notes et statuts de révision, questions client, pointage des lignes.",
    SCOPE_SAISIE: "Saisie : écritures en brouillard (jamais validées), lettrage, rapprochement bancaire.",
}
ALL_SCOPES = list(SCOPES.keys())

# Raccourcis acceptés en CLI / API : "lecture,revision" → scopes complets
SCOPE_ALIASES = {
    "lecture": SCOPE_LECTURE,
    "read": SCOPE_LECTURE,
    "revision": SCOPE_REVISION,
    "saisie": SCOPE_SAISIE,
    "write": SCOPE_SAISIE,
}

PAT_PREFIX = "zlc_pat_"
ACCESS_PREFIX = "zlc_at_"
REFRESH_PREFIX = "zlc_rt_"


def normalize_scopes(raw: Iterable[str] | str | None) -> list[str]:
    if raw is None:
        return [SCOPE_LECTURE]
    if isinstance(raw, str):
        raw = raw.replace(",", " ").split()
    out: list[str] = []
    for s in raw:
        s = s.strip()
        if not s:
            continue
        s = SCOPE_ALIASES.get(s, s)
        if s not in SCOPES:
            raise ValueError(f"Périmètre inconnu : {s}. Valeurs possibles : {', '.join(ALL_SCOPES)}")
        if s not in out:
            out.append(s)
    if SCOPE_LECTURE not in out:
        # La lecture est le socle de tous les autres périmètres.
        out.insert(0, SCOPE_LECTURE)
    return out


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def generate_secret(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def parse_company_ids(raw: str | None) -> Optional[set[int]]:
    if not raw:
        return None
    return {int(x) for x in str(raw).split(",") if x.strip()}


def create_personal_token(
    db: Session,
    name: str,
    scopes: Iterable[str] | str | None = None,
    company_ids: Optional[Iterable[int]] = None,
    actor_name: Optional[str] = None,
    expires_in_days: Optional[int] = None,
) -> tuple[McpAccessToken, str]:
    """Crée une clé personnelle (PAT). Le secret en clair n'est retourné qu'une seule fois."""
    company_ids = None if company_ids is None else set(company_ids)
    if company_ids is not None and not company_ids:
        raise ValueError("Choisissez au moins un dossier, ou « tous les dossiers ».")
    secret = generate_secret(PAT_PREFIX)
    tok = McpAccessToken(
        kind="PAT",
        name=name.strip()[:120] or "Clé MCP",
        token_hash=hash_secret(secret),
        token_prefix=secret[: len(PAT_PREFIX) + 4],
        scopes=" ".join(normalize_scopes(scopes)),
        company_ids=",".join(str(int(c)) for c in sorted(company_ids)) if company_ids else "",
        actor_name=(actor_name or f"Assistant IA — {name}").strip()[:120],
        expires_at=(datetime.utcnow() + timedelta(days=expires_in_days)) if expires_in_days else None,
    )
    db.add(tok)
    db.commit()
    db.refresh(tok)
    return tok, secret


def revoke_token(db: Session, token_id: int) -> int:
    """Révoque un jeton et tous les jetons OAuth qui en dérivent. Retourne le nombre révoqués."""
    now = datetime.utcnow()
    count = 0
    pending = [token_id]
    while pending:
        tid = pending.pop()
        tok = db.query(McpAccessToken).filter(McpAccessToken.id == tid).first()
        if not tok:
            continue
        if tok.revoked_at is None:
            tok.revoked_at = now
            count += 1
        pending.extend(c.id for c in db.query(McpAccessToken).filter(McpAccessToken.parent_id == tid).all())
    db.commit()
    return count


def revoke_all_tokens(db: Session) -> int:
    """Après une restauration complète : la sauvegarde contient des clés révoquées ou supprimées depuis, et les numéros de
    dossier d'une clé limitée peuvent désigner d'autres entreprises. Chaque assistant IA reçoit une nouvelle clé."""
    db.query(McpOAuthCode).delete(synchronize_session=False)
    count = db.query(McpAccessToken).filter(McpAccessToken.revoked_at.is_(None)).update(
        {McpAccessToken.revoked_at: datetime.utcnow()}, synchronize_session=False
    )
    db.commit()
    return count


def is_token_active(db: Session, token_id: Optional[int]) -> bool:
    tok = db.get(McpAccessToken, token_id) if token_id else None
    return bool(tok and tok.revoked_at is None and (tok.expires_at is None or tok.expires_at >= datetime.utcnow()))


def delete_token_permanently(db: Session, token_id: int) -> int:
    """Supprime définitivement une clé et ses jetons/codes OAuth dérivés tout en préservant les logs d'audit."""
    ordered_ids: list[int] = []
    seen: set[int] = set()
    queue: list[int] = [token_id]
    while queue:
        tid = queue.pop(0)
        if tid in seen:
            continue
        tok = db.query(McpAccessToken).filter(McpAccessToken.id == tid).first()
        if not tok:
            continue
        seen.add(tid)
        ordered_ids.append(tid)
        children = db.query(McpAccessToken).filter(McpAccessToken.parent_id == tid).all()
        for child in children:
            if child.id not in seen:
                queue.append(child.id)

    if not ordered_ids:
        return 0

    db.query(McpOAuthCode).filter(McpOAuthCode.pat_id.in_(ordered_ids)).delete(synchronize_session=False)
    for tid in reversed(ordered_ids):
        db.query(McpAccessToken).filter(McpAccessToken.id == tid).delete(synchronize_session=False)
    db.commit()
    return len(ordered_ids)


def find_active_token(db: Session, secret: str, kinds: Iterable[str] | None = None) -> Optional[McpAccessToken]:
    if not secret:
        return None
    tok = db.query(McpAccessToken).filter(McpAccessToken.token_hash == hash_secret(secret.strip())).first()
    if not tok or tok.revoked_at is not None:
        return None
    if kinds and tok.kind not in set(kinds):
        return None
    if tok.expires_at and tok.expires_at < datetime.utcnow():
        return None
    # Un jeton dérivé n'est valable que si sa clé d'origine l'est encore.
    if tok.parent_id:
        parent = db.query(McpAccessToken).filter(McpAccessToken.id == tok.parent_id).first()
        if not parent or parent.revoked_at is not None or (parent.expires_at and parent.expires_at < datetime.utcnow()):
            return None
    return tok


class ZlcAccessToken(AccessToken):
    """AccessToken MCP enrichi des droits ZLCompta."""

    token_id: int
    actor_name: str
    company_ids: Optional[list[int]] = None


def utc_timestamp(dt: datetime) -> float:
    """Convertit un datetime SQLite (stocké en UTC naïf) ou aware en timestamp Unix UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).timestamp()
    return dt.timestamp()


def to_access_token(tok: McpAccessToken, secret: str) -> ZlcAccessToken:
    return ZlcAccessToken(
        token=secret,
        client_id=tok.client_id or f"pat-{tok.id}",
        scopes=tok.scopes.split(),
        expires_at=int(utc_timestamp(tok.expires_at)) if tok.expires_at else None,
        resource=tok.resource,
        subject=tok.actor_name,
        token_id=tok.id,
        actor_name=tok.actor_name,
        company_ids=sorted(parse_company_ids(tok.company_ids)) if tok.company_ids else None,
    )


@dataclass
class Principal:
    token_id: Optional[int]
    actor_name: str
    scopes: list[str]
    company_ids: Optional[set[int]] = None
    client_id: str = ""
    extra: dict = field(default_factory=dict)

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes

    def can_access_company(self, company_id: int) -> bool:
        return self.company_ids is None or int(company_id) in self.company_ids


# Principal fixé au démarrage en mode stdio (pas de requête HTTP porteuse de jeton).
_stdio_principal: contextvars.ContextVar[Optional[Principal]] = contextvars.ContextVar("zlc_stdio_principal", default=None)
_STDIO_FALLBACK: Optional[Principal] = None


def set_stdio_principal(p: Principal) -> None:
    global _STDIO_FALLBACK
    _STDIO_FALLBACK = p
    _stdio_principal.set(p)


def current_principal() -> Optional[Principal]:
    from mcp.server.auth.middleware.auth_context import get_access_token

    at = get_access_token()
    if at is not None:
        if isinstance(at, ZlcAccessToken):
            return Principal(
                token_id=at.token_id,
                actor_name=at.actor_name,
                scopes=list(at.scopes),
                company_ids=set(at.company_ids) if at.company_ids else None,
                client_id=at.client_id,
            )
        return None
    return _stdio_principal.get() or _STDIO_FALLBACK
