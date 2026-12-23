"""
Moteur Factur-X (EN 16931 / Cross Industry Invoice UN/CEFACT XML) & Réforme 2026 :
- Génération XML CII conforme EN 16931
- Import XML Factur-X entrant : écriture en brouillard, à vérifier avant validation (lecture dans cii.py)
- Suivi du cycle de vie, saisi à la main : aucune plateforme agréée n'est raccordée, rien n'est transmis d'ici
"""
import logging
import re
from dataclasses import dataclass
from typing import List, Optional
from xml.sax.saxutils import escape
from facturx import xml_check_xsd
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ..database import take_write_lock
from ..models import Company, FacturXInvoice, FiscalYear, JournalEntry, SupplierOcrRule, ThirdParty
from ..schemas import FacturXCreateRequest, FacturXImportXMLRequest, GuidedInvoiceCreate, JournalEntryCreate
from .accounting import create_guided_invoice_entry, create_journal_entry, vat_amount
from .cii import CiiInvoice, CiiParty, CiiTax, InvalidInvoice, parse_cii, require_bookable
from .company_rules import check_siren
from .paf import append_audit_block

logger = logging.getLogger("zlcompta.facturx")


_GUIDELINE = "urn:cen.eu:en16931:2017"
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


def _exemption_reason(company: Company, req: FacturXCreateRequest) -> str:
    if req.tva_rate:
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


def _unit_price(req: FacturXCreateRequest) -> float:
    price = round(req.amount_ht / req.quantity, 4)
    if round(price * req.quantity, 2) != req.amount_ht:
        raise InvalidInvoice("le montant hors taxes ne correspond pas à la quantité multipliée par un prix unitaire. Vérifiez la quantité.")
    return price


def build_facturx_cii_xml(company: Company, req: FacturXCreateRequest, amount_tva: float, amount_ttc: float) -> str:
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
    reason = _exemption_reason(company, req)
    vat_category = "S" if req.tva_rate else "E"
    reason_xml = f"\n        <ram:ExemptionReason>{escape(reason)}</ram:ExemptionReason>" if reason else ""
    vat_point = "5" if req.tva_on_debits else _VAT_POINT.get(req.operation_category, "")
    vat_point_xml = f"\n        <ram:DueDateTypeCode>{vat_point}</ram:DueDateTypeCode>" if vat_point and req.tva_rate else ""
    notes_xml = "".join(
        f"\n    <ram:IncludedNote>{_tag('Content', text)}{_tag('SubjectCode', code)}</ram:IncludedNote>" for code, text in _notes(company, req)
    )
    delivery_xml = (
        "<ram:ApplicableHeaderTradeDelivery><ram:ActualDeliverySupplyChainEvent><ram:OccurrenceDateTime>"
        f'<udt:DateTimeString format="102">{(req.delivery_date or req.issue_date).strftime("%Y%m%d")}</udt:DateTimeString>'
        "</ram:OccurrenceDateTime></ram:ActualDeliverySupplyChainEvent></ram:ApplicableHeaderTradeDelivery>"
        if req.direction == "SORTANTE" or req.delivery_date
        else "<ram:ApplicableHeaderTradeDelivery/>"
    )
    designation = req.description or f"Facture {req.invoice_number}"

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
                          xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
                          xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
  <rsm:ExchangedDocumentContext>
    <ram:GuidelineSpecifiedDocumentContextParameter>
      <ram:ID>{_GUIDELINE}</ram:ID>
    </ram:GuidelineSpecifiedDocumentContextParameter>
  </rsm:ExchangedDocumentContext>
  <rsm:ExchangedDocument>
    <ram:ID>{escape(req.invoice_number)}</ram:ID>
    <ram:TypeCode>380</ram:TypeCode>
    <ram:IssueDateTime>
      <udt:DateTimeString format="102">{req.issue_date.strftime('%Y%m%d')}</udt:DateTimeString>
    </ram:IssueDateTime>{notes_xml}
  </rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>
    <ram:IncludedSupplyChainTradeLineItem>
      <ram:AssociatedDocumentLineDocument>
        <ram:LineID>1</ram:LineID>
      </ram:AssociatedDocumentLineDocument>
      <ram:SpecifiedTradeProduct>
        <ram:Name>{escape(designation)}</ram:Name>
      </ram:SpecifiedTradeProduct>
      <ram:SpecifiedLineTradeAgreement>
        <ram:NetPriceProductTradePrice>
          <ram:ChargeAmount>{_unit_price(req):.4f}</ram:ChargeAmount>
        </ram:NetPriceProductTradePrice>
      </ram:SpecifiedLineTradeAgreement>
      <ram:SpecifiedLineTradeDelivery>
        <ram:BilledQuantity unitCode="C62">{req.quantity:.4f}</ram:BilledQuantity>
      </ram:SpecifiedLineTradeDelivery>
      <ram:SpecifiedLineTradeSettlement>
        <ram:ApplicableTradeTax>
          <ram:TypeCode>VAT</ram:TypeCode>
          <ram:CategoryCode>{vat_category}</ram:CategoryCode>
          <ram:RateApplicablePercent>{req.tva_rate:.2f}</ram:RateApplicablePercent>
        </ram:ApplicableTradeTax>
        <ram:SpecifiedTradeSettlementLineMonetarySummation>
          <ram:LineTotalAmount>{req.amount_ht:.2f}</ram:LineTotalAmount>
        </ram:SpecifiedTradeSettlementLineMonetarySummation>
      </ram:SpecifiedLineTradeSettlement>
    </ram:IncludedSupplyChainTradeLineItem>
    <ram:ApplicableHeaderTradeAgreement>
      {_party_xml("SellerTradeParty", seller)}
      {_party_xml("BuyerTradeParty", buyer)}
    </ram:ApplicableHeaderTradeAgreement>
    {delivery_xml}
    <ram:ApplicableHeaderTradeSettlement>
      <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
      <ram:ApplicableTradeTax>
        <ram:CalculatedAmount>{amount_tva:.2f}</ram:CalculatedAmount>
        <ram:TypeCode>VAT</ram:TypeCode>{reason_xml}
        <ram:BasisAmount>{req.amount_ht:.2f}</ram:BasisAmount>
        <ram:CategoryCode>{vat_category}</ram:CategoryCode>{vat_point_xml}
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


