"""Temps passés : saisie, taux, rentabilité, droits du mode serveur et sauvegarde."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.auth.middleware import ServerAuthMiddleware
from app.auth.service import COOKIE_NAME, create_account, open_session, set_dossiers
from app.database import SessionLocal
from app.main import app
from app.models import CommercialDoc, ThirdParty, TimeEntry, TimeSettings, TimeUserRate
from helpers import new_company

DAY = "2025-03-10"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def clean(client):
    yield
    with SessionLocal() as db:
        for model in (TimeEntry, TimeSettings, TimeUserRate):
            db.query(model).delete()
        db.commit()


@pytest.fixture
def user_id(client):
    return client.get("/api/time/options").json()["users"][0]["id"]


def _time(company_id, user_id=None, minutes=60, **fields):
    mission = "TENUE" if company_id else "FORMATION"
    return {"company_id": company_id, "user_id": user_id, "work_date": DAY, "minutes": minutes, "mission": mission, **fields}


def _add(client, *args, **fields):
    r = client.post("/api/time/entries", json=_time(*args, **fields))
    assert r.status_code == 200, r.text
    return r.json()


def _settings(client, **fields):
    r = client.put("/api/time/settings", json={"default_rate": 100, **fields})
    assert r.status_code == 200, r.text
    return r.json()


def _invoice(cabinet, client_company, amount, doc_type="FACTURE", siret_only=False):
    """Facture du cabinet à un client qui a son dossier dans l'application."""
    with SessionLocal() as db:
        ids = {"siret": client_company["siren"] + "00011"} if siret_only else {"siren": client_company["siren"]}
        code = f"C{client_company['id']}"
        party = db.query(ThirdParty).filter_by(company_id=cabinet["id"], party_type="CLIENT", code_aux=code).first()
        if party is None:
            party = ThirdParty(company_id=cabinet["id"], party_type="CLIENT", code_aux=code, name=client_company["name"], **ids)
            db.add(party)
            db.flush()
        db.add(CommercialDoc(
            company_id=cabinet["id"], fiscal_year_id=cabinet["fiscal_years"][0]["id"], third_party_id=party.id, doc_type=doc_type,
            doc_number=f"{doc_type}-{amount}", issue_date=date(2025, 3, 31), due_date=date(2025, 4, 30), amount_ht=amount, amount_tva=0, amount_ttc=amount,
        ))
        db.commit()
        return party.id


def test_entry_life_cycle(client, user_id):
    company = new_company(client)
    entry = _add(client, company["id"], user_id, 90, comment="  Saisie des achats ")
    assert (entry["minutes"], entry["comment"], entry["billable"], entry["value"]) == (90, "Saisie des achats", True, 195.0)
    internal = _add(client, None, user_id, 30)
    assert internal["billable"] is False and internal["company_name"] == "Temps interne"

    url = f"/api/time/entries?date_from={DAY}&date_to={DAY}"
    assert [e["id"] for e in client.get(url).json()] == [entry["id"], internal["id"]]
    assert [e["id"] for e in client.get(f"{url}&company_id={company['id']}").json()] == [entry["id"]]
    r = client.put(f"/api/time/entries/{entry['id']}", json=_time(company["id"], user_id, 45, mission="TVA", billable=False))
    assert (r.json()["minutes"], r.json()["mission_label"], r.json()["billable"]) == (45, "Déclarations de TVA", False)
    assert client.delete(f"/api/time/entries/{entry['id']}").status_code == 200
    assert client.delete(f"/api/time/entries/{entry['id']}").status_code == 404


def test_refused_entries(client, user_id):
    cid = new_company(client)["id"]
    post = lambda **f: client.post("/api/time/entries", json={**_time(cid, user_id), **f}).status_code  # noqa: E731
    assert post(minutes=0) == 422 and post(minutes=1441) == 422
    assert post(work_date=(date.today() + timedelta(days=3)).isoformat()) == 400
    assert post(mission="FORMATION") == 400 and post(company_id=None) == 400  # mission interne et mission client
    assert post(company_id=999999) == 404 and post(user_id=999999) == 404 and post(user_id=None) == 400
    assert post(minutes=1000) == 200
    assert post(minutes=441) == 400 and post(minutes=440) == 200  # 24 h par jour au plus


