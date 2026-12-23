"""
Mission « Révision par cycle » : pour chaque compte, un solde justifié avec sa source, ou un point ouvert.

- CERTAIN     : le solde est égal à une source présente dans ZLCompta, et la note cite cette source ;
- A_CONFIRMER : une anomalie calculée, à garder « à justifier » ;
- le reste est annoncé comme non contrôlé, jamais comme conforme. Le visa de l'expert-comptable n'est pas touché.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Dict, List

from sqlalchemy.orm import Session

from ...models import AccountRevisionState, BankTransaction, Company, FiscalYear
from ..assets import get_assets_full_overview
from ..loans_analytics import get_loans_overview
from ..revision import DEFAULT_CYCLES, get_revision_dossier
from .commun import Ligne, centimes, euros, lire_lignes, total
from .etude import A_CONFIRMER, CERTAIN, Etude, lire_pieces

NOMS = {"A": "la trésorerie", "B": "les ventes et les clients", "C": "les achats et les fournisseurs", "D": "l'État et la TVA",
        "E": "le personnel", "F": "les immobilisations", "G": "les capitaux et les emprunts", "H": "les stocks"}


def _etat(db: Session, company_id: int, fy: FiscalYear) -> dict:
    """Révision du dossier, sans garder les cycles que cette lecture peut créer."""
    dossier = get_revision_dossier(db, company_id, fy.id)
    db.commit()
    return dossier


class _Sources:
    """Ce qui peut justifier un solde, lu une seule fois."""

    def __init__(self, db: Session, company: Company, fy: FiscalYear):
        self.company = company
        self.lignes: Dict[str, List[Ligne]] = defaultdict(list)
        for l in lire_lignes(db, company.id, ["1", "2", "3", "4", "5", "6", "7"], fiscal_year_id=fy.id):
            self.lignes[l.compte].append(l)
        self.avec_piece = {p.ecriture_id for p in lire_pieces(db, company.id) if p.ecriture_id}
        self.fichier = {r["account_num"]: centimes(r["montant_fichier_immo"]) for r in get_assets_full_overview(db, company.id, fy.id)["reconciliation"]}
        self.capital_du: Dict[str, int] = defaultdict(int)
        self.tableau_banque: Dict[str, bool] = {}
        for p in get_loans_overview(db, company.id, fy.id)["loans"]:
            self.capital_du[p["account_loan"]] += centimes(p["crd_fin_exercice"])
            self.tableau_banque[p["account_loan"]] = self.tableau_banque.get(p["account_loan"], True) and p["schedule_source"] == "IMPORTED"
        releve = db.query(BankTransaction).filter(BankTransaction.company_id == company.id, BankTransaction.booking_date >= fy.start_date, BankTransaction.booking_date <= fy.end_date)
        self.releve = releve.count()
        self.releve_ouvert = releve.filter(BankTransaction.reconciled.is_(False)).count()
        precedent = db.query(FiscalYear).filter(FiscalYear.company_id == company.id, FiscalYear.end_date == fy.start_date - timedelta(days=1)).first()
        self.n1: Dict[str, int] = defaultdict(int)
        for l in lire_lignes(db, company.id, ["1", "2", "3", "4", "5"], fiscal_year_id=precedent.id) if precedent else []:
            self.n1[l.compte] += l.montant

    def justification(self, compte: str, solde: int) -> str:
        lignes = self.lignes[compte]
        if compte in self.fichier and not compte.startswith("68") and abs(self.fichier[compte]) == abs(solde):
            return f"Solde de {euros(solde)} égal au fichier des immobilisations."
        if compte.startswith("681") and self.fichier.get(compte) == solde:
            return f"Dotation de {euros(solde)} égale au calcul du fichier des immobilisations."
        if self.tableau_banque.get(compte) and self.capital_du[compte] == -solde:
            return f"Capital restant dû de {euros(-solde)} égal au tableau d'amortissement de la banque."
        if compte.startswith("512") and self.releve and not self.releve_ouvert and all(l.pointee for l in lignes if not l.a_nouveau):
            return "Toutes les lignes sont pointées et toutes les opérations importées sont rapprochées. Le solde du dernier relevé reste à comparer."
        if compte.startswith("101") and centimes(self.company.capital_social) == -solde and solde:
            return f"Capital de {euros(-solde)} égal à celui de la fiche du dossier."
        if compte.startswith("1") and lignes and all(l.a_nouveau for l in lignes) and self.n1.get(compte) == solde:
            return f"Solde de {euros(solde)} repris de l'exercice précédent, sans mouvement."
        if compte.startswith(("40", "41", "42", "43", "45", "46", "47", "58")) and lignes and not solde:
            if compte.startswith(("40", "41", "47", "58")):
                return "Compte soldé, toutes les lignes sont lettrées." if all(l.lettree for l in lignes) else ""
            return "Compte soldé sur l'exercice."
        charges = [l for l in lignes if not l.a_nouveau]
        if compte.startswith(("60", "61", "62")) and charges and all(l.entry_id in self.avec_piece for l in charges):
            return f"{len(charges)} écriture(s), toutes avec leur facture dans la GED."
        return ""


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    dossier = _etat(db, company.id, fy)
    cycle, comptes = demande.get("cycle") or "", demande.get("comptes") or []
    if not cycle and not comptes:
        return _vue_generale(dossier, fy)
    compare = any(centimes(r["solde_n1"]) for c in dossier["cycles"] for r in c["lead_sheet"])  # sinon « + 100 % » partout ne dit rien
    lignes = [r for c in dossier["cycles"] for r in c["lead_sheet"] if c["cycle_code"] == cycle or any(r["account_num"].startswith(n) for n in comptes)]
    sujet = f"compte {', '.join(comptes)}" if comptes else next(l for c, l, _p in DEFAULT_CYCLES if c == cycle)
    e = Etude(f"Révision, {sujet}, exercice {fy.millesime}")
    if not lignes:
        e.resume = "aucun mouvement sur ces comptes."
        return e
    sources = _Sources(db, company, fy)
    notes = {s.account_num: s.note or "" for s in db.query(AccountRevisionState).filter(AccountRevisionState.company_id == company.id, AccountRevisionState.fiscal_year_id == fy.id)}
    deja = justifies = anomalies = 0
    restants = []
    for r in lignes:
        compte, solde, statut = r["account_num"], centimes(r["solde_n"]), r["revision_status"]
        if statut in ("REVISE", "VALIDE_EC"):
            deja += 1
            continue
        nom = f"{compte} {r['account_label']}"
        # Le pointage ne concerne que la banque ; la variation n'a de sens qu'avec un exercice précédent
        alertes = [w for w in r["warnings"] if ("non pointé" not in w or compte.startswith("512")) and ("Variation" not in w or centimes(r["solde_n1"]))]
        source = sources.justification(compte, solde)
        if source and all("Variation" in w for w in alertes):
            justifies += 1
            e.groupe(f"j{compte}", CERTAIN, nom, f"Solde {euros(solde)}. {source}", solde,
                     {"type": "REVISER", "compte": compte, "note": source, "statut": "REVISE"}, compte=compte)
        elif alertes:
            anomalies += 1
            note = f"Solde {euros(solde)}. " + " ; ".join(alertes) + "."
            if note in notes.get(compte, ""):
                e.signaler("Déjà noté, toujours à justifier", f"{nom} : {note}", "Traitez le point, puis relancez la révision du compte.", solde)
                continue
            e.groupe(f"a{compte}", A_CONFIRMER, nom, f"{note} À noter comme point à justifier ?", solde,
                     {"type": "REVISER", "compte": compte, "note": note, "statut": "A_JUSTIFIER"}, compte=compte)
        else:
            restants.append((nom, solde))
    if restants:
        noms = ", ".join(f"{n} ({euros(s)})" for n, s in sorted(restants, key=lambda x: -abs(x[1]))[:8])
        e.signaler("Comptes que ZLCompta ne peut pas justifier seul", f"{len(restants)} compte(s), dont : {noms}.", "Contrôle non fait : comparez-les à une pièce, puis notez votre conclusion.")
    if not compare:
        e.signaler("Pas d'exercice précédent", "Les variations ne peuvent pas être commentées.", "Importez les à-nouveaux ou l'exercice N-1 si vous l'avez.")
    e.nombre("Comptes", len(lignes))
    e.nombre("Déjà révisés", deja)
    e.nombre("Justifiés par une source de ZLCompta", justifies)
    e.nombre("Avec une anomalie", anomalies)
    e.nombre("Contrôle non fait", len(restants))
    e.resume = f"{justifies} compte(s) justifié(s) par une source de ZLCompta, {anomalies} avec une anomalie, {len(restants)} à contrôler à la main."
    return e


def _vue_generale(dossier: dict, fy: FiscalYear) -> Etude:
    e = Etude(f"Révision du dossier, exercice {fy.millesime}")
    e.resume = f"{dossier['reviewed_accounts_total']} compte(s) révisé(s) sur {dossier['accounts_total']}. La révision se fait un cycle à la fois."
    for c in dossier["cycles"]:
        if not c["accounts_count"]:
            continue
        reste = c["accounts_count"] - c["reviewed_accounts_count"]
        e.nombre(f"{c['label']} : comptes à réviser", reste)
        if reste:
            e.suite(f"Réviser {NOMS.get(c['cycle_code'], c['label'])}", f"Révise le cycle {c['cycle_code']}")
    if not e.tableau:
        e.resume = "aucun mouvement sur l'exercice."
    return e
