"""
Mission « Immobilisations » : un fichier égal à la comptabilité, compte par compte, et des dotations passées une seule fois.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from sqlalchemy.orm import Session

from ...models import Company, FiscalYear, FixedAsset
from ..assets import depreciation_lines, get_assets_full_overview, is_non_depreciable_account
from .commun import centimes, euros, jour, lire_lignes, total
from .etude import A_CONFIRMER, CERTAIN, Etude, apercu

_CHARGES = ("6063", "6064", "6068", "615", "618")
_SEUIL = 50_000  # 500 € HT par unité (BOI-BIC-CHG-20-30-10)


def analyser(db: Session, company: Company, fy: FiscalYear, demande: dict) -> Etude:
    e = Etude(f"Immobilisations et amortissements, exercice {fy.millesime}")
    vue = get_assets_full_overview(db, company.id, fy.id)
    biens = db.query(FixedAsset).filter(FixedAsset.company_id == company.id).order_by(FixedAsset.id).all()
    actifs = [b for b in biens if b.is_active]

    # 1. Acquisitions sans fiche
    en_fiche = Counter((b.asset_account, centimes(b.acquisition_value)) for b in biens)
    fiches_manquantes = defaultdict(int)
    for l in lire_lignes(db, company.id, ["20", "21"], fiscal_year_id=fy.id):
        if l.a_nouveau or l.montant <= 0:
            continue
        if en_fiche[(l.compte, l.montant)]:
            en_fiche[(l.compte, l.montant)] -= 1
            continue
        fiches_manquantes[l.compte] += l.montant
        nom = l.libelle or l.piece
        durees = {b.useful_life_years for b in biens if b.asset_account == l.compte and b.method == "LINEAIRE"}
        fixe = is_non_depreciable_account(l.compte)
        if len(durees) != 1 and not fixe:
            e.signaler("Bien sans fiche", f"{nom}, {euros(l.montant)} en {l.compte} le {jour(l.date)}.",
                       "Créez la fiche dans l'écran Immobilisations : aucun bien semblable du dossier ne donne la durée.", l.montant, lignes=[l.resume()])
            continue
        duree = 1 if fixe else durees.pop()
        motif = f"Bien comptabilisé en {l.compte} sans fiche. "
        motif += "Ce compte ne s'amortit pas." if fixe else f"Proposé : linéaire sur {duree} ans, comme les autres biens du {l.compte}, mis en service le {jour(l.date)}. Est-ce exact ?"
        e.groupe(f"fiche{l.id}", A_CONFIRMER, nom, motif, l.montant, {"type": "FICHE_IMMO", "fiche": {
            "nom": nom[:200], "compte": l.compte, "date": l.date.isoformat(), "valeur": l.montant / 100, "duree": duree,
            "methode": "NON_AMORTISSABLE" if fixe else "LINEAIRE",
        }}, lignes=[l.resume()], compte=l.compte)

    # 2. Dotations qui restent à passer
    lignes, _ = depreciation_lines(db, fy, actifs)
    reprise = sum(centimes(l["debit"]) for l in lignes if l["account_num"].startswith("145"))
    disponible = -total(lire_lignes(db, company.id, ["145"], fiscal_year_id=fy.id))
    derogatoire = reprise <= disponible + 1
    if not derogatoire:
        e.signaler("Amortissement dérogatoire", f"Reprise de {euros(reprise)}, alors que le 145 n'a que {euros(disponible)} au crédit.",
                   "Vérifiez l'à-nouveau du 145. Seules les dotations économiques sont proposées.", reprise)
        lignes, _ = depreciation_lines(db, fy, actifs, False)
    a_passer = sum(centimes(l["debit"]) for l in lignes)
    if lignes:
        termine = fy.end_date <= date.today()
        motif = f"{len(lignes) // 2} dotation(s) calculée(s) d'après les fiches, au {jour(fy.end_date)}."
        if fiches_manquantes:
            motif += " Les biens sans fiche n'y sont pas : relancez la mission après avoir créé leurs fiches."
        if not termine:
            motif += " L'exercice n'est pas terminé : voulez-vous déjà les passer ?"
        e.groupe("dotations", CERTAIN if termine else A_CONFIRMER, "Dotations aux amortissements", motif, a_passer,
                 {"type": "DOTATIONS", "derogatoire": derogatoire, "lignes": lignes}, ecriture=apercu(lignes))

    # 3. Rapprochement du fichier et de la comptabilité, hors ce qui est proposé ci-dessus
    attendu = defaultdict(int)
    for l in lignes:
        attendu[l["account_num"]] += centimes(l["debit"]) or centimes(l["credit"])
    ecarts = 0
    for r in vue["reconciliation"]:
        compte, ecart = r["account_num"], centimes(r["ecart"])  # fichier moins comptabilité
        inexplique = ecart + fiches_manquantes[compte] if compte.startswith("2") and not compte.startswith("28") else ecart - attendu[compte]
        if abs(inexplique) < 5 or compte.startswith("145"):
            continue
        ecarts += 1
        if compte.startswith("28"):
            conseil = "Comparez l'à-nouveau et les fiches : cumul repris, durée ou date modifiés. Ne passez pas de complément sans explication."
        elif compte.startswith("681"):
            conseil = "Une dotation a été saisie à la main, ou une fiche a changé après la dotation."
        elif inexplique > 0:
            conseil = "Fiche en double, bien vendu, ou facture passée en charge."
        else:
            conseil = "Un bien ancien n'a pas de fiche : créez-la d'après l'à-nouveau."
        e.signaler("Écart entre le fichier et la comptabilité", f"{compte} : {euros(centimes(r['montant_fichier_immo']))} au fichier, "
                   f"{euros(centimes(r['montant_comptabilite']))} en comptabilité.", conseil, inexplique)

    # 4. Charges à immobiliser
    grosses = [l for l in lire_lignes(db, company.id, _CHARGES, fiscal_year_id=fy.id) if l.montant >= _SEUIL]
    if grosses:
        e.signaler("Charges de 500 € HT ou plus", f"{len(grosses)} ligne(s) en petit équipement, entretien ou divers, pour {euros(total(grosses))}.",
                   "Un bien durable s'immobilise. Une réparation qui n'allonge pas la durée de vie reste en charge.", total(grosses), lignes=[l.resume() for l in grosses])
    e.nombre("Biens en fiche", len(actifs))
    e.montant("Valeur brute des fiches", centimes(vue["summary"]["total_brut"]))
    e.montant("Valeur nette des fiches", centimes(vue["summary"]["total_vnc"]))
    e.montant("Dotations restant à passer", a_passer)
    sans_fiche = sum(fiches_manquantes.values())
    e.resume = f"{euros(a_passer)} de dotations à passer, " + (f"{euros(sans_fiche)} d'acquisitions sans fiche, " if sans_fiche else "") + (
        f"{ecarts} écart(s) à expliquer." if ecarts else "fichier et comptabilité concordent par ailleurs.")
    return e
