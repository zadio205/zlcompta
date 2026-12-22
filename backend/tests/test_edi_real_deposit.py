"""Envoi réel d'une déclaration : jamais « envoyée » sans le numéro de dépôt donné par le partenaire."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AuditChainBlock, EdiConfiguration, EdiSoftwareProfile, EdiTransmission
from app.services.edi.adapters import JeDeclareAdapter, NetDeclarationAdapter
from app.services.edi.crypto import encrypt_secret

from helpers import new_company, post_entry

PARTNERS = {"JEDECLARE": (JeDeclareAdapter, "id_depot"), "NET_DECLARATION": (NetDeclarationAdapter, "reference")}


def _luhn(number: str) -> bool:
    return sum(sum(divmod(int(d) * (1 + i % 2), 10)) for i, d in enumerate(reversed(number))) % 10 == 0


_sirens = (str(n) for n in range(400000000, 500000000) if _luhn(str(n)))


@pytest.fixture(params=PARTNERS)
def partner(request):
    return request.param


@pytest.fixture()
def send(partner, monkeypatch):
    """Envoie une CA3 en production vers un faux partenaire, qui donne la réponse voulue. Aucun appel réseau."""
    answers, real_client = [], httpx.Client

    def handler(request):
        answer = answers[-1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    module = PARTNERS[partner][0].__module__
    with TestClient(app) as client:
        monkeypatch.setattr(f"{module}.httpx.Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
        siren = next(_sirens)
        siret = next(f"{siren}{n:05d}" for n in range(1, 99) if _luhn(f"{siren}{n:05d}"))
        c = new_company(client, siren=siren, siret=siret, address="1 rue A", city="Paris", postal_code="75001")
        cid, fy = c["id"], c["fiscal_years"][0]["id"]
        post_entry(client, cid, fy, "2025-03-10", [("411000", 1200, "C1"), ("706000", -1000), ("445710", -200)])
        with SessionLocal() as db:
            db.add(EdiConfiguration(company_id=cid, partner=partner, environment="PRODUCTION", login="x", encrypted_password=encrypt_secret("y"),
                                    sender_siret=siret, partner_number="123", endpoint_url="https://partenaire.test"))
            db.add(EdiSoftwareProfile(company_id=cid, attestation_tva="2027.01.0001", attestation_tdfc="2027.02.0001", test_indicator=False))
            db.commit()

        def call(answer, **extra):
            answers.append(answer)
            res = client.post("/api/edi-edificas/send", json={"company_id": cid, "fiscal_year_id": fy, "flow_type": "TVA", "period_code": "M03", **extra})
            with SessionLocal() as db:
                rows = db.query(EdiTransmission).filter(EdiTransmission.company_id == cid).all()
                events = [b.event_type for b in db.query(AuditChainBlock).filter(AuditChainBlock.company_id == cid, AuditChainBlock.event_type.like("EDI_%"))]
            return res, rows, events

        call.client, call.answers, call.cid = client, answers, cid
        yield call


def test_the_partner_reference_is_the_only_one_recorded(send, partner):
    res, (tx,), events = send(httpx.Response(200, json={PARTNERS[partner][1]: "REF-REELLE-1"}))
    assert res.status_code == 200, res.text
    assert (tx.external_tracking_id, tx.status) == ("REF-REELLE-1", "ENVOYE_ADS")
    assert events == ["EDI_EDIFICAS_SEND"]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, json={}), httpx.Response(200, json={"message": "ok"}), httpx.Response(200, json={"id_depot": "", "reference": None, "tracking_id": " "}),
        httpx.Response(200, json=["REF"]), httpx.Response(200, text="<html>Bienvenue</html>"), httpx.Response(503), httpx.ReadTimeout("délai"),
    ],
    ids=["vide", "message seul", "numéros vides", "liste", "page web", "erreur 503", "délai dépassé"],
)
def test_without_a_reference_the_return_is_never_marked_as_sent(send, answer):
    res, (tx,), events = send(answer)
    assert res.status_code == 502 and "Vérifiez sur le portail" in res.json()["detail"], res.text
    assert (tx.external_tracking_id, tx.status, tx.submitted_at) == (None, "DEPOT_A_VERIFIER", None)
    assert events == ["EDI_EDIFICAS_UNCONFIRMED"]
    shown = send.client.get("/api/edi-edificas/transmissions", params={"company_id": tx.company_id}).json()[0]
    assert (shown["transmission_kind"], shown["status_label"]) == ("NON_TRANSMIS", "Dépôt non confirmé, à vérifier chez le partenaire")


@pytest.mark.parametrize("answer", [httpx.Response(401), httpx.Response(422), httpx.ConnectError("refus")], ids=["401", "422", "injoignable"])
def test_a_refusal_says_nothing_was_sent(send, answer):
    res, rows, events = send(answer)
    assert res.status_code == 502 and "rien n'a été envoyé" in res.json()["detail"], res.text
    assert rows == [] and events == []


def test_after_checking_the_same_file_can_be_sent_again(send, partner):
    _, (tx,), _ = send(httpx.Response(200, json={}))
    res, (again,), _ = send(httpx.Response(200, json={PARTNERS[partner][1]: 4512}), transmission_id=tx.id)
    assert res.status_code == 200, res.text
    assert (again.id, again.external_tracking_id, again.status) == (tx.id, "4512", "ENVOYE_ADS")


def test_an_unreadable_acknowledgement_does_not_change_the_status(send, partner):
    _, (tx,), _ = send(httpx.Response(200, json={PARTNERS[partner][1]: "REF-1"}))
    for answer in (httpx.Response(200, json={}), httpx.Response(200, json={"ack_type": "???"}), httpx.Response(200, text="ok")):
        send.answers.append(answer)
        assert send.client.post(f"/api/edi-edificas/transmissions/{tx.id}/sync-ack").status_code == 502
        with SessionLocal() as db:
            assert db.get(EdiTransmission, tx.id).status == "ENVOYE_ADS"
    send.answers.append(httpx.Response(200, json={"ack_type": "acs", "dgfip_ref": "D1"}))
    assert send.client.post(f"/api/edi-edificas/transmissions/{tx.id}/sync-ack").json()["transmission"]["status"] == "ACCEPTE_ACS"


def _profile(cid, **values):
    with SessionLocal() as db:
        db.query(EdiSoftwareProfile).filter_by(company_id=cid).update(values)
        db.commit()


def test_a_provisional_attestation_cannot_file_for_real(send, partner):
    accepted = httpx.Response(200, json={PARTNERS[partner][1]: "REF-1"})
    _profile(send.cid, attestation_tva="EN-COURS-TVA-2027")
    res, rows, events = send(accepted)
    assert res.status_code == 422 and "attestation EDIFICAS est provisoire" in res.json()["detail"], res.text
    assert rows == [] and events == []


def test_a_test_file_is_never_shown_as_a_filed_return(send, partner):
    _profile(send.cid, attestation_tva="EN-COURS-TVA-2027", test_indicator=True)
    res, (tx,), _ = send(httpx.Response(200, json={PARTNERS[partner][1]: "REF-1"}))
    assert res.status_code == 200, res.text
    shown = send.client.get("/api/edi-edificas/transmissions", params={"company_id": tx.company_id}).json()[0]
    assert (shown["transmission_kind"], shown["status_label"]) == ("TEST", "Fichier de test, ne vaut pas déclaration")


def test_a_real_return_is_shown_as_filed(send, partner):
    _, (tx,), _ = send(httpx.Response(200, json={PARTNERS[partner][1]: "REF-1"}))
    shown = send.client.get("/api/edi-edificas/transmissions", params={"company_id": tx.company_id}).json()[0]
    assert shown["transmission_kind"] == "REEL"
