"""Sauvegarde automatique quotidienne, tant que l'application est ouverte."""
import errno
import logging
import os
import threading
import time
from pathlib import Path

from ..database import BACKUPS_DIR, SessionLocal
from ..models import Company
from .backup_vault import VaultError, check_backup, copy_latest_if_due

logger = logging.getLogger("zlcompta.sauvegarde")

AUTO_BACKUP_PREFIX = "zlcompta-auto"
AUTO_BACKUP_EVERY_SECONDS = 24 * 3600
_CHECK_EVERY_SECONDS = 900

_thread: threading.Thread | None = None
last_failure: str | None = None


def latest() -> Path | None:
    return max(BACKUPS_DIR.glob(f"{AUTO_BACKUP_PREFIX}-*.zip"), key=lambda p: p.stat().st_mtime, default=None)


def backup_if_due() -> str | None:
    """Crée la sauvegarde du jour si la dernière a plus de 24 heures. Rien à faire sur une base vide."""
    from ..routers.system import _rotate_backups, create_local_snapshot

    newest = latest()
    if newest is not None and time.time() - newest.stat().st_mtime < AUTO_BACKUP_EVERY_SECONDS:
        return None
    with SessionLocal() as db:
        if db.query(Company.id).first() is None:
            return None
    info = create_local_snapshot(prefix=AUTO_BACKUP_PREFIX)
    try:
        check_backup(Path(info["path"]))
    except Exception:
        # Gardée sous un autre nom : elle ne compte pas comme sauvegarde du jour et la rotation garde les bonnes
        Path(info["path"]).rename(Path(info["path"]).with_suffix(".abimee"))
        raise
    _rotate_backups()
    logger.info("Sauvegarde automatique : %s", info["filename"])
    return info["filename"]


def explain(exc: Exception) -> str:
    """Cause d'un échec, en mots utiles à l'utilisateur."""
    if isinstance(exc, VaultError):
        return str(exc)
    if (isinstance(exc, OSError) and exc.errno == errno.ENOSPC) or "disk is full" in str(exc):
        return "le disque est plein"
    if isinstance(exc, PermissionError):
        return "le dossier des sauvegardes est protégé en écriture"
    return "voir le journal de l'application"


def run_once() -> None:
    global last_failure
    try:
        backup_if_due()
        last_failure = None
    except Exception as exc:
        last_failure = explain(exc)  # montré par l'écran, voir upkeep_alerts
        raise
    try:
        if copy_latest_if_due(latest()):
            logger.info("Sauvegarde copiée, chiffrée, dans le dossier externe")
    except VaultError as exc:
        logger.warning("Copie externe : %s", exc)  # affiché aussi dans l'écran Sauvegarde


def start_auto_backup() -> None:
    global _thread
    if _thread is not None or os.environ.get("ZLCOMPTA_AUTO_BACKUP", "1").strip().lower() in ("0", "false", "no", "off"):
        return

    def loop() -> None:
        while True:
            try:
                run_once()
            except Exception:
                logger.exception("Échec de la sauvegarde automatique")
            time.sleep(_CHECK_EVERY_SECONDS)

    _thread = threading.Thread(target=loop, name="zlcompta-auto-backup", daemon=True)
    _thread.start()
