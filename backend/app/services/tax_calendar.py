"""« Quelles échéances fiscales arrivent, et combien ? » : dates légales et montants que les comptes permettent de calculer. Ne modifie rien.

Sources : service-public.gouv.fr F23575 (IS, acomptes et liasse), F23547 (CFE), A19171 (fin du régime simplifié de TVA) ; calendrier
fiscal des professionnels d'impots.gouv.fr. Un montant inconnu vaut None : il n'est jamais estimé.
"""
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import AnnualLegalFile, Company, FiscalYear, JournalEntry
from .accounting import account_totals
from .annual_legal import add_months
from .sepa import _easter
from .tax_forms import compute_all_tax_forms
from .tax_rules import year_share
from .tva import SIMPLIFIED_VAT_END, normal_vat_rate, vat_is_annual, vat_regime, vat_territory
from .vat_due import vat_due

MAX_DAYS = 400
NOT_COVERED = [
    "DSN et cotisations sociales (net-entreprises)",
    "taxe sur les salaires, DAS2, IFU",
    "taxe foncière, taxe sur les véhicules, taxes propres à une activité",
    "reports ou délais accordés au dossier",
]


def is_working_day(day: date) -> bool:
    easter = _easter(day.year)
    fixed = {(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)}
    moving = {easter + timedelta(days=n) for n in (1, 39, 50)}
    return day.weekday() < 5 and (day.month, day.day) not in fixed and day not in moving


def next_working_day(day: date) -> date:
    while not is_working_day(day):
        day += timedelta(days=1)
    return day


def _early_may(year: int) -> date:
    """Deuxième jour ouvré après le 1er mai."""
    first = next_working_day(date(year, 5, 2))
    return next_working_day(first + timedelta(days=1))


def _is_calendar(end: date) -> bool:
    return (end.month, end.day) == (12, 31)


def _filing_day(end: date) -> date:
    """Dépôt de la liasse d'une société à l'IS, sans les quinze jours de la télétransmission."""
    if _is_calendar(end):
        return _early_may(end.year + 1)
    return add_months(end.replace(day=1), 4) - timedelta(days=1)


def _instalment_days(end: date) -> List[date]:
    """Les quatre acomptes d'IS d'un exercice, d'après sa date de clôture (F23575)."""
    y, key = end.year, (end.month, end.day)
    if (2, 20) <= key <= (5, 19):
        months = [(y - 1, 6), (y - 1, 9), (y - 1, 12), (y, 3)]
    elif (5, 20) <= key <= (8, 19):
        months = [(y - 1, 9), (y - 1, 12), (y, 3), (y, 6)]
    elif (8, 20) <= key <= (11, 19):
        months = [(y - 1, 12), (y, 3), (y, 6), (y, 9)]
    else:
        y = y if end.month >= 11 else y - 1
        months = [(y, 3), (y, 6), (y, 9), (y, 12)]
    return [date(year, month, 15) for year, month in months]


