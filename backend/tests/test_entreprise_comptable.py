"""Envoi automatique des factures d'une entreprise à son cabinet : deux applications séparées, reliées par un code."""
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import client_door
from app.access_code import decode, encode, key_pin
from app.database import SessionLocal
from app.main import app
from app.models import GedDocument, WebSession
from app.server_mode import ensure_self_signed_cert
from app.services.storage import resolve_ged_path

from helpers import ADDRESS, new_company, random_siren

BACKEND = Path(__file__).resolve().parents[1]
TODAY = date.today()
OLD = date(TODAY.year - 1, 6, 15)


def _pdf(text: str) -> bytes:
    return b"%PDF-1.4\n% " + text.encode() + b"\n%%EOF"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _until(check, seconds=20):
    """Attend un effet du travail en arrière-plan."""
    end = time.monotonic() + seconds
    while True:
        found = check()
        if found or time.monotonic() > end:
            assert found, "l'effet attendu n'est pas venu"
            return found
        time.sleep(0.1)


# --- Côté cabinet ---
class Office:
    def __init__(self, client: TestClient):
        self.client, self.port = client, _free_port()
        self.file = new_company(client, name="Menuiserie Lafarge", initial_millesime=TODAY.year)["id"]
        self.other = new_company(client, name="CONFIDENTIEL-B")["id"]
        self.open(True)

    def open(self, enabled: bool) -> None:
        r = self.client.put("/api/acces-clients", json={"enabled": enabled, "address": "127.0.0.1", "port": self.port})
        assert r.status_code == 200, r.text

    def give_code(self, *files) -> dict:
        r = self.client.post("/api/acces-clients/clients", json={"full_name": "Menuiserie Lafarge", "company_ids": list(files) or [self.file]})
        assert r.status_code == 200, r.text
        return r.json()

    def deposits(self) -> list:
        """Du plus ancien au plus récent."""
        return self.client.get(f"/api/companies/{self.file}/client-space").json()["deposits"][::-1]

    def deposit(self, words: str) -> dict:
        return next((d for d in reversed(self.deposits()) if words in d["comment"]), None)

    def document(self, deposit: dict) -> tuple:
        with SessionLocal() as db:
            doc = db.get(GedDocument, deposit["ged_document_id"])
            return doc.category, resolve_ged_path(doc.file_path, self.file).read_bytes()

    def decide(self, deposit: dict, action: str, **body) -> None:
        r = self.client.post(f"/api/companies/{self.file}/client-space/deposits/{deposit['id']}/{action}", json=body)
        assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def office():
    with TestClient(app) as c:
        yield Office(c)
    client_door.close_door()


