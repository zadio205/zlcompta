"""Listes lues page par page, ancienneté des factures comptée depuis leur échéance, qualification des cessions."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import CommercialDoc, FixedAsset, ThirdParty
from app.services.assets import _qualify_2059a

from helpers import new_company, post_entry


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def dossier(client):
    c = new_company(client)
    cid, fy = c["id"], c["fiscal_years"][0]["id"]
    for n in range(1, 13):
        post_entry(client, cid, fy, f"2025-{n:02d}-05", [("411000", 120.0, "C1"), ("706000", -100.0), ("445710", -20.0)], piece_ref=f"V{n}", label="Prestation été" if n == 7 else "Vente", journal_code="VE")
    post_entry(client, cid, fy, "2025-03-20", [("622600", 1000.5), ("401000", -1000.5, "F1")], piece_ref="HONO_1", label="Honoraires", journal_code="AC")
    return cid, fy


def _page(client, dossier, **params):
    res = client.get(f"/api/companies/{dossier[0]}/entries/page", params={"fiscal_year_id": dossier[1], **params})
    assert res.status_code == 200, res.text
    return res.json()


def test_a_page_carries_only_what_is_shown_but_all_the_totals(client, dossier):
    everything = client.get(f"/api/companies/{dossier[0]}/entries", params={"fiscal_year_id": dossier[1]}).json()
    page = _page(client, dossier, limit=5)
    assert page["entries"] == everything[:5]
    assert (page["total"], page["year_total"], page["year_open"], len(page["open_ids"])) == (13, 13, 13, 13)
    assert page["by_journal"] == {"VE": 12, "AC": 1} and page["months"][0] == "2025-12" and len(page["months"]) == 12
    assert _page(client, dossier, limit=100)["entries"] == everything


@pytest.mark.parametrize("filters, count", [
    ({"journal_code": "AC"}, 1), ({"month": "2025-03"}, 2), ({"status": "VALIDE"}, 0), ({"status": "OUVERTE"}, 13),
    ({"search": "ete"}, 1), ({"search": "ÉTÉ"}, 1), ({"search": "honoraires"}, 1), ({"search": "f1"}, 1), ({"search": "1 000,50"}, 1),
    ({"search": "1000.5"}, 1), ({"search": "622600"}, 1), ({"search": "hono_"}, 1), ({"search": "V%"}, 0), ({"search": "V_"}, 0), ({"search": "\\"}, 0),
    ({"search": "c1", "month": "2025-02", "journal_code": "VE"}, 1),
])
def test_filters_and_search(client, dossier, filters, count):
    page = _page(client, dossier, **filters)
    assert page["total"] == len(page["entries"]) == count and page["year_total"] == 13


def test_usual_accounts_come_from_the_latest_entry(client, dossier):
    usual = client.get(f"/api/companies/{dossier[0]}/entries/usual-accounts", params={"fiscal_year_id": dossier[1]}).json()
    assert usual["C1"][0]["account_num"] == "706000" and usual["C1"][0]["piece_ref"] == "V12"
    assert [u["account_num"] for u in usual["F1"]] == ["622600"]


def test_a_shortened_ledger_keeps_the_real_balances(client, dossier):
    def read(**params):
        rows = client.get(f"/api/companies/{dossier[0]}/general-ledger", params={"fiscal_year_id": dossier[1], **params}).json()
        return {a["account_num"]: a for a in rows}

    whole, short = read(), read(rows_per_account=3)
    assert set(whole) == set(short)
    for num, acc in short.items():
        assert acc["movements"] == whole[num]["movements"][:3] and acc["movement_count"] == len(whole[num]["movements"])
        assert acc["solde_final"] == whole[num]["solde_final"]
    assert set(read(search="6226")) == {"622600"}
    assert read(search="v12")["411000"]["movement_count"] == 1


def _aging(client, cid, fy, side):
    data = client.get(f"/api/companies/{cid}/auxiliary-balance?fiscal_year_id={fy}").json()
    assert data["ref_date"] == "2025-12-31"
    return {r["code_aux"]: r for r in data[side]}


def test_a_debt_ages_from_its_due_date(client):
    c = new_company(client)
    cid, fy = c["id"], c["fiscal_years"][0]["id"]
    with SessionLocal() as db:
        db.add_all([
            ThirdParty(company_id=cid, party_type="CLIENT", code_aux="LENT", name="Lent", payment_terms_days=60),
            ThirdParty(company_id=cid, party_type="CLIENT", code_aux="COMPTANT", name="Comptant", payment_terms_days=0),
        ])
        db.commit()
    sale = lambda code, day, **kw: post_entry(client, cid, fy, day, [("411000", 120.0, code), ("706000", -100.0), ("445710", -20.0)], **kw)
    sale("LENT", "2025-11-15")       # 60 jours : pas échue
    sale("COMPTANT", "2025-12-21")   # 10 jours de retard
    sale("INCONNU", "2025-11-15")    # 30 jours par défaut : 16 jours de retard
    linked = sale("LIEE", "2025-12-01")
    with SessionLocal() as db:
        party = db.query(ThirdParty).filter_by(company_id=cid, code_aux="LENT").one()
        db.add(CommercialDoc(company_id=cid, fiscal_year_id=fy, third_party_id=party.id, doc_type="FACTURE", doc_number="F1", issue_date=date(2025, 12, 1), due_date=date(2025, 12, 5), amount_ht=100, amount_tva=20, amount_ttc=120, linked_entry_id=linked["id"]))
        db.commit()
    post_entry(client, cid, fy, "2025-12-11", [("512000", 50.0), ("411000", -50.0, "AVANCE")])
    post_entry(client, cid, fy, "2025-01-01", [("411000", 80.0, "ANCIEN"), ("471000", -80.0)], journal_code="AN")
    post_entry(client, cid, fy, "2025-10-01", [("606100", 100.0), ("401000", -100.0, "FOUR")])

    clients = _aging(client, cid, fy, "clients")
    assert clients["LENT"]["non_echu"] == 120
    assert clients["COMPTANT"]["d0_30"] == clients["INCONNU"]["d0_30"] == clients["LIEE"]["d0_30"] == 120
    assert clients["AVANCE"]["d0_30"] == -50 and clients["ANCIEN"]["d90_plus"] == 80
    assert _aging(client, cid, fy, "suppliers")["FOUR"]["d61_90"] == 100  # échue le 31 octobre


@pytest.mark.parametrize("system, account, bought, sold, result, depreciated, short, long", [
    ("IR", "211000", date(2020, 1, 1), date(2025, 6, 1), -500, 0, 0, -500),     # terrain, plus de deux ans
    ("IR", "211000", date(2024, 1, 1), date(2025, 6, 1), -500, 0, -500, 0),     # moins de deux ans
    ("IR", "218300", date(2020, 1, 1), date(2025, 6, 1), -500, 900, -500, 0),   # amortissable : toujours court terme
    ("IR", "211000", date(2020, 1, 1), date(2025, 6, 1), 500, 0, 0, 500),
    ("IR", "218300", date(2020, 1, 1), date(2025, 6, 1), 500, 200, 200, 300),
    ("IR", "211000", date(2023, 6, 1), date(2025, 6, 1), 500, 0, 0, 500),       # deux ans jour pour jour
    ("IR", "211000", date(2023, 6, 2), date(2025, 6, 1), 500, 0, 500, 0),
    ("IR", "211000", date(2024, 2, 29), date(2026, 2, 28), 500, 0, 500, 0),
    ("IS", "211000", date(2020, 1, 1), date(2025, 6, 1), -500, 0, -500, 0),
])
def test_disposal_results_are_split_as_the_tax_code_says(system, account, bought, sold, result, depreciated, short, long):
    asset = FixedAsset(asset_account=account, method="LINEAIRE", acquisition_date=bought, disposal_date=sold)
    q = _qualify_2059a(system, asset, result, depreciated)
    assert (q["pv_court_terme"], q["pv_long_terme"]) == (short, long)
