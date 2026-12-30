"""Maintenance : paramètres fiscaux des postes installés, sauvegardes, alertes, écran de secours."""
import errno
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import zipfile
from collections import namedtuple
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import database as db_mod
from app.main import app
from app.millesime_updates import SHIPPED_DIR, update_from_shipped
from app.routers import system
from app.services import auto_backup, backup_vault, upkeep_alerts

from helpers import new_company

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"


@pytest.fixture
def client():
    with TestClient(app, base_url="http://127.0.0.1:18420") as c:
        yield c


# --- Paramètres fiscaux ---
def write(folder: Path, **values) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "2027.json").write_text(json.dumps({"millesime": 2027, **values}), encoding="utf-8")
    return folder


def read(folder: Path) -> dict:
    return json.loads((folder / "2027.json").read_text(encoding="utf-8"))


def test_a_new_rate_reaches_an_installed_computer(tmp_path):
    target = tmp_path / "poste"
    update_from_shipped(write(tmp_path / "v1", seuil=42500, taux=0.25), target)
    assert update_from_shipped(write(tmp_path / "v2", seuil=50000, taux=0.25, nouveau=1), target) == ["2027.json"]
    assert read(target) == {"millesime": 2027, "seuil": 50000, "taux": 0.25, "nouveau": 1}
    assert update_from_shipped(tmp_path / "v2", target) == []


def test_a_value_changed_by_the_user_is_kept(tmp_path):
    target = tmp_path / "poste"
    update_from_shipped(write(tmp_path / "v1", seuil=42500, taux=0.25), target)
    write(target, seuil=43000, taux=0.25, note="à moi")
    for version in ("v2", "v3"):
        update_from_shipped(write(tmp_path / version, seuil=50000, taux=0.2), target)
        assert read(target) == {"millesime": 2027, "seuil": 43000, "taux": 0.2, "note": "à moi"}


def test_a_computer_installed_before_the_shipped_copy_was_kept_is_updated_too(tmp_path):
    """Les versions 0.0.1 à 0.0.4 livraient 42 500 € et n'ont pas laissé de copie de référence."""
    target = write(tmp_path / "poste", is_reduced_threshold=42500.0, is_normal_rate=0.3)
    update_from_shipped(write(tmp_path / "livre", is_reduced_threshold=50000.0, is_normal_rate=0.24), target)
    assert read(target)["is_reduced_threshold"] == 50000.0
    assert read(target)["is_normal_rate"] == 0.3  # jamais livré : saisi par l'utilisateur


def test_an_unreadable_file_is_replaced(tmp_path):
    target = tmp_path / "poste"
    target.mkdir()
    (target / "2027.json").write_text("{coupé", encoding="utf-8")
    update_from_shipped(write(tmp_path / "livre", seuil=1), target)
    assert read(target)["seuil"] == 1 and not list(target.rglob("*.tmp"))
    assert (target / SHIPPED_DIR / "2027.json").is_file()


def test_the_installers_carry_what_the_update_needs():
    for spec in ("packaging/macos/zlcompta-backend.spec", "packaging/windows/zlcompta-windows.spec"):
        assert "millesimes_livres.json" in (ROOT / spec).read_text(encoding="utf-8")


# --- Sauvegardes ---
def test_a_backup_is_sent_from_the_disk_and_then_erased(client, monkeypatch, tmp_path):
    new_company(client)
    monkeypatch.setattr(system.tempfile, "tempdir", str(tmp_path))
    for url in ("/api/system/backup/download", "/api/system/backup/download?format=db", "/api/system/backup/dossiers/download?company_ids=1"):
        answer = client.get(url)
        assert answer.status_code == 200 and int(answer.headers["content-length"]) == len(answer.content)
        assert "attachment" in answer.headers["content-disposition"]
        assert list(tmp_path.iterdir()) == []
    assert client.get("/api/system/backup/dossiers/download?company_ids=9999").status_code == 404
    assert list(tmp_path.iterdir()) == []


