"""Version entreprise : une TPE ou PME gère seule ses clients, ses affaires, ses devis et ses relances."""
import io
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.main import app

from helpers import new_company, random_siren

TODAY = date.today()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def back_to_cabinet(client):
    yield
    client.put("/api/usage", json={"usage": "CABINET"})


def _archive_all(client):
    for c in client.get("/api/companies").json():
        if not c["archived_at"]:
            assert client.post(f"/api/companies/{c['id']}/archive").status_code == 200


# --- Choix de la version ---
def test_an_installation_is_for_a_cabinet_until_told_otherwise(client):
    assert client.get("/api/usage").json() == {"usage": "CABINET"}


def test_a_company_alone_chooses_the_company_version(client):
    _archive_all(client)
    assert client.put("/api/usage", json={"usage": "ENTREPRISE"}).json() == {"usage": "ENTREPRISE"}
    assert client.get("/api/usage").json() == {"usage": "ENTREPRISE"}


def test_a_cabinet_with_several_dossiers_cannot_become_a_company(client):
    new_company(client), new_company(client)
    res = client.put("/api/usage", json={"usage": "ENTREPRISE"})
    assert res.status_code == 409 and "un seul dossier" in res.json()["detail"]
    assert client.get("/api/usage").json() == {"usage": "CABINET"}


def test_the_company_version_holds_a_single_company(client):
    _archive_all(client)
    client.put("/api/usage", json={"usage": "ENTREPRISE"})
    new_company(client)
    body = {"name": "Autre", "siren": random_siren(), "initial_millesime": TODAY.year}
    res = client.post("/api/companies", json=body)
    assert res.status_code == 409 and "une seule entreprise" in res.json()["detail"]


def test_an_archived_company_does_not_come_back_beside_the_current_one(client):
    _archive_all(client)
    old = new_company(client)
    client.post(f"/api/companies/{old['id']}/archive")
    client.put("/api/usage", json={"usage": "ENTREPRISE"})
    new_company(client)
    assert client.post(f"/api/companies/{old['id']}/unarchive").status_code == 409


def test_the_demo_dossiers_are_refused_in_the_company_version(client):
    _archive_all(client)
    client.put("/api/usage", json={"usage": "ENTREPRISE"})
    assert client.post("/api/system/seed-demo").status_code == 409


def test_a_cabinet_server_stays_a_cabinet(client, monkeypatch):
    monkeypatch.setenv("ZLCOMPTA_SERVER_MODE", "1")
    assert client.put("/api/usage", json={"usage": "ENTREPRISE"}).status_code == 403


# --- Clients et contacts ---
@pytest.fixture()
def shop(client):
    """Une PME seule sur son installation, avec un exercice ouvert aujourd'hui."""
    _archive_all(client)
    client.put("/api/usage", json={"usage": "ENTREPRISE"})
    company = new_company(client, name="Menuiserie Lafarge", initial_millesime=TODAY.year)
    return f"/api/companies/{company['id']}", company


BUYER = {"name": "Hôtel du Port", "address": "2 rue du Port", "postal_code": "69002", "city": "Lyon", "email": "compta@hotelduport.fr"}


def _client(client, shop, **over):
    res = client.post(f"{shop[0]}/entreprise/clients", json={**BUYER, **over})
    assert res.status_code == 200, res.text
    return res.json()


def test_a_client_is_found_again_by_name_without_accents_or_by_town(client, shop):
    _client(client, shop)
    _client(client, shop, name="Garage Bonnet", city="Villeurbanne", email="")
    url = f"{shop[0]}/entreprise/clients"
    assert [c["name"] for c in client.get(url).json()] == ["Garage Bonnet", "Hôtel du Port"]
    assert [c["name"] for c in client.get(url, params={"search": "hotel"}).json()] == ["Hôtel du Port"]
    assert [c["name"] for c in client.get(url, params={"search": "villeurb"}).json()] == ["Garage Bonnet"]


