"""
Fichiers à déposer sur le service « Tiers déclarants » de la DGFiP, d'après ses cahiers des charges de la campagne 2027 :
« Salaires et honoraires, revenus 2026 » (articles de 672 caractères) et « TD-RCM, revenus 2026 » (800 caractères).
"""
import gzip
import io
from datetime import datetime
from typing import Dict, List, Sequence, Tuple

from .identity import UNKNOWN_COUNTRY, birth_date, plain

# Ordre des montants dans les articles 210, 300 et 310
FEE_ZONES = ("H", "C", "CO", "R", "JP", "DA", "DI", "AR", "I", "V", "RAS")
# Nature des avantages (V), modalité des remboursements (I), taux réduit ou dispense de retenue (T), aux positions 408 à 417
FEE_FLAGS = ("VN", "VL", "VV", "VA", "VT", "IF", "IR", "IP", "TR", "TD")
# Zones de l'imprimé 2561 → position dans l'article R2
INCOME_POSITIONS = {"AD": 72, "AZ": 102, "AY": 142, "BS": 222, "DQ": 232, "AR": 252}
LEGAL_CATEGORIES = {
    "SAS": 5710, "SASU": 5720, "SARL": 5499, "EURL": 5498, "SA": 5599, "SNC": 5202, "SCI": 6540, "SELARL": 5485, "SELAS": 5785, "EI": 1000,
}


class Record:
    """Article à longueur fixe. Une position déjà écrite, ou un texte trop long, est une erreur de programme."""

    def __init__(self, length: int):
        self.chars: List[str] = [" "] * length
        self.used = [False] * length

    def _put(self, start: int, text: str) -> None:
        span = range(start - 1, start - 1 + len(text))
        if span.stop > len(self.chars) or any(self.used[i] for i in span):
            raise ValueError(f"Position {start} déjà écrite ou hors de l'article")
        for i, char in zip(span, text):
            self.chars[i], self.used[i] = char, True

    def text(self, start: int, length: int, value) -> "Record":
        self._put(start, plain(value)[:length].ljust(length))
        return self

    def number(self, start: int, length: int, value) -> "Record":
        digits = str(int(value or 0))
        if not digits.isdigit() or len(digits) > length:
            raise ValueError(f"{value} ne tient pas dans {length} chiffres")
        self._put(start, digits.rjust(length, "0"))
        return self

    def __str__(self) -> str:
        return "".join(self.chars)


def fit_street(street: str, length: int = 26) -> str:
    """Voie trop longue : le début est retiré, jamais le dernier mot (règle de la DGFiP)."""
    words = plain(street).split(" ")
    while len(" ".join(words)) > length and len(words) > 1:
        words.pop(0)
    return " ".join(words)[:length]


def _address(record: Record, start: int, who: Dict[str, object], *, honoraires: bool) -> None:
    """
    Bloc commun à tous les articles : complément, numéro, indice, voie, commune, code postal, ville. Le fichier des honoraires
    a un espace de plus après le complément, et des zéros à la place d'un code de commune inconnu.

    La commune n'est à donner que si elle diffère du bureau distributeur ; à l'étranger, le code du pays tient lieu de code postal.
    """
    foreign = bool(who.get("country_code"))
    street = f"{who.get('street_number') or ''} {who.get('street') or ''}".strip() if foreign else who.get("street")
    record.text(start, 32, who.get("address_extra"))
    start += 32 + honoraires
    record.number(start, 4, 0 if foreign else who.get("street_number") or 0)
    record.text(start + 4, 1, "" if foreign else who.get("street_index"))
    record.text(start + 6, 26, fit_street(street or ""))
    insee = "" if foreign else str(who.get("insee_code") or "")
    record.text(start + 32, 5, insee or ("00000" if honoraires else ""))
    record.text(start + 38, 26, f"{who.get('postal_code') or ''} {who.get('city') or ''}".strip() if foreign else "")
    record.text(start + 64, 5, (who.get("country_code") or UNKNOWN_COUNTRY) if foreign else who.get("postal_code"))
    record.text(start + 70, 26, who.get("country_name") if foreign else who.get("city"))


def _digits(phone: str) -> str:
    digits = "".join(c for c in phone or "" if c.isdigit())
    return "0" + digits[2:] if len(digits) == 11 and digits.startswith("33") else digits[:10]


