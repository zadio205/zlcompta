"""Envois trop gros, politique de la page, contrôle de santé et journaux bornés."""
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import log_files
from app.database import engine
from app.main import app
from app.migrations import SCHEMA_VERSION

from helpers import new_company

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_oversized_uploads_are_refused_before_being_stored(client, monkeypatch):
    company = new_company(client)
    url = f"/api/companies/{company['id']}/banking/import-statement"
    monkeypatch.setenv("ZLCOMPTA_MAX_UPLOAD_MB", "1")
    big = b"x" * (1024 * 1024 + 1000)
    announced = client.post(url, files={"file": ("releve.csv", big)})
    assert announced.status_code == 413 and "1 Mo" in announced.json()["detail"]

    def pieces():  # sans Content-Length
        yield b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n'
        for _ in range(20):
            yield big[:100_000]
        yield b"\r\n--b--\r\n"

    hidden = client.post(url, content=pieces(), headers={"Content-Type": "multipart/form-data; boundary=b"})
    assert hidden.status_code == 413, hidden.text
    assert client.post(url, files={"file": ("releve.csv", b"rien")}).status_code == 400  # taille normale : lu


def test_calls_without_a_session_are_kept_small(client):
    body = b"x" * (6 * 1024 * 1024)
    assert client.post("/api/edi/webhook", content=body).status_code == 413
    assert client.post("/api/auth/login", content=body).status_code == 413


def test_health_follows_the_database(client):
    assert client.get("/api/health").json()["status"] == "ok"
    try:
        with engine.connect() as c:
            c.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION + 1}"))
            c.commit()
        assert client.get("/api/health").status_code == 503
    finally:
        with engine.connect() as c:
            c.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
            c.commit()


def test_the_page_runs_only_its_own_scripts_and_serves_only_its_folder(tmp_path):
    """Dans un autre processus : le dossier de l'interface se lit au démarrage."""
    static = tmp_path / "web"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("page")
    (tmp_path / "web-secret").mkdir()
    (tmp_path / "web-secret" / "cle.txt").write_text("SECRET")
    code = """
from fastapi.testclient import TestClient
from app.main import app, serve_spa
with TestClient(app, base_url="http://localhost") as c:
    page = c.get("/ecran")
    policy = page.headers["content-security-policy"]
    assert "script-src 'self';" in policy and "object-src 'none'" in policy, policy
    assert page.headers["x-frame-options"] == "SAMEORIGIN" and "camera=()" in page.headers["permissions-policy"]
    assert c.get("/..%2Fweb-secret/cle.txt").text == "page"
    assert serve_spa("../web-secret/cle.txt").path.name == "index.html"
"""
    env = {**os.environ, "ZLCOMPTA_STATIC_DIR": str(static), "ZLCOMPTA_DATA_DIR": str(tmp_path / "data"), "ZLCOMPTA_SEED_DEMO": "0", "ZLCOMPTA_AUTO_BACKUP": "0"}
    res = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr[-1500:]


def test_technical_logs_never_grow_without_limit(tmp_path, monkeypatch):
    root = logging.getLogger()
    before, level = root.handlers[:], root.level
    monkeypatch.setattr(log_files, "_MAX_BYTES", 2000)
    try:
        root.handlers = []
        log_files.configure_logging(tmp_path, "test.log")
        for i in range(500):
            logging.getLogger("zlcompta.essai").info("ligne %s", i)
        files = list(tmp_path.iterdir())
        assert len(files) == log_files._KEEP + 1 and all(f.stat().st_size <= 2000 for f in files)
    finally:
        for h in root.handlers:
            h.close()
        root.handlers, root.level = before, level
