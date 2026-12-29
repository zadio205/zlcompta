"""Relecture de l'annexe des comptes annuels : tableaux, concordance avec les comptes, phrases à confirmer. Ne modifie rien."""
from typing import List

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import Company, FiscalYear, FixedAsset
from .accounting import compute_financial_statements, compute_trial_balance
from .annual_legal import SIZE_LABELS, LegalCase
from .plaquette_cerfa import _compute_form_data_map

_TABLES = {
    "immobilisations": ("immo_rows", ["Poste", "Début", "Augmentations", "Diminutions", "Clôture"]),
    "amortissements": ("amort_rows", ["Poste", "Cumul début", "Dotations", "Cumul clôture", "Valeur nette"]),
    "creances": ("creances_rows", ["Poste", "Montant", "À un an au plus", "À plus d'un an"]),
    "dettes": ("dettes_rows", ["Poste", "Montant", "À un an au plus", "De un à cinq ans", "À plus de cinq ans"]),
    "capitaux_propres": ("cp_rows", ["Poste", "Clôture N-1", "Variation", "Clôture N"]),
    "provisions": ("provisions_rows", ["Poste", "Début", "Dotations", "Reprises", "Clôture"]),
    "regularisations": ("reguls_rows", ["Poste", "Montant"]),
    "chiffre_affaires": ("ca_rows", ["Poste", "Exercice N", "Exercice N-1"]),
    "personnel": ("personnel_rows", ["Poste", "Donnée"]),
    "resultat_fiscal": ("is_rows", ["Poste", "Montant"]),
}

# Phrases que le PDF imprime d'office, sans les avoir vérifiées (`render_annexe_legale_pdf`)
_CLAIMS = (
    ("1.2", "Événements postérieurs", "Aucun événement significatif intervenu entre la date de clôture de l'exercice et la date d'arrêté des comptes"),
    ("2.2", "Amortissement linéaire", "calculés suivant le mode linéaire"),
    ("5", "Capital libéré", "entièrement libéré"),
    ("8.2", "Cautions et sûretés", "Aucune caution, aval ou sûreté réelle significative donnée ou reçue"),
    ("8.3", "Indemnités de retraite", "le montant de l'engagement hors bilan n'est pas jugé significatif"),
    ("8.4", "Parties liées", "ont été conclues à des conditions normales de marché"),
)


