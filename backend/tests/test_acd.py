"""Liaison avec ACD : envoi et réception d'écritures sans doublon, sur un faux serveur ACD."""
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AcdConnection, AcdDossierLink, AcdExchange, AcdMapping, JournalEntry
from app.services.acd import client as acd_client
from app.services.acd.client import normalize_url
from app.services.dossier_backup import build_dossiers_backup_zip, restore_dossiers_backup_zip
from app.services.paf import verify_audit_chain
from fake_acd import FakeAcd
from helpers import new_company, post_entry

CONNECTION = {"api_url": "https://acd.cabinet.example/cnx", "login": "API", "secret": "secret-acd"}
SUPPLIER = "FMARTIN0"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def world(client, monkeypatch):
    """Un dossier ZLCompta neuf, relié à un dossier ACD vide."""
    company = new_company(client)
    acd = FakeAcd(company["siren"])
    monkeypatch.setattr(acd_client, "transport_for_tests", acd.transport)
    monkeypatch.setattr(acd_client.time, "sleep", lambda _s: None)
    acd_client.reset()
    with SessionLocal() as db:
        db.query(AcdDossierLink).delete()
        db.commit()
    assert client.put("/api/acd/connection", json=CONNECTION).status_code == 200
    w = World(client, acd, company["id"], company["fiscal_years"][0]["id"])
    assert w.put("link", {"code": "DUPONT"}).status_code == 200
    yield w
    acd_client.reset()


class World:
    def __init__(self, client, acd, cid, fy):
        self.client, self.acd, self.cid, self.fy = client, acd, cid, fy
        self.root = f"/api/companies/{cid}/acd"

    def put(self, path, body):
        return self.client.put(f"{self.root}/{path}", json=body)

    def _post(self, path, **body):
        res = self.client.post(f"{self.root}/{path}", json={"fiscal_year_id": self.fy, **body})
        assert res.status_code == 200, res.text
        return res.json()

    def compare(self):
        return self._post("compare")

    def send(self, *ids, documents=False):
        return self._post("send", entry_ids=list(ids), with_documents=documents)

    def receive(self, *keys):
        return self._post("receive", keys=list(keys))

    def purchase(self, amount=120.0, piece="FA-1", journal="AC", supplier=SUPPLIER, day="2025-03-10", **fields):
        lines = [("606400", round(amount / 1.2, 2)), ("445660", round(amount - amount / 1.2, 2)), ("401000", -amount, supplier)]
        return post_entry(self.client, self.cid, self.fy, day, lines, journal_code=journal, piece_ref=piece, **fields)["id"]

    def status(self, entry_id):
        return next(e["status"] for e in self.compare()["outgoing"] if e["entry_id"] == entry_id)

    def entries(self):
        with SessionLocal() as db:
            rows = db.query(JournalEntry).filter(JournalEntry.company_id == self.cid).order_by(JournalEntry.id).all()
            return [(e.source, e.status, e.journal_code, e.piece_ref, sorted((l.account_num, l.comp_aux_num or "", l.debit, l.credit) for l in e.lines)) for e in rows]


# --- Connexion ---------------------------------------------------------------------------
@pytest.mark.parametrize("typed", [
    "https://acd.fr", "acd.fr/", "https://acd.fr/cnx", "https://acd.fr/cnx/", "https://acd.fr/cnx/api", "https://acd.fr/cnx/api/swagger/index.html",
])
def test_the_address_is_read_as_acd_shows_it(typed):
    assert normalize_url(typed) == "https://acd.fr/cnx/api"


@pytest.mark.parametrize("typed", ["", "http://acd.fr/cnx", "https://moi:secret@acd.fr/cnx", "https://"])
def test_an_unsafe_or_empty_address_is_refused(typed):
    with pytest.raises(HTTPException) as refused:
        normalize_url(typed)
    assert refused.value.status_code == 400


def test_the_password_is_kept_encrypted_and_never_shown(client, world):
    shown = client.get("/api/acd/connection")
    assert shown.json()["connected"] is True and "secret-acd" not in shown.text
    with SessionLocal() as db:
        assert db.connection().exec_driver_sql("SELECT secret FROM acd_connections").scalar() not in ("", "secret-acd")
        assert db.query(AcdConnection).one().secret == "secret-acd"


