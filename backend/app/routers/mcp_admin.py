"""Administration du serveur MCP depuis l'interface ZLCompta : clés d'accès et journal des appels IA."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..mcp_server.security import SCOPES, create_personal_token, normalize_scopes, revoke_token
from ..models import McpAccessToken, McpCallLog

router = APIRouter(prefix="/api/mcp", tags=["Serveur MCP (assistants IA)"])


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: List[str] = Field(default_factory=lambda: ["zlcompta:lecture"])
    company_ids: Optional[List[int]] = None
    actor_name: Optional[str] = None
    expires_in_days: Optional[int] = Field(default=None, ge=1, le=3650)


def _token_out(t: McpAccessToken, db: Session) -> dict:
    derived = (
        db.query(McpAccessToken)
        .filter(McpAccessToken.parent_id == t.id, McpAccessToken.kind == "OAUTH_REFRESH", McpAccessToken.revoked_at.is_(None))
        .all()
    )
    return {
        "id": t.id,
        "name": t.name,
        "prefix": t.token_prefix,
        "scopes": t.scopes.split(),
        "company_ids": [int(x) for x in t.company_ids.split(",")] if t.company_ids else None,
        "actor_name": t.actor_name,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "expires_at": t.expires_at.isoformat() if t.expires_at else None,
        "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
        "revoked": t.revoked_at is not None,
        "connected_clients": sorted({d.actor_name.split(" via ", 1)[-1] for d in derived}),
    }


@router.get("/info")
def mcp_info():
    from ..mcp_server.server import public_url

    url = public_url()
    return {"mcp_url": f"{url}/mcp", "issuer": url, "scopes": SCOPES}


@router.get("/tokens")
def list_tokens(db: Session = Depends(get_db)):
    rows = db.query(McpAccessToken).filter(McpAccessToken.kind == "PAT").order_by(McpAccessToken.id.desc()).all()
    return [_token_out(t, db) for t in rows]


@router.post("/tokens")
def create_token(payload: TokenCreate, db: Session = Depends(get_db)):
    try:
        scopes = normalize_scopes(payload.scopes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    tok, secret = create_personal_token(db, payload.name, scopes, payload.company_ids, payload.actor_name, payload.expires_in_days)
    return {**_token_out(tok, db), "token": secret, "warning": "Copiez cette clé maintenant : elle ne sera plus jamais affichée."}


@router.delete("/tokens/{token_id}")
def delete_token(token_id: int, db: Session = Depends(get_db)):
    tok = db.query(McpAccessToken).filter(McpAccessToken.id == token_id, McpAccessToken.kind == "PAT").first()
    if not tok:
        raise HTTPException(status_code=404, detail="Clé introuvable.")
    return {"revoked_count": revoke_token(db, token_id), "revoked_at": datetime.utcnow().isoformat()}


@router.get("/logs")
def list_logs(
    company_id: Optional[int] = None,
    tool_name: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    q = db.query(McpCallLog)
    if company_id is not None:
        q = q.filter(McpCallLog.company_id == company_id)
    if tool_name:
        q = q.filter(McpCallLog.tool_name == tool_name)
    if status:
        q = q.filter(McpCallLog.status == status)
    return [
        {
            "id": r.id,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "actor_name": r.actor_name,
            "tool_name": r.tool_name,
            "company_id": r.company_id,
            "status": r.status,
            "error_message": r.error_message,
            "duration_ms": r.duration_ms,
            "arguments": r.arguments_json,
        }
        for r in q.order_by(McpCallLog.id.desc()).limit(limit).all()
    ]