def build_das2(year: int, declarant: Dict[str, object], contact: Dict[str, str], rows: Sequence[Tuple[Dict[str, object], Dict[str, int], Sequence[str]]]) -> str:
    """Honoraires seuls : 010, 020, un 210 par bénéficiaire, 300, 310."""
    siret = str(declarant["siret"])

    def establishment(kind: int) -> Record:
        # Section 01, type de déclaration 1 (honoraires seuls)
        return Record(672).text(1, 14, siret).text(15, 2, "01").number(17, 4, year).number(21, 1, 1).number(22, 3, kind)

    company = Record(672).text(1, 9, siret[:9]).number(10, 12, 0).text(22, 3, "010").text(39, 5, declarant["ape_code"]).text(48, 50, declarant["company_name"])
    _address(company, 98, declarant, honoraires=True)
    company.text(235, 1, "X").text(236, 14, siret)  # X : honoraires seuls
    _address(company, 255, declarant, honoraires=True)

    head = establishment(20).text(39, 5, declarant["ape_code"]).text(44, 9, "000000000").number(53, 5, 0).text(99, 50, declarant["company_name"])
    _address(head, 149, declarant, honoraires=True)
    head.text(278, 40, declarant["activity"]).text(371, 1, "N").text(375, 1, "N")

    records = [company, head]
    totals = dict.fromkeys(FEE_ZONES, 0)
    for who, amounts, flags in rows:
        line = establishment(210).text(25, 14, who["siret"])
        if who["is_person"]:
            line.text(39, 30, who["last_name"]).text(69, 20, who["first_names"])
        else:
            line.text(89, 50, who["company_name"])
        line.text(139, 30, who["profession"])
        _address(line, 169, who, honoraires=True)
        for i, zone in enumerate(FEE_ZONES):
            line.number(298 + 10 * i, 10, amounts.get(zone, 0))
            totals[zone] += amounts.get(zone, 0)
        for position, flag in enumerate(FEE_FLAGS, start=408):
            line.text(position, 1, flag[1] if flag in flags else "")
        line.number(418, 10, amounts.get("TVA", 0))
        born = birth_date(who)
        line.number(428, 2, born.day if born else 0).number(430, 2, born.month if born else 0).number(432, 4, born.year if born else 0)
        records.append(line)

    end = establishment(300)
    for start in (*range(61, 121, 12), *range(121, 169, 12), 313, 325, 391, 403):
        end.number(start, 12, 0)
    for i, zone in enumerate(FEE_ZONES):
        end.number(169 + 12 * i, 12, totals[zone])
    end.number(337, 6, 0).text(477, 50, contact["name"]).text(527, 10, _digits(contact["phone"])).text(537, 60, contact["email"]).text(597, 9, contact["siren"])

    total = Record(672).text(1, 9, siret[:9]).text(10, 12, "9" * 12).number(22, 3, 310).number(25, 5, 1).number(30, 6, 0).number(36, 6, len(rows)).number(42, 6, 0)
    for start in (*range(78, 186, 12), 330, 342, 408, 420):
        total.number(start, 12, 0)
    for i, zone in enumerate(FEE_ZONES):
        total.number(186 + 12 * i, 12, totals[zone])
    total.number(354, 6, 0)
    return "".join(f"{r}\n" for r in (*records, end, total))


def build_ifu(
    year: int, declarant: Dict[str, object], contact: Dict[str, str], rows: Sequence[Tuple[int, Dict[str, object], Dict[str, int]]], *, corrective: bool
) -> str:
    """D0, puis un R1 et un R2 par bénéficiaire, et T0. Chaque bénéficiaire vient avec un numéro stable, son numéro de client."""
    siret, kind = str(declarant["siret"]), 2 if corrective else 1

    def start(code: str) -> Record:
        return Record(800).number(1, 4, year).text(5, 14, siret).number(19, 1, kind).text(50, 2, code)

    head = start("D0").number(20, 30, 0).text(52, 50, declarant["company_name"]).number(102, 4, LEGAL_CATEGORIES.get(str(declarant["legal_form"]).upper(), 0))
    _address(head, 106, declarant, honoraires=False)
    head.text(234, 8, f"{datetime.now():%Y%m%d}")
    records = [head]
    for number, who, amounts in rows:
        def account(code: str) -> Record:
            # Aucun compte bancaire : code établissement à zéro et numéro de client propre à chaque bénéficiaire
            return start(code).number(20, 9, 0).number(34, 14, number)

        born = birth_date(who) if who["is_person"] else None
        one = account("R1").text(52, 1, "3").text(53, 1, "6").text(54, 1, "B").text(55, 14, who["siret"] or ("" if who["is_person"] else "0" * 14))
        if who["is_person"]:
            one.text(119, 30, who["last_name"]).text(149, 20, who["first_names"]).number(219, 1, who["sex"])
            one.text(228, 5, who["birth_insee_code"]).text(233, 26, who["birth_place"])
        else:
            one.text(69, 50, who["company_name"]).number(219, 1, 0).text(230, 3, "000")
        one.number(220, 4, born.year if born else 0).number(224, 2, born.month if born else 0).number(226, 2, born.day if born else 0)
        one.text(260, 30, who["profession"])
        _address(one, 290, who, honoraires=False)
        two = account("R2")
        for position in (*range(52, 82, 10), 92, 102, 112, 122, *range(142, 422, 10)):
            zone = next((z for z, p in INCOME_POSITIONS.items() if p == position), None)
            two.number(position, 10, amounts.get(zone, 0) if zone else 0)
        records += [one, two]
    end = start("T0").text(20, 30, "9" * 30)
    end.number(52, 8, len(rows)).number(60, 8, len(rows)).number(68, 8, 0).number(76, 8, 0)
    end.text(84, 50, contact["name"]).number(134, 10, _digits(contact["phone"]) or 0).text(144, 60, contact["email"]).text(204, 9, contact["siren"])
    return "".join(f"{r}\n" for r in (*records, end))


def file_name(prefix: str, year: int, siren: str) -> str:
    return f"{prefix}_{year}_{siren}_001_{datetime.now():%Y%m%d%H%M%S}.txt"


def compress(content: str, name: str) -> bytes:
    """GZIP demandé avant le chiffrement. Le nom du fichier y est inscrit, comme le ferait 7-Zip."""
    out = io.BytesIO()
    with gzip.GzipFile(filename=name, mode="wb", fileobj=out) as zipped:
        zipped.write(content.encode("ascii"))
    return out.getvalue()
