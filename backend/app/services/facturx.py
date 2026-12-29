"""
Moteur Factur-X (EN 16931 / Cross Industry Invoice UN/CEFACT XML) & Réforme 2026 :
- Génération XML CII conforme EN 16931
- Import XML Factur-X entrant : écriture en brouillard, à vérifier avant validation (lecture dans cii.py)
- Suivi du cycle de vie, saisi à la main. Rien n'est transmis d'ici : la version entreprise envoie par `e_invoicing.py`
"""
import logging
import re
from dataclasses import dataclass, replace
from typing import List, Optional
from xml.sax.saxutils import escape
from facturx import xml_check_xsd
from fastapi import HTTPException
from lxml import etree
from sqlalchemy.orm import Session
from ..database import take_write_lock
from ..models import Company, FacturXInvoice, FiscalYear, JournalEntry, SupplierOcrRule, ThirdParty
from ..schemas import FacturXCreateRequest, FacturXImportXMLRequest, JournalEntryCreate
from .accounting import create_journal_entry
from .cii import CiiInvoice, CiiParty, CiiTax, InvalidInvoice, parse_cii, require_bookable
from .company_rules import check_siren
from .invoice_lines import DEPOSIT_ACCOUNT, SALE_ACCOUNT, InvoiceLine, RateTotal, display_rate, read_lines, total_ht, totals, vat_breakdown
from .paf import append_audit_block

logger = logging.getLogger("zlcompta.facturx")


_GUIDELINE = "urn:cen.eu:en16931:2017"
_TYPE_CODES = {"FACTURE": "380", "ACOMPTE": "386", "SOLDE": "380", "AVOIR": "381", "AVOIR_ACOMPTE": "503"}
_CREDIT_NOTES = ("AVOIR", "AVOIR_ACOMPTE")
# Cadre de facturation français (BT-23) : biens, services ou mixte, puis 1 pour une facture, 4 après acompte
_PROCESS = {"BIENS": "B", "SERVICES": "S", "MIXTE": "M"}
_VAT_POINT = {"SERVICES": "72", "BIENS": "29"}  # exigibilité : encaissement, livraison


@dataclass
class _Party:
    name: str
    siren: str = ""
    vat_id: str = ""
    address: str = ""
    postal_code: str = ""
    city: str = ""
    country: str = "FR"


def _tag(name: str, value: str, attributes: str = "") -> str:
    return f"<ram:{name}{attributes}>{escape(value)}</ram:{name}>" if value else ""


def _party_xml(tag: str, party: _Party) -> str:
    # Un identifiant ou une adresse inconnus sont omis, jamais remplacés par ceux d'un autre
    siren = _tag("ID", party.siren, ' schemeID="0002"')
    vat_id = _tag("ID", party.vat_id, ' schemeID="VA"')
    organization = f"<ram:SpecifiedLegalOrganization>{siren}</ram:SpecifiedLegalOrganization>" if siren else ""
    registration = f"<ram:SpecifiedTaxRegistration>{vat_id}</ram:SpecifiedTaxRegistration>" if vat_id else ""
    address = _tag("PostcodeCode", party.postal_code) + _tag("LineOne", party.address) + _tag("CityName", party.city) + _tag("CountryID", party.country)
    return f"""<ram:{tag}>
        {_tag("Name", party.name)}
        {organization}
        <ram:PostalTradeAddress>{address}</ram:PostalTradeAddress>
        {registration}
      </ram:{tag}>"""


def _french_vat_id(siren: str) -> str:
    """Numéro de TVA français : il se déduit du SIREN."""
    return f"FR{(12 + 3 * (int(siren) % 97)) % 97:02d}{siren}" if siren.isdigit() and len(siren) == 9 else ""


def _exemption_reason(company: Company, req: FacturXCreateRequest, breakdown: List[RateTotal]) -> str:
    if all(t.rate for t in breakdown):
        return ""
    reason = req.tva_exemption_reason.strip()
    if not reason and req.direction == "SORTANTE" and (company.tva_regime or "").upper().startswith("FRANCHISE"):
        reason = "TVA non applicable, art. 293 B du CGI"
    if not reason:
        raise InvalidInvoice("sans TVA, le motif est obligatoire sur la facture (article du CGI, export, autoliquidation…).")
    return reason


