"""Annuaire des SIE : proposition par code postal, changements de code et fermetures, choix du dossier, imprimés remplis."""
import io
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.main import app
from app.services import sie
from app.services.sie import list_tax_offices, tax_office

from helpers import new_company, post_entry

BEFORE, AFTER = date(2026, 12, 23), date(2027, 1, 4)


def _period(code, start, end=""):
    return {"from": start, "to": end, "code": code, "name": f"SIE {code}", "address": ["1 RUE A", "59000 VILLE"], "email": "", "phone": ""}


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def small_directory(monkeypatch):
    offices = {
        "renamed": [_period("5910400", "2026-10-26", "2026-12-31"), _period("5900800", "2027-01-01")],
        "closing": [_period("3500401", "2024-10-16", "2026-12-31")],
    }
    monkeypatch.setattr(sie, "_directory", lambda: {"updated": "2026-12-23", "offices": offices, "postcodes": {"59000": ["closing", "renamed"]}})


def test_an_office_keeps_its_identity_when_its_code_changes(small_directory):
    assert [tax_office("renamed", day)["code"] for day in (BEFORE, date(2026, 12, 31), date(2027, 1, 1))] == ["5910400", "5910400", "5900800"]
    assert tax_office("renamed", BEFORE)["closes_on"] == ""


def test_a_closing_office_comes_last_then_disappears(small_directory):
    assert list_tax_offices("59000", BEFORE)["suggested"] == ["renamed", "closing"]
    assert tax_office("closing", BEFORE)["closes_on"] == "2026-12-31"
    assert tax_office("closing", AFTER) is None and tax_office("", AFTER) is None
    assert list_tax_offices(" 59000 ", AFTER)["suggested"] == ["renamed"]
    assert list_tax_offices("00000", AFTER)["suggested"] == []


def test_every_office_can_be_printed():
    directory = json.loads(sie.DIRECTORY.read_text(encoding="utf-8"))
    for periods in directory["offices"].values():
        for p in periods:
            assert len(p["code"]) == 7 and p["name"].startswith("SIE ") and 2 <= len(p["address"]) <= 4
    assert {i for found in directory["postcodes"].values() for i in found} <= set(directory["offices"])


def test_the_chosen_office_is_saved_and_printed(client):
    company = new_company(client)
    cid, fy = company["id"], company["fiscal_years"][0]["id"]
    office = client.get(f"/api/companies/{cid}/tax-offices?postal_code=97400").json()
    chosen = next(o for o in office["offices"] if o["id"] == office["suggested"][0])
    url = f"/api/companies/{cid}"
    assert client.put(url, json={"sie_id": "inconnu"}).status_code == 400
    saved = client.put(url, json={"sie_id": chosen["id"], "tax_file_number": "123456", "tax_file_key": "78"}).json()
    assert (saved["sie_name"], saved["tax_file_number"]) == (chosen["name"], "123456")

    post_entry(client, cid, fy, "2025-03-10", [("411000", 1200), ("706000", -1000), ("445710", -200)])
    pdf = client.get(f"/api/companies/{cid}/edi/tva/pdf?fiscal_year_id={fy}&period_code=2025-03")
    assert pdf.status_code == 200, pdf.text
    text = PdfReader(io.BytesIO(pdf.content)).pages[0].extract_text()
    assert chosen["address"][-1].startswith("97")
    for expected in (chosen["code"], chosen["name"], *chosen["address"], "123456", "78"):
        assert expected in text

    assert client.put(url, json={"sie_id": "", "sie_name": ""}).json()["sie_id"] == ""
