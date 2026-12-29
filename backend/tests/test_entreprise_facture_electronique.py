"""Facture électronique d'une entreprise par Super PDP : envoi, réception et statuts, face à une fausse plateforme locale."""
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.database import DATA_DIR, SessionLocal
from app.main import app
from app.models import ElectronicInvoice, ElectronicInvoiceEvent
from app.services import e_invoicing
from app.services.cii import parse_cii
from app.services.pdf_engine import build_facturx_hybrid_pdf

from helpers import ADDRESS, new_company, random_siren
from superpdp_fake import FakePlatform, supplier_xml, xml_of

TODAY = date.today()
BUYER = "552100554"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        e_invoicing.stop()  # chaque échange est demandé par le test, sauf celui de l'arrière-plan
        yield c


@pytest.fixture()
def platform(monkeypatch):
    fake = FakePlatform().start()
    monkeypatch.setenv("ZLCOMPTA_SUPERPDP_URL", fake.url)
    yield fake
    fake.http.shutdown()


def _archive_all(client):
    """La version entreprise ne tient qu'un dossier actif."""
    client.put("/api/usage", json={"usage": "CABINET"})
    for company in client.get("/api/companies").json():
        if not company["archived_at"]:
            assert client.post(f"/api/companies/{company['id']}/archive").status_code == 200


class Shop:
    def __init__(self, client, platform):
        self.client, self.platform = client, platform
        _archive_all(client)
        self.company = new_company(client, name="Menuiserie Lafarge", initial_millesime=TODAY.year)
        self.root = f"/api/companies/{self.company['id']}"
        self.year = next(y for y in self.company["fiscal_years"] if y["millesime"] == TODAY.year)
        assert client.put("/api/usage", json={"usage": "ENTREPRISE"}).status_code == 200

    def call(self, method, path="", ok=True, **kw):
        res = self.client.request(method, f"{self.root}/entreprise{path}", **kw)
        assert not ok or res.status_code == 200, res.text
        return res.json() if ok else res

    def ask(self, method, path="", ok=True, **kw):
        return self.call(method, f"/facture-electronique{path}", ok, **kw)

    def state(self):
        return self.ask("GET")

    def link(self, **account):
        self.account = self.platform.open_account(account.pop("siren", self.company["siren"]), **account)
        return self.connect(self.account)

    def connect(self, account, ok=True):
        return self.ask("POST", "/connexion", ok, json={k: account[k] for k in ("client_id", "client_secret")})

    def customer(self, name="Hôtel du Port", siren=BUYER, **over):
        if siren == BUYER:
            self.platform.directory.add(BUYER)
        return self.call("POST", "/clients", json={"name": name, "siren": siren, **ADDRESS, **over})

    def sell(self, buyer, amount=500, account="706000", kind="FACTURE", day=TODAY):
        body = {
            "fiscal_year_id": self.year["id"], "third_party_id": buyer["id"], "doc_type": kind, "issue_date": str(day), "due_date": str(day + timedelta(days=30)),
            "description": "Pose de portes", "lines": [{"description": "Pose de portes", "quantity": 1, "unit_price": amount, "tva_rate": 20, "account_num": account}],
        }
        res = self.client.post(f"{self.root}/v3/crm/documents", json=body)
        assert res.status_code == 200, res.text
        return res.json()

    def document(self, doc_id, action, method="POST", **body):
        res = self.client.request(method, f"{self.root}/v3/crm/documents/{doc_id}/{action}", json=body or None)
        assert res.status_code == 200, res.text
        return res.json()

    def documents(self):
        return {d["doc_number"]: d for d in self.client.get(f"{self.root}/v3/crm?fiscal_year_id={self.year['id']}").json()["documents"]}

    def waiting(self, number=None):
        rows = self.state()["waiting"]
        return next((r for r in rows if r["number"] == number), None) if number else rows

    def send(self, *numbers, ok=True):
        ids = [self.waiting(n)["invoice_id"] for n in numbers]
        return self.ask("POST", "/envoi", ok, json={"invoice_ids": ids})

    def refresh(self):
        return self.ask("POST", "/actualisation")

    def sent(self, number):
        return next(r for r in self.state()["sent"] if r["number"] == number)

    def received(self, number):
        return next(r for r in self.state()["received"] if r["number"] == number)

    def supplier_pdf(self, number="SN-12", siren="732829320", xml_change=lambda x: x):
        """Facture d'un fournisseur équipé d'un logiciel conforme, adressée à cette entreprise."""
        xml = supplier_xml(number, siren, self.company["siren"])
        return build_facturx_hybrid_pdf(xml_change(xml))