_OPERATIONS = {
    "SERVICES": "prestation de services",
    "BIENS": "livraison de biens",
    "MIXTE": "livraison de biens et prestation de services",
}
_LATE_PAYMENT = (
    "Pénalités de retard exigibles dès le lendemain de l'échéance, au taux de refinancement de la Banque centrale européenne "
    "majoré de 10 points (art. L441-10 du code de commerce)."
)
_RECOVERY_FEE = "En cas de retard de paiement, un client professionnel doit une indemnité forfaitaire de 40 € pour frais de recouvrement."
_NO_DISCOUNT = "Pas d'escompte pour paiement anticipé."


def _seller_identity(company: Company) -> str:
    """Forme juridique, capital et registre : mentions propres au vendeur."""
    form = (company.legal_form or "").strip()
    if form.upper() in ("EI", "EIRL", "MICRO", "AUTO-ENTREPRENEUR"):
        parts = ["Entrepreneur individuel (EI)"]
    else:
        capital = f" au capital de {company.capital_social:,.2f} €".replace(",", " ").replace(".", ",").replace(",00 €", " €") if company.capital_social else ""
        parts = [f"{form}{capital}"] if form else []
    if company.rcs_city and company.siren:
        parts.append(f"RCS {company.rcs_city} {company.siren}")
    return " — ".join(parts)


def _notes(company: Company, req: FacturXCreateRequest) -> list[tuple[str, str]]:
    """Mentions de la facture (code UNTDID 4451, texte). Celles d'un achat appartiennent au fournisseur : on n'en invente pas."""
    notes = [("", f"Nature de l'opération : {_OPERATIONS.get(req.operation_category, req.operation_category)}.")]
    if req.tva_on_debits:
        notes.append(("", "Option pour le paiement de la taxe d'après les débits."))
    if req.direction == "SORTANTE":
        notes += [
            ("REG", _seller_identity(company)),
            ("PMD", req.late_payment_terms.strip() or _LATE_PAYMENT),
            ("PMT", _RECOVERY_FEE),
            ("AAB", req.discount_terms.strip() or _NO_DISCOUNT),
        ]
    return [(code, text) for code, text in notes if text]


def _invoice_lines(req: FacturXCreateRequest) -> List[InvoiceLine]:
    """Lignes de la facture : celles saisies, ou l'unique prestation décrite par la quantité et le montant hors taxes."""
    if req.lines:
        return read_lines(req.lines)
    amount = round(req.amount_ht, 2)
    quantity = round(req.quantity, 4)
    if amount <= 0:
        raise InvalidInvoice("le montant hors taxes doit être positif. Pour annuler une facture, établissez un avoir.")
    if not 0 <= req.tva_rate < 100:
        raise InvalidInvoice("taux de TVA invalide.")
    if quantity <= 0:
        raise InvalidInvoice("la quantité doit être positive.")
    price = round(amount / quantity, 4)
    if round(price * quantity, 2) != amount:
        raise InvalidInvoice("le montant hors taxes ne correspond pas à la quantité multipliée par un prix unitaire. Vérifiez la quantité.")
    return [InvoiceLine(req.description.strip(), quantity, price, req.tva_rate, amount)]


def _line_xml(number: int, line: InvoiceLine) -> str:
    return f"""
    <ram:IncludedSupplyChainTradeLineItem>
      <ram:AssociatedDocumentLineDocument>
        <ram:LineID>{number}</ram:LineID>
      </ram:AssociatedDocumentLineDocument>
      <ram:SpecifiedTradeProduct>
        <ram:Name>{escape(line.description)}</ram:Name>
      </ram:SpecifiedTradeProduct>
      <ram:SpecifiedLineTradeAgreement>
        <ram:NetPriceProductTradePrice>
          <ram:ChargeAmount>{line.unit_price:.4f}</ram:ChargeAmount>
        </ram:NetPriceProductTradePrice>
      </ram:SpecifiedLineTradeAgreement>
      <ram:SpecifiedLineTradeDelivery>
        <ram:BilledQuantity unitCode="C62">{line.quantity:.4f}</ram:BilledQuantity>
      </ram:SpecifiedLineTradeDelivery>
      <ram:SpecifiedLineTradeSettlement>
        <ram:ApplicableTradeTax>
          <ram:TypeCode>VAT</ram:TypeCode>
          <ram:CategoryCode>{"S" if line.tva_rate else "E"}</ram:CategoryCode>
          <ram:RateApplicablePercent>{line.tva_rate:.2f}</ram:RateApplicablePercent>
        </ram:ApplicableTradeTax>
        <ram:SpecifiedTradeSettlementLineMonetarySummation>
          <ram:LineTotalAmount>{line.amount_ht:.2f}</ram:LineTotalAmount>
        </ram:SpecifiedTradeSettlementLineMonetarySummation>
      </ram:SpecifiedLineTradeSettlement>
    </ram:IncludedSupplyChainTradeLineItem>"""