# --- Côté entreprise ---
class Shop:
    def __init__(self, http: httpx.Client, data: Path):
        self.http, self.data = http, data
        body = {"name": "Menuiserie Lafarge", "siren": random_siren(), "initial_millesime": TODAY.year, **ADDRESS}
        company = http.post("/api/companies", json=body).json()
        self.root = f"/api/companies/{company['id']}"
        years = [y["millesime"] for y in company["fiscal_years"]]
        if OLD.year not in years:
            http.post(f"{self.root}/fiscal-years", json={"label": f"Exercice {OLD.year}", "millesime": OLD.year, "start_date": f"{OLD.year}-01-01", "end_date": f"{OLD.year}-12-31"})
        assert http.put("/api/usage", json={"usage": "ENTREPRISE"}).status_code == 200

    def ask(self, method: str, path: str = "", **kw) -> httpx.Response:
        return self.http.request(method, f"{self.root}/entreprise/comptable{path}", **kw)

    def state(self) -> dict:
        r = self.ask("GET")
        assert r.status_code == 200, r.text
        return r.json()

    def connect(self, given: dict) -> dict:
        r = self.ask("POST", "/connexion", json={"code": given["code"], "activation_code": given["activation_code"]})
        assert r.status_code == 200, r.text
        return r.json()

    def settings(self, **over) -> httpx.Response:
        now = self.state()
        body = {"dossier_id": now["dossier_id"], "since": now["since"], "purchases": now["purchases"], "sales": now["sales"], "active": now["active"]}
        return self.ask("PUT", "", json={**body, **over})

    def send(self) -> dict:
        r = self.ask("POST", "/envoi")
        assert r.status_code == 200, r.text
        return r.json()

    def buy(self, number: str, content: bytes | None = None, day: date = TODAY) -> dict:
        body = {"supplier": {"name": "Scierie du Nord"}, "number": number, "issue_date": str(day), "amount_ht": 1000, "tva_rate": 20, "nature": "MATIERES"}
        r = self.http.post(f"{self.root}/entreprise/achats", json=body)
        assert r.status_code == 200, r.text
        if content is not None:
            self.attach(r.json(), content)
        return r.json()

    def attach(self, purchase: dict, content: bytes) -> None:
        r = self.http.put(f"{self.root}/entreprise/achats/{purchase['id']}/piece", files={"file": ("facture.pdf", content, "application/pdf")})
        assert r.status_code == 200, r.text

    def sell(self) -> dict:
        buyer = self.http.post(f"{self.root}/entreprise/clients", json={"name": "Hôtel du Port", **ADDRESS}).json()
        year = next(y for y in self.http.get(self.root).json()["fiscal_years"] if y["start_date"] <= str(TODAY) <= y["end_date"])
        body = {
            "fiscal_year_id": year["id"], "third_party_id": buyer["id"], "doc_type": "FACTURE", "issue_date": str(TODAY), "due_date": str(TODAY + timedelta(days=30)),
            "description": "Portes", "lines": [{"description": "Portes", "quantity": 1, "unit_price": 500, "tva_rate": 20}],
        }
        r = self.http.post(f"{self.root}/v3/crm/documents", json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def sent(self, words: str) -> dict:
        return next(d for d in self.state()["sent"] if words in d["label"])


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    port, data = _free_port(), tmp_path_factory.mktemp("entreprise")
    # Un passage par demi-seconde au lieu d'une minute
    env = {**os.environ, "ZLCOMPTA_DATA_DIR": str(data), "ZLCOMPTA_PORT": str(port), "ZLCOMPTA_ENV": "production", "ZLCOMPTA_ENVOI_SECONDES": "0.5"}
    process = subprocess.Popen([sys.executable, "server_entry.py"], cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    http = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60)
    try:
        for _ in range(240):
            try:
                if http.get("/api/health").status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.25)
        else:
            pytest.fail("l'application de l'entreprise ne démarre pas")
        yield Shop(http, data)
    finally:
        http.close()
        process.terminate()
        process.wait(timeout=15)


# Les tests se suivent : un seul démarrage des deux applications
def test_without_a_link_nothing_is_offered_to_the_accountant(shop):
    state = shop.state()
    assert state["linked"] is False and state["active"] is False and state["sent"] == []
    assert shop.ask("POST", "/envoi").status_code == 409
    assert shop.settings(active=True).status_code == 409


def test_a_wrong_code_is_explained(office, shop):
    given = office.give_code()
    cut = shop.ask("POST", "/code", json={"code": given["code"][:-5]})
    assert cut.status_code == 400 and "mal copié" in cut.json()["detail"]
    wrong = "000000" if given["activation_code"] != "000000" else "111111"
    refused = shop.ask("POST", "/connexion", json={"code": given["code"], "activation_code": wrong})
    assert refused.status_code == 400 and "activation" in refused.json()["detail"]
    assert shop.state()["linked"] is False


def test_another_machine_at_the_address_of_the_cabinet_receives_nothing(office, shop, tmp_path):
    good = decode(office.give_code()["code"])
    cert, _ = ensure_self_signed_cert(tmp_path, [])
    forged = encode(good.site, good.token, key_pin(ssl.PEM_cert_to_DER_cert(cert.read_text())))
    r = shop.ask("POST", "/code", json={"code": forged})
    assert r.status_code == 502 and "n'est pas celle de votre cabinet" in r.json()["detail"]


def test_the_code_links_the_company_but_nothing_leaves_before_it_agrees(office, shop):
    shop.buy("A-1", _pdf("a-1"))
    shop.buy("A-2")  # sans document
    shop.buy("VIEILLE", _pdf("vieille"), day=OLD)
    shop.sell()
    given = office.give_code()
    asked = shop.ask("POST", "/code", json={"code": given["code"]}).json()
    assert asked == {"full_name": "Menuiserie Lafarge", "invited_by": "", "by_mail": False, "email": ""}

    state = shop.connect(given)
    assert (state["linked"], state["active"], state["dossier_name"]) == (True, False, "Menuiserie Lafarge")
    assert state["since"] == f"{TODAY.year}-01-01"
    assert sorted(d["kind"] for d in state["waiting"]) == ["ACHAT", "VENTE"] and state["without_file"] == 1
    time.sleep(1.5)
    assert office.deposits() == []
    # Ni le jeton de l'appareil ni le code personnel ne se lisent sur le disque
    saved = (shop.data / "envoi-comptable.json").read_text()
    assert "zlc_" not in saved and given["activation_code"] not in saved


