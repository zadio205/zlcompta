"""Lot 3 de l'audit : accès à l'API locale, sauvegarde et restauration."""
import io
import json
import os
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.database import BACKUPS_DIR, DATA_DIR, SessionLocal
from app.main import app
from app.models import GedDocument
from app.routers.edi_gateway import compute_edi_webhook_signature
from app.services import auto_backup
from app.services.edi.crypto import KEY_FILE, decrypt_secret, encrypt_secret

from helpers import new_company


@pytest.fixture
def client():
    with TestClient(app, base_url="http://127.0.0.1:18420") as c:
        yield c


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://exemple.org"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:9999"},
        {"Origin": "https://exemple.org", "Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "cross-site", "Referer": "https://exemple.org/page"},
        {"Host": "exemple.org"},
        {"Host": "127.0.0.1.exemple.org"},
        {"Host": ""},
    ],
)
def test_other_sites_cannot_call_the_api(client, headers):
    assert client.get("/api/companies", headers=headers).status_code == 403
    assert client.get("/api/system/backup/download", headers=headers).status_code == 403
    assert client.post("/api/mcp/tokens", json={"name": "x", "scopes": []}, headers=headers).status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "http://127.0.0.1:18420", "Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "none"},
        {"Origin": "http://localhost:5173", "Sec-Fetch-Site": "cross-site"},
        {"Referer": "http://localhost:5173/", "Sec-Fetch-Site": "cross-site"},
        {"Host": "localhost:18420", "Origin": "http://localhost:18420"},
        {"Host": "[::1]:18420"},
    ],
)
def test_the_interface_can_call_the_api(client, headers):
    assert client.get("/api/companies", headers=headers).status_code == 200


def test_dev_origins_are_refused_in_the_installed_app(client, monkeypatch):
    monkeypatch.setenv("ZLCOMPTA_ENV", "production")
    assert client.get("/api/companies", headers={"Origin": "http://localhost:5173"}).status_code == 403


def test_extra_host_must_be_declared(client, monkeypatch):
    monkeypatch.setenv("ZLCOMPTA_ALLOWED_HOSTS", "compta.local")
    assert client.get("/api/companies", headers={"Host": "compta.local:8000"}).status_code == 200


def test_webhooks_need_a_private_secret(client, monkeypatch):
    body = json.dumps({"external_tracking_id": "X", "status": "ACCEPTED"}).encode()
    public = compute_edi_webhook_signature(body, "zlcompta-local-edi-webhook-secret")
    for value in (None, "zlcompta-local-edi-webhook-secret"):
        monkeypatch.delenv("EDI_WEBHOOK_SECRET", raising=False)
        if value:
            monkeypatch.setenv("EDI_WEBHOOK_SECRET", value)
        res = client.post("/api/edi/webhook", content=body, headers={"X-EDI-Signature": public, "Host": "tunnel.exemple.org"})
        assert res.status_code == 503


def test_backup_restores_partner_passwords_and_documents_on_another_machine(client):
    company = new_company(client)
    secret = encrypt_secret("mot-de-passe-partenaire")
    ged_file = DATA_DIR / "ged" / str(company["id"]) / "piece.pdf"
    ged_file.parent.mkdir(parents=True, exist_ok=True)
    ged_file.write_bytes(b"%PDF-1.4 test")
    with SessionLocal() as db:
        # Chemin enregistré par un autre poste
        for path in (f"/Users/autre/ZLCompta/ged/{company['id']}/piece.pdf", f"C:\\Users\\x\\ZLCompta\\ged\\{company['id']}\\piece.pdf"):
            db.add(GedDocument(company_id=company["id"], filename="piece.pdf", file_path=path, category="FACTURE", folder="ANNUEL"))
        db.commit()
    archive = client.get("/api/system/backup/download").content
    assert KEY_FILE.name in zipfile.ZipFile(io.BytesIO(archive)).namelist()

    # Nouveau poste : autre clé, aucune pièce
    KEY_FILE.write_text("une-autre-cle")
    ged_file.unlink()
    res = client.post("/api/system/backup/restore", files={"file": ("s.zip", archive, "application/zip")})
    assert res.status_code == 200, res.text
    assert decrypt_secret(secret) == "mot-de-passe-partenaire"
    expected_migrated = DATA_DIR / "dossiers" / f"dossier_{company['id']}" / "ged" / "piece.pdf"
    with SessionLocal() as db:
        paths = {d.file_path for d in db.query(GedDocument).filter_by(company_id=company["id"])}
    assert paths == {str(expected_migrated)} and expected_migrated.is_file()


def test_automatic_backup_runs_once_a_day_and_keeps_manual_ones(client):
    new_company(client)
    first = auto_backup.backup_if_due()
    assert first and first.startswith("zlcompta-auto-") and auto_backup.backup_if_due() is None

    manual = [BACKUPS_DIR / f"zlcompta-manuel-vieux-{i:02d}.zip" for i in range(40)]
    autos = [BACKUPS_DIR / f"zlcompta-auto-vieux-{i:02d}.zip" for i in range(20)]
    old = time.time() - 10 * 86400
    for i, p in enumerate(manual + autos):
        p.write_bytes(b"PK")
        os.utime(p, (old - i, old - i))
    os.utime(BACKUPS_DIR / first, (old, old))
    assert auto_backup.backup_if_due()
    assert all(p.exists() for p in manual)
    assert len(list(BACKUPS_DIR.glob("zlcompta-auto-*.zip"))) == 14
    assert not list(BACKUPS_DIR.glob("*.partiel"))
