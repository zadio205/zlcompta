"""Connecteur IA de la version entreprise : un assistant lit et tient les ventes et les achats, dans les limites de sa clé."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import TestClient as StarletteClient

from app.main import app
from app.mcp_server.server import build_http_app

from helpers import new_company
from test_mcp_server import BASE, McpSession

TODAY = date.today()
WRITE = ["lecture", "revision", "saisie"]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def shop(client):
    for c in client.get("/api/companies").json():
        if not c["archived_at"]:
            client.post(f"/api/companies/{c['id']}/archive")
    client.put("/api/usage", json={"usage": "ENTREPRISE"})
    company = new_company(client, name="Menuiserie Lafarge", initial_millesime=TODAY.year)
    yield f"/api/companies/{company['id']}", company
    client.put("/api/usage", json={"usage": "CABINET"})


@pytest.fixture()
def assistant(client, shop):
    """Ouvre une session d'assistant avec les droits demandés ; son dossier est rempli d'office."""
    with StarletteClient(build_http_app(BASE), base_url=BASE) as http:
        def connect(scopes=WRITE, company_ids=None):
            token = client.post("/api/mcp/tokens", json={"name": "Assistant", "scopes": scopes, "company_ids": company_ids or [shop[1]["id"]]}).json()["token"]
            session = McpSession(http, token)
            return lambda tool, **args: session.call(tool, company_id=shop[1]["id"], **args), session
        yield connect


def _ok(answer):
    done, result = answer
    assert done, result
    return result


def _tools(session):
    return {t["name"]: t for t in session.list_tools()}


# --- Ce que l'assistant voit ---
def test_the_company_version_offers_its_own_tools_and_not_those_of_a_cabinet(assistant):
    tools = _tools(assistant()[1])
    assert {"tableau_de_bord", "lister_clients", "creer_devis", "enregistrer_achat", "noter_paiement_achat", "etats_financiers", "tva_a_payer"} <= set(tools)
    assert not {"saisir_ecriture", "liasse_fiscale", "annoter_compte", "importer_fichier", "revue_crm"} & set(tools)
    assert len(tools) <= 40  # au-delà, plusieurs assistants n'en chargent qu'une partie


def test_a_cabinet_keeps_its_tools(client):
    client.put("/api/usage", json={"usage": "CABINET"})
    token = client.post("/api/mcp/tokens", json={"name": "Cabinet", "scopes": WRITE}).json()["token"]
    with StarletteClient(build_http_app(BASE), base_url=BASE) as http:
        tools = _tools(McpSession(http, token))
    assert "saisir_ecriture" in tools and "creer_devis" not in tools


def test_reading_tools_are_announced_as_such(assistant):
    tools = _tools(assistant()[1])
    assert tools["lister_achats"]["annotations"]["readOnlyHint"] is True
    assert tools["enregistrer_achat"]["annotations"]["readOnlyHint"] is False


def test_nothing_offered_deletes_sends_or_issues_an_invoice(assistant):
    """Une facture émise est numérotée, scellée et validée : c'est l'affaire d'une personne."""
    names = " ".join(_tools(assistant()[1]))
    assert not any(word in names for word in ("supprimer", "envoyer", "facturer", "valider"))


# --- Droits ---
def test_a_reading_key_changes_nothing(client, shop, assistant):
    call, _ = assistant(["lecture"])
    assert _ok(call("lister_clients"))["clients"] == []
    done, reason = call("enregistrer_client", nom="Hôtel du Port")
    assert not done and "Accès refusé" in reason
    assert client.get(f"{shop[0]}/entreprise/clients").json() == []


def test_a_key_does_not_open_another_company(client, shop, assistant):
    call, _ = assistant(company_ids=[shop[1]["id"] + 1000])
    assert not call("lister_clients")[0] and not call("enregistrer_client", nom="X")[0]


