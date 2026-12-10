"""Tests de l'intégration Signature électronique OpenSign (API simulée par httpx.MockTransport)."""
import base64
import io
import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from app.main import app
from app.services.esignature import opensign

API_URL = "https://opensign.test/api/v1"
TOKEN = "test-token-xyz"
SECRET = "whsec-test"


def _tiny_pdf() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "Document signé")
    c.save()
    return buf.getvalue()


class FakeOpenSign:
    """Simule l'API OpenSign : createdocument, document/{id}, revoke, téléchargement du PDF signé."""

    def __init__(self):
        self.calls = []
        self.docs = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if url.startswith("https://files.opensign.test/"):
            return httpx.Response(200, content=_tiny_pdf(), headers={"content-type": "application/pdf"})
        if request.headers.get("x-api-token") != TOKEN:
            return httpx.Response(405, json={"error": "Invalid API token!"})
        path = request.url.path.replace("/api/v1", "")
        if request.method == "POST" and path == "/createdocument":
            body = json.loads(request.content)
            oid = uuid.uuid4().hex[:10]
            self.docs[oid] = {"objectId": oid, "title": body["title"], "status": "inprogress"}
            return httpx.Response(200, json={"objectId": oid, "url": f"https://app.opensign.test/sign/{oid}"})
        if path.startswith("/document/"):
            oid = path.split("/")[-1]
            if oid not in self.docs:
                return httpx.Response(404, json={"error": "Document not found!"})
            if request.method == "POST":
                self.docs[oid]["status"] = "revoked"
                return httpx.Response(200, json={"result": "Document revoked successfully!"})
            return httpx.Response(200, json=self.docs[oid])
        return httpx.Response(404, json={"error": "not found"})


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("OPENSIGN_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENSIGN_API_URL", API_URL)
    monkeypatch.setenv("OPENSIGN_WEBHOOK_SECRET", SECRET)
    f = FakeOpenSign()
    opensign.set_transport_for_tests(httpx.MockTransport(f))
    yield f
    opensign.set_transport_for_tests(None)


def _create_proposition(client, cid, email="dirigeant@client-signature.fr"):
    tp = client.post(
        f"/api/companies/{cid}/crm/prospects",
        json={"raison_sociale": f"SAS Signature {uuid.uuid4().hex[:6]}", "contact_nom": "Alice Martin", "contact_email": email},
    )
    assert tp.status_code == 200, tp.text
    pr = client.post(
        f"/api/companies/{cid}/crm/propositions",
        json={
            "prospect_id": tp.json()["id"],
            "titre": "Lettre de mission 2027",
            "date_proposition": "2026-12-10",
            "lignes": [{"type": "tenue", "libelle": "Tenue comptable", "honoraires": 4800.0}],
        },
    )
    assert pr.status_code == 200, pr.text
    return pr.json()["id"]


def test_status_and_not_configured(monkeypatch):
    monkeypatch.delenv("OPENSIGN_API_TOKEN", raising=False)
    with TestClient(app) as client:
        st = client.get("/api/esignature/status").json()
        assert st["configured"] is False
        assert "token" not in json.dumps(st).lower().replace("?token=<", "")
        cid = client.get("/api/companies").json()[0]["id"]
        pid = _create_proposition(client, cid)
        r = client.post(f"/api/companies/{cid}/esignature/propositions/{pid}/send", json={})
        assert r.status_code == 503
        assert "OPENSIGN_API_TOKEN" in r.json()["detail"]


