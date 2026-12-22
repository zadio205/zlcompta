"""Archivage puis suppression d'un dossier, et accord avant l'envoi de données à une IA en ligne."""
import io
import zipfile

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.database import BACKUPS_DIR, DATA_DIR, DB_PATH, Base, SessionLocal
from app.main import app
from app.models import Company, DossierDeletion, JournalEntry, McpCallLog
from app.services import ai_agent
from app.services.accounting import validate_entry
from app.services.dossier_backup import DOSSIER_TABLES_SPEC
from app.services.paf import verify_audit_chain

from helpers import new_company, post_entry

LINES = [("411000", 120, "C1"), ("706000", -100), ("445710", -20)]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def dossier(client):
    c = new_company(client)
    fy = c["fiscal_years"][0]
    post_entry(client, c["id"], fy["id"], fy["start_date"], LINES)
    res = client.post(f"/api/companies/{c['id']}/v3/ged/upload?fiscal_year_id={fy['id']}&folder=ANNUEL&category=FACTURE", files={"file": ("piece-secrete.txt", b"contenu tres personnel")})
    assert res.status_code == 200, res.text
    return c, fy


def _archive(client, c):
    res = client.post(f"/api/companies/{c['id']}/archive")
    assert res.status_code == 200 and res.json()["archived_at"], res.text


def _delete(client, c, **over):
    return client.request("DELETE", f"/api/companies/{c['id']}", json={"confirm_siren": c["siren"], "accept_retention": True, **over})


def test_an_archived_dossier_can_be_read_but_not_changed(client, dossier):
    c, fy = dossier
    _archive(client, c)
    base = f"/api/companies/{c['id']}"
    assert c["id"] not in [d["company_id"] for d in client.get("/api/companies/cabinet/portfolio").json()["dossiers"]]
    assert client.get(f"{base}/entries?fiscal_year_id={fy['id']}").status_code == 200
    for method, path, body in (("PUT", "", {"name": "Autre"}), ("POST", "/banking/rules", {"keyword": "A", "target_account": "606100"}), ("POST", "/facturx/import-pdf", {})):
        res = client.request(method, base + path, json=body)
        assert res.status_code == 409 and "lecture seule" in res.json()["detail"], (path, res.text)
    # Autres entrées : assistant IA, serveur MCP
    with SessionLocal() as db:
        entry = db.query(JournalEntry).filter_by(company_id=c["id"]).first()
        for change in (lambda: setattr(entry, "label", "modifié"), lambda: setattr(entry.lines[0], "line_label", "modifié"), lambda: db.delete(entry)):
            change()
            with pytest.raises(HTTPException) as refused:
                db.commit()
            assert refused.value.status_code == 409
            db.rollback()
        assert verify_audit_chain(db, c["id"])["is_intact"]
    assert client.post(f"{base}/unarchive").json()["archived_at"] is None
    assert client.put(base, json={"name": "Autre"}).status_code == 200


def test_deletion_asks_for_everything_first(client, dossier):
    c, _ = dossier
    assert "Archivez" in _delete(client, c).json()["detail"]
    _archive(client, c)
    assert "SIREN" in _delete(client, c, confirm_siren="123").json()["detail"]
    kept = _delete(client, c, accept_retention=False)
    assert kept.status_code == 409 and "L123-22" in kept.json()["detail"]
    with SessionLocal() as db:
        assert db.get(Company, c["id"]) and db.query(JournalEntry).filter_by(company_id=c["id"]).count() == 1