def _size(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """Une micro-entreprise n'établit pas d'annexe (art. L123-16-1 du code de commerce), sauf activités exclues de l'allègement."""
    try:
        case = LegalCase(db, company_id, fiscal_year_id)
    except HTTPException:
        return {"taille": None, "obligatoire": None}
    if case.size is None:
        return {"taille": None, "obligatoire": True if case.file.relief_excluded else None}
    return {"taille": SIZE_LABELS[case.size], "obligatoire": case.size != "MICRO" or bool(case.file.relief_excluded)}


def review_annex(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    forms, _engine = _compute_form_data_map(db, company, fy, read_only=True)
    annex = forms["PLAQUETTE-ANNEXE"]
    meta, totals = annex["meta"], annex["meta"]["totaux"]
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    actif, passif, income = stmts["bilan"]["actif"], stmts["bilan"]["passif"], stmts["compte_de_resultat"]
    assets = db.query(FixedAsset).filter(FixedAsset.company_id == company_id).all()
    points: List[dict] = []

    def point(code: str, label: str, **more) -> None:
        points.append({"code": code, "libelle": label, **more})

    def booked(*prefixes: str) -> float:
        return round(sum(r["solde_net"] for r in balance if r["account_num"].startswith(prefixes)), 2)

    gross = sum(actif[f"immobilisations_{kind}"]["brut"] for kind in ("incorporelles", "corporelles", "financieres"))
    controls = [
        {"libelle": label, "annexe": totals[key], "comptes": round(expected, 2), "ecart": round(totals[key] - expected, 2)}
        for label, key, expected in (
            ("Immobilisations brutes", "immobilisations", gross),
            ("Capitaux propres", "capitaux_propres", passif["total_capitaux_propres"]),
            ("Dettes", "dettes", passif["total_dettes"]),
            ("Chiffre d'affaires", "chiffre_affaires", income["chiffre_affaires"]),
        )
    ]
    wrong = [c["libelle"] for c in controls if abs(c["ecart"]) >= 0.01]
    if wrong:
        point("TABLEAU_NON_CONCORDANT", f"Tableau différent des comptes : {', '.join(wrong)}.")
    if abs(stmts["bilan"]["ecart_equilibre"]) >= 0.01:
        point("BILAN_DESEQUILIBRE", "Le bilan n'est pas équilibré.", ecart=stmts["bilan"]["ecart_equilibre"])
    open_debt = totals["dettes_echeance_a_preciser"]
    if open_debt:
        point("ECHEANCES_A_PRECISER", "Dettes financières sans échéance connue : tableau d'emprunt absent ou différent du 164, ou compte courant d'associé.", montant=open_debt)
    if not meta["effectif"] and booked("641") > 0:
        point("EFFECTIF", "Effectif moyen à zéro alors que des salaires sont comptabilisés.", salaires=booked("641"))
    if booked("612") > 0 and not meta["leasing_contracts"]:
        point("CREDIT_BAIL_SANS_CONTRAT", "Redevances de crédit-bail sans contrat suivi : les engagements restants manquent.", redevances=booked("612"))
    shares = sum(float(a.get("shares_pct") or 0) for a in meta["associates"])
    if not meta["associates"] or abs(shares - 100) > 0.5:
        point("ASSOCIES", "Associés absents de la fiche du dossier, ou parts différentes de 100 %.", total_parts=round(shares, 2))
    if not db.query(FiscalYear.id).filter(FiscalYear.company_id == company_id, FiscalYear.millesime == fy.millesime - 1).first():
        point("EXERCICE_PRECEDENT_ABSENT", "Pas d'exercice précédent dans ZLCompta : les colonnes de début d'exercice et N-1 ne sont pas fiables, sauf première année d'activité.")
    sold = [a.name for a in assets if a.disposal_date and fy.start_date <= a.disposal_date <= fy.end_date]
    if sold:
        point("SORTIES_D_IMMOBILISATIONS", "Le tableau 3.1 montre la variation nette : séparez les acquisitions des sorties.", biens=sold)
    uneven = [a.name for a in assets if a.is_active and a.method == "DEGRESSIF"]
    # Une sortie reprend des amortissements sans dotation : la comparaison ne vaut que sans sortie
    if not sold and abs(totals["variation_amortissements"] - income["dotations_amortissements"]) >= 1:
        point("DOTATIONS_NON_CONCORDANTES", "Tableau 3.2 : la hausse des amortissements cumulés n'est pas la dotation passée en charge.",
              variation_des_cumuls=totals["variation_amortissements"], dotations_en_charge=income["dotations_amortissements"])
    if uneven:
        point("AMORTISSEMENT_NON_LINEAIRE", "La note 2.2 annonce un amortissement linéaire, ces biens suivent un autre mode.", biens=uneven)
    if booked("109") > 0 or booked("1011") < 0:
        point("CAPITAL_NON_LIBERE", "La note 5 annonce un capital entièrement libéré, la comptabilité montre une part non appelée.", montant=max(booked("109"), -booked("1011")))

    return {
        "exercice": fy.label,
        "exercice_cloture": bool(fy.is_closed),
        **_size(db, company_id, fiscal_year_id),
        "notes": [{"code": r["code"], "intitule": r["label"], "contenu": " ".join(r["cols"])} for r in annex["rows"]],
        "tableaux": {name: {"colonnes": columns, "lignes": meta[key]} for name, (key, columns) in _TABLES.items()},
        "controles": controls,
        "points_a_regler": points,
        "affirmations_a_confirmer": [{"note": n, "sujet": subject, "texte": text} for n, subject, text in _CLAIMS],
    }
