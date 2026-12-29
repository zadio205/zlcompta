"""
Lecture d'une facture Factur-X / ZUGFeRD (XML CII, EN 16931), balise par balise à sa place exacte.

Rien n'est deviné : une information absente vaut None (ou ""), et c'est à l'appelant de refuser ou de demander.
"""
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import List, Optional, Tuple, Union

CENT = Decimal("0.01")

# Codes UNTDID 1001 admis par la norme : l'avoir s'écrit à l'envers de la facture, l'acompte n'est pas une charge
CREDIT_NOTE_CODES = {"261", "262", "381", "396", "502", "503"}
PREPAYMENT_CODES = {"386", "500"}
INVOICE_CODES = {"326", "380", "384", "389", "393", "471", "472", "473", "501"}


class InvalidInvoice(ValueError):
    """Facture illisible, incomplète ou incohérente : le message est destiné à l'utilisateur."""


@dataclass
class CiiParty:
    name: str = ""
    siren: str = ""


@dataclass
class CiiTax:
    basis: Optional[Decimal] = None
    amount: Optional[Decimal] = None
    rate: Optional[Decimal] = None
    category: str = ""


@dataclass
class CiiInvoice:
    number: str = ""
    type_code: str = ""
    issue_date: Optional[date] = None
    due_date: Optional[date] = None
    currency: str = ""
    seller: CiiParty = field(default_factory=CiiParty)
    buyer: CiiParty = field(default_factory=CiiParty)
    taxes: List[CiiTax] = field(default_factory=list)
    amount_ht: Optional[Decimal] = None
    amount_tva: Optional[Decimal] = None
    amount_ttc: Optional[Decimal] = None

    @property
    def is_credit_note(self) -> bool:
        return self.type_code in CREDIT_NOTE_CODES

    @property
    def is_prepayment(self) -> bool:
        return self.type_code in PREPAYMENT_CODES


def _local(el: ET.Element) -> str:
    return el.tag.split("}")[-1]


def _children(el: Optional[ET.Element], *path: str) -> List[ET.Element]:
    """Descendants atteints par ce chemin exact, sans tenir compte des préfixes d'espace de noms."""
    level = [el] if el is not None else []
    for name in path:
        level = [c for parent in level for c in parent if _local(c) == name]
    return level


def _text(el: Optional[ET.Element], *path: str) -> str:
    return next((c.text.strip() for c in _children(el, *path) if c.text and c.text.strip()), "")


def _amount(raw: str, label: str) -> Optional[Decimal]:
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise InvalidInvoice(f"{label} illisible : « {raw[:40]} ».") from None
    if not value.is_finite() or abs(value) >= Decimal("1e12"):
        raise InvalidInvoice(f"{label} illisible : « {raw[:40]} ».")
    return value


def _money(raw: str, label: str) -> Optional[Decimal]:
    value = _amount(raw, label)
    return None if value is None else value.quantize(CENT, rounding=ROUND_HALF_UP)


def _date(raw: str, label: str) -> Optional[date]:
    if not raw:
        return None
    if re.fullmatch(r"\d{8}", raw):
        raw = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        raise InvalidInvoice(f"{label} illisible : « {raw[:40]} ».") from None


def _party(el: Optional[ET.Element]) -> CiiParty:
    siren = ""
    for path in (("SpecifiedLegalOrganization", "ID"), ("GlobalID",), ("ID",)):
        digits = re.sub(r"\s", "", _text(el, *path))
        if re.fullmatch(r"\d{9}|\d{14}", digits):
            siren = digits[:9]
            break
    if not siren:  # à défaut, le numéro de TVA français contient le SIREN
        for tax_id in _children(el, "SpecifiedTaxRegistration", "ID"):
            vat = re.fullmatch(r"FR[0-9A-Z]{2}(\d{9})", re.sub(r"\s", "", tax_id.text or "").upper())
            if vat:
                siren = vat.group(1)
                break
    return CiiParty(name=_text(el, "Name"), siren=siren)


def _root(content: Union[str, bytes]) -> ET.Element:
    raw = content.strip()
    if (b"<!DOCTYPE" in raw.upper()) if isinstance(raw, bytes) else ("<!DOCTYPE" in raw.upper()):
        raise InvalidInvoice("Le fichier contient une déclaration DOCTYPE, interdite dans une facture électronique.")
    if isinstance(raw, str):
        # Un texte collé est déjà décodé : l'encodage annoncé dans l'en-tête ne s'applique plus
        raw = re.sub(r"^\ufeff?\s*<\?xml[^>]*\?>", "", raw).strip()
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise InvalidInvoice(f"Le fichier XML est mal formé ({exc}).") from None
    if _local(root) != "CrossIndustryInvoice":
        raise InvalidInvoice("Ce fichier n'est pas une facture Factur-X (CrossIndustryInvoice attendu).")
    return root