def test_two_clients_with_close_names_keep_their_own_account_code(client, shop):
    codes = [_client(client, shop, name=n)["code_aux"] for n in ("Boulangerie Martin", "Boulangerie Marchand", "Boulangerie Marty")]
    assert len(set(codes)) == 3


def test_the_same_siren_is_not_entered_twice(client, shop):
    siren = random_siren()
    _client(client, shop, siren=siren)
    res = client.post(f"{shop[0]}/entreprise/clients", json={**BUYER, "name": "Autre nom", "siren": siren})
    assert res.status_code == 409 and "Hôtel du Port" in res.json()["detail"]


def test_a_client_has_several_contacts_and_a_single_main_one(client, shop):
    buyer = _client(client, shop)
    url = f"{shop[0]}/entreprise/clients/{buyer['id']}"
    anne = client.post(f"{url}/contacts", json={"name": "Anne Roux", "role": "Direction", "email": "anne@hotelduport.fr", "main": True}).json()
    client.post(f"{url}/contacts", json={"name": "Luc Petit", "role": "Comptabilité", "phone": "04 78 00 00 00", "main": True})
    contacts = client.get(url).json()["contacts"]
    assert [(c["name"], c["main"]) for c in contacts] == [("Luc Petit", True), ("Anne Roux", False)]

    assert client.delete(f"{url}/contacts/{anne['id']}").status_code == 200
    assert [c["name"] for c in client.get(url).json()["contacts"]] == ["Luc Petit"]


def test_a_client_without_a_name_is_refused(client, shop):
    assert client.post(f"{shop[0]}/entreprise/clients", json={**BUYER, "name": "   "}).status_code == 422


def test_a_client_never_invoiced_is_deleted_with_its_contacts(client, shop):
    buyer = _client(client, shop)
    client.post(f"{shop[0]}/entreprise/clients/{buyer['id']}/contacts", json={"name": "Anne Roux"})
    assert client.delete(f"{shop[0]}/entreprise/clients/{buyer['id']}").status_code == 200
    assert client.get(f"{shop[0]}/entreprise/clients").json() == []


# --- Catalogue ---
DOOR = {"reference": "PORTE-80", "designation": "Porte en chêne 80 cm", "unit": "pièce", "price_ht": 420, "tva_rate": 10, "account_num": "707000"}


def test_the_catalogue_keeps_what_the_company_sells(client, shop):
    url = f"{shop[0]}/entreprise/catalogue"
    door = client.post(url, json=DOOR).json()
    client.post(url, json={"designation": "Pose, à l'heure", "unit": "heure", "price_ht": 48.5})
    items = client.get(url).json()
    assert [(i["designation"], i["price_ht"], i["tva_rate"], i["unit"]) for i in items] == [
        ("Porte en chêne 80 cm", 420, 10, "pièce"), ("Pose, à l'heure", 48.5, 20, "heure"),
    ]
    client.put(f"{url}/{door['id']}", json={**DOOR, "price_ht": 450})
    assert client.get(url).json()[0]["price_ht"] == 450


def test_a_catalogue_reference_is_used_once(client, shop):
    url = f"{shop[0]}/entreprise/catalogue"
    client.post(url, json=DOOR)
    res = client.post(url, json={**DOOR, "designation": "Autre porte"})
    assert res.status_code == 409 and "PORTE-80" in res.json()["detail"]


def test_an_item_no_longer_sold_leaves_the_proposed_list(client, shop):
    url = f"{shop[0]}/entreprise/catalogue"
    door = client.post(url, json=DOOR).json()
    client.put(f"{url}/{door['id']}", json={**DOOR, "active": False})
    assert client.get(url, params={"active_only": True}).json() == []
    assert client.delete(f"{url}/{door['id']}").status_code == 200
    assert client.get(url).json() == []


def test_a_price_below_zero_is_refused(client, shop):
    assert client.post(f"{shop[0]}/entreprise/catalogue", json={**DOOR, "price_ht": -1}).status_code == 422


# --- Affaires et devis ---
LINES = [
    {"description": "Porte en chêne", "quantity": 2, "unit_price": 420, "tva_rate": 10, "account_num": "707000"},
    {"description": "Pose", "quantity": 4, "unit_price": 50, "tva_rate": 20},
]