def test_once_agreed_purchases_and_sales_reach_the_cabinet(office, shop):
    assert shop.settings(active=True).status_code == 200
    _until(lambda: len(office.deposits()) == 2)
    bought, sold = office.deposit("facture d'achat"), office.deposit("facture de vente")
    assert "A-1" in bought["comment"] and "Scierie du Nord" in bought["comment"] and "1 200,00 €" in bought["comment"]
    assert bought["filename"].endswith(".pdf") and "Scierie du Nord" in bought["filename"]
    assert office.document(bought) == ("ACHATS", _pdf("a-1"))
    category, content = office.document(sold)
    assert category == "VENTES" and content.startswith(b"%PDF") and "Hôtel du Port" in sold["comment"]
    state = _until(lambda: (s := shop.state()) and not s["waiting"] and s)
    assert {d["status"] for d in state["sent"]} == {"RECUE"} and state["last_success_at"] and state["problem"] == ""


def test_a_new_purchase_leaves_on_its_own(office, shop):
    shop.buy("A-3", _pdf("a-3"))
    assert office.document(_until(lambda: office.deposit("A-3"))) == ("ACHATS", _pdf("a-3"))


def test_a_file_added_later_leaves_too(office, shop):
    purchase = next(p for p in shop.http.get(f"{shop.root}/entreprise/achats").json()["items"] if p["number"] == "A-2")
    assert office.deposit("A-2") is None
    shop.attach(purchase, _pdf("a-2"))
    _until(lambda: office.deposit("A-2"))
    assert shop.state()["without_file"] == 0


def test_an_answer_lost_on_the_way_does_not_send_the_invoice_twice(office, shop):
    """Le cabinet a reçu la facture, mais l'entreprise n'a pas pu le noter."""
    _until(lambda: not shop.state()["waiting"])
    count = len(office.deposits())
    with sqlite3.connect(shop.data / "zlcompta.db", timeout=10) as db:
        assert db.execute("DELETE FROM cabinet_sendings").rowcount == count
    state = _until(lambda: (s := shop.state()) and len(s["sent"]) == count and s)
    assert state["waiting"] == [] and len(office.deposits()) == count


def test_the_answer_of_the_cabinet_comes_back(office, shop):
    office.decide(office.deposit("A-1"), "accept")
    office.decide(office.deposit("A-3"), "refuse", reason="Page 2 illisible")
    shop.send()
    assert shop.sent("A-1")["status"] == "ACCEPTEE"
    refused = shop.sent("A-3")
    assert (refused["status"], refused["reason"]) == ("REFUSEE", "Page 2 illisible")
    assert shop.state()["to_fix"] == 1
    assert shop.http.get(f"{shop.root}/entreprise/tableau-de-bord").json()["accountant"] == {"to_fix": 1, "stopped": False}


def test_replacing_a_refused_file_sends_the_new_one(office, shop):
    purchase = next(p for p in shop.http.get(f"{shop.root}/entreprise/achats").json()["items"] if p["number"] == "A-3")
    shop.attach(purchase, _pdf("a-3 lisible"))
    again = _until(lambda: (d := office.deposit("A-3")) and d["status"] == "RECUE" and d)
    assert office.document(again) == ("ACHATS", _pdf("a-3 lisible"))
    assert _until(lambda: shop.state()["to_fix"] == 0)


def test_a_refused_document_can_be_sent_again_as_it_is(office, shop):
    office.decide(office.deposit("facture de vente"), "refuse", reason="Refusée par erreur")
    shop.send()
    refused = next(d for d in shop.state()["sent"] if d["kind"] == "VENTE")
    assert refused["status"] == "REFUSEE"
    accepted = shop.sent("A-1")
    assert shop.ask("POST", f"/documents/{accepted['id']}/renvoi").status_code == 409
    assert shop.ask("POST", f"/documents/{refused['id']}/renvoi").status_code == 200
    _until(lambda: office.deposit("facture de vente")["status"] == "RECUE")


def test_a_closed_cabinet_delays_the_sending_without_losing_anything(office, shop):
    office.open(False)
    shop.buy("A-4", _pdf("a-4"))
    state = _until(lambda: (s := shop.state()) and s["problem"] and s)
    assert "ne répond pas" in state["problem"] and [d["label"] for d in state["waiting"]] == ["Scierie du Nord, A-4"]
    office.open(True)
    _until(lambda: office.deposit("A-4"))
    assert _until(lambda: shop.state()["problem"] == "")