def test_a_wrong_password_is_not_saved(client, world):
    res = client.put("/api/acd/connection", json={**CONNECTION, "secret": "faux"})
    assert res.status_code == 409 and "identifiants" in res.json()["detail"]
    world.compare()  # l'ancienne connexion sert encore


def test_a_refused_password_is_tried_only_once(client, world):
    """ACD bloque le compte après quelques essais."""
    world.acd.password = "changé dans ACD"
    world.acd.sessions.clear()
    acd_client.reset()
    before = world.acd.count("authentification")
    for _ in range(4):
        assert client.post(f"{world.root}/compare", json={"fiscal_year_id": world.fy}).status_code == 409
    assert world.acd.count("authentification") == before + 1
    assert client.put("/api/acd/connection", json={**CONNECTION, "secret": "changé dans ACD"}).status_code == 200
    world.compare()


def test_an_expired_session_is_reopened_on_the_same_dossier(world):
    entry = world.purchase()
    world.compare()
    world.acd.sessions.clear()
    assert world.send(entry)["results"][0]["sent"] is True
    assert len(world.acd.entries) == 1


def test_an_api_key_works_too(client, world):
    assert client.put("/api/acd/connection", json={**CONNECTION, "auth_mode": "API_KEY", "secret": "cle-acd"}).status_code == 200
    world.compare()


# --- Dossier -------------------------------------------------------------------------------
def test_another_company_needs_a_confirmation(client, world):
    cid = new_company(client)["id"]
    link = f"/api/companies/{cid}/acd/link"
    assert client.put(link, json={"code": "INCONNU"}).status_code == 404
    refused = client.put(link, json={"code": "AUTRE"})
    assert refused.status_code == 409 and "SIRET" in refused.json()["detail"]
    assert client.put(link, json={"code": "DUPONT", "confirmed": True}).status_code == 409  # déjà relié
    assert client.put(link, json={"code": "AUTRE", "confirmed": True}).json()["link"]["code"] == "AUTRE"


# --- Envoi ----------------------------------------------------------------------------------
def test_an_entry_is_sent_once_with_acd_codes(world):
    entry = world.purchase(label="Facture d’achat")
    assert world.status(entry) == "A_ENVOYER"
    assert world.send(entry) == {"results": [{"entry_id": entry, "sent": True, "message": ""}], "stopped": False}

    body = world.acd.entries[0]
    assert (body["Journal"], body["Annee"], body["Mois"]) == ("AC", 2025, 3)
    assert [(l["Jour"], l["Compte"], l["Debit"], l["Credit"]) for l in body["LignesEcriture"]] == [
        (10, "60640000", 100, 0), (10, "44566000", 20, 0), (10, SUPPLIER, 0, 120),
    ]
    assert {(l["NumeroPiece"], l["NumeroFacture"]) for l in body["LignesEcriture"]} == {("FA-1", "FA-1")}

    assert world.status(entry) == "FAITE"
    again = world.send(entry)["results"][0]
    assert again["sent"] is False and len(world.acd.entries) == 1
    assert world.compare()["incoming"] == []  # ce qui vient de ZLCompta n'y revient pas
    with SessionLocal() as db:
        assert verify_audit_chain(db, world.cid)["is_intact"]


def test_an_entry_already_typed_in_acd_is_recognised(world):
    entry = world.purchase()
    world.acd.add("AC", "2025-03-10", [("60640000", 100), ("44566000", 20), (SUPPLIER, -120)], piece="FA-1")
    seen = world.compare()
    assert seen["outgoing"][0]["status"] == "PRESENTE" and seen["incoming"] == []
    assert world.send(entry)["results"][0]["sent"] is False and len(world.acd.entries) == 1


def test_two_identical_entries_are_two_entries(world):
    first, second = world.purchase(piece="A"), world.purchase(piece="B")
    world.acd.add("AC", "2025-03-10", [("60640000", 100), ("44566000", 20), (SUPPLIER, -120)], piece="B")
    assert {e["entry_id"]: e["status"] for e in world.compare()["outgoing"]} == {first: "A_ENVOYER", second: "PRESENTE"}