class _Calendar:
    def __init__(self, db: Session, company: Company, start: date, end: date):
        self.db, self.company, self.start, self.end = db, company, start, end
        self.rows: List[dict] = []
        self.points: List[dict] = []
        self.years = (
            db.query(FiscalYear).filter(FiscalYear.company_id == company.id).order_by(FiscalYear.start_date).all()
        )
        self._forms: Dict[int, Optional[dict]] = {}
        # Exercices pas encore ouverts dans ZLCompta mais dont une échéance tombe dans la fenêtre
        self.all_years = list(self.years)
        while self.all_years and self.all_years[-1].end_date < end:
            opening = self.all_years[-1].end_date + timedelta(days=1)
            closing = add_months(opening, 12) - timedelta(days=1)
            self.all_years.append(SimpleNamespace(id=None, start_date=opening, end_date=closing, is_closed=False, label=f"Exercice clos le {closing:%d/%m/%Y}"))

    # --- outils ---
    def add(self, code: str, form: str, label: str, day: date, amount: Optional[float], basis: str, until: Optional[date] = None, provisional: bool = False, **more) -> None:
        if (until or day) < self.start or day > self.end:
            return
        self.rows.append({
            "code": code, "formulaire": form, "libelle": label, "date": str(day), "date_max": str(until) if until else None,
            "montant": None if amount is None else round(float(amount), 2), "provisoire": provisional, "base": basis, **more,
        })

    def in_window(self, first: date, last: Optional[date] = None) -> bool:
        return (last or first) >= self.start and first <= self.end

    def forms(self, fy) -> Optional[dict]:
        """Formulaires calculés d'un exercice, ou None s'il n'a aucun produit ni charge ici."""
        if fy.id is None:
            return None
        if fy.id not in self._forms:
            kept = any(num[:1] in ("6", "7") for num in account_totals(self.db, self.company.id, fy.id))
            self._forms[fy.id] = {f["code"]: f for f in compute_all_tax_forms(self.db, self.company.id, fy.id)["forms"]} if kept else None
        return self._forms[fy.id]

    def before(self, fy, rank: int):
        """Le rang-ième exercice qui précède celui-ci, ou None."""
        earlier = [y for y in self.all_years if y.end_date < fy.start_date]
        return earlier[-rank] if len(earlier) >= rank else None

    # --- impôt sur les sociétés ---
    def yearly_tax(self, fy) -> Optional[float]:
        """IS d'un exercice, ramené à douze mois : la base des acomptes."""
        forms = self.forms(fy) if fy is not None else None
        if forms is None:
            return None
        lines = {l["code"]: l["value"] for l in forms["2571-SD"]["lines"]}
        return lines["IS-REF"] / year_share(fy.start_date, fy.end_date)

    def corporate_tax(self) -> None:
        for fy in self.all_years:
            created = self.company.creation_date
            if not (created and created >= fy.start_date):  # premier exercice : aucun acompte
                self.instalments(fy)
            due = add_months(fy.end_date.replace(day=1), 5 if _is_calendar(fy.end_date) else 4).replace(day=15)
            due = next_working_day(due)
            if self.in_window(due):
                forms = self.forms(fy)
                refund = forms["2572-SD"]["cells"]["12"] if forms else 0
                basis = "IS calculé moins crédits d'impôt et acomptes notés dans les retraitements fiscaux : vérifier qu'ils y sont tous" if forms else "Exercice non tenu dans ZLCompta"
                self.add("IS_SOLDE", "2572-SD", f"Solde d'IS de l'exercice clos le {fy.end_date:%d/%m/%Y}", due, forms["2572-SD"]["amount_due"] if forms else None,
                         basis + (f" ; {refund:.2f} € à restituer ou à imputer" if refund else ""),
                         provisional=not fy.is_closed)

    def instalments(self, fy) -> None:
        paid = 0.0
        for rank, legal in enumerate(_instalment_days(fy.end_date), start=1):
            if legal < fy.start_date:
                continue
            day = next_working_day(legal)
            previous, older = self.before(fy, 1), self.before(fy, 2)
            # Tant que la liasse du dernier exercice n'est pas due, l'acompte suit l'exercice d'avant ; le suivant rattrape l'écart
            reference = previous if previous is not None and _filing_day(previous.end_date) <= legal else older
            tax = self.yearly_tax(reference)
            closing = reference.end_date if reference is not None else add_months(fy.start_date, -12 if previous is None or _filing_day(fy.start_date - timedelta(days=1)) <= legal else -24) + timedelta(days=364)
            basis = f"IS de l'exercice clos le {closing:%d/%m/%Y}"
            if tax is None:
                amount, paid = None, None
                basis += ", non tenu dans ZLCompta : à lire sur le relevé 2572"
            elif tax < 3000:
                amount, basis = 0.0, basis + f" ({tax:.2f} €) inférieur à 3 000 € : dispense d'acompte"
            elif paid is None and rank == 2:
                amount = None
                basis += f" : {tax / 2:.2f} € moins le premier acompte versé, inconnu ici"
            elif paid is None:
                amount = float(round(tax / 4))
                basis += f" : {tax:.2f} € / 4, si le deuxième acompte a bien régularisé le premier"
            else:
                amount = float(round(max(0.0, tax / 4 * rank - paid)))
                basis += f" : {tax:.2f} €, dont {rank}/4 moins les acomptes précédents calculés ({paid:.0f} €)"
                paid += amount
            self.add("IS_ACOMPTE", "2571-SD", f"Acompte d'IS n° {rank} de l'exercice clos le {fy.end_date:%d/%m/%Y}", day, amount, basis,
                     provisional=amount is not None and not reference.is_closed)

    # --- déclarations annuelles ---
    def yearly_returns(self) -> None:
        is_company = (self.company.tax_system or "IS").upper() == "IS"
        for fy in self.all_years:
            day = _filing_day(fy.end_date) if is_company else _early_may(fy.end_date.year + 1)
            self.add("LIASSE", "2065-SD" if is_company else "Liasse IR", f"Liasse fiscale de l'exercice clos le {fy.end_date:%d/%m/%Y}", day, None,
                     "Quinze jours de plus en télétransmission", until=day + timedelta(days=15))
            may = _early_may(fy.end_date.year + 1)
            autumn = [next_working_day(date(fy.end_date.year + 1, month, 15)) for month in (6, 9)]
            if not any(self.in_window(d, d + timedelta(days=15)) for d in (may, *autumn)):
                continue
            forms = self.forms(fy)
            if not forms:
                continue
            cvae = {l["code"]: l["value"] for l in forms["1329-DEF"]["lines"]}
            if cvae["CA"] > 152_500 and self.company.tax_regime != "SCI":
                self.add("CVAE_DECLARATION", "1330-CVAE-SD", f"Déclaration de valeur ajoutée {fy.end_date.year}", may, None,
                         "Chiffre d'affaires supérieur à 152 500 €", until=may + timedelta(days=15))
            if cvae["TOTAL"] > 0:
                self.add("CVAE_SOLDE", "1329-DEF-SD", f"CVAE {fy.end_date.year}, à diminuer des acomptes déjà versés", may, cvae["TOTAL"],
                         "CVAE calculée sur la valeur ajoutée de l'exercice", provisional=not fy.is_closed)
            for day in autumn if cvae["AC-50"] > 0 else ():
                self.add("CVAE_ACOMPTE", "1329-AC-SD", f"Acompte de CVAE {fy.end_date.year + 1}", day, cvae["AC-50"],
                         f"La moitié de la CVAE {fy.end_date.year}", provisional=not fy.is_closed)

    def business_property_tax(self) -> None:
        for year in range(self.start.year, self.end.year + 1):
            if self.company.creation_date and self.company.creation_date.year >= year:
                continue  # pas de CFE l'année de la création
            booked = sum(
                t["debit"] - t["credit"] for fy in self.years if fy.end_date.year == year - 1
                for num, t in account_totals(self.db, self.company.id, fy.id).items() if num.startswith("63511")
            )
            basis = "Avis d'imposition dans l'espace professionnel impots.gouv.fr"
            if booked > 0:
                basis += f" ; {booked:.2f} € comptabilisés au 63511 en {year - 1}"
            self.add("CFE_SOLDE", "Avis de CFE", f"CFE {year}", next_working_day(date(year, 12, 15)), None, basis)
            if booked > 3000 or not booked:
                self.add("CFE_ACOMPTE", "Avis de CFE", f"Acompte de CFE {year}, seulement si la CFE {year - 1} dépassait 3 000 €", next_working_day(date(year, 6, 15)), None, basis)

    # --- TVA ---
    def vat(self) -> None:
        regime = (self.company.tva_regime or "").upper()
        if regime.startswith("FRANCHISE") or vat_territory(self.company) == "SANS_TVA" or normal_vat_rate(self.company) == 0.0:
            return
        if regime.startswith("CA12"):
            self.simplified_vat()
        month = add_months(self.start.replace(day=1), -1)
        while add_months(month, 1).replace(day=15) <= self.end:
            closing = add_months(month, 1) - timedelta(days=1)
            # Sans exercice à cette date, l'année civile
            fy = next((y for y in self.all_years if y.start_date <= closing <= y.end_date), SimpleNamespace(start_date=date(closing.year, 1, 1)))
            quarterly = "TRIM" in vat_regime(self.company, fy)
            if not vat_is_annual(self.company, fy) and (not quarterly or month.month % 3 == 0):
                self.vat_period(month, f"T{month.month // 3}" if quarterly else f"{month:%Y-%m}")
            month = add_months(month, 1)

    def vat_period(self, month: date, code: str) -> None:
        first, last = add_months(month, 1).replace(day=15), add_months(month, 1).replace(day=24)
        if not self.in_window(first, last):
            return
        closing = add_months(month, 1) - timedelta(days=1)
        fy = next((y for y in self.years if y.start_date <= closing <= y.end_date), None)
        label = f"TVA {code}"
        basis = "Date exacte entre le 15 et le 24, indiquée dans l'espace professionnel impots.gouv.fr"
        if fy is None or month > self.start:
            self.add("TVA", "3310-CA3-SD", label, first, None, basis + " ; période à venir", until=last)
            return
        opening = add_months(closing.replace(day=1), -2) if code.startswith("T") else month
        booked = self.db.query(JournalEntry.id).filter(
            JournalEntry.company_id == self.company.id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.ecriture_date >= opening, JournalEntry.ecriture_date <= closing).first()
        if not booked:  # zéro serait faux : la période n'est pas encore tenue
            self.add("TVA", "3310-CA3-SD", label, first, None, basis + " ; aucune écriture sur la période", until=last)
            return
        vat = vat_due(self.db, self.company.id, fy.id, code, today=self.start)
        self.points += [p for p in vat["points_a_regler"] if p["code"] == "SEUIL_TRIMESTRIEL_DEPASSE" and not any(q["code"] == p["code"] for q in self.points)]
        if any(p["code"] == "TRIMESTRE_SUR_DEUX_EXERCICES" for p in vat["points_a_regler"]):
            self.add("TVA", "3310-CA3-SD", label, first, None, basis + " ; trimestre à cheval sur deux exercices, à additionner", until=last)
            return
        other = vat["autre_exigibilite"]
        self.add("TVA", "3310-CA3-SD", label, first, vat["a_payer"], basis, until=last, provisional=closing >= self.start,
                 credit_a_reporter=vat["credit_a_reporter"], autre_montant=other["a_payer"] if other else None)

    def simplified_vat(self) -> None:
        switch = next((after for before, after in zip(self.all_years, self.all_years[1:]) if before.start_date < SIMPLIFIED_VAT_END <= after.start_date), None)
        if switch and switch.start_date <= self.end and self.start <= switch.end_date:
            rhythm = "trimestrielle" if "TRIM" in vat_regime(self.company, switch) else "mensuelle"
            self.points.append({"code": "PASSAGE_CA3", "libelle": f"La CA12 est supprimée : le dossier passe automatiquement en CA3 {rhythm} à compter de l'exercice ouvert le "
                                f"{switch.start_date:%d/%m/%Y}. Les exercices ouverts avant 2027 restent en CA12, même déclarés en retard."})
        for fy in self.all_years:
            if not vat_is_annual(self.company, fy):
                continue
            day = _early_may(fy.end_date.year + 1) if _is_calendar(fy.end_date) else _filing_day(fy.end_date)
            if self.in_window(day):
                amount = vat_due(self.db, self.company.id, fy.id, "ANNUEL", today=self.start)["a_payer"] if fy.id else None
                self.add("TVA", "3517-S-SD (CA12)", f"TVA annuelle de l'exercice clos le {fy.end_date:%d/%m/%Y}", day, amount,
                         "Déclaration annuelle, acomptes comptabilisés déduits", provisional=not fy.is_closed)
            for year in (fy.start_date.year, fy.end_date.year):
                for month, share in ((7, 55), (12, 40)):
                    first = date(year, month, 15)
                    if first >= date(2027, 12, 1):
                        continue  # aucun acompte en décembre 2027, quel que soit l'exercice (A19171)
                    if fy.start_date <= first <= fy.end_date and not any(r["code"] == "TVA_ACOMPTE" and r["date"] == str(first) for r in self.rows):
                        self.add("TVA_ACOMPTE", "3514-SD", f"Acompte de TVA de {'juillet' if month == 7 else 'décembre'} {year}", first, None,
                                 f"{share} % de la TVA de l'exercice précédent avant déduction de la TVA sur immobilisations ; aucun acompte sous 1 000 €", until=date(year, month, 24))

    def dividends(self) -> None:
        paid = self.db.query(AnnualLegalFile.dividends_paid_on, AnnualLegalFile.dividends).filter(
            AnnualLegalFile.company_id == self.company.id, AnnualLegalFile.dividends_paid_on.is_not(None))
        for day, amount in paid:
            due = add_months(day.replace(day=1), 1).replace(day=15)
            self.add("DIVIDENDES", "2777-SD", f"Prélèvements sur les dividendes versés le {day:%d/%m/%Y}", due, None,
                     f"{amount:.2f} € distribués : montant selon la situation de chaque associé")