def _tax_xml(tax: RateTotal, reason: str, vat_point: str) -> str:
    reason_xml = f"\n        <ram:ExemptionReason>{escape(reason)}</ram:ExemptionReason>" if not tax.rate else ""
    vat_point_xml = f"\n        <ram:DueDateTypeCode>{vat_point}</ram:DueDateTypeCode>" if vat_point and tax.rate else ""
    return f"""
      <ram:ApplicableTradeTax>
        <ram:CalculatedAmount>{tax.tva:.2f}</ram:CalculatedAmount>
        <ram:TypeCode>VAT</ram:TypeCode>{reason_xml}
        <ram:BasisAmount>{tax.base:.2f}</ram:BasisAmount>
        <ram:CategoryCode>{"S" if tax.rate else "E"}</ram:CategoryCode>{vat_point_xml}
        <ram:RateApplicablePercent>{tax.rate:.2f}</ram:RateApplicablePercent>
      </ram:ApplicableTradeTax>"""


def _date_xml(tag: str, day, prefix: str = "udt") -> str:
    return f'<ram:{tag}><{prefix}:DateTimeString format="102">{day.strftime("%Y%m%d")}</{prefix}:DateTimeString></ram:{tag}>'


def build_facturx_cii_xml(company: Company, req: FacturXCreateRequest, lines: List[InvoiceLine], breakdown: List[RateTotal]) -> str:
    # Tout texte saisi est échappé : « Durand & Fils » rendrait sinon le fichier illisible
    company_siren = company.siren or ""
    ours = _Party(
        company.name, company_siren, (company.tva_intracom or "").replace(" ", "") or _french_vat_id(company_siren),
        *_split_address(company.address, company.postal_code, company.city),
    )
    theirs = _Party(
        req.counterparty_name, req.counterparty_siren, _french_vat_id(req.counterparty_siren),
        req.counterparty_address, req.counterparty_postal_code, req.counterparty_city, req.counterparty_country,
    )
    seller, buyer = (ours, theirs) if req.direction == "SORTANTE" else (theirs, ours)
    reason = _exemption_reason(company, req, breakdown)
    amount_ht, amount_tva, amount_ttc = totals(breakdown)
    vat_point = "5" if req.tva_on_debits else _VAT_POINT.get(req.operation_category, "")
    if req.kind in ("ACOMPTE", "AVOIR_ACOMPTE") and not req.tva_on_debits:
        vat_point = _VAT_POINT["SERVICES"]  # depuis 2023, la TVA d'un acompte est due à son encaissement, même pour des biens
    process = _PROCESS.get(req.operation_category, "") if req.direction == "SORTANTE" else ""
    process_xml = (
        f"""
    <ram:BusinessProcessSpecifiedDocumentContextParameter>
      <ram:ID>{process}{4 if req.kind == "SOLDE" else 1}</ram:ID>
    </ram:BusinessProcessSpecifiedDocumentContextParameter>"""
        if process
        else ""
    )
    period_xml = (
        f"\n      <ram:BillingSpecifiedPeriod>{_date_xml('StartDateTime', req.period_start)}{_date_xml('EndDateTime', req.period_end)}</ram:BillingSpecifiedPeriod>"
        if req.period_start and req.period_end
        else ""
    )
    previous_xml = "".join(
        f"\n      <ram:InvoiceReferencedDocument>{_tag('IssuerAssignedID', p.number)}{_date_xml('FormattedIssueDateTime', p.issue_date, 'qdt')}</ram:InvoiceReferencedDocument>"
        for p in req.previous_invoices
    )
    notes_xml = "".join(
        f"\n    <ram:IncludedNote>{_tag('Content', text)}{_tag('SubjectCode', code)}</ram:IncludedNote>" for code, text in _notes(company, req)
    )
    delivery_xml = (
        "<ram:ApplicableHeaderTradeDelivery><ram:ActualDeliverySupplyChainEvent><ram:OccurrenceDateTime>"
        f'<udt:DateTimeString format="102">{(req.delivery_date or req.issue_date).strftime("%Y%m%d")}</udt:DateTimeString>'
        "</ram:OccurrenceDateTime></ram:ActualDeliverySupplyChainEvent></ram:ApplicableHeaderTradeDelivery>"
        if (req.direction == "SORTANTE" and not period_xml and req.kind in ("FACTURE", "SOLDE")) or req.delivery_date
        else "<ram:ApplicableHeaderTradeDelivery/>"
    )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
                          xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
                          xmlns:qdt="urn:un:unece:uncefact:data:standard:QualifiedDataType:100"
                          xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
  <rsm:ExchangedDocumentContext>{process_xml}
    <ram:GuidelineSpecifiedDocumentContextParameter>
      <ram:ID>{_GUIDELINE}</ram:ID>
    </ram:GuidelineSpecifiedDocumentContextParameter>
  </rsm:ExchangedDocumentContext>
  <rsm:ExchangedDocument>
    <ram:ID>{escape(req.invoice_number)}</ram:ID>
    <ram:TypeCode>{_TYPE_CODES[req.kind]}</ram:TypeCode>
    <ram:IssueDateTime>
      <udt:DateTimeString format="102">{req.issue_date.strftime('%Y%m%d')}</udt:DateTimeString>
    </ram:IssueDateTime>{notes_xml}
  </rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>{"".join(_line_xml(i, line) for i, line in enumerate(lines, start=1))}
    <ram:ApplicableHeaderTradeAgreement>
      {_party_xml("SellerTradeParty", seller)}
      {_party_xml("BuyerTradeParty", buyer)}
    </ram:ApplicableHeaderTradeAgreement>
    {delivery_xml}
    <ram:ApplicableHeaderTradeSettlement>
      <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>{"".join(_tax_xml(t, reason, vat_point) for t in breakdown)}{period_xml}
      <ram:SpecifiedTradePaymentTerms>
        <ram:DueDateDateTime>
          <udt:DateTimeString format="102">{req.due_date.strftime('%Y%m%d')}</udt:DateTimeString>
        </ram:DueDateDateTime>
      </ram:SpecifiedTradePaymentTerms>
      <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        <ram:LineTotalAmount>{amount_ht:.2f}</ram:LineTotalAmount>
        <ram:TaxBasisTotalAmount>{amount_ht:.2f}</ram:TaxBasisTotalAmount>
        <ram:TaxTotalAmount currencyID="EUR">{amount_tva:.2f}</ram:TaxTotalAmount>
        <ram:GrandTotalAmount>{amount_ttc:.2f}</ram:GrandTotalAmount>
        <ram:DuePayableAmount>{amount_ttc:.2f}</ram:DuePayableAmount>
      </ram:SpecifiedTradeSettlementHeaderMonetarySummation>{previous_xml}
    </ram:ApplicableHeaderTradeSettlement>
  </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""