def _deal(client, shop, **over):
    res = client.post(f"{shop[0]}/entreprise/affaires", json={"title": "Portes du 1er étage", "amount_ht": 1000, **over})
    assert res.status_code == 200, res.text
    return res.json()


def _board(client, shop):
    return client.get(f"{shop[0]}/entreprise/affaires").json()


def _stage(client, shop, name):
    return next(s["id"] for s in _board(client, shop)["stages"] if s["nom"] == name)


def _where(client, shop, deal_id):
    return next((c["stage"]["nom"], d) for c in _board(client, shop)["columns"] for d in c["deals"] if d["id"] == deal_id)


def _quote(client, shop, deal_id, lines=LINES, **over):
    res = client.post(f"{shop[0]}/entreprise/affaires/{deal_id}/devis", json={"lines": lines, **over})
    assert res.status_code == 200, res.text
    return res.json()


def _decide(client, shop, quote_id, accepted, **over):
    return client.post(f"{shop[0]}/entreprise/devis/{quote_id}/decision", json={"accepted": accepted, **over})


def _documents_of(client, shop):
    fy = shop[1]["fiscal_years"][0]["id"]
    return {d["doc_number"]: d for d in client.get(f"{shop[0]}/v3/crm?fiscal_year_id={fy}").json()["documents"]}


def test_a_company_starts_with_the_stages_of_a_sale(client, shop):
    client.get(f"{shop[0]}/crm/activities")  # un autre écran, ouvert avant, ne doit pas installer les étapes du cabinet
    assert [(s["nom"], s["probabilite"]) for s in _board(client, shop)["stages"]] == [
        ("Nouveau contact", 10), ("Besoin précisé", 30), ("Devis remis", 60), ("Négociation", 80), ("Gagnée", 100), ("Perdue", 0),
    ]


def test_moving_a_deal_changes_its_weight_in_the_forecast(client, shop):
    deal = _deal(client, shop, client_id=_client(client, shop)["id"])
    assert _where(client, shop, deal["id"])[0] == "Nouveau contact"
    assert _board(client, shop)["totals"]["weighted_ht"] == 100
    client.post(f"{shop[0]}/entreprise/affaires/{deal['id']}/etape", json={"stage_id": _stage(client, shop, "Négociation")})
    stage, moved = _where(client, shop, deal["id"])
    assert (stage, moved["customer"], moved["amount_ht"], moved["weighted_ht"]) == ("Négociation", "Hôtel du Port", 1000, 800)
    assert _board(client, shop)["totals"] == {"open_count": 1, "open_ht": 1000, "weighted_ht": 800, "won_count": 0, "lost_count": 0, "success_rate": None}


def test_a_deal_with_a_new_contact_makes_a_client_at_the_first_quote(client, shop):
    deal = _deal(client, shop, prospect={"name": "Café des Arts", "contact": "Zoé Lin", "email": "zoe@cafedesarts.fr", "city": "Lyon"})
    assert client.get(f"{shop[0]}/entreprise/clients").json() == []
    _quote(client, shop, deal["id"])
    [cafe] = client.get(f"{shop[0]}/entreprise/clients").json()
    assert (cafe["name"], cafe["city"]) == ("Café des Arts", "Lyon")
    assert [(c["name"], c["email"], c["main"]) for c in client.get(f"{shop[0]}/entreprise/clients/{cafe['id']}").json()["contacts"]] == [("Zoé Lin", "zoe@cafedesarts.fr", True)]
    assert _where(client, shop, deal["id"])[1]["client_id"] == cafe["id"]


def test_two_deals_with_one_client_share_its_file(client, shop):
    buyer = _client(client, shop)
    for title in ("Portes", "Fenêtres"):
        _quote(client, shop, _deal(client, shop, title=title, client_id=buyer["id"])["id"])
    assert [c["id"] for c in client.get(f"{shop[0]}/entreprise/clients").json()] == [buyer["id"]]