def test_new_rate_applies_to_the_past_only_on_request(client, user_id):
    cid = new_company(client)["id"]
    _settings(client, user_rates={str(user_id): 80})
    old = _add(client, cid, user_id)
    assert old["value"] == 80
    read = lambda: client.get(f"/api/time/entries?date_from={DAY}&date_to={DAY}").json()[0]["value"]  # noqa: E731
    _settings(client, user_rates={str(user_id): 90})
    assert read() == 80
    client.put(f"/api/time/entries/{old['id']}", json=_time(cid, user_id, 120))
    assert read() == 160
    _settings(client, user_rates={str(user_id): 90}, apply_from="2025-03-11")
    assert read() == 160
    _settings(client, user_rates={str(user_id): None}, apply_from=DAY)
    assert read() == 200
    assert client.put("/api/time/settings", json={"default_rate": 100, "user_rates": {str(user_id): -1}}).status_code == 400


def test_profitability_uses_entered_time_and_cabinet_invoices(client, user_id):
    cabinet, a, b, c = (new_company(client, name=n) for n in ("Cabinet", "Client A", "Client B", "Client C"))
    fy = cabinet["fiscal_years"][0]["id"]
    party_a, party_b = _invoice(cabinet, a, 1000, siret_only=True), _invoice(cabinet, b, 500)
    _invoice(cabinet, a, 200, "AVOIR")
    _add(client, a["id"], user_id, 120)
    _add(client, a["id"], user_id, 60, billable=False)
    _add(client, c["id"], user_id, 60)
    _add(client, None, user_id, 30)
    _add(client, cabinet["id"], user_id, 30)  # le cabinet tient ses propres comptes : temps interne
    _add(client, a["id"], user_id, 60, work_date="2024-12-31")  # hors exercice

    dashboard = f"/api/companies/{cabinet['id']}/crm/dashboard?fiscal_year_id={fy}"
    before = client.get(dashboard).json()
    assert before["temps"]["motif"] == "CABINET_A_CHOISIR" and before["indicateurs"]["minutes"] is None

    _settings(client, cabinet_dossier_id=cabinet["id"], apply_from="2024-01-01")
    crm = client.get(dashboard).json()
    assert (crm["indicateurs"]["minutes"], crm["indicateurs"]["valeur_temps"]) == (240, 400.0)
    assert crm["indicateurs"]["taux_marge"] == round((1300 - 400) / 1300 * 100, 1)
    by_client = {r["client_id"]: r for r in crm["rentabilite"]}
    assert (by_client[party_a]["honoraires"], by_client[party_a]["minutes"], by_client[party_a]["marge_pct"]) == (800, 180, 62.5)
    assert (by_client[party_b]["minutes"], by_client[party_b]["marge_pct"]) == (0, None)  # pas de temps, pas de marge
    assert crm["temps"]["sans_client"] == ["Client C"]
    assert crm["par_mois"][2]["valeur_temps"] == 400.0
    # Dans un autre dossier, les tiers ne sont pas les clients du cabinet
    other = client.get(f"/api/companies/{a['id']}/crm/dashboard").json()
    assert other["temps"]["motif"] == "AUTRE_DOSSIER" and other["indicateurs"]["taux_marge"] is None

    report = client.get("/api/time/report?date_from=2025-01-01&date_to=2025-12-31").json()
    lines = {r["company_name"]: r for r in report["by_dossier"]}
    assert set(lines) == {"Client A", "Client B", "Client C"}
    assert (lines["Client A"]["fees"], lines["Client A"]["billable_minutes"], lines["Client A"]["margin_pct"]) == (800, 120, 62.5)
    assert (lines["Client B"]["minutes"], lines["Client B"]["margin_pct"]) == (0, None)
    assert (report["total"]["minutes"], report["internal"]["minutes"], report["by_user"][0]["client_minutes"]) == (300, 60, 240)