def parse_cii(content: Union[str, bytes]) -> CiiInvoice:
    root = _root(content)
    doc = next(iter(_children(root, "ExchangedDocument")), None)
    trade = next(iter(_children(root, "SupplyChainTradeTransaction")), None)
    agreement = next(iter(_children(trade, "ApplicableHeaderTradeAgreement")), None)
    settlement = next(iter(_children(trade, "ApplicableHeaderTradeSettlement")), None)
    totals = next(iter(_children(settlement, "SpecifiedTradeSettlementHeaderMonetarySummation")), None)
    currency = _text(settlement, "InvoiceCurrencyCode").upper()

    # Le total de TVA peut être répété dans la devise de comptabilisation : on garde celui de la facture
    tax_totals = _children(totals, "TaxTotalAmount")
    same_currency = [t for t in tax_totals if not currency or t.get("currencyID", currency).upper() == currency]
    tax_total = next((t.text.strip() for t in same_currency if t.text and t.text.strip()), "")

    due = [_text(t, "DueDateDateTime", "DateTimeString") for t in _children(settlement, "SpecifiedTradePaymentTerms")]
    return CiiInvoice(
        number=_text(doc, "ID"),
        type_code=_text(doc, "TypeCode"),
        issue_date=_date(_text(doc, "IssueDateTime", "DateTimeString"), "Date de facture"),
        due_date=_date(next((d for d in due if d), ""), "Date d'échéance"),
        currency=currency,
        seller=_party(next(iter(_children(agreement, "SellerTradeParty")), None)),
        buyer=_party(next(iter(_children(agreement, "BuyerTradeParty")), None)),
        taxes=[
            CiiTax(
                basis=_money(_text(t, "BasisAmount"), "Base de TVA"),
                amount=_money(_text(t, "CalculatedAmount"), "Montant de TVA"),
                rate=_amount(_text(t, "RateApplicablePercent"), "Taux de TVA"),
                category=_text(t, "CategoryCode").upper(),
            )
            for t in _children(settlement, "ApplicableTradeTax")
        ],
        amount_ht=_money(_text(totals, "TaxBasisTotalAmount"), "Total HT"),
        amount_tva=_money(tax_total, "Total de TVA"),
        amount_ttc=_money(_text(totals, "GrandTotalAmount"), "Total TTC"),
    )


@dataclass
class CiiSheet:
    """Ce qui s'imprime sur la facture, en plus des montants : textes repris tels qu'ils sont écrits dans le fichier."""
    seller: List[str]
    buyer: List[str]
    lines: List[Tuple[str, str, str, str, str]]  # désignation, quantité, prix unitaire, taux, total
    notes: List[str]
    exemptions: List[str]
    delivery_date: Optional[date]
    period: Tuple[Optional[date], Optional[date]]


def _printed_party(el: Optional[ET.Element]) -> List[str]:
    address = next(iter(_children(el, "PostalTradeAddress")), None)
    town = " ".join(filter(None, (_text(address, "PostcodeCode"), _text(address, "CityName"))))
    country = _text(address, "CountryID")
    siren = _party(el).siren
    vat = next((t.text.strip() for t in _children(el, "SpecifiedTaxRegistration", "ID") if t.text and t.get("schemeID", "VA") == "VA"), "")
    rows = [_text(address, "LineOne"), _text(address, "LineTwo"), _text(address, "LineThree"), town, country if country != "FR" else ""]
    return [r for r in (*rows, f"SIREN : {siren}" if siren else "", f"TVA : {vat}" if vat else "") if r]


