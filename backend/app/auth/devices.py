"""Accès sans page de connexion : lien d'invitation, code personnel, activation par e-mail, puis appareil reconnu.

1. L'expert-comptable invite une personne : un lien est créé, valable quelques jours et une seule fois.
2. Elle ouvre ce lien, choisit un code personnel à 6 chiffres, puis saisit le code d'activation reçu par e-mail. Un lien
   transféré ne suffit donc pas. Si le site n'envoie pas d'e-mails, le code d'activation est remis par la personne qui invite.
3. Le navigateur (« appareil ») est alors reconnu : un jeton secret y est gardé dans un cookie illisible par la page.
4. Après une période sans activité, seul le code personnel est demandé, ou l'empreinte si l'appareil le permet.

Effacer un appareil ou désactiver la personne coupe l'accès aussitôt.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import unicodedata
from datetime import timedelta
from typing import Optional
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from .. import access_code
from ..models import LocalUser, UserCredential, WebDevice, WebInvitation, WebRecoveryCode, WebSession
from .context import ROLE_EC, is_business_space
from ..services import mailer
from .service import WEB_ROLES, hash_password, open_session, utcnow, verify_password

INVITATION_LIFETIME = timedelta(days=7)
DEVICE_IDLE = timedelta(days=90)
DEVICE_COOKIE_AGE = 400 * 24 * 3600  # maximum accepté par les navigateurs
_CHALLENGE_SECONDS = 300
CODE_LIFETIME = timedelta(minutes=15)
MAX_CODES = 5  # e-mails envoyés pour un même lien
MAX_TRIES = 5  # essais d'un code d'activation, ou du code personnel
_INVALID = "Ce lien n'est plus valable : il a déjà servi, a expiré ou a été remplacé. Demandez-en un nouveau à la personne qui vous a invité."


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def space_slug() -> str:
    """Identifiant de l'espace du cabinet sur le portail web, vide sur un serveur propre au cabinet."""
    return os.environ.get("ZLCOMPTA_SPACE", "").strip()


def _with_space(secret: str) -> str:
    """Le portail doit savoir à quel cabinet appartient un lien ou un code."""
    return f"{space_slug()}.{secret}" if space_slug() else secret


def _secret_part(value: str) -> str:
    return value.strip().rsplit(".", 1)[-1]


