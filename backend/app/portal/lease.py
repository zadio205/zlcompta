"""Un seul portail à la fois sur un même dossier de données (ZLCOMPTA_NETWORK_DISK=1).

Sur un disque réseau, les verrous de SQLite ne valent que dans une même machine. Or un hébergeur managé peut lancer la
nouvelle version avant d'arrêter l'ancienne : deux portails écriraient dans les mêmes bases et les abîmeraient. Le portail
en service signe donc régulièrement un fichier ; un autre attend que cette signature disparaisse ou n'avance plus.
"""
from __future__ import annotations

import logging
import os
import secrets
import signal
import threading
import time
from pathlib import Path

logger = logging.getLogger("zlcompta.portail")

BEAT = 5.0
EXPIRY = 60.0  # signature immobile depuis ce délai : l'ancien portail est mort sans prévenir
STALLED = 30.0  # sans signature réussie pendant ce délai, le portail s'arrête, bien avant qu'un autre prenne la place


def on_network_disk() -> bool:
    return os.environ.get("ZLCOMPTA_NETWORK_DISK", "").strip() == "1"


class Lease:
    def __init__(self, data_dir: Path, beat: float = BEAT, expiry: float = EXPIRY, stalled: float = STALLED):
        self.path = data_dir / "portail.en-service"
        self.id = secrets.token_hex(8)
        self.beat, self.expiry, self.stalled = beat, expiry, stalled
        self._count = 0
        self._last = 0.0
        self._stop = threading.Event()

    def _read(self) -> str:
        try:
            return self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    def _sign(self) -> None:
        self._count += 1
        temporary = self.path.with_name(f"{self.path.name}.{self.id}")
        with open(temporary, "w", encoding="utf-8") as f:
            f.write(f"{self.id} {self._count}")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, self.path)
        self._last = time.monotonic()

    def acquire(self) -> None:
        """Attend son tour. La fraîcheur se juge à l'avancée du compteur : les horloges de deux machines peuvent différer."""
        while True:
            seen, since = self._read(), time.monotonic()
            if seen:
                print("Un autre portail utilise ces données : attente de son arrêt.", flush=True)
            while seen and time.monotonic() - since < self.expiry:
                time.sleep(min(self.beat, 1))
                current = self._read()
                if current != seen:
                    seen, since = current, time.monotonic()
            self._sign()
            # Deux portails peuvent voir la place libre en même temps : le dernier à signer la garde
            time.sleep(self.beat)
            if self._read().startswith(self.id):
                self._sign()
                threading.Thread(target=self._keep, daemon=True).start()
                threading.Thread(target=self._watch, daemon=True).start()
                return

    def _keep(self) -> None:
        while not self._stop.wait(self.beat):
            try:
                if not self._read().startswith(self.id):
                    self._give_up("un autre portail a pris la place")
                    return
                self._sign()
            except OSError:
                logger.exception("Signature du portail impossible")

    def _watch(self) -> None:
        # À part : l'écriture elle-même peut rester bloquée si le disque réseau ne répond plus
        while not self._stop.wait(min(self.beat, 1)):
            if time.monotonic() - self._last > self.stalled:
                self._give_up("le disque réseau ne répond plus")
                return

    def _give_up(self, why: str) -> None:
        logger.error("Arrêt du portail : %s", why)
        os.kill(os.getpid(), signal.SIGTERM)

    def release(self) -> None:
        self._stop.set()
        try:
            if self._read().startswith(self.id):
                self.path.unlink()
        except OSError:
            logger.exception("Le fichier de service n'a pas pu être retiré")
