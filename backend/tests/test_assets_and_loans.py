"""Amortissements, cessions et intérêts courus : montants vérifiés à la main."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import FixedAsset
from app.services.assets import build_asset_multiyear_plan

from helpers import balances, new_company, post_entry


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _asset(client, cid, **fields):
    payload = {"name": "Machine", "acquisition_date": "2025-04-01", "acquisition_value": 12000.0, "useful_life_years": 5, **fields}
    res = client.post(f"/api/companies/{cid}/continuous/assets", json=payload)
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _run(client, cid, fy_id):
    res = client.post(f"/api/companies/{cid}/continuous/run-depreciation?fiscal_year_id={fy_id}")
    assert res.status_code == 200, res.text
    return res.json()


def test_depreciation_is_booked_once_and_completed_by_new_assets(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    _asset(client, cid)  # 12 000 / 5 ans, 9 mois sur 12 : 1 800
    assert _run(client, cid, fy_id)["total_depreciation"] == 1800.0
    assert _run(client, cid, fy_id)["created"] is False
    _asset(client, cid, name="Bureau", acquisition_date="2025-01-01", acquisition_value=1000.0)
    assert _run(client, cid, fy_id)["total_depreciation"] == 200.0
    assert balances(client, cid, fy_id)["281830"] == -2000.0


def test_depreciation_already_entered_by_hand_is_not_doubled(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    _asset(client, cid)
    post_entry(client, cid, fy_id, "2025-12-31", [("681120", 1800.0), ("281830", -1800.0)])
    assert _run(client, cid, fy_id)["created"] is False


def test_fully_depreciated_asset_gives_nothing(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    _asset(client, cid, acquisition_date="2015-01-01", acquisition_value=3000.0, useful_life_years=3)
    assert _run(client, cid, fy_id)["created"] is False
    row = client.get(f"/api/companies/{cid}/assets/full?fiscal_year_id={fy_id}").json()["inventory"][0]
    assert (row["dotation_exercice"], row["cumul_amortissements"], row["vnc"]) == (0.0, 3000.0, 0.0)


def test_declining_balance_is_booked_as_such(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    # 5 ans : 20 % x 1,75 = 35 %
    _asset(client, cid, acquisition_date="2025-01-01", acquisition_value=10000.0, method="DEGRESSIF")
    assert _run(client, cid, fy_id)["total_depreciation"] == 3500.0


@pytest.mark.parametrize("method", ["LINEAIRE", "DEGRESSIF", "DEROGATOIRE"])
@pytest.mark.parametrize("closing_month", [3, 6, 12])
@pytest.mark.parametrize("day", [date(2024, 2, 29), date(2025, 1, 1), date(2025, 7, 31), date(2025, 12, 31)])
def test_plan_ends_exactly_at_the_depreciable_base(method, closing_month, day):
    asset = FixedAsset(acquisition_date=day, acquisition_value=9999.99, residual_value=500.0, useful_life_years=7, method=method)
    plan = build_asset_multiyear_plan(asset, closing_month)
    assert round(sum(r["dotation_economique"] for r in plan), 2) == 9499.99
    assert round(sum(r["dotation_fiscale"] for r in plan), 2) == 9499.99
    assert all(r["dotation_economique"] >= 0 for r in plan)
    assert plan[-1]["cumul_derogatoire"] == 0


def test_derogatory_gap_goes_to_145(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    _asset(client, cid, acquisition_date="2025-01-01", acquisition_value=10000.0, method="DEROGATOIRE")
    _run(client, cid, fy_id)
    soldes = balances(client, cid, fy_id)
    assert (soldes["281830"], soldes["145000"], soldes["687250"]) == (-2000.0, -1500.0, 1500.0)
    assert _run(client, cid, fy_id)["created"] is False


@pytest.mark.parametrize("year_already_booked", [False, True])
def test_disposal_depreciates_until_the_exit_date_with_the_local_vat(client, year_already_booked):
    company = new_company(client, postal_code="97400")
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    # Acheté le 01/01/2023, vendu le 30/06/2025 : 2,5 ans sur 5, soit 6 000 amortis dont 1 200 en 2025
    asset_id = _asset(client, cid, acquisition_date="2023-01-01")
    post_entry(client, cid, fy_id, "2025-01-01", [("218300", 12000.0), ("281830", -4800.0), ("101000", -7200.0)], journal_code="AN")
    if year_already_booked:
        assert _run(client, cid, fy_id)["total_depreciation"] == 2400.0
    res = client.post(
        f"/api/companies/{cid}/assets/{asset_id}/dispose",
        json={"fiscal_year_id": fy_id, "disposal_date": "2025-06-30", "disposal_price": 6500.0},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["vnc"], body["plus_moins_value"], body["tva_rate"], body["tva"]) == (6000.0, 500.0, 8.5, 552.5)
    soldes = balances(client, cid, fy_id)
    assert (soldes["218300"], soldes["281830"], soldes["681120"]) == (0.0, 0.0, 1200.0)
    assert (soldes["657000"], soldes["757000"], soldes["462000"], soldes["445710"]) == (6000.0, -6500.0, 7052.5, -552.5)
    assert _run(client, cid, fy_id)["created"] is False


def test_disposal_outside_the_year_is_refused(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    asset_id = _asset(client, cid)
    for day in ("2024-12-31", "2026-01-01", "2025-03-31"):
        res = client.post(f"/api/companies/{cid}/assets/{asset_id}/dispose", json={"fiscal_year_id": fy_id, "disposal_date": day})
        assert res.status_code == 400, day


def test_accrued_interest_follows_the_schedule_and_is_booked_once(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    # 12 000 à 12 % sur 12 mois, échéances le 16 : au 31/12, 15 jours courus sur les 31 de l'échéance du 16/01/2026
    loan = client.post(
        f"/api/companies/{cid}/v3/loans",
        json={"name": "Prêt", "lender": "Banque", "principal": 12000, "annual_rate": 12, "duration_months": 12, "start_date": "2025-08-16"},
    ).json()
    overview = client.get(f"/api/companies/{cid}/v3/loans?fiscal_year_id={fy_id}").json()["loans"][0]
    january = next(r for r in overview["schedule"] if r["due_date"] == "2026-01-16")
    expected = round(january["interest_part"] * 15 / 31, 2)
    assert overview["icne_estimated"] == expected
    url = f"/api/companies/{cid}/v3/loans/{loan['id']}/book-icne?fiscal_year_id={fy_id}"
    first = client.post(url)
    assert first.status_code == 200 and first.json()["icne"] == expected
    assert client.post(url).status_code >= 400
    assert balances(client, cid, fy_id)["168840"] == -expected


def test_no_accrued_interest_before_the_loan_starts(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    client.post(
        f"/api/companies/{cid}/v3/loans",
        json={"name": "Futur", "lender": "Banque", "principal": 12000, "annual_rate": 12, "duration_months": 12, "start_date": "2026-01-10"},
    )
    assert client.get(f"/api/companies/{cid}/v3/loans?fiscal_year_id={fy_id}").json()["loans"][0]["icne_estimated"] == 0
