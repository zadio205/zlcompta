"""
Lignes d'un devis ou d'une facture : montants, ventilation de la TVA par taux et répartition d'un acompte.

La TVA se calcule sur le total hors taxes de chaque taux, comme l'exige la norme EN 16931, et non ligne par ligne.
"""
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Tuple

from ..schemas import InvoiceLineIn
from .accounting import vat_amount
from .cii import InvalidInvoice

DEPOSIT_ACCOUNT = "419100"
SALE_ACCOUNT = "706000"
_GOODS_ACCOUNTS = ("701", "702", "703", "707")


@dataclass(frozen=True)
class InvoiceLine:
    description: str
    quantity: float
    unit_price: float
    tva_rate: float
    amount_ht: float
    account_num: str = ""


@dataclass(frozen=True)
class RateTotal:
    rate: float
    base: float
    tva: float


def _cents(amount: float) -> int:
    return round(amount * 100)


def read_lines(lines: Iterable[InvoiceLineIn]) -> List[InvoiceLine]:
    """Lignes saisies, montants calculés au centime. Une remise se saisit avec un prix ou une quantité négative."""
    out = []
    for number, line in enumerate(lines, start=1):
        text = line.description.strip()
        if not text:
            raise InvalidInvoice(f"ligne {number} : indiquez la désignation précise du bien ou du service vendu.")
        quantity, price = round(line.quantity, 4), round(line.unit_price, 4)
        if price < 0:  # la norme interdit un prix négatif : c'est la quantité qui porte le signe
            quantity, price = -quantity, -price
        exact = Decimal(str(quantity)) * Decimal(str(price))
        amount = float(exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        if not amount:
            raise InvalidInvoice(f"ligne {number} : la quantité et le prix unitaire doivent donner un montant.")
        out.append(InvoiceLine(text, quantity, price, round(line.tva_rate, 2), amount, line.account_num))
    return out


def total_ht(lines: Iterable[InvoiceLine]) -> float:
    return sum(_cents(l.amount_ht) for l in lines) / 100


def vat_breakdown(lines: Iterable[InvoiceLine]) -> List[RateTotal]:
    """Base et TVA de chaque taux, du plus élevé au plus bas."""
    bases: Dict[float, int] = {}
    for line in lines:
        bases[line.tva_rate] = bases.get(line.tva_rate, 0) + _cents(line.amount_ht)
    for rate, base in bases.items():
        if base < 0:
            shown = f"{rate:g}".replace(".", ",")
            raise InvalidInvoice(f"les remises dépassent les ventes au taux de {shown} %.")
    return [RateTotal(rate, base / 100, vat_amount(base / 100, rate)) for rate, base in sorted(bases.items(), reverse=True)]


def totals(breakdown: List[RateTotal]) -> Tuple[float, float, float]:
    """HT, TVA et TTC."""
    ht, tva = sum(_cents(t.base) for t in breakdown), sum(_cents(t.tva) for t in breakdown)
    return ht / 100, tva / 100, (ht + tva) / 100


def display_rate(breakdown: List[RateTotal]) -> float:
    """Taux du document ; le taux moyen s'il y en a plusieurs, le détail étant sur les lignes."""
    if len(breakdown) == 1:
        return breakdown[0].rate
    ht, tva, _ttc = totals(breakdown)
    return round(tva / ht * 100, 2) if ht else 0.0


def operation_category(lines: Iterable[InvoiceLine]) -> str:
    """Nature de l'opération, mention obligatoire : elle se déduit des comptes de vente choisis."""
    kinds = {"BIENS" if l.account_num.startswith(_GOODS_ACCOUNTS) else "SERVICES" for l in lines if not l.account_num.startswith("4191")}
    return "MIXTE" if len(kinds) > 1 else next(iter(kinds), "SERVICES")


def negated(lines: Iterable[InvoiceLine]) -> List[InvoiceLine]:
    return [replace(l, quantity=-l.quantity, amount_ht=-l.amount_ht) for l in lines]


def deposit_lines(lines: List[InvoiceLine], already: List[InvoiceLine], amount_ht: float, text: str) -> List[InvoiceLine]:
    """Acompte réparti sur les taux de TVA du devis, au prorata de ce qu'il reste à facturer à chacun."""
    left = {t.rate: _cents(t.base) for t in vat_breakdown([*lines, *negated(already)]) if t.base}
    target, available = _cents(amount_ht), sum(left.values())
    if target <= 0:
        raise InvalidInvoice("le montant de l'acompte doit être positif.")
    if target > available:
        shown = f"{available / 100:.2f}".replace(".", ",")
        raise InvalidInvoice(f"il ne reste que {shown} € HT à facturer sur ce devis.")
    shares = {rate: target * base // available for rate, base in left.items()}
    missing = target - sum(shares.values())
    for rate in left:  # centimes perdus par l'arrondi : au plus un par taux, là où il reste de la place
        if missing and shares[rate] < left[rate]:
            shares[rate] += 1
            missing -= 1
    return [InvoiceLine(text, 1.0, cents / 100, rate, cents / 100, DEPOSIT_ACCOUNT) for rate, cents in shares.items() if cents]


def deduction_lines(number: str, issue_date: date, lines: Iterable[InvoiceLine]) -> List[InvoiceLine]:
    """Reprise d'un acompte sur la facture de solde : une ligne négative par taux, présentation recommandée par la DGFiP."""
    text = f"Acompte déjà facturé : {number} du {issue_date:%d/%m/%Y}"
    return [replace(l, description=text) for l in negated(lines)]
