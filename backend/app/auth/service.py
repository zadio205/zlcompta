"""Mots de passe, sessions et premier démarrage du mode serveur."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..database import DATA_DIR, SessionLocal
from ..models import Company, DossierAccess, LocalUser, UserCredential, WebDevice, WebInvitation, WebRecoveryCode, WebSession
from .context import CLIENT_VIEWS, ROLE_CLIENT, ROLE_COLLAB, ROLE_EC, CurrentUser, is_business_space, is_invitation_mode

# Sur le portail web, un même navigateur peut avoir accès à plusieurs cabinets : chacun a ses propres cookies
_SPACE = os.environ.get("ZLCOMPTA_SPACE", "").strip()
COOKIE_NAME = f"zlc_session_{_SPACE}" if _SPACE else "zlc_session"
DEVICE_COOKIE = f"zlc_appareil_{_SPACE}" if _SPACE else "zlc_appareil"
SESSION_IDLE = timedelta(hours=12)
SESSION_MAX = timedelta(days=7)
LAST_SEEN_REFRESH = timedelta(minutes=5)
MIN_PASSWORD_LENGTH = 12
WEB_ROLES = (ROLE_EC, ROLE_COLLAB, ROLE_CLIENT)
SETUP_CODE_FILE = DATA_DIR / "code-premier-demarrage.txt"

# scrypt N=2^15, r=8, p=3 : environ 32 Mo par calcul, d'où la limite de calculs simultanés.
_SCRYPT = {"n": 2**15, "r": 8, "p": 3, "maxmem": 64 * 1024 * 1024, "dklen": 32}
_scrypt_slots = threading.BoundedSemaphore(4)
_setup_lock = threading.Lock()


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- Mots de passe ---------------------------------------------------------------
def _scrypt(password: str, salt: bytes) -> bytes:
    with _scrypt_slots:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    """Calcule toujours une empreinte, pour ne pas révéler par le temps de réponse qu'un compte existe."""
    salt, expected = b"\0" * 16, b""
    if stored:
        _, salt_b64, digest_b64 = stored.split("$")
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(digest_b64)
    return hmac.compare_digest(_scrypt(password, salt), expected)


def check_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(status_code=400, detail=f"Le mot de passe doit contenir au moins {MIN_PASSWORD_LENGTH} caractères.")
    if len(password) > 256:
        raise HTTPException(status_code=400, detail="Mot de passe trop long (256 caractères maximum).")


def generate_temporary_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4))


