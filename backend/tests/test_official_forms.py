"""Liasse sur les imprimés officiels : édition de l'exercice, équilibre des cases, montants écrits, anciennes corrections."""
import io
import json
import random
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import text

from app import migrations
from app.cerfa_editions import OFFICIAL_EDITIONS, edition_for_year, form_edition, natural_edition
from app.database import SessionLocal, engine
from app.main import app
from app.millesime_schemas import build_default_tables_schema
from app.models import Company, TaxFormAdjustment
from app.services.cerfa_officiel import has_official_form
from app.services.liasse import LiasseBuilderService
from app.services.liasse_engine import evaluate_liasse_from_millesime
from app.services.plaquette_cerfa import form_start_pages
from app.services.tax_forms import compute_all_tax_forms

from helpers import new_company, post_entry

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize("closing, system, edition", [
    (date(2025, 12, 31), "IS", 2026),
    (date(2025, 6, 30), "IS", 2025),
    (date(2025, 6, 30), "IR", 2026),
    (date(2025, 12, 31), "IR", 2026),
])
def test_edition_follows_the_filing_campaign(closing, system, edition):
    assert natural_edition(closing, system) == edition


def test_unpublished_edition_is_marked():
    status = {y: edition_for_year(date(y, 12, 31), "IS", y)["status"] for y in (2022, 2023, 2025, 2026)}
    assert status == {2022: "ANCIENNE", 2023: "OFFICIELLE", 2025: "OFFICIELLE", 2026: "PROVISOIRE"}
    assert edition_for_year(date(2025, 12, 31), "IS", 2025, millesime=2024)["edition"] == 2025
    assert form_edition({"millesime": 2024}) == 2025


@pytest.mark.parametrize("edition", OFFICIAL_EDITIONS)
def test_every_edition_balances_and_places_its_boxes(edition):
    rng = random.Random(edition)
    accounts = ["101000", "106100", "164000", "213500", "281350", "218300", "281830", "371000", "401000", "411000", "419100", "421000",
                "445660", "486000", "487000", "601000", "603700", "613000", "641000", "661000", "671000", "681100", "695000",
                "707000", "706000", "713000", "741000", "758000", "761000", "771000", "781000"]
    balance, total = [], 0.0
    for account in accounts:
        amount = round(rng.uniform(100, 9000), 2)
        amount = amount if account[0] in "26" or account[:2] in ("37", "41") else -amount
        amount = -abs(amount) if account.startswith(("28", "419")) else amount
        balance.append({"account_num": account, "debit": max(amount, 0), "credit": max(-amount, 0)})
        total += amount
    balance.append({"account_num": "512000", "debit": max(-total, 0), "credit": max(total, 0)})
    schema = build_default_tables_schema()
    result = evaluate_liasse_from_millesime({"tables_schema": schema, "anc_2022_06_active": True, "form_edition": edition}, balance)
    assert [r["code"] for r in result["validation_results"] if not r["ok"]] == []
    values = result["values"]
    assert values["2050-SD"]["CO_NET"] == pytest.approx(values["2051-SD"]["EE"]) and values["2050-SD"]["CO_NET"] > 0
    assert values["2033-A-SD"]["110_NET"] == pytest.approx(values["2033-A-SD"]["180"])

    forms = json.loads((ROOT / f"backend/app/cerfa_forms/positions-{edition}.json").read_text(encoding="utf-8"))["forms"]
    printed = len(PdfReader(ROOT / f"backend/app/cerfa_forms/liasse-{edition}.pdf").pages)
    for code, spec in forms.items():
        assert has_official_form(code, edition) and spec["zones"]
        assert max(spec["pages"]) < printed


def _pdf(client, cid, fid, codes):
    res = client.get(f"/api/companies/{cid}/plaquette/pdf", params={"fiscal_year_id": fid, "codes": ",".join(codes)})
    assert res.status_code == 200, res.text
    pages = json.loads(res.headers["X-Form-Pages"])
    assert pages == form_start_pages(res.content)
    return [p.extract_text() for p in PdfReader(io.BytesIO(res.content)).pages], pages


def test_amounts_are_written_on_the_official_pages(client):
    company = new_company(client, name="Menuiserie du Port", tax_regime="REEL_NORMAL", tax_system="IS")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fid, "2025-03-10", [("512000", 87654.0), ("706000", -87654.0)])
    texts, pages = _pdf(client, cid, fid, ["2065-SD", "2050-SD", "2052-SD"])
    assert list(pages) == ["2065-SD", "2050-SD", "2052-SD"]
    assert "2026" in texts[0] and "Menuiserie du Port".upper() in texts[0].upper()
    for code in ("2050-SD", "2052-SD"):
        assert "87 654" in texts[pages[code] - 1].replace("\u202f", " ").replace("\xa0", " ")
    assert not any("provisoire" in t for t in texts)
    catalog = client.get(f"/api/companies/{cid}/plaquette/catalog", params={"fiscal_year_id": fid}).json()
    assert catalog["form_edition"]["status"] == "OFFICIELLE" and catalog["set_aside_overrides"] == []


