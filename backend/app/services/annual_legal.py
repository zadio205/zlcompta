"""
Juridique annuel : approbation des comptes, affectation du résultat et dépôt au greffe.

Règles suivies, selon la forme de la société (code de commerce, sauf mention) :
- approbation dans les six mois de la clôture : SARL (L223-26), EURL (L223-31), SASU (L227-9), SA (L225-100), SNC (L221-7).
  Pour une SAS à plusieurs associés, les statuts fixent le délai ; une société civile rend compte une fois par an
  (art. 1856 du code civil) ;
- dépôt au greffe dans le mois de l'approbation, deux mois par voie électronique (L232-21 à L232-23). Une société civile ne
  dépose rien ; une SNC seulement si tous ses associés sont des SARL ou des sociétés par actions ;
- confidentialité et publication simplifiée (L232-25), dispense de rapport de gestion (L232-1, IV) : selon la taille ;
- dividendes payés dans les neuf mois de la clôture (L232-13).

Rien n'est supposé : une réponse qui manque est signalée, et bloque l'approbation quand la loi l'exige dans le procès-verbal.
"""
import calendar
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..database import take_write_lock
from ..models import AnnualLegalFile, Company, FiscalYear
from .accounting import compute_financial_statements
from .cabinet import company_associates
from .closing import allocate_result, allocation_entry, balance_by_auxiliary, plan_allocation
from .paf import append_audit_block

SARL_FORMS = {"SARL", "EURL", "SELARL"}
SAS_FORMS = {"SAS", "SASU", "SELAS"}
SA_FORMS = {"SA", "SCA"}
CIVIL_FORMS = {"SCI", "SCP", "SCM"}
SOLE_FORMS = {"EURL", "SASU"}
SUPPORTED_FORMS = SARL_FORMS | SAS_FORMS | SA_FORMS | CIVIL_FORMS | {"SNC"}
FORM_NAMES = {
    "SARL": "société à responsabilité limitée",
    "EURL": "société à responsabilité limitée à associé unique",
    "SELARL": "société d'exercice libéral à responsabilité limitée",
    "SAS": "société par actions simplifiée",
    "SASU": "société par actions simplifiée unipersonnelle",
    "SELAS": "société d'exercice libéral par actions simplifiée",
    "SA": "société anonyme",
    "SCA": "société en commandite par actions",
    "SNC": "société en nom collectif",
    "SCI": "société civile immobilière",
    "SCP": "société civile professionnelle",
    "SCM": "société civile de moyens",
}

SIZES = ("MICRO", "PETITE", "MOYENNE", "GRANDE")
SIZE_LABELS = {"MICRO": "Micro-entreprise", "PETITE": "Petite entreprise", "MOYENNE": "Moyenne entreprise", "GRANDE": "Grande entreprise"}
# Total du bilan, chiffre d'affaires, effectif : ne pas en dépasser deux sur trois (décret 2024-152, exercices ouverts dès 2024)
_THRESHOLDS = {"MICRO": (450_000, 900_000, 10), "PETITE": (7_500_000, 15_000_000, 50), "MOYENNE": (25_000_000, 50_000_000, 250)}
_THRESHOLDS_BEFORE_2024 = {"MICRO": (350_000, 700_000, 10), "PETITE": (6_000_000, 12_000_000, 50), "MOYENNE": (20_000_000, 40_000_000, 250)}

PUBLICATIONS = {
    "PUBLIC": "Comptes publics",
    "CONFIDENTIEL": "Comptes annuels confidentiels (micro-entreprise)",
    "RESULTAT": "Compte de résultat confidentiel (petite entreprise)",
    "SIMPLIFIEE": "Bilan et annexe simplifiés (moyenne entreprise)",
}
PRESENT, REPRESENTED, ABSENT = "PRESENT", "REPRESENTE", "ABSENT"
BLOCKING, WARNING, INFO = "BLOQUANT", "ATTENTION", "INFO"

# Modifiables une fois les comptes approuvés ; le reste figure dans le procès-verbal
_AFTER_APPROVAL = {"dividends_paid_on", "filing_required", "publication", "filed_on", "filing_reference", "headcount", "relief_excluded", "in_group"}
_JSON_FIELDS = {"prior_dividends": "prior_dividends_json", "attendance": "attendance_json", "votes": "votes_json"}