# --- Limitation des tentatives -----------------------------------------------------
class AttemptLimiter:
    """Compteur en mémoire : le serveur tourne dans un seul processus."""

    def __init__(self, max_failures: int, window_seconds: int):
        self.max_failures = max_failures
        self.window = window_seconds
        self._failures: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            for k in [k for k, v in self._failures.items() if now - v[-1] > self.window]:
                del self._failures[k]
            recent = [t for t in self._failures.get(key, []) if now - t <= self.window]
            if len(recent) >= self.max_failures:
                wait = int((self.window - (now - recent[0])) // 60) + 1
                raise HTTPException(status_code=429, detail=f"Trop de tentatives. Réessayez dans {wait} min.")

    def fail(self, key: str) -> None:
        with self._lock:
            self._failures[key] = [*self._failures.get(key, []), time.monotonic()][-self.max_failures:]

    def clear(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


login_limiter = AttemptLimiter(max_failures=5, window_seconds=15 * 60)
ip_limiter = AttemptLimiter(max_failures=30, window_seconds=15 * 60)


# --- Sessions ----------------------------------------------------------------------
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def open_session(db: Session, user: LocalUser, ip: str, user_agent: str, commit: bool = True) -> str:
    now = utcnow()
    db.query(WebSession).filter(
        (WebSession.expires_at < now) | (WebSession.last_seen_at < now - SESSION_IDLE)
    ).delete(synchronize_session=False)
    token = secrets.token_urlsafe(32)
    db.add(
        WebSession(
            token_hash=_hash_token(token),
            user_id=user.id,
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_MAX,
            ip=ip[:64],
            user_agent=user_agent[:200],
        )
    )
    cred = db.get(UserCredential, user.id)
    if cred:
        cred.last_login_at = now
    if commit:
        db.commit()
    return token


def resolve_session(token: Optional[str]) -> Optional[CurrentUser]:
    if not token:
        return None
    now = utcnow()
    with SessionLocal() as db:
        row = (
            db.query(WebSession, LocalUser, UserCredential)
            .join(LocalUser, LocalUser.id == WebSession.user_id)
            .join(UserCredential, UserCredential.user_id == LocalUser.id)
            .filter(WebSession.token_hash == _hash_token(token))
            .first()
        )
        if not row:
            return None
        sess, user, cred = row
        if sess.expires_at < now or sess.last_seen_at < now - SESSION_IDLE:
            return None
        if not user.is_active or user.role not in WEB_ROLES:
            return None
        resolved = CurrentUser(
            id=user.id,
            username=user.username,
            full_name=user.full_name,
            role=user.role,
            session_id=sess.id,
            must_change_password=bool(cred.must_change_password),
            can_validate=bool(cred.can_validate) and user.role != ROLE_CLIENT,
            shared_views=frozenset(shared_views(user, cred)),
            dossiers=None if sees_everything(user, cred) else set(assigned_dossiers(db, user.id)),
        )
        if now - sess.last_seen_at > LAST_SEEN_REFRESH:
            sess.last_seen_at = now
            db.commit()
        return resolved


def close_sessions(db: Session, user_id: int, keep_session_id: Optional[int] = None) -> None:
    q = db.query(WebSession).filter(WebSession.user_id == user_id)
    if keep_session_id is not None:
        q = q.filter(WebSession.id != keep_session_id)
    q.delete(synchronize_session=False)


# --- Comptes -------------------------------------------------------------------------
_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,49}$")


def normalize_username(username: str) -> str:
    clean = username.strip().lower()
    if not _USERNAME_RE.match(clean):
        raise HTTPException(
            status_code=400,
            detail="Identifiant invalide : 3 à 50 caractères, lettres sans accent, chiffres, point, tiret ou souligné.",
        )
    return clean


def create_account(
    db: Session, *, username: str, full_name: str, email: str, role: str, password: str, must_change: bool
) -> LocalUser:
    username = normalize_username(username)
    full_name = full_name.strip()
    if not full_name:
        raise HTTPException(status_code=400, detail="Le nom complet est obligatoire.")
    if role not in WEB_ROLES:
        raise HTTPException(status_code=400, detail="Rôle invalide : expert-comptable, collaborateur ou client.")
    check_password_policy(password)
    if db.query(LocalUser).filter(LocalUser.username == username).first():
        raise HTTPException(status_code=409, detail="Cet identifiant est déjà utilisé.")
    user = LocalUser(username=username, full_name=full_name[:120], role=role, email=email.strip()[:150], avatar_url="", is_active=True)
    db.add(user)
    db.flush()
    db.add(UserCredential(user_id=user.id, password_hash=hash_password(password), must_change_password=must_change))
    db.commit()
    db.refresh(user)
    return user


def set_password(db: Session, user_id: int, password: str, must_change: bool) -> None:
    check_password_policy(password)
    cred = db.get(UserCredential, user_id)
    if cred is None:
        cred = UserCredential(user_id=user_id)
        db.add(cred)
    cred.password_hash = hash_password(password)
    cred.must_change_password = must_change


def sees_everything(user: LocalUser, cred: Optional[UserCredential]) -> bool:
    """Un client du cabinet ne voit jamais que les dossiers cochés pour lui. Une entreprise n'a que le sien : toute l'équipe y travaille."""
    return user.role == ROLE_EC or (user.role == ROLE_COLLAB and (is_business_space() or bool(cred and cred.all_dossiers)))


def assigned_dossiers(db: Session, user_id: int) -> list[int]:
    rows = db.query(DossierAccess.company_id).filter(DossierAccess.user_id == user_id).order_by(DossierAccess.company_id)
    return [r[0] for r in rows]


def set_validation_right(db: Session, user_id: int, allowed: bool) -> None:
    cred = db.get(UserCredential, user_id)
    if cred is None:
        raise HTTPException(status_code=400, detail="Donnez d'abord un mot de passe à ce compte.")
    cred.can_validate = allowed


def shared_views(user: LocalUser, cred: Optional[UserCredential]) -> list[str]:
    """États comptables ouverts à ce client, dans l'ordre d'affichage."""
    kept = (cred.shared_views or "").split(",") if cred and user.role == ROLE_CLIENT else ()
    return [v for v in CLIENT_VIEWS if v in kept]


def check_shared_views(role: str, views: list[str]) -> None:
    if role != ROLE_CLIENT and views:
        raise HTTPException(status_code=400, detail="Les états à consulter se choisissent pour un compte client.")
    if set(views) - set(CLIENT_VIEWS):
        raise HTTPException(status_code=400, detail="État comptable inconnu.")


def set_shared_views(db: Session, user: LocalUser, views: list[str]) -> None:
    check_shared_views(user.role, views)
    cred = db.get(UserCredential, user.id)
    if cred is None:
        raise HTTPException(status_code=400, detail="Donnez d'abord un mot de passe à ce compte.")
    cred.shared_views = ",".join(v for v in CLIENT_VIEWS if v in views)


def set_dossiers(db: Session, user_id: int, *, all_dossiers: Optional[bool], company_ids: Optional[list[int]]) -> None:
    cred = db.get(UserCredential, user_id)
    if cred is None:
        raise HTTPException(status_code=400, detail="Donnez d'abord un mot de passe à ce compte.")
    if all_dossiers is not None:
        cred.all_dossiers = all_dossiers
    if company_ids is not None:
        wanted = set(company_ids)
        known = {r[0] for r in db.query(Company.id).filter(Company.id.in_(wanted))}
        if wanted - known:
            raise HTTPException(status_code=404, detail="Dossier introuvable.")
        db.query(DossierAccess).filter(DossierAccess.user_id == user_id).delete(synchronize_session=False)
        db.add_all(DossierAccess(user_id=user_id, company_id=cid) for cid in sorted(wanted))


def active_admin_ids(db: Session) -> list[int]:
    # Par invitation, seul compte un expert-comptable qui a déjà ouvert son lien
    access = WebDevice if is_invitation_mode() else UserCredential
    rows = (
        db.query(LocalUser.id)
        .join(access, access.user_id == LocalUser.id)
        .filter(LocalUser.role == ROLE_EC, LocalUser.is_active.is_(True))
        .distinct()
        .all()
    )
    return [r[0] for r in rows]


# --- Premier démarrage -----------------------------------------------------------------
def setup_required(db: Session) -> bool:
    return not active_admin_ids(db)


def prepare_first_start() -> Optional[str]:
    """Crée (ou relit) le code à usage unique qui protège la création du premier compte."""
    if is_invitation_mode():
        return None
    with SessionLocal() as db:
        if not setup_required(db):
            SETUP_CODE_FILE.unlink(missing_ok=True)
            return None
    if SETUP_CODE_FILE.exists():
        code = SETUP_CODE_FILE.read_text(encoding="utf-8").strip()
        if code:
            return code
    code = generate_temporary_password()
    fd = os.open(SETUP_CODE_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(code + "\n")
    return code


def create_first_admin(db: Session, *, code: str, username: str, full_name: str, email: str, password: str) -> LocalUser:
    with _setup_lock:
        if not setup_required(db):
            raise HTTPException(status_code=409, detail="Le premier compte existe déjà : connectez-vous.")
        expected = prepare_first_start() or ""
        if not expected or not hmac.compare_digest(code.strip().lower().encode(), expected.encode()):
            raise HTTPException(status_code=403, detail="Code de premier démarrage incorrect.")
        user = create_account(
            db, username=username, full_name=full_name, email=email, role=ROLE_EC, password=password, must_change=False
        )
        SETUP_CODE_FILE.unlink(missing_ok=True)
        return user


def drop_client_access(db: Session) -> None:
    """Application de bureau restaurée : une sauvegarde ne rend jamais un accès retiré depuis. Chaque client reçoit un nouveau code."""
    clients = [i for (i,) in db.query(LocalUser.id).filter(LocalUser.role == ROLE_CLIENT)]
    for model in (WebSession, WebDevice, WebInvitation):
        db.query(model).filter(model.user_id.in_(clients)).delete(synchronize_session=False)
    db.commit()


# --- Restauration / remise à zéro ----------------------------------------------------------
_USER_FIELDS = ("username", "full_name", "role", "email", "avatar_url", "is_active")


_DEVICE_FIELDS = ("token_hash", "pin_hash", "pin_tries", "label", "created_at", "last_seen_at", "credential_id", "public_key", "sign_count")
_INVITATION_FIELDS = ("token_hash", "invited_by", "created_at", "expires_at", "used_at", "code_hash", "code_expires_at", "code_tries", "codes_sent")


def _access_rows(db: Session, user_id: int) -> dict:
    def rows(model, fields):
        return [{f: getattr(r, f) for f in fields} for r in db.query(model).filter(model.user_id == user_id)]

    return {
        "devices": rows(WebDevice, _DEVICE_FIELDS),
        "invitations": rows(WebInvitation, _INVITATION_FIELDS),
        "recovery": rows(WebRecoveryCode, ("code_hash", "created_at")),
    }


def snapshot_accounts() -> list[dict]:
    """Comptes de connexion à conserver quand le fichier de base est remplacé."""
    with SessionLocal() as db:
        rows = db.query(LocalUser, UserCredential).join(UserCredential, UserCredential.user_id == LocalUser.id).all()
        return [
            {
                **{f: getattr(u, f) for f in _USER_FIELDS},
                "password_hash": c.password_hash,
                "must_change_password": c.must_change_password,
                "all_dossiers": c.all_dossiers,
                "can_validate": c.can_validate,
                "shared_views": c.shared_views,
                **(_access_rows(db, u.id) if is_invitation_mode() else {}),
            }
            for u, c in rows
        ]


def reinstate_accounts(accounts: list[dict]) -> None:
    """Après remplacement de la base : une sauvegarde venant d'un poste n'a pas de mots de passe, les comptes
    actuels du serveur y sont donc remis, sans leurs dossiers attribués : les numéros de dossier ne sont plus
    les mêmes. Une sauvegarde de serveur garde ses propres comptes. Dans tous les
    cas, chacun doit se reconnecter."""
    with SessionLocal() as db:
        db.query(WebSession).delete(synchronize_session=False)
        by_invitation = is_invitation_mode()
        if by_invitation:
            # Une sauvegarde ne rend jamais un accès retiré depuis, et n'en apporte pas d'un autre cabinet
            for model in (WebDevice, WebInvitation, WebRecoveryCode, DossierAccess, UserCredential):
                db.query(model).delete(synchronize_session=False)
        if by_invitation or setup_required(db):
            for acc in accounts:
                user = db.query(LocalUser).filter(LocalUser.username == acc["username"]).first()
                if user is None:
                    user = LocalUser(username=acc["username"])
                    db.add(user)
                for f in _USER_FIELDS:
                    setattr(user, f, acc[f])
                db.flush()
                cred = db.get(UserCredential, user.id) or UserCredential(user_id=user.id)
                cred.password_hash = acc["password_hash"]
                cred.must_change_password = acc["must_change_password"]
                cred.all_dossiers = acc["all_dossiers"]
                cred.can_validate = acc["can_validate"]
                cred.shared_views = acc["shared_views"]
                db.add(cred)
                for key, model in (("devices", WebDevice), ("invitations", WebInvitation), ("recovery", WebRecoveryCode)):
                    db.add_all(model(user_id=user.id, **row) for row in acc.get(key, ()))
        db.commit()
    prepare_first_start()