def test_a_damaged_backup_is_refused_in_plain_words(client):
    company = new_company(client)
    raw = bytearray(client.get("/api/system/backup/download?format=db").content)
    raw[4096 * 3 : 4096 * 12] = b"\xff" * (4096 * 9)
    answer = client.post("/api/system/backup/restore", files={"file": ("s.db", bytes(raw))})
    detail = answer.json()["detail"]
    assert answer.status_code == 400 and ("bîmée" in detail or "corrompue" in detail), detail
    assert company["id"] in [c["id"] for c in client.get("/api/companies").json()]


def test_a_full_disk_is_explained(client, monkeypatch):
    for failure in (OSError(errno.ENOSPC, "No space left on device"), sqlite3.OperationalError("database or disk is full")):
        def fail(*_args, exc=failure, **_kwargs):
            raise exc
        monkeypatch.setattr(system, "_safe_sqlite_snapshot", fail)
        answer = client.post("/api/system/backup/create-local")
        assert answer.status_code == 507 and "disque est plein" in answer.json()["detail"]


def test_a_failed_automatic_backup_is_shown_until_one_succeeds(client, monkeypatch):
    new_company(client)
    monkeypatch.setattr(auto_backup, "latest", lambda: None)
    monkeypatch.setattr(auto_backup, "last_failure", None)
    codes = lambda: [a["code"] for a in client.get("/api/system/alerts").json()["alerts"]]
    assert "sauvegarde" not in codes()
    with monkeypatch.context() as m:
        def fail(*_args, **_kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")
        m.setattr(system, "create_local_snapshot", fail)
        with pytest.raises(OSError):
            auto_backup.run_once()
    shown = client.get("/api/system/alerts").json()["alerts"]
    assert "le disque est plein" in next(a["text"] for a in shown if a["code"] == "sauvegarde")
    auto_backup.run_once()
    assert "sauvegarde" not in codes()


def test_other_alerts(client, monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(upkeep_alerts.shutil, "disk_usage", lambda _p: usage(10**12, 0, 200 * 1024 * 1024))
    monkeypatch.setattr(backup_vault, "status", lambda: {"enabled": True, "last_error": "Branchez le disque."})
    monkeypatch.setattr(upkeep_alerts, "_newer", "9.0.0")
    assert [a["code"] for a in upkeep_alerts.current()] == ["copie-externe", "disque", "version"]
    monkeypatch.setattr(upkeep_alerts, "is_hosted", lambda: True)
    assert upkeep_alerts.current() == []


@pytest.mark.parametrize("tag, newer", [("v99.0.0", "99.0.0"), ("v0.0.1", None), ("", None)])
def test_a_cabinet_server_learns_about_a_new_version(monkeypatch, tag, newer):
    location = f"https://github.com/x/y/releases/tag/{tag}" if tag else "https://github.com/x/y/releases"
    monkeypatch.setattr(upkeep_alerts.httpx, "head", lambda *_a, **_k: httpx.Response(302, headers={"location": location}))
    assert upkeep_alerts.check_release() == newer


# --- Numéro de version ---
def test_one_version_number_everywhere():
    version = (BACKEND / "VERSION").read_text().strip()
    assert system.APP_VERSION == version
    assert json.loads((ROOT / "frontend/package.json").read_text())["version"] == version
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text())
    assert lock["version"] == lock["packages"][""]["version"] == version


# --- Écran de secours ---
class Desktop:
    """Le moteur, lancé comme le font les applications Mac et Windows."""

    def __init__(self, data: Path, **env_more):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if not k.startswith("ZLCOMPTA_")}
        env.update(ZLCOMPTA_DATA_DIR=str(data), ZLCOMPTA_PORT=str(port), ZLCOMPTA_AUTO_BACKUP="0", ZLCOMPTA_VEILLE_AUTO="0", **env_more)
        self.log = open(data.parent / "moteur.log", "ab")
        self.proc = subprocess.Popen([sys.executable, "server_entry.py"], cwd=BACKEND, env=env, stdout=self.log, stderr=self.log)
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60, trust_env=False)

    def wait(self, status: str) -> None:
        deadline = time.time() + 60
        while time.time() < deadline and self.proc.poll() is None:
            try:
                if self.http.get("/api/health").json()["status"] == status:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        raise AssertionError(Path(self.log.name).read_text()[-3000:])

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.http.close()
        self.proc.terminate()
        self.proc.wait(20)
        self.log.close()


