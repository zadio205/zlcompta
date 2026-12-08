"""
Factory du connecteur EDI-TDFC pilotée par variable d'environnement `EDI_PROVIDER_MODE`.
- `mock` (défaut) -> `MockEdiAdapter`
- `partner` / `teledec` -> `PartnerApiAdapter`
"""
import os
from pathlib import Path
from typing import Optional
from .base import EdiProvider
from .mock_adapter import MockEdiAdapter
from .partner_adapter import PartnerApiAdapter

_ENV_LOADED = False


def load_backend_env() -> None:
    """Charge `DATA_DIR/.env` puis `backend/.env` dans `os.environ` (sans écraser les variables déjà définies)."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    from ...database import DATA_DIR

    candidates = [
        DATA_DIR / ".env",
        Path(__file__).resolve().parents[3] / ".env",
    ]
    for env_path in candidates:
        if env_path.exists():
            for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    _ENV_LOADED = True


def get_edi_provider(mode: Optional[str] = None) -> EdiProvider:
    load_backend_env()
    selected = (mode if mode is not None else os.getenv("EDI_PROVIDER_MODE", "mock")).strip().lower()
    if selected in ("partner", "teledec", "api", "live"):
        return PartnerApiAdapter()
    if selected in ("mock", "local", "test", ""):
        return MockEdiAdapter()
    raise ValueError(f"Mode EDI_PROVIDER_MODE inconnu : '{selected}'. Valeurs attendues : 'mock' ou 'partner'.")
