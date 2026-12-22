"""Factures émises : fichier conforme au schéma officiel, rien d'inventé, rien d'enregistré en cas de refus."""
import pytest
from facturx import xml_check_xsd
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Company, FacturXInvoice, JournalEntry
from app.services.accounting import vat_amount
from app.services.cii import parse_cii

from helpers import SALE, new_company, random_siren


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def dossier(client):
    company = new_company(client)
    return company["id"], company["fiscal_years"][0]


def _create(client, dossier, **over):
    cid, fy = dossier
    body = {
        "fiscal_year_id": fy["id"], "invoice_number": "F-1", "issue_date": fy["start_date"], "due_date": fy["end_date"],
        "counterparty_name": "Durand & Fils", "counterparty_siren": random_siren(), "amount_ht": 1000.0, **SALE, **over,
    }
    return client.post(f"/api/companies/{cid}/facturx", json=body)


def _count(cid):
    with SessionLocal() as db:
        return db.query(FacturXInvoice).filter_by(company_id=cid).count(), db.query(JournalEntry).filter_by(company_id=cid).count()


@pytest.mark.parametrize("over", [
    {}, {"counterparty_siren": ""}, {"direction": "ENTRANTE"}, {"operation_category": "BIENS"}, {"operation_category": "MIXTE"}, {"tva_on_debits": True},
    {"tva_rate": 5.5, "amount_ht": 0.01}, {"tva_rate": 0, "tva_exemption_reason": "Export, art. 262 I <CGI>"}, {"counterparty_name": "Société Œuvre d'été 株式会社"},
])
def test_every_kind_of_invoice_follows_the_official_schema(client, dossier, over):
    res = _create(client, dossier, **over)
    assert res.status_code == 200, res.text
    xml = res.json()["xml_payload"].encode()
    assert xml_check_xsd(xml, flavor="factur-x", level="en16931")
    assert b">urn:cen.eu:en16931:2017<" in xml
    assert parse_cii(xml).number == "F-1"


def test_vat_numbers_are_deduced_from_the_siren(client, dossier):
    with SessionLocal() as db:
        company = db.get(Company, dossier[0])
        company.siren, company.tva_intracom = "732829320", ""
        db.commit()
    assert "<ram:ID schemeID=\"VA\">FR44732829320</ram:ID>" in _create(client, dossier).json()["xml_payload"]


def test_an_invoice_without_vat_states_why(client, dossier):
    refused = _create(client, dossier, tva_rate=0)
    assert refused.status_code == 400 and "motif" in refused.json()["detail"]
    with SessionLocal() as db:
        db.get(Company, dossier[0]).tva_regime = "FRANCHISE"
        db.commit()
    assert "art. 293 B du CGI" in _create(client, dossier, tva_rate=0).json()["xml_payload"]


@pytest.mark.parametrize("over", [
    {"amount_ht": 0}, {"amount_ht": -10}, {"invoice_number": " "}, {"counterparty_name": ""}, {"counterparty_siren": "123456789"},
    {"description": " "}, {"counterparty_address": ""}, {"counterparty_postal_code": ""}, {"counterparty_city": ""}, {"quantity": 0}, {"quantity": 30000},
    {"due_date": "2000-01-01"}, {"tva_rate": -5}, {"direction": "AUTRE"}, {"counterparty_name": "Nom\x01illisible"},
])
def test_a_refused_invoice_leaves_nothing(client, dossier, over):
    before = _count(dossier[0])
    assert _create(client, dossier, **over).status_code in (400, 422)
    assert _count(dossier[0]) == before


def test_a_sales_number_is_used_once(client, dossier):
    assert _create(client, dossier).status_code == 200
    again = _create(client, dossier, counterparty_name="Un autre client")
    assert again.status_code == 400 and "déjà enregistrée" in again.json()["detail"]
    assert _count(dossier[0])[0] == 1


def test_a_new_invoice_is_not_shown_as_filed(client, dossier):
    cid = dossier[0]
    inv = _create(client, dossier, invoice_number='F/2025 "é"').json()["id"]
    assert client.get(f"/api/companies/{cid}/facturx").json()[0]["lifecycle_status"] == "EMISE"
    assert client.patch(f"/api/companies/{cid}/facturx/{inv}/status?status=TRANSMISE").status_code == 400
    assert client.patch(f"/api/companies/{cid}/facturx/{inv}/status?status=DEPOSEE").status_code == 200
    assert client.get(f"/api/companies/{cid}/facturx/{inv}/pdf").status_code == 200


