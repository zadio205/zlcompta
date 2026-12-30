"""Connexion, premier démarrage et gestion des comptes du mode serveur."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import devices
from ..auth.context import ROLE_CLIENT, ROLE_COLLAB, ROLE_EC, current_user, is_business_space, is_demo_space, is_hosted, is_invitation_mode, is_server_mode, may_validate
from ..auth.service import (
    COOKIE_NAME,
    MIN_PASSWORD_LENGTH,
    SESSION_MAX,
    WEB_ROLES,
    active_admin_ids,
    assigned_dossiers,
    check_shared_views,
    close_sessions,
    create_account,
    create_first_admin,
    generate_temporary_password,
    ip_limiter,
    login_limiter,
    open_session,
    sees_everything,
    set_dossiers,
    set_password,
    set_shared_views,
    set_validation_right,
    setup_required,
    shared_views,
    verify_password,
)
from ..database import get_db
from ..services import mailer
from ..models import LocalUser, UserCredential, WebDevice, WebInvitation, WebSession


def _server_only() -> None:
    if not is_server_mode():
        raise HTTPException(status_code=404, detail="Disponible uniquement en mode serveur.")


def _password_only() -> None:
    _server_only()
    if is_invitation_mode():
        raise HTTPException(status_code=404, detail="Ce serveur s'ouvre par lien d'invitation, sans mot de passe.")


router = APIRouter(prefix="/api/auth", tags=["Mode serveur : connexion & comptes"])


class LoginReq(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=256)


class SetupReq(BaseModel):
    code: str = Field(max_length=100)
    username: str
    full_name: str
    email: str = ""
    password: str = Field(max_length=256)


class PasswordReq(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class AccountCreateReq(BaseModel):
    username: str = ""  # inutile avec l'accès par invitation
    full_name: str
    email: str = ""
    role: str = ROLE_COLLAB
    all_dossiers: bool = False
    can_validate: bool = False
    company_ids: list[int] = []
    shared_views: list[str] = []  # client seulement


class AccountUpdateReq(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None
    all_dossiers: Optional[bool] = None
    can_validate: Optional[bool] = None
    company_ids: Optional[list[int]] = None
    shared_views: Optional[list[str]] = None


def _user_out(u: LocalUser) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "full_name": u.full_name,
        "role": u.role,
        "email": u.email,
        "avatar_url": u.avatar_url or "",
    }


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _set_cookie(response: Response, request: Request, name: str, value: str, max_age: int = int(SESSION_MAX.total_seconds())) -> None:
    response.set_cookie(name, value, max_age=max_age, httponly=True, samesite="strict", secure=request.url.scheme == "https", path="/")


def _start_session(db: Session, user: LocalUser, request: Request, response: Response) -> None:
    _set_cookie(response, request, COOKIE_NAME, open_session(db, user, _client_ip(request), request.headers.get("user-agent", "")))


@router.get("/status")
def auth_status(db: Session = Depends(get_db)):
    if not is_server_mode():
        return {"server_mode": False, "setup_required": False, "user": None}
    me = current_user()
    user = db.get(LocalUser, me.id) if me else None
    by_invitation = is_invitation_mode()
    device = devices.of_session(db, me.session_id) if by_invitation and me else None
    return {
        "server_mode": True,
        "by_invitation": by_invitation,
        "hosted": is_hosted(),
        "usage": "ENTREPRISE" if is_business_space() else "CABINET",
        "sends_mail": by_invitation and mailer.is_configured(),
        "manages_cabinets": bool(is_demo_space() and me and me.is_admin),
        "device_protected": bool(device and device.credential_id),
        "setup_required": not by_invitation and setup_required(db),
        "min_password_length": MIN_PASSWORD_LENGTH,
        "must_change_password": bool(me and me.must_change_password),
        "user": {**_user_out(user), "can_validate": may_validate()} if user else None,
    }


@router.post("/setup", dependencies=[Depends(_password_only)])
def first_setup(payload: SetupReq, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    ip_limiter.check(ip)
    try:
        user = create_first_admin(
            db,
            code=payload.code,
            username=payload.username,
            full_name=payload.full_name,
            email=payload.email,
            password=payload.password,
        )
    except HTTPException as exc:
        if exc.status_code == 403:
            ip_limiter.fail(ip)
        raise
    _start_session(db, user, request, response)
    return {"user": _user_out(user), "must_change_password": False}


@router.post("/login", dependencies=[Depends(_password_only)])
def login(payload: LoginReq, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    username = payload.username.strip().lower()
    key = f"{ip}|{username}"
    ip_limiter.check(ip)
    login_limiter.check(key)

    user = db.query(LocalUser).filter(LocalUser.username == username).first()
    cred = db.get(UserCredential, user.id) if user else None
    valid = verify_password(payload.password, cred.password_hash if cred else None)
    if not valid or not user.is_active or user.role not in WEB_ROLES:
        login_limiter.fail(key)
        ip_limiter.fail(ip)
        raise HTTPException(status_code=401, detail="Identifiant ou mot de passe incorrect.")
    login_limiter.clear(key)
    _start_session(db, user, request, response)
    return {"user": _user_out(user), "must_change_password": bool(cred.must_change_password)}


@router.post("/logout")
def logout(response: Response, db: Session = Depends(get_db)):
    me = current_user()
    if me:
        db.query(WebSession).filter(WebSession.id == me.session_id).delete()
        db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"status": "ok"}


@router.post("/password", dependencies=[Depends(_password_only)])
def change_password(payload: PasswordReq, request: Request, db: Session = Depends(get_db)):
    me = current_user()
    key = f"password|{me.id}"
    login_limiter.check(key)
    cred = db.get(UserCredential, me.id)
    if not verify_password(payload.current_password, cred.password_hash):
        login_limiter.fail(key)
        raise HTTPException(status_code=400, detail="Mot de passe actuel incorrect.")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=400, detail="Choisissez un mot de passe différent de l'actuel.")
    set_password(db, me.id, payload.new_password, must_change=False)
    close_sessions(db, me.id, keep_session_id=me.session_id)
    db.commit()
    login_limiter.clear(key)
    return {"status": "ok"}


# --- Comptes du cabinet (expert-comptable uniquement, contrôlé par ServerAuthMiddleware) ---
def _account_out(db: Session, u: LocalUser, cred: Optional[UserCredential]) -> dict:
    return {
        **_user_out(u),
        "is_active": bool(u.is_active),
        "has_password": cred is not None,
        "must_change_password": bool(cred and cred.must_change_password),
        "all_dossiers": sees_everything(u, cred),
        "can_validate": u.role == ROLE_EC or (u.role == ROLE_COLLAB and bool(cred and cred.can_validate)),
        "company_ids": assigned_dossiers(db, u.id),
        "shared_views": shared_views(u, cred),
        "last_login_at": f"{cred.last_login_at.isoformat()}Z" if cred and cred.last_login_at else None,
        **(_access_out(db, u.id) if is_invitation_mode() else {}),
    }


def _access_out(db: Session, user_id: int) -> dict:
    pending = db.query(WebInvitation).filter(WebInvitation.user_id == user_id, WebInvitation.used_at.is_(None)).first()
    return {
        "invitation_expires_at": f"{pending.expires_at.isoformat()}Z" if pending else None,
        "devices": [
            {"id": d.id, "label": d.label, "protected": bool(d.credential_id), "created_at": f"{d.created_at.isoformat()}Z", "last_seen_at": f"{d.last_seen_at.isoformat()}Z"}
            for d in db.query(WebDevice).filter(WebDevice.user_id == user_id).order_by(WebDevice.id)
        ],
    }


def _check_client_rights(role: str, all_dossiers: Optional[bool], can_validate: Optional[bool]) -> None:
    if role == ROLE_CLIENT and (all_dossiers or can_validate):
        raise HTTPException(status_code=400, detail="Un client n'accède qu'aux dossiers cochés pour lui, et ne valide pas d'écriture.")


def _refuse_second_owner(role: str) -> None:
    if role == ROLE_EC and is_demo_space():
        raise HTTPException(
            status_code=400, detail="Dans la démonstration, l'expert-comptable gère aussi la liste des cabinets : invitez plutôt un collaborateur."
        )


def _refuse_client_in_business(role: str) -> None:
    if role == ROLE_CLIENT and is_business_space():
        raise HTTPException(status_code=400, detail="Dans l'espace d'une entreprise, invitez un membre de l'équipe ou un administrateur.")


def _get_user(db: Session, user_id: int) -> LocalUser:
    user = db.get(LocalUser, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Compte introuvable.")
    return user


@router.get("/users", dependencies=[Depends(_server_only)])
def list_accounts(db: Session = Depends(get_db)):
    rows = (
        db.query(LocalUser, UserCredential)
        .outerjoin(UserCredential, UserCredential.user_id == LocalUser.id)
        .order_by(LocalUser.id.asc())
        .all()
    )
    return [_account_out(db, u, c) for u, c in rows]


@router.post("/users", dependencies=[Depends(_server_only)])
def add_account(payload: AccountCreateReq, request: Request, db: Session = Depends(get_db)):
    _refuse_client_in_business(payload.role)
    _check_client_rights(payload.role, payload.all_dossiers, payload.can_validate)
    check_shared_views(payload.role, payload.shared_views)
    if is_invitation_mode():
        _refuse_second_owner(payload.role)
        user = devices.add_person(db, full_name=payload.full_name, email=payload.email, role=payload.role)
        issued = {"invitation": devices.invite(db, user, current_user().full_name)}
    else:
        password = generate_temporary_password()
        user = create_account(
            db,
            username=payload.username,
            full_name=payload.full_name,
            email=payload.email,
            role=payload.role,
            password=password,
            must_change=True,
        )
        issued = {"temporary_password": password}
    set_dossiers(db, user.id, all_dossiers=payload.all_dossiers, company_ids=payload.company_ids)
    set_validation_right(db, user.id, payload.can_validate)
    set_shared_views(db, user, payload.shared_views)
    db.commit()
    if "invitation" in issued:
        issued["invitation"] = devices.send_link(devices.add_app_code(issued["invitation"], request), current_user().full_name)
    return {**_account_out(db, user, db.get(UserCredential, user.id)), **issued}


@router.patch("/users/{user_id}", dependencies=[Depends(_server_only)])
def update_account(user_id: int, payload: AccountUpdateReq, db: Session = Depends(get_db)):
    user = _get_user(db, user_id)
    role = payload.role or user.role
    _check_client_rights(role, payload.all_dossiers, payload.can_validate)
    if role != user.role and ROLE_CLIENT in (role, user.role):
        # Un client et un membre du cabinet n'ont pas les mêmes droits : rien ne passe de l'un à l'autre
        raise HTTPException(status_code=400, detail="Un compte client reste un compte client : créez un autre compte pour cette personne.")
    if payload.role is not None:
        if payload.role not in WEB_ROLES:
            raise HTTPException(status_code=400, detail="Rôle invalide : expert-comptable, collaborateur ou client.")
        if payload.role != user.role:
            _refuse_second_owner(payload.role)
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active
    db.flush()
    if not active_admin_ids(db):
        db.rollback()
        raise HTTPException(status_code=400, detail="Il faut garder au moins un administrateur actif." if is_business_space() else "Le cabinet doit garder au moins un expert-comptable actif.")
    if not user.is_active:
        close_sessions(db, user.id)
        # Réactiver la personne ne rend pas l'accès à ses anciens appareils : il faut un nouveau lien
        devices.cancel_invitations(db, user.id)
        devices.remove_all(db, user.id)
    if payload.all_dossiers is not None or payload.company_ids is not None:
        set_dossiers(db, user.id, all_dossiers=payload.all_dossiers, company_ids=payload.company_ids)
    if payload.can_validate is not None:
        set_validation_right(db, user.id, payload.can_validate)
    if payload.shared_views is not None:
        set_shared_views(db, user, payload.shared_views)
    db.commit()
    return _account_out(db, user, db.get(UserCredential, user.id))


@router.post("/users/{user_id}/reset-password", dependencies=[Depends(_password_only)])
def reset_account_password(user_id: int, db: Session = Depends(get_db)):
    user = _get_user(db, user_id)
    password = generate_temporary_password()
    set_password(db, user.id, password, must_change=True)
    close_sessions(db, user.id)
    db.commit()
    return {**_account_out(db, user, db.get(UserCredential, user.id)), "temporary_password": password}
