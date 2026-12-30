"""Envoi des e-mails de ZLCompta par la messagerie du site (SMTP), réglée dans l'environnement du serveur.

ZLCOMPTA_SMTP_HOST, ZLCOMPTA_SMTP_PORT (465 par défaut, 587 pour STARTTLS), ZLCOMPTA_SMTP_USER, ZLCOMPTA_SMTP_PASSWORD,
ZLCOMPTA_MAIL_FROM. La connexion est toujours chiffrée, sauf vers la machine elle-même.
"""
import logging
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from fastapi import HTTPException

logger = logging.getLogger("zlcompta.courrier")

_ADDRESS = re.compile(r"[^\s@<>,;:\"()\[\]\\]+@[^\s@<>,;:\"()\[\]\\]+\.[^\s@<>,;:\"()\[\]\\]+")
_LOCAL = ("127.0.0.1", "localhost", "::1")


def _setting(name: str, default: str = "") -> str:
    return os.environ.get(f"ZLCOMPTA_{name}", "").strip() or default


def smtp_server() -> tuple[str, int]:
    return _setting("SMTP_HOST"), int(_setting("SMTP_PORT", "465"))


def is_configured() -> bool:
    return bool(_setting("SMTP_HOST") and (_setting("MAIL_FROM") or _setting("SMTP_USER")))


def is_address(value: str) -> bool:
    return len(value) <= 150 and _ADDRESS.fullmatch(value) is not None


def masked(address: str) -> str:
    """« p•••@exemple.fr » : assez pour reconnaître sa boîte, pas pour l'apprendre."""
    name, _, domain = address.partition("@")
    return f"{name[:1]}•••@{domain}"


def send(to: str, subject: str, body: str) -> None:
    if not is_address(to):
        raise HTTPException(status_code=400, detail="Adresse e-mail invalide.")
    sender = _setting("MAIL_FROM") or _setting("SMTP_USER")
    domain = sender.rpartition("@")[2] or "localhost"
    message = EmailMessage()
    message["From"] = formataddr(("ZLCompta", sender))
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(body)
    host, port = smtp_server()
    # Le nom annoncé est donné ici : sans lui, smtplib cherche celui de la machine, parfois pendant plus de 30 secondes
    named = {"local_hostname": domain, "timeout": 15}
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, **named, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(host, port, **named)
        with server:
            if port != 465 and host not in _LOCAL:
                server.starttls(context=ssl.create_default_context())
            if _setting("SMTP_USER"):
                server.login(_setting("SMTP_USER"), os.environ.get("ZLCOMPTA_SMTP_PASSWORD", ""))
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        # Ni l'adresse ni le contenu dans le journal : le message porte un lien ou un code d'accès
        logger.error("E-mail non envoyé : %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="L'e-mail n'a pas pu être envoyé. Réessayez dans quelques minutes.") from exc