def test_a_deleted_dossier_leaves_nothing_but_its_archive(client, dossier):
    c, fy = dossier
    other = new_company(client)
    post_entry(client, other["id"], other["fiscal_years"][0]["id"], other["fiscal_years"][0]["start_date"], LINES)
    marker = "NomTresReconnaissable"
    assert client.put(f"/api/companies/{c['id']}", json={"name": marker}).status_code == 200
    with SessionLocal() as db:
        for e in db.query(JournalEntry).filter(JournalEntry.company_id.in_((c["id"], other["id"]))).all():
            if e.status != "VALIDEE":
                validate_entry(db, e.company_id, e.id)
        db.add(McpCallLog(tool_name="lire", company_id=c["id"], arguments_json=marker))
        db.commit()
    _archive(client, c)
    res = _delete(client, c)
    assert res.status_code == 200 and res.json()["files_left"] == [] and res.json()["free_space_wiped"], res.text
    assert marker.encode() not in DB_PATH.read_bytes()

    with SessionLocal() as db:
        for spec in DOSSIER_TABLES_SPEC:
            table = Base.metadata.tables[spec.name]
            if "company_id" in table.c:
                assert db.query(table).filter(table.c.company_id == c["id"]).count() == 0, spec.name
        assert db.query(McpCallLog).filter_by(company_id=c["id"]).count() == 0
        trace = db.query(DossierDeletion).filter_by(company_id=c["id"]).one()
        assert trace.siren == c["siren"] and trace.last_audit_hash
        assert verify_audit_chain(db, other["id"])["is_intact"]
        # Protections remises en place
        entry = db.query(JournalEntry).filter_by(company_id=other["id"]).first()
        entry.label = "falsifié"
        with pytest.raises(Exception):
            db.commit()
        db.rollback()
    assert not (DATA_DIR / "dossiers" / f"dossier_{c['id']}").exists()

    # L'archive permet de tout retrouver, pièce comprise
    raw = (BACKUPS_DIR / res.json()["archive"]).read_bytes()
    assert any(n.endswith("piece-secrete.txt") for n in zipfile.ZipFile(io.BytesIO(raw)).namelist())
    assert client.post("/api/system/backup/restore", files={"file": ("d.zip", raw, "application/zip")}).status_code == 200
    assert client.get(f"/api/companies/{c['id']}").json()["name"] == marker
    with SessionLocal() as db:
        assert verify_audit_chain(db, c["id"])["is_intact"]


def test_the_number_of_a_deleted_dossier_is_never_given_again(client):
    last = new_company(client)
    _archive(client, last)
    assert _delete(client, last, accept_retention=False).status_code == 200  # aucune écriture : rien à conserver
    assert new_company(client)["id"] > last["id"]


# --- IA en ligne ---


@pytest.fixture()
def calls(monkeypatch):
    sent = []

    def spy(*args, **kw):
        sent.append(args)
        raise RuntimeError("réseau coupé dans les tests")

    for name in ("_call_openai_compatible_loop", "_call_ollama_loop", "_call_anthropic_loop", "_call_gemini_loop"):
        monkeypatch.setattr(ai_agent, name, spy)
    monkeypatch.setattr(ai_agent.httpx, "post", spy)
    return sent


def _configure(client, **over):
    body = {"provider_type": "openai", "base_url": "https://api.openai.com/v1", "api_key": "cle-de-test", "model_name": "m", "use_ai_for_ocr": True, **over}
    return client.put("/api/ai/config", json=body).json()


def _ask(client):
    return client.post("/api/ai/chat", json={"message": "bonjour"}).json()


def test_nothing_leaves_the_computer_without_an_explicit_agreement(client, calls):
    shown = _configure(client)
    assert shown["external_host"] == "api.openai.com" and shown["consent_missing"] is True
    assert "non autorisé" in _ask(client)["fallback_reason"]
    with SessionLocal() as db:
        assert ai_agent.refine_invoice_ocr_with_ai(db, "FACTURE", {}) is None
    assert calls == []

    assert _configure(client, accept_external=True)["consent_missing"] is False
    _ask(client)
    assert len(calls) == 1
    # Garder l'accord en changeant de modèle, le redemander en changeant de service
    assert _configure(client, model_name="m2")["consent_missing"] is False
    assert _configure(client, provider_type="mistral", base_url="https://api.mistral.ai/v1")["consent_missing"] is True
    _ask(client)
    assert len(calls) == 1


@pytest.mark.parametrize("url, model, host", [
    ("http://127.0.0.1:11434", "llama3.2", ""), ("http://localhost:1234/v1", "m", ""), ("http://127.0.0.1:11434", "gpt-oss:120b-cloud", "ollama.com"),
    ("http://192.168.1.20:11434", "llama3.2", "192.168.1.20"), ("https://localhost.exemple.com", "m", "localhost.exemple.com"),
])
def test_who_receives_the_data_is_named(url, model, host):
    assert ai_agent.external_host(url, model) == host