# --- Ventes ---
def test_an_assistant_carries_a_sale_from_the_contact_to_the_answer(client, shop, assistant):
    call, _ = assistant()
    deal = _ok(call("creer_affaire", titre="Portes du 1er étage", nouveau_client="Hôtel du Port", email="compta@hotelduport.fr", montant_ht=1000))
    lines = [{"description": "Porte en chêne", "quantite": 2, "prix_unitaire_ht": 420, "taux_tva": 10}]
    tried = _ok(call("creer_devis", affaire_id=deal["id"], lignes=lines, simulation=True))
    assert (tried["simulation"], tried["montant_ht"], tried["montant_ttc"]) == (True, 840, 924)
    assert _ok(call("lister_devis_factures"))["documents"] == []

    quote = _ok(call("creer_devis", affaire_id=deal["id"], lignes=lines))
    assert quote["amount_ttc"] == 924
    [found] = _ok(call("lister_devis_factures", type_document="DEVIS"))["documents"]
    assert (found["numero"], found["client"], found["montant_ttc"], found["statut"]) == (quote["doc_number"], "Hôtel du Port", 924, "EMIS")

    assert _ok(call("repondre_devis", devis_id=quote["id"], accepte=True))["status"] == "ACCEPTE"
    assert _ok(call("tableau_de_bord"))["deals"]["won_count"] == 1
    [buyer] = _ok(call("lister_clients", recherche="hotel"))["clients"]
    assert _ok(call("fiche_client", client_id=buyer["id"]))["documents"][0]["doc_number"] == quote["doc_number"]


def test_an_assistant_corrects_a_client_without_erasing_the_rest(client, shop, assistant):
    call, _ = assistant()
    made = _ok(call("enregistrer_client", nom="Hôtel du Port", ville="Lyon", delai_paiement_jours=45))
    changed = _ok(call("enregistrer_client", client_id=made["id"], telephone="04 78 00 00 00"))
    assert (changed["name"], changed["city"], changed["payment_terms_days"], changed["phone"]) == ("Hôtel du Port", "Lyon", 45, "04 78 00 00 00")
    assert len(client.get(f"{shop[0]}/entreprise/clients").json()) == 1
    assert _ok(call("enregistrer_contact", client_id=made["id"], nom="Anne Roux", principal=True))["main"] is True


def test_an_assistant_keeps_the_catalogue(client, shop, assistant):
    call, _ = assistant()
    item = _ok(call("enregistrer_article", designation="Porte en chêne", prix_ht=420, taux_tva=10, reference="PORTE-80"))
    _ok(call("enregistrer_article", article_id=item["id"], prix_ht=450))
    [kept] = _ok(call("lister_catalogue"))["articles"]
    assert (kept["designation"], kept["price_ht"], kept["tva_rate"]) == ("Porte en chêne", 450, 10)


def test_an_assistant_moves_an_open_deal_but_declares_no_victory(client, shop, assistant):
    call, _ = assistant()
    deal = _ok(call("creer_affaire", titre="Escalier", nouveau_client="Mairie"))
    stages = {s["nom"]: s["id"] for s in _ok(call("lister_affaires"))["stages"]}
    natures = {s["nature"]: s["id"] for s in _ok(call("lister_affaires"))["stages"]}
    _ok(call("modifier_affaire", affaire_id=deal["id"], etape_id=stages["Devis remis"], montant_ht=5000))
    [column] = [c for c in _ok(call("lister_affaires"))["columns"] if c["deals"]]
    assert (column["stage"]["nom"], column["deals"][0]["amount_ht"], column["deals"][0]["title"]) == ("Devis remis", 5000, "Escalier")
    done, reason = call("modifier_affaire", affaire_id=deal["id"], etape_id=natures["gagnee"])
    assert not done and "devis" in reason


