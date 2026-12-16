"""Installation / mise à jour en 1 clic du serveur MCP ZLCompta dans les assistants Desktop."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from ..database import DATA_DIR
from .security import create_personal_token, delete_token_permanently, find_active_token

DMG_BACKEND_BIN = "/Applications/ZLCompta.app/Contents/Resources/backend/zlcompta-backend"
IS_WINDOWS = sys.platform == "win32"


def _windows_local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def _windows_roaming_appdata() -> Path:
    return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))


def packaged_backend_bin() -> str:
    """Chemin du moteur de l'application installée (.dmg macOS ou installeur Windows)."""
    if getattr(sys, "frozen", False):
        # Dans l'application packagée, ce processus EST zlcompta-backend(.exe).
        return sys.executable
    if IS_WINDOWS:
        return str(_windows_local_appdata() / "Programs" / "ZLCompta" / "zlcompta-backend.exe")
    return DMG_BACKEND_BIN


def packaged_data_dir() -> str:
    """Dossier de données de l'application installée."""
    if getattr(sys, "frozen", False):
        return str(DATA_DIR.resolve())
    if IS_WINDOWS:
        return str(_windows_local_appdata() / "ZLCompta")
    return str((_desktop_home() / "Library" / "Application Support" / "ZLCompta").resolve())