def test_without_cabinet_file_fees_come_from_the_client_file(client, user_id):
    from app.models import Company

    company = new_company(client, name="Client au forfait")
    with SessionLocal() as db:
        db.get(Company, company["id"]).mission_fee_annual = 3650
        db.commit()
    _add(client, company["id"], user_id, 60)
    report = client.get("/api/time/report?date_from=2025-03-01&date_to=2025-03-31").json()
    line = next(r for r in report["by_dossier"] if r["company_id"] == company["id"])
    assert report["cabinet_dossier_id"] is None and (line["fees"], line["margin_pct"]) == (310, round((310 - 130) / 310 * 100, 1))
    for start, end, fee in (("2024-01-01", "2024-12-31", 3650), ("2024-01-01", "2025-12-31", 7300)):  # 2024 est bissextile
        report = client.get(f"/api/time/report?date_from={start}&date_to={end}").json()
        assert next(r for r in report["by_dossier"] if r["company_id"] == company["id"])["fees"] == fee


def test_collaborator_sees_only_own_time(client, user_id):
    mine, other = new_company(client), new_company(client)
    _add(client, mine["id"], user_id)
    _settings(client, cabinet_dossier_id=mine["id"])
    with SessionLocal() as db:
        account = create_account(db, username="tom.temps", full_name="Tom", email="", role="COLLABORATEUR", password="un secret assez long", must_change=False)
        set_dossiers(db, account.id, all_dossiers=False, company_ids=[mine["id"]])
        db.commit()
        token, tom = open_session(db, account, "127.0.0.1", "test"), account.id
    web = TestClient(ServerAuthMiddleware(app), cookies={COOKIE_NAME: token}, raise_server_exceptions=False)
    colleague = client.get(f"/api/time/entries?date_from={DAY}&date_to={DAY}").json()[0]

    options = web.get("/api/time/options").json()
    assert options["can_manage"] is False and [u["id"] for u in options["users"]] == [tom]
    own = _add(web, mine["id"])
    assert own["user_id"] == tom and own["value"] is None
    _add(web, None)
    assert web.post("/api/time/entries", json=_time(mine["id"], user_id)).status_code == 403
    assert web.post("/api/time/entries", json=_time(other["id"])).status_code == 404
    seen = web.get(f"/api/time/entries?date_from={DAY}&date_to={DAY}&user_id={user_id}").json()
    assert {e["user_id"] for e in seen} == {tom}
    assert web.put(f"/api/time/entries/{colleague['id']}", json=_time(mine["id"])).status_code == 404
    assert web.delete(f"/api/time/entries/{colleague['id']}").status_code == 404
    assert web.get("/api/time/report").status_code == 403 and web.get("/api/time/settings").status_code == 403
    assert web.put("/api/time/settings", json={"default_rate": 1}).status_code == 403
    crm = web.get(f"/api/companies/{mine['id']}/crm/dashboard").json()
    assert crm["temps"]["motif"] == "RESERVE" and crm["indicateurs"]["valeur_temps"] is None


def test_archived_file_is_frozen_and_backup_keeps_time(client, user_id):
    company = new_company(client)
    entry = _add(client, company["id"], user_id, 75)
    archive = client.post(f"/api/companies/{company['id']}/archive")
    assert archive.status_code == 200
    assert client.delete(f"/api/time/entries/{entry['id']}").status_code == 409
    assert client.post("/api/time/entries", json=_time(company["id"], user_id)).status_code == 409
    _settings(client, apply_from="2025-01-01")
    with SessionLocal() as db:
        from app.services.dossier_backup import DOSSIER_TABLES_SPEC, _select_table_rows

        assert db.get(TimeEntry, entry["id"]).hourly_rate == 130  # un dossier archivé n'est pas revalorisé
        spec = next(s for s in DOSSIER_TABLES_SPEC if s.name == "time_entries")
        assert [r["minutes"] for r in _select_table_rows(db, spec, company["id"], [], [])] == [75]
