"""
Moteur Factur-X (EN 16931 / Cross Industry Invoice UN/CEFACT XML) & Réforme 2026 :
- Génération XML CII conforme EN 16931
- Import & parsing XML Factur-X entrant avec pré-comptabilisation automatique
- Suivi du cycle de vie obligatoire (DEPOSEE -> RECUE -> APPROUVEE -> ENCAISSEE) et flag e-reporting
"""
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from sqlalchemy.orm import Session
from ..models import Company, FacturXInvoice
from ..schemas import FacturXCreateRequest, FacturXImportXMLRequest, GuidedInvoiceCreate
from .accounting import create_guided_invoice_entry
from .paf import append_audit_block


def build_facturx_cii_xml(
    company: Company,
    req: FacturXCreateRequest,
    amount_tva: float,
    amount_ttc: float,
) -> str:
    seller_name = company.name if req.direction == "SORTANTE" else req.counterparty_name
    seller_siren = company.siren if req.direction == "SORTANTE" else req.counterparty_siren
    buyer_name = req.counterparty_name if req.direction == "SORTANTE" else company.name
    buyer_siren = req.counterparty_siren if req.direction == "SORTANTE" else company.siren
    # Un SIREN inconnu est omis, jamais remplacé par celui d'un autre
    buyer_id_xml = f'\n          <ram:ID schemeID="0002">{buyer_siren}</ram:ID>' if buyer_siren else ""

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
                          xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
                          xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
  <rsm:ExchangedDocumentContext>
    <ram:GuidelineSpecifiedDocumentContextParameter>
      <ram:ID>urn:cen.eu:en16931:2017#compliant#urn:factur-x.eu:1p0:{req.profile.lower()}</ram:ID>
    </ram:GuidelineSpecifiedDocumentContextParameter>
  </rsm:ExchangedDocumentContext>
  <rsm:ExchangedDocument>
    <ram:ID>{req.invoice_number}</ram:ID>
    <ram:TypeCode>380</ram:TypeCode>
    <ram:IssueDateTime>
      <udt:DateTimeString format="102">{req.issue_date.strftime('%Y%m%d')}</udt:DateTimeString>
    </ram:IssueDateTime>
    <ram:IncludedNote>
      <ram:Content>Catégorie: {req.operation_category} | Option TVA débits: {'OUI' if req.tva_on_debits else 'NON'}</ram:Content>
    </ram:IncludedNote>
  </rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>
    <ram:IncludedSupplyChainTradeLineItem>
      <ram:AssociatedDocumentLineDocument>
        <ram:LineID>1</ram:LineID>
      </ram:AssociatedDocumentLineDocument>
      <ram:SpecifiedTradeProduct>
        <ram:Name>Prestation {req.operation_category} — {req.invoice_number}</ram:Name>
      </ram:SpecifiedTradeProduct>
      <ram:SpecifiedLineTradeAgreement>
        <ram:NetPriceProductTradePrice>
          <ram:ChargeAmount>{req.amount_ht:.2f}</ram:ChargeAmount>
        </ram:NetPriceProductTradePrice>
      </ram:SpecifiedLineTradeAgreement>
      <ram:SpecifiedLineTradeDelivery>
        <ram:BilledQuantity unitCode="C62">1.0000</ram:BilledQuantity>
      </ram:SpecifiedLineTradeDelivery>
      <ram:SpecifiedLineTradeSettlement>
        <ram:ApplicableTradeTax>
          <ram:TypeCode>VAT</ram:TypeCode>
          <ram:CategoryCode>S</ram:CategoryCode>
          <ram:RateApplicablePercent>{req.tva_rate:.2f}</ram:RateApplicablePercent>
        </ram:ApplicableTradeTax>
        <ram:SpecifiedTradeSettlementLineMonetarySummation>
          <ram:LineTotalAmount>{req.amount_ht:.2f}</ram:LineTotalAmount>
        </ram:SpecifiedTradeSettlementLineMonetarySummation>
      </ram:SpecifiedLineTradeSettlement>
    </ram:IncludedSupplyChainTradeLineItem>
    <ram:ApplicableHeaderTradeAgreement>
      <ram:SellerTradeParty>
        <ram:Name>{seller_name}</ram:Name>
        <ram:SpecifiedLegalOrganization>
          <ram:ID schemeID="0002">{seller_siren}</ram:ID>
        </ram:SpecifiedLegalOrganization>
        <ram:PostalTradeAddress>
          <ram:CountryID>FR</ram:CountryID>
        </ram:PostalTradeAddress>
      </ram:SellerTradeParty>
      <ram:BuyerTradeParty>
        <ram:Name>{buyer_name}</ram:Name>
        <ram:SpecifiedLegalOrganization>{buyer_id_xml}
        </ram:SpecifiedLegalOrganization>
        <ram:PostalTradeAddress>
          <ram:CountryID>FR</ram:CountryID>
        </ram:PostalTradeAddress>
      </ram:BuyerTradeParty>
    </ram:ApplicableHeaderTradeAgreement>
    <ram:ApplicableHeaderTradeDelivery/>
    <ram:ApplicableHeaderTradeSettlement>
      <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
      <ram:ApplicableTradeTax>
        <ram:CalculatedAmount>{amount_tva:.2f}</ram:CalculatedAmount>
        <ram:TypeCode>VAT</ram:TypeCode>
        <ram:BasisAmount>{req.amount_ht:.2f}</ram:BasisAmount>
        <ram:CategoryCode>S</ram:CategoryCode>
        <ram:RateApplicablePercent>{req.tva_rate:.2f}</ram:RateApplicablePercent>
      </ram:ApplicableTradeTax>
      <ram:SpecifiedTradePaymentTerms>
        <ram:DueDateDateTime>
          <udt:DateTimeString format="102">{req.due_date.strftime('%Y%m%d')}</udt:DateTimeString>
        </ram:DueDateDateTime>
      </ram:SpecifiedTradePaymentTerms>
      <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        <ram:LineTotalAmount>{req.amount_ht:.2f}</ram:LineTotalAmount>
        <ram:TaxBasisTotalAmount>{req.amount_ht:.2f}</ram:TaxBasisTotalAmount>
        <ram:TaxTotalAmount currencyID="EUR">{amount_tva:.2f}</ram:TaxTotalAmount>
        <ram:GrandTotalAmount>{amount_ttc:.2f}</ram:GrandTotalAmount>
        <ram:DuePayableAmount>{amount_ttc:.2f}</ram:DuePayableAmount>
      </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    </ram:ApplicableHeaderTradeSettlement>
  </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""