_IDENTITY = (
    "name", "siren", "legal_form", "address", "postal_code", "city", "rcs_city", "capital_social", "director_name", "associates_json",
    "tax_system", "ape_code", "creation_date",
)


def add_months(day: date, months: int) -> date:
    """Même quantième, ou dernier jour du mois s'il n'existe pas : jamais plus tard que le délai légal."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def company_size(balance_total: float, turnover: float, headcount: Optional[int], opened_on: date) -> Optional[str]:
    """Catégorie de l'entreprise, ou None si l'effectif, inconnu, peut la changer."""
    for size, limits in (_THRESHOLDS if opened_on >= date(2024, 1, 1) else _THRESHOLDS_BEFORE_2024).items():
        met = (balance_total <= limits[0]) + (turnover <= limits[1])
        if met + (headcount is not None and headcount <= limits[2]) >= 2:
            return size
        if met == 1 and headcount is None:
            return None
    return "GRANDE"


def lasting_size(sizes: List[Optional[str]]) -> Optional[str]:
    """Catégorie retenue pour le dernier exercice, d'après celles de chaque exercice, du plus ancien au plus récent.

    Franchir un seuil, dans un sens ou dans l'autre, ne compte qu'après deux exercices de suite (L123-16 et L123-16-1).
    """
    if not sizes or None in sizes:
        return None
    ranks = [SIZES.index(size) for size in sizes]
    kept = ranks[0]
    for before, now in zip(ranks, ranks[1:]):
        kept = max(min(before, now), min(kept, max(before, now)))
    return SIZES[kept]


def _normalized(name: str) -> tuple:
    return tuple(sorted(name.replace("-", " ").casefold().split()))


class LegalCase:
    """Un exercice, sa société et son dossier d'approbation, lus une seule fois."""

    def __init__(self, db: Session, company_id: int, fiscal_year_id: int):
        self.db = db
        company = db.query(Company).filter(Company.id == company_id).first()
        self.fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
        if not company or not self.fy:
            raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")
        self.file = _find(db, company_id, fiscal_year_id) or _blank(company_id, fiscal_year_id)
        self.identity = {name: getattr(company, name) for name in _IDENTITY}
        self.identity["creation_date"] = company.creation_date.isoformat() if company.creation_date else None
        if self.file.approved_at:
            self.identity.update(json.loads(self.file.snapshot_json))
        self.company = SimpleNamespace(id=company.id, **self.identity)
        self.company.creation_date = date.fromisoformat(self.identity["creation_date"]) if self.identity["creation_date"] else None
        self.form = (self.company.legal_form or "").strip().upper()
        if self.form not in SUPPORTED_FORMS:
            raise HTTPException(
                status_code=422,
                detail=f"Le juridique annuel concerne les sociétés. Forme juridique du dossier : {self.company.legal_form or 'non renseignée'}.",
            )
        self.prior_dividends: Dict[str, float] = json.loads(self.file.prior_dividends_json)
        self.attendance: Dict[str, dict] = json.loads(self.file.attendance_json)
        self.votes: Dict[str, dict] = json.loads(self.file.votes_json)

        self.associates = [a for a in company_associates(self.company) if str(a.get("name") or "").strip()]
        self.shares = [_shares(a) for a in self.associates]
        holds_all = len(self.associates) == 1 and float(self.associates[0].get("shares_pct") or 0) >= 99.99
        self.sole = self.form in SOLE_FORMS or (self.form in (SARL_FORMS | SAS_FORMS) and holds_all)
        self.director = (self.company.director_name or "").strip()
        owner = str(self.associates[0]["name"]) if len(self.associates) == 1 else ""
        self.sole_is_manager = self.sole and bool(owner) and _normalized(owner) == _normalized(self.director)
        self.is_tax = (self.company.tax_system or "IS").upper() == "IS"
        self.civil = self.form in CIVIL_FORMS
        # Conventions entre la société et ses dirigeants ou associés : L223-19, L227-10, L225-38
        self.has_agreements = self.form in SARL_FORMS | SAS_FORMS | SA_FORMS
        self.approved = self.file.approved_at is not None
        self._load_figures()

    def _load_figures(self) -> None:
        stmts = compute_financial_statements(self.db, self.company.id, self.fy.id)
        passif, income = stmts["bilan"]["passif"], stmts["compte_de_resultat"]
        self.figures = {
            "resultat_net": income["resultat_net"],
            "resultat_exploitation": income["resultat_exploitation"],
            "chiffre_affaires": income["chiffre_affaires"],
            "total_bilan": stmts["bilan"]["actif"]["total_actif"],
            "capitaux_propres": passif["total_capitaux_propres"],
        }
        earlier = (
            self.db.query(FiscalYear)
            .filter(FiscalYear.company_id == self.company.id, FiscalYear.end_date < self.fy.start_date)
            .order_by(FiscalYear.end_date.desc())
            .all()
        )
        self.previous_figures = self._figures_of(earlier[0]) if earlier else None
        self._load_size(earlier)
        balances = balance_by_auxiliary(self.db, self.fy.id)

        def credit_of(prefix: str) -> float:
            return round(-sum(v["net"] for (num, _aux), v in balances.items() if num.startswith(prefix)), 2)

        # Hors résultat de l'exercice, que rien ne porte encore en 12 : un solde vient d'une année antérieure
        self.unallocated = credit_of("12")
        self.plan, self.plan_error = None, ""
        try:
            self.plan = plan_allocation(
                self.figures["resultat_net"], self.form, self.company.capital_social, credit_of, self.file.dividends, self.file.other_reserves
            )
        except HTTPException as exc:
            self.plan_error = exc.detail

    def _figures_of(self, fy: FiscalYear) -> Optional[dict]:
        """Chiffres d'un exercice antérieur, ou None s'il n'est pas tenu dans ZLCompta."""
        stmts = compute_financial_statements(self.db, self.company.id, fy.id)
        income, total = stmts["compte_de_resultat"], stmts["bilan"]["actif"]["total_actif"]
        if not total and not income["chiffre_affaires"]:
            return None
        return {
            "resultat_net": income["resultat_net"],
            "resultat_exploitation": income["resultat_exploitation"],
            "chiffre_affaires": income["chiffre_affaires"],
            "total_bilan": total,
            "capitaux_propres": stmts["bilan"]["passif"]["total_capitaux_propres"],
        }

    def _load_size(self, earlier: List[FiscalYear]) -> None:
        """Remonte les exercices jusqu'à deux années de suite dans la même catégorie : ce qui précède n'y change plus rien."""
        def size_of(figures: dict, fy: FiscalYear, headcount: Optional[int]) -> Optional[str]:
            return company_size(figures["total_bilan"], figures["chiffre_affaires"], headcount, fy.start_date)

        self.year_size = size_of(self.figures, self.fy, self.file.headcount)
        sizes, figures = [self.year_size], self.previous_figures
        for position, fy in enumerate(earlier):
            if position:
                figures = self._figures_of(fy)
            if figures is None or sizes[0] is None:
                break
            file = _find(self.db, self.company.id, fy.id)
            headcount = file.headcount if file and file.headcount is not None else self.file.headcount
            sizes.insert(0, size_of(figures, fy, headcount))
            if sizes[0] == sizes[1]:
                break
        self.size = lasting_size(sizes)
        created = self.company.creation_date
        self.size_history_missing = len(sizes) == 1 and not (created and created >= self.fy.start_date)

    # --- Règles propres à la société ---
    @property
    def files_accounts(self) -> Optional[bool]:
        """Dépôt au greffe obligatoire ? None pour une SNC tant que la nature de ses associés n'est pas indiquée."""
        if self.civil:
            return False
        return self.file.filing_required if self.form == "SNC" else True

    @property
    def report_required(self) -> Optional[bool]:
        """Rapport de gestion obligatoire ? None si la taille reste à déterminer."""
        if self.civil or self.file.relief_excluded:
            return True
        return None if self.size is None else self.size not in ("MICRO", "PETITE")

    @property
    def allowed_publications(self) -> List[str]:
        out = ["PUBLIC"]
        if self.file.relief_excluded or self.size is None:
            return out
        if self.size == "MICRO":
            out.append("CONFIDENTIEL")
        if self.size in ("MICRO", "PETITE") and not self.file.in_group:
            out.append("RESULTAT")
        if self.size == "MOYENNE" and not self.file.in_group:
            out.append("SIMPLIFIEE")
        return out

    @property
    def dividend_years(self) -> List[str]:
        """Années des trois exercices précédents, dont le procès-verbal rappelle les dividendes (art. 243 bis du CGI)."""
        if not self.is_tax:
            return []
        created = self.company.creation_date
        years = [add_months(self.fy.end_date, -12 * n) for n in (1, 2, 3)]
        return [str(y.year) for y in years if not created or y >= created]

    @property
    def place(self) -> str:
        seat = " ".join(p for p in (self.company.address, self.company.postal_code, self.company.city) if p)
        return self.file.meeting_place.strip() or seat

    @property
    def chair(self) -> str:
        return self.file.chair_name.strip() or self.director

    def attendance_of(self, index: int) -> dict:
        return {"status": PRESENT, "proxy": "", **self.attendance.get(self.associates[index]["name"], {})}

    def vote(self, code: str) -> dict:
        """Résultat d'une résolution, en parts ou actions des associés présents ou représentés."""
        cast = {"against": 0, "abstain": 0, "excluded": 0, **self.votes.get(code, {})}
        total = sum(self.shares) - cast["excluded"]
        attending = sum(s for i, s in enumerate(self.shares) if self.attendance_of(i)["status"] != ABSENT) - cast["excluded"]
        in_favour = attending - cast["against"] - cast["abstain"]
        if in_favour < 0:
            return {**cast, "in_favour": 0, "total": total, "adopted": False, "unanimous": False, "error": "Plus de voix que de parts présentes."}
        if self.form in SARL_FORMS and not self.file.second_consultation:
            adopted = in_favour * 2 > total  # L223-29 : plus de la moitié de toutes les parts, pas seulement des présentes
        else:
            adopted = in_favour > cast["against"]
        return {**cast, "in_favour": in_favour, "total": total, "adopted": adopted, "unanimous": attending == in_favour == total, "error": ""}

    @property
    def quorum_reached(self) -> bool:
        """Un cinquième des actions sur première convocation d'une SA (L225-98)."""
        if self.form not in SA_FORMS or self.file.second_consultation:
            return True
        present = sum(s for i, s in enumerate(self.shares) if self.attendance_of(i)["status"] != ABSENT)
        return present * 5 >= sum(self.shares)