def test_an_unknown_supplier_is_chosen_or_created(client, world):
    entry = world.purchase(supplier="LEROY")
    seen = world.compare()
    assert seen["outgoing"][0]["status"] == "A_RELIER"
    need = seen["missing"][0]
    assert (need["kind"], need["zl_code"], need["count"]) == ("FOURNISSEUR", "LEROY", 1)
    assert SUPPLIER in [c["code"] for c in seen["choices"]["FOURNISSEUR"]]
    assert world.send(entry)["results"][0]["sent"] is False and world.acd.entries == []

    party = {"kind": "FOURNISSEUR", "zl_code": "LEROY", "code": SUPPLIER, "label": "Leroy"}
    assert client.post(f"{world.root}/parties", json=party).status_code == 409  # ce code est celui d'un autre
    assert client.post(f"{world.root}/parties", json={**party, "code": need["suggested_code"]}).status_code == 200
    assert world.acd.parties["fournisseurs"][-1] == {"Code": need["suggested_code"], "Lib": "Leroy", "CptCptCol": "40100000"}
    assert world.send(entry)["results"][0]["sent"] is True
    assert world.acd.entries[0]["LignesEcriture"][2]["Compte"] == need["suggested_code"]
    assert world.status(entry) == "FAITE"


def test_a_chosen_account_is_remembered_and_can_be_removed(world):
    entry = post_entry(world.client, world.cid, world.fy, "2025-04-02", [("625100", 50), ("512000", -50)], journal_code="BQ")["id"]
    assert world.status(entry) == "A_RELIER"
    choice = {"kind": "GENERAL", "zl_code": "625100", "acd_code": "60640000"}
    assert world.put("mappings", [choice]).json()["chosen"] == [choice]
    assert world.status(entry) == "A_ENVOYER"
    assert world.put("mappings", [{**choice, "acd_code": ""}]).json()["chosen"] == []
    assert world.status(entry) == "A_RELIER"


def test_what_acd_would_refuse_is_said_before_sending(world):
    forbidden = post_entry(world.client, world.cid, world.fy, "2025-04-02", [("658000", 50), ("512000", -50)])["id"]
    opening = post_entry(world.client, world.cid, world.fy, "2025-01-01", [("512000", 50), ("101000", -50)], journal_code="AN")["id"]
    seen = {e["entry_id"]: (e["status"], e["message"]) for e in world.compare()["outgoing"]}
    assert seen[forbidden][0] == "BLOQUEE" and "interdit" in seen[forbidden][1]
    assert seen[opening][0] == "BLOQUEE" and "nouveaux" in seen[opening][1]


def test_a_refusal_is_explained_and_does_not_stop_the_others(world):
    first, second = world.purchase(piece="A"), world.purchase(piece="B", amount=240)
    world.compare()
    world.acd.next_entry = httpx.Response(200, json={"listeErreurs": [{"Erreur": "Periode", "Description": "Période clôturée."}], "codeEcriture": 0})
    done = world.send(first, second)
    assert [r["sent"] for r in done["results"]] == [False, True] and done["stopped"] is False
    assert "Période clôturée." in done["results"][0]["message"]
    assert world.status(first) == "A_ENVOYER"  # corrigé dans ACD, il se renvoie


@pytest.mark.parametrize("recorded", [True, False])
def test_a_lost_answer_never_makes_a_duplicate(world, recorded):
    entry, other = world.purchase(piece="A"), world.purchase(piece="B", amount=240)
    world.compare()

    def silent(body):
        if recorded:
            world.acd.record(body)
        return httpx.ReadTimeout("trop long")

    world.acd.next_entry = silent
    done = world.send(entry, other)
    assert done["stopped"] is True and len(done["results"]) == 1  # ACD en panne : on n'insiste pas
    assert world.acd.count("compta/ecriture") == 1

    assert world.status(entry) == ("FAITE" if recorded else "INCERTAINE")
    assert world.send(entry)["results"][0]["sent"] is False and world.acd.count("compta/ecriture") == 1
    if recorded:
        return
    with SessionLocal() as db:  # dix minutes plus tard, le FEC d'ACD fait foi
        db.query(AcdExchange).filter(AcdExchange.linked_entry_id == entry).update({"updated_at": datetime.utcnow() - timedelta(minutes=11)})
        db.commit()
    assert world.status(entry) == "A_ENVOYER"
    assert world.send(entry)["results"][0]["sent"] is True and len(world.acd.entries) == 1