def test_the_quote_gives_the_deal_its_real_amount(client, shop):
    deal = _deal(client, shop, client_id=_client(client, shop)["id"], amount_ht=500)
    quote = _quote(client, shop, deal["id"], validity_days=45)
    # 2 × 420 à 10 % et 4 × 50 à 20 % : 1 040 HT, 84 + 40 de TVA
    assert (quote["amount_ht"], quote["amount_ttc"], quote["valid_until"]) == (1040, 1164, str(TODAY + timedelta(days=45)))
    _stage_name, moved = _where(client, shop, deal["id"])
    assert moved["amount_ht"] == 1040
    assert [(q["doc_number"], q["status"]) for q in moved["quotes"]] == [(quote["doc_number"], "EMIS")]


def test_a_first_quote_moves_the_deal_forward_never_back(client, shop):
    buyer = _client(client, shop)
    new, advanced = (_deal(client, shop, title=title, client_id=buyer["id"]) for title in ("Portes", "Fenêtres"))
    client.post(f"{shop[0]}/entreprise/affaires/{advanced['id']}/etape", json={"stage_id": _stage(client, shop, "Négociation")})
    for deal in (new, advanced):
        _quote(client, shop, deal["id"])
    stage, moved = _where(client, shop, new["id"])
    assert (stage, moved["weighted_ht"]) == ("Devis remis", 624)  # 60 % de 1 040
    assert _where(client, shop, advanced["id"])[0] == "Négociation"


def test_an_accepted_quote_wins_the_deal_and_is_invoiced(client, shop):
    deal = _deal(client, shop, client_id=_client(client, shop)["id"])
    quote = _quote(client, shop, deal["id"])
    assert _decide(client, shop, quote["id"], True).json()["status"] == "ACCEPTE"
    assert _where(client, shop, deal["id"])[0] == "Gagnée"
    assert _board(client, shop)["totals"]["success_rate"] == 100
    invoice = client.post(f"{shop[0]}/v3/crm/documents/{quote['id']}/convert").json()
    assert invoice["amount_ttc"] == 1164
    assert _documents_of(client, shop)[invoice["doc_number"]]["quote_number"] == quote["doc_number"]


def test_a_refused_quote_loses_the_deal_and_is_not_invoiced(client, shop):
    deal = _deal(client, shop, client_id=_client(client, shop)["id"])
    quote = _quote(client, shop, deal["id"])
    assert _decide(client, shop, quote["id"], False, reason="Trop cher").json()["status"] == "REFUSE"
    stage, lost = _where(client, shop, deal["id"])
    assert (stage, lost["lost_reason"]) == ("Perdue", "Trop cher")
    res = client.post(f"{shop[0]}/v3/crm/documents/{quote['id']}/convert")
    assert res.status_code == 400 and "refusé" in res.json()["detail"]


def test_a_deal_stays_open_while_another_quote_is_pending(client, shop):
    deal = _deal(client, shop, client_id=_client(client, shop)["id"])
    first, second = _quote(client, shop, deal["id"]), _quote(client, shop, deal["id"], lines=LINES[:1])
    _decide(client, shop, first["id"], False)
    stage, still = _where(client, shop, deal["id"])
    assert stage == "Devis remis" and still["amount_ht"] == 840
    _decide(client, shop, second["id"], False)
    assert _where(client, shop, deal["id"])[0] == "Perdue"


def test_an_invoiced_quote_is_no_longer_decided(client, shop):
    quote = _quote(client, shop, _deal(client, shop, client_id=_client(client, shop)["id"])["id"])
    client.post(f"{shop[0]}/v3/crm/documents/{quote['id']}/convert")
    assert _decide(client, shop, quote["id"], False).status_code == 409


def test_a_deleted_deal_leaves_its_quote(client, shop):
    deal = _deal(client, shop, client_id=_client(client, shop)["id"])
    quote = _quote(client, shop, deal["id"])
    assert client.delete(f"{shop[0]}/entreprise/affaires/{deal['id']}").status_code == 200
    assert [d for c in _board(client, shop)["columns"] for d in c["deals"]] == []
    assert quote["doc_number"] in _documents_of(client, shop)


