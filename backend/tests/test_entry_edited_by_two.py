"""Deux personnes sur la même écriture : la seconde est prévenue au lieu d'effacer le travail de la première."""
import pytest
from fastapi.testclient import TestClient

from app.main import app

from helpers import new_company, post_entry
from test_review_findings_0_0_3 import _together


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def draft(client):
    """Adresse des écritures du dossier, écriture telle que l'écran la lit, et de quoi la modifier."""
    company = new_company(client)
    cid, fy = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fy, "2025-03-10", [("411000", 1200), ("706000", -1000), ("445710", -200)])
    url = f"/api/companies/{cid}/entries"
    shown = client.get(f"{url}/page?fiscal_year_id={fy}").json()["entries"][0]

    def change(**fields):
        lines = [{k: l[k] for k in ("account_num", "line_label", "debit", "credit", "tva_rate")} for l in shown["lines"]]
        head = {k: shown[k] for k in ("journal_code", "ecriture_date", "piece_ref", "piece_date", "label")}
        return {"fiscal_year_id": fy, **head, "lines": lines, **fields}

    return url, shown, change


def test_the_second_save_is_refused_and_changes_nothing(client, draft):
    url, shown, change = draft
    one = f"{url}/{shown['id']}"
    first = client.put(one, json=change(label="A", expected_version=shown["version"]))
    assert first.status_code == 200
    second = client.put(one, json=change(label="B", expected_version=shown["version"]))
    assert second.status_code == 409 and "modifiée entre-temps" in second.json()["detail"]
    assert client.delete(f"{one}?expected_version={shown['version']}").status_code == 409
    assert client.post(f"{one}/validate?expected_version={shown['version']}").status_code == 409
    batch = client.post(f"{url}/validate-batch", json={"entry_ids": [shown["id"]], "versions": {shown["id"]: shown["version"]}}).json()
    assert batch["validated_count"] == 0 and "modifiée entre-temps" in batch["errors"][0]["detail"]
    now = client.get(one).json()
    assert (now["label"], now["status"]) == ("A", "OUVERTE")
    # Avec la version actuelle, tout redevient possible, y compris deux enregistrements à la suite
    again = client.put(one, json=change(label="B", expected_version=now["version"])).json()
    assert client.put(one, json=change(label="C", expected_version=again["version"])).status_code == 200
    assert client.post(f"{url}/validate-batch", json={"entry_ids": [shown["id"]]}).json()["validated_count"] == 1


def test_two_saves_at_the_same_time_keep_only_one(client, draft):
    url, shown, change = draft
    save = lambda label: lambda: client.put(f"{url}/{shown['id']}", json=change(label=label, expected_version=shown["version"]))
    assert sorted(r.status_code for r in _together(save("A"), save("B"))) == [200, 409]


@pytest.mark.parametrize("field,value", [
    ("journal_code", "AC"), ("ecriture_date", "2025-03-11"), ("piece_ref", "autre"), ("piece_date", "2025-03-09"), ("label", "autre"),
    ("account_num", "411100"), ("line_label", "autre"), ("comp_aux_num", "C1"), ("comp_aux_lib", "Durand"), ("tva_rate", 5.5),
    ("montant_devise", 12.5), ("idevise", "USD"),
])
def test_any_change_shown_on_screen_gives_another_version(client, draft, field, value):
    url, shown, change = draft
    body = change()
    if field in body:
        body[field] = value
    else:
        body["lines"][0][field] = value
        if field == "account_num":
            assert client.post(url.replace("entries", "accounts"), json={"number": value, "label": "Clients"}).status_code == 200
    res = client.put(f"{url}/{shown['id']}", json=body)
    assert res.status_code == 200, res.text
    assert res.json()["version"] != shown["version"]


def test_an_unchanged_save_or_a_lettrage_does_not_block_the_colleague(client, draft):
    url, shown, change = draft
    one = f"{url}/{shown['id']}"
    assert client.get(one).json()["version"] == shown["version"]
    assert client.put(one, json=change()).json()["version"] == shown["version"]
    fy = shown["fiscal_year_id"]
    payment = client.post(url, json={**change(label="Règlement"), "lines": [
        {"account_num": "512000", "line_label": "x", "debit": 1200}, {"account_num": "411000", "line_label": "x", "credit": 1200}]}).json()
    lines = [l["id"] for e in (client.get(one).json(), payment) for l in e["lines"] if l["account_num"] == "411000"]
    assert client.post(url.replace("entries", "lettrage"), json={"line_ids": lines}).status_code == 200
    assert client.get(one).json()["version"] == shown["version"]
    assert fy == payment["fiscal_year_id"]


def test_a_script_without_version_still_works(client, draft):
    url, shown, change = draft
    assert client.put(f"{url}/{shown['id']}", json=change(label="script")).status_code == 200
    assert client.delete(f"{url}/{shown['id']}").status_code == 200
    assert client.get(f"{url}/{shown['id']}").status_code == 404