def _shares(associate: dict) -> int:
    try:
        return max(0, int(associate.get("shares_count") or 0))
    except (TypeError, ValueError):
        return 0


def _find(db: Session, company_id: int, fiscal_year_id: int) -> Optional[AnnualLegalFile]:
    return (
        db.query(AnnualLegalFile)
        .filter(AnnualLegalFile.company_id == company_id, AnnualLegalFile.fiscal_year_id == fiscal_year_id)
        .populate_existing()
        .first()
    )


def _blank(company_id: int, fiscal_year_id: int) -> AnnualLegalFile:
    """Dossier neuf, avec les valeurs par défaut des colonnes, sans l'enregistrer."""
    row = AnnualLegalFile(company_id=company_id, fiscal_year_id=fiscal_year_id)
    for column in AnnualLegalFile.__table__.columns:
        if column.default is not None and getattr(row, column.name) is None:
            setattr(row, column.name, column.default.arg)
    return row


# --- Échéances ---
def deadlines(case: LegalCase, today: Optional[date] = None) -> List[dict]:
    return _deadlines(
        case.file, case.fy, case.form, case.sole, case.files_accounts, today or date.today(),
        low_equity=_equity_below_half(case),
    )


def _deadlines(file: AnnualLegalFile, fy: FiscalYear, form: str, sole: bool, files_accounts: Optional[bool], today: date, low_equity: bool = False) -> List[dict]:
    approved_on = file.meeting_date if file.approved_at else None
    limit = add_months(fy.end_date, 6)
    out = []

    def add(code: str, label: str, due: date, done: Optional[date], basis: str, tracked: bool = True) -> None:
        state = "FAIT" if done else "SUIVI" if not tracked else "RETARD" if due < today else "PROCHE" if due <= today + timedelta(days=30) else "A_VENIR"
        out.append({"code": code, "label": label, "due": str(due), "done": str(done) if done else None, "late": bool(done and done > due), "state": state, "basis": basis})

    if not sole:
        due = (file.meeting_date or limit) - timedelta(days=15)
        basis = "Quinze jours au moins avant l'assemblée, davantage si les statuts le prévoient"
        if form == "SNC":
            basis = "Comptes, rapport et résolutions envoyés quinze jours au moins avant l'assemblée (R221-7)"
        add("CONVOCATION", "Convocation des associés", due, file.convocation_date or approved_on, basis)
    if form in CIVIL_FORMS:
        basis = "Une fois par an (art. 1856 du code civil) ; six mois selon l'usage, sauf autre délai des statuts"
    elif form in SAS_FORMS and not sole:
        basis = "Délai fixé par les statuts ; six mois selon l'usage"
    else:
        basis = "Six mois après la clôture, sauf prorogation accordée par le président du tribunal"
    add("APPROBATION", "Approbation des comptes", limit, approved_on, basis)
    if files_accounts:
        reference = file.meeting_date or limit
        add("DEPOT", "Dépôt des comptes au greffe", add_months(reference, 2), file.filed_on, f"Deux mois après l'approbation en ligne ; un mois seulement sur papier ({add_months(reference, 1):%d/%m/%Y})")
    if file.dividends > 0:
        add("DIVIDENDES", "Paiement des dividendes", add_months(fy.end_date, 9), file.dividends_paid_on, "Neuf mois après la clôture (L232-13)")
        if file.dividends_paid_on:
            next_month = add_months(file.dividends_paid_on.replace(day=1), 1)
            add("2777", "Déclaration 2777 et paiement des prélèvements", next_month.replace(day=15), None, "Le 15 du mois qui suit le paiement des dividendes, si un associé y est soumis", tracked=False)
    if low_equity:
        add("CAPITAUX", "Décision sur la poursuite de l'activité", add_months(file.meeting_date or limit, 4), None, "Quatre mois après l'approbation, si les capitaux propres sont inférieurs à la moitié du capital (L223-42, L225-248)", tracked=False)
    return out