def create_facturx_invoice(db: Session, company_id: int, req: FacturXCreateRequest) -> FacturXInvoice:
    company = db.query(Company).filter(Company.id == company_id).first()
    amount_tva = round(req.amount_ht * (req.tva_rate / 100.0), 2)
    amount_ttc = round(req.amount_ht + amount_tva, 2)
    xml_payload = build_facturx_cii_xml(company, req, amount_tva, amount_ttc)

    linked_entry_id = None
    if req.auto_book:
        entry = create_guided_invoice_entry(
            db,
            company_id,
            GuidedInvoiceCreate(
                fiscal_year_id=req.fiscal_year_id,
                operation_type="VENTE" if req.direction == "SORTANTE" else "ACHAT",
                ecriture_date=req.issue_date,
                piece_ref=req.invoice_number,
                counterparty_name=req.counterparty_name,
                description=f"Factur-X {req.profile} ({req.operation_category})",
                base_account="706000" if req.direction == "SORTANTE" else "607000",
                amount_ht=req.amount_ht,
                tva_rate=req.tva_rate,
                validate_immediately=True,
            ),
        )
        entry.source = "FACTURX"
        linked_entry_id = entry.id

    inv = FacturXInvoice(
        company_id=company_id,
        fiscal_year_id=req.fiscal_year_id,
        direction=req.direction,
        invoice_number=req.invoice_number,
        issue_date=req.issue_date,
        due_date=req.due_date,
        counterparty_name=req.counterparty_name,
        counterparty_siren=req.counterparty_siren,
        operation_category=req.operation_category,
        tva_on_debits=req.tva_on_debits,
        amount_ht=req.amount_ht,
        tva_rate=req.tva_rate,
        amount_tva=amount_tva,
        amount_ttc=amount_ttc,
        profile=req.profile,
        lifecycle_status="DEPOSEE" if req.direction == "SORTANTE" else "RECUE",
        e_reporting_required=req.e_reporting_required,
        xml_payload=xml_payload,
        linked_entry_id=linked_entry_id,
    )
    db.add(inv)
    append_audit_block(
        db,
        company_id=company_id,
        event_type="FACTURX_SCELLEMENT",
        reference=req.invoice_number,
        payload={
            "direction": req.direction,
            "counterparty": req.counterparty_name,
            "ttc": amount_ttc,
            "profile": req.profile,
        },
    )
    db.commit()
    db.refresh(inv)
    return inv


def import_facturx_xml(db: Session, company_id: int, req: FacturXImportXMLRequest) -> FacturXInvoice:
    root = ET.fromstring(req.xml_content.strip())

    def find_text(suffix: str, default: str = "") -> str:
        for elem in root.iter():
            if elem.tag.endswith(suffix) and elem.text:
                return elem.text.strip()
        return default

    inv_num = find_text("ExchangedDocument/ID") or find_text("ID", "FX-IMP-001")
    dt_str = find_text("DateTimeString", date.today().strftime("%Y%m%d"))
    try:
        issue_dt = date(int(dt_str[:4]), int(dt_str[4:6]), int(dt_str[6:8]))
    except Exception:
        issue_dt = date.today()

    ht = float(find_text("TaxBasisTotalAmount", "1000.00"))
    rate = float(find_text("RateApplicablePercent", "20.0"))
    seller_name = find_text("Name", "Fournisseur Factur-X")

    create_req = FacturXCreateRequest(
        fiscal_year_id=req.fiscal_year_id,
        direction=req.direction,
        invoice_number=inv_num,
        issue_date=issue_dt,
        due_date=issue_dt + timedelta(days=30),
        counterparty_name=seller_name,
        counterparty_siren="",
        operation_category="SERVICES",
        amount_ht=ht,
        tva_rate=rate,
        profile="EN16931",
        auto_book=req.auto_book,
    )
    return create_facturx_invoice(db, company_id, create_req)