def test_a_quote_needs_an_open_year(client):
    _archive_all(client)
    client.put("/api/usage", json={"usage": "ENTREPRISE"})
    company = new_company(client, initial_millesime=TODAY.year - 1)
    shop = (f"/api/companies/{company['id']}", company)
    deal = _deal(client, shop, client_id=_client(client, shop)["id"])
    res = client.post(f"{shop[0]}/entreprise/affaires/{deal['id']}/devis", json={"lines": LINES})
    assert res.status_code == 409 and "exercice" in res.json()["detail"]


def test_a_deal_names_a_client_or_a_new_contact(client, shop):
    assert client.post(f"{shop[0]}/entreprise/affaires", json={"title": "Sans personne"}).status_code == 422


@pytest.mark.parametrize("action, body", [("convert", {}), ("deposit", {"percent": 30})])
def test_invoicing_a_quote_wins_its_deal(client, shop, action, body):
    deal = _deal(client, shop, client_id=_client(client, shop)["id"])
    quote = _quote(client, shop, deal["id"])
    assert client.post(f"{shop[0]}/v3/crm/documents/{quote['id']}/{action}", json=body).status_code == 200
    assert _where(client, shop, deal["id"])[0] == "Gagnée"


# --- Devis en PDF ---
def _pdf_text(client, shop, quote):
    res = client.get(f"{shop[0]}/entreprise/devis/{quote['id']}/pdf")
    assert res.status_code == 200 and res.headers["content-type"] == "application/pdf"
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(res.content)).pages)
    return " ".join(text.replace("\u00a0", " ").split())


def test_the_quote_is_printed_with_what_the_client_must_know(client, shop):
    quote = _quote(client, shop, _deal(client, shop, client_id=_client(client, shop)["id"])["id"])
    text = _pdf_text(client, shop, quote)
    for expected in (
        f"Devis {quote['doc_number']}", "Menuiserie Lafarge", shop[1]["siren"], "Hôtel du Port", "69002 Lyon", "Porte en chêne",
        "1 040,00 €", "84,00 €", "40,00 €", "1 164,00 €", f"Valable jusqu'au : {TODAY + timedelta(days=30):%d/%m/%Y}", "Bon pour accord",
    ):
        assert expected in text, expected


def test_a_company_without_vat_says_so_on_its_quotes(client, shop):
    client.put(shop[0], json={"tva_regime": "FRANCHISE"})
    free = [{"description": "Conseil", "quantity": 1, "unit_price": 300, "tva_rate": 0}]
    quote = _quote(client, shop, _deal(client, shop, client_id=_client(client, shop)["id"])["id"], lines=free)
    assert "TVA non applicable, art. 293 B du CGI" in _pdf_text(client, shop, quote)


def test_an_invoice_is_not_printed_as_a_quote(client, shop):
    quote = _quote(client, shop, _deal(client, shop, client_id=_client(client, shop)["id"])["id"])
    invoice = client.post(f"{shop[0]}/v3/crm/documents/{quote['id']}/convert").json()
    assert client.get(f"{shop[0]}/entreprise/devis/{invoice['invoice_id']}/pdf").status_code == 404


# --- Relances ---
def _year_of(client, shop, day):
    """Exercice qui contient ce jour, ouvert au besoin : les tests passent aussi début janvier."""
    years = client.get(shop[0]).json()["fiscal_years"]
    found = next((y for y in years if y["start_date"] <= str(day) <= y["end_date"]), None)
    if found is None:
        body = {"label": f"Exercice {day.year}", "millesime": day.year, "start_date": f"{day.year}-01-01", "end_date": f"{day.year}-12-31"}
        found = client.post(f"{shop[0]}/fiscal-years", json=body).json()
    return found["id"]


