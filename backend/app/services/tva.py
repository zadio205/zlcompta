"""
Calcul unique de la TVA, partagé par la Révision, l'écran EDI et le fichier EDIFICAS : une même période donne
partout les mêmes montants.
- Périodes : mois, trimestre ou exercice, y compris pour un exercice décalé
- Taux : métropole, Corse et départements d'outre-mer, chacun sur sa ligne de la CA3
- Exigibilité sur les débits (date de facture) ou sur les encaissements (date de règlement)
"""
import calendar
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional, Tuple
from fastapi import HTTPException
from sqlalchemy.orm import Session, lazyload, selectinload
from ..models import Account, Company, EntryLine, FiscalYear, JournalEntry, TvaPeriodLock

VAT_RATES = (20.0, 13.0, 10.0, 8.5, 5.5, 2.1, 1.75, 1.05, 0.9, 0.0)
RATE_LABELS = {
    20.0: "Taux normal 20 %",
    13.0: "Taux Corse pétrole 13 %",
    10.0: "Taux intermédiaire 10 %",
    8.5: "Taux normal DOM 8,5 %",
    5.5: "Taux réduit 5,5 %",
    2.1: "Taux particulier 2,1 %",
    1.75: "Taux particulier DOM 1,75 %",
    1.05: "Taux super-réduit DOM 1,05 %",
    0.9: "Taux super-réduit Corse 0,9 %",
    0.0: "Exonéré / Export / Intra 0 %",
}
# Ligne de la 3310-CA3 et codes EDIFICAS (base, taxe) par taux. Le 2,1 % change de ligne outre-mer et en Corse.
_CA3_LINES = {
    20.0: ("08", "Taux normal 20 %"),
    5.5: ("09", "Taux réduit 5,5 %"),
    10.0: ("9B", "Taux réduit 10 %"),
    8.5: ("10", "DOM, taux normal 8,5 %"),
    1.75: ("T1", "DOM, taux particulier 1,75 %"),
    1.05: ("T2", "DOM, taux particulier 1,05 %"),
    13.0: ("TC", "Corse, taux 13 %"),
    0.9: ("T5", "Corse, taux particulier 0,9 %"),
}
_CA3_LINES_21 = {
    "DOM": ("11", "DOM, taux réduit 2,1 %"),
    "CORSE": ("T4", "Corse, taux particulier 2,1 %"),
    "METROPOLE": ("T6", "Métropole, taux particulier 2,1 %"),
}
_CA3_LINE_OTHER = ("13", "Anciens taux")


def format_eur(amount: float) -> str:
    """1 234,50 € : montant écrit à la française dans un message."""
    return f"{amount:,.2f} €".replace(",", "\u202f").replace(".", ",")


def vat_territory(company: Optional[Company]) -> str:
    """DOM (Guadeloupe, Martinique, La Réunion), SANS_TVA (Guyane, Mayotte), CORSE ou METROPOLE, selon le code postal."""
    cp = (getattr(company, "postal_code", "") or "").strip()
    if cp.startswith(("971", "972", "974")):
        return "DOM"
    if cp.startswith(("973", "976")):
        return "SANS_TVA"
    if cp.startswith("20"):
        return "CORSE"
    return "METROPOLE"


def normal_vat_rate(company: Optional[Company]) -> float:
    if (getattr(company, "tva_regime", "") or "").upper().startswith("FRANCHISE"):
        return 0.0
    return {"DOM": 8.5, "SANS_TVA": 0.0}.get(vat_territory(company), 20.0)


def ca3_line(rate: float, territory: str) -> Tuple[str, str]:
    if rate == 2.1:
        return _CA3_LINES_21.get(territory, _CA3_LINES_21["METROPOLE"])
    return _CA3_LINES.get(rate, _CA3_LINE_OTHER)


# Plus de CA12 pour les exercices ouverts à compter de cette date (LF 2025, art. 38 ; service-public A19171)
SIMPLIFIED_VAT_END = date(2027, 1, 1)
# CA3 trimestrielle : chiffre d'affaires, acquisitions taxables comprises, de l'année précédente et de l'année en cours
QUARTERLY_LIMIT_PREVIOUS, QUARTERLY_LIMIT_CURRENT = 1_000_000, 1_100_000