def test_an_expired_session_is_reopened_alone(office, shop):
    with SessionLocal() as db:
        assert db.query(WebSession).delete() > 0
        db.commit()
    shop.buy("A-5", _pdf("a-5"))
    _until(lambda: office.deposit("A-5"))


def test_the_company_chooses_what_it_sends(office, shop):
    count = len(office.deposits())
    assert shop.settings(purchases=False).status_code == 200
    shop.buy("A-6", _pdf("a-6"))
    assert shop.send()["waiting"] == [] and len(office.deposits()) == count
    assert shop.settings(purchases=True, active=False).status_code == 200
    time.sleep(1.5)
    assert [d["label"] for d in shop.state()["waiting"]] == ["Scierie du Nord, A-6"] and len(office.deposits()) == count
    assert shop.ask("POST", "/envoi").status_code == 409  # suspendu : même le bouton n'envoie rien
    assert shop.settings(since=str(OLD), active=True).status_code == 200
    _until(lambda: office.deposit("A-6") and office.deposit("VIEILLE"))


def test_an_unreadable_file_does_not_hold_the_others_back(office, shop):
    shop.settings(active=False)
    shop.buy("PERDUE", _pdf("perdue"))
    with sqlite3.connect(shop.data / "zlcompta.db", timeout=10) as db:
        [stored] = db.execute("SELECT g.file_path FROM ged_documents g JOIN purchase_invoices p ON p.ged_document_id = g.id WHERE p.number = 'PERDUE'").fetchone()
    Path(stored).unlink()
    shop.buy("SAINE", _pdf("saine"))
    shop.settings(active=True)
    _until(lambda: office.deposit("SAINE"))
    lost = shop.sent("PERDUE")
    assert lost["status"] == "ERREUR" and "introuvable" in lost["reason"] and lost["can_resend"]
    purchase = next(p for p in shop.http.get(f"{shop.root}/entreprise/achats").json()["items"] if p["number"] == "PERDUE")
    shop.attach(purchase, _pdf("retrouvée"))
    assert office.document(_until(lambda: office.deposit("PERDUE"))) == ("ACHATS", _pdf("retrouvée"))


def test_restoring_a_backup_of_the_company_keeps_the_link_and_sends_nothing_twice(office, shop):
    _until(lambda: not shop.state()["waiting"])
    backup = shop.http.get("/api/system/backup/download").content
    shop.buy("A-8", _pdf("a-8"))
    _until(lambda: office.deposit("A-8"))
    count = len(office.deposits())
    r = shop.http.post("/api/system/backup/restore", files={"file": ("sauvegarde.zip", backup, "application/zip")})
    assert r.status_code == 200, r.text
    assert shop.state()["linked"]
    shop.buy("A-9", _pdf("a-9"))
    _until(lambda: office.deposit("A-9"))
    assert len(office.deposits()) == count + 1


def test_a_file_of_the_cabinet_that_was_not_opened_cannot_be_chosen(office, shop):
    assert shop.settings(dossier_id=office.other).status_code == 400


def test_the_cabinet_version_never_sends(shop):
    assert shop.http.put("/api/usage", json={"usage": "CABINET"}).status_code == 200
    try:
        assert shop.ask("GET").status_code == 403
        assert shop.ask("POST", "/envoi").status_code == 403
    finally:
        shop.http.put("/api/usage", json={"usage": "ENTREPRISE"})


def test_access_removed_by_the_cabinet_stops_everything(office, shop):
    for person in office.client.get("/api/acces-clients").json()["clients"]:
        office.client.delete(f"/api/acces-clients/clients/{person['id']}")
    count = len(office.deposits())
    shop.buy("A-7", _pdf("a-7"))
    state = _until(lambda: (s := shop.state()) and s["access_removed"] and s)
    assert "nouveau code" in state["problem"] and len(office.deposits()) == count
    assert shop.http.get(f"{shop.root}/entreprise/tableau-de-bord").json()["accountant"]["stopped"] is True

    # Un nouveau code reprend où l'on en était : rien n'est renvoyé, les réglages sont gardés
    state = shop.connect(office.give_code())
    assert state["active"] and state["since"] == str(OLD) and state["access_removed"] is False
    _until(lambda: office.deposit("A-7"))
    assert len(office.deposits()) == count + 1


def test_with_several_files_the_company_says_which_one(office, shop):
    assert shop.ask("DELETE").json()["linked"] is False
    assert not (shop.data / "envoi-comptable.json").exists()
    state = shop.connect(office.give_code(office.file, office.other))
    assert state["dossier_id"] is None and state["active"] is False
    assert {d["name"] for d in state["dossiers"]} == {"Menuiserie Lafarge", "CONFIDENTIEL-B"}
    assert shop.settings(active=True).status_code == 400
    assert shop.settings(dossier_id=office.file, active=True).json()["dossier_name"] == "Menuiserie Lafarge"


