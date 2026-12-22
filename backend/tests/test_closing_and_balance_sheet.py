"""Bilan complet, clôture d'un exercice décalé, à-nouveaux par tiers et affectation du résultat."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.pcg_data import PCG_2025_ACCOUNTS
from app.services.accounting import balance_sheet_group
from helpers import balances, new_company, post_entry


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _bilan(client, cid, fy_id):
    return client.get(f"/api/companies/{cid}/financial-statements?fiscal_year_id={fy_id}").json()["bilan"]


def test_every_balance_sheet_account_has_a_section():
    chart = [num for num, _l, cls, *_ in PCG_2025_ACCOUNTS if cls in (1, 2, 3, 4, 5)]
    assert [n for n in chart if balance_sheet_group(n) is None] == []
    # Tous les comptes possibles à trois chiffres, même absents du plan livré
    assert [n for n in range(100, 600) if balance_sheet_group(str(n)) is None] == []
    assert balance_sheet_group("606100") is None


def test_balance_sheet_balances_whatever_the_account(client):
    """Un mouvement sur n'importe quel compte de bilan, dans un sens ou dans l'autre, laisse le bilan équilibré."""
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    amount = 1.0
    lines, total = [], 0.0
    for n in range(100, 600):
        amount = round(amount + 1.37, 2)
        signed = amount if n % 2 else -amount
        lines.append((f"{n}000", signed))
        total = round(total + signed, 2)
    lines.append(("471000", -total))
    post_entry(client, cid, fy_id, "2025-05-05", lines)
    bilan = _bilan(client, cid, fy_id)
    assert abs(bilan["ecart_equilibre"]) < 0.01
    assert bilan["comptes_non_classes"] == []


def test_depreciations_reduce_the_right_assets(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fy_id, "2025-01-05", [("411000", 1200.0, "C1"), ("706000", -1200.0)])
    post_entry(client, cid, fy_id, "2025-01-06", [("261000", 3000.0), ("101000", -3000.0)])
    post_entry(client, cid, fy_id, "2025-12-31", [("681740", 500.0), ("491000", -500.0)])
    post_entry(client, cid, fy_id, "2025-12-31", [("686620", 400.0), ("296100", -400.0)])
    bilan = _bilan(client, cid, fy_id)
    assert bilan["ecart_equilibre"] == 0
    assert bilan["actif"]["creances_clients"] == 700.0
    assert bilan["actif"]["immobilisations_financieres"] == {"brut": 3000.0, "amort": 400.0, "net": 2600.0}
    assert client.get(f"/api/companies/{cid}/fiscal-years/{fy_id}/pre-close").json()["can_close"] is True


def test_overdraft_is_not_netted_with_another_bank(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fy_id, "2025-01-05", [("512000", 1000.0), ("101000", -1000.0)])
    post_entry(client, cid, fy_id, "2025-01-05", [("606000", 300.0), ("512100", -300.0)])
    bilan = _bilan(client, cid, fy_id)
    assert bilan["actif"]["disponibilites"] == 1000.0 and bilan["passif"]["concours_bancaires"] == 300.0


def test_shifted_year_is_followed_by_the_next_twelve_months(client):
    company = new_company(client, legal_form="SAS", capital_social=5000.0, initial_millesime=2030)
    cid = company["id"]
    fy_id = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "Exercice 2024-2025", "millesime": 2025, "start_date": "2024-07-01", "end_date": "2025-06-30"},
    ).json()["id"]
    # L'exercice 2030 vide, ouvert à la création, n'est pas la suite : il est recalé au 01/07/2025
    post_entry(client, cid, fy_id, "2024-07-01", [("512000", 5000.0), ("101000", -5000.0)])
    post_entry(client, cid, fy_id, "2024-09-10", [("411000", 7000.0, "DUPONT"), ("706000", -7000.0)])
    post_entry(client, cid, fy_id, "2024-09-11", [("411000", 3000.0, "MARTIN"), ("706000", -3000.0)])

    pre = client.get(f"/api/companies/{cid}/fiscal-years/{fy_id}/pre-close").json()
    assert (pre["next_start_date"], pre["next_end_date"]) == ("2025-07-01", "2026-06-30")
    closed = client.post(f"/api/companies/{cid}/fiscal-years/{fy_id}/close")
    assert closed.status_code == 200, closed.text
    res = closed.json()
    assert (res["next_start_date"], res["next_end_date"]) == ("2025-07-01", "2026-06-30")
    next_id = res["next_fiscal_year_id"]

    # Une seule écriture sur N+1 : les à-nouveaux, avec le détail par client et sans affectation automatique
    entries = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={next_id}").json()
    entries = entries if isinstance(entries, list) else entries["items"]
    assert [e["journal_code"] for e in entries] == ["AN"]
    clients = {l["comp_aux_num"]: l["debit"] for l in entries[0]["lines"] if l["account_num"] == "411000"}
    assert clients == {"DUPONT": 7000.0, "MARTIN": 3000.0}
    assert balances(client, cid, next_id)["120000"] == -10000.0

    url = f"/api/companies/{cid}/fiscal-years/{fy_id}/allocate-result"
    too_much = client.post(url, json={"assembly_date": "2025-11-20", "dividendes_amount": 9600})
    assert too_much.status_code == 400 and "9500.00" in too_much.json()["detail"]
    assert client.post(url, json={"assembly_date": "2025-06-30"}).status_code == 400  # pendant l'exercice clôturé
    done = client.post(url, json={"assembly_date": "2025-11-20", "dividendes_amount": 4000})
    assert done.status_code == 200, done.text
    # Réserve légale plafonnée à 10 % de 5 000 €
    assert (done.json()["reserve_legale"], done.json()["report_a_nouveau"]) == (500.0, 5500.0)
    soldes = balances(client, cid, next_id)
    assert (soldes["120000"], soldes["106100"], soldes["457000"], soldes["110000"]) == (0.0, -500.0, -4000.0, -5500.0)
    assert client.post(url, json={"assembly_date": "2025-11-21"}).status_code == 400  # une seule fois


def test_loss_goes_to_debit_carry_forward_then_is_absorbed(client):
    company = new_company(client, legal_form="SARL", capital_social=1000.0)
    cid, fy1 = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fy1, "2025-02-01", [("606000", 800.0), ("512000", -800.0)])
    fy2 = client.post(f"/api/companies/{cid}/fiscal-years/{fy1}/close").json()["next_fiscal_year_id"]
    loss = client.post(f"/api/companies/{cid}/fiscal-years/{fy1}/allocate-result", json={"assembly_date": "2026-05-10"})
    assert loss.json()["report_a_nouveau"] == -800.0
    post_entry(client, cid, fy2, "2026-06-01", [("512000", 2000.0), ("706000", -2000.0)])
    assert client.post(f"/api/companies/{cid}/fiscal-years/{fy2}/close").status_code == 200
    gain = client.post(f"/api/companies/{cid}/fiscal-years/{fy2}/allocate-result", json={"assembly_date": "2027-05-10"}).json()
    # 2 000 - 800 de pertes = 1 200 ; 5 % en réserve légale ; le reste à reporter
    assert gain["reserve_legale"] == 60.0
    fy3 = next(f["id"] for f in client.get(f"/api/companies/{cid}").json()["fiscal_years"] if f["millesime"] == 2027)
    soldes = balances(client, cid, fy3)
    assert (soldes["119000"], soldes["110000"], soldes["106100"]) == (0.0, -1140.0, -60.0)


def test_openings_already_present_are_not_counted_twice(client):
    company = new_company(client)
    cid, fy1 = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fy1, "2025-01-02", [("512000", 900.0), ("101000", -900.0)])
    fy2 = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "Exercice 2026", "millesime": 2026, "start_date": "2026-01-01", "end_date": "2026-12-31"},
    ).json()["id"]
    post_entry(client, cid, fy2, "2026-01-01", [("512000", 700.0), ("101000", -700.0)], journal_code="AN")
    assert client.post(f"/api/companies/{cid}/fiscal-years/{fy1}/close").status_code == 200
    assert balances(client, cid, fy2) == {"512000": 900.0, "101000": -900.0}


def test_closing_refuses_a_gap_with_the_next_year(client):
    company = new_company(client)
    cid, fy1 = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fy1, "2025-01-02", [("512000", 900.0), ("101000", -900.0)])
    fy2 = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "Exercice 2026", "millesime": 2026, "start_date": "2026-04-01", "end_date": "2027-03-31"},
    ).json()["id"]
    post_entry(client, cid, fy2, "2026-05-01", [("606000", 10.0), ("512000", -10.0)])
    res = client.post(f"/api/companies/{cid}/fiscal-years/{fy1}/close")
    assert res.status_code == 400 and "01/04/2026" in res.json()["detail"]
    entries = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy1}").json()
    entries = entries if isinstance(entries, list) else entries["items"]
    assert all(e["status"] != "VALIDE" for e in entries)  # rien n'a été scellé
    overlap = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "X", "millesime": 2027, "start_date": "2027-01-01", "end_date": "2027-12-31"},
    )
    assert overlap.status_code == 400


def test_opening_balances_already_entered_in_ran_are_not_doubled(client):
    company = new_company(client)
    cid, fy1 = company["id"], company["fiscal_years"][0]["id"]
    fy2 = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "Exercice 2026", "millesime": 2026, "start_date": "2026-01-01", "end_date": "2026-12-31"},
    ).json()["id"]
    post_entry(client, cid, fy1, "2025-01-05", [("512000", 1000.0), ("101000", -1000.0)])
    assert client.post(f"/api/companies/{cid}/journals", json={"code": "RAN", "label": "Report à nouveau", "journal_type": "AN"}).status_code == 200
    post_entry(client, cid, fy2, "2026-01-01", [("512000", 1000.0), ("101000", -1000.0)], journal_code="RAN")
    assert client.post(f"/api/companies/{cid}/fiscal-years/{fy1}/close").status_code == 200
    assert balances(client, cid, fy2) == {"512000": 1000.0, "101000": -1000.0}


def test_double_click_allocates_the_result_once(client):
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fy_id, "2025-09-10", [("512000", 1000.0), ("706000", -1000.0)])
    assert client.post(f"/api/companies/{cid}/fiscal-years/{fy_id}/close").status_code == 200
    url = f"/api/companies/{cid}/fiscal-years/{fy_id}/allocate-result"
    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda _: client.post(url, json={"assembly_date": "2026-06-20"}).status_code, range(6)))
    assert sorted(codes) == [200] + [400] * 5
