"""Journaux techniques : taille bornée, les plus anciens sont effacés."""
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_MAX_BYTES = 5 * 1024 * 1024
_KEEP = 5


def configure_logging(directory: Path, name: str, console: bool = True) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            *([logging.StreamHandler(sys.stdout)] if console else []),
            RotatingFileHandler(directory / name, maxBytes=_MAX_BYTES, backupCount=_KEEP, encoding="utf-8", delay=True),
        ],
    )
    # httpx écrit l'adresse complète de chaque appel, paramètres compris
    logging.getLogger("httpx").setLevel(logging.WARNING)