def vat_regime_from(company: Company, opening: date) -> str:
    """
    Régime de TVA d'un exercice d'après sa date d'ouverture. Un dossier en CA12 la garde pour ses exercices ouverts avant
    2027, même déclarés en retard, puis passe en CA3 : trimestrielle, ou mensuelle s'il est réglé sur CA12_MENSUEL.
    """
    regime = (company.tva_regime or "").upper()
    if not regime.startswith("CA12"):
        return regime
    if opening < SIMPLIFIED_VAT_END:
        return "CA12"
    return "CA3_MENSUEL" if "MENS" in regime else "CA3_TRIMESTRIEL"


def vat_regime(company: Company, fy: FiscalYear) -> str:
    return vat_regime_from(company, fy.start_date)


def vat_is_annual(company: Company, fy: FiscalYear) -> bool:
    """Régime simplifié : une déclaration CA12 par exercice."""
    return vat_regime(company, fy) == "CA12"


def _instalment(paid: date) -> Tuple[int, int]:
    """Acompte de la CA12 auquel se rattache un paiement : 7 pour juillet, 12 pour décembre, et son année."""
    if 6 <= paid.month <= 11:
        return 7, paid.year
    return 12, paid.year if paid.month == 12 else paid.year - 1


def resolve_tva_period_bounds(fy: FiscalYear, period_code: str) -> Tuple[date, date, str]:
    """Bornes d'une période : ANNUEL, M01 à M12, T1 à T4 (trimestres civils), AAAA-MM ou AAAA-T1.

    AAAA-T1 désigne le second morceau d'un trimestre que l'exercice touche deux fois (exercice de février à janvier)."""
    code = (period_code or "ANNUEL").strip().upper()
    if code == "ANNUEL":
        return fy.start_date, fy.end_date, f"Exercice {fy.millesime} ({'CA12 / Annuel' if fy.start_date < SIMPLIFIED_VAT_END else 'annuel'})"
    first_month, length, fixed_year = 0, 1, None
    if code.startswith("M") and code[1:].isdigit() and 1 <= int(code[1:]) <= 12:
        first_month = int(code[1:])
    elif code in ("T1", "T2", "T3", "T4"):
        first_month, length = int(code[1]) * 3 - 2, 3
    elif len(code) == 7 and code[:4].isdigit() and code[4:6] == "-T" and code[6] in "1234":
        first_month, length, fixed_year = int(code[6]) * 3 - 2, 3, int(code[:4])
    elif len(code) == 7 and code[4] == "-" and code[:4].isdigit() and code[5:].isdigit() and 1 <= int(code[5:]) <= 12:
        first_month, fixed_year = int(code[5:]), int(code[:4])
    else:
        raise HTTPException(status_code=400, detail=f"Code période TVA invalide : {period_code}")

    # Un exercice décalé couvre deux années civiles : on retient celle où la période tombe dans l'exercice
    years = [fixed_year] if fixed_year else range(fy.start_date.year, fy.end_date.year + 1)
    last_month = first_month + length - 1
    for year in years:
        start = date(year, first_month, 1)
        end = date(year, last_month, calendar.monthrange(year, last_month)[1])
        if start <= fy.end_date and end >= fy.start_date:
            label = f"Trimestre {code[-1]} {year} (CA3)" if length == 3 else f"Mois {first_month:02d}/{year} (CA3)"
            return max(start, fy.start_date), min(end, fy.end_date), label
    raise HTTPException(status_code=400, detail=f"La période {period_code} n'est pas dans l'exercice {fy.label}.")


def quarter_codes(fy: FiscalYear) -> List[str]:
    """Trimestres civils d'un exercice, dans l'ordre. Le trimestre touché une seconde fois porte son année."""
    codes: List[str] = []
    for year in range(fy.start_date.year, fy.end_date.year + 1):
        for q in range(1, 5):
            start, end = date(year, q * 3 - 2, 1), date(year, q * 3, calendar.monthrange(year, q * 3)[1])
            if start <= fy.end_date and end >= fy.start_date:
                codes.append(f"{year}-T{q}" if f"T{q}" in codes else f"T{q}")
    return codes


