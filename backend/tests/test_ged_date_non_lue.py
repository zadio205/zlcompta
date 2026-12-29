"""Une date que la GED n'a pas lue reste vide : elle n'est remplacée ni par la date du jour ni par la fin de l'exercice."""
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Company, FiscalYear
from app.services import ai_agent, ocr_engine
from app.services.ai_workflows import simulate_ged_batch_proposal
from app.services.cii import CiiInvoice
from app.services.ocr_engine import extract_invoice_with_free_ocr

from helpers import new_company

YEAR = 2025
INVOICE = "Scierie du Nord\nSIREN 552 100 554\nFacture N° F-2041\n{date}\nTotal HT 1 840,00 EUR\nTVA 20 % 368,00 EUR\nTotal TTC 2 208,00 EUR"
UNREADABLE = INVOICE.format(date="Date de facture 0310312025").encode()
READABLE = INVOICE.format(date="Date de facture : 03/03/2025").encode()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def company(client):
    return new_company(client, name="Menuiserie Lafarge", initial_millesime=YEAR)


@pytest.fixture()
def root(company):
    return f"/api/companies/{company['id']}"


def _year(company):
    return next(y for y in company["fiscal_years"] if y["millesime"] == YEAR)["id"]


def _drop(client, root, company, content, name="facture.txt"):
    res = client.post(f"{root}/v3/ged/upload", files={"file": (name, content, "text/plain")},
                      data={"fiscal_year_id": _year(company), "folder": "ANNUEL", "category": "ACHATS"})
    assert res.status_code == 200, res.text
    return res.json()


def _book(client, root, company, *items):
    res = client.post(f"{root}/v3/ged/book-batch", json={"fiscal_year_id": _year(company), "items": list(items)})
    assert res.status_code == 200, res.text
    return res.json()


def test_an_unread_date_stays_empty(client, company, root):
    read = _drop(client, root, company, UNREADABLE)["ocr_data"]
    assert (read["issue_date"], read["invoice_number"], read["amount_ttc"]) == ("", "F-2041", 2208.0)


def test_a_read_date_is_kept(client, company, root):
    assert _drop(client, root, company, READABLE)["ocr_data"]["issue_date"] == "2025-03-03"


def test_an_electronic_invoice_without_date_has_none(monkeypatch):
    undated = CiiInvoice(number="F-2041", amount_ht=Decimal(1840), amount_tva=Decimal(368), amount_ttc=Decimal(2208))
    monkeypatch.setattr(ocr_engine, "parse_cii", lambda _: undated)
    assert extract_invoice_with_free_ocr(b"<rsm:CrossIndustryInvoice/>", "facture.xml")["issue_date"] == ""


@pytest.mark.parametrize("sent", [{}, {"issue_date": ""}, {"issue_date": "non lue"}])
def test_a_document_without_date_is_not_booked(client, company, root, sent):
    doc = _drop(client, root, company, UNREADABLE)
    answer = _book(client, root, company, {"doc_id": doc["id"], **sent})
    assert (answer["booked_count"], answer["skipped_count"]) == (0, 1)
    result = answer["results"][0]
    assert result["status"] == "ERROR" and result["filename"] == "facture.txt" and "date" in result["detail"].lower()
    waiting = client.get(f"{root}/v3/ged").json()[0]
    assert waiting["linked_entry_id"] is None and waiting["ocr_data"]["issue_date"] == ""


def test_the_others_of_the_batch_are_booked(client, company, root):
    undated = _drop(client, root, company, UNREADABLE)
    dated = _drop(client, root, company, READABLE.replace(b"F-2041", b"F-2042"), "autre.txt")
    answer = _book(client, root, company, {"doc_id": undated["id"]}, {"doc_id": dated["id"]})
    assert (answer["booked_count"], answer["skipped_count"]) == (1, 1)


def test_the_date_typed_by_the_user_is_booked(client, company, root):
    doc = _drop(client, root, company, UNREADABLE)
    assert _book(client, root, company, {"doc_id": doc["id"], "issue_date": "2025-03-03"})["booked_count"] == 1
    entry = next(e for e in client.get(f"{root}/entries", params={"fiscal_year_id": _year(company)}).json() if e["piece_ref"] == "F-2041")
    assert entry["ecriture_date"] == entry["piece_date"] == "2025-03-03"


def test_the_assistant_sets_it_aside(client, company, root):
    _drop(client, root, company, UNREADABLE)
    with SessionLocal() as db:
        found = simulate_ged_batch_proposal(db, db.get(Company, company["id"]), db.get(FiscalYear, _year(company)))
    assert (found["ready_count"], found["incomplete_count"]) == (0, 1)
    assert "date" in found["incomplete_preview"][0]["reason"].lower()


@pytest.mark.parametrize("answered, kept", [("non trouvée", None), ("03/03/2025", "2025-03-03"), ("2025-03-03", "2025-03-03")])
def test_the_ai_only_gives_a_real_date(monkeypatch, answered, kept):
    local = SimpleNamespace(use_ai_for_ocr=True, provider_type="ollama", api_key_encrypted="", base_url="http://127.0.0.1:9", model_name="essai")
    monkeypatch.setattr(ai_agent, "get_or_create_ai_config", lambda db: local)
    monkeypatch.setattr(ai_agent, "_missing_consent", lambda *a: False)
    monkeypatch.setattr(ai_agent, "_completion_simple", lambda *a, **k: json.dumps({"supplier_name": "Scierie du Nord", "issue_date": answered}))
    read = ai_agent.refine_invoice_ocr_with_ai(None, "FACTURE", {})
    assert read["supplier_name"] == "Scierie du Nord" and read.get("issue_date") == kept
