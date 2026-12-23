"""
Mission « Inventaire et cut-off » : rattacher charges et produits au bon exercice, avec un calcul que l'on peut refaire à la main.

- CERTAIN     : la période couverte est écrite sur la facture ou dans l'écriture ;
- A_CONFIRMER : la période ou le montant sont une hypothèse (« annuel », échéance habituelle absente).
"""
from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from ...models import Company, FiscalYear
from ..revision_pro import compute_cutoff_proposals
from .actions import exercice_suivant
from .commun import centimes, euros, jour, lire_lignes
from .etude import A_CONFIRMER, CERTAIN, Etude, apercu, ligne_ecriture

_NOMS = {"CCA": "Charge constatée d'avance", "PCA": "Produit constaté d'avance", "FNP": "Facture non parvenue", "FAE": "Facture à établir"}
_REGULARISATION = {"CCA": "486", "PCA": "487", "FNP": "408", "FAE": "418"}


def _lignes(p: dict) -> list:
    """Même écriture que `generate_cutoff_prorata_with_extourne`, pour l'aperçu."""
    ht, base, sorte = centimes(p["cutoff_ht"]), p["base_account"], p["cutoff_type"]
    tva = centimes(p["tva_amount"]) if sorte in ("FNP", "FAE") else 0
    if sorte == "CCA":
        return [ligne_ecriture("486000", p["label"], ht), ligne_ecriture(base, p["label"], -ht)]
    if sorte == "PCA":
        return [ligne_ecriture(base, p["label"], ht), ligne_ecriture("487000", p["label"], -ht)]
    if sorte == "FNP":
        return [ligne_ecriture(base, p["label"], ht)] + ([ligne_ecriture("445860", p["label"], tva)] if tva else []) + [ligne_ecriture("408100", p["label"], -ht - tva)]
    return [ligne_ecriture("418100", p["label"], ht + tva), ligne_ecriture(base, p["label"], -ht)] + ([ligne_ecriture("445870", p["label"], -tva)] if tva else [])


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    e = Etude(f"Écritures d'inventaire au {jour(fy.end_date)}")
    if not lire_lignes(db, company.id, ["6", "7"], fiscal_year_id=fy.id):
        e.resume = "aucune charge ni produit sur l'exercice."
        return e
    suivant = exercice_suivant(db, fy)
    propositions = [p for p in compute_cutoff_proposals(db, company.id, fy.id)["proposals"]]
    a_passer = [p for p in propositions if p["actionable"]]
    if suivant and suivant.is_closed and a_passer:
        e.signaler("Exercice suivant clôturé", "Les extournes ne peuvent plus y être passées.", "Passez ces régularisations à la main avec l'expert-comptable.")
        a_passer = []
    effet = 0
    for p in a_passer:
        sorte, ht, lignes = p["cutoff_type"], centimes(p["cutoff_ht"]), _lignes(p)
        periode = bool(p["period_start"] and p["period_end"])
        explicite = p["reason"].startswith(("Période explicite", "Facture N+1 sur période", "Facture N+1 à cheval"))
        motif = f"{_NOMS[sorte]}. {p['reason']}."
        if periode:
            debut, fin = date.fromisoformat(p["period_start"]), date.fromisoformat(p["period_end"])
            motif += f" Du {jour(debut)} au {jour(fin)} : {euros(centimes(p['total_amount_ht']))} × {p['prorata_days_n1']} / {p['prorata_days_total']} jours = {euros(ht)}."
        if not explicite:
            motif += " La période et le montant sont une hypothèse : la facture le confirme-t-elle ?"
        effet += ht if sorte in ("CCA", "FAE") else -ht
        e.groupe(p["id"], CERTAIN if explicite else A_CONFIRMER, p["third_party"] or p["label"], motif, ht, {"type": "CUTOFF", "parametres": {
            "type": sorte, "compte": p["base_account"], "libelle": f"{p['label']} {p['piece_ref']}".strip()[:150],
            "montant": p["total_amount_ht"] if periode else p["cutoff_ht"], "debut": p["period_start"], "fin": p["period_end"],
            "taux": p["tva_rate"], "tiers": "", "nom_tiers": p["third_party"],
        }}, ecriture=apercu(lignes), compte=p["base_account"])

    for sorte, racine in _REGULARISATION.items():
        mouvements = lire_lignes(db, company.id, [racine], fiscal_year_id=fy.id)
        repris = sum(l.montant for l in mouvements if l.a_nouveau)
        # Une extourne passe l'inverse exact de l'à-nouveau, en une ou plusieurs lignes, au début de l'exercice
        inverse = sum(l.montant for l in mouvements if not l.a_nouveau and l.date < fy.end_date)
        e.montant(f"Déjà en {racine} ({_NOMS[sorte].lower()})", sum(l.montant for l in mouvements))
        if repris and repris + inverse:
            e.signaler("Régularisation de l'exercice précédent", f"{euros(repris)} repris en {racine}, dont {euros(repris + inverse)} non soldés.",
                       "Vérifiez que l'extourne du premier jour a bien été passée : sinon la charge ou le produit compte deux fois.", repris + inverse)
    e.montant("Effet des propositions sur le résultat", effet)
    e.signaler("À demander", "Congés à payer, primes, provisions et stocks ne se déduisent pas des écritures.", "Demandez ces données au client, puis saisissez-les dans la Révision.")
    if a_passer:
        ouverture = "" if suivant else f" L'exercice qui suit le {jour(fy.end_date)} sera ouvert pour les recevoir."
        e.resume = f"{len(a_passer)} régularisations proposées, effet de {euros(effet)} sur le résultat. Chacune est extournée au premier jour de l'exercice suivant.{ouverture}"
    else:
        e.resume = "aucune régularisation à proposer d'après les libellés et les échéances habituelles."
    return e
