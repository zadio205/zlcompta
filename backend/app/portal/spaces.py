"""Un processus ZLCompta par cabinet ou par entreprise, joint par une socket Unix que seul le portail peut ouvrir."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from typing import Callable

import httpx

from . import confinement
from .registry import DEMO, FOR_CABINET

logger = logging.getLogger("zlcompta.portail")

BACKEND = Path(__file__).resolve().parents[2]
# Dans l'application installée, le programme est lui-même le moteur : il n'y a pas de server_entry.py à lui donner
ENGINE = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "server_entry.py"]
START_SECONDS = 90
# Lu par deploy/web/mise-a-jour.sh : un identifiant d'espace par ligne, vide si tous répondent
FAILED_SPACES = Path("/tmp/zlcompta-espaces-en-panne")
# Une analyse par l'IA ou une grosse importation peut durer plusieurs minutes
_TIMEOUT = httpx.Timeout(connect=10, read=900, write=900, pool=30)


class SpaceUnavailable(Exception):
    pass


class Space:
    def __init__(self, slug: str, data_dir: Path, socket_dir: Path, usage: str):
        self.slug = slug
        self.data_dir = data_dir
        self.usage = usage
        self.run_dir = socket_dir / slug  # socket et fichiers temporaires de ce cabinet, invisibles des autres
        self.socket = self.run_dir / "s"
        self.secret = secrets.token_urlsafe(32)
        self.lock = asyncio.Lock()
        self.proc: subprocess.Popen | None = None
        self.client = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(uds=str(self.socket), limits=httpx.Limits(max_connections=100, max_keepalive_connections=20)),
            base_url="http://cabinet", timeout=_TIMEOUT, trust_env=False,
            # Ce client sert tous les navigateurs : il ne doit retenir le cookie d'aucun d'eux
            cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
        )
        self.ready = False

    def environment(self) -> dict:
        env = space_environment(self.slug, self.data_dir, self.usage)
        env["ZLCOMPTA_PORTAL_SECRET"] = self.secret
        env["TMPDIR"] = str(self.run_dir / "tmp")
        return env

    @property
    def running(self) -> bool:
        return self.ready and self.proc is not None and self.proc.poll() is None

    async def ensure(self) -> None:
        if self.running:
            return
        async with self.lock:
            if self.running:
                return
            await self._stop()
            self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.rmtree(self.run_dir, ignore_errors=True)
            (self.run_dir / "tmp").mkdir(parents=True, mode=0o700)
            (self.data_dir / "logs").mkdir(exist_ok=True)
            with open(self.data_dir / "logs" / "demarrage.log", "wb") as log:
                self.proc = subprocess.Popen(
                    [*ENGINE, "server", "--invitation", "--uds", str(self.socket)],
                    cwd=BACKEND, env=self.environment(), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                )
            deadline = time.monotonic() + START_SECONDS
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    break
                try:
                    if self.socket.exists() and (await self.client.get("/api/health", timeout=5)).status_code == 200:
                        self.ready = True
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
            await self._stop()
            logger.error("L'espace %s n'a pas démarré : voir logs/demarrage.log dans son dossier", self.slug)
            raise SpaceUnavailable

    async def _stop(self) -> None:
        self.ready = False
        proc, self.proc = self.proc, None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        for _ in range(150):
            if proc.poll() is not None:
                return
            await asyncio.sleep(0.1)
        proc.kill()
        proc.wait()

    async def stop(self) -> None:
        async with self.lock:
            await self._stop()

    async def ask(self, method: str, path: str, **kwargs) -> httpx.Response:
        """Appel interne du portail, hors de toute session."""
        await self.ensure()
        return await self.client.request(method, f"/api/interne{path}", headers={"X-ZL-Portail": self.secret}, timeout=30, **kwargs)


def space_environment(slug: str, data_dir: Path, usage: str = FOR_CABINET) -> dict:
    """Le processus d'un cabinet ne reçoit ni les réglages des autres, ni ceux du portail."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ZLCOMPTA_") or k in (
        "ZLCOMPTA_BUNDLED_DATA_DIR", "ZLCOMPTA_STATIC_DIR", "ZLCOMPTA_SERVE_STATIC", "ZLCOMPTA_MAX_UPLOAD_MB", "ZLCOMPTA_SITE", "ZLCOMPTA_SMTP_HOST",
        "ZLCOMPTA_SMTP_PORT", "ZLCOMPTA_SMTP_USER", "ZLCOMPTA_SMTP_PASSWORD", "ZLCOMPTA_MAIL_FROM",
    )}
    env.update(ZLCOMPTA_DATA_DIR=str(data_dir), ZLCOMPTA_SPACE=slug, ZLCOMPTA_USAGE=usage, ZLCOMPTA_ACCESS="invitation", ZLCOMPTA_SEED_DEMO="0")
    if slug == DEMO:
        env.update(ZLCOMPTA_DEMO_SPACE="1", ZLCOMPTA_SEED_DEMO="1")
    return env


class Spaces:
    def __init__(self, root: Path, usage_of: Callable[[str], str]):
        self.root = root
        self._usage_of = usage_of
        # Chemin court : une socket Unix est limitée à une centaine de caractères
        self.socket_dir = Path(tempfile.mkdtemp(prefix="zlc-"))
        self._spaces: dict[str, Space] = {}
        if not confinement.version():
            logger.warning("Ce noyau n'offre pas Landlock : les cabinets restent séparés par le portail, mais pas entre eux au niveau des fichiers")
        with contextlib.suppress(OSError):
            FAILED_SPACES.unlink()  # liste d'un lancement précédent

    def get(self, slug: str) -> Space:
        if slug not in self._spaces:
            self._spaces[slug] = Space(slug, self.root / slug, self.socket_dir, self._usage_of(slug))
        return self._spaces[slug]

    async def keep_running(self, wanted, note_failed: Callable[[list[str]], None] = lambda _slugs: None) -> None:
        """Garde chaque cabinet ouvert, pour ses sauvegardes quotidiennes, et relance celui qui s'arrête."""
        while True:
            failed = []
            for slug in wanted():
                try:
                    await self.get(slug).ensure()  # l'un après l'autre : un démarrage occupe un cœur pendant quelques secondes
                except SpaceUnavailable:
                    failed.append(slug)
                except Exception:
                    failed.append(slug)
                    logger.exception("Démarrage de l'espace %s", slug)
            _note_failed(failed)
            note_failed(failed)
            await asyncio.sleep(15)

    async def close(self) -> None:
        await asyncio.gather(*(s.stop() for s in self._spaces.values()))
        for space in self._spaces.values():
            await space.client.aclose()
        shutil.rmtree(self.socket_dir, ignore_errors=True)


def _note_failed(slugs: list[str]) -> None:
    try:
        with tempfile.NamedTemporaryFile("w", dir=FAILED_SPACES.parent, delete=False) as f:
            f.write("".join(f"{slug}\n" for slug in slugs))
        os.replace(f.name, FAILED_SPACES)
    except OSError:
        logger.exception("Liste des espaces en panne")