def read_sheet(content: Union[str, bytes]) -> CiiSheet:
    root = _root(content)
    doc = next(iter(_children(root, "ExchangedDocument")), None)
    trade = next(iter(_children(root, "SupplyChainTradeTransaction")), None)
    parties = [next(iter(_children(trade, "ApplicableHeaderTradeAgreement", tag)), None) for tag in ("SellerTradeParty", "BuyerTradeParty")]
    settlement = ("ApplicableHeaderTradeSettlement", "ApplicableTradeTax", "ExemptionReason")
    delivered = _text(trade, "ApplicableHeaderTradeDelivery", "ActualDeliverySupplyChainEvent", "OccurrenceDateTime", "DateTimeString")
    return CiiSheet(
        seller=_printed_party(parties[0]),
        buyer=_printed_party(parties[1]),
        lines=[
            (
                _text(line, "SpecifiedTradeProduct", "Name"),
                _text(line, "SpecifiedLineTradeDelivery", "BilledQuantity"),
                _text(line, "SpecifiedLineTradeAgreement", "NetPriceProductTradePrice", "ChargeAmount"),
                _text(line, "SpecifiedLineTradeSettlement", "ApplicableTradeTax", "RateApplicablePercent"),
                _text(line, "SpecifiedLineTradeSettlement", "SpecifiedTradeSettlementLineMonetarySummation", "LineTotalAmount"),
            )
            for line in _children(trade, "IncludedSupplyChainTradeLineItem")
        ],
        # « BAR » s'adresse à la plateforme, pas au lecteur
        notes=[_text(n, "Content") for n in _children(doc, "IncludedNote") if _text(n, "Content") and _text(n, "SubjectCode") != "BAR"],
        exemptions=list(dict.fromkeys(e.text.strip() for e in _children(trade, *settlement) if e.text and e.text.strip())),
        delivery_date=_date(delivered, "Date de livraison"),
        period=tuple(
            _date(_text(trade, "ApplicableHeaderTradeSettlement", "BillingSpecifiedPeriod", tag, "DateTimeString"), "Période facturée")
            for tag in ("StartDateTime", "EndDateTime")
        ),
    )


def require_bookable(inv: CiiInvoice) -> Tuple[Decimal, Decimal, Decimal, List[CiiTax]]:
    """
    Vérifie qu'une facture peut être enregistrée telle quelle. Renvoie HT, TVA, TTC et la ventilation par taux.
    Au moindre doute, elle est refusée avec la raison : on ne complète jamais un montant ni une identité.
    """
    missing = [
        label
        for label, value in (
            ("le numéro de facture", inv.number),
            ("le type de document", inv.type_code),
            ("la date de facture", inv.issue_date),
            ("la devise", inv.currency),
            ("le nom du vendeur", inv.seller.name),
            ("le total HT", inv.amount_ht),
            ("le total TTC", inv.amount_ttc),
        )
        if value in ("", None)
    ]
    if missing:
        raise InvalidInvoice(f"Il manque dans le fichier : {', '.join(missing)}. Rien n'a été enregistré.")
    if inv.type_code in PREPAYMENT_CODES:
        raise InvalidInvoice("C'est une facture d'acompte : saisissez-la à la main au compte 4091 (ou 4191 pour une vente).")
    if inv.type_code not in CREDIT_NOTE_CODES | INVOICE_CODES:
        raise InvalidInvoice(f"Type de document {inv.type_code[:10]} non pris en charge.")
    if inv.currency != "EUR":
        raise InvalidInvoice(f"Facture en {inv.currency[:5]} : seules les factures en euros peuvent être importées.")

    ht, ttc = inv.amount_ht, inv.amount_ttc
    tva = inv.amount_tva
    if tva is None:  # facultatif dans la norme quand il est nul ; sinon la ventilation doit le donner
        tva = sum((t.amount or Decimal(0) for t in inv.taxes), Decimal(0))
    if ht < 0 or tva < 0 or ttc < 0:
        raise InvalidInvoice("Montants négatifs : le sens de la pièce est ambigu, saisissez-la à la main.")
    if ttc == 0:
        raise InvalidInvoice("Le total TTC est nul : il n'y a rien à comptabiliser.")
    if ht + tva != ttc:
        raise InvalidInvoice(f"Totaux incohérents : HT {ht} + TVA {tva} ≠ TTC {ttc}.")

    taxes = inv.taxes
    if taxes:
        if any(t.basis is None or t.amount is None for t in taxes):
            raise InvalidInvoice("La ventilation de la TVA est incomplète.")
        if any(t.basis < 0 or t.amount < 0 for t in taxes):
            raise InvalidInvoice("Ventilation de TVA négative : saisissez cette pièce à la main.")
        if sum(t.basis for t in taxes) != ht or sum(t.amount for t in taxes) != tva:
            raise InvalidInvoice("La ventilation de la TVA ne correspond pas aux totaux de la facture.")
    else:  # profil MINIMUM : seuls les totaux existent
        taxes = [CiiTax(basis=ht, amount=tva)]
    return ht, tva, ttc, taxes