def tax_deadlines(db: Session, company_id: int, start: Optional[date] = None, days: int = 90) -> dict:
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    if not 1 <= days <= MAX_DAYS:
        raise HTTPException(status_code=400, detail=f"Le nombre de jours doit être compris entre 1 et {MAX_DAYS}.")
    start = start or date.today()
    calendar = _Calendar(db, company, start, start + timedelta(days=days))
    steps: List[Callable[[], None]] = [calendar.yearly_returns, calendar.business_property_tax, calendar.vat, calendar.dividends]
    if (company.tax_system or "IS").upper() == "IS":
        steps.insert(0, calendar.corporate_tax)
    for step in steps:
        step()
    rows = sorted(calendar.rows, key=lambda r: (r["date"], r["code"]))
    if not calendar.years:
        calendar.points.append({"code": "AUCUN_EXERCICE", "libelle": "Aucun exercice dans ce dossier : seules les échéances sans lien avec un exercice sont données."})
    unknown = [r["libelle"] for r in rows if r["montant"] is None and r["code"] not in ("LIASSE", "CVAE_DECLARATION")]
    if unknown:
        calendar.points.append({"code": "MONTANTS_A_PRECISER", "libelle": "Montants que les comptes ne donnent pas.", "echeances": unknown})
    return {
        "du": str(calendar.start), "au": str(calendar.end), "regime_fiscal": company.tax_system, "regime_tva": company.tva_regime,
        "echeances": rows, "total_connu": round(sum(r["montant"] or 0.0 for r in rows), 2),
        "points_a_regler": calendar.points, "non_couvertes": NOT_COVERED,
    }
