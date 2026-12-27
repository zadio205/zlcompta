"""
Fichier de virements SEPA (ISO 20022, « customer credit transfer initiation »).

pain.001.001.09 est la version des règles 2025 de l'EPC (EPC132-08) et celle que recommandent les banques françaises.
pain.001.001.03 reste proposée pour celles qui ne lisent pas encore la nouvelle.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import List, Optional

from lxml import etree

FORMATS = ("pain.001.001.09", "pain.001.001.03")
MAX_CENTS = 99_999_999_999  # 999 999 999,99 € par virement

# Pays de la zone SEPA (codes utilisés dans les IBAN) et longueur de leur IBAN
IBAN_LENGTHS = {
    "AD": 24, "AL": 28, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "EE": 20, "ES": 24,
    "FI": 18, "FR": 27, "GB": 22, "GI": 23, "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21, "LT": 20,
    "LU": 20, "LV": 21, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MT": 31, "NL": 18, "NO": 15, "PL": 28, "PT": 25, "RO": 24,
    "RS": 22, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "VA": 22,
}
_BIC = re.compile(r"[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?")
_COUNTRIES = {
    "france": "FR", "allemagne": "DE", "belgique": "BE", "espagne": "ES", "italie": "IT", "luxembourg": "LU", "monaco": "MC",
    "pays-bas": "NL", "portugal": "PT", "irlande": "IE", "suisse": "CH", "autriche": "AT", "royaume-uni": "GB",
}


def compact(value: Optional[str]) -> str:
    return re.sub(r"[\s\u200b\u202f]+", "", value or "").upper()


def iban_error(iban: str) -> str:
    """Motif de refus d'un IBAN déjà compacté, ou vide s'il est utilisable pour un virement SEPA."""
    if not iban:
        return "IBAN manquant"
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return "IBAN mal écrit"
    if iban[:2] not in IBAN_LENGTHS:
        return "IBAN hors de la zone SEPA"
    if len(iban) != IBAN_LENGTHS[iban[:2]]:
        return f"IBAN de {len(iban)} caractères au lieu de {IBAN_LENGTHS[iban[:2]]}"
    if int("".join(str(int(ch, 36)) for ch in iban[4:] + iban[:4])) % 97 != 1:
        return "IBAN faux : sa clé de contrôle ne correspond pas"
    return ""


def bic_error(bic: str) -> str:
    return "" if not bic or _BIC.fullmatch(bic) else "BIC mal écrit"


def sepa_text(value: str, limit: int) -> str:
    """Texte réduit aux caractères acceptés par toutes les banques SEPA."""
    text = (value or "").replace("œ", "oe").replace("Œ", "OE").replace("æ", "ae").replace("Æ", "AE").replace("ß", "ss")
    text = text.replace("’", "'").replace("&", "+").replace("_", "-").replace("–", "-").replace("—", "-").replace("°", "o")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = re.sub(r"[^A-Za-z0-9/\-?:().,'+ ]", " ", text)
    return re.sub(r" +", " ", text).strip()[:limit].strip()


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return date(year, f // 31, f % 31 + 1)


def is_bank_day(day: date) -> bool:
    """Jour ouvré des paiements en euros (calendrier TARGET)."""
    easter = _easter(day.year)
    return day.weekday() < 5 and (day.month, day.day) not in ((1, 1), (5, 1), (12, 25), (12, 26)) and day not in (
        easter - timedelta(days=2), easter + timedelta(days=1))


def next_bank_day(day: date) -> date:
    while not is_bank_day(day):
        day += timedelta(days=1)
    return day


@dataclass
class Address:
    street: str = ""
    postal_code: str = ""
    city: str = ""
    country: str = ""


@dataclass
class Transfer:
    end_to_end_id: str
    name: str
    iban: str
    bic: str
    amount_cents: int
    remittance: str
    address: Optional[Address] = None


def country_code(name: str) -> str:
    value = (name or "").strip()
    return value.upper() if value.upper() in IBAN_LENGTHS else _COUNTRIES.get(value.lower(), "")


def _amount(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def build_credit_transfer(
    file_format: str, message_id: str, created_at: datetime, execution_date: date,
    debtor_name: str, debtor_iban: str, debtor_bic: str, debtor_address: Optional[Address], transfers: List[Transfer],
) -> str:
    """Un lot, un compte à débiter, une date. Chaque virement est débité séparément, pour se rapprocher facture par facture."""
    recent = file_format == "pain.001.001.09"
    root = etree.Element("Document", nsmap={None: f"urn:iso:std:iso:20022:tech:xsd:{file_format}"})

    def add(parent, path: str, text: Optional[str] = None):
        for tag in path.split("/"):
            parent = etree.SubElement(parent, tag)
        parent.text = text
        return parent

    def bank(parent, tag: str, bic: str) -> None:
        institution = add(parent, f"{tag}/FinInstnId")
        add(institution, ("BICFI" if recent else "BIC") if bic else "Othr/Id", bic or "NOTPROVIDED")

    def party(parent, tag: str, name: str, address: Optional[Address]) -> None:
        """L'adresse est facultative ; depuis novembre 2026, elle doit au moins porter la ville et le pays, chacun dans sa balise."""
        node = add(parent, tag)
        add(node, "Nm", name)
        if not (recent and address and address.country and sepa_text(address.city, 35)):
            return
        block = add(node, "PstlAdr")
        for name_, value in (("StrtNm", sepa_text(address.street, 70)), ("PstCd", sepa_text(address.postal_code, 16)),
                             ("TwnNm", sepa_text(address.city, 35)), ("Ctry", address.country)):
            if value:
                add(block, name_, value)

    count, total = str(len(transfers)), _amount(sum(t.amount_cents for t in transfers))
    main = add(root, "CstmrCdtTrfInitn")
    header = add(main, "GrpHdr")
    add(header, "MsgId", message_id)
    add(header, "CreDtTm", created_at.strftime("%Y-%m-%dT%H:%M:%S"))
    add(header, "NbOfTxs", count)
    add(header, "CtrlSum", total)
    add(header, "InitgPty/Nm", debtor_name)

    lot = add(main, "PmtInf")
    add(lot, "PmtInfId", message_id)
    add(lot, "PmtMtd", "TRF")
    add(lot, "BtchBookg", "false")
    add(lot, "NbOfTxs", count)
    add(lot, "CtrlSum", total)
    add(lot, "PmtTpInf/SvcLvl/Cd", "SEPA")
    add(lot, "ReqdExctnDt/Dt" if recent else "ReqdExctnDt", execution_date.isoformat())
    party(lot, "Dbtr", debtor_name, debtor_address)
    add(lot, "DbtrAcct/Id/IBAN", debtor_iban)
    bank(lot, "DbtrAgt", debtor_bic)
    add(lot, "ChrgBr", "SLEV")
    for t in transfers:
        node = add(lot, "CdtTrfTxInf")
        add(node, "PmtId/EndToEndId", t.end_to_end_id)
        add(node, "Amt/InstdAmt", _amount(t.amount_cents)).set("Ccy", "EUR")
        if t.bic:
            bank(node, "CdtrAgt", t.bic)
        party(node, "Cdtr", t.name, t.address)
        add(node, "CdtrAcct/Id/IBAN", t.iban)
        add(node, "RmtInf/Ustrd", t.remittance)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True).decode("utf-8")
