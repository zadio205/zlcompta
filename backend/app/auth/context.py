"""Utilisateur authentifié de la requête en cours (toujours None hors mode serveur)."""
from __future__ import annotations

import os
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException

ROLE_EC = "EXPERT_COMPTABLE"
ROLE_COLLAB = "COLLABORATEUR"
ROLE_CLIENT = "DIRIGEANT"  # client du cabinet : uniquement son espace

# États que le cabinet peut ouvrir à un client, en lecture seule (services/shared_statements.py). Aucun par défaut
CLIENT_VIEWS = {
    "BILAN": "Bilan",
    "RESULTAT": "Compte de résultat",
    "BALANCE": "Balance générale",
    "GRAND_LIVRE": "Grand livre",
    "TIERS": "Factures en attente de paiement",
}


# Requête arrivée par l'accès des clients de l'application de bureau : elle suit les règles du mode serveur, le poste non
client_door_var: ContextVar[bool] = ContextVar("zlc_client_door", default=False)


def is_server_mode() -> bool:
    return client_door_var.get() or os.environ.get("ZLCOMPTA_SERVER_MODE", "").strip().lower() in ("1", "true", "yes", "on")


def is_invitation_mode() -> bool:
    """Accès par lien d'invitation et appareil reconnu, sans identifiant ni mot de passe."""
    return client_door_var.get() or (is_server_mode() and os.environ.get("ZLCOMPTA_ACCESS", "").strip().lower() == "invitation")


def is_hosted() -> bool:
    """Cabinet servi par le portail web : la machine n'appartient pas au cabinet et en sert d'autres."""
    return is_server_mode() and bool(os.environ.get("ZLCOMPTA_PORTAL_SECRET"))


def is_demo_space() -> bool:
    """Espace de démonstration du propriétaire du logiciel, qui y gère aussi la liste des cabinets."""
    return is_hosted() and os.environ.get("ZLCOMPTA_DEMO_SPACE") == "1"


def is_business_space() -> bool:
    """Espace d'une TPE ou PME sur le portail web. Fixé par le portail : une sauvegarde restaurée n'y change rien."""
    return is_server_mode() and os.environ.get("ZLCOMPTA_USAGE") == "ENTREPRISE"


def administrator() -> str:
    """Qui gère les accès, dans les messages. Une entreprise n'a pas d'expert-comptable dans son espace."""
    return "l'administrateur de votre espace" if is_business_space() else "l'expert-comptable"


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
    shared_views: frozenset[str] = frozenset()  # clés de CLIENT_VIEWS, pour un client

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
        raise HTTPException(status_code=403, detail=f"{action} : action réservée à {administrator()}.")


def may_validate() -> bool:
    """Valider une écriture est définitif : l'expert-comptable en donne le droit compte par compte."""
    user = current_user()
    return user is None or user.is_admin or user.can_validate


def require_validation_right(action: str) -> None:
    if not may_validate():
        raise HTTPException(status_code=403, detail=f"{action} : votre compte n'a pas ce droit. {administrator().capitalize()} peut vous le donner.")