def addressed_xml(xml: str, *, seller: str, buyer: tuple[str, str], buyer_siren: str = "", consumer: bool = False) -> str:
    """
    La même facture, prête pour une plateforme agréée : adresses électroniques du vendeur (BT-34) et du client (BT-49),
    SIREN du client s'il manquait à l'émission, et mention B2C pour un particulier. Aucune autre information ne change.
    """
    root = etree.fromstring(xml.encode("utf-8"))
    ram = root.nsmap["ram"]

    def add(parent, name: str, text: str = "", **attributes):
        child = etree.SubElement(parent, f"{{{ram}}}{name}", attributes)
        child.text = text or None
        return child

    for tag, (scheme, address) in (("SellerTradeParty", ("0225", seller)), ("BuyerTradeParty", buyer)):
        party = root.find(f".//{{{ram}}}{tag}")
        for old in party.findall(f"{{{ram}}}URIUniversalCommunication"):
            party.remove(old)
        holder = add(party, "URIUniversalCommunication")
        add(holder, "URIID", address, schemeID=scheme)
        party.find(f"{{{ram}}}PostalTradeAddress").addnext(holder)
        if tag == "BuyerTradeParty" and buyer_siren and party.find(f"{{{ram}}}SpecifiedLegalOrganization") is None:
            organization = add(party, "SpecifiedLegalOrganization")
            add(organization, "ID", buyer_siren, schemeID="0002")
            party.find(f"{{{ram}}}Name").addnext(organization)
            add(add(party, "SpecifiedTaxRegistration"), "ID", _french_vat_id(buyer_siren), schemeID="VA")
    document = next(el for el in root if etree.QName(el).localname == "ExchangedDocument")
    for note in document.findall(f"{{{ram}}}IncludedNote"):
        if note.findtext(f"{{{ram}}}SubjectCode") == "BAR":
            document.remove(note)
    if consumer:
        note = add(document, "IncludedNote")
        add(note, "Content", "B2C")
        add(note, "SubjectCode", "BAR")
    xml_check_xsd(etree.tostring(root), flavor="factur-x", level="en16931")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{etree.tostring(root, encoding="unicode")}'


