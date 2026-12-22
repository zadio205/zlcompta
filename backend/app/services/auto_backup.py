"""Sauvegarde automatique quotidienne, tant que l'application est ouverte."""
import logging
import os
import threading
import time

from ..database import BACKUPS_DIR, SessionLocal
from ..models import Company

logger = logging.getLogger("zlcompta.sauvegarde")

AUTO_BACKUP_PREFIX = "zlcompta-auto"
AUTO_BACKUP_EVERY_SECONDS = 24 * 3600
_CHECK_EVERY_SECONDS = 900

_thread: threading.Thread | None = None


def backup_if_due() -> str | None:
    """Crée la sauvegarde du jour si la dernière a plus de 24 heures. Rien à faire sur une base vide."""
    from ..routers.system import _rotate_backups, create_local_snapshot

    latest = max((p.stat().st_mtime for p in BACKUPS_DIR.glob(f"{AUTO_BACKUP_PREFIX}-*.zip")), default=0)
    if time.time() - latest < AUTO_BACKUP_EVERY_SECONDS:
        return None
    with SessionLocal() as db:
        if db.query(Company.id).first() is None:
            return None
    info = create_local_snapshot(prefix=AUTO_BACKUP_PREFIX)
    _rotate_backups()
    logger.info("Sauvegarde automatique : %s", info["filename"])
    return info["filename"]


def start_auto_backup() -> None:
    global _thread
    if _thread is not None or os.environ.get("ZLCOMPTA_AUTO_BACKUP", "1").strip().lower() in ("0", "false", "no", "off"):
        return

    def loop() -> None:
        while True:
            try:
                backup_if_due()
            except Exception:
                logger.exception("Échec de la sauvegarde automatique")
            time.sleep(_CHECK_EVERY_SECONDS)

    _thread = threading.Thread(target=loop, name="zlcompta-auto-backup", daemon=True)
    _thread.start()