@pytest.fixture()
def shop(client, platform):
    one = Shop(client, platform)
    yield one
    if one.state()["linked"]:
        one.ask("DELETE")
    _archive_all(client)


# --- Se relier ---
def test_the_company_links_its_own_account(shop):
    before = shop.state()
    assert not before["linked"] and before["waiting"] == []
    state = shop.link()
    assert state["linked"] and state["env"] == "production" and state["account_name"] == "Menuiserie Lafarge"
    assert state["address"] == shop.company["siren"] and state["reception_open"] and not state["vat_regime_missing"]
    assert not state["auto"] and state["since"] == str(TODAY)
    saved = (DATA_DIR / "superpdp.json").read_text()
    assert shop.account["client_secret"] not in saved and shop.account["client_secret"] not in str(state)


def test_a_wrong_unverified_or_foreign_account_is_refused(shop, platform):
    wrong = shop.connect({"client_id": "app-9", "client_secret": "faux"}, ok=False)
    assert wrong.status_code == 400 and "identifiants" in wrong.json()["detail"]
    pending = shop.connect(platform.open_account(shop.company["siren"], verified=False), ok=False)
    assert pending.status_code == 400 and "vérifi" in pending.json()["detail"]
    other = shop.connect(platform.open_account(random_siren(), name="Autre SARL"), ok=False)
    assert other.status_code == 400 and "Autre SARL" in other.json()["detail"]
    platform.down = True
    assert shop.connect(platform.open_account(shop.company["siren"]), ok=False).status_code == 502
    assert not shop.state()["linked"]


def test_a_sandbox_account_is_accepted_and_says_so(shop, platform):
    state = shop.link(env="sandbox", name="Burger Queen")
    assert state["env"] == "sandbox" and state["address"] == shop.account["address"]
    platform.directory.add("315143296_9")
    buyer = shop.customer(electronic_address="315143296_9")
    number = shop.sell(buyer)["doc_number"]
    shop.send(number)
    assert platform.posted[0]["seller"] == shop.account["address"] and platform.posted[0]["buyer"] == "315143296_9"
    # Un essai au bac à sable ne compte pas : la facture reste à envoyer pour de vrai
    shop.link()
    assert shop.waiting(number)


def test_reception_and_vat_regime_left_unset_are_pointed_out(shop):
    state = shop.link(reception=False, vat_regime="")
    assert not state["reception_open"] and state["vat_regime_missing"]


def test_it_belongs_to_the_enterprise_edition(client, platform):
    company = new_company(client)
    assert client.get(f"/api/companies/{company['id']}/entreprise/facture-electronique").status_code == 403


# --- Envoyer ---
def test_nothing_leaves_without_a_decision(shop, platform):
    number = shop.sell(shop.customer())["doc_number"]
    shop.link()
    shop.refresh()
    assert platform.posted == [] and shop.waiting(number)["blocker"] == ""