def _invoice(client, shop, buyer, days_late, ht=1000):
    due = TODAY - timedelta(days=days_late)
    issued = due - timedelta(days=30)
    if issued > TODAY:
        issued = TODAY
    body = {
        "fiscal_year_id": _year_of(client, shop, issued), "third_party_id": buyer["id"], "doc_type": "FACTURE", "issue_date": str(issued), "due_date": str(due),
        "description": "Portes", "lines": [{"description": "Portes", "quantity": 1, "unit_price": ht, "tva_rate": 20}],
    }
    res = client.post(f"{shop[0]}/v3/crm/documents", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _reminders(client, shop):
    return client.get(f"{shop[0]}/entreprise/relances").json()


def test_only_invoices_past_their_due_date_are_to_be_reminded(client, shop):
    buyer = _client(client, shop)
    late = _invoice(client, shop, buyer, 12)
    paid = _invoice(client, shop, buyer, 11)
    credited = _invoice(client, shop, buyer, 10)
    _invoice(client, shop, buyer, -15)
    client.patch(f"{shop[0]}/v3/crm/documents/{paid['id']}/pay")
    client.post(f"{shop[0]}/v3/crm/documents/{credited['id']}/credit-note")
    assert [(r["doc_number"], r["days_late"], r["amount_ttc"]) for r in _reminders(client, shop)] == [(late["doc_number"], 12, 1200)]


def test_the_reminder_is_written_and_gets_firmer(client, shop):
    late = _invoice(client, shop, _client(client, shop), 12)
    [first] = _reminders(client, shop)
    assert (first["level"], first["email"]) == (1, "compta@hotelduport.fr")
    for expected in (late["doc_number"], "1 200,00 €", "Menuiserie Lafarge"):
        assert expected in first["message"].replace("\u00a0", " ")
    assert "mise en demeure" not in first["message"].lower()

    noted = client.post(f"{shop[0]}/entreprise/relances/{late['id']}", json={"message": first["message"]}).json()
    assert noted == {"reminder_count": 1}
    [second] = _reminders(client, shop)
    assert (second["level"], second["last_reminder_on"]) == (2, str(TODAY))
    client.post(f"{shop[0]}/entreprise/relances/{late['id']}", json={"message": second["message"]})
    [third] = _reminders(client, shop)
    assert third["level"] == 3 and "mise en demeure" in third["message"].lower()


def test_a_noted_reminder_appears_in_the_client_file(client, shop):
    buyer = _client(client, shop)
    late = _invoice(client, shop, buyer, 12)
    client.post(f"{shop[0]}/entreprise/relances/{late['id']}", json={"message": "Bonjour, un rappel."})
    [exchange] = client.get(f"{shop[0]}/entreprise/clients/{buyer['id']}").json()["exchanges"]
    assert exchange["content"] == "Bonjour, un rappel." and late["doc_number"] in exchange["subject"]


def test_a_paid_invoice_is_not_reminded(client, shop):
    paid = _invoice(client, shop, _client(client, shop), 12)
    client.patch(f"{shop[0]}/v3/crm/documents/{paid['id']}/pay")
    assert client.post(f"{shop[0]}/entreprise/relances/{paid['id']}", json={"message": "Rappel"}).status_code == 409


# --- Fiche client ---
def test_the_client_file_gathers_everything_about_the_client(client, shop):
    buyer = _client(client, shop)
    other = _client(client, shop, name="Garage Bonnet")
    deal = _deal(client, shop, client_id=buyer["id"])
    _deal(client, shop, client_id=other["id"], title="Autre affaire")
    late = _invoice(client, shop, buyer, 12)
    paid = _invoice(client, shop, buyer, 11, ht=300)
    client.patch(f"{shop[0]}/v3/crm/documents/{paid['id']}/pay")
    client.post(f"{shop[0]}/crm/tasks", json={"third_party_id": buyer["id"], "titre": "Rappeler l'hôtel", "echeance": str(TODAY)})
    client.post(f"{shop[0]}/crm/reclamations", json={"third_party_id": buyer["id"], "objet": "Porte qui frotte"})
    file = client.get(f"{shop[0]}/entreprise/clients/{buyer['id']}").json()
    assert [d["id"] for d in file["deals"]] == [deal["id"]]
    assert {d["doc_number"] for d in file["documents"]} == {late["doc_number"], paid["doc_number"]}
    assert file["totals"] == {"billed_ht": 1300, "unpaid_ttc": 1200, "late_ttc": 1200}
    assert [t["title"] for t in file["tasks"]] == ["Rappeler l'hôtel"]
    assert [c["subject"] for c in file["claims"]] == ["Porte qui frotte"]


# --- Agenda ---
def test_the_agenda_gathers_tasks_meetings_and_due_dates(client, shop):
    buyer = _client(client, shop)
    quote = _quote(client, shop, _deal(client, shop, client_id=buyer["id"])["id"], validity_days=5)
    client.post(f"{shop[0]}/crm/tasks", json={"third_party_id": buyer["id"], "titre": "Préparer le chantier", "echeance": str(TODAY + timedelta(days=1))})
    meeting = f"{TODAY + timedelta(days=2)}T10:00:00"
    client.post(f"{shop[0]}/crm/activities", json={"third_party_id": buyer["id"], "type_activite": "rendez_vous", "objet": "Prise de cotes", "debut": meeting})
    client.post(f"{shop[0]}/crm/tasks", json={"titre": "Trop loin", "echeance": str(TODAY + timedelta(days=30))})
    events = client.get(f"{shop[0]}/entreprise/agenda", params={"start": str(TODAY), "end": str(TODAY + timedelta(days=7))}).json()
    assert [(e["kind"], e["title"], e["customer"]) for e in events] == [
        ("TACHE", "Préparer le chantier", "Hôtel du Port"), ("RENDEZ_VOUS", "Prise de cotes", "Hôtel du Port"),
        ("DEVIS", f"Fin de validité du devis {quote['doc_number']}", "Hôtel du Port"),
    ]


# --- Tableau de bord ---
def test_the_dashboard_of_a_new_company_is_empty_but_readable(client, shop):
    board = client.get(f"{shop[0]}/entreprise/tableau-de-bord").json()
    assert board["sales"] == {"month_ht": 0, "year_ht": 0}
    assert len(board["months"]) == 12 and board["months"][-1] == {"month": f"{TODAY:%Y-%m}", "ht": 0}
    assert board["unpaid"] == {"count": 0, "ttc": 0, "late_count": 0, "late_ttc": 0}
    assert board["best_clients"] == []


def test_the_dashboard_adds_up_sales_quotes_and_unpaid_invoices(client, shop):
    buyer = _client(client, shop)
    _invoice(client, shop, buyer, 12, ht=500)
    won = _quote(client, shop, _deal(client, shop, client_id=buyer["id"])["id"])
    client.post(f"{shop[0]}/v3/crm/documents/{won['id']}/convert")
    _quote(client, shop, _deal(client, shop, client_id=buyer["id"], title="Fenêtres")["id"], lines=LINES[:1])
    client.post(f"{shop[0]}/crm/tasks", json={"titre": "En retard", "echeance": str(TODAY - timedelta(days=1))})
    client.post(f"{shop[0]}/crm/tasks", json={"titre": "Du jour", "echeance": str(TODAY)})
    client.post(f"{shop[0]}/crm/reclamations", json={"third_party_id": buyer["id"], "objet": "Porte qui frotte"})
    board = client.get(f"{shop[0]}/entreprise/tableau-de-bord").json()
    assert board["sales"]["month_ht"] == 1040 and board["months"][-1]["ht"] == 1040
    assert board["quotes"] == {"pending_count": 1, "pending_ht": 840, "expired_count": 0}
    assert board["unpaid"] == {"count": 2, "ttc": 1764, "late_count": 1, "late_ttc": 600}
    assert board["deals"]["open_ht"] == 840 and board["deals"]["success_rate"] == 100
    assert board["tasks"] == {"late": 1, "today": 1} and board["claims_open"] == 1
    assert board["best_clients"] == [{"id": buyer["id"], "name": "Hôtel du Port", "ht": 1540}]


def test_a_credit_note_lowers_the_sales(client, shop):
    invoice = client.post(
        f"{shop[0]}/v3/crm/documents/{_quote(client, shop, _deal(client, shop, client_id=_client(client, shop)['id'])['id'])['id']}/convert"
    ).json()
    client.post(f"{shop[0]}/v3/crm/documents/{invoice['invoice_id']}/credit-note")
    board = client.get(f"{shop[0]}/entreprise/tableau-de-bord").json()
    assert board["sales"]["month_ht"] == 0 and board["unpaid"]["count"] == 0


# --- Cloisonnement et sauvegarde ---
def test_one_company_never_reaches_the_records_of_another(client, shop):
    client.put("/api/usage", json={"usage": "CABINET"})
    other = f"/api/companies/{new_company(client, initial_millesime=TODAY.year)['id']}/entreprise"
    mine = f"{shop[0]}/entreprise"
    buyer = _client(client, shop)
    contact = client.post(f"{mine}/clients/{buyer['id']}/contacts", json={"name": "Anne Roux"}).json()
    item = client.post(f"{mine}/catalogue", json=DOOR).json()
    deal = _deal(client, shop, client_id=buyer["id"])
    quote = _quote(client, shop, deal["id"])
    late = _invoice(client, shop, buyer, 12)
    answers = {
        "fiche": client.get(f"{other}/clients/{buyer['id']}"),
        "contact": client.put(f"{other}/clients/{buyer['id']}/contacts/{contact['id']}", json={"name": "X"}),
        "article": client.put(f"{other}/catalogue/{item['id']}", json=DOOR),
        "affaire pour ce client": client.post(f"{other}/affaires", json={"title": "X", "client_id": buyer["id"]}),
        "devis": client.post(f"{other}/affaires/{deal['id']}/devis", json={"lines": LINES}),
        "étape": client.post(f"{other}/affaires/{deal['id']}/etape", json={"stage_id": 1}),
        "suppression": client.delete(f"{other}/affaires/{deal['id']}"),
        "décision": client.post(f"{other}/devis/{quote['id']}/decision", json={"accepted": True}),
        "pdf": client.get(f"{other}/devis/{quote['id']}/pdf"),
    }
    assert {name: r.status_code for name, r in answers.items()} == dict.fromkeys(answers, 404)
    assert client.post(f"{other}/relances/{late['id']}", json={"message": "X"}).status_code == 409
    assert client.get("/api/companies/999999/entreprise/clients").status_code == 404


def test_the_crm_survives_a_backup_and_a_restore(client, shop):
    buyer = _client(client, shop)
    client.post(f"{shop[0]}/entreprise/clients/{buyer['id']}/contacts", json={"name": "Anne Roux", "main": True})
    client.post(f"{shop[0]}/entreprise/catalogue", json=DOOR)
    deal = _deal(client, shop, client_id=buyer["id"])
    quote = _quote(client, shop, deal["id"])
    _decide(client, shop, quote["id"], False, reason="Trop cher")
    archive = client.get(f"/api/system/backup/dossiers/download?company_ids={shop[1]['id']}").content

    client.delete(f"{shop[0]}/entreprise/affaires/{deal['id']}")
    client.delete(f"{shop[0]}/entreprise/catalogue/{client.get(f'{shop[0]}/entreprise/catalogue').json()[0]['id']}")
    res = client.post("/api/system/backup/dossiers/restore", files={"file": ("dossier.zip", archive, "application/zip")})
    assert res.status_code == 200, res.text

    company = next(c for c in client.get("/api/companies").json() if c["siren"] == shop[1]["siren"])
    back = (f"/api/companies/{company['id']}", company)
    [found] = client.get(f"{back[0]}/entreprise/clients").json()
    assert [c["name"] for c in client.get(f"{back[0]}/entreprise/clients/{found['id']}").json()["contacts"]] == ["Anne Roux"]
    assert [i["reference"] for i in client.get(f"{back[0]}/entreprise/catalogue").json()] == ["PORTE-80"]
    [lost] = [d for c in _board(client, back)["columns"] for d in c["deals"]]
    assert (lost["lost_reason"], lost["client_id"], [q["doc_number"] for q in lost["quotes"]]) == ("Trop cher", found["id"], [quote["doc_number"]])
