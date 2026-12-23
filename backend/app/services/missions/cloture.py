"""
Mission « Contrôle avant clôture » : prêt ou pas prêt, avec la liste de ce qui bloque. Elle ne modifie rien.

Un contrôle impossible avec les données du dossier est « non vérifiable », jamais conforme.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Dict

from sqlalchemy.orm import Session

from ...models import Company, FiscalYear, JournalEntry
from ..accounting import compute_auxiliary_and_aged_balance, compute_financial_statements
from ..paf import verify_audit_chain
from ..revision import get_revision_dossier
from ..tva import compute_vat
from .commun import centimes, euros, lire_lignes, total
from .etude import A_JUSTIFIER, BLOQUANT, NON_VERIFIABLE, OK, Etude, lire_pieces
from .saisie import PAS_DES_FACTURES

_RECURRENTES = ("613", "616", "626", "6061", "641")


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    e = Etude(f"Contrôle avant clôture, exercice {fy.millesime}")
    lignes = lire_lignes(db, company.id, ["1", "2", "3", "4", "5", "6", "7"], fiscal_year_id=fy.id)
    if fy.is_closed:
        e.favorable, e.verdict = True, "Cet exercice est déjà clôturé."
        e.resume = e.verdict
        return e
    if not lignes:
        e.verdict = e.resume = "Pas prêt : l'exercice ne contient aucune écriture."
        return e
    par_compte: Dict[str, int] = defaultdict(int)
    for l in lignes:
        par_compte[l.compte] += l.montant

    def solde(*racines: str) -> int:
        return sum(m for c, m in par_compte.items() if c.startswith(racines))

    def presents(*racines: str) -> list:
        return [(c, m) for c, m in sorted(par_compte.items()) if c.startswith(racines) and m]

    # --- Bloquants
    ecart = total(lignes)
    e.controler(BLOQUANT if ecart else OK, "Balance équilibrée", f"Écart de {euros(ecart)}." if ecart else "", "Corrigez l'écriture déséquilibrée." if ecart else "")
    paf = verify_audit_chain(db, company.id)
    e.controler(OK if paf["is_intact"] else BLOQUANT, "Piste d'audit intacte", "" if paf["is_intact"] else "La chaîne est rompue.")
    ouvertes = db.query(JournalEntry).filter(JournalEntry.company_id == company.id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.status != "VALIDE").count()
    e.controler(BLOQUANT if ouvertes else OK, "Écritures toutes validées", f"{ouvertes} écriture(s) en brouillard." if ouvertes else "",
                "Relisez-les puis validez-les dans la saisie : c'est définitif." if ouvertes else "")
    attente = presents("471", "472", "58")
    e.controler(BLOQUANT if attente else OK, "Comptes d'attente et virements internes soldés", ", ".join(f"{c} : {euros(m)}" for c, m in attente),
                "Imputez chaque ligne." if attente else "", "Traite les suspens du 471" if attente else "")
    cumul, minimum = defaultdict(int), defaultdict(int)
    for l in lignes:
        if l.compte.startswith("53"):
            cumul[l.compte] += l.montant
            minimum[(l.compte, l.date)] = cumul[l.compte]
    negatif = min(minimum.values(), default=0)
    associes = [(c, m) for c, m in presents("455") if m > 0]
    faux = ([f"caisse créditrice, au pire {euros(negatif)}"] if negatif < 0 else []) + [f"{c} débiteur de {euros(m)}" for c, m in associes]
    e.controler(BLOQUANT if faux else OK, "Caisse et comptes d'associés dans le bon sens", ", ".join(faux), "Une caisse négative ou un associé débiteur doit être régularisé." if faux else "")
    etats = compute_financial_statements(db, company.id, fy.id)
    desequilibre = centimes(etats["bilan"]["ecart_equilibre"])
    resultat, classes = centimes(etats["compte_de_resultat"]["resultat_net"]), -solde("6", "7")
    bon = not desequilibre and resultat == classes
    e.controler(OK if bon else BLOQUANT, "Bilan et compte de résultat concordants",
                "" if bon else f"Écart du bilan : {euros(desequilibre)}. Résultat : {euros(resultat)}, classes 6 et 7 : {euros(classes)}.", "" if bon else "Un compte est hors du plan comptable.")
    precedent = db.query(FiscalYear).filter(FiscalYear.company_id == company.id, FiscalYear.end_date == fy.start_date - timedelta(days=1)).first()
    if not precedent:
        e.controler(NON_VERIFIABLE, "À-nouveaux", "L'exercice précédent n'est pas dans ZLCompta.", "Comparez-les à la balance de clôture du dernier bilan.")
    else:
        attendu: Dict[str, int] = defaultdict(int)
        for l in lire_lignes(db, company.id, ["1", "2", "3", "4", "5", "6", "7"], fiscal_year_id=precedent.id):
            attendu["12" if l.compte[0] in "67" or l.compte.startswith("12") else l.compte] += l.montant
        for l in lignes:
            if l.a_nouveau:
                attendu["12" if l.compte.startswith("12") else l.compte] -= l.montant
        faux = [f"{c} : {euros(m)}" for c, m in sorted(attendu.items()) if m]
        e.controler(BLOQUANT if faux else OK, "À-nouveaux égaux à la clôture précédente", ", ".join(faux[:5]), "Clôturez d'abord l'exercice précédent, ou corrigez les à-nouveaux." if faux else "")

    # --- À justifier
    def verifier(mauvais: bool, titre: str, detail: str, conseil: str, suite: str = "") -> None:
        e.controler(A_JUSTIFIER if mauvais else OK, titre, detail if mauvais else "", conseil if mauvais else "", suite if mauvais else "")

    banque = [l for l in lignes if l.compte.startswith("512") and not l.a_nouveau]
    non_pointees = [l for l in banque if not l.pointee]
    if not banque:
        e.controler(NON_VERIFIABLE, "Banque pointée", "Aucun mouvement de banque.")
    else:
        verifier(bool(non_pointees), "Banque pointée", f"{len(non_pointees)} ligne(s) non pointée(s), pour {euros(total(non_pointees))}.", "Il faut le solde du dernier relevé.", "Pointe la banque")
    tiers = compute_auxiliary_and_aged_balance(db, company.id, fy.id)
    crediteurs = sum(1 for t in tiers["clients"] if centimes(t["solde"]) < 0)
    debiteurs = sum(1 for t in tiers["suppliers"] if centimes(t["solde"]) < 0)
    vieux = sum(1 for t in tiers["clients"] if centimes(t["d90_plus"]) > 0)
    verifier(bool(crediteurs or debiteurs or vieux), "Comptes de tiers", f"{crediteurs} client(s) créditeur(s), {debiteurs} fournisseur(s) débiteur(s), {vieux} client(s) en retard de plus de 90 jours.",
             "Lettrez, puis demandez-vous si une créance est douteuse.", "Lettre les clients et les fournisseurs")
    amortissables = solde("20", "21") - solde("207", "211")
    verifier(amortissables > 0 and not solde("6811", "6812"), "Amortissements passés", f"{euros(amortissables)} d'immobilisations et aucune dotation.", "Oubli probable.", "Passe les amortissements")
    emprunt, interets = -solde("164"), solde("661")
    verifier((emprunt > 0) != (interets > 0), "Emprunts et intérêts cohérents", f"Emprunts : {euros(emprunt)}, intérêts : {euros(interets)}.", "L'un ne va pas sans l'autre.", "Contrôle les emprunts")
    abonnements = solde("613", "616", "626")
    verifier(abonnements > 0 and not presents("408", "418", "486", "487"), "Écritures d'inventaire passées", f"{euros(abonnements)} de loyers, assurances ou télécoms, et aucune régularisation.", "Vérifiez les périodes couvertes.", "Passe les écritures d'inventaire")
    a_l_is = (company.tax_system or "").upper() == "IS"
    verifier(a_l_is and resultat > 0 and not solde("695"), "Impôt sur les sociétés", f"Bénéfice de {euros(resultat)} sans charge d'impôt.", "Déficits à imputer, ou impôt à passer en dernier.", "Contrôle la liasse")
    ecart_tva, reste_tva = centimes(compute_vat(db, company.id, fy.id, "ANNUEL")["ecart_collectee"]), solde("4456", "4457")
    verifier(bool(ecart_tva or reste_tva), "TVA cadrée et liquidée", f"Écart de cadrage : {euros(ecart_tva)}. TVA non liquidée : {euros(abs(reste_tva))}.", "Passez l'écriture de la dernière déclaration.", "Contrôle la TVA")
    mois_ecoules = (min(fy.end_date, date.today()).year - fy.start_date.year) * 12 + min(fy.end_date, date.today()).month - fy.start_date.month + 1
    irreguliers = []
    for racine in _RECURRENTES:
        mois = {(l.date.year, l.date.month) for l in lignes if l.compte.startswith(racine) and l.montant > 0}
        if mois_ecoules >= 6 and mois_ecoules - 3 <= len(mois) < mois_ecoules:
            irreguliers.append(f"{racine} : {len(mois)} mois sur {mois_ecoules}")
    verifier(bool(irreguliers), "Charges mensuelles complètes", ", ".join(irreguliers), "Une facture manque probablement.", "Liste les pièces manquantes")
    en_attente = [p for p in lire_pieces(db, company.id) if not p.ecriture_id and p.categorie not in PAS_DES_FACTURES]
    verifier(bool(en_attente), "Pièces toutes saisies", f"{len(en_attente)} pièce(s) sans écriture dans la GED.", "Saisissez-les ou écartez-les.", "Saisis les factures en attente")
    dossier = get_revision_dossier(db, company.id, fy.id)
    db.commit()
    reste = dossier["accounts_total"] - dossier["reviewed_accounts_total"]
    verifier(reste > 0, "Révision terminée", f"{reste} compte(s) sur {dossier['accounts_total']} à réviser ou à justifier.", "Un cycle à la fois.", "Fais la révision du dossier")

    if fy.end_date >= date.today():
        e.controler(BLOQUANT, "Exercice terminé", f"Il se termine le {fy.end_date:%d/%m/%Y}.", "Attendez la fin de l'exercice.")
    e.montant("Résultat provisoire", resultat)
    b, j, n = (e.nb_controles(x) for x in (BLOQUANT, A_JUSTIFIER, NON_VERIFIABLE))
    if b or j:
        e.verdict = f"Pas prêt à clôturer : {b} point(s) bloquant(s), {j} à justifier."
    else:
        e.favorable = not n
        e.verdict = "Aucun point bloquant. " + (f"{n} contrôle(s) non vérifiable(s) restent à faire à la main." if n else "Le dossier est prêt : la décision revient à l'expert-comptable.")
    e.resume = e.verdict
    return e
