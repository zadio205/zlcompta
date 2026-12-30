"""Barrières ajoutées après la vérification de sécurité du 30 décembre 2026."""
import base64
import csv
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app import access
from app.database import SessionLocal
from app.main import app
from app.mcp_server import security
from app.models import Company, McpAccessToken
from app.portal import confinement
from app.services.documents_ia import rendre_xlsx
from app.services.spreadsheet import plain_text

ROOT = Path(__file__).resolve().parents[2]
KEY = "cle-de-ce-lancement"


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def client():
    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c


@pytest.fixture
def locked(client, monkeypatch):
    monkeypatch.setattr(access, "_launch_key", KEY)
    client.cookies.clear()
    yield client
    client.cookies.clear()


# --- Clé de lancement de l'application installée --------------------------------------------
def test_without_the_launch_key_only_health_answers(locked):
    assert locked.get("/api/health").status_code == 200
    for method, path in (("GET", "/api/companies"), ("GET", "/api/system/backup/download"), ("POST", "/api/companies"), ("GET", "/api")):
        assert locked.request(method, path).status_code == 403, path
    page = locked.get("/")
    assert page.status_code == 403 and "depuis son application" in page.text
    assert locked.get("/api/companies", headers={"Cookie": "zlcompta_poste=autre"}).status_code == 403
    assert locked.get("/ouvrir?cle=autre", follow_redirects=False).status_code == 403


def test_the_window_exchanges_the_key_for_a_cookie(locked):
    opened = locked.get(f"/ouvrir?cle={KEY}", follow_redirects=False)
    assert opened.status_code == 303 and opened.headers["location"] == "/"
    cookie = opened.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert locked.get("/api/companies").status_code == 200
    # Le cookie n'ouvre rien à un autre site
    assert locked.get("/api/companies", headers={"Origin": "https://exemple.fr"}).status_code == 403


@pytest.mark.parametrize("target, expected", [
    ("/api/health?x=1", "/api/health?x=1"), ("//exemple.fr", "/"), ("/\\exemple.fr", "/"), ("https://exemple.fr", "/"), ("/a\r\nb", "/"),
])
def test_opening_never_leads_to_another_site(locked, target, expected):
    answer = locked.get("/ouvrir", params={"cle": KEY, "vers": target}, follow_redirects=False)
    assert answer.headers["location"] == expected


def test_windows_launcher_gives_the_key_to_its_own_addresses_only(tmp_path):
    backend = _load(ROOT / "packaging/windows/zlcompta_launcher.py").Backend(18420, tmp_path)
    parts = urlsplit(backend.opening_url("http://127.0.0.1:18420/api/edi/recu?id=3&x=é"))
    assert parts.path == "/ouvrir"
    assert parse_qs(parts.query) == {"cle": [backend.key], "vers": ["/api/edi/recu?id=3&x=é"]}
    for other in ("https://www.impots.gouv.fr/", "http://127.0.0.1:184200/", "http://127.0.0.1:18420.exemple.fr/"):
        assert backend.opening_url(other) == other


# --- Clés des assistants IA ----------------------------------------------------------------
def test_full_restore_never_gives_back_an_mcp_key(client):
    created = client.post("/api/mcp/tokens", json={"name": "Assistant"}).json()
    backup = client.get("/api/system/backup/download").content
    client.delete(f"/api/mcp/tokens/{created['id']}?permanent=true")
    restored = client.post("/api/system/backup/restore", files={"file": ("s.zip", backup, "application/zip")})
    assert restored.status_code == 200 and "clés des assistants IA" in restored.json()["message"]
    with SessionLocal() as db:
        assert db.query(McpAccessToken).filter(McpAccessToken.id == created["id"]).one().revoked_at is not None
        assert security.find_active_token(db, created["token"]) is None
        assert not security.is_token_active(db, created["id"])