def default_period_code(company: Company, fy: FiscalYear, today: Optional[date] = None) -> str:
    """Dernière période terminée de l'exercice, selon le régime de TVA du dossier."""
    regime = vat_regime(company, fy)
    if not regime.startswith("CA3"):
        return "ANNUEL"
    ref = min(today or date.today(), fy.end_date)
    is_quarter = "TRIM" in regime
    codes = quarter_codes(fy) if is_quarter else [f"M{m:02d}" for m in range(1, 13)]
    bounds = []
    for code in codes:
        try:
            _start, end, _label = resolve_tva_period_bounds(fy, code)
        except HTTPException:
            continue
        bounds.append((end, code))
    done = [b for b in bounds if b[0] <= ref]
    return max(done)[1] if done else min(bounds)[1]


def is_vat_settlement(entry: JournalEntry) -> bool:
    """OD de liquidation : elle solde les comptes de TVA et ne doit pas annuler ce qu'elle déclare."""
    return entry.source == "TVA_CA3" or str(entry.piece_ref or "").upper().startswith("CA3-")


def is_opening(entry: JournalEntry) -> bool:
    return (entry.journal_code or "").upper() in ("AN", "RAN")


def _is_cutoff(lines) -> bool:
    """FAE et produits constatés d'avance : le chiffre d'affaires bouge, la TVA n'est pas exigible."""
    return any(l.account_num.startswith(("418", "487")) for l in lines)


def is_taxed_deposit(line: EntryLine) -> bool:
    """Acompte facturé avec sa TVA (4191) : base imposable à sa facturation, puis en moins sur la facture de solde."""
    return line.account_num.startswith("4191") and float(line.tva_rate or 0.0) > 0


def _is_taxable_revenue(line: EntryLine) -> bool:
    if is_taxed_deposit(line):
        return True
    if line.account_num.startswith("70"):
        return True
    # Autres produits (cession d'immobilisation, loyers...) : seulement si la ligne porte un taux
    return line.account_num.startswith(("71", "72", "75", "77")) and float(line.tva_rate or 0.0) > 0


# Comptes de tiers et de trésorerie des écritures d'inventaire : charges à payer, produits à recevoir, dépréciations
_INVENTORY_PARTIES = ("408", "418", "4098", "4198", "518", "59")


def is_vat_neutral(lines) -> bool:
    """
    Écriture d'inventaire (amortissement, provision, stock, charge ou produit constaté d'avance, impôt...) : ni compte
    de TVA déclarée, ni vente imposable, ni facture, ni règlement. Elle ne change pas une déclaration déjà déposée.
    """
    for l in lines:
        num = l.account_num
        if num.startswith(("4452", "4455", "4456", "4457")):
            return False
        if num.startswith(("40", "41", "5")) and not num.startswith(_INVENTORY_PARTIES):
            return False
    return _is_cutoff(lines) or not any(_is_taxable_revenue(l) for l in lines)


def find_vat_lock(db: Session, company_id: int, fiscal_year_id: int, day: date) -> Optional[TvaPeriodLock]:
    """Période de TVA déclarée et verrouillée qui contient cette date."""
    return (
        db.query(TvaPeriodLock)
        .filter(
            TvaPeriodLock.company_id == company_id,
            TvaPeriodLock.fiscal_year_id == fiscal_year_id,
            TvaPeriodLock.start_date <= day,
            TvaPeriodLock.end_date >= day,
        )
        .first()
    )


def _rate_from_label(text: str) -> Optional[float]:
    low = text.lower().replace(" ", "").replace("\u00a0", "").replace(".", ",")
    if any(k in low for k in ("exonér", "exoner", "export", "intracom", "franchise", "horschamp")):
        return 0.0
    for rate in sorted(VAT_RATES, key=lambda r: -len(f"{r:g}")):
        token = f"{rate:g}".replace(".", ",") + "%"
        pos = low.find(token)
        if pos >= 0 and (pos == 0 or low[pos - 1] not in "0123456789,"):
            return rate
    return None