def _equity_below_half(case: LegalCase) -> bool:
    capital = float(case.company.capital_social or 0)
    return case.form in SARL_FORMS | SAS_FORMS | SA_FORMS and capital > 0 and case.figures["capitaux_propres"] < capital / 2


# --- Contrôles ---
def checks(case: LegalCase, today: Optional[date] = None) -> List[dict]:
    """Ce qui empêche ou fragilise l'approbation."""
    file, out, today = case.file, [], today or date.today()

    def add(level: str, text: str) -> None:
        out.append({"level": level, "text": text})

    if not case.fy.is_closed:
        add(BLOCKING, "L'exercice n'est pas clôturé : ses chiffres peuvent encore changer. Les documents restent des projets.")
    if not file.meeting_date:
        add(BLOCKING, "Indiquez la date de la décision.")
    elif file.meeting_date <= case.fy.end_date:
        add(BLOCKING, "La décision doit être postérieure à la clôture de l'exercice.")
    elif file.meeting_date > today and not case.approved:
        add(BLOCKING, f"La décision est prévue le {file.meeting_date:%d/%m/%Y} : enregistrez l'approbation ce jour-là ou après.")
    if not case.director:
        add(BLOCKING, "Le dirigeant manque dans la fiche client.")
    if not case.associates:
        add(BLOCKING, "Les associés manquent dans la fiche client.")
    else:
        if case.form in SOLE_FORMS and len(case.associates) > 1:
            add(BLOCKING, f"Une {case.form} n'a qu'un associé, la fiche client en compte {len(case.associates)} : corrigez la forme juridique ou les associés.")
        total = round(sum(float(a.get("shares_pct") or 0) for a in case.associates), 2)
        if abs(total - 100) > 0.01:
            add(BLOCKING if not case.sole else WARNING, f"Les associés de la fiche client détiennent {total:g} % du capital : la liste doit être complète.")
        if not case.sole and not all(case.shares):
            add(BLOCKING, "Le nombre de parts d'un associé manque dans la fiche client : le vote ne peut pas être compté.")
    if case.plan_error:
        add(BLOCKING, case.plan_error)
    if case.has_agreements and not file.agreements_status:
        add(BLOCKING, "Dites s'il existe des conventions entre la société et ses dirigeants ou associés.")
    if file.agreements_status == "EXISTE" and not file.agreements_text.strip():
        add(BLOCKING, "Décrivez les conventions conclues avec les dirigeants ou associés.")
    if case.is_tax:
        if file.non_deductible_expenses is None:
            add(BLOCKING, "Indiquez les dépenses somptuaires de l'article 39-4 du CGI (0 s'il n'y en a pas).")
        elif file.non_deductible_expenses > 0 and file.non_deductible_tax is None:
            add(BLOCKING, "Indiquez l'impôt supporté en raison des dépenses de l'article 39-4 du CGI.")
        missing = [y for y in case.dividend_years if y not in case.prior_dividends]
        if missing:
            add(BLOCKING, f"Indiquez les dividendes distribués au titre de {', '.join(sorted(missing))} (0 s'il n'y en a pas eu).")
    if not case.sole and not file.debates.strip():
        add(BLOCKING, "Résumez les débats : le procès-verbal doit les mentionner.")
    if not case.sole and case.associates and all(case.shares):
        if not case.quorum_reached:
            add(BLOCKING, "Le quorum d'un cinquième des actions n'est pas atteint : une seconde convocation est nécessaire.")
        for code, title in resolution_titles(case):
            result = case.vote(code)
            if result["error"]:
                add(BLOCKING, f"« {title} » : {result['error'].lower()}")
            elif not result["adopted"]:
                hint = " Une seconde consultation se décide à la majorité des votes émis, sauf clause contraire." if case.form in SARL_FORMS and not file.second_consultation else ""
                add(BLOCKING if code in ("COMPTES", "AFFECTATION") else WARNING, f"« {title} » est rejetée avec ce vote.{hint}")
            elif not result["unanimous"] and case.form in CIVIL_FORMS | SAS_FORMS | {"SNC"}:
                default = "" if case.form in SAS_FORMS else " Sans clause, il faut l'unanimité de tous les associés."
                add(WARNING, f"« {title} » n'est pas votée à l'unanimité : vérifiez la majorité prévue par les statuts.{default}")
    if file.convocation_date and file.meeting_date and not case.sole and file.meeting_date - file.convocation_date < timedelta(days=15):
        risk = " Dans une SNC, la délibération peut être annulée (L221-7)." if case.form == "SNC" else ""
        add(WARNING, f"Moins de quinze jours séparent la convocation de l'assemblée.{risk}")
    if abs(case.unallocated) >= 0.01:
        add(WARNING, f"Un résultat antérieur de {_plain(abs(case.unallocated))} € attend encore son affectation au compte 12.")
    if case.report_required is None:
        add(WARNING, "Indiquez l'effectif : il décide de la taille de l'entreprise, donc du rapport de gestion et de la confidentialité.")
    elif case.size and case.year_size != case.size:
        add(WARNING, f"{SIZE_LABELS[case.year_size]} d'après les chiffres de cette année, mais {SIZE_LABELS[case.size].lower()} retenue : un changement de taille ne compte qu'après deux exercices de suite.")
    elif case.size and case.size_history_missing:
        add(INFO, f"{SIZE_LABELS[case.size]} d'après cette seule année : l'exercice précédent n'est pas dans ZLCompta. Un changement de taille ne compte qu'après deux exercices de suite.")
    if (case.company.ape_code or "").replace(".", "").upper().startswith("6420") and not file.relief_excluded:
        add(WARNING, "Le code APE est celui d'une holding : cochez l'exclusion si elle gère des titres de participation.")
    if _equity_below_half(case):
        add(WARNING, "Les capitaux propres sont inférieurs à la moitié du capital : les associés doivent aussi décider, dans les quatre mois, s'ils poursuivent l'activité. Cet acte n'est pas rédigé ici.")
    if case.sole_is_manager and case.files_accounts:
        add(INFO, "L'associé unique dirige la société : déposer l'inventaire et les comptes signés dans les six mois de la clôture vaut approbation.")
    return out