def _desktop_home() -> Path:
    override = os.environ.get("ZLCOMPTA_DESKTOP_CONFIG_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home()


def _client_specs() -> dict[str, dict]:
    home = _desktop_home()
    if sys.platform == "darwin":
        claude_cfg = home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    elif IS_WINDOWS:
        # Claude Desktop (installeur classique) : %APPDATA%\Claude ; version Microsoft Store
        # (MSIX) : dossier virtualisé %LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude.
        claude_cfg = _windows_roaming_appdata() / "Claude" / "claude_desktop_config.json"
        if not claude_cfg.parent.exists():
            for pkg in sorted((_windows_local_appdata() / "Packages").glob("Claude_*")):
                msix_dir = pkg / "LocalCache" / "Roaming" / "Claude"
                if msix_dir.exists():
                    claude_cfg = msix_dir / "claude_desktop_config.json"
                    break
    else:
        claude_cfg = home / ".config" / "Claude" / "claude_desktop_config.json"
    quit_hint = "Quittez complètement Claude Desktop (⌘Q) puis relancez-le."
    reload_hint = "Redémarrez Cursor ou exécutez « Reload Window » (⌘⇧P)."
    if IS_WINDOWS:
        quit_hint = "Quittez complètement Claude Desktop (icône de la zone de notification > Quitter) puis relancez-le."
        reload_hint = "Redémarrez Cursor ou exécutez « Reload Window » (Ctrl+Maj+P)."
    local = _windows_local_appdata() if IS_WINDOWS else None
    antigravity_cfg = home / ".gemini" / "config" / "mcp_config.json"
    cursor_cfg = home / ".cursor" / "mcp.json"
    gemini_cfg = home / ".gemini" / "settings.json"

    return {
        "claude": {
            "id": "claude",
            "label": "Claude Desktop",
            "config_path": claude_cfg,
            "app_detected": Path("/Applications/Claude.app").exists()
            or claude_cfg.parent.exists()
            or bool(local and (local / "AnthropicClaude").exists()),
            "restart_hint": quit_hint,
        },
        "antigravity": {
            "id": "antigravity",
            "label": "Antigravity Desktop",
            "config_path": antigravity_cfg,
            "app_detected": Path("/Applications/Antigravity.app").exists() or antigravity_cfg.parent.exists(),
            "restart_hint": "Rechargez Antigravity ou vérifiez « Options supplémentaires (…) → MCP Servers ».",
        },
        "cursor": {
            "id": "cursor",
            "label": "Cursor",
            "config_path": cursor_cfg,
            "app_detected": Path("/Applications/Cursor.app").exists()
            or cursor_cfg.parent.exists()
            or bool(local and (local / "Programs" / "cursor").exists()),
            "restart_hint": reload_hint,
        },
        "gemini_cli": {
            "id": "gemini_cli",
            "label": "Gemini CLI",
            "config_path": gemini_cfg,
            "app_detected": shutil.which("gemini") is not None or gemini_cfg.exists(),
            "restart_hint": "Relancez votre session Gemini CLI.",
        },
    }


def get_client_spec(client_id: str) -> dict:
    specs = _client_specs()
    if client_id not in specs:
        raise ValueError(f"Assistant inconnu : {client_id}. Valeurs supportées : {', '.join(specs.keys())}")
    return specs[client_id]


def _read_json_config(path: Path) -> dict:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Le fichier de configuration {path} contient un JSON invalide : {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Le fichier {path} doit contenir un objet JSON racine.")
    return data


def _write_json_config_safely(path: Path, data: dict) -> Optional[str]:
    backup_path: Optional[str] = None
    tmp_name: Optional[str] = None
    try:
        if not path.parent.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            bak = path.with_name(path.name + ".zlcompta.bak")
            shutil.copy2(path, bak)
            backup_path = str(bak)

        payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".zlcompta_tmp_", suffix=".json", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, path)
    except OSError as exc:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise PermissionError(
            f"Impossible d'écrire dans {path} ({exc}). Vérifiez que le serveur backend dispose des droits d'accès au dossier utilisateur."
        ) from exc
    return backup_path


def get_desktop_clients_status() -> list[dict]:
    out: list[dict] = []
    for cid, spec in _client_specs().items():
        cfg_path: Path = spec["config_path"]
        installed = False
        installed_command = ""
        installed_mode = ""
        config_error = ""
        config_exists = cfg_path.exists()

        if config_exists:
            try:
                cfg = _read_json_config(cfg_path)
                servers = cfg.get("mcpServers")
                if isinstance(servers, dict) and isinstance(servers.get("zlcompta"), dict):
                    zlc = servers["zlcompta"]
                    installed = True
                    installed_command = str(zlc.get("command") or "")
                    args_str = " ".join(str(a) for a in (zlc.get("args") or []))
                    if "zlcompta-backend" in installed_command:
                        installed_mode = "dmg"
                    elif "app.mcp_server" in args_str:
                        installed_mode = "local"
                    else:
                        installed_mode = "custom"
            except ValueError as exc:
                config_error = str(exc)

        out.append(
            {
                "id": cid,
                "label": spec["label"],
                "config_path": str(cfg_path),
                "app_detected": bool(spec["app_detected"]),
                "config_exists": config_exists,
                "installed": installed,
                "installed_command": installed_command,
                "installed_mode": installed_mode,
                "restart_hint": spec["restart_hint"],
                "config_error": config_error,
            }
        )
    return out


def install_desktop_client(
    db: Session,
    client_id: str,
    install_mode: str = "dmg",
    token: Optional[str] = None,
    scopes: Optional[Iterable[str]] = None,
    company_ids: Optional[Iterable[int]] = None,
    expires_in_days: Optional[int] = 90,
) -> dict:
    spec = get_client_spec(client_id)
    mode = (install_mode or "dmg").strip().lower()
    if mode not in ("dmg", "local"):
        raise ValueError("Mode d'installation invalide : utilisez 'dmg' ou 'local'.")

    cfg_path: Path = spec["config_path"]
    cfg = _read_json_config(cfg_path)
    servers = cfg.get("mcpServers")
    if servers is None:
        servers = {}
        cfg["mcpServers"] = servers
    elif not isinstance(servers, dict):
        raise ValueError(f"La clé 'mcpServers' dans {cfg_path} n'est pas un objet JSON.")

    provided_token = (token or "").strip()
    existing_tok = find_active_token(db, provided_token, kinds=["PAT"]) if provided_token else None
    if existing_tok is not None:
        secret = provided_token
        token_created = False
        token_id = existing_tok.id
        token_name = existing_tok.name
    else:
        tok, secret = create_personal_token(
            db,
            name=f"{spec['label']} (Auto)",
            scopes=scopes or ["zlcompta:lecture"],
            company_ids=company_ids,
            expires_in_days=expires_in_days,
        )
        token_created = True
        token_id = tok.id
        token_name = tok.name

    is_frozen = bool(getattr(sys, "frozen", False))
    if mode == "dmg":
        dmg_data_dir = packaged_data_dir()
        packaged_bin = packaged_backend_bin()
        server_entry: dict = {
            "command": packaged_bin,
            "args": ["mcp", "stdio"],
            "env": {
                "ZLCOMPTA_DATA_DIR": dmg_data_dir,
                "ZLCOMPTA_MCP_TOKEN": secret,
            },
        }
        binary_exists = Path(packaged_bin).is_file()
    else:
        server_entry = {
            "command": sys.executable,
            "args": ["mcp", "stdio"] if is_frozen else ["-m", "app.mcp_server", "stdio"],
            "env": {
                "ZLCOMPTA_DATA_DIR": str(DATA_DIR.resolve()),
                "ZLCOMPTA_MCP_TOKEN": secret,
            },
        }
        if not is_frozen:
            server_entry["cwd"] = str(Path(__file__).resolve().parents[2])
        binary_exists = Path(sys.executable).is_file()

    servers["zlcompta"] = server_entry
    try:
        backup_path = _write_json_config_safely(cfg_path, cfg)
    except Exception:
        if token_created:
            delete_token_permanently(db, token_id)
        raise

    return {
        "installed": True,
        "client_id": spec["id"],
        "label": spec["label"],
        "install_mode": mode,
        "config_path": str(cfg_path),
        "backup_path": backup_path,
        "token_created": token_created,
        "token_id": token_id,
        "token_name": token_name,
        "binary_exists": binary_exists,
        "restart_hint": spec["restart_hint"],
        "clients": get_desktop_clients_status(),
    }


def uninstall_desktop_client(client_id: str) -> dict:
    spec = get_client_spec(client_id)
    cfg_path: Path = spec["config_path"]
    if not cfg_path.exists():
        return {
            "removed": False,
            "client_id": spec["id"],
            "label": spec["label"],
            "config_path": str(cfg_path),
            "backup_path": None,
            "restart_hint": spec["restart_hint"],
            "clients": get_desktop_clients_status(),
        }

    cfg = _read_json_config(cfg_path)
    servers = cfg.get("mcpServers")
    removed = False
    backup_path: Optional[str] = None
    if isinstance(servers, dict) and "zlcompta" in servers:
        del servers["zlcompta"]
        removed = True
        backup_path = _write_json_config_safely(cfg_path, cfg)

    return {
        "removed": removed,
        "client_id": spec["id"],
        "label": spec["label"],
        "config_path": str(cfg_path),
        "backup_path": backup_path,
        "restart_hint": spec["restart_hint"],
        "clients": get_desktop_clients_status(),
    }