def entry_rates(entry: JournalEntry, accounts: Dict[str, Account], normal_rate: float) -> Dict[int, float]:
    """
    Taux de chaque ligne de vente et de TVA collectée d'une écriture : celui de la ligne, sinon celui que donne
    le rapport TVA / HT de la facture, sinon le libellé, sinon le taux du compte.
    """
    rates: Dict[int, float] = {}
    pending = []
    for line in entry.lines:
        if not (_is_taxable_revenue(line) or line.account_num.startswith(("4457", "4452"))):
            continue
        if line.tva_rate is not None:
            rates[id(line)] = round(float(line.tva_rate), 2)
        else:
            pending.append(line)
    if not pending:
        return rates

    ht = sum((l.credit or 0.0) - (l.debit or 0.0) for l in pending if l.account_num.startswith("7"))
    tva = sum((l.credit or 0.0) - (l.debit or 0.0) for l in pending if l.account_num.startswith("4457"))
    implied = None
    if abs(ht) >= 0.01 and abs(tva) >= 0.01:
        best = min(VAT_RATES, key=lambda r: abs(tva - ht * r / 100.0))
        if best > 0 and abs(tva - ht * best / 100.0) <= max(0.05, abs(ht) * 0.0005):
            implied = best
    for line in pending:
        acc = accounts.get(line.account_num)
        rate = implied
        if rate is None:
            rate = _rate_from_label(f"{line.account_label or ''} {acc.label if acc else ''} {line.line_label or ''}")
        if rate is None and acc is not None and acc.tva_default_rate is not None and float(acc.tva_default_rate) != 20.0:
            rate = float(acc.tva_default_rate)  # 20 % est la valeur livrée avec le plan comptable, pas un choix
        rates[id(line)] = round(normal_rate if rate is None else rate, 2)
    return rates


def _net_on(entry: JournalEntry, prefix: str) -> float:
    return round(sum((l.debit or 0.0) - (l.credit or 0.0) for l in entry.lines if l.account_num.startswith(prefix)), 2)


def _paid_at_once(entry: JournalEntry) -> float:
    """Part d'une vente réglée dans l'écriture même : 1 au comptant, 0 à crédit, entre les deux avec un acompte."""
    due, cash = _net_on(entry, "411"), _net_on(entry, "5")
    total = due + cash
    if abs(due) < 0.01 or abs(total) < 0.01:
        return 1.0
    return min(1.0, max(0.0, cash / total))


