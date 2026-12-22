"""
Rafraîchissement automatique de la veille en arrière-plan.

- Désactivé si `ZLCOMPTA_VEILLE_AUTO=0`, et toujours sous pytest.
- Intervalle `ZLCOMPTA_VEILLE_INTERVALLE_HEURES` (12 h par défaut) ; premier passage 90 s après
  le démarrage, et seulement si la dernière collecte est plus ancienne que l'intervalle.
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func

logger = logging.getLogger("zlcompta.veille")

_thread: Optional[threading.Thread] = None
_stop = threading.Event()


def auto_enabled() -> bool:
    if "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("ZLCOMPTA_TESTING"):
        return False
    return os.environ.get("ZLCOMPTA_VEILLE_AUTO", "1").strip().lower() not in ("0", "false", "no", "off")


def interval_hours() -> float:
    try:
        return max(1.0, float(os.environ.get("ZLCOMPTA_VEILLE_INTERVALLE_HEURES", "12")))
    except ValueError:
        return 12.0


def _last_run(db) -> Optional[datetime]:
    from .models import VeilleSourceState

    return db.query(func.max(VeilleSourceState.last_run_at)).scalar()


def _loop(first_delay: float):
    from ...database import SessionLocal
    from .models import utcnow
    from .fetcher import refresh_veille

    if _stop.wait(first_delay):
        return
    while not _stop.is_set():
        db = SessionLocal()
        try:
            last = _last_run(db)
            if last is None or utcnow() - last >= timedelta(hours=interval_hours()):
                rep = refresh_veille(db)
                logger.info("Veille : %s nouvel(s) article(s)", rep["new_total"])
        except Exception as exc:
            logger.warning("Veille : collecte automatique échouée (%s)", exc)
        finally:
            db.close()
        if _stop.wait(min(interval_hours() * 3600, 3600)):
            return


def start_scheduler(first_delay: float = 90.0) -> bool:
    global _thread
    if not auto_enabled() or (_thread and _thread.is_alive()):
        return False
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(first_delay,), name="zlcompta-veille", daemon=True)
    _thread.start()
    return True


def stop_scheduler():
    _stop.set()