def test_a_key_for_no_dossier_is_refused_instead_of_opening_all(client):
    assert client.post("/api/mcp/tokens", json={"name": "Vide", "company_ids": []}).status_code == 400
    assert client.post("/api/mcp/tokens", json={"name": "Tous", "company_ids": None}).json()["company_ids"] is None


def test_revoking_a_key_stops_a_running_stdio_assistant(client, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError

    from app.mcp_server import tools

    created = client.post("/api/mcp/tokens", json={"name": "Bureau"}).json()
    monkeypatch.setattr(tools, "current_principal", lambda: security.Principal(created["id"], "Bureau", created["scopes"], client_id="stdio"))
    call = lambda: tools._run("essai", security.SCOPE_LECTURE, None, {}, lambda db, p: "lu")  # noqa: E731
    assert call() == "lu"
    client.delete(f"/api/mcp/tokens/{created['id']}")
    with pytest.raises(ToolError, match="révoquée"):
        call()


# --- Millésimes ---------------------------------------------------------------------------------
def test_only_a_known_and_plausible_tax_year_is_saved(client):
    before = client.get("/api/millesimes").json()
    assert client.put("/api/millesimes/999999", json={}).status_code == 404
    assert client.post("/api/millesimes/clone", json={"from_year": 2026, "to_year": 999999}).status_code == 400
    assert client.post("/api/millesimes/import", files={"file": ("m.json", b'{"millesime": 1}', "application/json")}).status_code == 400
    assert client.get("/api/millesimes").json() == before


# --- Pièces actives et exports ----------------------------------------------------------------
@pytest.mark.parametrize("name, content_type, siren, isolated", [
    ("a.html", "text/html", "732829320", True), ("a.xml", "application/xml", "552100554", True), ("a.pdf", "application/pdf", "542065479", False),
])
def test_active_documents_are_isolated_on_the_desktop_too(client, name, content_type, siren, isolated):
    company = client.post("/api/companies", json={"name": "Essai pièces", "siren": siren, "initial_millesime": 2026}).json()
    body = b"%PDF-1.4 essai" if name.endswith("pdf") else b"<p>bonjour</p><script>1</script>"
    sent = client.post(f"/api/companies/{company['id']}/v3/ged/upload?folder=PERMANENT&category=AUTRE", files={"file": (name, body, content_type)})
    assert sent.status_code == 200, sent.text
    with SessionLocal() as db:
        from app.models import GedDocument

        doc = db.query(GedDocument).filter(GedDocument.company_id == company["id"]).one()
    answer = client.get(f"/api/companies/{company['id']}/v3/ged/{doc.id}/file")
    assert answer.status_code == 200
    assert (answer.headers.get("content-security-policy") == "sandbox") is isolated


def test_labels_are_never_formulas_in_exports():
    section = {"titre": "Tiers", "colonnes": ["Nom", "Montant"], "types": ["texte", "montant"], "lignes": [['=HYPERLINK("http://x")', -12.5]]}
    raw = rendre_xlsx({"entete": "=1+1", "titre": "Essai", "sous_titre": "", "paragraphes": ["=2+2"], "sections": [section]})
    cells = [c for sheet in openpyxl.load_workbook(io.BytesIO(raw)) for row in sheet.iter_rows() for c in row if c.value is not None]
    assert not [c.value for c in cells if c.data_type == "f"]
    assert {'=HYPERLINK("http://x")', "=1+1", "=2+2", -12.5} <= {c.value for c in cells}
    assert [plain_text(v) for v in ("=1+1", "@x", "-12,50", "+33 1", "Dupont", -3, None)] == ["'=1+1", "'@x", "-12,50", "+33 1", "Dupont", -3, None]


# --- Signature de l'éditeur -----------------------------------------------------------------------
@pytest.fixture
def publisher(tmp_path, monkeypatch):
    signer = _load(ROOT / "packaging/signer_version.py")
    monkeypatch.setattr(signer, "PRIVATE", tmp_path / "cle" / "privee.pem")
    monkeypatch.setattr(signer, "PUBLIC", tmp_path / "publique.txt")
    return signer


def test_only_the_publisher_key_authorises_an_update(publisher, tmp_path, monkeypatch):
    launcher = _load(ROOT / "packaging/windows/zlcompta_launcher.py")
    key = publisher.create_key("une phrase bien longue")
    with pytest.raises(FileExistsError):
        publisher.create_key("une autre phrase longue")
    assert (publisher.PRIVATE.stat().st_mode & 0o077) == 0 and b"ENCRYPTED" in publisher.PRIVATE.read_bytes()

    setup = tmp_path / "ZLCompta-1.2.3-Windows-x64-Setup.exe"
    setup.write_bytes(b"programme")
    sha = hashlib.sha256(b"programme").hexdigest()
    published = publisher.signatures(key, "v1.2.3", "c0de", [setup])
    monkeypatch.setattr(launcher, "_http_get", lambda url, timeout=0: json.dumps(published).encode())
    assets = [{"name": "signatures.json", "browser_download_url": "x"}]
    public = publisher.PUBLIC.read_text().strip()
    ok = lambda **kw: launcher.signed_by_publisher(**{"assets": assets, "tag": "v1.2.3", "name": setup.name, "sha256": sha, "key": public, **kw})  # noqa: E731
    assert ok()
    assert not ok(sha256="0" * 64)
    assert not ok(tag="v9.0.0")  # ancienne version signée, présentée comme nouvelle
    assert not ok(assets=[])
    assert not ok(key=base64.b64encode(b"\0" * 32).decode())
    published[setup.name] = "pas une signature"
    assert not ok()


# --- Cabinets hébergés ------------------------------------------------------------------------------
@pytest.mark.skipif(not confinement.version(), reason="noyau sans Landlock")
def test_a_hosted_space_only_reaches_its_own_files(tmp_path):
    for name in ("a", "b"):
        (tmp_path / "cabinets" / name).mkdir(parents=True)
        (tmp_path / "cabinets" / name / "zlcompta.db").write_text(name)
        (tmp_path / "run" / name).mkdir(parents=True)
    script = textwrap.dedent("""
        import os, signal, subprocess, sys
        from pathlib import Path
        from app.portal.confinement import confine_space
        root, portal = Path(sys.argv[1]), int(sys.argv[2])
        assert confine_space(root / "run" / "a")
        def refused(action):
            try: action()
            except PermissionError: return True
            return False
        own, other = root / "cabinets" / "a", root / "cabinets" / "b"
        (own / "x").write_text("ok"); (own / "d").mkdir(); os.replace(own / "x", own / "d" / "x")
        (root / "run" / "a" / "t").write_text("ok"); Path("/dev/null").write_text("")
        import sqlite3, ssl
        subprocess.run([sys.executable, "-c", "import sqlalchemy"], check=True)
        assert refused(lambda: (other / "zlcompta.db").read_text())
        assert refused(lambda: (other / "zlcompta.db").write_text(""))
        assert refused(lambda: os.listdir(root / "cabinets"))
        assert refused(lambda: os.listdir(root / "run" / "b"))
        assert refused(lambda: Path("/etc/essai-zlcompta").write_text(""))
        assert refused(lambda: os.readlink(f"/proc/{portal}/cwd"))
        assert os.geteuid() == 0 or refused(lambda: Path(f"/proc/{portal}/environ").read_bytes())
        assert subprocess.run(["cat", str(other / "zlcompta.db")], capture_output=True).returncode
        print("ferme")
    """)
    env = {**os.environ, "ZLCOMPTA_DATA_DIR": str(tmp_path / "cabinets" / "a")}
    done = subprocess.run([sys.executable, "-c", script, str(tmp_path), str(os.getpid())], cwd=ROOT / "backend", env=env, capture_output=True, text=True)
    assert done.stdout.strip() == "ferme", done.stderr
