"""Import Factur-X : la facture est enregistrée telle qu'elle est écrite, ou refusée. Rien n'est inventé."""
import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import FacturXInvoice, JournalEntry

from helpers import SALE, new_company

SUPPLIER_SIREN = "443061841"


def cii(buyer_siren: str, **over) -> str:
    """Facture CII EN 16931 valide de 500 € HT à 20 %, dont chaque valeur peut être changée ou retirée (None)."""
    v = {
        "number": "F-2025-0042", "type_code": "380", "day": "20250510", "due": "20250609", "currency": "EUR",
        "seller": "Durand &amp; Fils", "seller_siren": SUPPLIER_SIREN, "buyer": "Dossier de test",
        "ht": "500.00", "tva": "100.00", "ttc": "600.00", "taxes": [("500.00", "100.00", "20.00", "S")], **over,
    }

    def tag(name, value, attrs=""):
        return "" if value is None else f"<ram:{name}{attrs}>{value}</ram:{name}>"

    def org(siren):
        return f'<ram:SpecifiedLegalOrganization><ram:ID schemeID="0002">{siren}</ram:ID></ram:SpecifiedLegalOrganization>' if siren else ""

    taxes = "".join(
        f"<ram:ApplicableTradeTax>{tag('CalculatedAmount', a)}<ram:TypeCode>VAT</ram:TypeCode>{tag('BasisAmount', b)}"
        f"<ram:CategoryCode>{c}</ram:CategoryCode>{tag('RateApplicablePercent', r)}</ram:ApplicableTradeTax>"
        for b, a, r, c in v["taxes"]
    )
    due = f'<ram:SpecifiedTradePaymentTerms><ram:DueDateDateTime><udt:DateTimeString format="102">{v["due"]}</udt:DateTimeString></ram:DueDateDateTime></ram:SpecifiedTradePaymentTerms>' if v["due"] else ""
    issued = f'<ram:IssueDateTime><udt:DateTimeString format="102">{v["day"]}</udt:DateTimeString></ram:IssueDateTime>' if v["day"] else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
  xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
  xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
  <rsm:ExchangedDocumentContext><ram:GuidelineSpecifiedDocumentContextParameter><ram:ID>urn:cen.eu:en16931:2017</ram:ID></ram:GuidelineSpecifiedDocumentContextParameter></rsm:ExchangedDocumentContext>
  <rsm:ExchangedDocument>{tag('ID', v['number'])}{tag('TypeCode', v['type_code'])}{issued}</rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>
    <ram:IncludedSupplyChainTradeLineItem><ram:SpecifiedTradeProduct><ram:Name>Ramettes de papier</ram:Name></ram:SpecifiedTradeProduct></ram:IncludedSupplyChainTradeLineItem>
    <ram:ApplicableHeaderTradeAgreement>
      <ram:SellerTradeParty>{tag('Name', v['seller'])}{org(v['seller_siren'])}</ram:SellerTradeParty>
      <ram:BuyerTradeParty>{tag('Name', v['buyer'])}{org(buyer_siren)}</ram:BuyerTradeParty>
    </ram:ApplicableHeaderTradeAgreement>
    <ram:ApplicableHeaderTradeSettlement>{tag('InvoiceCurrencyCode', v['currency'])}{taxes}{due}
      <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        {tag('TaxBasisTotalAmount', v['ht'])}{tag('TaxTotalAmount', v['tva'], ' currencyID="EUR"')}{tag('GrandTotalAmount', v['ttc'])}
      </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    </ram:ApplicableHeaderTradeSettlement>
  </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""


class Dossier:
    def __init__(self, client):
        c = new_company(client)
        self.client, self.id, self.siren, self.fy = client, c["id"], c["siren"], c["fiscal_years"][0]["id"]

    def send(self, xml, direction="ENTRANTE"):
        return self.client.post(
            f"/api/companies/{self.id}/facturx/import-xml",
            json={"fiscal_year_id": self.fy, "xml_content": xml, "direction": direction, "auto_book": True},
        )

    def stored(self):
        """Factures et écritures du dossier : (facture, écriture, lignes signées)."""
        with SessionLocal() as db:
            invoices = db.query(FacturXInvoice).filter(FacturXInvoice.company_id == self.id).all()
            entries = db.query(JournalEntry).filter(JournalEntry.company_id == self.id).all()
            lines = [[(l.account_num, round(l.debit - l.credit, 2)) for l in e.lines] for e in entries]
            return invoices, entries, lines


@pytest.fixture()
def dossier():
    with TestClient(app) as client:
        yield Dossier(client)


def test_invoice_is_recorded_as_written_and_stays_a_draft(dossier):
    xml = cii(dossier.siren)
    res = dossier.send(xml)
    assert res.status_code == 200, res.text
    (inv,), (entry,), (lines,) = dossier.stored()
    assert (inv.invoice_number, inv.counterparty_name, inv.counterparty_siren) == ("F-2025-0042", "Durand & Fils", SUPPLIER_SIREN)
    assert (inv.amount_ht, inv.amount_tva, inv.amount_ttc, inv.tva_rate) == (500.0, 100.0, 600.0, 20.0)
    assert (str(inv.issue_date), str(inv.due_date)) == ("2025-05-10", "2025-06-09")
    assert inv.xml_payload == xml  # l'original est conservé
    assert entry.status == "OUVERTE" and entry.piece_ref == "F-2025-0042" and inv.linked_entry_id == entry.id
    assert lines == [("607000", 500.0), ("445660", 100.0), ("401000", -600.0)]