def _split_address(address: str, postal_code: str, city: str) -> tuple[str, str, str]:
    """« 8 rue Mercière, 69002 Lyon » saisi sur une seule ligne : le code postal et la ville y sont déjà."""
    address, postal_code, city = (address or "").strip(), (postal_code or "").strip(), (city or "").strip()
    one_line = re.fullmatch(r"(.+?)[\s,]+(\d{5})\s+([^\d,]+)", address, re.DOTALL)
    return one_line.groups() if one_line and not postal_code and not city else (address, postal_code, city)


def _refuse_missing_mentions(company: Company, req: FacturXCreateRequest) -> None:
    """Mentions obligatoires d'une facture de vente (CGI ann. II art. 242 nonies A) : à compléter, jamais à supposer."""
    if not req.description:
        raise InvalidInvoice("indiquez la désignation précise du bien ou du service vendu.")
    if not all(_split_address(company.address, company.postal_code, company.city)):
        raise InvalidInvoice(f"complétez l'adresse de {company.name} dans la fiche du dossier : elle est obligatoire sur ses factures.")
    postal_code_missing = req.counterparty_country == "FR" and not req.counterparty_postal_code
    if not req.counterparty_address or not req.counterparty_city or postal_code_missing:
        raise InvalidInvoice(f"complétez l'adresse de {req.counterparty_name} (rue, code postal, ville) : elle est obligatoire sur une facture.")


def _checked_request(db: Session, company: Company, req: FacturXCreateRequest, lines: List[InvoiceLine]) -> FacturXCreateRequest:
    number, name = req.invoice_number.strip(), req.counterparty_name.strip()
    if not number or not name:
        raise InvalidInvoice("le numéro et le nom du tiers sont obligatoires.")
    if req.direction not in ("SORTANTE", "ENTRANTE") or req.profile != "EN16931":
        raise InvalidInvoice("sens ou profil inconnu.")
    if req.period_start and req.period_end and req.period_end < req.period_start:
        raise InvalidInvoice("la fin de la période précède son début.")
    if req.kind in _CREDIT_NOTES and (req.auto_book or len(req.previous_invoices) != 1):
        raise InvalidInvoice("un avoir s'établit depuis la facture qu'il annule.")
    if req.due_date < req.issue_date:
        raise InvalidInvoice("l'échéance précède la date de facture.")
    siren = check_siren(req.counterparty_siren[:9]) if req.counterparty_siren.strip() else ""
    _refuse_duplicate(db, company.id, req.direction, number, CiiParty(name=name, siren=siren))
    street, postal_code, city = _split_address(req.counterparty_address, req.counterparty_postal_code, req.counterparty_city)
    req = req.model_copy(update={
        "invoice_number": number, "counterparty_name": name, "counterparty_siren": siren,
        "description": req.description.strip() or (lines[0].description if req.lines else ""),
        "counterparty_address": street, "counterparty_postal_code": postal_code, "counterparty_city": city,
    })
    if req.direction == "SORTANTE":
        _refuse_missing_mentions(company, req)
    return req


