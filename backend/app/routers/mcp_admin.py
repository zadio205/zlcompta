"""Administration du serveur MCP depuis l'interface ZLCompta : clés d'accès et journal des appels IA."""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import DATA_DIR, get_db
from ..mcp_server.desktop_install import (
    get_desktop_clients_status,
    install_desktop_client,
    packaged_backend_bin,
    packaged_data_dir,
    uninstall_desktop_client,
)
from ..mcp_server.security import SCOPES, create_personal_token, delete_token_permanently, normalize_scopes, revoke_token
from ..models import McpAccessToken, McpCallLog

router = APIRouter(prefix="/api/mcp", tags=["Serveur MCP (assistants IA)"])


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: List[str] = Field(default_factory=lambda: ["zlcompta:lecture"])
    company_ids: Optional[List[int]] = None
    actor_name: Optional[str] = None
    expires_in_days: Optional[int] = Field(default=None, ge=1, le=3650)


class DesktopInstallReq(BaseModel):
    install_mode: str = "dmg"
    token: Optional[str] = None
    scopes: Optional[List[str]] = None
    company_ids: Optional[List[int]] = None
    expires_in_days: Optional[int] = Field(default=90, ge=1, le=3650)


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
    is_frozen = bool(getattr(sys, "frozen", False))
    resolved_data_dir = str(DATA_DIR.resolve())
    dmg_data_dir = packaged_data_dir()
    return {
        "mcp_url": f"{url}/mcp",
        "issuer": url,
        "scopes": SCOPES,
        "data_dir": resolved_data_dir,
        "is_packaged_macos": bool(is_frozen and sys.platform == "darwin"),
        "is_packaged_windows": bool(is_frozen and sys.platform == "win32"),
        "platform": "windows" if sys.platform == "win32" else ("macos" if sys.platform == "darwin" else "linux"),
        "dmg_command": packaged_backend_bin(),
        "dmg_args": ["mcp", "stdio"],
        "dmg_data_dir": dmg_data_dir,
        "local_command": sys.executable,
        "local_args": ["mcp", "stdio"] if is_frozen else ["-m", "app.mcp_server", "stdio"],
        "local_cwd": None if is_frozen else str(Path(__file__).resolve().parents[2]),
        "mcp_port": int(os.environ.get("ZLCOMPTA_MCP_PORT", 8765)),
    }


@router.get("/tokens")
def list_tokens(db: Session = Depends(get_db)):
    rows = db.query(McpAccessToken).filter(McpAccessToken.kind == "PAT").order_by(McpAccessToken.id.desc()).all()
    return [_token_out(t, db) for t in rows]


@router.post("/tokens")
def create_token(payload: TokenCreate, db: Session = Depends(get_db)):
    try:
        scopes = normalize_scopes(payload.scopes)
        tok, secret = create_personal_token(db, payload.name, scopes, payload.company_ids, payload.actor_name, payload.expires_in_days)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {**_token_out(tok, db), "token": secret, "warning": "Copiez cette clé maintenant : elle ne sera plus jamais affichée."}


@router.delete("/tokens/{token_id}")
def delete_token(
    token_id: int,
    permanent: bool = Query(False),
    db: Session = Depends(get_db),
):
    tok = db.query(McpAccessToken).filter(McpAccessToken.id == token_id, McpAccessToken.kind == "PAT").first()
    if not tok:
        raise HTTPException(status_code=404, detail="Clé introuvable.")
    if permanent:
        deleted_count = delete_token_permanently(db, token_id)
        return {"deleted": True, "deleted_count": deleted_count, "token_id": token_id}
    return {"revoked_count": revoke_token(db, token_id), "revoked_at": datetime.utcnow().isoformat()}


@router.get("/desktop-clients")
def list_desktop_clients():
    return {
        "clients": get_desktop_clients_status(),
        "dmg_binary_exists": Path(packaged_backend_bin()).is_file(),
    }


@router.post("/desktop-clients/{client_id}/install")
def api_install_desktop_client(client_id: str, payload: DesktopInstallReq, db: Session = Depends(get_db)):
    try:
        scopes = normalize_scopes(payload.scopes) if payload.scopes else None
        return install_desktop_client(
            db,
            client_id=client_id,
            install_mode=payload.install_mode,
            token=payload.token,
            scopes=scopes,
            company_ids=payload.company_ids,
            expires_in_days=payload.expires_in_days,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Erreur d'accès au fichier de configuration : {exc}")


@router.delete("/desktop-clients/{client_id}/install")
def api_uninstall_desktop_client(client_id: str):
    try:
        return uninstall_desktop_client(client_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Erreur d'accès au fichier de configuration : {exc}")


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