# --- Comptes ---------------------------------------------------------------------
def free_username(db: Session, full_name: str) -> str:
    """Identifiant interne : la personne ne le saisit jamais."""
    plain = unicodedata.normalize("NFKD", full_name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", ".", plain).strip(".")[:40] or "membre"
    while True:
        name = f"{base}.{secrets.token_hex(2)}"
        if not db.query(LocalUser.id).filter(LocalUser.username == name).first():
            return name


def add_person(db: Session, *, full_name: str, email: str, role: str) -> LocalUser:
    """Compte sans mot de passe utilisable : seul un lien d'invitation y donne accès. À valider par l'appelant."""
    full_name = full_name.strip()
    if not full_name:
        raise HTTPException(status_code=400, detail="Le nom complet est obligatoire.")
    if role not in WEB_ROLES:
        raise HTTPException(status_code=400, detail="Rôle invalide : expert-comptable, collaborateur ou client.")
    user = LocalUser(
        username=free_username(db, full_name), full_name=full_name[:120], role=role, email=email.strip()[:150], avatar_url="", is_active=True
    )
    db.add(user)
    db.flush()
    db.add(UserCredential(user_id=user.id, password_hash=""))
    db.flush()
    return user


# --- Invitations -------------------------------------------------------------------
def _new_code() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def invite(db: Session, user: LocalUser, invited_by: str, by_hand: bool = False) -> dict:
    """Nouveau lien pour cette personne. Les liens précédents, non utilisés, ne marchent plus. À valider par l'appelant,
    qui appelle ensuite `send_link`."""
    by_mail = mailer.is_configured() and not by_hand
    if by_mail and not mailer.is_address(user.email or ""):
        raise HTTPException(status_code=400, detail="Indiquez l'adresse e-mail de la personne : elle y recevra son code d'activation.")
    now = utcnow()
    if db.get(UserCredential, user.id) is None:
        db.add(UserCredential(user_id=user.id, password_hash=""))
    cancel_invitations(db, user.id)
    secret, code = secrets.token_urlsafe(32), None if by_mail else _new_code()
    row = WebInvitation(
        token_hash=_hash(secret), user_id=user.id, invited_by=invited_by[:120], created_at=now, expires_at=now + INVITATION_LIFETIME,
        code_hash=_code_hash(secret, code) if code else "",
    )
    db.add(row)
    db.flush()
    return {
        "token": _with_space(secret), "full_name": user.full_name, "email": user.email,
        "expires_at": f"{row.expires_at.isoformat()}Z", "activation_code": code, "sent": False,
    }


def _code_hash(token: str, code: str) -> str:
    """Lié au secret du lien, qui n'est pas dans la base : un code à 6 chiffres seul se retrouverait en un instant."""
    return _hash(f"{_secret_part(token)}|{code}")


def add_app_code(link: dict, request: Request) -> dict:
    """Même invitation, à coller dans l'application installée. Demande une adresse en HTTPS."""
    site = os.environ.get("ZLCOMPTA_SITE", "").strip().rstrip("/") or f"{request.url.scheme}://{request.headers.get('host', '')}"
    try:
        code = access_code.encode(access_code.clean_site(site), link["token"], os.environ.get("ZLCOMPTA_TLS_PIN", ""))
    except access_code.InvalidCode:
        code = ""
    return {**link, "app_code": code}


def send_link(link: dict, invited_by: str) -> dict:
    """Envoie le lien par e-mail si le site sait le faire. Sinon, ou en cas d'échec, il reste affiché à l'écran."""
    site = os.environ.get("ZLCOMPTA_SITE", "").strip().rstrip("/")
    if link["activation_code"] or not site or not mailer.is_configured():
        return link
    until = link["expires_at"][:10].split("-")
    try:
        mailer.send(
            link["email"],
            "Votre accès à ZLCompta",
            f"Bonjour {link['full_name']},\n\n{invited_by} vous donne accès à ZLCompta.\n\n"
            f"Votre lien personnel :\n{site}/#invitation={link['token']}\n\n"
            f"Il ne sert qu'une fois et reste valable jusqu'au {until[2]}/{until[1]}/{until[0]}. Ouvrez-le sur l'appareil que vous utiliserez. "
            "Vous choisirez un code personnel, puis un second e-mail vous donnera un code d'activation.\n\n"
            + (f"Vous préférez l'application ZLCompta pour Mac ou Windows ? Installez-la, choisissez « J'ai un code d'accès » et collez ce code :\n{link['app_code']}\n\n" if link.get("app_code") else "")
            + "Si vous n'attendiez pas ce message, ignorez-le.\n",
        )
        return {**link, "sent": True}
    except HTTPException:
        return link


def send_code(db: Session, token: str) -> dict:
    """Envoie un code d'activation. Le précédent ne marche plus."""
    invitation, user = _pending(db, token)
    if invitation.code_hash and invitation.code_expires_at is None:
        return {"by_mail": False, "invited_by": invitation.invited_by}
    code = _new_code()
    allowed = db.execute(
        update(WebInvitation)
        .where(WebInvitation.id == invitation.id, WebInvitation.codes_sent < MAX_CODES)
        .values(codes_sent=WebInvitation.codes_sent + 1, code_hash=_code_hash(token, code), code_expires_at=utcnow() + CODE_LIFETIME, code_tries=0)
    ).rowcount
    db.commit()
    if not allowed:
        raise HTTPException(status_code=429, detail="Trop de codes demandés pour ce lien. Demandez un nouveau lien à la personne qui vous a invité.")
    mailer.send(
        user.email,
        f"{code} : votre code d'activation ZLCompta",
        f"Bonjour {user.full_name},\n\nVotre code d'activation : {code}\n\nIl est valable 15 minutes. Ne le donnez à personne : "
        "personne ne vous le demandera, ni ZLCompta ni la personne qui vous a invité.\n\nSi vous n'avez pas ouvert de lien ZLCompta, prévenez-la.\n",
    )
    return {"by_mail": True, "email": mailer.masked(user.email), "invited_by": invitation.invited_by}


def cancel_invitations(db: Session, user_id: int) -> None:
    db.query(WebInvitation).filter(WebInvitation.user_id == user_id, WebInvitation.used_at.is_(None)).delete(synchronize_session=False)


def _pending(db: Session, token: str) -> tuple[WebInvitation, LocalUser]:
    row = (
        db.query(WebInvitation, LocalUser)
        .join(LocalUser, LocalUser.id == WebInvitation.user_id)
        .filter(WebInvitation.token_hash == _hash(_secret_part(token)))
        .first()
    )
    if row is None or row[0].used_at is not None or row[0].expires_at < utcnow() or not row[1].is_active or row[1].role not in WEB_ROLES:
        raise HTTPException(status_code=403, detail=_INVALID)
    return row


def preview(db: Session, token: str) -> dict:
    """Affiché avant l'activation. Ne consomme pas le lien : les messageries ouvrent parfois les liens toutes seules."""
    invitation, user = _pending(db, token)
    return {"full_name": user.full_name, "role": user.role, "invited_by": invitation.invited_by, "usage": "ENTREPRISE" if is_business_space() else "CABINET"}


def accept(db: Session, token: str, code: str) -> LocalUser:
    invitation, user = _pending(db, token)
    # L'essai est compté avant d'être vérifié : des demandes simultanées n'en donnent pas davantage
    counted = db.execute(
        update(WebInvitation).where(WebInvitation.id == invitation.id, WebInvitation.code_tries < MAX_TRIES).values(code_tries=WebInvitation.code_tries + 1)
    ).rowcount
    db.commit()
    db.refresh(invitation)
    by_hand = invitation.code_expires_at is None
    if not counted:
        detail = "Trop d'essais. Demandez un nouveau lien." if by_hand else "Trop d'essais. Demandez un nouveau code."
        raise HTTPException(status_code=403, detail=detail)
    if not invitation.code_hash or not hmac.compare_digest(invitation.code_hash, _code_hash(token, _digits(code))):
        raise HTTPException(status_code=403, detail="Code d'activation incorrect.")
    if not by_hand and invitation.code_expires_at < utcnow():
        raise HTTPException(status_code=403, detail="Ce code a expiré. Demandez un nouveau code.")
    # Une seule demande peut l'emporter, même si deux arrivent en même temps
    won = db.execute(
        update(WebInvitation).where(WebInvitation.id == invitation.id, WebInvitation.used_at.is_(None)).values(used_at=utcnow())
    ).rowcount
    if won != 1:
        db.rollback()
        raise HTTPException(status_code=403, detail=_INVALID)
    return user


# --- Code personnel ------------------------------------------------------------------
def _digits(value: str) -> str:
    return re.sub(r"\s", "", value)


def check_pin_choice(pin: str) -> str:
    pin = _digits(pin)
    if not re.fullmatch(r"[0-9]{6}", pin):
        raise HTTPException(status_code=400, detail="Le code personnel contient 6 chiffres.")
    steps = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:])}
    if len(set(pin)) < 3 or steps in ({1}, {9}):
        raise HTTPException(status_code=400, detail="Ce code est trop facile à deviner : évitez les suites et les chiffres répétés.")
    return pin


