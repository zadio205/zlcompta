"""Mission « Contrôle du FEC » : dire si le fichier peut être remis tel quel, et sinon quoi corriger. Elle ne modifie rien."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ...models import Company, FiscalYear
from ..accounting import compute_trial_balance
from ..fec import generate_fec
from ..paf import verify_audit_chain
from .commun import centimes, euros
from .etude import A_JUSTIFIER, BLOQUANT, OK, Etude

_NATURES = {
    "BROUILLARD": (BLOQUANT, "Écritures en brouillard", "Validez-les dans ZLCompta : c'est un acte humain et définitif."),
    "COMPTE_HORS_PCG": (A_JUSTIFIER, "Comptes hors plan comptable", "Reclassez-les sur un compte du plan."),
    "PIECE_REF_VIDE": (A_JUSTIFIER, "Écritures sans référence de pièce", "Donnez une référence, ou une valeur conventionnelle décrite dans le descriptif."),
    "A_NOUVEAU_TARDIF": (A_JUSTIFIER, "À-nouveaux après le premier jour", "Expliquez-le dans le descriptif."),
    "LETTRAGE_SANS_DATE": (A_JUSTIFIER, "Lettrages sans date", "Délettrez puis relettrez ces lignes."),
}


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    nom, _contenu, r = generate_fec(db, company.id, fy.id)
    e = Etude(f"Contrôle du FEC, exercice {fy.millesime}")
    if not r["entries_count"]:
        e.verdict = e.resume = "Le FEC est vide : aucune écriture sur l'exercice."
        return e
    if r["errors"]:
        e.controler(BLOQUANT, f"{len(r['errors'])} erreur(s) dans les écritures", " ".join(r["errors"][:5]), "Corrigez ces écritures dans ZLCompta. Une écriture validée se corrige par une extourne.")
    else:
        e.controler(OK, "Écritures équilibrées, dates dans l'exercice, numéros uniques")
    if r["numbering_gaps"]:
        e.controler(BLOQUANT, f"{len(r['numbering_gaps'])} rupture(s) de numérotation", " ".join(r["numbering_gaps"][:5]), "Retrouvez le numéro absent et notez la raison. Ne renumérotez rien.")
    else:
        e.controler(OK, "Numérotation continue")
    for nature, (etat, titre, conseil) in _NATURES.items():
        vu = r["warnings_by_type"].get(nature)
        if vu:
            e.controler(etat, f"{titre} : {vu['count']}", "Exemples : " + ", ".join(vu["examples"][:5]), conseil)
    if r["missing_documents_count"]:
        e.controler(A_JUSTIFIER, f"{r['missing_documents_count']} pièce(s) de la GED absente(s) du disque", conseil="Déposez de nouveau ces fichiers dans la GED.")
    balance = compute_trial_balance(db, company.id, fy.id)
    debit, credit = (sum(centimes(l[k]) for l in balance) for k in ("debit", "credit"))
    if (debit, credit) == (centimes(r["total_debit"]), centimes(r["total_credit"])) and debit == credit:
        e.controler(OK, "Totaux égaux à ceux de la balance")
    else:
        e.controler(BLOQUANT, "Totaux différents de la balance", f"FEC : {euros(centimes(r['total_debit']))} au débit et {euros(centimes(r['total_credit']))} au crédit. Balance : {euros(debit)} et {euros(credit)}.")
    if nom.startswith("000000000"):
        e.controler(BLOQUANT, "SIREN absent", "Le nom du fichier doit commencer par le SIREN.", "Complétez la fiche du dossier.")
    else:
        e.controler(OK, f"Nom du fichier : {nom}")
    intacte = verify_audit_chain(db, company.id)["is_intact"]
    e.controler(OK if intacte else BLOQUANT, "Piste d'audit intacte" if intacte else "Piste d'audit rompue")
    e.nombre("Écritures", r["entries_count"])
    e.nombre("Lignes", r["lines_count"])
    e.montant("Total débit", centimes(r["total_debit"]))
    bloquants = [c for c in e.controles if c["etat"] == BLOQUANT]
    if not bloquants:
        e.favorable = True
        e.verdict = "Le FEC est remettable" + (", avec des points à expliquer dans le descriptif." if e.nb_controles(A_JUSTIFIER) else ".")
    elif len(bloquants) == 1 and "BROUILLARD" in r["warnings_by_type"]:
        e.verdict = "Le FEC sera remettable après validation des brouillards."
    else:
        e.verdict = f"Le FEC n'est pas remettable : {len(bloquants)} point(s) bloquant(s)."
    e.resume = f"{e.verdict} Le fichier se télécharge dans l'écran FEC, et un descriptif l'accompagne."
    return e