def filing_checks(case: LegalCase) -> List[dict]:
    """Ce qui empêche de constituer le dossier de dépôt, et ce qu'il faudra y joindre."""
    out = []
    if case.files_accounts is None:
        out.append({"level": BLOCKING, "text": "Dites si tous les associés de la SNC sont des SARL ou des sociétés par actions : le dépôt en dépend."})
    if not case.approved:
        out.append({"level": BLOCKING, "text": "Enregistrez d'abord l'approbation des comptes."})
    if case.file.publication not in case.allowed_publications:
        out.append({"level": BLOCKING, "text": f"« {PUBLICATIONS[case.file.publication]} » n'est pas ouvert à cette société : vérifiez sa taille, son effectif et son activité."})
    if case.file.publication == "SIMPLIFIEE":
        out.append({"level": INFO, "text": "Joignez le bilan et l'annexe en présentation simplifiée : ZLCompta n'édite que la version complète."})
    if case.file.auditor_name.strip():
        out.append({"level": INFO, "text": "Joignez le rapport du commissaire aux comptes."})
    return out


def _plain(value: float) -> str:
    return f"{value:,.2f}".replace(",", "\u00a0").replace(".", ",")


def resolution_titles(case: LegalCase) -> List[tuple]:
    out = [("COMPTES", "Approbation des comptes de l'exercice")]
    if not case.sole_is_manager:
        out.append(("QUITUS", "Quitus à la direction"))
    out.append(("AFFECTATION", "Affectation du résultat"))
    if case.has_agreements:
        out.append(("CONVENTIONS", "Conventions avec les dirigeants et associés"))
    out.append(("POUVOIRS", "Pouvoirs pour les formalités"))
    return out