def _late_invoice(client, shop):
    """Facture émise et échue le même jour, hier au plus tard dans l'exercice en cours."""
    buyer = client.post(f"{shop[0]}/entreprise/clients", json={"name": "Hôtel du Port", "address": "2 rue du Port", "postal_code": "69002", "city": "Lyon"}).json()
    day = TODAY - timedelta(days=1)
    if day.year < TODAY.year:
        pytest.skip("Le 1er janvier, hier n'est pas dans l'exercice ouvert.")
    body = {
        "fiscal_year_id": shop[1]["fiscal_years"][0]["id"], "third_party_id": buyer["id"], "doc_type": "FACTURE", "issue_date": str(day), "due_date": str(day),
        "description": "Portes", "lines": [{"description": "Portes", "quantity": 1, "unit_price": 1000, "tva_rate": 20}],
    }
    res = client.post(f"{shop[0]}/v3/crm/documents", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def test_an_assistant_follows_unpaid_invoices(client, shop, assistant):
    call, _ = assistant()
    late = _late_invoice(client, shop)
    [reminder] = _ok(call("factures_a_relancer"))["factures"]
    assert reminder["id"] == late["id"] and "facture" in reminder["message"]
    assert _ok(call("noter_relance", facture_id=late["id"], message=reminder["message"]))["reminder_count"] == 1
    assert [d["id"] for d in _ok(call("lister_devis_factures", seulement_impayees=True))["documents"]] == [late["id"]]
    _ok(call("noter_facture_payee", facture_id=late["id"]))
    assert _ok(call("factures_a_relancer"))["factures"] == []
    done, reason = call("noter_facture_payee", facture_id=late["id"])
    assert not done and "déjà" in reason


# --- Achats ---
BILL = {"numero": "2025-118", "date_facture": str(TODAY), "montant_ht": 1000, "nature": "MATIERES", "nouveau_fournisseur": "Scierie du Nord"}


def test_an_assistant_enters_a_purchase_after_a_trial(client, shop, assistant):
    call, _ = assistant()
    tried = _ok(call("enregistrer_achat", **BILL, simulation=True))
    assert (tried["simulation"], tried["amount_ttc"], tried["due_date"]) == (True, 1200, str(TODAY + timedelta(days=30)))
    assert _ok(call("lister_achats"))["items"] == [] and _ok(call("lister_fournisseurs"))["fournisseurs"] == []

    made = _ok(call("enregistrer_achat", **BILL))
    assert (made["status"], made["entry_status"]) == ("A_PAYER", "OUVERTE")
    done, reason = call("enregistrer_achat", **BILL)
    assert not done and "déjà enregistrée" in reason


def test_an_assistant_notes_and_undoes_a_payment(client, shop, assistant):
    call, _ = assistant()
    made = _ok(call("enregistrer_achat", **BILL))
    assert _ok(call("noter_paiement_achat", achat_id=made["id"], date_paiement=str(TODAY), moyen="CB"))["status"] == "PAYEE"
    assert _ok(call("lister_achats", statut="A_PAYER"))["items"] == []
    assert _ok(call("annuler_paiement_achat", achat_id=made["id"]))["status"] == "A_PAYER"


def test_the_agenda_gathers_due_dates_and_tasks(client, shop, assistant):
    call, _ = assistant()
    _ok(call("enregistrer_achat", **BILL, echeance=str(TODAY + timedelta(days=5))))
    buyer = _ok(call("enregistrer_client", nom="Hôtel du Port"))
    task = _ok(call("creer_tache_crm", titre="Rappeler", echeance=str(TODAY + timedelta(days=2)), client_id=buyer["id"]))
    span = {"debut": str(TODAY), "fin": str(TODAY + timedelta(days=10))}
    assert [e["kind"] for e in _ok(call("agenda", **span))["evenements"]] == ["TACHE", "ACHAT"]
    _ok(call("terminer_tache", tache_id=task["tache_id"]))
    assert [e["kind"] for e in _ok(call("agenda", **span))["evenements"]] == ["ACHAT"]


# --- Erreurs et trace ---
def test_a_wrong_value_is_explained_and_changes_nothing(client, shop, assistant):
    call, _ = assistant()
    done, reason = call("enregistrer_client", nom="Hôtel", siren="123456789")
    assert not done and "SIREN" in reason
    done, reason = call("enregistrer_client", nom="Hôtel", delai_paiement_jours=900)
    assert not done and "payment_terms_days" in reason and "Erreur interne" not in reason
    assert client.get(f"{shop[0]}/entreprise/clients").json() == []


def test_each_change_is_signed_by_the_assistant(client, shop, assistant):
    call, _ = assistant()
    made = _ok(call("enregistrer_achat", **BILL))
    assert len(made["audit_hash"]) == 64
    blocks = client.get(f"{shop[0]}/paf-chain").json()["blocks"]
    signed = [b for b in blocks if b["event_type"] == "MCP_ACHAT"]
    assert len(signed) == 1 and "Assistant" in signed[0]["actor_name"]
    logged = client.get("/api/mcp/logs").json()
    assert any(entry["tool_name"] == "enregistrer_achat" and entry["status"] == "OK" for entry in logged)
