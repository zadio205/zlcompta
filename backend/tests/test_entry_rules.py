"""Contrôles de saisie : comptes, journaux, extournes, SIREN, exercices et signature de la piste d'audit."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Account, AuditChainBlock, Journal, JournalEntry
from app.schemas import JournalEntryCreate
from app.services.accounting import create_journal_entry

from helpers import entry_payload, new_company, post_entry, random_siren


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def dossier(client):
    c = new_company(client)
    return c["id"], c["fiscal_years"][0]["id"]


def _refused(client, cid, payload, *words):
    res = client.post(f"/api/companies/{cid}/entries", json=payload)
    assert res.status_code == 400 and all(w in res.json()["detail"] for w in words), res.text
    assert client.get(f"/api/companies/{cid}/entries?fiscal_year_id={payload['fiscal_year_id']}").json() == []


@pytest.mark.parametrize("account", ["", "  ", "60", "999X#", "0123", "607 000", "6" * 21])
def test_malformed_account_is_refused(client, dossier, account):
    cid, fy = dossier
    payload = entry_payload(fy)
    payload["lines"][0]["account_num"] = account
    _refused(client, cid, payload, "Numéro de compte invalide")


def test_unknown_account_is_refused_until_it_is_created(client, dossier):
    cid, fy = dossier
    payload = entry_payload(fy)
    payload["lines"][0]["account_num"] = "606401"
    _refused(client, cid, payload, "606401", "plan comptable")
    assert client.post(f"/api/companies/{cid}/accounts", json={"number": "606401", "label": "Papier"}).status_code == 200
    entry = client.post(f"/api/companies/{cid}/entries", json=payload).json()
    assert entry["lines"][0]["account_label"] == "Papier"
    # Modifier un brouillard suit la même règle
    payload["lines"][0]["account_num"] = "606409"
    assert client.put(f"/api/companies/{cid}/entries/{entry['id']}", json=payload).status_code == 400


def test_computed_entries_add_their_missing_accounts_to_the_chart(client, dossier):
    cid, fy = dossier
    payload = entry_payload(fy, source="CUTOFF")
    payload["lines"][0].update(account_num="628999", account_label="Divers")
    with SessionLocal() as db:
        create_journal_entry(db, cid, JournalEntryCreate(**payload))
        account = db.query(Account).filter(Account.company_id == cid, Account.number == "628999").one()
        assert (account.label, account.account_class, account.category) == ("Divers", 6, "CHARGES")


def test_unknown_journal_is_refused(client, dossier):
    cid, fy = dossier
    _refused(client, cid, entry_payload(fy, journal="ZZ"), "« ZZ »", "n'existe pas")
    entry = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy, journal="od")).json()
    assert (entry["journal_code"], entry["journal_label"]) == ("OD", "Opérations Diverses")
    assert client.put(f"/api/companies/{cid}/entries/{entry['id']}", json=entry_payload(fy, journal="ZZ")).status_code == 400


def test_standard_journal_missing_from_a_taken_over_file_is_added(client, dossier):
    cid, fy = dossier
    with SessionLocal() as db:
        db.query(Journal).filter(Journal.company_id == cid, Journal.code == "OD").delete()
        db.commit()
    assert client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy)).status_code == 200
    assert "OD" in {j["code"] for j in client.get(f"/api/companies/{cid}/journals").json()}


def test_a_line_cannot_be_both_debit_and_credit(client, dossier):
    cid, fy = dossier
    payload = entry_payload(fy)
    payload["lines"][0].update(debit=150.0, credit=50.0)
    _refused(client, cid, payload, "606400", "pas aux deux")


def test_the_screen_cannot_pose_as_an_automatic_entry(client, dossier):
    cid, fy = dossier
    assert client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy, source="CLOTURE")).json()["source"] == "MANUEL"


def test_an_entry_is_reversed_only_once(client, dossier):
    cid, fy = dossier
    entry = post_entry(client, cid, fy, "2025-03-10", [("606400", 100), ("512000", -100)])
    url = f"/api/companies/{cid}/entries/{entry['id']}/extourne"
    day = {"extourne_date": "2025-04-01", "validate_immediately": False}
    refused = client.post(url, json=day)
    assert refused.status_code == 400 and "brouillard" in refused.json()["detail"]
    assert client.post(f"/api/companies/{cid}/entries/{entry['id']}/validate").status_code == 200
    with ThreadPoolExecutor(4) as pool:  # quatre clics en même temps
        codes = sorted(r.status_code for r in pool.map(lambda _: client.post(url, json=day), range(4)))
    assert codes == [200, 400, 400, 400]
    again = client.post(url, json=day)
    assert again.status_code == 400 and "déjà extournée par" in again.json()["detail"]
    # L'extourne était un brouillard : une fois supprimée, l'écriture peut de nouveau être extournée
    with SessionLocal() as db:
        reversal = db.query(JournalEntry).filter(JournalEntry.reversal_of_id == entry["id"]).one().id
    assert client.delete(f"/api/companies/{cid}/entries/{reversal}").status_code == 200
    assert client.post(url, json=day).status_code == 200


@pytest.mark.parametrize("siren", ["552100555", "12345678A", "         "])
def test_wrong_siren_is_refused(client, siren):
    res = client.post("/api/companies", json={"name": "X", "siren": siren})
    assert res.status_code == 400 and "SIREN" in res.json()["detail"], res.text


def test_an_old_wrong_siren_does_not_block_the_company_form(client, dossier):
    from app.models import Company

    cid, _ = dossier
    with SessionLocal() as db:
        db.get(Company, cid).siren = "123456780"
        db.commit()
    url = f"/api/companies/{cid}"
    assert client.put(url, json={"siren": "123456780", "city": "Lyon"}).status_code == 200
    assert client.put(url, json={"siren": "123456781"}).status_code == 400
    assert client.put(url, json={"siren": random_siren()}).status_code == 200


@pytest.mark.parametrize(
    "start,end,year,word",
    [
        ("2026-01-01", "2065-12-31", 2026, "24 mois"), ("2026-01-01", "2028-01-01", 2026, "24 mois"),
        ("2026-01-01", "2025-12-31", 2026, "suivre"), ("2026-01-01", "2026-12-31", 2031, "millésime"),
    ],
)
def test_impossible_fiscal_year_is_refused(client, dossier, start, end, year, word):
    res = client.post(f"/api/companies/{dossier[0]}/fiscal-years", json={"label": "E", "millesime": year, "start_date": start, "end_date": end})
    assert res.status_code == 400 and word in res.json()["detail"], res.text


def test_long_first_year_and_offset_year_are_accepted(client, dossier):
    body = {"label": "E", "millesime": 2026, "start_date": "2026-01-01", "end_date": "2027-12-31"}
    assert client.post(f"/api/companies/{dossier[0]}/fiscal-years", json=body).status_code == 200


def test_an_unknown_user_is_never_signed_with_a_name(client, dossier):
    cid, fy = dossier
    entry = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy)).json()
    doc = client.post(f"/api/companies/{cid}/v3/ged/upload", files={"file": ("a.pdf", b"%PDF-1.4 a", "application/pdf")}).json()
    doc_id = doc.get("id") or doc["document"]["id"]
    assert client.post(f"/api/companies/{cid}/v3/ged/{doc_id}/attach", json={"entry_id": entry["id"]}).status_code == 200
    with SessionLocal() as db:
        names = {b.actor_name for b in db.query(AuditChainBlock).filter(AuditChainBlock.company_id == cid)}
    assert names == {"Utilisateur non identifié"}
