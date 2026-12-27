"""Serveur installé au cabinet : envoie au portail web la liste des personnes qui ont un accès, et rien d'autre.

Le cabinet garde ses données chez lui. S'il est rattaché au portail du propriétaire du logiciel, ce dernier voit le nom, le rôle
et la dernière venue de chaque personne. C'est le cabinet qui appelle le portail : aucun port n'est à ouvrir pour cela.
"""
import json
import logging
import os
import threading
import time
from urllib.parse import urlsplit

import httpx

from ..auth.context import is_hosted, is_invitation_mode
from ..auth.devices import people
from ..database import DATA_DIR, SessionLocal
from ..secret_store import decrypt_secret, encrypt_secret

logger = logging.getLogger("zlcompta.portail")

SETTINGS = DATA_DIR / ".portail.json"
_EVERY_SECONDS = 15 * 60
_thread: threading.Thread | None = None


class ReportError(Exception):
    """Message destiné à l'utilisateur."""


def attach(url: str, key: str) -> None:
    """Vérifie la clé auprès du portail avant de l'enregistrer, chiffrée."""
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise ReportError("L'adresse du portail doit commencer par https://")
    _send(url, key.strip())
    fd = os.open(SETTINGS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"url": url, "key": encrypt_secret(key.strip())}, f)


def detach() -> None:
    SETTINGS.unlink(missing_ok=True)


def _send(url: str, key: str) -> None:
    with SessionLocal() as db:
        users = people(db)
    try:
        answer = httpx.post(f"{url}/portail/api/rattachement", json={"users": users}, headers={"Authorization": f"Bearer {key}"}, timeout=20)
    except httpx.HTTPError as exc:
        raise ReportError(f"Portail injoignable : {url}") from exc
    if answer.status_code != 200:
        raise ReportError("Le portail refuse cette clé : demandez-en une nouvelle au propriétaire du logiciel.")


def send_once() -> bool:
    if not SETTINGS.is_file():
        return False
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    _send(settings["url"], decrypt_secret(settings["key"]))
    return True


def start_reports() -> None:
    global _thread
    if _thread is not None or is_hosted() or not is_invitation_mode():
        return

    def loop() -> None:
        while True:
            try:
                send_once()
            except ReportError as exc:
                logger.warning("%s", exc)
            except Exception:
                logger.exception("Envoi de la liste des personnes au portail")
            time.sleep(_EVERY_SECONDS)

    _thread = threading.Thread(target=loop, name="zlcompta-portail", daemon=True)
    _thread.start()