@pytest.mark.parametrize("regime, table, boxes", [
    ("REEL_SIMPLIFIE", "2033-B-SD", ("370", "372")),
    ("REEL_NORMAL", "2058-A-SD", ("XN", "XO")),
])
def test_income_tax_businesses_file_the_2031(client, regime, table, boxes):
    company = new_company(client, tax_regime=regime, tax_system="IR", legal_form="SNC")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    people = [{"name": f"Associé {i}", "role": "Gérant" if i == 0 else "", "shares_pct": 50 if i == 0 else 10} for i in range(6)]
    with SessionLocal() as db:
        db.get(Company, cid).associates_json = json.dumps(people)
        db.add(TaxFormAdjustment(company_id=cid, fiscal_year_id=fid, deficits_anterieurs=5000))
        db.commit()
        post_entry(client, cid, fid, "2025-03-10", [("512000", 20000.0), ("706000", -20000.0)])
        pivot, report, _c, _f = LiasseBuilderService().build_from_company_db(db, cid, fid)
        slip = compute_all_tax_forms(db, cid, fid)
    assert report["is_valid"] and "2031-SD" in pivot.forms and "2065-SD" not in pivot.forms
    own = pivot.forms["2031-SD"]
    # À l'IR, le déficit antérieur ne s'impute pas dans l'entreprise
    assert own["310"] == own["L4B"] == pivot.forms[table][boxes[0]] == slip["resultat_fiscal"] == 20000
    assert own["312"] == own["L4D"] == pivot.forms[table][boxes[1]] == 0

    texts, pages = _pdf(client, cid, fid, ["2031-SD", table])
    assert pages[table] == 4  # 2031, 2031 bis, puis une 2031 bis pour le sixième associé
    assert "Associé 0" in texts[1] and "10 000" in texts[1] and "Associé 5" in texts[2] and "2 000" in texts[2]


@pytest.mark.parametrize("small_owner, turnover, reduced, tax", [
    (True, 100_000.0, 42_500.0, 20_750.0),
    (False, 100_000.0, 0.0, 25_000.0),
    (True, 10_000_001.0, 0.0, 2_500_000.25),
])
def test_form_2065_splits_the_tax_like_the_payment_slip(client, small_owner, turnover, reduced, tax):
    company = new_company(client, tax_regime="REEL_NORMAL", tax_system="IS")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    if not small_owner:
        with engine.begin() as conn:
            conn.execute(text("UPDATE companies SET reduced_rate_capital = 0 WHERE id = :c"), {"c": cid})
    post_entry(client, cid, fid, "2025-03-10", [("512000", turnover), ("706000", -turnover)])
    with SessionLocal() as db:
        box = {z: LiasseBuilderService().get_zone_breakdown_from_db(db, cid, fid, "2065-SD", z)["effective_value"] for z in ("302", "315")}
        _pivot, report, _c, _f = LiasseBuilderService().build_from_company_db(db, cid, fid)
        form = {z["zone_code"]: z["effective_value"] for f in report["forms_ui"] if f["form_code"] == "2065-SD" for z in f["fields"]}
        slip = compute_all_tax_forms(db, cid, fid)["is_calc"]
    assert box == {"302": reduced, "315": tax} == {z: form[z] for z in box}
    assert (slip["tranche_reduite_15"], slip["total_is"]) == (reduced, tax)


def test_every_page_says_when_the_edition_is_provisional(client):
    company = new_company(client, initial_millesime=2026, tax_regime="REEL_SIMPLIFIE", tax_system="IS")
    texts, _ = _pdf(client, company["id"], company["fiscal_years"][0]["id"], ["2065-SD", "2033-A-SD"])
    assert all("provisoire" in t and "2027" in t for t in texts)


def test_correction_on_a_box_that_changed_meaning_is_set_aside(client):
    company = new_company(client, tax_regime="REEL_NORMAL", tax_system="IS")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fid, "2025-03-10", [("512000", 1000.0), ("706000", -1000.0)])
    with engine.begin() as conn:
        for form, zone in (("2050-SD", "AB"), ("2050-SD", "BX"), ("2067-SD", "A1")):
            conn.execute(
                text("INSERT INTO liasse_zone_overrides (company_id, fiscal_year_id, millesime, form_code, zone_code, override_value, reason)"
                     " VALUES (:c, :f, 2025, :form, :zone, '777', 'Avant')"),
                {"c": cid, "f": fid, "form": form, "zone": zone},
            )
        migrations._v7_official_liasse_zones(conn)
    with engine.connect() as conn:
        zones = {r[0] for r in conn.execute(text("SELECT zone_code FROM liasse_zone_overrides WHERE company_id = :c"), {"c": cid})}
    assert zones == {"ANCIEN:AB", "BX", "A1"}

    params = {"company_id": cid, "fiscal_year_id": fid}
    assert "ANCIEN:AB" not in client.get("/api/edi/overrides", params=params).text
    url = f"/api/companies/{cid}/plaquette/catalog"
    (old,) = client.get(url, params={"fiscal_year_id": fid}).json()["set_aside_overrides"]
    assert (old["form_code"], old["former_zone"], old["value"]) == ("2050-SD", "AB", "777")
    dropped = client.delete("/api/edi/overrides", params={**params, "form_code": "2050-SD", "zone_code": old["zone_code"], "millesime": 2025})
    assert dropped.status_code == 200
    assert client.get(url, params={"fiscal_year_id": fid}).json()["set_aside_overrides"] == []


def test_installers_carry_the_official_forms():
    for spec in ("packaging/macos/zlcompta-backend.spec", "packaging/windows/zlcompta-windows.spec"):
        assert '"app/cerfa_forms"' in (ROOT / spec).read_text(encoding="utf-8")
