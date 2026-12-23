"""Remarques de relecture sur la 0.0.3 : facture émise une seule fois, dossier archivé figé en entier mais lisible."""
import re
import threading
import time
from datetime import date

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.testclient import TestClient as StarletteClient

from app.database import Base, SessionLocal, upkeep
from app.main import app
from app.mcp_server.server import build_http_app
from app.models import Account, BankTransaction, CommercialDoc, Company, EdiTransmission, FacturXInvoice, GedDocument, JournalEntry, RevisionCycle
from app.routers import edi_edificas, edi_gateway
from app.services import banking, crm_billing, facturx
from app.services.dossier_lifecycle import _STILL_WRITTEN

from helpers import SALE, new_company, post_entry, random_siren
from test_mcp_server import BASE, McpSession, _create_pat


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def dossier(client):
    c = new_company(client)
    return c["id"], c["fiscal_years"][0]


def _together(*calls):
    """Lance les demandes au même instant et renvoie leurs réponses."""
    barrier, out = threading.Barrier(len(calls)), [None] * len(calls)

    def run(i, call):
        barrier.wait()
        out[i] = call()

    threads = [threading.Thread(target=run, args=(i, call)) for i, call in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def _slow_check(monkeypatch):
    """Laisse à la seconde demande le temps d'arriver pendant la première."""
    real = facturx.xml_check_xsd
    monkeypatch.setattr(facturx, "xml_check_xsd", lambda *a, **k: (time.sleep(0.3), real(*a, **k))[1])


def _invoice(fy):
    return {
        "fiscal_year_id": fy["id"], "invoice_number": "F-1", "issue_date": fy["start_date"], "due_date": fy["end_date"],
        "counterparty_name": "Durand", "counterparty_siren": random_siren(), "amount_ht": 1000.0, "auto_book": True, **SALE,
    }


def _count(cid, *models):
    with SessionLocal() as db:
        return [db.query(m).filter_by(company_id=cid).count() for m in models]


def test_a_double_click_issues_one_invoice_and_one_entry(client, dossier, monkeypatch):
    cid, fy = dossier
    _slow_check(monkeypatch)
    body = _invoice(fy)
    answers = _together(*[lambda: client.post(f"/api/companies/{cid}/facturx", json=body)] * 3)
    assert sorted(r.status_code for r in answers) == [200, 400, 400], [r.text[:200] for r in answers]
    assert all("déjà enregistrée" in r.json()["detail"] for r in answers if r.status_code == 400)
    assert _count(cid, FacturXInvoice, JournalEntry) == [1, 1]


def test_a_failure_after_booking_leaves_no_entry(client, dossier, monkeypatch):
    cid, fy = dossier

    def broken(*_a, **_k):
        raise HTTPException(status_code=500, detail="panne")

    monkeypatch.setattr(facturx, "append_audit_block", broken)
    assert client.post(f"/api/companies/{cid}/facturx", json=_invoice(fy)).status_code == 500
    assert _count(cid, FacturXInvoice, JournalEntry) == [0, 0]


def _slow_after(monkeypatch, module, name):
    """Laisse à la seconde demande le temps de passer juste après cette étape : le verrou doit encore tenir."""
    real = getattr(module, name)

    def slow(*args, **kwargs):
        result = real(*args, **kwargs)
        time.sleep(0.3)
        return result

    monkeypatch.setattr(module, name, slow)


def _quote(client, cid, fy):
    base = f"/api/companies/{cid}/v3/crm"
    party = client.post(f"{base}/third-parties", json={"code_aux": "C1", "name": "Dupont", "address": "2 rue du Port", "postal_code": "69002", "city": "Lyon"}).json()["id"]
    quote = client.post(f"{base}/documents", json={
        "fiscal_year_id": fy["id"], "third_party_id": party, "doc_type": "DEVIS", "doc_number": "D-1", "issue_date": "2025-03-01",
        "due_date": "2025-04-01", "description": "Mission", "amount_ht": 1000.0}).json()["id"]
    return f"{base}/documents", quote


def test_a_double_click_bills_a_quote_once(client, dossier, monkeypatch):
    cid, fy = dossier
    docs, quote = _quote(client, cid, fy)
    _slow_after(monkeypatch, crm_billing, "create_facturx_invoice")
    answers = _together(*[lambda: client.post(f"{docs}/{quote}/convert")] * 2)
    assert sorted(r.status_code for r in answers) == [200, 400], [r.text[:200] for r in answers]
    assert _count(cid, FacturXInvoice, JournalEntry, CommercialDoc) == [1, 1, 2]


def test_a_double_click_issues_one_credit_note(client, dossier, monkeypatch):
    cid, fy = dossier
    docs, quote = _quote(client, cid, fy)
    invoice = client.post(f"{docs}/{quote}/convert").json()["invoice_id"]
    _slow_after(monkeypatch, crm_billing, "create_journal_entry")
    answers = _together(*[lambda: client.post(f"{docs}/{invoice}/credit-note")] * 2)
    assert sorted(r.status_code for r in answers) == [200, 400], [r.text[:200] for r in answers]
    assert _count(cid, JournalEntry, CommercialDoc) == [2, 3]


def test_a_double_click_books_a_customer_payment_once(client, dossier, monkeypatch):
    cid, fy = dossier
    docs, quote = _quote(client, cid, fy)
    invoice = client.post(f"{docs}/{quote}/convert").json()["invoice_id"]
    with SessionLocal() as db:
        amount = db.get(CommercialDoc, invoice).amount_ttc
        tx = BankTransaction(
            company_id=cid, source_channel="CSV", external_id="VIR-1", dedup_hash="vir-1", label="VIR DUPONT", suggested_account="411000",
            booking_date=date.fromisoformat(fy["end_date"]), amount_cents=round(amount * 100))
        db.add(tx)
        db.commit()
        tx_id = tx.id
    _slow_after(monkeypatch, banking, "apply_lettrage")
    body = {"fiscal_year_id": fy["id"], "items": [{"tx_id": tx_id, "target_account": "411000", "matched_doc_id": invoice}]}
    answers = _together(*[lambda: client.post(f"/api/companies/{cid}/banking/transactions/book-batch", json=body)] * 2)
    assert [r.status_code for r in answers] == [200, 200], [r.text[:200] for r in answers]
    assert _count(cid, JournalEntry) == [2]  # la facture et un seul règlement
    with SessionLocal() as db:
        assert db.get(BankTransaction, tx_id).reconciled


def test_an_assistant_cannot_change_an_archived_dossier(client, dossier):
    cid, fy = dossier
    post_entry(client, cid, fy["id"], fy["start_date"], [("606100", 100), ("512000", -100)])
    with StarletteClient(build_http_app(BASE), base_url=BASE) as http:
        mcp = McpSession(http, _create_pat(client, name="Révision", scopes=["lecture", "revision", "saisie"])["token"])
        year = {"company_id": cid, "fiscal_year_id": fy["id"]}
        with SessionLocal() as db:
            ok, _ = mcp.call("dossier_revision", **year)
            cycle = db.query(RevisionCycle.id).filter_by(company_id=cid).first()[0]
        changes = [
            ("annoter_compte", {**year, "compte": "512000", "note": "Rapproché", "statut": "REVISE"}),
            ("mettre_a_jour_cycle_revision", {"company_id": cid, "cycle_id": cycle, "statut": "REVISE", "commentaire": "Vu"}),
            ("ajouter_note_dossier", {"company_id": cid, "note": "À rappeler"}),
        ]
        assert client.post(f"/api/companies/{cid}/archive").status_code == 200

        def state():
            with SessionLocal() as db:
                return {
                    m.class_.__name__: [tuple(r) for r in db.execute(m.local_table.select().where(m.local_table.c.company_id == cid))]
                    for m in Base.registry.mappers if "company_id" in m.local_table.c and m.class_ not in _STILL_WRITTEN
                } | {"notes": db.get(Company, cid).internal_notes}

        before = state()
        for tool, args in changes:
            ok, text = mcp.call(tool, **args)
            assert not ok and "lecture seule" in text, (tool, text)
        assert state() == before
        assert mcp.call("dossier_revision", **year)[0]
        assert client.post(f"/api/companies/{cid}/unarchive").status_code == 200
        for tool, args in changes:
            assert mcp.call(tool, **args)[0], tool


def test_every_screen_of_a_dossier_archived_early_still_opens(client, dossier):
    """Certains écrans créent leurs réglages par défaut à la première ouverture : l'archivage ne doit pas les bloquer."""
    cid, fy = dossier
    assert client.post(f"/api/companies/{cid}/archive").status_code == 200
    opened, blocked = 0, []
    for path, methods in client.get("/openapi.json").json()["paths"].items():
        wanted = {p["name"] for p in methods.get("get", {}).get("parameters", []) if p.get("required")}
        if "get" not in methods or not path.startswith("/api/companies/{company_id}") or not wanted <= {"company_id", "fiscal_year_id"}:
            continue
        res = client.get(path.format(company_id=cid, fiscal_year_id=fy["id"]), params={"fiscal_year_id": fy["id"]})
        opened += res.status_code == 200
        if res.status_code == 409 or res.status_code >= 500:
            blocked.append((path, res.status_code, res.text[:150]))
    assert blocked == [] and opened >= 50, (opened, blocked)


def test_default_rows_do_not_let_another_change_through(client, dossier):
    cid, _ = dossier
    assert client.post(f"/api/companies/{cid}/archive").status_code == 200
    with SessionLocal() as db:
        db.query(Account).filter_by(company_id=cid).first().label = "modifié"
        with pytest.raises(HTTPException) as refused:
            with upkeep(db):
                pass
        assert refused.value.status_code == 409
        db.rollback()
        db.query(Account).filter_by(company_id=cid).first().label = "modifié"
        with pytest.raises(HTTPException):
            db.commit()


def test_the_application_starts_with_the_moved_files_of_an_archived_dossier(client, dossier):
    cid, fy = dossier
    sent = client.post(f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy['id']}&folder=ANNUEL&category=FACTURE", files={"file": ("p.txt", b"piece")})
    assert sent.status_code == 200, sent.text
    with SessionLocal() as db:
        doc = db.query(GedDocument).filter_by(company_id=cid).one()
        right = doc.file_path
        doc.file_path = "/ancien/poste/dossiers/x/ged/" + right.split("/")[-1]
        db.commit()
    assert client.post(f"/api/companies/{cid}/archive").status_code == 200
    with TestClient(app) as restarted:
        assert restarted.get("/api/health").status_code == 200
    with SessionLocal() as db:
        assert db.query(GedDocument).filter_by(company_id=cid).one().file_path == right


def test_no_declaration_leaves_an_archived_dossier_but_its_receipts_arrive(client, dossier, monkeypatch):
    cid, fy = dossier
    body = {"company_id": cid, "fiscal_year_id": fy["id"], "flow_type": "TDFC", "simulate_outcome": "SUBMITTED"}
    with SessionLocal() as db:
        db.add(EdiTransmission(company_id=cid, fiscal_year_id=fy["id"], millesime=2025, procedure="EDI-TDFC", form_type="LIASSE", period_label="2025", status="ENVOYE"))
        db.commit()
    assert client.post(f"/api/companies/{cid}/archive").status_code == 200

    def leaves(*_a, **_k):
        raise AssertionError("une déclaration allait partir")

    monkeypatch.setattr(edi_gateway, "get_edi_provider", leaves)
    monkeypatch.setattr(edi_edificas, "resolve_edi_adapter", leaves)
    for path in ("/api/edi/submit", "/api/edi-edificas/send"):
        res = client.post(path, json=body)
        assert res.status_code == 409 and "lecture seule" in res.json()["detail"], (path, res.text)
    with SessionLocal() as db:
        db.query(EdiTransmission).filter_by(company_id=cid).one().status = "ACCEPTE"
        db.commit()
        db.delete(db.query(EdiTransmission).filter_by(company_id=cid).one())
        with pytest.raises(HTTPException):
            db.commit()


def test_a_declaration_sent_while_the_dossier_is_being_archived_is_recorded(client, dossier, monkeypatch):
    cid, fy = dossier
    real = edi_gateway.get_edi_provider

    def archived_meanwhile(mode):
        provider = real(mode)
        send = provider.submit

        def submit(pivot):
            result = send(pivot)
            assert client.post(f"/api/companies/{cid}/archive").status_code == 200
            return result

        monkeypatch.setattr(provider, "submit", submit)
        return provider

    monkeypatch.setattr(edi_gateway, "get_edi_provider", archived_meanwhile)
    res = client.post("/api/edi/submit", json={"company_id": cid, "fiscal_year_id": fy["id"], "simulate_outcome": "SUBMITTED"})
    assert res.status_code == 200, res.text
    assert _count(cid, EdiTransmission) == [1]


def test_the_mac_read_me_names_no_version():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "packaging/macos/README_INSTALL.txt").read_text(encoding="utf-8")
    assert not re.search(r"\d+\.\d+\.\d+", text)