def _cash_shares(db: Session, company_id: int, start: date, end: date) -> Tuple[List[Tuple[JournalEntry, float]], dict]:
    """
    TVA sur les encaissements : part de chaque facture réglée pendant la période, d'après la date des règlements
    lettrés avec elle. Une facture de l'exercice précédent réglée maintenant compte donc maintenant. De même, un avoir
    vient en moins à la date du remboursement lettré avec lui.
    """
    lettered = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .options(selectinload(JournalEntry.lines))
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.ecriture_date <= end,
            EntryLine.account_num.like("411%"),
        )
        .order_by(JournalEntry.ecriture_date.asc(), JournalEntry.id.asc())
        .all()
    )
    groups: Dict[tuple, dict] = defaultdict(lambda: {"invoices": [], "payments": [], "credits": [], "refunds": [], "opening": False})
    info = {"unpaid_ht": 0.0, "unlettered_receipts": 0.0, "receipts_on_opening": 0.0}
    shares: List[Tuple[JournalEntry, float]] = []
    mixed_seen: set = set()

    def revenue(entry: JournalEntry) -> float:
        return sum((l.credit or 0.0) - (l.debit or 0.0) for l in entry.lines if _is_taxable_revenue(l))

    for line, entry in lettered:
        has_cash = any(l.account_num.startswith("5") for l in entry.lines)
        is_sale = any(_is_taxable_revenue(l) for l in entry.lines)
        net = round((line.debit or 0.0) - (line.credit or 0.0), 2)
        code = (line.ecriture_let or "").strip()
        share = 1.0  # part de la facture que porte cette ligne
        if is_sale:
            if has_cash:
                # La part réglée tout de suite est comptée avec les ventes au comptant : reste le solde dû
                if entry.id in mixed_seen or net <= 0:
                    continue
                mixed_seen.add(entry.id)
                net, share = _net_on(entry, "411"), 1.0 - _paid_at_once(entry)
                if net <= 0 or share <= 0:
                    continue
            elif net:
                sign = 1 if net > 0 else -1
                share = abs(net) / sum(max(0.0, sign * ((l.debit or 0.0) - (l.credit or 0.0))) for l in entry.lines if l.account_num.startswith("411"))
        if not code:
            if is_sale and net > 0:
                if entry.ecriture_date >= start:
                    info["unpaid_ht"] += revenue(entry) * share
            elif has_cash and net < 0 and entry.ecriture_date >= start:
                info["unlettered_receipts"] += -net
            continue
        # Les codes « L<numéro> » sont uniques ; ceux d'un FEC importé recommencent chaque année
        scope = 0 if code[:1] == "L" and code[1:].isdigit() else entry.fiscal_year_id
        group = groups[(line.account_num, line.comp_aux_num or "", code, scope)]
        if is_sale and net > 0:
            group["invoices"].append((entry, net, share))
        elif is_sale and net < 0:
            group["credits"].append((entry, -net, share))
        elif has_cash and net < 0:
            group["payments"].append([entry.ecriture_date, -net])
        elif has_cash and net > 0:
            group["refunds"].append([entry.ecriture_date, net])
        elif is_opening(entry) and net > 0:
            group["opening"] = True

    # Un règlement saisi sans tiers puis lettré avec la facture d'un client fait partie du même lettrage
    for key in [k for k in groups if k[1] == "" and k[3] == 0]:
        named = [k for k in groups if k[0] == key[0] and k[1] and k[2:] == key[2:]]
        if len(named) == 1:
            blank = groups.pop(key)
            for kind in ("invoices", "credits"):
                groups[named[0]][kind] += blank[kind]
            for kind in ("payments", "refunds"):
                groups[named[0]][kind] = sorted(groups[named[0]][kind] + blank[kind])
            groups[named[0]]["opening"] |= blank["opening"]

    for group in groups.values():
        payments = group["payments"]
        documents = [(*d, payments) for d in group["invoices"]] + [(*d, group["refunds"]) for d in group["credits"]]
        for entry, ttc, share, settlements in documents:
            due, in_period = ttc, 0.0
            for pay in settlements:
                used = min(due, pay[1])
                if used <= 0:
                    continue
                pay[1] -= used
                due -= used
                if start <= pay[0] <= end:
                    in_period += used
            if in_period > 0:
                shares.append((entry, share * in_period / ttc))
            if settlements is payments and due > 0.01 and entry.ecriture_date >= start:
                info["unpaid_ht"] += revenue(entry) * share * due / ttc
        if group["opening"]:
            info["receipts_on_opening"] += sum(p[1] for p in payments if start <= p[0] <= end)
    return shares, {k: round(v, 2) for k, v in info.items()}


