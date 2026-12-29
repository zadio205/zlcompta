"""Droits par dossier : un collaborateur restreint ne lit ni ne modifie les autres dossiers, quelle que soit la route."""
import re

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func

from app.auth.context import CurrentUser, current_user_var
from app.auth.middleware import ServerAuthMiddleware
from app.auth.service import COOKIE_NAME, create_account, open_session, set_dossiers
from app.database import Base, SessionLocal
from app.main import app
from app.models import (
    Company, DossierAccess, EdiTransmission, EntryLine, FiscalYear, JournalEntry, LocalUser, ThirdParty,
)
from helpers import new_company

SECRET = "CONFIDENTIEL-B"


def _entry(client, company, label):
    r = client.post(f"/api/companies/{company['id']}/entries", json={
        "fiscal_year_id": company["fiscal_years"][0]["id"], "journal_code": "OD", "piece_ref": label, "label": label,
        "ecriture_date": f"{company['fiscal_years'][0]['millesime']}-06-15",
        "lines": [
            {"account_num": "606400", "line_label": label, "debit": 120, "credit": 0},
            {"account_num": "401000", "line_label": label, "debit": 0, "credit": 120},
        ],
    })
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def world():
    """Deux dossiers remplis, et un collaborateur qui n'a droit qu'au premier."""
    with TestClient(app) as client:
        mine, other = new_company(client), new_company(client)
        ids = {"mine_entry": _entry(client, mine, "Visible"), "other_entry": _entry(client, other, SECRET)}
    with SessionLocal() as db:
        b = db.get(Company, other["id"])
        b.name, b.internal_notes = SECRET, SECRET
        db.add(ThirdParty(company_id=b.id, party_type="CLIENT", code_aux="CSECRET", name=SECRET))
        tx = EdiTransmission(company_id=b.id, millesime=2025, edifact_payload=SECRET, dgfip_message=SECRET, edi_content=SECRET)
        db.add(tx)
        db.flush()
        ids["other_tx"] = tx.id
        user = create_account(
            db, username="lea.col", full_name="Léa", email="", role="COLLABORATEUR", password="un secret assez long", must_change=False
        )
        set_dossiers(db, user.id, all_dossiers=False, company_ids=[mine["id"]])
        db.commit()
        token = open_session(db, user, "127.0.0.1", "test")
        ids["user"] = user.id
    guarded = TestClient(ServerAuthMiddleware(app), cookies={COOKIE_NAME: token}, raise_server_exceptions=False)
    yield {"client": guarded, "mine": mine, "other": other, **ids}


@pytest.fixture
def as_collaborator(world):
    token = current_user_var.set(CurrentUser(world["user"], "lea.col", "Léa", "COLLABORATEUR", 1, dossiers={world["mine"]["id"]}))
    yield world
    current_user_var.reset(token)


def test_list_shows_only_assigned_files(world):
    names = [c["id"] for c in world["client"].get("/api/companies").json()]
    assert names == [world["mine"]["id"]]
    assert world["client"].get("/api/companies/cabinet/portfolio").json()["totals"]["companies_count"] == 1
    r = world["client"].get(f"/api/companies/{world['other']['id']}/entries")
    assert r.status_code == 403 and "attribué" in r.json()["detail"]


def test_no_read_route_leaks_another_file(world):
    """Toutes les routes de lecture, dans son dossier avec les identifiants de l'autre, puis dans l'autre dossier."""
    other_fy = world["other"]["fiscal_years"][0]["id"]
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if "get" not in methods or path.startswith(("/api/system", "/api/mcp", "/api/auth")) or "lookup" in path:
            continue
        for company_id in (world["mine"]["id"], world["other"]["id"]):
            url = path.replace("{company_id}", str(company_id)).replace("{entry_id}", str(world["other_entry"]))
            url = re.sub(r"\{(fiscal_year_id|fy_id)\}", str(other_fy), url)
            url = re.sub(r"\{(tx_id|transmission_id)\}", str(world["other_tx"]), url)
            url = re.sub(r"\{[^}]+\}", "1", url)  # objets du dossier de démonstration, interdit lui aussi
            for params in ({}, {"fiscal_year_id": other_fy, "company_id": world["other"]["id"], "millesime": 2025}):
                r = world["client"].get(url, params=params)
                for hidden in (SECRET, "Atelier Pistache", "Studio Verveine"):
                    assert hidden.lower() not in r.text.lower(), (url, params, hidden)
                checked += 1
    assert checked > 250