def test_proposition_full_signature_flow(fake):
    with TestClient(app) as client:
        assert client.get("/api/esignature/status").json()["configured"] is True
        cid = client.get("/api/companies").json()[0]["id"]
        pid = _create_proposition(client, cid)

        # 1. Envoi en signature : PDF base64 + signataire par défaut (contact du prospect) + zones placées
        r = client.post(f"/api/companies/{cid}/esignature/propositions/{pid}/send", json={"expiry_days": 10})
        assert r.status_code == 200, r.text
        req = r.json()
        assert req["status"] == "ENVOYE" and req["external_id"]
        assert req["signers"][0]["email"] == "dirigeant@client-signature.fr"
        create_call = next(c for c in fake.calls if c.url.path.endswith("/createdocument"))
        body = json.loads(create_call.content)
        assert base64.b64decode(body["file"]).startswith(b"%PDF")
        assert body["timeToCompleteDays"] == 10
        widget_types = {w["type"] for w in body["signers"][0]["widgets"]}
        assert {"signature", "date"} <= widget_types

        # Pas de doublon tant que la demande est en cours ; la proposition passe à « envoyée »
        assert client.post(f"/api/companies/{cid}/esignature/propositions/{pid}/send", json={}).status_code == 409
        props = client.get(f"/api/companies/{cid}/crm/propositions").json()
        prop = next(p for p in (props if isinstance(props, list) else props["items"]) if p["id"] == pid)
        assert prop["statut"] == "envoyee"

        hook = "/api/esignature/opensign/webhook"
        oid = req["external_id"]

        # 2. Webhook : refusé sans le bon secret
        assert client.post(hook, json={"event": "viewed", "objectId": oid}).status_code == 401
        assert client.post(f"{hook}?token=wrong", json={"event": "viewed", "objectId": oid}).status_code == 401

        # 3. viewed → VU
        r = client.post(f"{hook}?token={SECRET}", json={"event": "viewed", "objectId": oid, "viewedBy": "a@b.fr"})
        assert r.status_code == 200 and r.json()["status"] == "VU"

        # 4. completed : statut relu via l'API, PDF signé archivé en GED, proposition acceptée
        fake.docs[oid].update({
            "status": "completed",
            "file": f"https://files.opensign.test/{oid}.pdf",
            "certificate": f"https://files.opensign.test/{oid}-certificate.pdf",
        })
        r = client.post(f"{hook}?token={SECRET}", json={"event": "completed", "objectId": oid})
        assert r.status_code == 200 and r.json() == {"ok": True, "status": "SIGNE", "verified": True}

        reqs = client.get(f"/api/companies/{cid}/esignature/requests?source_type=PROPOSITION&source_id={pid}").json()
        assert reqs[0]["status"] == "SIGNE"
        assert reqs[0]["signed_ged_document_id"]
        assert reqs[0]["certificate_url"].endswith("-certificate.pdf")
        pdf = client.get(f"/api/companies/{cid}/esignature/requests/{reqs[0]['id']}/signed-pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

        props = client.get(f"/api/companies/{cid}/crm/propositions").json()
        prop = next(p for p in (props if isinstance(props, list) else props["items"]) if p["id"] == pid)
        assert prop["statut"] == "acceptee"

        # 5. Un évènement tardif ne fait pas régresser un document signé
        r = client.post(f"{hook}?token={SECRET}", json={"event": "viewed", "objectId": oid})
        assert r.json()["status"] == "SIGNE"

        # Évènement d'un document inconnu : accusé de réception sans erreur
        r = client.post(f"{hook}?token={SECRET}", json={"event": "completed", "objectId": "inconnu"})
        assert r.status_code == 200 and r.json()["ignored"]


def test_ged_document_sync_and_revoke(fake):
    with TestClient(app) as client:
        cid = client.get("/api/companies").json()[0]["id"]
        up = client.post(
            f"/api/companies/{cid}/v3/ged/upload?folder=PERMANENT&category=PV_AG",
            files={"file": ("pv_ag_2026.pdf", _tiny_pdf(), "application/pdf")},
        )
        assert up.status_code == 200, up.text
        doc_id = up.json()["id"]

        bad = client.post(f"/api/companies/{cid}/esignature/ged/{doc_id}/send", json={"signers": [{"email": "pas-un-email"}]})
        assert bad.status_code == 400

        r = client.post(
            f"/api/companies/{cid}/esignature/ged/{doc_id}/send",
            json={"signers": [{"name": "Gérant", "email": "gerant@ex.fr"}, {"name": "Associé", "email": "associe@ex.fr"}]},
        )
        assert r.status_code == 200, r.text
        req = r.json()
        body = json.loads(next(c for c in reversed(fake.calls) if c.url.path.endswith("/createdocument")).content)
        assert len(body["signers"]) == 2
        # Deux colonnes de signature distinctes
        x0 = next(w["x"] for w in body["signers"][0]["widgets"] if w["type"] == "signature")
        x1 = next(w["x"] for w in body["signers"][1]["widgets"] if w["type"] == "signature")
        assert x0 != x1

        # Synchronisation manuelle (app desktop sans webhook public)
        fake.docs[req["external_id"]]["status"] = "inprogress"
        s = client.post(f"/api/companies/{cid}/esignature/requests/{req['id']}/sync")
        assert s.status_code == 200 and s.json()["status"] == "ENVOYE"

        rv = client.post(f"/api/companies/{cid}/esignature/requests/{req['id']}/revoke")
        assert rv.status_code == 200 and rv.json()["status"] == "ANNULE"
        assert client.post(f"/api/companies/{cid}/esignature/requests/{req['id']}/revoke").status_code == 400


def test_opensign_api_error_is_reported(fake, monkeypatch):
    monkeypatch.setenv("OPENSIGN_API_TOKEN", "mauvais-jeton")
    with TestClient(app) as client:
        cid = client.get("/api/companies").json()[0]["id"]
        pid = _create_proposition(client, cid)
        r = client.post(f"/api/companies/{cid}/esignature/propositions/{pid}/send", json={})
        assert r.status_code == 502
        assert "Invalid API token" in r.json()["detail"]
        reqs = client.get(f"/api/companies/{cid}/esignature/requests?source_type=PROPOSITION&source_id={pid}").json()
        assert reqs[0]["status"] == "ERREUR"