def _book_invoice(db: Session, company_id: int, req: FacturXCreateRequest, lines: List[InvoiceLine], breakdown: List[RateTotal], ttc: float) -> JournalEntry:
    """Écriture validée : une ligne de vente ou d'achat par compte et par taux, une ligne de TVA par taux."""
    sale = req.direction == "SORTANTE"
    text = (req.description or f"Factur-X {req.profile} ({req.operation_category})")[:150]
    name = req.counterparty_name

    def line(account: str, amount: float, on_debit: bool, label: str, **extra) -> dict:
        on_debit = on_debit != (amount < 0)  # un acompte déduit se passe du côté opposé à la vente
        return {"account_num": account, "line_label": label[:250], "debit": abs(amount) if on_debit else 0.0, "credit": 0.0 if on_debit else abs(amount), **extra}

    default_account = (DEPOSIT_ACCOUNT if req.kind == "ACOMPTE" else SALE_ACCOUNT) if sale else "607000"
    groups: dict = {}
    for item in lines:
        groups.setdefault(((item.account_num if sale else "") or default_account, item.tva_rate), []).append(item)
    entry_lines = [
        line(account, total_ht(items), not sale, text if len(groups) == 1 else (items[0].description if len(items) == 1 else text), tva_rate=rate)
        for (account, rate), items in groups.items()
    ]
    entry_lines += [
        line("445710" if sale else "445660", t.tva, not sale, f"TVA {'collectée ' if sale else ''}{t.rate}% — {text}", tva_rate=t.rate) for t in breakdown
    ]
    prefix, role = ("C", "Client") if sale else ("F", "Fournisseur")
    party = line(
        "411000" if sale else "401000", ttc, sale, f"{role} {name} — {req.invoice_number}",
        comp_aux_num=f"{prefix}-{name[:6].upper().replace(' ', '')}", comp_aux_lib=name,
    )
    entry_lines = [party, *entry_lines] if sale else [*entry_lines, party]
    return create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=req.fiscal_year_id,
            journal_code="VE" if sale else "AC",
            ecriture_date=req.issue_date,
            piece_ref=req.invoice_number,
            piece_date=req.issue_date,
            label=f"{name} — {text}",
            validate_immediately=True,
            source="FACTURX",
            lines=[l for l in entry_lines if l["debit"] or l["credit"]],
        ),
        commit=False,
    )


def create_facturx_invoice(db: Session, company_id: int, req: FacturXCreateRequest, *, commit: bool = True) -> FacturXInvoice:
    """Avec `commit=False`, l'appelant enregistre lui-même la facture et ce qui en dépend, en une seule fois."""
    # Un double clic ne doit pas enregistrer la facture deux fois : verrou gardé jusqu'à l'enregistrement final
    take_write_lock(db, company_id)
    company = db.query(Company).filter(Company.id == company_id).first()
    lines = _invoice_lines(req)
    breakdown = vat_breakdown(lines)
    amount_ht, amount_tva, amount_ttc = totals(breakdown)
    if amount_ht < 0 or (amount_ht == 0 and req.kind != "SOLDE"):  # un acompte de 100 % laisse un solde nul
        raise InvalidInvoice("le montant hors taxes doit être positif. Pour annuler une facture, établissez un avoir.")
    req = _checked_request(db, company, req, lines)
    if not lines[0].description:  # achat saisi sans désignation
        lines = [replace(lines[0], description=f"Facture {req.invoice_number}")]
    xml_payload = build_facturx_cii_xml(company, req, lines, breakdown)
    try:
        xml_check_xsd(xml_payload.encode("utf-8"), flavor="factur-x", level="en16931")
    except Exception as exc:
        logger.error("Factur-X %s hors schéma EN 16931 : %s", req.invoice_number, exc)
        raise InvalidInvoice("le fichier produit ne respecte pas le schéma officiel. Rien n'a été enregistré.") from None

    linked_entry_id = _book_invoice(db, company_id, req, lines, breakdown, amount_ttc).id if req.auto_book else None
    sign = -1 if req.kind in _CREDIT_NOTES else 1  # dans la liste des factures, un avoir est négatif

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
        amount_ht=sign * amount_ht,
        tva_rate=display_rate(breakdown),
        amount_tva=sign * amount_tva,
        amount_ttc=sign * amount_ttc,
        profile=req.profile,
        lifecycle_status="EMISE" if req.direction == "SORTANTE" else "RECUE",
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
    db.commit() if commit else db.flush()
    db.refresh(inv)
    return inv


