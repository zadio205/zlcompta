"""Factures d'achat d'une TPE ou PME : ce qui est payé, ce qui attend, ce qui est en retard."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.main import app

from helpers import new_company, random_siren

TODAY = date.today()
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def shop(client):
    """Exercice de l'année en cours et de la précédente : les tests passent aussi début janvier."""
    company = new_company(client, name="Menuiserie Lafarge", initial_millesime=TODAY.year)
    root = f"/api/companies/{company['id']}"
    year = TODAY.year - 1
    if not any(y["millesime"] == year for y in company["fiscal_years"]):
        client.post(f"{root}/fiscal-years", json={"label": f"Exercice {year}", "millesime": year, "start_date": f"{year}-01-01", "end_date": f"{year}-12-31"})
    return root, client.get(root).json()


def _post(client, shop, **over):
    body = {
        "supplier": {"name": "Scierie du Nord"}, "number": "2025-118", "issue_date": str(TODAY - timedelta(days=10)), "due_date": str(TODAY + timedelta(days=20)),
        "amount_ht": 1000, "tva_rate": 20, "nature": "MATIERES", "description": "Planches de chêne", **over,
    }
    return client.post(f"{shop[0]}/entreprise/achats", json=body)


def _buy(client, shop, **over):
    res = _post(client, shop, **over)
    assert res.status_code == 200, res.text
    return res.json()


