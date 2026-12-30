"""Accès par lien d'invitation : ouverture du lien, appareils reconnus, et échanges avec le portail web."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import devices
from ..auth.context import ROLE_EC, administrator, current_user, is_invitation_mode
from ..auth.service import COOKIE_NAME, DEVICE_COOKIE, ip_limiter
from ..database import get_db
from ..models import LocalUser, WebDevice, WebInvitation, WebRecoveryCode
from .auth import _client_ip, _get_user, _set_cookie


def _by_invitation_only() -> None:
    if not is_invitation_mode():
        raise HTTPException(status_code=404, detail="Disponible uniquement avec l'accès par invitation.")


router = APIRouter(prefix="/api/auth", tags=["Mode serveur : accès par invitation"], dependencies=[Depends(_by_invitation_only)])


class TokenReq(BaseModel):
    token: str = Field(max_length=200)


class ActivationReq(TokenReq):
    code: str = Field(max_length=20)
    pin: str = Field(max_length=20)


class RecoveryReq(BaseModel):
    code: str = Field(max_length=200)
    pin: str = Field(max_length=20)


class InviteAgainReq(BaseModel):
    email: str = Field(default="", max_length=150)  # corrige l'adresse de la personne


class CredentialReq(BaseModel):
    credential: dict


class UnlockReq(BaseModel):
    """Code personnel, ou clé d'accès de l'appareil."""

    pin: str = Field(default="", max_length=20)
    credential: Optional[dict] = None


def _limited(request: Request, action):
    """Même limite d'essais que pour un mot de passe : un lien ou un code ne se devine pas."""
    ip = _client_ip(request)
    ip_limiter.check(ip)
    try:
        return action()
    except HTTPException as exc:
        if exc.status_code == 403:
            ip_limiter.fail(ip)
        raise


def _enter(db: Session, user: LocalUser, pin: str, request: Request, response: Response) -> dict:
    """Reconnaît ce navigateur. Un expert-comptable reçoit son code de secours, affiché une seule fois."""
    known = devices.find(db, request.cookies.get(DEVICE_COOKIE))
    if known:  # nouveau lien ouvert sur un appareil déjà connu : il le remplace
        devices.remove(db, known[0])
    needs_code = user.role == ROLE_EC and db.get(WebRecoveryCode, user.id) is None
    code = devices.new_recovery_code(db, user.id) if needs_code else None
    token, session = devices.register(db, user, pin, _client_ip(request), request.headers.get("user-agent", ""))
    _set_cookie(response, request, DEVICE_COOKIE, token, devices.DEVICE_COOKIE_AGE)
    _set_cookie(response, request, COOKIE_NAME, session)
    return {"status": "ok", "full_name": user.full_name, "recovery_code": code}


@router.post("/invitation/apercu")
def preview_invitation(payload: TokenReq, request: Request, db: Session = Depends(get_db)):
    return _limited(request, lambda: devices.preview(db, payload.token))


@router.post("/invitation/code")
def send_activation_code(payload: TokenReq, request: Request, db: Session = Depends(get_db)):
    return _limited(request, lambda: devices.send_code(db, payload.token))


@router.post("/invitation/activer")
def accept_invitation(payload: ActivationReq, request: Request, response: Response, db: Session = Depends(get_db)):
    pin = devices.check_pin_choice(payload.pin)
    return _enter(db, _limited(request, lambda: devices.accept(db, payload.token, payload.code)), pin, request, response)


@router.post("/secours")
def recover_access(payload: RecoveryReq, request: Request, response: Response, db: Session = Depends(get_db)):
    pin = devices.check_pin_choice(payload.pin)
    return _enter(db, _limited(request, lambda: devices.use_recovery_code(db, payload.code)), pin, request, response)


# --- Appareil de la personne ---
def _this_device(request: Request, db: Session) -> tuple[WebDevice, LocalUser]:
    found = devices.find(db, request.cookies.get(DEVICE_COOKIE))
    if not found:
        raise HTTPException(status_code=401, detail="Cet appareil n'est pas reconnu.")
    return found


def _open(db: Session, device: WebDevice, user: LocalUser, request: Request, response: Response) -> dict:
    session = devices.start_session(db, device, user, _client_ip(request), request.headers.get("user-agent", ""))
    _set_cookie(response, request, COOKIE_NAME, session)
    _set_cookie(response, request, DEVICE_COOKIE, request.cookies[DEVICE_COOKIE], devices.DEVICE_COOKIE_AGE)
    return {"opened": True}


@router.post("/appareil/ouvrir")
def recognise_device(request: Request, db: Session = Depends(get_db)):
    """Appareil reconnu : reste à saisir le code personnel, ou à utiliser l'empreinte si elle est activée."""
    device, user = _this_device(request, db)
    return {"full_name": user.full_name, "passkey": devices.passkey_request(device, request) if device.credential_id else None}


