"""
Mission « Crédit-bail » : un compte 612 égal aux loyers de la période, aucun loyer en double, et les engagements pour l'annexe.
"""
from __future__ import annotations

from datetime import date
from typing import List

from sqlalchemy.orm import Session

from ...models import Company, FiscalYear, LeasingContract
from ..loans_analytics import get_leasings_overview
from .commun import Ligne, centimes, euros, jour, lire_lignes
from .emprunts import _date
from .etude import A_CONFIRMER, CERTAIN, Etude, apercu, cite, ligne_ecriture, lire_pieces

_ECART_JOURS = 20


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    e = Etude(f"Crédit-bail, exercice {fy.millesime}")
    vue = get_leasings_overview(db, company.id, fy.id)
    contrats = vue["contracts"]
    comptes = sorted({c["account_num"] for c in contrats} | {r["account_num"] for r in vue["reconciliation_612"]["accounts_612_detail"]})
    charges: List[Ligne] = [l for l in lire_lignes(db, company.id, comptes, fiscal_year_id=fy.id) if l.montant > 0] if comptes else []
    if not contrats:
        if charges:
            e.signaler("Loyers sans contrat", f"{euros(sum(l.montant for l in charges))} en 612, sans contrat enregistré.", "Ajoutez le contrat dans l'écran Crédit-bail.",
                       sum(l.montant for l in charges), lignes=[l.resume() for l in charges])
        e.resume = "aucun contrat de crédit-bail enregistré."
        return e

    termine = fy.end_date <= date.today()
    jusqu_au = min(fy.end_date, date.today())
    ailleurs = [l for l in lire_lignes(db, company.id, ["613", "471", "218"], fiscal_year_id=fy.id) if l.montant > 0 and not l.a_nouveau]
    pieces = [p for p in lire_pieces(db, company.id) if not p.ecriture_id and p.ttc]
    lues: set = set()
    actifs = {c.id for c in db.query(LeasingContract).filter(LeasingContract.company_id == company.id) if c.is_active}
    for c in contrats:
        nom, compte = c["name"], c["account_num"]
        # Une facture qui cite le bailleur ou le bien d'abord : deux contrats peuvent avoir le même loyer
        def trouver(lignes: List[Ligne], montants: set, quand: date):
            proches = [l for l in lignes if l.id not in lues and l.montant in montants and abs((l.date - quand).days) <= _ECART_JOURS]
            return min(proches, key=lambda l: (not cite(c["lessor"], l.libelle, l.nom_tiers) and not cite(nom, l.libelle), abs((l.date - quand).days)), default=None)

        echeances = [r for r in c["schedule"] if fy.start_date <= _date(r) <= jusqu_au]
        manquantes = []
        for r in echeances:
            montants = {centimes(r["rent_ht"]), centimes(r["rent_ttc"])}  # TTC quand la TVA n'est pas récupérable
            repere = f"Loyer {r['month']} {nom}"
            provision = next((l for l in charges if l.id not in lues and repere in l.libelle), None)
            passee = provision or trouver([l for l in charges if l.compte == compte], montants, _date(r))
            if passee:
                lues.add(passee.id)
                continue
            if r["booked"]:
                continue
            mal_placee = trouver(ailleurs, montants, _date(r))
            if mal_placee:
                lues.add(mal_placee.id)
                lignes = [ligne_ecriture(compte, f"{repere}, {c['lessor']}", mal_placee.montant), ligne_ecriture(mal_placee.compte, f"{repere}, {c['lessor']}", -mal_placee.montant, mal_placee.tiers, mal_placee.nom_tiers)]
                e.groupe(f"r{mal_placee.id}", A_CONFIRMER, nom, f"Loyer de {r['month']} probablement passé en {mal_placee.compte} au lieu du {compte}. Est-ce bien ce loyer ?", mal_placee.montant,
                         {"type": "ECRITURE", "journal": "OD", "date": mal_placee.date.isoformat(), "piece_ref": mal_placee.piece or f"RECL-CB-{c['id']}",
                          "libelle": f"Reclassement en crédit-bail, {nom}", "lignes": lignes}, lignes=[mal_placee.resume()], ecriture=apercu(lignes), compte=compte)
                continue
            manquantes.append(r)
        for r in manquantes:
            ht, tva, ttc = (centimes(r[k]) for k in ("rent_ht", "tva_amount", "rent_ttc"))
            repere = f"Loyer {r['month']} {nom}"
            piece = next((p for p in pieces if p.id not in lues and p.ttc == ttc and p.date and abs((p.date - _date(r)).days) <= _ECART_JOURS), None)
            if piece:
                pieces.remove(piece)
                sure = cite(c["lessor"], piece.tiers)
                lignes = [ligne_ecriture(compte, repere, ht)] + ([ligne_ecriture(c["account_tva"], "TVA", tva)] if tva else []) + [ligne_ecriture(c["account_counterparty"], c["lessor"], -ttc)]
                e.groupe(f"l{c['id']}-{r['installment']}", CERTAIN if sure else A_CONFIRMER, nom,
                         f"Loyer de {r['month']} absent. La facture {piece.fichier} est dans la GED : elle sera rattachée." + ("" if sure else " Vient-elle bien du bailleur ?"), ttc,
                         {"type": "LOYER", "contrat_id": c["id"], "numero": r["installment"], "piece_id": piece.id, "montants": [ht, tva, ttc]}, ecriture=apercu(lignes), compte=compte)
            elif termine:
                lignes = [ligne_ecriture(compte, repere, ht)] + ([ligne_ecriture("445860", repere, tva)] if tva else []) + [ligne_ecriture("408100", repere, -ht - tva)]
                e.groupe(f"f{c['id']}-{r['installment']}", A_CONFIRMER, nom,
                         f"Loyer de {r['month']} sans facture : à provisionner en facture non parvenue, sans déduire la TVA. Extourne à l'exercice suivant. Demandez aussi la facture au bailleur.", ht + tva,
                         {"type": "CUTOFF", "parametres": {"type": "FNP", "compte": compte, "libelle": repere, "montant": ht / 100, "taux": c["tva_rate"] if tva else 0.0,
                                                           "tiers": "", "nom_tiers": c["lessor"]}}, ecriture=apercu(lignes), compte=compte)
            else:
                e.signaler("Facture de loyer absente", f"{nom} : loyer de {r['month']}, {euros(ttc)} TTC.", "Demandez la facture au bailleur : sans elle, pas de TVA déductible.", ttc)
        if c["asset_original_value"]:
            valeur = centimes(c["asset_original_value"])
            inscrit = [l for l in lire_lignes(db, company.id, ["21"], fiscal_year_id=fy.id) if l.montant == valeur and c["id"] in actifs and str(c["end_month"]) >= fy.end_date.isoformat()[:7]]
            if inscrit:
                e.signaler("Bien inscrit à l'actif", f"{nom} : {euros(valeur)} en {inscrit[0].compte}, alors que le contrat est en cours.",
                           "Un bien loué n'entre à l'actif qu'à la levée d'option, pour le prix de l'option.", valeur, lignes=[inscrit[0].resume()])
        e.montant(f"{nom} : loyers de l'exercice", centimes(c["rent_fy"]))
        e.montant(f"{nom} : engagements à moins d'un an", centimes(c["remaining_lt_1y"]))
        e.montant(f"{nom} : engagements de un à cinq ans", centimes(c["remaining_1_to_5y"]))
        e.montant(f"{nom} : engagements à plus de cinq ans", centimes(c["remaining_gt_5y"]))
        e.montant(f"{nom} : option d'achat", centimes(c["residual_purchase_option"]))

    en_trop = [l for l in charges if l.id not in lues and not l.a_nouveau]
    if en_trop:
        e.signaler("Loyer en trop ou inconnu", f"{len(en_trop)} ligne(s) du crédit-bail ne correspondent à aucune échéance, pour {euros(sum(l.montant for l in en_trop))}.",
                   "Loyer passé deux fois, premier loyer majoré, ou contrat à compléter. Une partie payée d'avance va en 486.", sum(l.montant for l in en_trop), lignes=[l.resume() for l in en_trop])
    e.montant("Solde du crédit-bail en comptabilité", centimes(vue["reconciliation_612"]["solde_comptable_612"]))
    e.resume = f"{len(contrats)} contrat(s), {len(e.groupes)} loyer(s) à régulariser."
    return e