def _refuse_wrong_company(company: Company, direction: str, invoice: CiiInvoice) -> None:
    """Une facture adressée à un autre dossier, ou prise à l'envers, fausserait la comptabilité sans rien signaler."""
    ours, other = (invoice.buyer, invoice.seller) if direction == "ENTRANTE" else (invoice.seller, invoice.buyer)
    siren = company.siren or ""
    if siren and other.siren == siren and ours.siren != siren:
        kind = "une vente émise par" if direction == "ENTRANTE" else "un achat reçu par"
        raise InvalidInvoice(f"Cette facture est {kind} {company.name} : elle ne peut pas être importée dans ce sens.")
    if siren and ours.siren and ours.siren != siren:
        raise InvalidInvoice(
            f"Cette facture concerne {ours.name or 'une autre société'} (SIREN {ours.siren}), pas {company.name} (SIREN {siren})."
        )


def _refuse_duplicate(db: Session, company_id: int, direction: str, number: str, party: CiiParty) -> None:
    same_number = db.query(FacturXInvoice).filter(
        FacturXInvoice.company_id == company_id,
        FacturXInvoice.direction == direction,
        FacturXInvoice.invoice_number == number,
    )
    for known in same_number.all():
        # Une vente n'a qu'une suite de numéros ; deux fournisseurs peuvent porter le même
        both_sirens = party.siren and known.counterparty_siren
        same_party = known.counterparty_siren[:9] == party.siren if both_sirens else known.counterparty_name.casefold() == party.name.casefold()
        if direction == "SORTANTE" or same_party:
            raise InvalidInvoice(f"La facture {number} de {known.counterparty_name} est déjà enregistrée dans ce dossier.")


def _book_draft(
    db: Session, company_id: int, req: FacturXImportXMLRequest, invoice: CiiInvoice, party: CiiParty, taxes: List[CiiTax], ttc: float
) -> JournalEntry:
    """Écriture en brouillard, une ligne par taux de TVA. Un avoir s'écrit à l'envers."""
    purchase = req.direction == "ENTRANTE"
    known = (
        db.query(ThirdParty)
        .filter(ThirdParty.company_id == company_id, ThirdParty.siren == party.siren, ThirdParty.party_type == ("FOURNISSEUR" if purchase else "CLIENT"))
        .first()
        if party.siren
        else None
    )
    rule = (
        db.query(SupplierOcrRule).filter(SupplierOcrRule.company_id == company_id, SupplierOcrRule.siren == party.siren).first()
        if purchase and party.siren
        else None
    )
    base_account = (rule.default_account_num if rule else "607000") if purchase else "706000"
    tva_account = ("445620" if base_account.startswith("2") else "445660") if purchase else "445710"
    party_account = ("404000" if base_account.startswith("2") else "401000") if purchase else "411000"
    prefix = "FRN" if purchase else "CLI"
    aux = known.code_aux if known else f"{prefix}-{party.siren or party.name[:6].upper().replace(' ', '')}"

    kind = "Avoir" if invoice.is_credit_note else "Facture"
    label = f"{party.name} — {kind} {invoice.number}"[:250]
    base_on_debit = purchase != invoice.is_credit_note

    def line(account: str, amount: float, on_debit: bool, text: str, **extra) -> dict:
        return {"account_num": account, "line_label": text[:250], "debit": amount if on_debit else 0.0, "credit": 0.0 if on_debit else amount, **extra}

    lines = []
    for tax in taxes:
        rate = float(tax.rate) if tax.rate is not None else None
        if tax.basis:
            lines.append(line(base_account, float(tax.basis), base_on_debit, label, tva_rate=rate))
        if tax.amount:
            lines.append(line(tva_account, float(tax.amount), base_on_debit, f"TVA {f'{rate:g} % ' if rate is not None else ''}— {label}", tva_rate=rate))
    lines.append(line(party_account, ttc, not base_on_debit, label, comp_aux_num=aux[:30], comp_aux_lib=party.name[:150]))
    return create_journal_entry(
        db,
        company_id,
        JournalEntryCreate(
            fiscal_year_id=req.fiscal_year_id,
            journal_code="AC" if purchase else "VE",
            ecriture_date=invoice.issue_date,
            piece_ref=invoice.number[:80],
            piece_date=invoice.issue_date,
            label=label,
            validate_immediately=False,
            source="FACTURX",
            lines=lines,
        ),
        commit=False,
    )


