"""TVA : une seule source de calcul, par période, par taux et par territoire."""
import pytest
from fastapi.testclient import TestClient

from app.main import app

from helpers import new_company, post_entry


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _declaration(client, cid, fy_id, period, exigibilite="DEBITS"):
    res = client.get(f"/api/companies/{cid}/edi/tva?fiscal_year_id={fy_id}&period_code={period}&exigibilite={exigibilite}")
    assert res.status_code == 200, res.text
    body = res.json()
    return body, {l["code"]: l for l in body["lines"]}


def _sale(client, cid, fy_id, day, ht, rate, party="C1", **fields):
    tva = round(ht * rate / 100, 2)
    return post_entry(
        client, cid, fy_id, day, [("411000", round(ht + tva, 2), party), ("706000", -ht), ("445710", -tva)], journal_code="VE", **fields
    )


@pytest.fixture(scope="module")
def reunion(client):
    company = new_company(client, postal_code="97410", tva_regime="CA3_MENSUEL")
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    _sale(client, cid, fy_id, "2025-01-15", 1000.0, 8.5)
    _sale(client, cid, fy_id, "2025-02-10", 2000.0, 8.5)
    _sale(client, cid, fy_id, "2025-02-11", 500.0, 2.1)
    post_entry(client, cid, fy_id, "2025-02-20", [("606000", 100.0), ("445660", 8.5), ("401000", -108.5, "F1")], journal_code="AC")
    return cid, fy_id


def test_each_month_only_declares_its_own_operations(client, reunion):
    cid, fy_id = reunion
    january, lines = _declaration(client, cid, fy_id, "M01")
    assert january["tva_a_payer"] == 85.0
    assert (lines["10"]["base"], lines["10"]["amount"]) == (1000.0, 85.0)
    assert "08" not in lines  # pas de 20 % à La Réunion
    february, lines = _declaration(client, cid, fy_id, "M02")
    assert (lines["10"]["amount"], lines["11"]["amount"], lines["20"]["amount"]) == (170, 11, 9)  # à l'euro, comme sur l'imprimé
    assert february["tva_a_payer"] == 172.0
    assert _declaration(client, cid, fy_id, "M03")[0]["tva_a_payer"] == 0


def test_every_screen_gives_the_same_vat(client, reunion):
    from app.database import SessionLocal
    from app.services.edi.edificas_builder import EdificasBuilderService

    cid, fy_id = reunion
    for period in ("ANNUEL", "M02", "T1"):
        edi, _ = _declaration(client, cid, fy_id, period)
        totals = client.get(f"/api/companies/{cid}/v3/revision/tva/periodic?fiscal_year_id={fy_id}&period_code={period}").json()["totals"]
        with SessionLocal() as db:
            built = EdificasBuilderService().build_tva_edi(db, cid, fy_id, validate=False, period_code=period)
        assert totals["tva_nette_a_payer"] == edi["tva_a_payer"] == built["amount_due"]
        assert totals["tva_collectee"] == edi["tva_collectee"] == pytest.approx(built["zones"]["GH"], abs=1)  # le fichier est à l'euro
    cadrage = client.get(f"/api/companies/{cid}/v3/revision/tva/cadrage?fiscal_year_id={fy_id}").json()
    assert cadrage["tva_collectee_total"] == _declaration(client, cid, fy_id, "ANNUEL")[0]["tva_collectee"] == 265.5
    assert cadrage["ecart_collectee"] == 0


def test_edificas_file_uses_the_overseas_lines(client, reunion):
    from app.database import SessionLocal
    from app.services.edi.edificas_builder import EdificasBuilderService

    cid, fy_id = reunion
    with SessionLocal() as db:
        zones = EdificasBuilderService().build_tva_edi(db, cid, fy_id, validate=False, period_code="M02")["zones"]
    assert (zones["FM"], zones["GM"], zones["FN"], zones["GN"]) == (2000, 170, 500, 11)
    assert zones["GH"] == 181 and zones["KE"] == 172
    assert "FP" not in zones


