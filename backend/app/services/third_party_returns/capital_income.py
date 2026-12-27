"""
Dividendes et intérêts de comptes courants versés dans une année civile, associé par associé (art. 242 ter du CGI).

Zones de l'imprimé 2561 : AY dividendes éligibles à l'abattement de 40 %, AZ autres distributions, AR intérêts, AD prélèvement de
12,8 % (crédit d'impôt), DQ revenus déjà soumis aux prélèvements sociaux, BS part des intérêts ou dividendes soumise aux cotisations
sociales des indépendants, donc sans CSG déductible.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ...models import Company, EntryLine, JournalEntry
from ..cabinet import company_associates
from .fees import OPENING, eur
from .identity import plain

DIVIDENDS = "457"
INTEREST = "6615"
CURRENT_ACCOUNTS = ("455", "451")
WITHHELD = ("442", "447", "431", "4486")
INCOME_TAX_RATE = 0.128


def social_rate(year: int) -> float:
    """Prélèvements sociaux sur dividendes et intérêts : la loi de financement 2026 porte la CSG de 9,2 à 10,6 %."""
    return 0.186 if year >= 2026 else 0.172


@dataclass
class Holder:
    label: str
    dividends: float = 0.0
    interest: float = 0.0
    account: str = ""
    payments: List[dict] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class Income:
    holders: Dict[str, Holder]
    withheld: float  # retenues passées en comptabilité avec ces versements
    warnings: List[str]


def _own_account(line) -> str:
    """Compte propre à un associé : auxiliaire, ou subdivision du compte collectif."""
    if (line.comp_aux_num or "").strip():
        return line.comp_aux_num.strip().upper()
    return line.account_num if line.account_num[3:].strip("0") else ""


def _share(amount: float, weights: Dict[str, float]) -> Dict[str, float]:
    """Répartition au centime ; le dernier reçoit l'arrondi."""
    whole, out, left = sum(weights.values()), {}, round(amount, 2)
    for i, (key, weight) in enumerate(weights.items()):
        out[key] = left if i == len(weights) - 1 else round(amount * weight / whole, 2)
        left = round(left - out[key], 2)
    return out


def compute_income(db: Session, company: Company, year: int) -> Income:
    ids = (
        select(EntryLine.entry_id).join(JournalEntry, JournalEntry.id == EntryLine.entry_id)
        .where(
            JournalEntry.company_id == company.id, JournalEntry.ecriture_date.between(date(year, 1, 1), date(year, 12, 31)),
            JournalEntry.journal_code.not_in(OPENING), or_(EntryLine.account_num.like(f"{DIVIDENDS}%"), EntryLine.account_num.like(f"{INTEREST}%")),
        )
    )
    entries = db.scalars(select(JournalEntry).where(JournalEntry.id.in_(ids)).order_by(JournalEntry.ecriture_date, JournalEntry.id)).all()

    associates = {f"ASSOC:{plain(a['name'])}": a for a in company_associates(company) if str(a.get("name") or "").strip()}
    holders: Dict[str, Holder] = {}
    warnings: List[str] = []
    pooled: Dict[str, float] = defaultdict(float)
    pooled_payments: Dict[str, List[dict]] = defaultdict(list)
    withheld = 0.0

    def owner_key(line) -> str:
        """Associé de la fiche client dont le nom figure sur le compte ; à défaut, le compte lui-même."""
        words = set(plain(f"{line.comp_aux_lib or ''} {line.account_label or ''} {line.line_label or ''}").split())
        named = [k for k in associates if set(k[6:].split()) <= words]
        if len(named) == 1:
            return named[0]
        own = _own_account(line)
        return f"CPT:{own}" if own else ""

    def add(key: str, line, kind: str, amount: float, entry: JournalEntry) -> None:
        payment = {
            "date": entry.ecriture_date.isoformat(), "entry_id": entry.id, "piece_ref": entry.piece_ref,
            "label": f"{'Dividendes' if kind == 'dividends' else 'Intérêts'} : {entry.label}", "amount": round(amount, 2),
        }
        if not key:
            pooled[kind] += amount
            pooled_payments[kind].append(payment)
            return
        label = associates[key]["name"] if key in associates else line.comp_aux_lib or line.account_label or key[4:]
        holder = holders.setdefault(key, Holder(label, account=line.account_num))
        setattr(holder, kind, round(getattr(holder, kind) + amount, 2))
        holder.payments.append(payment)

    for entry in entries:
        paid = [(l, l.debit - l.credit) for l in entry.lines if l.account_num.startswith(DIVIDENDS)]
        # Affectation du résultat : le dividende est décidé (crédit de 457), pas encore versé
        paid_out = round(sum(net for _, net in paid), 2) != 0 and any(
            l.account_num.startswith(("5", *CURRENT_ACCOUNTS, *WITHHELD)) for l in entry.lines
        )
        interest = round(sum(l.debit - l.credit for l in entry.lines if l.account_num.startswith(INTEREST)), 2)
        if paid_out:
            for line, net in paid:
                add(owner_key(line), line, "dividends", net, entry)
        if interest:
            sign = 1 if interest > 0 else -1
            credited = [(l, sign * (l.credit - l.debit)) for l in entry.lines if l.account_num.startswith((*CURRENT_ACCOUNTS, "5"))]
            credited = [(l, amount) for l, amount in credited if amount > 0.004]
            if not credited:
                warnings.append(f"Pièce {entry.piece_ref} : {eur(interest)} d'intérêts provisionnés, comptés l'année de leur versement.")
                continue
            shares = _share(interest, {str(i): amount for i, (_, amount) in enumerate(credited)})
            for (line, _), amount in zip(credited, shares.values()):
                add(owner_key(line) if not line.account_num.startswith("5") else "", line, "interest", amount, entry)
        if paid_out or interest:
            withheld += sum(l.credit - l.debit for l in entry.lines if l.account_num.startswith(WITHHELD))

    for kind, amount in pooled.items():
        if abs(amount) < 0.005:
            continue
        name = "dividendes" if kind == "dividends" else "intérêts de comptes courants"
        weights = {k: float(a.get("shares_pct") or 0) for k, a in associates.items() if float(a.get("shares_pct") or 0) > 0}
        if kind == "interest" and len(associates) == 1:
            weights = dict.fromkeys(associates, 1.0)
        elif kind == "interest" or not weights:
            weights = {}
        if not weights:
            holder = holders.setdefault("COLLECTIF", Holder("Associé à préciser"))
            setattr(holder, kind, round(amount, 2))
            holder.payments += pooled_payments[kind]
            holder.warnings.append(f"{eur(amount)} de {name} passés sur un compte commun à tous les associés : corrigez les montants de chacun.")
            continue
        for key, part in _share(amount, weights).items():
            holder = holders.setdefault(key, Holder(associates[key]["name"], account=DIVIDENDS))
            setattr(holder, kind, round(getattr(holder, kind) + part, 2))
            holder.payments += [{**p, "amount": round(p["amount"] * part / amount, 2)} for p in pooled_payments[kind]]
            if len(weights) > 1:
                holder.warnings.append(f"Part des {name} calculée selon la détention du capital : à vérifier.")
        if len(weights) > 1 and abs(sum(weights.values()) - 100) > 0.01:
            warnings.append(f"Les associés de la fiche client totalisent {sum(weights.values()):g} % du capital : la répartition des {name} est à revoir.")
    return Income({k: h for k, h in holders.items() if h.dividends or h.interest}, round(withheld, 2), warnings)
