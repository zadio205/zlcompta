"""
Mission « Contrôle de TVA » : trouver les erreurs avant la déclaration. Elle ne déclare rien et ne corrige rien.

Sans les déclarations déposées, elle ne conclut jamais que la TVA est conforme.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Dict, List

from sqlalchemy.orm import Session

from ...models import Company, FacturXInvoice, FiscalYear, JournalEntry
from ..tva import VAT_RATES, _is_cutoff, _rate_from_label, compute_vat, is_opening, is_taxed_deposit, is_vat_settlement, normal_vat_rate, resolve_tva_period_bounds
from .commun import centimes, euros, jour
from .etude import Etude, ligne_ecran, lire_pieces

_EXCLUES = {"6251": "transport de personnes et hébergement", "616": "assurances", "661": "intérêts", "63": "impôts", "64": "salaires"}
_TOLERANCE = 2


def _taux_legal(base: int, tva: int) -> bool:
    return any(abs(tva - base * t / 100) <= _TOLERANCE for t in VAT_RATES if t)


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    code = demande.get("periode") or "ANNUEL"
    debut, fin, _ = resolve_tva_period_bounds(fy, code)
    e = Etude(f"Contrôle de TVA du {jour(debut)} au {jour(fin)}")
    vat = compute_vat(db, company.id, fy.id, code)
    justifiees = {p.ecriture_id for p in lire_pieces(db, company.id) if p.ecriture_id}
    justifiees |= {i for (i,) in db.query(FacturXInvoice.linked_entry_id).filter(FacturXInvoice.company_id == company.id) if i}
    franchise = normal_vat_rate(company) == 0.0
    # nature → [(écriture, montant en jeu)]
    cas: Dict[str, List[tuple]] = defaultdict(list)
    deductions: Dict[tuple, List[JournalEntry]] = defaultdict(list)

    ecritures = db.query(JournalEntry).filter(
        JournalEntry.company_id == company.id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.ecriture_date >= debut, JournalEntry.ecriture_date <= fin,
    ).order_by(JournalEntry.ecriture_date, JournalEntry.id)
    for x in ecritures:
        if is_opening(x) or is_vat_settlement(x) or _is_cutoff(x.lines):
            continue
        net = {l.id: centimes(l.debit) - centimes(l.credit) for l in x.lines}
        ventes = [l for l in x.lines if l.account_num.startswith("70") or is_taxed_deposit(l)]
        base = -sum(net[l.id] for l in ventes)
        collectee = -sum(net[l.id] for l in x.lines if l.account_num.startswith("4457"))
        if franchise:
            if collectee or any(l.account_num.startswith("4456") for l in x.lines):
                cas["FRANCHISE"].append((x, collectee))
            continue
        if base and not collectee:
            if not any(_rate_from_label(f"{l.account_label} {l.line_label} {x.label}") == 0.0 or l.tva_rate == 0 for l in ventes):
                cas["VENTE_SANS_TVA"].append((x, base))
        elif base:
            par_ligne = sum(-net[l.id] * float(l.tva_rate) / 100 for l in ventes) if all(l.tva_rate is not None for l in ventes) else None
            if not _taux_legal(base, collectee) and (par_ligne is None or abs(par_ligne - collectee) > _TOLERANCE):
                cas["TAUX_VENTE"].append((x, collectee))
        elif collectee and not any(l.account_num.startswith("7") for l in x.lines):
            cas["TVA_SANS_VENTE"].append((x, collectee))

        deduite = sum(net[l.id] for l in x.lines if l.account_num.startswith(("44566", "44562", "44564")))
        if not deduite:
            continue
        charges = [l for l in x.lines if l.account_num.startswith(("6", "2"))]
        achats = sum(net[l.id] for l in charges)
        if achats and (abs(deduite) > abs(achats) * 0.2 + _TOLERANCE or len(charges) == 1 and not _taux_legal(achats, deduite)):
            cas["TAUX_ACHAT"].append((x, deduite))
        exclue = next((nom for racine, nom in _EXCLUES.items() if charges and all(l.account_num.startswith(racine) for l in charges)), "")
        if exclue:
            cas[f"EXCLUE:{exclue}"].append((x, deduite))
        if any(l.account_num.startswith("2182") for l in charges):
            cas["VEHICULE"].append((x, deduite))
        if any(l.account_num.startswith(("20", "21", "23")) for l in charges) and not any(l.account_num.startswith("44562") for l in x.lines):
            cas["IMMO_445660"].append((x, deduite))
        if charges and x.id not in justifiees:
            cas["SANS_FACTURE"].append((x, deduite))
        tiers = next((l.comp_aux_num or l.comp_aux_lib for l in x.lines if l.account_num.startswith("40") and (l.comp_aux_num or l.comp_aux_lib)), "")
        if tiers and charges and deduite > 0:
            for autre in deductions[(tiers, achats, deduite)]:
                if x.ecriture_date - autre.ecriture_date <= timedelta(days=10):
                    cas["DOUBLE"].append((x, deduite))
                    break
            deductions[(tiers, achats, deduite)].append(x)

    libelles = {
        "FRANCHISE": ("TVA dans un dossier sans TVA", "Un dossier en franchise ne collecte ni ne déduit de TVA."),
        "VENTE_SANS_TVA": ("Vente sans TVA et sans motif", "Export, livraison intracommunautaire, exonération ou autoliquidation ? Sinon la TVA manque."),
        "TAUX_VENTE": ("TVA collectée à un taux non légal", "Erreur de saisie, ou facture à plusieurs taux à détailler par ligne."),
        "TVA_SANS_VENTE": ("TVA collectée sans vente", "Acompte, cession de bien ou erreur."),
        "TAUX_ACHAT": ("TVA déductible à un taux non légal", "Vérifiez la base et la TVA sur la facture."),
        "VEHICULE": ("TVA sur un véhicule", "Elle n'est pas déductible pour un véhicule de tourisme. Vérifiez la carte grise."),
        "IMMO_445660": ("TVA d'immobilisation au mauvais compte", "Elle va au 445620 et sur sa propre ligne de la déclaration."),
        "SANS_FACTURE": ("TVA déduite sans facture dans la GED", "Sans facture, la déduction peut être remise en cause."),
        "DOUBLE": ("TVA peut-être déduite deux fois", "Même tiers, même montant, à moins de dix jours."),
    }
    en_jeu: Dict[int, int] = {}
    for cle, liste in cas.items():
        nature, _, detail = cle.partition(":")
        titre, conseil = libelles.get(nature) or ("TVA déduite sur une dépense exclue", f"Nature : {detail}. La TVA n'est en principe pas récupérable.")
        somme = sum(m for _x, m in liste)
        if nature not in ("VENTE_SANS_TVA", "TVA_SANS_VENTE", "TAUX_VENTE", "FRANCHISE"):
            en_jeu.update({x.id: m for x, m in liste})
        e.signaler(titre, f"{len(liste)} écriture(s), {euros(somme)} {'HT' if nature == 'VENTE_SANS_TVA' else 'de TVA'}.", conseil, somme,
                   lignes=[ligne_ecran(x.id, x.ecriture_date, x.piece_ref, x.label, m) for x, m in liste])
    if "SANS_FACTURE" in cas:
        e.suite("Chercher les pièces manquantes", "Liste les pièces manquantes")

    ecart = centimes(vat["ecart_collectee"])
    if ecart:
        e.signaler("Écart de cadrage", f"TVA comptabilisée {euros(centimes(vat['tva_collectee']))}, recalculée {euros(centimes(vat['tva_theorique']))}.",
                   "Expliquez l'écart ligne à ligne avant de déclarer.", ecart)
    for avertissement in vat["warnings"]:
        e.signaler("Encaissements", avertissement, "Lettrez les clients avant de déclarer sur les encaissements.")
    e.montant("Chiffre d'affaires HT", centimes(vat["ca_ht"]))
    e.montant("TVA collectée comptabilisée", centimes(vat["tva_collectee"]))
    e.montant("TVA collectée recalculée", centimes(vat["tva_theorique"]))
    e.montant("Écart", ecart)
    e.montant("TVA déductible", centimes(vat["tva_deductible_abs"]) + centimes(vat["tva_deductible_immo"]))
    e.montant("Dont TVA à vérifier", sum(en_jeu.values()))
    e.montant("Crédit reporté", centimes(vat["credit_reporte"]))
    net = centimes(vat["tva_a_payer"]) - centimes(vat["credit_tva"])
    e.montant("TVA nette estimée, due" if net >= 0 else "TVA nette estimée, crédit", abs(net))
    if any(l["account_num"].startswith("706") for t in vat["by_rate"] for l in t["accounts"]):
        encaisse = compute_vat(db, company.id, fy.id, code, "ENCAISSEMENTS")
        e.montant("TVA collectée si vous déclarez sur les encaissements", centimes(encaisse["tva_collectee"]))
        e.signaler("Exigibilité à confirmer", "Le dossier a des prestations de services. Le calcul principal suppose l'option pour les débits.",
                   "Sans cette option, la TVA des services est due à l'encaissement.")
    n = sum(len(l) for l in cas.values())
    e.verdict = (f"{n} point(s) à corriger ou à expliquer." if n or ecart else "Aucune anomalie trouvée dans les écritures.") + " Le rapprochement avec les déclarations déposées reste à faire."
    e.resume = e.verdict
    return e