def test_booking_the_settlement_changes_neither_the_return_nor_later_months(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fy_id, "2025-01-05", [("606000", 1000.0), ("445660", 200.0), ("401000", -1200.0, "F")], journal_code="AC")
    _sale(client, cid, fy_id, "2025-02-05", 3000.0, 20)
    od = client.post(
        f"/api/companies/{cid}/v3/revision/tva/generate-od",
        json={"fiscal_year_id": fy_id, "mode": "CA3", "od_date": "2025-01-31", "period_label": "01/2025"},
    )
    assert od.status_code == 200, od.text
    january, _ = _declaration(client, cid, fy_id, "M01")
    assert january["credit_tva"] == 200.0
    # Le crédit de janvier est reporté en février, dont la vente n'a pas été liquidée d'avance
    february, lines = _declaration(client, cid, fy_id, "M02")
    assert lines["22"]["amount"] == 200.0 and february["tva_a_payer"] == 400.0


def test_months_of_a_shifted_year(client):
    company = new_company(client, initial_millesime=2030)
    cid = company["id"]
    fy_id = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "2024-2025", "millesime": 2025, "start_date": "2024-07-01", "end_date": "2025-06-30"},
    ).json()["id"]
    _sale(client, cid, fy_id, "2024-09-05", 100.0, 20)
    _sale(client, cid, fy_id, "2025-03-05", 200.0, 20)
    assert _declaration(client, cid, fy_id, "M09")[0]["tva_a_payer"] == 20.0
    assert _declaration(client, cid, fy_id, "T1")[0]["tva_a_payer"] == 40.0
    assert _declaration(client, cid, fy_id, "2025-03")[0]["tva_a_payer"] == 40.0
    assert client.get(f"/api/companies/{cid}/edi/tva?fiscal_year_id={fy_id}&period_code=2025-09").status_code == 400


def test_cash_basis_follows_payment_dates(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    invoice = _sale(client, cid, fy_id, "2025-01-10", 1000.0, 20, party="DUPONT")
    _sale(client, cid, fy_id, "2025-01-12", 400.0, 20, party="JAMAIS")
    pay1 = post_entry(client, cid, fy_id, "2025-02-15", [("512000", 600.0), ("411000", -600.0, "DUPONT")], journal_code="BQ")
    pay2 = post_entry(client, cid, fy_id, "2025-03-15", [("512000", 600.0), ("411000", -600.0, "DUPONT")], journal_code="BQ")

    before, _ = _declaration(client, cid, fy_id, "M02", "ENCAISSEMENTS")
    assert before["tva_collectee"] == 0 and "600,00" in before["warnings"][0]  # signalé tant que ce n'est pas lettré

    ids = [l["id"] for e in (invoice, pay1, pay2) for l in e["lines"] if l["account_num"] == "411000"]
    assert client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": ids}).status_code == 200
    by_month = {m: _declaration(client, cid, fy_id, m, "ENCAISSEMENTS")[0]["tva_collectee"] for m in ("M01", "M02", "M03", "M04")}
    assert by_month == {"M01": 0, "M02": 100.0, "M03": 100.0, "M04": 0}
    assert _declaration(client, cid, fy_id, "M01")[0]["tva_collectee"] == 280.0  # sur les débits


def test_cash_basis_counts_last_year_invoice_when_paid(client):
    company = new_company(client)
    cid, fy1 = company["id"], company["fiscal_years"][0]["id"]
    fy2 = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "Exercice 2026", "millesime": 2026, "start_date": "2026-01-01", "end_date": "2026-12-31"},
    ).json()["id"]
    invoice = _sale(client, cid, fy1, "2025-12-20", 1000.0, 20)
    pay = post_entry(client, cid, fy2, "2026-01-10", [("512000", 1200.0), ("411000", -1200.0, "C1")], journal_code="BQ")
    ids = [l["id"] for e in (invoice, pay) for l in e["lines"] if l["account_num"] == "411000"]
    assert client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": ids}).status_code == 200
    assert _declaration(client, cid, fy1, "M12", "ENCAISSEMENTS")[0]["tva_collectee"] == 0
    assert _declaration(client, cid, fy2, "M01", "ENCAISSEMENTS")[0]["tva_collectee"] == 200.0