def import_warnings(invoice: CiiInvoice) -> List[str]:
    """Ce que le comptable doit vérifier avant de valider l'écriture proposée."""
    warnings = []
    if any(t.category in ("AE", "K", "G") for t in invoice.taxes):
        warnings.append("Autoliquidation, livraison intracommunautaire ou export : complétez la TVA à la main si elle est due.")
    if invoice.due_date is None:
        warnings.append("Le fichier n'indique pas d'échéance : la date de facture a été retenue.")
    if not invoice.taxes:
        warnings.append("Le fichier ne détaille pas la TVA par taux.")
    return warnings


def import_facturx_xml(db: Session, company_id: int, req: FacturXImportXMLRequest) -> FacturXInvoice:
    """
    Enregistre une facture reçue telle qu'elle est écrite, avec une écriture en brouillard. Lève InvalidInvoice si une
    information manque ou ne concorde pas : rien n'est alors enregistré.
    """
    if req.direction not in ("ENTRANTE", "SORTANTE"):
        raise InvalidInvoice("Le sens doit être ENTRANTE ou SORTANTE.")
    invoice = parse_cii(req.xml_content)
    ht, tva, ttc, taxes = require_bookable(invoice)
    party = invoice.seller if req.direction == "ENTRANTE" else invoice.buyer
    if not party.name:
        raise InvalidInvoice("Il manque dans le fichier : le nom du client. Rien n'a été enregistré.")

    take_write_lock(db, company_id)  # un double clic ne doit pas enregistrer la facture deux fois
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == req.fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")
    _refuse_wrong_company(company, req.direction, invoice)
    _refuse_duplicate(db, company_id, req.direction, invoice.number, party)

    entry: Optional[JournalEntry] = None
    if req.auto_book:
        entry = _book_draft(db, company_id, req, invoice, party, taxes, float(ttc))

    # Un avoir garde le signe négatif dans la liste des factures : les totaux restent justes
    sign = -1 if invoice.is_credit_note else 1
    rates = {t.rate for t in taxes}
    single_rate = next(iter(rates)) if len(rates) == 1 else None
    inv = FacturXInvoice(
        company_id=company_id,
        fiscal_year_id=fy.id,
        direction=req.direction,
        invoice_number=invoice.number[:60],
        issue_date=invoice.issue_date,
        due_date=invoice.due_date or invoice.issue_date,
        counterparty_name=party.name[:200],
        counterparty_siren=party.siren,
        operation_category="SERVICES",
        amount_ht=sign * float(ht),
        # Plusieurs taux : le taux moyen, le détail étant sur les lignes de l'écriture et dans le XML
        tva_rate=float(single_rate) if single_rate is not None else (round(float(tva / ht * 100), 2) if ht else 0.0),
        amount_tva=sign * float(tva),
        amount_ttc=sign * float(ttc),
        profile="EN16931",
        lifecycle_status="RECUE" if req.direction == "ENTRANTE" else "EMISE",
        xml_payload=req.xml_content.strip(),  # l'original du fournisseur, jamais une copie recomposée
        linked_entry_id=entry.id if entry else None,
    )
    db.add(inv)
    append_audit_block(
        db,
        company_id=company_id,
        event_type="FACTURX_IMPORT",
        reference=inv.invoice_number,
        payload={"direction": req.direction, "counterparty": party.name, "type": invoice.type_code, "ttc": inv.amount_ttc},
    )
    db.commit()
    db.refresh(inv)
    return inv
