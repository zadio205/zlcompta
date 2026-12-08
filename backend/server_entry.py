"""
Point d'entrée serveur autonome de production pour ZLCompta Desktop (macOS .app).
Lancé en sous-processus par l'enveloppe native Swift (WKWebView) sur 127.0.0.1:<port>.
"""
from __future__ import annotations

import logging
import multiprocessing
import os
import signal
import sys
from pathlib import Path

# Assurer que le répertoire backend est dans sys.path (utile en mode dev et PyInstaller)
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import uvicorn


def _configure_logging() -> None:
    log_dir_env = os.environ.get("ZLCOMPTA_DATA_DIR", "").strip()
    if log_dir_env:
        log_dir = Path(log_dir_env).expanduser().resolve() / "logs"
    else:
        log_dir = _THIS_DIR / "data" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "zlcompta-backend.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )


def main() -> None:
    multiprocessing.freeze_support()
    os.environ.setdefault("ZLCOMPTA_ENV", "production")
    os.environ.setdefault("ZLCOMPTA_SEED_DEMO", "0")
    _configure_logging()

    host = os.environ.get("ZLCOMPTA_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.environ.get("ZLCOMPTA_PORT", "18420"))

    # Import tardif après initialisation des variables d'environnement (DATA_DIR, STATIC_DIR...)
    from app.main import app as fastapi_app

    def _handle_signal(_signum, _frame):
        sys.exit(0)

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    uvicorn.run(
        fastapi_app,
        host=host,
        port=port,
        log_level="info",
        access_log=False,
        workers=1,
    )


if __name__ == "__main__":
    main()