def test_intra_community_purchase_is_neutral(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    post_entry(
        client, cid, fy_id, "2025-05-05",
        [("607000", 1000.0), ("445662", 200.0), ("445200", -200.0), ("401000", -1000.0, "EU")], journal_code="AC",
    )
    body, lines = _declaration(client, cid, fy_id, "M05")
    assert body["tva_a_payer"] == 0 and body["credit_tva"] == 0
    assert (lines["B2"]["amount"], lines["17"]["amount"], lines["A1"]["amount"]) == (1000.0, 200.0, 0.0)


def _letter(client, cid, *entries):
    ids = [l["id"] for e in entries for l in e["lines"] if l["account_num"] == "411000"]
    res = client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": ids})
    assert res.status_code == 200, res.text


def test_cash_basis_splits_a_sale_with_a_deposit(client):
    """Acompte et solde dans la même écriture : chaque part est déclarée à sa date de règlement."""
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    sale = post_entry(
        client, cid, fy_id, "2025-01-10",
        [("512000", 300.0), ("411000", 900.0, "C1"), ("706000", -1000.0), ("445710", -200.0)], journal_code="VE",
    )
    assert _declaration(client, cid, fy_id, "M01", "ENCAISSEMENTS")[0]["tva_collectee"] == 50.0
    pay = post_entry(client, cid, fy_id, "2025-03-15", [("512000", 900.0), ("411000", -900.0, "C1")], journal_code="BQ")
    _letter(client, cid, sale, pay)
    by_month = {m: _declaration(client, cid, fy_id, m, "ENCAISSEMENTS")[0]["tva_collectee"] for m in ("M01", "M02", "M03")}
    assert by_month == {"M01": 50.0, "M02": 0, "M03": 150.0}


def test_cash_basis_deducts_a_credit_note_when_refunded(client):
    """Facture réglée à moitié, avoir total, remboursement : tout dans un même lettrage."""
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    sale = _sale(client, cid, fy_id, "2025-01-10", 1000.0, 20)
    pay = post_entry(client, cid, fy_id, "2025-02-15", [("512000", 600.0), ("411000", -600.0, "C1")], journal_code="BQ")
    credit = post_entry(
        client, cid, fy_id, "2025-03-10", [("706000", 1000.0), ("445710", 200.0), ("411000", -1200.0, "C1")], journal_code="VE",
    )
    refund = post_entry(client, cid, fy_id, "2025-04-10", [("411000", 600.0, "C1"), ("512000", -600.0)], journal_code="BQ")
    _letter(client, cid, sale, pay, credit, refund)
    by_month = {m: _declaration(client, cid, fy_id, m, "ENCAISSEMENTS")[0]["tva_collectee"] for m in ("M02", "M03", "M04")}
    assert by_month == {"M02": 100.0, "M03": 0, "M04": -100.0}


def test_cash_basis_with_two_receivable_lines_on_one_invoice(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    sale = post_entry(
        client, cid, fy_id, "2025-01-10",
        [("411000", 600.0, "C1"), ("411000", 600.0, "C1"), ("706000", -1000.0), ("445710", -200.0)], journal_code="VE",
    )
    pay = post_entry(client, cid, fy_id, "2025-02-15", [("512000", 1200.0), ("411000", -1200.0, "C1")], journal_code="BQ")
    _letter(client, cid, sale, pay)
    assert _declaration(client, cid, fy_id, "M02", "ENCAISSEMENTS")[0]["tva_collectee"] == 200.0


def test_cash_basis_finds_a_receipt_booked_without_customer(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    sale = _sale(client, cid, fy_id, "2025-01-10", 1000.0, 20, party="DUPONT")
    pay = post_entry(client, cid, fy_id, "2025-02-15", [("512000", 1200.0), ("411000", -1200.0)], journal_code="BQ")
    _letter(client, cid, sale, pay)
    assert _declaration(client, cid, fy_id, "M02", "ENCAISSEMENTS")[0]["tva_collectee"] == 200.0


def test_asset_disposal_is_due_at_delivery_on_cash_basis(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    payload = {
        "fiscal_year_id": fy_id, "journal_code": "OD", "ecriture_date": "2025-04-10", "piece_ref": "CES", "label": "Cession",
        "lines": [
            {"account_num": "462000", "line_label": "Créance", "debit": 1200.0, "credit": 0.0},
            {"account_num": "757000", "line_label": "Prix", "debit": 0.0, "credit": 1000.0, "tva_rate": 20.0},
            {"account_num": "445710", "line_label": "TVA", "debit": 0.0, "credit": 200.0, "tva_rate": 20.0},
        ],
    }
    assert client.post(f"/api/companies/{cid}/entries", json=payload).status_code == 200
    post_entry(client, cid, fy_id, "2025-06-10", [("512000", 1200.0), ("462000", -1200.0)], journal_code="BQ")
    by_month = {m: _declaration(client, cid, fy_id, m, "ENCAISSEMENTS")[0]["tva_collectee"] for m in ("M04", "M06")}
    assert by_month == {"M04": 200.0, "M06": 0}
