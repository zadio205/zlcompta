"""Accès par code entre deux applications installées : côté cabinet (donner un code) et côté client (l'utiliser)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import cabinet_link, client_door
from ..access_code import InvalidCode, clean_site, decode
from ..actor import current_actor_name
from ..auth import devices
from ..auth.context import ROLE_CLIENT, is_server_mode
from ..auth.service import assigned_dossiers, check_shared_views, close_sessions, set_dossiers, set_shared_views, shared_views
from ..database import get_db
from ..models import LocalUser, UserCredential
from .auth import _access_out


def _desktop_only() -> None:
    if is_server_mode():
        raise HTTPException(status_code=404, detail="Disponible uniquement dans l'application installée.")


# --- Cabinet ---
router = APIRouter(prefix="/api/acces-clients", tags=["Accès des clients par code"], dependencies=[Depends(_desktop_only)])


class DoorReq(BaseModel):
    enabled: bool
    address: str = Field(default="", max_length=255)  # vide : adresse du poste sur le réseau
    port: int = Field(default=client_door.DEFAULT_PORT, ge=1024, le=65535)


class ClientReq(BaseModel):
    full_name: str = Field(max_length=120)
    company_ids: list[int] = Field(min_length=1)
    shared_views: list[str] = []


class RightsReq(BaseModel):
    company_ids: list[int] = Field(min_length=1)
    shared_views: list[str]


def _clients(db: Session):
    """Un profil « Dirigeant » du poste n'a pas d'accès : seuls comptent ceux créés ici ou en mode serveur."""
    return (
        db.query(LocalUser)
        .join(UserCredential, UserCredential.user_id == LocalUser.id)
        .filter(LocalUser.role == ROLE_CLIENT, LocalUser.is_active.is_(True))
        .order_by(LocalUser.full_name)
    )


def _client(db: Session, user_id: int) -> LocalUser:
    user = _clients(db).filter(LocalUser.id == user_id).first()
    if user is None:
        raise HTTPException(status_code=404, detail="Client introuvable.")
    return user


def _state(db: Session) -> dict:
    values = client_door.settings()
    try:
        site = client_door.public_site()
    except (client_door.DoorError, InvalidCode):
        site = ""
    return {
        **values,
        "open": client_door.is_open(),
        "error": client_door.last_error(),
        "site": site,
        "network_addresses": client_door.network_addresses(),
        "clients": [
            {
                "id": u.id,
                "full_name": u.full_name,
                "company_ids": assigned_dossiers(db, u.id),
                "shared_views": shared_views(u, db.get(UserCredential, u.id)),
                **_access_out(db, u.id),
            }
            for u in _clients(db)
        ],
    }


def _issue(db: Session, user: LocalUser) -> dict:
    """Le code d'activation est toujours remis par le cabinet : l'application de bureau n'envoie pas d'e-mails."""
    if not client_door.is_open():
        raise HTTPException(status_code=409, detail="Activez d'abord l'accès des clients.")
    link = devices.invite(db, user, current_actor_name(), by_hand=True)
    try:
        code = client_door.make_code(link["token"])
    except client_door.DoorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    db.commit()
    return {"full_name": user.full_name, "code": code, "activation_code": link["activation_code"], "expires_at": link["expires_at"]}


@router.get("")
def client_access(db: Session = Depends(get_db)):
    return _state(db)


@router.put("")
def switch_client_access(payload: DoorReq, request: Request, db: Session = Depends(get_db)):
    if payload.address.strip():
        try:
            clean_site(payload.address)
        except InvalidCode as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    if not payload.enabled or payload.port != client_door.settings()["port"]:
        client_door.close_door()
    client_door.save_settings(enabled=payload.enabled, address=payload.address.strip(), port=payload.port)
    if payload.enabled:
        try:
            client_door.open_door(request.app)
        except client_door.DoorError as exc:
            client_door.save_settings(enabled=False)
            raise HTTPException(status_code=409, detail=str(exc)) from None
    return _state(db)


@router.post("/clients")
def add_client(payload: ClientReq, db: Session = Depends(get_db)):
    check_shared_views(ROLE_CLIENT, payload.shared_views)
    user = devices.add_person(db, full_name=payload.full_name, email="", role=ROLE_CLIENT)
    set_dossiers(db, user.id, all_dossiers=False, company_ids=payload.company_ids)
    set_shared_views(db, user, payload.shared_views)
    return _issue(db, user)


@router.post("/clients/{user_id}/code")
def new_code(user_id: int, db: Session = Depends(get_db)):
    """Autre appareil, code personnel oublié ou code expiré. Les appareils déjà reconnus gardent leur accès."""
    return _issue(db, _client(db, user_id))


@router.put("/clients/{user_id}/droits")
def choose_rights(user_id: int, payload: RightsReq, db: Session = Depends(get_db)):
    """Dossiers et états comptables ouverts à ce client. Effet immédiat, sans nouveau code."""
    user = _client(db, user_id)
    set_dossiers(db, user.id, all_dossiers=False, company_ids=payload.company_ids)
    set_shared_views(db, user, payload.shared_views)
    db.commit()
    return _state(db)


@router.delete("/clients/{user_id}")
def remove_client(user_id: int, db: Session = Depends(get_db)):
    """Effet immédiat. Les pièces déjà envoyées restent dans le dossier."""
    user = _client(db, user_id)
    user.is_active = False
    close_sessions(db, user.id)
    devices.cancel_invitations(db, user.id)
    devices.remove_all(db, user.id)
    db.commit()
    return _state(db)


# --- Client ---
link_router = APIRouter(prefix=cabinet_link.LINK_PREFIX, tags=["Accès à l'espace d'un cabinet"], dependencies=[Depends(_desktop_only)])


class JoinReq(BaseModel):
    code: str = Field(max_length=2000)


class ActiveReq(BaseModel):
    active: bool


def _link_out(token: Optional[str] = None) -> dict:
    link = cabinet_link.current()
    return {"linked": link is not None, "active": bool(link and link["active"]), "site": link["site"] if link else "", **({"token": token} if token else {})}


@link_router.get("")
def cabinet_access():
    return _link_out()


@link_router.post("")
async def join_cabinet(payload: JoinReq):
    try:
        code = decode(payload.code)
        await cabinet_link.join(code)
    except InvalidCode as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except cabinet_link.CabinetUnreachable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return _link_out(code.token)


@link_router.put("")
def switch_cabinet(payload: ActiveReq):
    cabinet_link.set_active(payload.active)
    return _link_out()


@link_router.delete("")
def leave_cabinet():
    cabinet_link.forget()
    return _link_out()
