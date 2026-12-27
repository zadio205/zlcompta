"""Utilisateur authentifié de la requête en cours (toujours None hors mode serveur)."""
from __future__ import annotations

import os
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException

ROLE_EC = "EXPERT_COMPTABLE"
ROLE_COLLAB = "COLLABORATEUR"
ROLE_CLIENT = "DIRIGEANT"  # client du cabinet : uniquement son espace, jamais la comptabilité


def is_server_mode() -> bool:
    return os.environ.get("ZLCOMPTA_SERVER_MODE", "").strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    full_name: str
    role: str
    session_id: int
    must_change_password: bool = False
    # Dossiers autorisés, None sans restriction. Un dossier créé pendant la requête y est ajouté.
    dossiers: Optional[set[int]] = None
    can_validate: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_EC

    @property
    def is_client(self) -> bool:
        return self.role == ROLE_CLIENT


current_user_var: ContextVar[Optional[CurrentUser]] = ContextVar("zlc_current_user", default=None)


def current_user() -> Optional[CurrentUser]:
    return current_user_var.get()


def require_expert_comptable(action: str) -> None:
    """Refuse l'action à un collaborateur connecté. Sans effet dans l'application de bureau."""
    user = current_user()
    if user is not None and not user.is_admin:
        raise HTTPException(status_code=403, detail=f"{action} : action réservée à l'expert-comptable.")


def may_validate() -> bool:
    """Valider une écriture est définitif : l'expert-comptable en donne le droit compte par compte."""
    user = current_user()
    return user is None or user.is_admin or user.can_validate


def require_validation_right(action: str) -> None:
    if not may_validate():
        raise HTTPException(status_code=403, detail=f"{action} : votre compte n'a pas ce droit. L'expert-comptable peut vous le donner.")