@pytest.mark.parametrize("ht, rate, vat", [(1.0, 5.5, 0.06), (2.5, 5.5, 0.14), (10.1, 2.5, 0.25), (0.3, 5, 0.02), (99.99, 20, 20.0), (1.5, 1, 0.02)])
def test_half_cents_are_rounded_up(ht, rate, vat):
    assert vat_amount(ht, rate) == vat


def _pdf_text(client, cid, invoice_id):
    import io

    from pypdf import PdfReader

    pdf = client.get(f"/api/companies/{cid}/facturx/{invoice_id}/pdf")
    assert pdf.status_code == 200
    reader = PdfReader(io.BytesIO(pdf.content))
    fonts = {f.get_object()["/BaseFont"] for page in reader.pages for f in page["/Resources"]["/Font"].values()}
    assert all("+" in name for name in fonts), fonts  # polices incorporées
    return " ".join(" ".join(page.extract_text() for page in reader.pages).split())


def test_the_printed_invoice_carries_every_legal_mention(client):
    siren = random_siren()
    company = new_company(client, name="Menuiserie Léa", siren=siren, legal_form="SARL", capital_social=12500, rcs_city="Lyon")
    dossier = (company["id"], company["fiscal_years"][0])
    res = _create(client, dossier, quantity=4, tva_on_debits=True, delivery_date="2025-01-15", counterparty_siren="552100554")
    assert res.status_code == 200, res.text
    text = _pdf_text(client, dossier[0], res.json()["id"])
    for mention in (
        "Facture F-1", "Menuiserie Léa", "1 rue de la Paix", "75002 Paris", f"SIREN : {siren}", f"TVA : FR{(12 + 3 * (int(siren) % 97)) % 97:02d}{siren}", "Durand & Fils", "2 rue du Port",
        "69002 Lyon", "SIREN : 552100554", "Pose d'une cloison", "250,00 €", "1 000,00 €", "20 %", "200,00 €", "1 200,00 €", "15/01/2025", "31/12/2025",
        f"SARL au capital de 12 500 € — RCS Lyon {siren}", "majoré de 10 points", "indemnité forfaitaire de 40 €", "Pas d'escompte",
        "prestation de services", "d'après les débits",
    ):
        assert mention in text, mention


def test_own_terms_replace_the_defaults(client, dossier):
    xml = _create(client, dossier, late_payment_terms="Trois fois le taux légal.", discount_terms="2 % à dix jours.").json()["xml_payload"]
    assert "Trois fois le taux légal." in xml and "2 % à dix jours." in xml and "majoré de 10 points" not in xml and "Pas d'escompte" not in xml


def test_nothing_is_invented_on_a_purchase(client, dossier):
    xml = _create(client, dossier, direction="ENTRANTE", description="", counterparty_address="", counterparty_postal_code="", counterparty_city="").json()["xml_payload"]
    assert "SubjectCode" not in xml and "ActualDelivery" not in xml


def test_the_seller_address_is_required(client):
    company = new_company(client, address="")
    res = _create(client, (company["id"], company["fiscal_years"][0]))
    assert res.status_code == 400 and "fiche du dossier" in res.json()["detail"]


def test_a_foreign_customer_keeps_its_country(client, dossier):
    res = _create(client, dossier, counterparty_country="BE", counterparty_postal_code="", counterparty_siren="").json()
    assert "<ram:CountryID>BE</ram:CountryID>" in res["xml_payload"] and "BE" in _pdf_text(client, dossier[0], res["id"])


def test_an_address_typed_on_one_line_is_understood(client, dossier):
    xml = _create(client, dossier, counterparty_address="12 Place Bellecour, 69002 Lyon", counterparty_postal_code="", counterparty_city="").json()["xml_payload"]
    assert "<ram:PostcodeCode>69002</ram:PostcodeCode><ram:LineOne>12 Place Bellecour</ram:LineOne><ram:CityName>Lyon</ram:CityName>" in xml
