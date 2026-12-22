"""Identifiants bancaires chiffrés dans la base et notifications de la banque."""
import base64
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import migrations
from app.database import DB_PATH, SessionLocal, engine
from app.main import app
from app.models import BankConnection, BankTransaction
from app.services.banking import compute_powens_hmac

from helpers import mark_as_older_version, new_company

SECRETS = {"config_client_secret": "secret-client-très-privé", "access_token": "jeton-très-privé"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _connect(client, cid, **fields):
    body = {"provider": "POWENS", "mode": "LIVE", "bank_name": "Banque", "iban": "FR7630006000011234567890189", **SECRETS, **fields}
    res = client.post(f"/api/companies/{cid}/banking/connections", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _stored(conn_id):
    with sqlite3.connect(DB_PATH) as raw:
        return raw.execute("SELECT config_client_secret, access_token, webhook_secret FROM bank_connections WHERE id = ?", (conn_id,)).fetchone()


def _notify(client, cid, secret, body, day=None):
    path, day = f"/api/companies/{cid}/banking/webhooks/powens", day or datetime.now(timezone.utc).isoformat()
    raw = json.dumps(body).encode()
    return client.post(path, content=raw, headers={"BI-Signature": compute_powens_hmac("POST", path, day, raw, secret), "BI-Signature-Date": day})


def _movement(number):
    return {"transactions": [{"id": number, "date": "2025-10-09", "original_wording": f"VIREMENT {number}", "value": 10.0, "coming": False}]}


def test_secrets_are_unreadable_in_the_database_and_never_returned(client):
    cid = new_company(client)["id"]
    conn = _connect(client, cid)
    assert all(v.startswith(("fernet:", "enc1:")) for v in _stored(conn["id"]))
    assert not any(s in json.dumps(conn, ensure_ascii=False) for s in SECRETS.values())
    with SessionLocal() as db:
        row = db.get(BankConnection, conn["id"])
        assert {k: getattr(row, k) for k in SECRETS} == SECRETS
        assert db.query(BankConnection).filter(BankConnection.id == conn["id"]).one().webhook_secret == conn["webhook_secret"]


def test_secrets_of_an_older_database_are_encrypted_once(client):
    cid = new_company(client)["id"]
    conn = _connect(client, cid)["id"]
    with engine.connect() as raw:
        raw.exec_driver_sql("UPDATE bank_connections SET config_client_secret = 'en-clair', access_token = '' WHERE id = ?", (conn,))
        raw.commit()
    for _ in range(2):
        mark_as_older_version(3)
        migrations.open_database()
        assert _stored(conn)[0].startswith(("fernet:", "enc1:")) and _stored(conn)[1] == ""
        with SessionLocal() as db:
            assert db.get(BankConnection, conn).config_client_secret == "en-clair"


def test_a_secret_from_another_computer_is_asked_again(client):
    from cryptography.fernet import Fernet

    cid = new_company(client)["id"]
    conn = _connect(client, cid)["id"]
    foreign = "fernet:" + Fernet(base64.urlsafe_b64encode(b"x" * 32)).encrypt(b"autre").decode()
    with engine.connect() as raw:
        raw.exec_driver_sql("UPDATE bank_connections SET config_client_secret = ? WHERE id = ?", (foreign, conn))
        raw.commit()
    shown = client.patch(f"/api/companies/{cid}/banking/connections/{conn}", json={"bank_name": "Autre"})
    assert shown.status_code == 200 and shown.json()["has_client_secret"] is False


def test_a_dossier_archive_carries_no_readable_secret_and_restores_here(client):
    cid = new_company(client)["id"]
    conn = _connect(client, cid)["id"]
    import io
    import zipfile

    raw = client.get(f"/api/system/backup/dossiers/download?company_ids={cid}").content
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        content = b"".join(zf.read(n) for n in zf.namelist()).decode()
    assert not any(json.dumps(s)[1:-1] in content or s in content for s in SECRETS.values())
    assert client.post("/api/system/backup/restore", files={"file": ("d.zip", raw, "application/zip")}).status_code == 200
    with SessionLocal() as db:
        assert db.get(BankConnection, conn).access_token == SECRETS["access_token"]


@pytest.mark.parametrize("asked", ["", "zlcompta-local-hmac-secret"])
def test_the_public_secret_never_works_even_before_a_restart(client, asked):
    cid = new_company(client)["id"]
    conn = _connect(client, cid, webhook_secret=asked)
    assert len(conn["webhook_secret"]) >= 32
    assert _notify(client, cid, "zlcompta-local-hmac-secret", _movement(1)).status_code == 401
    url = f"/api/companies/{cid}/banking/connections/{conn['id']}"
    assert client.patch(url, json={"webhook_secret": "zlcompta-local-hmac-secret"}).json()["webhook_secret"] != "zlcompta-local-hmac-secret"
    assert client.patch(url, json={"webhook_secret": "court"}).status_code == 400


def test_each_bank_of_a_dossier_uses_its_own_secret(client):
    cid = new_company(client)["id"]
    first, second = _connect(client, cid), _connect(client, cid, account_num="512100")
    for number, conn in enumerate((second, first)):
        res = _notify(client, cid, conn["webhook_secret"], _movement(700 + number))
        assert res.status_code == 200 and res.json()["inserted"] == 1, res.text
        with SessionLocal() as db:
            assert db.query(BankTransaction).filter_by(connection_id=conn["id"]).count() == 1


def test_an_old_notification_cannot_be_replayed(client):
    cid = new_company(client)["id"]
    conn = _connect(client, cid)
    old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    assert _notify(client, cid, conn["webhook_secret"], _movement(1), old).status_code == 401