def test_a_change_after_sending_is_reported_and_not_sent_again(world):
    here, there = world.purchase(piece="A"), world.purchase(piece="B", amount=240)
    world.compare()
    world.send(here, there)
    with SessionLocal() as db:
        db.get(JournalEntry, here).piece_ref = "A-corrigée"
        db.commit()
    world.acd.entries[1]["LignesEcriture"][0]["Debit"] = 190
    world.acd.entries[1]["LignesEcriture"][1]["Debit"] = 50
    seen = world.compare()
    assert {e["status"] for e in seen["outgoing"]} == {"ECART"}
    assert "Modifiée dans ACD" in seen["incoming"][0]["blocked"]
    assert not any(r["sent"] for r in world.send(here, there)["results"]) and len(world.acd.entries) == 2


def _attach(client, cid, entry, name="facture.pdf"):
    doc = client.post(f"/api/companies/{cid}/v3/ged/upload?category=AUTRE", files={"file": (name, b"%PDF-1.4 " + name.encode())}).json()["id"]
    assert client.post(f"/api/companies/{cid}/v3/ged/{doc}/attach", json={"entry_id": entry}).status_code == 200


def test_the_document_goes_with_the_entry(client, world):
    purchase = world.purchase()
    bank = post_entry(client, world.cid, world.fy, "2025-04-02", [("606400", 50), ("512000", -50)], journal_code="BQ")["id"]
    misc = post_entry(client, world.cid, world.fy, "2025-04-03", [("606400", 70), ("512000", -70)])["id"]
    for entry in (purchase, bank, misc):
        _attach(client, world.cid, entry, f"piece-{entry}.pdf")
    assert [e["documents"] for e in world.compare()["outgoing"]] == [1, 1, 1]
    done = world.send(purchase, bank, misc, documents=True)["results"]
    assert [r["sent"] for r in done] == [True, True, False]
    assert "plan de classement" in done[2]["message"]
    first, second = world.acd.entries
    assert first["ReferenceGed"] == "901" and "ReferenceGed" not in first["LignesEcriture"][0]
    assert "ReferenceGed" not in second and {l["ReferenceGed"] for l in second["LignesEcriture"]} == {"902"}
    assert f"%PDF-1.4 piece-{purchase}.pdf".encode() in world.acd.documents[0]
    assert world.send(misc)["results"][0]["sent"] is True  # sans sa pièce


def test_a_document_is_not_filed_twice_when_the_entry_is_refused(client, world):
    entry = world.purchase()
    _attach(client, world.cid, entry)
    world.compare()
    world.acd.next_entry = httpx.Response(400, json="Compte verrouillé")
    assert "Compte verrouillé" in world.send(entry, documents=True)["results"][0]["message"]
    assert world.send(entry, documents=True)["results"][0]["sent"] is True
    assert len(world.acd.documents) == 1 and world.acd.entries[0]["ReferenceGed"] == "901"


def test_a_packet_is_limited(client, world):
    res = client.post(f"{world.root}/send", json={"fiscal_year_id": world.fy, "entry_ids": list(range(1, 22))})
    assert res.status_code == 400