def check_pin(db: Session, device: WebDevice, pin: str) -> None:
    """Cinq erreurs de suite effacent l'appareil : le code est court, il ne doit pas pouvoir être essayé longtemps."""
    device_id = device.id
    counted = db.execute(
        update(WebDevice).where(WebDevice.id == device_id, WebDevice.pin_tries < MAX_TRIES).values(pin_tries=WebDevice.pin_tries + 1)
    ).rowcount
    db.commit()
    if counted and verify_password(_digits(pin), device.pin_hash):
        device.pin_tries = 0
        return
    db.refresh(device)
    left = MAX_TRIES - device.pin_tries
    if left <= 0:
        remove(db, device)
        db.commit()
        raise HTTPException(status_code=401, detail="Trop d'erreurs : cet appareil n'est plus reconnu. Demandez un nouveau lien à la personne qui vous a invité.")
    raise HTTPException(status_code=403, detail=f"Code personnel incorrect. Il reste {left} essai{'s' if left > 1 else ''}.")


# --- Appareils -----------------------------------------------------------------------
_BROWSERS = (("ZLComptaApp", "Application ZLCompta"), ("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("CriOS/", "Chrome"), ("FxiOS/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
_SYSTEMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("Mac OS X", "Mac"), ("Linux", "Linux"))


def device_label(user_agent: str) -> str:
    browser = next((name for key, name in _BROWSERS if key in user_agent), "Navigateur")
    system = next((name for key, name in _SYSTEMS if key in user_agent), "")
    return f"{browser} sur {system}" if system else browser


def register(db: Session, user: LocalUser, pin: str, ip: str, user_agent: str) -> tuple[str, str]:
    """Enregistre le navigateur et ouvre une session. Rend le jeton de l'appareil et celui de la session."""
    now = utcnow()
    token = secrets.token_urlsafe(32)
    device = WebDevice(
        user_id=user.id, token_hash=_hash(token), pin_hash=hash_password(pin), label=device_label(user_agent), created_at=now, last_seen_at=now
    )
    db.add(device)
    db.flush()
    return token, start_session(db, device, user, ip, user_agent)


def start_session(db: Session, device: WebDevice, user: LocalUser, ip: str, user_agent: str) -> str:
    db.query(WebSession).filter(WebSession.token_hash == device.session_hash).delete(synchronize_session=False)
    session = open_session(db, user, ip, user_agent, commit=False)
    device.session_hash = _hash(session)
    device.last_seen_at = utcnow()
    db.commit()
    return session


def find(db: Session, token: Optional[str]) -> Optional[tuple[WebDevice, LocalUser]]:
    if not token:
        return None
    row = (
        db.query(WebDevice, LocalUser)
        .join(LocalUser, LocalUser.id == WebDevice.user_id)
        .filter(WebDevice.token_hash == _hash(token))
        .first()
    )
    if row is None or not row[1].is_active or row[1].role not in WEB_ROLES or row[0].last_seen_at < utcnow() - DEVICE_IDLE:
        return None
    return row[0], row[1]


def of_session(db: Session, session_id: int) -> Optional[WebDevice]:
    session = db.get(WebSession, session_id)
    return db.query(WebDevice).filter(WebDevice.session_hash == session.token_hash).first() if session else None


def remove(db: Session, device: WebDevice) -> None:
    db.query(WebSession).filter(WebSession.token_hash == device.session_hash).delete(synchronize_session=False)
    db.delete(device)


def remove_all(db: Session, user_id: int) -> None:
    for device in db.query(WebDevice).filter(WebDevice.user_id == user_id):
        remove(db, device)


def has_active_accountant(db: Session) -> bool:
    return (
        db.query(WebDevice.id)
        .join(LocalUser, LocalUser.id == WebDevice.user_id)
        .filter(LocalUser.role == ROLE_EC, LocalUser.is_active.is_(True))
        .first()
        is not None
    )


def people(db: Session) -> list[dict]:
    """Ce que voit le propriétaire du logiciel : qui utilise l'application. Aucun dossier, aucun montant, aucun e-mail."""
    seen = dict(db.query(WebDevice.user_id, func.max(WebDevice.last_seen_at)).group_by(WebDevice.user_id).all())
    invited = {r[0] for r in db.query(WebInvitation.user_id).filter(WebInvitation.used_at.is_(None))}
    return [
        {
            "full_name": u.full_name,
            "role": u.role,
            "is_active": bool(u.is_active),
            "last_seen_at": f"{seen[u.id].isoformat()}Z" if u.id in seen else None,
        }
        for u in db.query(LocalUser).order_by(LocalUser.id)
        if u.id in seen or u.id in invited
    ]


# --- Code de secours --------------------------------------------------------------------
def new_recovery_code(db: Session, user_id: int) -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    secret = "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(5))
    row = db.get(WebRecoveryCode, user_id) or WebRecoveryCode(user_id=user_id)
    row.code_hash, row.created_at = _hash(secret), utcnow()
    db.add(row)
    return _with_space(secret)


def use_recovery_code(db: Session, code: str) -> LocalUser:
    """Le code ne sert qu'une fois : l'appelant en remet un nouveau."""
    digest = _hash(_secret_part(code).lower())
    row = db.query(WebRecoveryCode).filter(WebRecoveryCode.code_hash == digest).first()
    user = db.get(LocalUser, row.user_id) if row else None
    if user is None or not user.is_active or user.role != ROLE_EC:
        raise HTTPException(status_code=403, detail="Code de secours incorrect ou déjà utilisé.")
    if db.query(WebRecoveryCode).filter(WebRecoveryCode.code_hash == digest).delete(synchronize_session=False) != 1:
        raise HTTPException(status_code=403, detail="Code de secours incorrect ou déjà utilisé.")
    db.flush()
    db.expire_all()
    return user


# --- Clé d'accès (WebAuthn) ------------------------------------------------------------------
# Le serveur tourne dans un seul processus : les défis en attente restent en mémoire.
_challenges: dict[tuple[str, int], tuple[bytes, float]] = {}
_challenges_lock = threading.Lock()


def _remember(kind: str, device_id: int, challenge: bytes) -> None:
    with _challenges_lock:
        now = time.monotonic()
        for key in [k for k, (_, until) in _challenges.items() if until < now]:
            del _challenges[key]
        _challenges[(kind, device_id)] = (challenge, now + _CHALLENGE_SECONDS)


def _take(kind: str, device_id: int) -> bytes:
    with _challenges_lock:
        challenge, until = _challenges.pop((kind, device_id), (b"", 0.0))
    if not challenge or until < time.monotonic():
        raise HTTPException(status_code=400, detail="La demande a expiré : recommencez.")
    return challenge


def _site(request: Request) -> tuple[str, str]:
    """Nom du site et origine attendus par la clé d'accès, tirés de l'adresse demandée."""
    host = request.headers.get("host", "")
    return urlsplit(f"//{host}").hostname or "", f"{request.url.scheme}://{host}"


def passkey_registration(device: WebDevice, user: LocalUser, request: Request) -> dict:
    import webauthn
    from webauthn.helpers.structs import AuthenticatorAttachment, AuthenticatorSelectionCriteria, ResidentKeyRequirement, UserVerificationRequirement

    options = webauthn.generate_registration_options(
        rp_id=_site(request)[0],
        rp_name="ZLCompta",
        user_id=f"{space_slug()}:{user.id}:{device.id}".encode(),
        user_name=user.full_name,
        user_display_name=user.full_name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            resident_key=ResidentKeyRequirement.DISCOURAGED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    _remember("creation", device.id, options.challenge)
    return json.loads(webauthn.options_to_json(options))


def save_passkey(device: WebDevice, credential: dict, request: Request) -> None:
    import webauthn
    from webauthn.helpers.exceptions import WebAuthnException

    rp_id, origin = _site(request)
    challenge = _take("creation", device.id)
    try:
        done = webauthn.verify_registration_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origin, require_user_verification=True
        )
    except (WebAuthnException, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="La protection de l'appareil n'a pas pu être enregistrée.") from exc
    device.credential_id = base64.urlsafe_b64encode(done.credential_id).decode()
    device.public_key = base64.b64encode(done.credential_public_key).decode()
    device.sign_count = done.sign_count


def passkey_request(device: WebDevice, request: Request) -> dict:
    import webauthn
    from webauthn.helpers.structs import AuthenticatorTransport, PublicKeyCredentialDescriptor, UserVerificationRequirement

    options = webauthn.generate_authentication_options(
        rp_id=_site(request)[0],
        allow_credentials=[PublicKeyCredentialDescriptor(id=base64.urlsafe_b64decode(device.credential_id), transports=[AuthenticatorTransport.INTERNAL])],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    _remember("ouverture", device.id, options.challenge)
    return json.loads(webauthn.options_to_json(options))


def check_passkey(device: WebDevice, credential: dict, request: Request) -> None:
    import webauthn
    from webauthn.helpers.exceptions import WebAuthnException

    rp_id, origin = _site(request)
    challenge = _take("ouverture", device.id)
    try:
        done = webauthn.verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            credential_public_key=base64.b64decode(device.public_key),
            credential_current_sign_count=device.sign_count,
            require_user_verification=True,
        )
    except (WebAuthnException, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=403, detail="Cet appareil n'a pas été reconnu : recommencez.") from exc
    device.sign_count = done.new_sign_count
    device.pin_tries = 0