def _checked_request(db: Session, company: Company, req: FacturXCreateRequest) -> FacturXCreateRequest:
    number, name = req.invoice_number.strip(), req.counterparty_name.strip()
    if not number or not name:
        raise InvalidInvoice("le numéro et le nom du tiers sont obligatoires.")
    if req.direction not in ("SORTANTE", "ENTRANTE") or req.profile != "EN16931":
        raise InvalidInvoice("sens ou profil inconnu.")
    if req.amount_ht <= 0:
        raise InvalidInvoice("le montant hors taxes doit être positif. Pour annuler une facture, établissez un avoir.")
    if not 0 <= req.tva_rate < 100:
        raise InvalidInvoice("taux de TVA invalide.")
    if req.due_date < req.issue_date:
        raise InvalidInvoice("l'échéance précède la date de facture.")
    siren = check_siren(req.counterparty_siren[:9]) if req.counterparty_siren.strip() else ""
    _refuse_duplicate(db, company.id, req.direction, number, CiiParty(name=name, siren=siren))
    street, postal_code, city = _split_address(req.counterparty_address, req.counterparty_postal_code, req.counterparty_city)
    req = req.model_copy(update={
        "invoice_number": number, "counterparty_name": name, "counterparty_siren": siren, "amount_ht": round(req.amount_ht, 2),
        "quantity": round(req.quantity, 4), "description": req.description.strip(),
        "counterparty_address": street, "counterparty_postal_code": postal_code, "counterparty_city": city,
    })
    if req.quantity <= 0:
        raise InvalidInvoice("la quantité doit être positive.")
    if req.direction == "SORTANTE":
        _refuse_missing_mentions(company, req)
    return req


def create_facturx_invoice(db: Session, company_id: int, req: FacturXCreateRequest, *, commit: bool = True) -> FacturXInvoice:
    """Avec `commit=False`, l'appelant enregistre lui-même la facture et ce qui en dépend, en une seule fois."""
    # Un double clic ne doit pas enregistrer la facture deux fois : verrou gardé jusqu'à l'enregistrement final
    take_write_lock(db, company_id)
    company = db.query(Company).filter(Company.id == company_id).first()
    req = _checked_request(db, company, req)
    amount_tva = vat_amount(req.amount_ht, req.tva_rate)
    amount_ttc = round(req.amount_ht + amount_tva, 2)
    xml_payload = build_facturx_cii_xml(company, req, amount_tva, amount_ttc)
    try:
        xml_check_xsd(xml_payload.encode("utf-8"), flavor="factur-x", level="en16931")
    except Exception as exc:
        logger.error("Factur-X %s hors schéma EN 16931 : %s", req.invoice_number, exc)
        raise InvalidInvoice("le fichier produit ne respecte pas le schéma officiel. Rien n'a été enregistré.") from None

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
                description=(req.description or f"Factur-X {req.profile} ({req.operation_category})")[:150],
                base_account="706000" if req.direction == "SORTANTE" else "607000",
                amount_ht=req.amount_ht,
                tva_rate=req.tva_rate,
                validate_immediately=True,
            ),
            commit=False,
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