def test_an_invoice_reaches_the_platform_with_both_addresses(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    shop.send(number)
    (posted,) = platform.posted
    assert (posted["rule"], posted["seller"], posted["buyer"]) == ("B2B", shop.company["siren"], BUYER)
    assert parse_cii(posted["xml"]).number == number
    assert shop.sent(number)["status"] == "DEPOSEE" and shop.waiting() == []
    # La copie gardée par l'entreprise est exactement celle qui est partie
    kept = shop.client.get(f"{shop.root}/facturx/{shop.documents()[number]['facturx_id']}/pdf").content
    assert xml_of(kept) == posted["xml"]


def test_an_invoice_is_never_sent_twice(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    row = shop.waiting(number)
    shop.send(number)
    again = shop.ask("POST", "/envoi", ok=False, json={"invoice_ids": [row["invoice_id"]]})
    assert again.status_code == 409 and len(platform.posted) == 1


def test_a_lost_answer_does_not_send_a_second_copy(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    platform.lose_answers = True
    assert shop.send(number, ok=False).status_code == 502
    platform.lose_answers = False
    assert shop.waiting(number) is None and shop.sent(number)["status"] == "ENVOI"
    shop.refresh()
    assert shop.sent(number)["status"] == "DEPOSEE" and len(platform.posted) == 1


def test_a_platform_down_keeps_the_invoice_to_send(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    platform.down = True
    assert shop.send(number, ok=False).status_code == 502
    platform.down = False
    with SessionLocal() as db:  # sans trace chez Super PDP après dix minutes, elle n'est jamais arrivée
        for row in db.query(ElectronicInvoice).filter(ElectronicInvoice.company_id == shop.company["id"]):
            row.sent_at -= timedelta(minutes=20)
        db.commit()
    shop.refresh()
    assert shop.waiting(number) and platform.posted == []


def test_what_is_missing_is_said_before_sending(shop):
    shop.link()
    unknown = shop.sell(shop.customer("Atelier Sans SIREN", siren=""))["doc_number"]
    person = shop.sell(shop.customer("Camille Martin", siren="", consumer=True))["doc_number"]
    abroad = shop.sell(shop.customer("Café de Bruxelles", siren="", country="BE"))["doc_number"]
    assert "SIREN" in shop.waiting(unknown)["blocker"]
    assert "e-mail" in shop.waiting(person)["blocker"]
    assert "étranger" in shop.waiting(abroad)["blocker"]
    assert shop.send(unknown, ok=False).status_code == 409


def test_a_missing_siren_added_later_unblocks_the_invoice(shop, platform):
    shop.link()
    buyer = shop.customer(siren="")
    number = shop.sell(buyer)["doc_number"]
    platform.directory.add(BUYER)
    shop.call("PUT", f"/clients/{buyer['id']}", json={**buyer, "siren": BUYER})
    shop.send(number)
    assert parse_cii(platform.posted[0]["xml"]).buyer.siren == BUYER


def test_a_consumer_invoice_is_declared_as_such(shop, platform):
    shop.link()
    number = shop.sell(shop.customer("Camille Martin", siren="", consumer=True, email="camille@exemple.fr"))["doc_number"]
    shop.send(number)
    (posted,) = platform.posted
    assert (posted["rule"], posted["buyer"]) == ("B2C", "camille@exemple.fr")


def test_an_unknown_address_is_explained_then_corrected(shop, platform):
    shop.link()
    buyer = shop.customer(siren="732829320")
    number = shop.sell(buyer)["doc_number"]
    shop.send(number)
    failed = shop.sent(number)
    assert failed["status"] == "ERREUR" and "annuaire" in failed["reason"] and failed["can_resend"]
    platform.directory.add("732829320_COMPTA")
    shop.call("PUT", f"/clients/{buyer['id']}", json={**buyer, "electronic_address": "732829320_COMPTA"})
    shop.ask("POST", f"/factures/{failed['id']}/renvoi")
    shop.send(number)
    assert platform.posted[0]["buyer"] == "732829320_COMPTA" and shop.sent(number)["status"] == "DEPOSEE"


def test_the_client_address_is_checked(shop):
    body = {"name": "Hôtel du Port", "siren": BUYER, **ADDRESS}
    assert shop.call("POST", "/clients", ok=False, json={**body, "electronic_address": "pas une adresse"}).status_code == 422
    assert shop.call("POST", "/clients", ok=False, json={**body, "electronic_address": "732829320_COMPTA"}).status_code == 400  # celle d'une autre entreprise
    kept = shop.call("POST", "/clients", json={**body, "electronic_address": f"{BUYER}_COMPTA"})
    assert kept["electronic_address"] == f"{BUYER}_COMPTA" and kept["consumer"] is False


def test_automatic_sending_starts_when_it_is_turned_on(shop, platform):
    shop.link()
    buyer = shop.customer()
    number = shop.sell(buyer)["doc_number"]
    shop.ask("PUT", json={"auto": True, "since": str(TODAY + timedelta(days=1))})
    shop.refresh()
    assert platform.posted == []
    shop.ask("PUT", json={"auto": True, "since": str(TODAY)})
    shop.refresh()
    assert [parse_cii(p["xml"]).number for p in platform.posted] == [number]
    shop.ask("PUT", json={"auto": False, "since": str(TODAY)})
    kept = shop.sell(buyer)["doc_number"]
    shop.refresh()
    assert shop.waiting(kept) and len(platform.posted) == 1


# --- Suivre ---
def test_statuses_come_back_in_plain_words(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    shop.send(number)
    remote = platform.posted[0]["id"]
    platform.process(remote)
    shop.refresh()
    assert shop.sent(number)["status"] == "RECUE"
    platform.process(remote, "ppf:f1", "fr:205")
    shop.refresh()
    assert shop.sent(number)["status"] == "APPROUVEE"


def test_a_refusal_shows_its_reason_and_waits_for_a_decision(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    shop.send(number)
    platform.process(platform.posted[0]["id"])
    platform.add_event(platform.posted[0]["id"], "fr:210", "CONTRAT_TERM", "Chantier annulé")
    shop.refresh()
    refused = shop.sent(number)
    assert refused["status"] == "REFUSEE" and "Contrat terminé" in refused["reason"] and "Chantier annulé" in refused["reason"]
    assert not refused["can_resend"]  # une facture refusée s'annule par un avoir
    assert shop.call("GET", "/tableau-de-bord")["e_invoicing"]["to_fix"] == 1
    shop.ask("POST", f"/factures/{refused['id']}/classement")
    assert shop.call("GET", "/tableau-de-bord")["e_invoicing"]["to_fix"] == 0
    assert shop.waiting(number) is None


def test_a_rejected_invoice_can_leave_again(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    shop.send(number)
    event = platform.add_event(platform.posted[0]["id"], "api:invalid")
    event["data"] = {"reason": "BR-FR-05 : mention manquante"}
    shop.refresh()
    rejected = shop.sent(number)
    assert rejected["status"] == "REJETEE" and "BR-FR-05" in rejected["reason"]
    shop.ask("POST", f"/factures/{rejected['id']}/renvoi")
    shop.send(number)
    shop.refresh()
    assert shop.sent(number)["status"] == "DEPOSEE" and [r["number"] for r in shop.state()["sent"]].count(number) == 1


def test_a_settled_invoice_is_declared_collected_once(shop, platform):
    shop.link()
    doc = shop.sell(shop.customer())
    shop.send(doc["doc_number"])
    shop.document(doc["id"], "pay", "PATCH")
    shop.refresh()
    remote = platform.posted[0]["id"]
    assert "fr:212" not in platform.codes(remote)  # Super PDP ne l'a pas encore traitée
    platform.process(remote)
    shop.refresh()
    shop.refresh()
    assert platform.codes(remote).count("fr:212") == 1
    assert shop.sent(doc["doc_number"])["status"] == "ENCAISSEE"


def test_a_credit_note_is_sent_with_the_invoice_it_cancels(shop, platform):
    shop.link()
    doc = shop.sell(shop.customer())
    shop.send(doc["doc_number"])
    credit = shop.document(doc["id"], "credit-note")["doc_number"]
    assert shop.waiting(credit)["amount_ttc"] == -600
    shop.send(credit)
    xml = platform.posted[1]["xml"]
    note = parse_cii(xml)
    assert note.is_credit_note and note.number == credit and note.amount_ttc == 600
    assert re.search(rf"<ram:InvoiceReferencedDocument><ram:IssuerAssignedID>{doc['doc_number']}</ram:IssuerAssignedID>", xml)
    assert shop.documents()[credit]["facturx_id"]


# --- Recevoir ---
def test_a_received_invoice_becomes_a_purchase(shop, platform):
    shop.link()
    remote = platform.deliver(shop.account, shop.supplier_pdf())
    shop.refresh()
    row = shop.received("SN-12")
    assert (row["party"], row["amount_ttc"], row["to_handle"]) == ("Scierie du Nord", 1200, True)
    assert shop.call("GET", "/tableau-de-bord")["e_invoicing"]["to_handle"] == 1
    assert shop.client.get(f"{shop.root}/v3/ged/{row['document_id']}/file").content.startswith(b"%PDF")

    read = shop.ask("GET", f"/factures/{row['id']}/lecture")
    assert (read["supplier"]["name"], read["number"], read["amount_ht"], read["amount_tva"]) == ("Scierie du Nord", "SN-12", 1000, 200)
    body = {"supplier": read["supplier"], "number": read["number"], "issue_date": read["issue_date"], "amount_ht": 1000, "tva_rate": 20, "nature": "MATIERES"}
    purchase = shop.ask("POST", f"/factures/{row['id']}/achat", json=body)
    assert purchase["document"]["id"] == row["document_id"] and purchase["entry_status"] == "OUVERTE"
    shop.refresh()
    assert not shop.received("SN-12")["to_handle"]
    assert platform.codes(remote).count("fr:204") == 1
    assert shop.ask("POST", f"/factures/{row['id']}/achat", ok=False, json={**body, "number": "SN-13"}).status_code == 409


def test_a_purchase_already_typed_is_recognised(shop, platform):
    shop.link()
    body = {"supplier": {"name": "Scierie du Nord", "siren": "732829320"}, "number": "sn-12", "issue_date": str(TODAY), "amount_ht": 1000, "nature": "MATIERES"}
    typed = shop.call("POST", "/achats", json=body)
    platform.deliver(shop.account, shop.supplier_pdf())
    shop.refresh()
    row = shop.received("SN-12")
    assert not row["to_handle"] and row["purchase_id"] == typed["id"]
    # L'original électronique est conservé, et rejoint l'achat saisi sans fichier
    assert row["document_id"] and shop.call("GET", "/achats")["items"][0]["document"]["id"] == row["document_id"]


def test_an_invoice_can_be_refused_or_disputed(shop, platform):
    shop.link()
    first, second = platform.deliver(shop.account, shop.supplier_pdf("SN-1")), platform.deliver(shop.account, shop.supplier_pdf("SN-2"))
    shop.refresh()
    refuse = lambda number, ok=True, **body: shop.ask("POST", f"/factures/{shop.received(number)['id']}/refus", ok, json=body)  # noqa: E731
    assert refuse("SN-1", ok=False, reason="PU_ERR", comment="Prix").status_code == 422  # un prix se conteste, il ne se refuse pas
    assert refuse("SN-1", ok=False, reason="DOUBLON", comment=" ").status_code == 422
    refuse("SN-1", reason="DOUBLON", comment="Déjà reçue en mars")
    assert shop.received("SN-1")["status"] == "REFUSEE" and not shop.received("SN-1")["to_handle"]
    shop.ask("POST", f"/factures/{shop.received('SN-2')['id']}/litige", json={"reason": "PU_ERR", "comment": "Prix du devis non repris"})
    assert shop.received("SN-2")["status"] == "LITIGE" and shop.received("SN-2")["to_handle"]
    assert "fr:210" in platform.codes(first) and "fr:207" in platform.codes(second)


def test_a_received_credit_note_is_filed_not_booked(shop, platform):
    shop.link()
    credit = lambda xml: xml.replace("<ram:TypeCode>380<", "<ram:TypeCode>381<")  # noqa: E731
    platform.deliver(shop.account, shop.supplier_pdf("AV-3", xml_change=credit))
    shop.refresh()
    row = shop.received("AV-3")
    assert row["credit_note"] and row["amount_ttc"] == -1200
    refused = shop.ask("POST", f"/factures/{row['id']}/achat", ok=False, json={"supplier": {"name": "S"}, "number": "AV-3", "issue_date": str(TODAY), "amount_ht": 1})
    assert refused.status_code == 409 and "avoir" in refused.json()["detail"]
    shop.ask("POST", f"/factures/{row['id']}/classement")
    assert not shop.received("AV-3")["to_handle"]


def test_an_invoice_received_during_a_sending_is_not_missed(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    platform.deliver(shop.account, shop.supplier_pdf())  # arrive juste avant l'envoi, avec un numéro plus petit
    shop.send(number)
    shop.refresh()
    assert shop.received("SN-12") and shop.sent(number)["status"] == "DEPOSEE"


def test_a_received_credit_note_can_be_refused(shop, platform):
    shop.link()
    remote = platform.deliver(shop.account, shop.supplier_pdf("AV-4", xml_change=lambda x: x.replace("<ram:TypeCode>380<", "<ram:TypeCode>381<")))
    shop.refresh()
    shop.ask("POST", f"/factures/{shop.received('AV-4')['id']}/refus", json={"reason": "DEST_ERR", "comment": "Pas pour nous"})
    assert "fr:210" in platform.codes(remote)


def test_a_status_arriving_with_a_new_invoice_is_not_lost(shop, platform, monkeypatch):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    shop.send(number)
    shop.refresh()
    from app.services.superpdp import SuperPdp

    listed = SuperPdp.invoices_after

    def busy(self, last_id):  # une facture arrive juste après la lecture de la liste, puis un statut de la nôtre
        yield from listed(self, last_id)
        monkeypatch.setattr(SuperPdp, "invoices_after", listed)
        platform.add_event(platform.posted[0]["id"], "fr:202")
        platform.deliver(shop.account, shop.supplier_pdf("SN-77"))
        platform.add_event(platform.posted[0]["id"], "fr:205")

    monkeypatch.setattr(SuperPdp, "invoices_after", busy)
    shop.refresh()
    shop.refresh()
    assert shop.sent(number)["status"] == "APPROUVEE" and shop.received("SN-77")
    with SessionLocal() as db:
        row = db.query(ElectronicInvoice).filter(ElectronicInvoice.company_id == shop.company["id"], ElectronicInvoice.number == "SN-77").one()
        assert [e.code for e in db.query(ElectronicInvoiceEvent).filter(ElectronicInvoiceEvent.electronic_invoice_id == row.id)] == ["api:received"]


def test_an_invoice_of_another_software_is_not_taken_for_ours(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    platform.deliver(shop.account, shop.supplier_pdf(number), direction="out")  # même numéro, autre montant
    shop.refresh()
    assert shop.waiting(number)


# --- Dans la durée ---
def test_an_older_backup_does_not_send_everything_again(shop, platform):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    shop.send(number)
    platform.process(platform.posted[0]["id"])
    shop.refresh()
    with SessionLocal() as db:  # comme après la restauration d'une sauvegarde faite avant l'envoi
        for model in (ElectronicInvoiceEvent, ElectronicInvoice):
            db.query(model).filter(model.company_id == shop.company["id"]).delete()
        db.commit()
    assert shop.waiting(number)
    shop.ask("PUT", json={"auto": True, "since": str(TODAY)})
    shop.refresh()
    assert len(platform.posted) == 1 and shop.sent(number)["status"] == "RECUE"


def test_revoked_credentials_stop_everything_until_a_new_link(shop, platform):
    shop.link()
    platform.revoke(shop.account)
    state = shop.refresh()
    assert state["access_removed"] and "identifiants" in state["problem"]
    assert shop.call("GET", "/tableau-de-bord")["e_invoicing"]["stopped"]
    assert not shop.link()["access_removed"]


def test_unlinking_forgets_the_credentials_and_keeps_the_history(shop):
    shop.link()
    number = shop.sell(shop.customer())["doc_number"]
    shop.send(number)
    account = shop.account
    shop.ask("DELETE")
    assert not (DATA_DIR / "superpdp.json").exists() and not shop.state()["linked"]
    shop.connect(account)
    assert shop.sent(number)["status"] == "DEPOSEE" and shop.waiting() == []


def test_it_survives_a_backup_and_a_restore(shop, platform):
    shop.link()
    buyer = shop.customer("Camille Martin", siren="", consumer=True, email="camille@exemple.fr")
    number = shop.sell(buyer)["doc_number"]
    shop.send(number)
    platform.deliver(shop.account, shop.supplier_pdf())
    shop.refresh()
    archive = shop.client.get(f"/api/system/backup/dossiers/download?company_ids={shop.company['id']}").content
    before = shop.state()
    with SessionLocal() as db:
        db.query(ElectronicInvoiceEvent).delete()
        db.query(ElectronicInvoice).delete()
        db.commit()
    res = shop.client.post("/api/system/backup/dossiers/restore", files={"file": ("dossier.zip", archive, "application/zip")})
    assert res.status_code == 200, res.text
    after = shop.state()
    assert after["linked"] and [(r["number"], r["status"]) for r in after["sent"]] == [(number, before["sent"][0]["status"])]
    (row,) = after["received"]
    assert shop.client.get(f"{shop.root}/v3/ged/{row['document_id']}/file").content.startswith(b"%PDF")
    assert next(c for c in shop.call("GET", "/clients") if c["name"] == "Camille Martin")["consumer"]
    shop.refresh()
    assert len(platform.posted) == 1 and len(shop.state()["received"]) == 1


def test_the_work_goes_on_in_the_background(shop, platform, monkeypatch):
    import time

    monkeypatch.setenv("ZLCOMPTA_SUPERPDP_SECONDES", "0.2")
    shop.link()
    shop.ask("PUT", json={"auto": True, "since": str(TODAY)})
    number = shop.sell(shop.customer())["doc_number"]
    e_invoicing.start()
    try:
        end = time.monotonic() + 20
        while not platform.posted and time.monotonic() < end:
            time.sleep(0.1)
        assert parse_cii(platform.posted[0]["xml"]).number == number
    finally:
        e_invoicing.stop()
