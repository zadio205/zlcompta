"""Alertes d'entretien affichées en haut de l'écran : sauvegarde en échec, disque presque plein, nouvelle version du serveur."""
import logging
import os
import shutil
import threading
import time

import httpx

from .. import database as _db_mod
from ..auth.context import is_hosted
from . import auto_backup, backup_vault

logger = logging.getLogger("zlcompta.entretien")

_LATEST = "https://github.com/zadio205/zlcompta/releases/latest"
_MB = 1024 * 1024
_MIN_FREE = 1024 * _MB
_EVERY_SECONDS = 24 * 3600

_thread: threading.Thread | None = None
_newer: str | None = None


def _needed_space() -> int:
    """Place pour deux sauvegardes de la taille de la dernière, et au moins 1 Go."""
    latest = auto_backup.latest()
    return max(_MIN_FREE, 2 * latest.stat().st_size if latest else 0)


def current() -> list[dict]:
    alerts = []
    if auto_backup.last_failure:
        alerts.append({"code": "sauvegarde", "text": f"La sauvegarde automatique a échoué : {auto_backup.last_failure}."})
    # Sur le portail, le disque et la version sont l'affaire de celui qui héberge
    if is_hosted():
        return alerts
    copy = backup_vault.status()
    if copy["enabled"] and copy["last_error"]:
        alerts.append({"code": "copie-externe", "text": f"La copie de la sauvegarde hors de ce poste a échoué. {copy['last_error']}"})
    free = shutil.disk_usage(_db_mod.DATA_DIR).free
    if free < _needed_space():
        alerts.append({"code": "disque", "text": f"Le disque est presque plein ({free // _MB} Mo libres) : les prochaines sauvegardes risquent d'échouer."})
    if _newer:
        alerts.append({"code": "version", "text": f"ZLCompta {_newer} est disponible pour ce serveur.", "url": _LATEST})
    return alerts


def _numbers(version: str) -> list[int]:
    return [int(part) for part in version.lstrip("v").split("-")[0].split(".") if part.isdigit()]


def check_release() -> str | None:
    """Version publiée plus récente que celle-ci. La demande ne transmet rien sur le cabinet."""
    from ..routers.system import APP_VERSION

    answer = httpx.head(_LATEST, follow_redirects=False, timeout=20)
    tag = answer.headers.get("location", "").rpartition("/releases/tag/")[2]
    return tag.lstrip("v") if _numbers(tag) > _numbers(APP_VERSION) else None


def start_release_check() -> None:
    """Serveur installé au cabinet : les applications Mac et Windows cherchent elles-mêmes, le portail a son propre script."""
    global _thread
    if _thread is not None or is_hosted() or os.environ.get("ZLCOMPTA_DISABLE_UPDATES", "").strip() == "1":
        return

    def loop() -> None:
        global _newer
        while True:
            try:
                _newer = check_release()
            except httpx.HTTPError as exc:
                logger.info("Recherche d'une nouvelle version impossible : %s", type(exc).__name__)
            time.sleep(_EVERY_SECONDS)

    _thread = threading.Thread(target=loop, name="zlcompta-version", daemon=True)
    _thread.start()
