"""
Mission « Saisie des factures » : une écriture en brouillard par facture de la GED, sans doublon, avec sa pièce rattachée.

L'OCR propose, il ne prouve rien : chaque facture est recalculée. Une donnée absente ou incohérente met la facture de côté.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from ...models import Account, Company, FiscalYear, GedDocument, JournalEntry, SupplierOcrRule, ThirdParty
from ..ged_ocr import compute_company_ged_duplicates_map
from ..ocr_engine import matches_active_company
from ..tva import VAT_RATES, find_vat_lock, normal_vat_rate, vat_territory
from .commun import centimes, euros, jour, reference
from .etude import A_CONFIRMER, CERTAIN, Etude, Piece, apercu, ligne_ecriture, lire_pieces, meme_nom

PAS_DES_FACTURES = ("KBIS", "STATUTS", "BAIL", "EMPRUNT", "PV_AG", "RELEVE", "RELEVES", "BANQUE", "CONTRAT", "PAIE", "SOCIAL", "FISCAL", "JURIDIQUE")
_TAUX_LOCAUX = {"METROPOLE": (20.0, 10.0, 5.5, 2.1, 0.0), "DOM": (8.5, 2.1, 1.75, 1.05, 0.0), "CORSE": VAT_RATES, "SANS_TVA": (0.0,)}
_TVA_EXCLUE = ("6251", "6256")
_DURABLE = ("6063", "6064", "6068", "607", "615", "618")
_SEUIL_IMMO = 50_000  # 500 € HT


def _comptes_du_tiers(ecritures: List[JournalEntry], nom: str, vente: bool) -> tuple:
    """Code tiers et comptes déjà utilisés pour ce nom."""
    collectif, contreparties = ("411", ("70",)) if vente else ("40", ("6", "2"))
    codes: Counter = Counter()
    comptes: Counter = Counter()
    for e in ecritures:
        tiers = next((l for l in e.lines if l.account_num.startswith(collectif) and meme_nom(l.comp_aux_lib or "", nom)), None)
        if not tiers:
            continue
        codes[(tiers.comp_aux_num or "").strip()] += 1
        comptes.update({l.account_num for l in e.lines if l.account_num.startswith(contreparties)})
    codes.pop("", None)
    return (codes.most_common(1)[0][0] if codes else ""), comptes


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    e = Etude(f"Saisie des factures, exercice {fy.millesime}")
    toutes = lire_pieces(db, company.id)
    attente = [p for p in toutes if not p.ecriture_id and p.statut in ("A_TRAITER", "A_VALIDER", "")]
    factures = [p for p in attente if p.categorie not in PAS_DES_FACTURES]
    if len(attente) > len(factures):
        e.nombre("Autres documents de la GED, non concernés", len(attente) - len(factures))
    if not factures:
        e.resume = "aucune facture en attente dans la GED."
        return e

    doublons = compute_company_ged_duplicates_map(db.query(GedDocument).filter(GedDocument.company_id == company.id).all())
    ecritures = db.query(JournalEntry).filter(JournalEntry.company_id == company.id).all()
    par_ref: Dict[str, List[JournalEntry]] = defaultdict(list)
    par_montant: Dict[int, List[JournalEntry]] = defaultdict(list)
    for ecr in ecritures:
        if any(l.account_num.startswith(("6", "2", "70")) for l in ecr.lines):
            par_ref[reference(ecr.piece_ref)].append(ecr)
            par_montant[sum(centimes(l.debit) for l in ecr.lines)].append(ecr)
    regles = {r.siren: r for r in db.query(SupplierOcrRule).filter(SupplierOcrRule.company_id == company.id)}
    tiers_connus = {(t.party_type, t.siren): t.code_aux for t in db.query(ThirdParty).filter(ThirdParty.company_id == company.id) if t.siren}
    plan = {n for (n,) in db.query(Account.number).filter(Account.company_id == company.id)}
    territoire, franchise = vat_territory(company), normal_vat_rate(company) == 0.0

    def ecarter(p: Piece, raison: str, conseil: str) -> None:
        e.signaler("Mise de côté", f"{p.fichier} : {raison}", conseil, p.ttc, p.tiers)

    def deja_saisie(p: Piece, vente: bool) -> Optional[JournalEntry]:
        num = reference(p.numero)
        for ecr in par_ref.get(num, []) if num else []:
            if sum(centimes(l.debit) for l in ecr.lines) == p.ttc or any(meme_nom(p.tiers, l.comp_aux_lib or "") for l in ecr.lines):
                return ecr
        for ecr in par_montant.get(p.ttc, []):
            if abs((ecr.piece_date or ecr.ecriture_date) - p.date) <= timedelta(days=5) and any(meme_nom(p.tiers, t) for t in [ecr.label, *(l.comp_aux_lib or "" for l in ecr.lines)]):
                return ecr
        return None

    saisies = 0
    for p in factures:
        vente = str(p.ocr.get("suggested_journal") or "").upper() == "VE" or str(p.ocr.get("suggested_account") or "").startswith("7")
        try:
            taux = round(float(p.ocr.get("tva_rate")), 2)
        except (TypeError, ValueError):
            taux = None
        info = doublons.get(p.id) or {}
        manque = [nom for nom, v in (("le tiers", p.tiers), ("le numéro", p.numero), ("la date", p.date), ("les montants", p.ttc and p.ht)) if not v]
        if manque:
            ecarter(p, f"{', '.join(manque)} n'a pas été lu." if len(manque) == 1 else f"non lus : {', '.join(manque)}.", "Ouvrez la pièce dans la GED et complétez les champs.")
            continue
        if info.get("is_duplicate"):
            ecarter(p, "doublon d'une autre pièce de la GED.", "Gardez-en une seule, ou indiquez dans la GED que les deux sont valables.")
            continue
        if p.ht + p.tva != p.ttc:
            ecarter(p, f"{euros(p.ht)} HT + {euros(p.tva)} de TVA ne font pas {euros(p.ttc)}.", "Corrigez les montants dans la GED d'après la facture.")
            continue
        taux = taux if p.tva or taux == 0.0 else 0.0
        if p.tva and (taux is None or abs(p.tva - p.ht * taux / 100) > 2):
            ecarter(p, "la TVA ne correspond pas à un taux unique.", "Facture à plusieurs taux : saisissez-la avec une ligne par taux.")
            continue
        if not fy.start_date <= p.date <= fy.end_date:
            ecarter(p, f"datée du {jour(p.date)}, hors de l'exercice.", "Changez d'exercice en haut de l'écran, ou vérifiez la date lue.")
            continue
        if find_vat_lock(db, company.id, fy.id, p.date):
            ecarter(p, f"la période de TVA du {jour(p.date)} est verrouillée.", "Saisissez-la à la main sur la période suivante, avec sa date de pièce.")
            continue
        if not vente and matches_active_company(p.tiers, p.siren, company.name, company.siren):
            ecarter(p, "le fournisseur lu est votre propre société.", "Est-ce une facture de vente ? Corrigez le sens dans la GED.")
            continue
        existante = deja_saisie(p, vente)
        if existante:
            ecarter(p, f"déjà saisie dans l'écriture {existante.ecriture_num} du {jour(existante.ecriture_date)}.", "Rattachez la pièce à cette écriture au lieu de la saisir.")
            e.suite("Chercher les pièces manquantes", "Liste les pièces manquantes")
            continue

        questions: List[str] = []
        code, habituels = _comptes_du_tiers(ecritures, p.tiers, vente)
        code = tiers_connus.get(("CLIENT" if vente else "FOURNISSEUR", p.siren)) or code
        regle = regles.get(p.siren) if len(p.siren) == 9 else None
        propose = str(p.ocr.get("suggested_account") or "").strip()
        if regle and (regle.default_journal_code == "VE") == vente:
            compte, raison = regle.default_account_num, "compte mémorisé pour ce tiers"
        elif len(habituels) == 1:
            compte, raison = next(iter(habituels)), "compte déjà utilisé pour ce tiers"
        else:
            compte = propose or ("706000" if vente else "607000")
            raison = "compte proposé par la lecture de la facture"
            questions.append(f"{'plusieurs comptes déjà utilisés' if habituels else 'premier achat' if not vente else 'première vente'} : le compte {compte} convient-il ?")
        if compte not in plan:
            questions.append(f"le compte {compte} sera ajouté au plan comptable")
        if not code:
            questions.append("nouveau tiers")
        ht, tva, taux_passe = p.ht, p.tva, taux or 0.0
        if not vente and p.tva and (franchise or compte.startswith(_TVA_EXCLUE)):
            ht, tva, taux_passe = p.ttc, 0, 0.0
            questions.append("TVA non déductible " + ("(dossier sans TVA)" if franchise else f"en {compte}") + " : la charge est passée en TTC")
        elif not p.tva and not franchise:
            questions.append("facture sans TVA : franchise, exonération ou autoliquidation ?")
        elif p.tva and taux not in _TAUX_LOCAUX[territoire]:
            questions.append(f"taux de {taux:g} % inhabituel pour ce dossier")
        if not vente and compte.startswith(_DURABLE) and p.ht >= _SEUIL_IMMO and not compte.startswith("607"):
            questions.append("500 € HT ou plus : est-ce un bien à immobiliser ?")

        avoir = bool(p.ocr.get("is_credit_note"))
        immo = compte.startswith(("20", "21", "23"))
        sens = (-1 if vente else 1) * (-1 if avoir else 1)
        libelle = f"{'Avoir' if avoir else 'Facture'} {p.numero}, {p.tiers}"
        lignes = [ligne_ecriture(compte, libelle, sens * ht)]
        if tva:
            lignes.append(ligne_ecriture("445710" if vente else "445620" if immo else "445660", f"TVA {taux_passe:g} %", sens * tva))
        lignes.append(ligne_ecriture("411000" if vente else "404000" if immo else "401000", libelle, -sens * (ht + tva)))
        motif = f"{'Vente' if vente else 'Achat'} n° {p.numero} du {jour(p.date)}, {raison}" + (f". À confirmer : {' ; '.join(questions)}" if questions else "")
        saisies += ht + tva
        e.groupe(f"ged{p.id}", A_CONFIRMER if questions else CERTAIN, p.tiers, motif, p.ttc, {"type": "SAISIR_PIECE", "piece": {
            "doc_id": p.id, "account_num": compte, "journal_code": "VE" if vente else "AC", "supplier_name": p.tiers[:120], "invoice_number": p.numero[:40],
            "siren": p.siren, "issue_date": p.date.isoformat(), "amount_ht": ht / 100, "amount_tva": tva / 100, "amount_ttc": (ht + tva) / 100,
            "tva_rate": taux_passe, "is_credit_note": avoir, "comp_aux_num": code, "memorize_rule": True,
        }}, ecriture=apercu(lignes), compte=compte)

    e.nombre("Factures en attente", len(factures))
    e.nombre("Prêtes à saisir", len(e.groupes))
    e.nombre("Mises de côté", len(e.signalements))
    e.montant("Total TTC proposé", saisies)
    e.resume = f"{len(factures)} factures en attente, {len(e.groupes)} prêtes à saisir pour {euros(saisies)} TTC, {len(e.signalements)} mises de côté."
    return e