def test_writes_into_another_file_are_refused(world):
    c, other = world["client"], world["other"]
    fy = other["fiscal_years"][0]["id"]
    body = {"company_id": other["id"], "fiscal_year_id": fy}
    for path in ("/api/edi/preview", "/api/edi/validate", "/api/edi/submit", "/api/edi-edificas/build", "/api/edi-edificas/send"):
        r = c.post(path, json=body)
        assert r.status_code >= 400 and SECRET not in r.text, path
    chat = c.post("/api/ai/chat", json={**body, "message": "Liste les écritures"})
    assert SECRET not in chat.text
    mine = world["mine"]["id"]
    for method, path in (("DELETE", f"entries/{world['other_entry']}"), ("POST", f"entries/{world['other_entry']}/validate")):
        assert c.request(method, f"/api/companies/{mine}/{path}").status_code == 404
    with SessionLocal() as db:
        assert db.get(JournalEntry, world["other_entry"]).status != "VALIDE"


def test_every_query_form_is_filtered(as_collaborator):
    w = as_collaborator
    mine, other = w["mine"]["id"], w["other"]["id"]
    with SessionLocal() as db:
        assert db.get(Company, other) is None and db.get(Company, mine) is not None
        assert db.query(Company).count() == 1
        assert db.query(func.sum(EntryLine.debit)).scalar() == 120
        assert db.query(func.count(JournalEntry.id)).scalar() == 1
        assert db.query(EntryLine.id).join(JournalEntry).filter(JournalEntry.company_id == other).all() == []
        assert db.query(ThirdParty).filter(ThirdParty.company_id == other).update({"name": "x"}, synchronize_session=False) == 0
        assert db.query(ThirdParty).filter(ThirdParty.company_id == other).delete(synchronize_session=False) == 0
        db.add(ThirdParty(company_id=other, party_type="CLIENT", code_aux="C1", name="x"))
        with pytest.raises(HTTPException):
            db.flush()


def test_every_table_of_a_file_is_covered():
    """Une nouvelle table sans company_id doit être ajoutée au filtre, ou déclarée ici comme commune au cabinet."""
    shared = {
        "local_users", "user_credentials", "web_sessions", "web_invitations", "web_devices", "web_recovery_codes",
        "ai_provider_configs", "mcp_access_tokens", "mcp_oauth_clients",
        "mcp_oauth_codes", "veille_articles", "veille_source_states",
        "time_settings", "time_user_rates", "installation_settings",
    }
    by_parent = {"companies", "entry_lines", "crm_opportunity_history"}
    without = {m.local_table.name for m in Base.registry.mappers if "company_id" not in m.columns}
    assert without == shared | by_parent


def test_creating_a_file_gives_access_to_it(world):
    c = world["client"]
    created = new_company(c)
    assert created["id"] in [x["id"] for x in c.get("/api/companies").json()]
    with SessionLocal() as db:
        assert db.get(DossierAccess, (world["user"], created["id"])) is not None
    r = c.post("/api/companies", json={"name": "Doublon", "siren": world["other"]["siren"]})
    assert r.status_code == 403 and SECRET not in r.text


def test_desktop_mode_is_not_filtered(world):
    with SessionLocal() as db:
        assert {world["mine"]["id"], world["other"]["id"]} <= {i for (i,) in db.query(Company.id)}
        assert db.query(FiscalYear).count() >= 2 and db.query(LocalUser).count() >= 1