# --- Écriture ---
def _booked(case: LegalCase) -> Optional[dict]:
    entry = allocation_entry(case.db, case.fy)
    if entry is None:
        return None
    booked: Dict[str, float] = {}
    for line in entry.lines:
        booked[line.account_num] = round(booked.get(line.account_num, 0.0) + line.credit - line.debit, 2)
    booked = {num: amt for num, amt in booked.items() if abs(amt) >= 0.01}
    same = case.plan is not None and booked == case.plan["amounts"] and entry.ecriture_date == case.file.meeting_date
    return {"ecriture_num": entry.ecriture_num, "date": str(entry.ecriture_date), "matches": same}


def state(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    from .annual_legal_docs import available_documents

    case = LegalCase(db, company_id, fiscal_year_id)
    file = case.file
    fields = {
        c.name: getattr(file, c.name)
        for c in AnnualLegalFile.__table__.columns
        if c.name not in ("id", "company_id", "fiscal_year_id", "snapshot_json", *_JSON_FIELDS.values())
    }
    return {
        "file": {**fields, "prior_dividends": case.prior_dividends, "attendance": case.attendance, "votes": case.votes},
        "legal_form": case.form,
        "sole": case.sole,
        "is_tax": case.is_tax,
        "has_agreements": case.has_agreements,
        "is_closed": case.fy.is_closed,
        "approved": case.approved,
        "director": case.director,
        "seat": case.place,
        "associates": [
            {"name": a["name"], "shares": s, "shares_pct": a.get("shares_pct") or 0, **case.attendance_of(i)}
            for i, (a, s) in enumerate(zip(case.associates, case.shares))
        ],
        "resolutions": [{"code": c, "title": t, **({} if case.sole else case.vote(c))} for c, t in resolution_titles(case)],
        "figures": case.figures,
        "plan": case.plan,
        "size": case.size,
        "size_label": SIZE_LABELS.get(case.size or "", "À déterminer"),
        "report_required": case.report_required,
        "files_accounts": case.files_accounts,
        "publications": [{"code": c, "label": PUBLICATIONS[c]} for c in case.allowed_publications],
        "dividend_years": case.dividend_years,
        "booked": _booked(case),
        "deadlines": deadlines(case),
        "checks": checks(case),
        "filing_checks": filing_checks(case) if case.files_accounts is not False else [],
        "documents": available_documents(case),
    }


def save(db: Session, company_id: int, fiscal_year_id: int, values: dict) -> None:
    take_write_lock(db, company_id)
    case = LegalCase(db, company_id, fiscal_year_id)
    row = case.file
    for key, column in _JSON_FIELDS.items():
        if key in values:
            values[column] = json.dumps(values.pop(key), sort_keys=True)
    changed = {}
    for key, value in values.items():
        current = getattr(row, key)
        if key in _JSON_FIELDS.values():
            current = json.dumps(json.loads(current), sort_keys=True)
        if value != current:
            changed[key] = value
    if case.approved and set(changed) - _AFTER_APPROVAL:
        raise HTTPException(status_code=409, detail="Les comptes sont approuvés : annulez l'approbation avant de modifier la décision.")
    for key, value in changed.items():
        setattr(row, key, value)
    if row.meeting_date:
        for name, day in (("dépôt", row.filed_on), ("paiement des dividendes", row.dividends_paid_on)):
            if day and day < row.meeting_date:
                raise HTTPException(status_code=400, detail=f"La date de {name} précède celle de la décision.")
    if row.filed_on and not case.approved:
        raise HTTPException(status_code=400, detail="Enregistrez l'approbation avant le dépôt.")
    db.add(row)
    db.commit()


def _require_accountant(actor_role: str) -> None:
    if actor_role != "EXPERT_COMPTABLE":
        raise HTTPException(status_code=403, detail="Seul l'expert-comptable enregistre l'approbation des comptes.")


def approve(db: Session, company_id: int, fiscal_year_id: int, approved: bool, actor_name: Optional[str], actor_role: str) -> None:
    """Enregistre l'approbation, ou l'annule tant que le résultat n'est ni affecté ni déposé."""
    _require_accountant(actor_role)
    take_write_lock(db, company_id)
    db.expire_all()
    case = LegalCase(db, company_id, fiscal_year_id)
    if case.approved == approved:
        return
    if approved:
        blocking = [c["text"] for c in checks(case) if c["level"] == BLOCKING]
        if blocking:
            raise HTTPException(status_code=400, detail=" ".join(blocking))
    elif case.file.filed_on:
        raise HTTPException(status_code=400, detail="Les comptes sont déposés : l'approbation ne peut plus être annulée.")
    elif allocation_entry(db, case.fy):
        raise HTTPException(status_code=400, detail="Le résultat est déjà affecté : supprimez d'abord l'écriture d'affectation.")
    case.file.approved_at = datetime.utcnow() if approved else None
    case.file.snapshot_json = json.dumps(case.identity, ensure_ascii=False) if approved else ""
    db.add(case.file)
    block = append_audit_block(
        db,
        company_id=company_id,
        event_type="APPROBATION_COMPTES" if approved else "ANNULATION_APPROBATION",
        reference=f"APPROBATION-{case.fy.millesime}",
        payload={"fiscal_year": case.fy.label, "date": case.file.meeting_date, "resultat_net": case.figures["resultat_net"], "dividendes": case.file.dividends},
        actor_name=actor_name,
        actor_role=actor_role,
    )
    case.file.approved_by = block.actor_name if approved else ""
    db.commit()


def book_allocation(db: Session, company_id: int, fiscal_year_id: int, actor_role: str) -> dict:
    """Passe l'écriture d'affectation telle que le procès-verbal la décrit."""
    case = LegalCase(db, company_id, fiscal_year_id)
    if not case.approved:
        raise HTTPException(status_code=400, detail="Enregistrez l'approbation des comptes avant d'affecter le résultat.")
    return allocate_result(
        db, company_id, fiscal_year_id, assembly_date=case.file.meeting_date, dividendes_amount=case.file.dividends,
        autres_reserves=case.file.other_reserves, actor_role=actor_role,
    )


def overview(db: Session, today: Optional[date] = None) -> List[dict]:
    """Prochaine étape de chaque société visible, pour son dernier exercice terminé."""
    today = today or date.today()
    files = {(f.company_id, f.fiscal_year_id): f for f in db.query(AnnualLegalFile)}
    latest: Dict[int, FiscalYear] = {}
    for fy in db.query(FiscalYear).filter(FiscalYear.end_date < today).order_by(FiscalYear.end_date):
        latest[fy.company_id] = fy
    out = []
    for company in db.query(Company).filter(Company.archived_at.is_(None)).order_by(Company.name):
        form, fy = (company.legal_form or "").strip().upper(), latest.get(company.id)
        if form not in SUPPORTED_FORMS or fy is None:
            continue
        file = files.get((company.id, fy.id)) or _blank(company.id, fy.id)
        files_accounts = False if form in CIVIL_FORMS else file.filing_required if form == "SNC" else True
        steps = _deadlines(file, fy, form, form in SOLE_FORMS, files_accounts, today)
        pending = [s for s in steps if s["state"] in ("RETARD", "PROCHE", "A_VENIR")]
        out.append({
            "company_id": company.id,
            "name": company.name,
            "legal_form": form,
            "fiscal_year_id": fy.id,
            "fiscal_year_label": fy.label,
            "end_date": str(fy.end_date),
            "next": min(pending, key=lambda s: s["due"]) if pending else None,
        })
    return sorted(out, key=lambda r: (r["next"] is None, r["next"]["due"] if r["next"] else ""))