def compute_vat(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    period_code: str = "ANNUEL",
    exigibilite: str = "DEBITS",
) -> dict:
    """Bases, TVA collectée par taux, TVA déductible et crédit reporté d'une période."""
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    company = db.query(Company).filter(Company.id == company_id).first()
    start, end, period_label = resolve_tva_period_bounds(fy, period_code)
    exig = (exigibilite or "DEBITS").strip().upper()
    if exig not in ("DEBITS", "ENCAISSEMENTS"):
        raise HTTPException(status_code=400, detail="Exigibilité inconnue : DEBITS ou ENCAISSEMENTS.")
    normal_rate = normal_vat_rate(company)
    accounts = {a.number: a for a in db.query(Account).filter(Account.company_id == company_id).all()}

    entries = (
        db.query(JournalEntry)
        .options(selectinload(JournalEntry.lines))
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.ecriture_date >= start,
            JournalEntry.ecriture_date <= end,
        )
        .all()
    )

    buckets: Dict[float, dict] = defaultdict(lambda: {"base": 0.0, "tva": 0.0, "intra_base": 0.0, "intra_tva": 0.0, "accounts": {}})
    intra = {"base": 0.0, "tva": 0.0}
    deductible = {"abs": 0.0, "immo": 0.0}
    declared_4455 = 0.0
    instalments = {7: 0.0, 12: 0.0}
    instalment_years: Dict[int, int] = {}
    previous_instalment = 0.0  # acompte de décembre d'avant l'exercice : il se déduit de la déclaration précédente
    cash_info = {"unpaid_ht": 0.0, "unlettered_receipts": 0.0, "receipts_on_opening": 0.0}

    def add_sale(entry: JournalEntry, share: float) -> None:
        rates = entry_rates(entry, accounts, normal_rate)
        for line in entry.lines:
            if id(line) not in rates:
                continue
            rate = rates[id(line)]
            amount = ((line.credit or 0.0) - (line.debit or 0.0)) * share
            if line.account_num.startswith("4452"):
                continue
            if line.account_num.startswith("4457"):
                buckets[rate]["tva"] += amount
                continue
            buckets[rate]["base"] += amount
            acc = accounts.get(line.account_num)
            slot = buckets[rate]["accounts"].setdefault(
                line.account_num,
                {"account_num": line.account_num, "account_label": line.account_label or (acc.label if acc else line.account_num), "base_ht": 0.0},
            )
            slot["base_ht"] += amount

    for entry in entries:
        if is_vat_settlement(entry):
            for line in entry.lines:
                if line.account_num.startswith("4455"):
                    declared_4455 -= (line.debit or 0.0) - (line.credit or 0.0)
            continue
        opening = is_opening(entry)
        for line in entry.lines:
            acc = line.account_num
            net = (line.debit or 0.0) - (line.credit or 0.0)
            if acc.startswith("4455"):
                declared_4455 -= net
            elif opening:
                continue  # soldes de l'an dernier : déjà déclarés ou dus au titre d'une période passée
            elif acc.startswith("44581"):
                month, year = _instalment(entry.ecriture_date)
                if year < start.year:
                    previous_instalment += net
                else:
                    instalments[month] += net
                    instalment_years[month] = year
            elif acc.startswith("44562"):
                deductible["immo"] += net
            elif acc.startswith(("44566", "44564")):
                deductible["abs"] += net
            elif acc.startswith("4452"):
                rate = round(float(line.tva_rate), 2) if line.tva_rate else normal_rate
                intra["tva"] -= net
                buckets[rate]["tva"] -= net
                buckets[rate]["intra_tva"] -= net
                if rate:
                    intra["base"] -= net * 100.0 / rate
                    buckets[rate]["base"] -= net * 100.0 / rate
                    buckets[rate]["intra_base"] -= net * 100.0 / rate
        if opening or _is_cutoff(entry.lines):
            continue
        if exig == "DEBITS":
            add_sale(entry, 1.0)
        else:
            on_credit = any(l.account_num.startswith("411") for l in entry.lines)
            has_cash = any(l.account_num.startswith("5") for l in entry.lines)
            if not on_credit:
                # Vente au comptant, régularisation, ou cession d'un bien (compte 462) : la TVA d'un bien est due
                # à la livraison, même quand le dossier déclare ses prestations sur les encaissements.
                add_sale(entry, 1.0)
            elif has_cash:
                add_sale(entry, _paid_at_once(entry))
    if exig == "ENCAISSEMENTS":
        shares, cash_info = _cash_shares(db, company_id, start, end)
        for entry, share in shares:
            add_sale(entry, share)

    # Crédit reporté : solde du 44567 à l'ouverture de la période, plus les mouvements hors déclaration
    credit_rows = (
        db.query(EntryLine, JournalEntry)
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .options(lazyload(JournalEntry.lines))
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.fiscal_year_id == fiscal_year_id,
            JournalEntry.ecriture_date <= end,
            EntryLine.account_num.like("44567%"),
        )
        .all()
    )
    credit_brought = sum(
        (l.debit or 0.0) - (l.credit or 0.0)
        for l, e in credit_rows
        if e.ecriture_date < start or is_opening(e) or not is_vat_settlement(e)
    )

    territory = vat_territory(company)
    by_rate = []
    for rate in sorted(set(buckets) | {normal_rate}, reverse=True):
        b = buckets[rate]
        base, tva = round(b["base"], 2), round(b["tva"], 2)
        theo = round(base * rate / 100.0, 2)
        line, line_label = ca3_line(rate, territory) if rate else ("E2", "Opérations non imposables")
        by_rate.append({
            "rate": rate,
            "label": RATE_LABELS.get(rate, f"Taux {rate:g} %"),
            "base_ht": base,
            "tva_theorique": theo,
            "tva_comptabilisee": tva,
            "ecart": round(tva - theo, 2),
            "ca3_line": line,
            "ca3_label": line_label,
            "intra_base": round(b["intra_base"], 2),
            "intra_tva": round(b["intra_tva"], 2),
            "disposals_base": round(sum(a["base_ht"] for n, a in b["accounts"].items() if n.startswith(("757", "775"))), 2),
            "accounts": [{**a, "base_ht": round(a["base_ht"], 2)} for _n, a in sorted(b["accounts"].items())],
        })
    collectee = round(sum(r["tva_comptabilisee"] for r in by_rate), 2)
    theorique = round(sum(r["tva_theorique"] for r in by_rate), 2)
    ded_abs, ded_immo, credit = round(deductible["abs"], 2), round(deductible["immo"], 2), round(credit_brought, 2)
    ded_total = round(ded_abs + ded_immo + credit, 2)
    net = round(collectee - ded_total, 2)
    warnings = []
    if cash_info["unlettered_receipts"] >= 0.01:
        warnings.append(
            f"{format_eur(cash_info['unlettered_receipts'])} d'encaissements clients ne sont pas lettrés : leur TVA n'est pas comptée. Lettrez-les avec leur facture."
        )
    if cash_info["receipts_on_opening"] >= 0.01:
        warnings.append(
            f"{format_eur(cash_info['receipts_on_opening'])} d'encaissements soldent des à-nouveaux : ajoutez à la main la TVA de ces factures de l'exercice précédent."
        )
    if abs(previous_instalment) >= 0.01 and vat_is_annual(company, fy):
        warnings.append(
            f"{format_eur(previous_instalment)} passés au compte 44581 avant juin ne sont pas déduits : ils semblent concerner l'acompte de décembre "
            f"{start.year - 1}, à déduire de la déclaration précédente. S'ils concernent bien cet exercice, corrigez la déclaration à la main."
        )
    return {
        "company": company,
        "fiscal_year": fy,
        "period_code": (period_code or "ANNUEL").strip().upper(),
        "period_label": period_label,
        "start_date": start,
        "end_date": end,
        "exigibilite": exig,
        "territory": territory,
        "entries_count": len(entries),
        "by_rate": by_rate,
        "ca_ht": round(sum(r["base_ht"] for r in by_rate), 2),
        "tva_collectee": collectee,
        "tva_theorique": theorique,
        "ecart_collectee": round(collectee - theorique, 2),
        "intra_base": round(intra["base"], 2),
        "intra_tva": round(intra["tva"], 2),
        "tva_deductible_abs": ded_abs,
        "tva_deductible_immo": ded_immo,
        "credit_reporte": credit,
        "tva_deductible_totale": ded_total,
        "tva_a_payer": max(0.0, net),
        "credit_tva": max(0.0, -net),
        "acomptes_44581": round(sum(instalments.values()), 2),
        "acompte_juillet": {"amount": round(instalments[7], 2), "year": instalment_years.get(7)},
        "acompte_decembre": {"amount": round(instalments[12], 2), "year": instalment_years.get(12)},
        "tva_deja_declaree_4455": round(declared_4455, 2),
        "excluded_unpaid_ca": cash_info["unpaid_ht"],
        "warnings": warnings,
    }