def _purchases(client, shop, **params):
    res = client.get(f"{shop[0]}/entreprise/achats", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def _pay(client, shop, purchase, **over):
    return client.post(f"{shop[0]}/entreprise/achats/{purchase['id']}/paiement", json={"paid_on": str(TODAY), "method": "VIREMENT", **over})


def _entries(client, shop, purchase):
    """Écritures de l'exercice de la facture, avec leurs lignes (compte, débit, crédit, tiers)."""
    fy = next(y for y in shop[1]["fiscal_years"] if y["start_date"] <= purchase["issue_date"] <= y["end_date"])
    found = client.get(f"{shop[0]}/entries", params={"fiscal_year_id": fy["id"]}).json()
    found = found["entries"] if isinstance(found, dict) else found
    return [(e["journal_code"], e["status"], e["piece_ref"], sorted((l["account_num"], l["debit"], l["credit"], l["comp_aux_num"] or "") for l in e["lines"])) for e in found]


# --- Saisie et état ---
def test_a_purchase_waits_for_its_payment(client, shop):
    bought = _buy(client, shop)
    assert (bought["supplier"], bought["amount_tva"], bought["amount_ttc"], bought["status"], bought["days_late"]) == ("Scierie du Nord", 200, 1200, "A_PAYER", 0)
    book = _purchases(client, shop)
    assert [p["number"] for p in book["items"]] == ["2025-118"]
    assert book["totals"] == {"to_pay": {"count": 1, "ttc": 1200}, "late": {"count": 0, "ttc": 0}, "paid_this_year": {"count": 0, "ttc": 0}}


def test_a_purchase_past_its_due_date_is_late(client, shop):
    late = _buy(client, shop, issue_date=str(TODAY - timedelta(days=40)), due_date=str(TODAY - timedelta(days=9)))
    due_today = _buy(client, shop, number="B", due_date=str(TODAY))
    assert (late["status"], late["days_late"]) == ("EN_RETARD", 9)
    assert (due_today["status"], due_today["days_late"]) == ("A_PAYER", 0)
    assert _purchases(client, shop)["totals"]["to_pay"] == {"count": 2, "ttc": 2400}
    assert _purchases(client, shop)["totals"]["late"] == {"count": 1, "ttc": 1200}


def test_a_paid_purchase_leaves_the_amounts_to_pay(client, shop):
    bought = _buy(client, shop, issue_date=str(TODAY - timedelta(days=40)), due_date=str(TODAY - timedelta(days=9)))
    res = _pay(client, shop, bought, method="CB")
    assert res.status_code == 200, res.text
    paid = res.json()
    assert (paid["status"], paid["paid_on"], paid["payment_method"], paid["days_late"]) == ("PAYEE", str(TODAY), "CB", 0)
    assert _purchases(client, shop)["totals"] == {"to_pay": {"count": 0, "ttc": 0}, "late": {"count": 0, "ttc": 0}, "paid_this_year": {"count": 1, "ttc": 1200}}


def test_a_payment_noted_by_mistake_is_undone(client, shop):
    bought = _buy(client, shop)
    _pay(client, shop, bought)
    assert _pay(client, shop, bought).status_code == 409
    undone = client.delete(f"{shop[0]}/entreprise/achats/{bought['id']}/paiement").json()
    assert (undone["status"], undone["paid_on"], undone["payment_method"]) == ("A_PAYER", None, "")


def test_a_payment_is_not_noted_before_it_is_made(client, shop):
    res = _pay(client, shop, _buy(client, shop), paid_on=str(TODAY + timedelta(days=1)))
    assert res.status_code == 400 and "à venir" in res.json()["detail"]


def test_purchases_are_filtered_by_state_and_found_by_supplier(client, shop):
    _pay(client, shop, _buy(client, shop, number="P1"))
    _buy(client, shop, number="P2")
    _buy(client, shop, number="P3", supplier={"name": "Électricité Générale"}, issue_date=str(TODAY - timedelta(days=9)), due_date=str(TODAY - timedelta(days=1)))
    numbers = lambda **params: [p["number"] for p in _purchases(client, shop, **params)["items"]]  # noqa: E731
    assert numbers(status="PAYEE") == ["P1"]
    assert numbers(status="A_PAYER") == ["P3", "P2"]  # retards compris, l'échéance la plus proche d'abord
    assert numbers(status="EN_RETARD") == ["P3"]
    assert numbers(search="electricite") == ["P3"]
    assert numbers() == ["P3", "P2", "P1"]


def test_the_due_date_comes_from_the_terms_of_the_supplier(client, shop):
    first = _buy(client, shop, supplier={"name": "Scierie du Nord", "payment_terms_days": 45}, due_date=None)
    assert first["due_date"] == str(TODAY + timedelta(days=35))


# --- Fournisseurs ---
def test_a_supplier_is_entered_once(client, shop):
    first = _buy(client, shop, supplier={"name": "Scierie du Nord"})
    again = _buy(client, shop, number="B", supplier={"name": "scierie du nord "})
    by_id = _buy(client, shop, number="C", supplier=None, supplier_id=first["supplier_id"])
    assert again["supplier_id"] == by_id["supplier_id"] == first["supplier_id"]
    [supplier] = client.get(f"{shop[0]}/entreprise/fournisseurs").json()
    assert (supplier["name"], supplier["to_pay_ttc"]) == ("Scierie du Nord", 3600)
    assert client.get(f"{shop[0]}/entreprise/clients").json() == []


def test_the_same_invoice_is_not_entered_twice(client, shop):
    _buy(client, shop, number="FA-12")
    res = _post(client, shop, number=" fa-12 ")
    assert res.status_code == 409 and "déjà enregistrée" in res.json()["detail"]
    assert _post(client, shop, number="FA-12", supplier={"name": "Autre fournisseur"}).status_code == 200


@pytest.mark.parametrize("fields,reason", [
    ({"supplier": None}, "fournisseur"),
    ({"number": " "}, "number"),
    ({"amount_ht": 0}, "amount_ht"),
    ({"due_date": str(TODAY - timedelta(days=60))}, "échéance"),
    ({"amount_tva": 500}, "TVA"),
    ({"nature": "INCONNUE"}, "nature"),
    ({"supplier": {"name": "X", "siren": "123456789"}}, "SIREN"),
    ({"issue_date": str(TODAY + timedelta(days=3)), "due_date": None}, "à venir"),
])
def test_an_incomplete_or_inconsistent_purchase_is_refused(client, shop, fields, reason):
    res = _post(client, shop, **fields)
    assert res.status_code in (400, 422) and reason.lower() in res.text.lower(), res.text
    assert _purchases(client, shop)["items"] == []


# --- Comptabilité ---
def test_a_purchase_is_booked_as_a_draft_for_the_accountant(client, shop):
    bought = _buy(client, shop)
    assert bought["entry_status"] == "OUVERTE"
    assert _entries(client, shop, bought) == [
        ("AC", "OUVERTE", "2025-118", [("401000", 0, 1200, "F-SCIERIED"), ("445660", 200, 0, ""), ("601000", 1000, 0, "")]),
    ]


def test_the_vat_written_on_the_invoice_wins_over_the_rate(client, shop):
    """Une facture à plusieurs taux, ou un arrondi du fournisseur."""
    bought = _buy(client, shop, amount_ht=100, amount_tva=12.35)
    assert (bought["amount_tva"], bought["amount_ttc"]) == (12.35, 112.35)
    assert _entries(client, shop, bought)[0][3][1] == ("445660", 12.35, 0, "")


def test_a_company_without_vat_books_the_whole_amount_as_a_cost(client, shop):
    client.put(shop[0], json={"tva_regime": "FRANCHISE"})
    bought = _buy(client, shop)
    assert _entries(client, shop, bought)[0][3] == [("401000", 0, 1200, "F-SCIERIED"), ("601000", 1200, 0, "")]


def test_lasting_equipment_is_booked_as_an_asset(client, shop):
    bought = _buy(client, shop, nature="MATERIEL")
    assert [l[:3] for l in _entries(client, shop, bought)[0][3]] == [("218000", 1000, 0), ("404000", 0, 1200), ("445620", 200, 0)]


def test_a_correction_follows_in_the_accounts_until_validation(client, shop):
    bought = _buy(client, shop)
    body = {"supplier_id": bought["supplier_id"], "number": "2025-119", "issue_date": bought["issue_date"], "due_date": bought["due_date"], "amount_ht": 500, "tva_rate": 10, "nature": "FOURNITURES"}
    res = client.put(f"{shop[0]}/entreprise/achats/{bought['id']}", json=body)
    assert res.status_code == 200, res.text
    assert _entries(client, shop, bought) == [
        ("AC", "OUVERTE", "2025-119", [("401000", 0, 550, "F-SCIERIED"), ("445660", 50, 0, ""), ("606400", 500, 0, "")]),
    ]


def _validate(client, shop, purchase):
    fy = next(y for y in shop[1]["fiscal_years"] if y["start_date"] <= purchase["issue_date"] <= y["end_date"])
    found = client.get(f"{shop[0]}/entries", params={"fiscal_year_id": fy["id"]}).json()
    [entry] = found["entries"] if isinstance(found, dict) else found
    res = client.post(f"{shop[0]}/entries/{entry['id']}/validate")
    assert res.status_code == 200, res.text


def test_once_validated_only_the_due_date_and_the_payment_change(client, shop):
    bought = _buy(client, shop)
    _validate(client, shop, bought)
    same = {k: bought[k] for k in ("supplier_id", "number", "issue_date", "amount_ht", "tva_rate", "amount_tva", "nature", "description")}
    url = f"{shop[0]}/entreprise/achats/{bought['id']}"
    later = str(TODAY + timedelta(days=45))
    assert client.put(url, json={**same, "due_date": later}).json()["due_date"] == later
    refused = client.put(url, json={**same, "due_date": later, "amount_ht": 900, "amount_tva": 180})
    assert refused.status_code == 409 and "validée" in refused.json()["detail"]
    assert client.delete(url).status_code == 409
    assert _pay(client, shop, bought).json()["status"] == "PAYEE"


def test_a_purchase_entered_by_mistake_is_removed_with_its_draft(client, shop):
    bought = _buy(client, shop)
    _pay(client, shop, bought)
    url = f"{shop[0]}/entreprise/achats/{bought['id']}"
    assert client.delete(url).status_code == 409  # le paiement d'abord
    client.delete(f"{url}/paiement")
    assert client.delete(url).status_code == 200
    assert _purchases(client, shop)["items"] == [] and _entries(client, shop, bought) == []


def test_a_draft_removed_in_the_accounts_does_not_point_to_the_next_entry(client, shop):
    """SQLite redonne l'identifiant de la dernière écriture supprimée."""
    first = _buy(client, shop)
    fy = next(y for y in shop[1]["fiscal_years"] if y["start_date"] <= first["issue_date"] <= y["end_date"])
    found = client.get(f"{shop[0]}/entries", params={"fiscal_year_id": fy["id"]}).json()
    [entry] = found["entries"] if isinstance(found, dict) else found
    assert client.delete(f"{shop[0]}/entries/{entry['id']}").status_code == 200
    second = _buy(client, shop, number="B")
    states = {p["number"]: p["entry_status"] for p in _purchases(client, shop)["items"]}
    assert states == {"2025-118": None, "B": "OUVERTE"}
    client.delete(f"{shop[0]}/entreprise/achats/{first['id']}")
    assert [e[2] for e in _entries(client, shop, second)] == ["B"]


def test_the_transfers_screen_warns_about_a_purchase_already_paid(client, shop):
    bought = _buy(client, shop)
    due = lambda: client.get(f"{shop[0]}/payments").json()["payables"][0]  # noqa: E731
    assert due()["due_date"] == bought["due_date"]
    _pay(client, shop, bought)
    assert any("payée" in w for w in due()["warnings"])


def test_a_supplier_with_purchases_is_not_deleted(client, shop):
    bought = _buy(client, shop)
    res = client.delete(f"{shop[0]}/v3/crm/third-parties/{bought['supplier_id']}")
    assert res.status_code == 400 and "achat" in res.json()["detail"]


# --- Pièce jointe ---
def _attach(client, shop, purchase, content=PDF, name="facture.pdf"):
    return client.put(f"{shop[0]}/entreprise/achats/{purchase['id']}/piece", files={"file": (name, content, "application/octet-stream")})


def test_the_invoice_received_is_kept_with_the_purchase(client, shop):
    bought = _buy(client, shop)
    assert bought["document"] is None
    kept = _attach(client, shop, bought).json()["document"]
    assert kept["filename"] == "facture.pdf"
    res = client.get(f"{shop[0]}/v3/ged/{kept['id']}/file")
    assert res.content == PDF and res.headers["content-type"] == "application/pdf"


def test_a_new_file_replaces_the_former(client, shop):
    bought = _buy(client, shop)
    _attach(client, shop, bought)
    second = _attach(client, shop, bought, b"\x89PNG\r\n\x1a\n" + b"0" * 20, "photo.png").json()["document"]
    assert second["filename"] == "photo.png"
    assert [d["filename"] for d in client.get(f"{shop[0]}/v3/ged").json()] == ["photo.png"]


def test_a_file_that_is_neither_pdf_nor_picture_is_refused(client, shop):
    res = _attach(client, shop, _buy(client, shop), b"<html><script>alert(1)</script>", "facture.pdf")
    assert res.status_code == 400 and "PDF" in res.json()["detail"]


def test_a_removed_purchase_takes_its_file_along(client, shop):
    bought = _buy(client, shop)
    _attach(client, shop, bought)
    assert client.delete(f"{shop[0]}/entreprise/achats/{bought['id']}").status_code == 200
    assert client.get(f"{shop[0]}/v3/ged").json() == []


# --- Tableau de bord, agenda, cloisonnement, sauvegarde ---
def test_the_dashboard_and_the_agenda_show_what_is_to_be_paid(client, shop):
    waiting = _buy(client, shop)
    _buy(client, shop, number="R", amount_ht=100, due_date=str(TODAY - timedelta(days=2)))
    _pay(client, shop, _buy(client, shop, number="P"))
    board = client.get(f"{shop[0]}/entreprise/tableau-de-bord").json()
    assert board["purchases"] == {"count": 2, "ttc": 1320, "late_count": 1, "late_ttc": 120}
    span = {"start": str(TODAY), "end": str(TODAY + timedelta(days=30))}
    events = client.get(f"{shop[0]}/entreprise/agenda", params=span).json()
    assert events == [{"date": waiting["due_date"], "time": "", "kind": "ACHAT", "id": waiting["id"], "title": "Facture 2025-118 à payer", "customer": "Scierie du Nord"}]


def test_one_company_never_reaches_the_purchases_of_another(client, shop):
    bought = _buy(client, shop)
    other = f"/api/companies/{new_company(client, siren=random_siren(), initial_millesime=TODAY.year)['id']}"
    url = f"{other}/entreprise/achats/{bought['id']}"
    body = {"supplier": {"name": "X"}, "number": "1", "issue_date": str(TODAY), "amount_ht": 1, "nature": "AUTRE"}
    answers = [
        client.put(url, json=body), client.delete(url), client.post(f"{url}/paiement", json={"paid_on": str(TODAY)}), client.delete(f"{url}/paiement"),
        client.put(f"{url}/piece", files={"file": ("f.pdf", PDF)}), client.post(f"{other}/entreprise/achats", json={**body, "supplier": None, "supplier_id": bought["supplier_id"]}),
    ]
    assert [r.status_code for r in answers] == [404] * 6


def test_purchases_survive_a_backup_and_a_restore(client, shop):
    bought = _buy(client, shop)
    _attach(client, shop, bought)
    _pay(client, shop, bought)
    archive = client.get(f"/api/system/backup/dossiers/download?company_ids={shop[1]['id']}").content
    client.delete(f"{shop[0]}/entreprise/achats/{bought['id']}/paiement")
    client.delete(f"{shop[0]}/entreprise/achats/{bought['id']}")
    res = client.post("/api/system/backup/dossiers/restore", files={"file": ("dossier.zip", archive, "application/zip")})
    assert res.status_code == 200, res.text
    company = next(c for c in client.get("/api/companies").json() if c["siren"] == shop[1]["siren"])
    [back] = _purchases(client, (f"/api/companies/{company['id']}", company))["items"]
    assert (back["status"], back["supplier"], back["entry_status"], back["document"]["filename"]) == ("PAYEE", "Scierie du Nord", "OUVERTE", "facture.pdf")
    assert client.get(f"/api/companies/{company['id']}/v3/ged/{back['document']['id']}/file").content == PDF