# --- Réception --------------------------------------------------------------------------------
@pytest.mark.parametrize("fec_format", ["texte", "texte-base64", "zip", "zip-base64"])
def test_acd_entries_arrive_as_drafts_with_zlcompta_codes(world, fec_format):
    world.acd.fec_format = fec_format
    world.acd.add("AC", "2025-05-12", [("60640000", 100), ("44566000", 20), (SUPPLIER, -120)], piece="F77", label="Martin F77")
    world.acd.add("VE", "2026-01-05", [("CDURAND0", 10), ("60640000", -10)])  # autre exercice
    seen = world.compare()["incoming"]
    assert [(e["journal"], e["num"], e["amount"], e["blocked"]) for e in seen] == [("AC", "1", 120, "")]
    assert world.receive(seen[0]["key"])["received"] == 1
    assert world.entries() == [
        ("IMPORT_ACD", "OUVERTE", "AC", "F77", [("401000", SUPPLIER, 0, 120), ("445660", "", 20, 0), ("606400", "", 100, 0)]),
    ]
    after = world.compare()
    assert after["incoming"] == [] and after["outgoing"][0]["status"] == "FAITE"  # et elle ne repart pas vers ACD
    again = world.client.post(f"{world.root}/receive", json={"fiscal_year_id": world.fy, "keys": [seen[0]["key"]]})
    assert again.status_code == 409 and len(world.entries()) == 1


def test_a_received_entry_changed_in_acd_is_not_proposed_as_new(world):
    typed = world.acd.add("AC", "2025-05-12", [("60640000", 120), (SUPPLIER, -120)], piece="F77")
    world.receive(world.compare()["incoming"][0]["key"])
    typed["LignesEcriture"][0]["Debit"] = typed["LignesEcriture"][1]["Credit"] = 130
    seen = world.compare()
    assert seen["outgoing"][0]["status"] == "ECART" and "Modifiée dans ACD" in seen["incoming"][0]["blocked"]


def test_a_draft_deleted_here_can_be_received_again(client, world):
    world.acd.add("AC", "2025-05-12", [("60640000", 120), (SUPPLIER, -120)], piece="F77")
    world.receive(world.compare()["incoming"][0]["key"])
    with SessionLocal() as db:
        entry = db.query(JournalEntry.id).filter(JournalEntry.company_id == world.cid).scalar()
    assert client.delete(f"/api/companies/{world.cid}/entries/{entry}").status_code == 200
    assert world.receive(world.compare()["incoming"][0]["key"])["received"] == 1


def test_openings_are_received_only_if_missing(world):
    world.acd.add("AN", "2025-01-01", [("51200000", 500), ("10100000", -500)])
    opening = world.compare()["incoming"][0]
    assert opening["blocked"] == "" and world.receive(opening["key"])["received"] == 1
    world.acd.add("AN", "2025-01-01", [("51200000", 5), ("10100000", -5)])
    assert "à-nouveaux" in world.compare()["incoming"][0]["blocked"]


def test_the_supplier_chosen_for_sending_is_used_for_receiving(world):
    world.put("mappings", [{"kind": "FOURNISSEUR", "zl_code": "MARTIN-BRICO", "acd_code": SUPPLIER}])
    world.acd.add("AC", "2025-05-12", [("60640000", 120), (SUPPLIER, -120)])
    world.receive(world.compare()["incoming"][0]["key"])
    assert ("401000", "MARTIN-BRICO", 0, 120) in world.entries()[0][4]


def test_a_page_instead_of_a_fec_changes_nothing(client, world):
    world.acd.fec = lambda *_: "<html>Maintenance</html>"
    res = client.post(f"{world.root}/compare", json={"fiscal_year_id": world.fy})
    assert res.status_code == 502 and "FEC" in res.json()["detail"]


# --- Sauvegarde -------------------------------------------------------------------------------
def test_the_link_follows_the_dossier_backup_but_not_the_password(world, tmp_path):
    entry = world.purchase()
    world.put("mappings", [{"kind": "GENERAL", "zl_code": "625100", "acd_code": "60640000"}])
    world.compare()
    world.send(entry)
    archive = tmp_path / "dossier.zip"
    with SessionLocal() as db:
        build_dossiers_backup_zip(db, [world.cid], archive)
        assert b"secret-acd" not in archive.read_bytes()
        cid = restore_dossiers_backup_zip(db, archive.read_bytes())["restored_dossiers"][0]["id"]
        assert db.query(AcdDossierLink).filter(AcdDossierLink.company_id == cid).one().acd_code == "DUPONT"
        assert db.query(AcdMapping).filter(AcdMapping.company_id == cid).count() == 1
        exchange = db.query(AcdExchange).filter(AcdExchange.company_id == cid).one()
        assert db.get(JournalEntry, exchange.linked_entry_id).company_id == cid
