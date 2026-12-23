"""
Mission « Relecture de la liasse » : ce qui empêche le dépôt, les charges à réintégrer, et le passage au résultat fiscal.

Elle ne modifie aucune case et ne dépose rien. Seule l'écriture d'impôt peut être proposée.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from ...models import Account, Company, FiscalYear
from ..accounting import compute_financial_statements
from ..liasse_review import review_liasse
from .commun import centimes, euros, jour, lire_lignes, total
from .etude import A_CONFIRMER, A_JUSTIFIER, BLOQUANT, OK, Etude, apercu, ligne_ecriture

_RETRAITEMENTS = (
    (("6581", "671", "6712"), "Amendes et pénalités", "À réintégrer, sauf pénalités contractuelles."),
    (("6238", "6582", "6713"), "Dons", "Un don qui ouvre droit à réduction d'impôt se réintègre."),
    (("63514", "6351"), "Impôts et taxes de cette nature", "La taxe sur les véhicules de tourisme n'est pas déductible à l'IS."),
    (("6122", "61221", "6135"), "Locations de véhicules ou de matériel", "Une part du loyer d'un véhicule de tourisme n'est pas déductible : le bailleur la communique."),
    (("6234", "6257"), "Cadeaux et réceptions", "Les dépenses personnelles ou somptuaires se réintègrent."),
)


def _numero(db: Session, company_id: int, racine: str) -> str:
    trouve = db.query(Account.number).filter(Account.company_id == company_id, Account.number.startswith(racine)).order_by(Account.number).first()
    return trouve[0] if trouve else racine.ljust(6, "0")


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    e = Etude(f"Relecture de la liasse, exercice {fy.millesime}")
    if not lire_lignes(db, company.id, ["6", "7"], fiscal_year_id=fy.id):
        e.verdict = e.resume = "La liasse ne peut pas être relue : aucune charge ni produit sur l'exercice."
        return e
    r = review_liasse(db, company.id, fy.id)
    for c in r["controles"]["bloquants_en_echec"]:
        e.controler(BLOQUANT, f"{c['formulaire']} : {c['libelle']}", c["detail"], "Corrigez la comptabilité, pas la case.")
    if not r["controles"]["bloquants_en_echec"]:
        e.controler(OK, f"{r['controles']['total']} contrôles de l'administration passés")
    suites = {"COMPTE_ATTENTE": "Traite les suspens du 471", "IMMOBILISATIONS_2054": "Contrôle les immobilisations", "IMMOBILISATIONS_2055": "Contrôle les immobilisations"}
    for p in r["points_a_regler"]:
        montants = ", ".join(
            f"{k.replace('_', ' ')} : {', '.join(v) if isinstance(v, list) else v if k == 'nombre' else euros(centimes(v))}"
            for k, v in p.items() if k not in ("code", "libelle")
        )
        e.controler(A_JUSTIFIER, p["libelle"], montants, suite=suites.get(p["code"], ""))
    for racines, titre, conseil in _RETRAITEMENTS:
        lignes = lire_lignes(db, company.id, racines, fiscal_year_id=fy.id)
        if total(lignes) > 0:
            e.signaler(f"À examiner : {titre.lower()}", f"{euros(total(lignes))} sur {len(lignes)} ligne(s).", conseil, total(lignes), lignes=[l.resume() for l in lignes])

    resultat = centimes(compute_financial_statements(db, company.id, fy.id)["compte_de_resultat"]["resultat_net"])
    fiscal, retraitements = centimes(r["resultat_fiscal"]), r["retraitements"]
    e.montant("Résultat comptable", resultat)
    impot = r["impot"]
    if impot:
        e.montant("+ Impôt sur les sociétés comptabilisé", centimes(impot["comptabilise_695"]))
    e.montant("+ Réintégrations enregistrées", centimes(retraitements.get("reintegrations_fiscales")))
    e.montant("− Déductions enregistrées", centimes(retraitements.get("deductions_fiscales")))
    e.montant("− Déficits imputés", centimes(r["deficits_imputes"]))
    e.montant("Résultat fiscal", fiscal)
    if impot:
        calcule, passe = centimes(impot["calcule"]), centimes(impot["comptabilise_695"])
        e.montant("Impôt calculé", calcule)
        ecart = calcule - passe
        if ecart >= 100 and calcule > 0:
            charge, dette = _numero(db, company.id, "695"), _numero(db, company.id, "444")
            lignes = [ligne_ecriture(charge, f"Impôt sur les sociétés {fy.millesime}", ecart), ligne_ecriture(dette, f"Impôt sur les sociétés {fy.millesime}", -ecart)]
            e.groupe("is", A_CONFIRMER, "Impôt sur les sociétés", f"Impôt calculé {euros(calcule)}, comptabilisé {euros(passe)}. À passer en dernier, quand le reste est terminé : est-ce le cas ?", ecart,
                     {"type": "ECRITURE", "journal": "OD", "date": fy.end_date.isoformat(), "piece_ref": f"IS-{fy.millesime}", "libelle": f"Impôt sur les sociétés au {jour(fy.end_date)}", "lignes": lignes},
                     ecriture=apercu(lignes), compte=charge)
    for s in r["surcharges"]:
        e.signaler("Case modifiée à la main", f"{s['formulaire']}, case {s['case']} : calculé {s['calcule']}, retenu {s['retenu']}. Motif : {s['motif'] or 'aucun'}.", "Une case forcée doit avoir un motif.")
    bloquants, reserves = e.nb_controles(BLOQUANT), e.nb_controles(A_JUSTIFIER)
    if bloquants:
        e.verdict = f"La liasse est à reprendre : {bloquants} contrôle(s) bloquant(s)."
    elif reserves or e.signalements:
        e.verdict = f"La liasse est provisoire : {reserves + len(e.signalements)} point(s) à régler ou à examiner."
    else:
        e.favorable, e.verdict = True, "La liasse est prête à être relue par l'expert-comptable."
    e.resume = f"{e.verdict} Résultat fiscal : {euros(fiscal)}."
    return e