@router.post("/appareil/deverrouiller")
def unlock_device(payload: UnlockReq, request: Request, response: Response, db: Session = Depends(get_db)):
    device, user = _this_device(request, db)
    if payload.credential is None:
        devices.check_pin(db, device, payload.pin)
    elif device.credential_id:
        devices.check_passkey(device, payload.credential, request)
    else:
        raise HTTPException(status_code=400, detail="Cet appareil n'a pas de clé d'accès.")
    return _open(db, device, user, request, response)


@router.post("/appareil/oublier")
def forget_device(request: Request, response: Response, db: Session = Depends(get_db)):
    """La personne retire elle-même l'accès de ce navigateur. Il faudra un nouveau lien."""
    found = devices.find(db, request.cookies.get(DEVICE_COOKIE))
    if found:
        devices.remove(db, found[0])
        db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")
    response.delete_cookie(DEVICE_COOKIE, path="/")
    return {"status": "ok"}


def _signed_in_device(db: Session) -> tuple[WebDevice, LocalUser]:
    me = current_user()
    device = devices.of_session(db, me.session_id)
    if device is None:
        raise HTTPException(status_code=409, detail="Rouvrez l'application puis recommencez.")
    return device, db.get(LocalUser, me.id)


@router.post("/appareil/cle/options")
def passkey_options(request: Request, db: Session = Depends(get_db)):
    return devices.passkey_registration(*_signed_in_device(db), request)


@router.post("/appareil/cle")
def add_passkey(payload: CredentialReq, request: Request, db: Session = Depends(get_db)):
    device, _ = _signed_in_device(db)
    devices.save_passkey(device, payload.credential, request)
    db.commit()
    return {"status": "ok"}


@router.post("/code-de-secours")
def renew_recovery_code(db: Session = Depends(get_db)):
    me = current_user()
    if not me.is_admin:
        raise HTTPException(status_code=403, detail=f"Action réservée à {administrator()}.")
    code = devices.new_recovery_code(db, me.id)
    db.commit()
    return {"recovery_code": code}


# --- Comptes du cabinet (expert-comptable uniquement, contrôlé par ServerAuthMiddleware) ---
@router.post("/users/{user_id}/invitation")
def invite_again(user_id: int, request: Request, payload: Optional[InviteAgainReq] = None, db: Session = Depends(get_db)):
    """Nouveau lien : autre appareil, appareil perdu, code personnel oublié ou lien expiré."""
    user = _get_user(db, user_id)
    if payload and payload.email.strip():
        user.email = payload.email.strip()
    if not user.is_active:
        raise HTTPException(status_code=400, detail="Réactivez d'abord cette personne.")
    me = current_user().full_name
    link = devices.invite(db, user, me)
    db.commit()
    return {"invitation": devices.send_link(devices.add_app_code(link, request), me)}


@router.delete("/users/{user_id}/appareils/{device_id}")
def remove_device(user_id: int, device_id: int, db: Session = Depends(get_db)):
    device = db.get(WebDevice, device_id)
    if device is None or device.user_id != user_id:
        raise HTTPException(status_code=404, detail="Appareil introuvable.")
    me = current_user()
    if user_id == me.id and db.query(WebDevice).filter(WebDevice.user_id == user_id).count() == 1:
        raise HTTPException(status_code=400, detail="C'est votre seul appareil : ajoutez-en un autre avant de retirer celui-ci.")
    devices.remove(db, device)
    db.commit()
    return {"status": "ok"}


# --- Portail web (appels internes, contrôlés par ServerAuthMiddleware) ---
portal = APIRouter(prefix="/api/interne", include_in_schema=False)


class FirstAccessReq(BaseModel):
    full_name: str = Field(max_length=120)
    email: str = Field(default="", max_length=150)
    invited_by: str = Field(default="", max_length=120)


@portal.get("/utilisateurs")
def list_people(db: Session = Depends(get_db)):
    return devices.people(db)


@portal.post("/premier-acces")
def first_access(payload: FirstAccessReq, db: Session = Depends(get_db)):
    """Lien du premier expert-comptable. Refusé dès qu'un expert-comptable est entré : le propriétaire du logiciel ne
    peut donc pas s'inviter dans un cabinet qui travaille."""
    if devices.has_active_accountant(db):
        raise HTTPException(status_code=409, detail="Cet espace est déjà actif : seul son administrateur peut inviter quelqu'un.")
    return {"invitation": first_accountant(db, payload.full_name, payload.email, payload.invited_by)}


def first_accountant(db: Session, full_name: str, email: str, invited_by: str) -> dict:
    user = (
        db.query(LocalUser)
        .join(WebInvitation, WebInvitation.user_id == LocalUser.id)
        .filter(LocalUser.role == ROLE_EC, WebInvitation.used_at.is_(None))
        .first()
    )
    if user:  # premier lien jamais ouvert : même personne, coordonnées corrigées
        user.full_name, user.email = full_name.strip()[:120] or user.full_name, email.strip()[:150]
    else:
        user = devices.add_person(db, full_name=full_name, email=email, role=ROLE_EC)
    link = devices.invite(db, user, invited_by)
    db.commit()
    return devices.send_link(link, invited_by)