def test_credit_note_is_booked_the_other_way_round(dossier):
    assert dossier.send(cii(dossier.siren, type_code="381", number="AV-1")).status_code == 200
    (inv,), _, (lines,) = dossier.stored()
    assert lines == [("607000", -500.0), ("445660", -100.0), ("401000", 600.0)]
    assert inv.amount_ttc == -600.0


def test_each_vat_rate_has_its_own_line(dossier):
    taxes = [("100.00", "20.00", "20.00", "S"), ("200.00", "11.00", "5.50", "S"), ("50.00", "0.00", "0", "E")]
    res = dossier.send(cii(dossier.siren, ht="350.00", tva="31.00", ttc="381.00", taxes=taxes))
    assert res.status_code == 200, res.text
    _, _, (lines,) = dossier.stored()
    assert lines == [("607000", 100.0), ("445660", 20.0), ("607000", 200.0), ("445660", 11.0), ("607000", 50.0), ("401000", -381.0)]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"ht": None}, "le total HT"),
        ({"ttc": None}, "le total TTC"),
        ({"number": None}, "le numéro de facture"),
        ({"seller": None}, "le nom du vendeur"),
        ({"day": None}, "la date de facture"),
        ({"type_code": None}, "le type de document"),
        ({"currency": "USD"}, "euros"),
        ({"type_code": "386"}, "acompte"),
        ({"type_code": "999"}, "non pris en charge"),
        ({"ttc": "620.00"}, "incohérents"),
        ({"ht": "NaN"}, "illisible"),
        ({"ht": "cinq cents"}, "illisible"),
        ({"day": "20251345"}, "illisible"),
        ({"taxes": [("400.00", "100.00", "20.00", "S")]}, "ventilation"),
        ({"ht": "-500.00", "tva": "-100.00", "ttc": "-600.00", "taxes": []}, "négatifs"),
        ({"seller_siren": "OURS"}, "ne peut pas être importée dans ce sens"),
    ],
)
def test_incomplete_or_inconsistent_invoice_is_refused_and_leaves_nothing(dossier, change, reason):
    buyer = dossier.siren
    if change.get("seller_siren") == "OURS":
        change, buyer = {"seller_siren": dossier.siren}, "552100554"
    res = dossier.send(cii(buyer, **change))
    assert res.status_code == 400 and reason in res.json()["detail"], res.text
    assert dossier.stored()[:2] == ([], [])


def test_invoice_of_another_company_is_refused(dossier):
    res = dossier.send(cii("552100554"))
    assert res.status_code == 400 and "552100554" in res.json()["detail"]
    assert dossier.stored()[:2] == ([], [])


def test_same_invoice_cannot_be_imported_twice(dossier):
    assert dossier.send(cii(dossier.siren)).status_code == 200
    again = dossier.send(cii(dossier.siren))
    assert again.status_code == 400 and "déjà enregistrée" in again.json()["detail"]
    # Le même numéro chez un autre fournisseur est une autre facture
    assert dossier.send(cii(dossier.siren, seller="Autre SARL", seller_siren="552100554")).status_code == 200
    assert len(dossier.stored()[1]) == 2


def test_refused_date_leaves_neither_invoice_nor_entry(dossier):
    res = dossier.send(cii(dossier.siren, day="20310510"))
    assert res.status_code == 400 and "hors de l'exercice" in res.json()["detail"]
    assert dossier.stored()[:2] == ([], [])


@pytest.mark.parametrize("xml", ["pas du xml", "<a/>", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'])
def test_unreadable_file_is_refused(dossier, xml):
    assert dossier.send(xml).status_code == 400


def test_our_own_invoice_can_be_read_back_by_its_customer(dossier):
    """Aller-retour complet, avec un nom qui contient des caractères réservés du XML."""
    customer = Dossier(dossier.client)
    made = dossier.client.post(
        f"/api/companies/{dossier.id}/facturx",
        json={
            "fiscal_year_id": dossier.fy, "direction": "SORTANTE", "invoice_number": "FAC-2025-0001", "issue_date": "2025-05-10",
            "due_date": "2025-06-10", "counterparty_name": "Léa & <Fils>", "counterparty_siren": customer.siren, "amount_ht": 99.99, **SALE,
        },
    )
    assert made.status_code == 200, made.text
    pdf = dossier.client.get(f"/api/companies/{dossier.id}/facturx/{made.json()['id']}/pdf")
    assert pdf.status_code == 200, pdf.text
    res = customer.client.post(
        f"/api/companies/{customer.id}/facturx/import-pdf?fiscal_year_id={customer.fy}",
        files={"file": ("facture.pdf", pdf.content, "application/pdf")},
    )
    assert res.status_code == 200 and res.json()["extracted_xml_filename"] == "factur-x.xml", res.text
    (inv,), (entry,), (lines,) = customer.stored()
    assert (inv.invoice_number, inv.counterparty_name, inv.counterparty_siren) == ("FAC-2025-0001", "Dossier de test", dossier.siren)
    assert lines == [("607000", 99.99), ("445660", 20.0), ("401000", -119.99)] and entry.status == "OUVERTE"
