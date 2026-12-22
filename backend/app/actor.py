"""
Auteur de l'action en cours (piste d'audit, visas, clôture).

Le nom vient de l'interface (en-têtes X-ZL-Actor / X-ZL-Role) et reste disponible pendant toute la
requête. Sans auteur connu, l'action est signée « Utilisateur non identifié » : l'application
n'attribue jamais une action à une personne qui ne l'a pas faite.

En mode serveur, l'auteur est toujours le compte connecté.
"""
from contextvars import ContextVar
from typing import Optional

from .auth.context import current_user

UNKNOWN_ACTOR = "Utilisateur non identifié"
UNKNOWN_ROLE = "NON_IDENTIFIE"

_actor_name: ContextVar[str] = ContextVar("zlcompta_actor_name", default="")
_actor_role: ContextVar[str] = ContextVar("zlcompta_actor_role", default="")


def set_current_actor(name: Optional[str], role: Optional[str]) -> None:
    _actor_name.set((name or "").strip()[:120])
    _actor_role.set((role or "").strip()[:30])


def current_actor_name(explicit: Optional[str] = None) -> str:
    user = current_user()
    if user is not None:
        return user.full_name
    return (explicit or "").strip() or _actor_name.get() or UNKNOWN_ACTOR


def current_actor_role(explicit: Optional[str] = None) -> str:
    user = current_user()
    if user is not None:
        return user.role
    return (explicit or "").strip() or _actor_role.get() or UNKNOWN_ROLE