def test_a_company_on_the_web_version_sends_too(office, tmp_path):
    """Serveur sur invitation réglé comme un espace entreprise. Le portail, lui, refuserait l'adresse locale de ce cabinet d'essai."""
    port, pin = _free_port(), "482915"
    (tmp_path / "index.html").write_text("<html></html>")
    env = {**os.environ, "ZLCOMPTA_DATA_DIR": str(tmp_path / "espace"), "ZLCOMPTA_STATIC_DIR": str(tmp_path), "ZLCOMPTA_USAGE": "ENTREPRISE", "ZLCOMPTA_ENVOI_SECONDES": "0.5"}
    command = [sys.executable, "server_entry.py", "server"]
    printed = subprocess.run([*command, "inviter", "Paul Lafarge"], cwd=BACKEND, env=env, capture_output=True, text=True, check=True).stdout
    token, activation = re.search(r"#invitation=(\S+)", printed)[1], re.search(r"ouverture du lien : (\d{6})", printed)[1]
    web = subprocess.Popen([*command, "--invitation", "--behind-proxy", "--host", "127.0.0.1", "--port", str(port)], cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)

    def listening():
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1", port)) == 0

    try:
        _until(listening, 60)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60) as http:
            assert http.post("/api/auth/invitation/activer", json={"token": token, "pin": pin, "code": activation}).status_code == 200
            online = Shop(http, tmp_path / "espace")
            online.buy("WEB-1", _pdf("web-1"))
            online.connect(office.give_code())
            assert online.settings(active=True).status_code == 200
            _until(lambda: office.deposit("WEB-1"))  # sans bouton : l'envoi tourne aussi sur le serveur
    finally:
        web.terminate()
        web.wait(timeout=20)


@pytest.mark.skipif(sys.platform == "win32", reason="le portail tourne sous Linux ou macOS")
def test_a_cabinet_on_the_web_version_receives_the_invoices_too(shop, tmp_path):
    port, pin = _free_port(), "482915"
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html></html>")
    env = {**os.environ, "ZLCOMPTA_DATA_DIR": str(tmp_path / "portail"), "ZLCOMPTA_STATIC_DIR": str(static)}
    command = [sys.executable, "server_entry.py", "portail"]
    printed = subprocess.run([*command, "lien-proprietaire", "Zoé Propriétaire"], cwd=BACKEND, env=env, capture_output=True, text=True, check=True).stdout
    token, activation = re.search(r"#invitation=(\S+)", printed)[1], re.search(r"ouverture du lien : (\d{6})", printed)[1]
    portal = subprocess.Popen([*command, "--host", "127.0.0.1", "--port", str(port)], cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        certificate = tmp_path / "portail" / "tls" / "serveur.crt"

        def listening():
            with socket.socket() as s:
                return certificate.is_file() and s.connect_ex(("127.0.0.1", port)) == 0

        _until(listening, 60)
        with httpx.Client(base_url=f"https://127.0.0.1:{port}", verify=False, timeout=60) as web:
            web.post("/portail/api/entrer", json={"space": token.split(".")[0]})
            assert web.post("/api/auth/invitation/activer", json={"token": token, "pin": pin, "code": activation}).status_code == 200
            file = new_company(web, name="Menuiserie en ligne", initial_millesime=TODAY.year)["id"]
            invited = web.post("/api/auth/users", json={"full_name": "Menuiserie", "role": "DIRIGEANT", "company_ids": [file]})
            assert invited.status_code == 200, invited.text
            link = invited.json()["invitation"]
            shop.ask("DELETE")
            code = decode(link["app_code"])  # certificat de test : son empreinte remplace l'autorité publique du vrai site
            code = encode(code.site, code.token, key_pin(ssl.PEM_cert_to_DER_cert(certificate.read_text())))
            state = shop.connect({"code": code, "activation_code": link["activation_code"]})
            assert state["dossier_name"] == "Menuiserie en ligne" and state["sent"] == [] and state["waiting"]  # un autre cabinet reçoit tout
            assert shop.settings(active=True).status_code == 200
            _until(lambda: any("A-1," in d["comment"] for d in web.get(f"/api/companies/{file}/client-space").json()["deposits"]))
    finally:
        shop.ask("DELETE")
        portal.terminate()
        portal.wait(timeout=20)