def test_an_unreadable_database_is_restored_without_leaving_the_application(tmp_path):
    data = tmp_path / "donnees"
    data.mkdir()
    with Desktop(data) as desktop:
        desktop.wait("ok")
        company = new_company(desktop.http)
        backup = desktop.http.post("/api/system/backup/create-local").json()["backup"]["filename"]
    base = data / "zlcompta.db"
    for suffix in ("-wal", "-shm"):
        Path(f"{base}{suffix}").unlink(missing_ok=True)
    damaged = b"\0" * 4096 + base.read_bytes()[4096:]
    base.write_bytes(damaged)
    with Desktop(data) as desktop:
        desktop.wait("secours")
        assert backup in desktop.http.get("/").text
        assert desktop.http.post("/api/secours/restaurer", data={"name": backup}, headers={"Origin": "https://exemple.org"}).status_code == 403
        refused = desktop.http.post("/api/secours/restaurer", files={"file": ("s.zip", b"PK pas une archive")})
        assert refused.status_code == 400 and base.read_bytes() == damaged
        assert desktop.http.post("/api/secours/restaurer", data={"name": "../../etc/passwd"}).status_code == 400
        assert desktop.http.post("/api/secours/restaurer", data={"name": backup}).status_code == 200
        desktop.wait("ok")
        assert company["id"] in [c["id"] for c in desktop.http.get("/api/companies").json()]
    aside = list(data.glob("zlcompta-illisible-*.db"))
    assert len(aside) == 1 and aside[0].read_bytes() == damaged


def test_a_newer_database_asks_for_the_latest_version(tmp_path):
    data = tmp_path / "donnees"
    data.mkdir()
    with Desktop(data) as desktop:
        desktop.wait("ok")
    base = sqlite3.connect(data / "zlcompta.db")
    base.execute("PRAGMA user_version = 999")
    base.close()
    before = (data / "zlcompta.db").read_bytes()
    with Desktop(data) as desktop:
        desktop.wait("secours")
        assert "Installez la dernière version" in desktop.http.get("/").text
        assert desktop.http.post("/api/secours/restaurer", data={"name": "x"}).status_code == 409
    assert (data / "zlcompta.db").read_bytes() == before


def test_the_recovery_screen_only_opens_from_the_window(tmp_path):
    """Avec la clé de lancement : la fenêtre entre par /ouvrir, et reste reliée une fois la sauvegarde restaurée."""
    data = tmp_path / "donnees"
    data.mkdir()
    with Desktop(data) as desktop:
        desktop.wait("ok")
        backup = desktop.http.post("/api/system/backup/create-local").json()["backup"]["filename"]
    for suffix in ("-wal", "-shm"):
        Path(f"{data / 'zlcompta.db'}{suffix}").unlink(missing_ok=True)
    (data / "zlcompta.db").write_bytes(b"pas une base" * 1000)
    with Desktop(data, ZLCOMPTA_LAUNCH_KEY="cle-du-lancement") as desktop:
        desktop.wait("secours")
        assert desktop.http.get("/").status_code == 403
        assert desktop.http.post("/api/secours/restaurer", data={"name": backup}).status_code == 403
        window = httpx.Client(base_url=desktop.http.base_url, timeout=60, trust_env=False, follow_redirects=True)
        with window:
            assert backup in window.get("/ouvrir", params={"cle": "cle-du-lancement"}).text
            assert window.post("/api/secours/restaurer", data={"name": backup}).status_code == 200
            desktop.wait("ok")
            assert window.get("/api/companies").status_code == 200
        assert desktop.http.get("/api/companies").status_code == 403
