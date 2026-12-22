"""
Référentiel Officiel & Évolutif des Millésimes Fiscaux & Comptables DGFiP / EDIFICAS (2024, 2025, 2026, et mises à jour annuelles).
- Paramètres fiscaux vérifiés sur impots.gouv.fr, bofip.impots.gouv.fr et edificas.org.
- Stockage déclaratif JSON dans backend/data/millesimes/{year}.json pour mise à jour annuelle sans modifier le code :
  clonage N -> N+1, édition directe des taux/dates/révisions CERFA, import/export de packs JSON.
"""
import copy
import json
import os
import shutil
from pathlib import Path
from typing import Dict, List, Optional
from .database import DATA_DIR as APP_DATA_DIR
from .millesime_schemas import build_default_tables_schema, build_modular_schema_packs

DATA_DIR = APP_DATA_DIR / "millesimes"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Copie initiale des fichiers millésimes embarqués (.app ou dépôt backend/data/millesimes) vers DATA_DIR si absents
_bundled_data_root = os.environ.get("ZLCOMPTA_BUNDLED_DATA_DIR", "").strip()
_bundled_millesimes = (
    Path(_bundled_data_root).expanduser() / "millesimes"
    if _bundled_data_root
    else Path(__file__).resolve().parent.parent / "data" / "millesimes"
)
if _bundled_millesimes.is_dir() and _bundled_millesimes.resolve() != DATA_DIR.resolve():
    for _src in _bundled_millesimes.rglob("*.json"):
        _rel = _src.relative_to(_bundled_millesimes)
        _dst = DATA_DIR / _rel
        if not _dst.exists():
            _dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(_src, _dst)


def _default_forms_registry() -> List[dict]:
    """Registre exhaustif des formulaires officiels DGFiP (Plaquette + Réel Normal 15949 + Réel Simplifié 15948 + Annexes)."""
    return [
        # === PLAQUETTE COMPTABLE ANNUELLE ===
        {
            "code": "PLAQUETTE-COUV",
            "title": "Page de garde — Comptes Annuels",
            "category": "PLAQUETTE",
            "cerfa_base": "OEC-COUV",
            "edifact_code": "",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "Plaquette Comptable — Présentation générale",
        },
        {
            "code": "PLAQUETTE-ATTEST",
            "title": "Attestation de l'Expert-Comptable (Norme NP 2300)",
            "category": "PLAQUETTE",
            "cerfa_base": "OEC-NP2300",
            "edifact_code": "",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "Norme OEC NP 2300 — Mission de présentation",
        },
        {
            "code": "PLAQUETTE-SIG",
            "title": "Soldes Intermédiaires de Gestion (SIG), CAF & Ratios",
            "category": "PLAQUETTE",
            "cerfa_base": "OEC-SIG",
            "edifact_code": "",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "PCG 2025 (ANC 2022-06)",
        },
        {
            "code": "PLAQUETTE-ANNEXE",
            "title": "Annexe Légale aux Comptes Annuels (Code de commerce & PCG)",
            "category": "PLAQUETTE",
            "cerfa_base": "PCG-ANNEXE",
            "edifact_code": "",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "Code de commerce art. L.123-12 à L.123-17 & R.123-195",
        },
        # === DÉCLARATION DE RÉSULTAT (IS ou IR/BIC) ===
        {
            "code": "2065-SD",
            "title": "Impôt sur les Sociétés — Déclaration de résultats",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "11084",
            "edifact_code": "2065      ",
            "regimes": ["ALL"],
            "tax_systems": ["IS"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 223 du CGI",
        },
        {
            "code": "2065-bis-SD",
            "title": "Annexe à la déclaration 2065 (Répartition produits, rémunérations, divers)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "11084",
            "edifact_code": "2065BIS   ",
            "regimes": ["ALL"],
            "tax_systems": ["IS"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 223 du CGI",
        },
        {
            "code": "2031-SD",
            "title": "Déclaration de résultats BIC (Impôt sur le Revenu)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "11085",
            "edifact_code": "2031      ",
            "regimes": ["REEL_NORMAL", "REEL_SIMPLIFIE"],
            "tax_systems": ["IR"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        # === LIASSE BNC — PROFESSIONS LIBÉRALES (CERFA 11176 / 11177 / 11178 / 15945) ===
        {
            "code": "2035-SD",
            "title": "Déclaration contrôlée BNC — Synthèse & Immobilisations",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "11176",
            "edifact_code": "2035      ",
            "regimes": ["BNC"],
            "tax_systems": ["IR"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 97 du CGI",
        },
        {
            "code": "2035-A-SD",
            "title": "Compte de Résultat Fiscal BNC — Recettes & Dépenses (AA à CB)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "11177",
            "edifact_code": "2035A     ",
            "regimes": ["BNC"],
            "tax_systems": ["IR"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 97 du CGI",
        },
        {
            "code": "2035-B-SD",
            "title": "Compte de Résultat Fiscal BNC — Détermination du Résultat (CC à CR)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "11178",
            "edifact_code": "2035B     ",
            "regimes": ["BNC"],
            "tax_systems": ["IR"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 97 du CGI",
        },
        {
            "code": "2035-E-SD",
            "title": "Détermination de la Valeur Ajoutée produite — BNC (CVAE > 152 500 €)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15945",
            "edifact_code": "2035E     ",
            "regimes": ["BNC"],
            "tax_systems": ["IR"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 1586 sexies du CGI",
        },
        # === LIASSE SCI — SOCIÉTÉS IMMOBILIÈRES NON SOUMISES À L'IS (CERFA 10338 / 14349) ===
        {
            "code": "2072-S-SD",
            "title": "Déclaration simplifiée des sociétés immobilières non soumises à l'IS",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "10338",
            "edifact_code": "2072S     ",
            "regimes": ["SCI"],
            "tax_systems": ["IR"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 46 C annexe III du CGI",
        },
        {
            "code": "2072-S-A1-SD",
            "title": "Annexe 1 (2072-S) — Détermination des revenus par immeuble",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "10338",
            "edifact_code": "2072SA1   ",
            "regimes": ["SCI"],
            "tax_systems": ["IR"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 46 C annexe III du CGI",
        },
        {
            "code": "2072-S-A2-SD",
            "title": "Annexe 2 (2072-S) — Liste des associés et quote-part de résultat",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "10338",
            "edifact_code": "2072SA2   ",
            "regimes": ["SCI"],
            "tax_systems": ["IR"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 46 C annexe III du CGI",
        },
        {
            "code": "2072-C-SD",
            "title": "Déclaration complète des sociétés immobilières non soumises à l'IS",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "14349",
            "edifact_code": "2072C     ",
            "regimes": ["SCI"],
            "tax_systems": ["IR"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 46 C annexe III du CGI",
        },
        # === LIASSE RÉEL NORMAL (CERFA 15949 — 2050 à 2059-G) ===
        {
            "code": "2050-SD",
            "title": "Bilan — Actif (AA à CO)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2050      ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2051-SD",
            "title": "Bilan — Passif avant répartition (DA à EE)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2051      ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2052-SD",
            "title": "Compte de Résultat de l'exercice en liste (FA à GV)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2052      ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2053-SD",
            "title": "Compte de Résultat — suite (HA à HN)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2053      ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2054-SD",
            "title": "Immobilisations (IN à LN)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2054      ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2054-bis-SD",
            "title": "Tableau des écarts de réévaluation sur immobilisations amortissables",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2054BIS   ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2055-SD",
            "title": "Amortissements (PE à QN)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2055      ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2056-SD",
            "title": "Provisions inscrites au bilan (TN à VU)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2056      ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2057-SD",
            "title": "État des échéances des créances et des dettes à la clôture (UT à VY)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2057      ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2058-A-SD",
            "title": "Détermination du résultat fiscal (WA à XN)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2058A     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2058-B-SD",
            "title": "Déficits, indemnités pour congés à payer et provisions non déductibles",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2058B     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2058-C-SD",
            "title": "Tableau d'affectation du résultat et renseignements divers",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2058C     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2059-A-SD",
            "title": "Détermination des plus et moins-values",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2059A     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2059-B-SD",
            "title": "Affectation des plus-values à court terme et fusion / apport",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2059B     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2059-C-SD",
            "title": "Suivi des moins-values à long terme",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2059C     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2059-D-SD",
            "title": "Réserve spéciale des plus-values à long terme & provisions fluctuations",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2059D     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2059-E-SD",
            "title": "Détermination des effectifs et de la valeur ajoutée (CVAE)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2059E     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 53 A du CGI",
        },
        {
            "code": "2059-F-SD",
            "title": "Composition du capital social (Détenteurs ≥ 10 %)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2059F     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Art. 38 annexe III CGI",
        },
        {
            "code": "2059-G-SD",
            "title": "Filiales et participations (Participations ≥ 10 %)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15949",
            "edifact_code": "2059G     ",
            "regimes": ["REEL_NORMAL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Art. 38 annexe III CGI",
        },
        # === LIASSE RÉEL SIMPLIFIÉ (CERFA 15948 — 2033-A à 2033-G) ===
        {
            "code": "2033-A-SD",
            "title": "Bilan Simplifié — Actif & Passif (010 à 180)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15948",
            "edifact_code": "2033A     ",
            "regimes": ["REEL_SIMPLIFIE"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 302 septies A bis du CGI",
        },
        {
            "code": "2033-B-SD",
            "title": "Compte de Résultat Simplifié de l'exercice (210 à 370)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15948",
            "edifact_code": "2033B     ",
            "regimes": ["REEL_SIMPLIFIE"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 302 septies A bis du CGI",
        },
        {
            "code": "2033-C-SD",
            "title": "Immobilisations, Amortissements, Plus-values et Moins-values (400 à 590)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15948",
            "edifact_code": "2033C     ",
            "regimes": ["REEL_SIMPLIFIE"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 302 septies A bis du CGI",
        },
        {
            "code": "2033-D-SD",
            "title": "Relevé des Provisions, Amortissements dérogatoires, Déficits (600 à 984)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15948",
            "edifact_code": "2033D     ",
            "regimes": ["REEL_SIMPLIFIE"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 302 septies A bis du CGI",
        },
        {
            "code": "2033-E-SD",
            "title": "Détermination des effectifs et de la valeur ajoutée (105 à 117)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15948",
            "edifact_code": "2033E     ",
            "regimes": ["REEL_SIMPLIFIE"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 302 septies A bis du CGI",
        },
        {
            "code": "2033-F-SD",
            "title": "Composition du capital social (Détenteurs ≥ 10 %)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15948",
            "edifact_code": "2033F     ",
            "regimes": ["REEL_SIMPLIFIE"],
            "tax_systems": ["ALL"],
            "mandatory": True,
            "edi_tdfc_eligible": True,
            "cgi_article": "Art. 38 annexe III CGI",
        },
        {
            "code": "2033-G-SD",
            "title": "Filiales et participations (Participations ≥ 10 %)",
            "category": "LIASSE_OBLIGATOIRE",
            "cerfa_base": "15948",
            "edifact_code": "2033G     ",
            "regimes": ["REEL_SIMPLIFIE"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Art. 38 annexe III CGI",
        },
        # === ANNEXES FISCALES & CRÉDITS D'IMPÔT ===
        {
            "code": "2067-SD",
            "title": "Relevé de frais généraux (Rémunérations, cadeaux, réceptions)",
            "category": "ANNEXE_FISCALE",
            "cerfa_base": "11093",
            "edifact_code": "2067      ",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 54 quater du CGI",
        },
        {
            "code": "2069-RCI-SD",
            "title": "Réductions et crédits d'impôt de l'exercice (Tableau récapitulatif)",
            "category": "ANNEXE_FISCALE",
            "cerfa_base": "15252",
            "edifact_code": "2069RCI   ",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Art. 49 septies M annexe III CGI",
        },
        {
            "code": "2069-A-SD",
            "title": "Crédit d'impôt recherche (CIR) & Innovation (CII)",
            "category": "ANNEXE_FISCALE",
            "cerfa_base": "11081",
            "edifact_code": "2069A     ",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 244 quater B du CGI",
        },
        {
            "code": "2069-M-FC-SD",
            "title": "Crédit d'impôt pour dépenses de formation des dirigeants",
            "category": "ANNEXE_FISCALE",
            "cerfa_base": "12635",
            "edifact_code": "2069M     ",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 244 quater M du CGI",
        },
        # === LIQUIDATION IS, CVAE & TAXES ASSISES ===
        {
            "code": "2571-SD",
            "title": "Impôt sur les Sociétés — Relevé d'acompte",
            "category": "IMPOT_PAIEMENT",
            "cerfa_base": "12403",
            "edifact_code": "2571      ",
            "regimes": ["ALL"],
            "tax_systems": ["IS"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "Article 1668 du CGI (EDI-PAIEMENT)",
        },
        {
            "code": "2572-SD",
            "title": "Impôt sur les Sociétés — Relevé de solde",
            "category": "IMPOT_PAIEMENT",
            "cerfa_base": "12404",
            "edifact_code": "2572      ",
            "regimes": ["ALL"],
            "tax_systems": ["IS"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "Article 1668 du CGI (EDI-PAIEMENT)",
        },
        {
            "code": "2573-SD",
            "title": "Demande de remboursement de créances IS (CIR, CII, Carry-back)",
            "category": "IMPOT_PAIEMENT",
            "cerfa_base": "12486",
            "edifact_code": "2573      ",
            "regimes": ["ALL"],
            "tax_systems": ["IS"],
            "mandatory": False,
            "edi_tdfc_eligible": True,
            "cgi_article": "Article 199 ter B du CGI",
        },
        {
            "code": "1329-DEF",
            "title": "CVAE — Déclaration de liquidation et de régularisation",
            "category": "IMPOT_PAIEMENT",
            "cerfa_base": "14357",
            "edifact_code": "1329DEF   ",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "Article 1586 octies du CGI",
        },
        {
            "code": "2502-SD",
            "title": "Taxe sur les salaires — Déclaration annuelle de liquidation",
            "category": "IMPOT_PAIEMENT",
            "cerfa_base": "11824",
            "edifact_code": "2502      ",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "Article 231 du CGI",
        },
    ]


DEFAULT_MILLESIMES: Dict[int, dict] = {
    2024: {
        "millesime": 2024,
        "label": "Millésime 2024 — Campagne DGFiP 2024 (PCG 2014 pré-réforme)",
        "pcg_version": "PCG_2014_LEGACY",
        "anc_2022_06_active": False,
        "edifact_version": "D00B",
        "campaign_open_tdfc": "2024-04-01",
        "campaign_open_tva": "2024-02-01",
        "campaign_open_paiement": "2024-03-01",
        "dgfip_acceptance_deadline": "2025-03-31",
        "official_source_url": "https://www.impots.gouv.fr/professionnel/cahiers-des-charges-edi",
        "edificas_url": "https://www.edificas.org",
        "cerfa_revisions": {
            "15949": "15949*06",
            "15948": "15948*06",
            "11084": "11084*25",
            "11085": "11085*26",
            "10963": "10963*26",
            "11417": "11417*25",
            "12403": "12403*22",
            "12404": "12404*22",
            "12486": "12486*17",
            "15252": "15252*09",
            "11081": "11081*26",
            "12635": "12635*16",
            "14357": "14357*14",
            "11824": "11824*24",
            "11093": "11093*26",
            "11176": "11176*26",
            "11177": "11177*26",
            "11178": "11178*26",
            "15945": "15945*06",
            "10338": "10338*26",
            "14349": "14349*15",
        },
        "cerfa_catalog": {
            "2065-SD": "Cerfa 11084*25 (Déclaration IS)",
            "2050-2059": "Cerfa 15949*06 (Liasse Réel Normal — Notice 2032-NOT-SD)",
            "2033-A-G": "Cerfa 15948*06 (Liasse Réel Simplifié)",
            "3310-CA3-SD": "Cerfa 10963*26 (TVA Réel Normal)",
            "3517-S-SD": "Cerfa 11417*25 (TVA CA12 Réel Simplifié)",
            "2571-SD": "Cerfa 12403*22 (Acomptes IS)",
            "2572-SD": "Cerfa 12404*22 (Relevé de solde IS)",
            "2573-SD": "Cerfa 12486*17 (Remboursement créances IS)",
            "2069-RCI-SD": "Cerfa 15252*09 (Récapitulatif réductions & crédits d'impôt)",
            "2069-A-SD": "Cerfa 11081*26 (CIR / CII)",
            "1329-AC": "Cerfa 14031*14 (Acomptes CVAE)",
            "1329-DEF": "Cerfa 14357*14 (Liquidation CVAE)",
            "2501-SD": "Cerfa 11060*24 (Acomptes Taxe sur les salaires)",
            "2502-SD": "Cerfa 11824*24 (Liquidation annuelle Taxe sur les salaires)",
            "2067-SD": "Cerfa 11093*26 (Relevé des frais généraux)",
        },
        "is_reduced_rate": 0.15,
        "is_reduced_threshold": 42500.0,
        "is_normal_rate": 0.25,
        "cebge_active": False,
        "cebge_threshold": None,
        "cir_operating_rate": 0.43,
        "cii_rate": 0.30,
        "tva_rates": [20.0, 10.0, 5.5, 2.1, 0.0],
        "cvae_rate_max": 0.0028,
        "cvae_surtax_2025": 0.0,
        "ts_brackets": {"t1_max": 8985.0, "t2_max": 17936.0, "osbl_abatement": 23616.0},
        "e_invoicing_status": "Non obligatoire (préparation PDP/PPF)",
        "notes": [
            "Identification EDI-TDFC obligatoire par couple SIREN + ROF (ex. IS1, TVA1).",
            "Comptes 79x (transferts de charges) encore autorisés ; cessions immo en 675/775.",
            "CIR : forfait frais de fonctionnement personnel à 43 % ; CII PME à 30 %.",
            "CVAE : taux maximal 0,28 % ; Taxe sur les salaires : 8 985 € / 17 936 €.",
        ],
        "forms_registry": _default_forms_registry(),
        "tables_schema": build_default_tables_schema(anc_2022_06_active=False),
    },
    2025: {
        "millesime": 2025,
        "label": "Millésime 2025 — Campagne DGFiP 2025 (PCG ANC 2022-06 & LF 2025 n° 2025-127)",
        "pcg_version": "PCG_2025_ANC_2022_06",
        "anc_2022_06_active": True,
        "edifact_version": "D00B",
        "campaign_open_tdfc": "2025-04-01",
        "campaign_open_tva": "2025-02-01",
        "campaign_open_paiement": "2025-03-01",
        "dgfip_acceptance_deadline": "2026-04-01",
        "official_source_url": "https://www.impots.gouv.fr/professionnel/cahiers-des-charges-edi",
        "edificas_url": "https://www.edificas.org",
        "cerfa_revisions": {
            "15949": "15949*07",
            "15948": "15948*07",
            "11084": "11084*26",
            "11085": "11085*27",
            "10963": "10963*27",
            "11417": "11417*26",
            "12403": "12403*23",
            "12404": "12404*23",
            "12486": "12486*18",
            "15252": "15252*10",
            "11081": "11081*27",
            "12635": "12635*17",
            "14357": "14357*15",
            "11824": "11824*25",
            "11093": "11093*27",
            "11176": "11176*27",
            "11177": "11177*27",
            "11178": "11178*27",
            "15945": "15945*07",
            "10338": "10338*27",
            "14349": "14349*16",
        },
        "cerfa_catalog": {
            "2065-SD": "Cerfa 11084*26 (Déclaration IS — Millésime 2025)",
            "2050-2059": "Cerfa 15949*07 (Liasse Réel Normal — PCG ANC 2022-06)",
            "2033-A-G": "Cerfa 15948*07 (Liasse Réel Simplifié — PCG ANC 2022-06)",
            "3310-CA3-SD": "Cerfa 10963*27 (TVA Réel Normal)",
            "3517-S-SD": "Cerfa 11417*26 (TVA CA12 Réel Simplifié)",
            "2571-SD": "Cerfa 12403*23 (Acomptes IS + acompte CEBGE si CA ≥ 1 Md€)",
            "2572-SD": "Cerfa 12404*23 (Relevé de solde IS — LF 2025)",
            "2573-SD": "Cerfa 12486*18 (Remboursement créances IS)",
            "2069-RCI-SD": "Cerfa 15252*10 (Réductions & crédits d'impôt)",
            "2069-A-SD": "Cerfa 11081*27 (CIR 40 % dès 15/02/2025 / CII 20 %)",
            "1329-AC": "Cerfa 14031*15 (Acomptes CVAE + contribution 47,4 %)",
            "1329-DEF": "Cerfa 14357*15 (Liquidation CVAE 0,19 % + contribution compl.)",
            "2501-SD": "Cerfa 11060*25 (Acomptes Taxe sur les salaires)",
            "2502-SD": "Cerfa 11824*25 (Liquidation Taxe sur les salaires 2025)",
            "2067-SD": "Cerfa 11093*27 (Relevé des frais généraux)",
        },
        "is_reduced_rate": 0.15,
        "is_reduced_threshold": 42500.0,
        "is_normal_rate": 0.25,
        "cebge_active": True,
        "cebge_threshold": 1_000_000_000.0,
        "cir_operating_rate": 0.40,
        "cii_rate": 0.20,
        "tva_rates": [20.0, 10.0, 5.5, 2.1, 0.0],
        "cvae_rate_max": 0.0019,
        "cvae_surtax_2025": 0.474,
        "ts_brackets": {"t1_max": 9147.0, "t2_max": 18258.0, "osbl_abatement": 24041.0},
        "e_invoicing_status": "Préparation PDP/PA — obligatoire réception 1er sept. 2026",
        "notes": [
            "Règlement ANC n° 2022-06 applicable dès le 01/01/2025 : suppression des comptes 79x, cessions en 657/757.",
            "Loi de finances 2025 (n° 2025-127 du 14/02/2025) : CIR 40 % dès 15/02/2025, CII 20 %, CEBGE CA ≥ 1 Md€.",
            "CVAE 2025 : taux max 0,19 % + contribution complémentaire exceptionnelle 47,4 % (taux effectif 0,28 %).",
            "Millésime 2025 accepté en EDI-TDFC par la DGFiP jusqu'au 01/04/2026.",
        ],
        "forms_registry": _default_forms_registry(),
        "tables_schema": build_default_tables_schema(anc_2022_06_active=True),
    },
    2026: {
        "millesime": 2026,
        "label": "Millésime 2026 — Campagne DGFiP 2026 (EDI-TDFC 01/04/2026 & Factur-X Sept. 2026)",
        "pcg_version": "PCG_2025_ANC_2022_06",
        "anc_2022_06_active": True,
        "edifact_version": "D00B",
        "campaign_open_tdfc": "2026-04-01",
        "campaign_open_tva": "2026-02-09",
        "campaign_open_paiement": "2026-03-15",
        "dgfip_acceptance_deadline": "2027-03-31",
        "official_source_url": "https://www.impots.gouv.fr/professionnel/cahiers-des-charges-edi",
        "edificas_url": "https://www.edificas.org",
        "cerfa_revisions": {
            "15949": "15949*08",
            "15948": "15948*08",
            "11084": "11084*27",
            "11085": "11085*28",
            "10963": "10963*28",
            "11417": "11417*27",
            "12403": "12403*24",
            "12404": "12404*24",
            "12486": "12486*19",
            "15252": "15252*11",
            "11081": "11081*28",
            "12635": "12635*18",
            "14357": "14357*16",
            "11824": "11824*26",
            "11093": "11093*28",
            "11176": "11176*28",
            "11177": "11177*28",
            "11178": "11178*28",
            "15945": "15945*08",
            "10338": "10338*28",
            "14349": "14349*17",
        },
        "cerfa_catalog": {
            "2065-SD": "Cerfa 11084*27 (Déclaration IS — Campagne TDFC 01/04/2026)",
            "2050-2059": "Cerfa 15949*08 (Liasse Réel Normal — Campagne 2026)",
            "2033-A-G": "Cerfa 15948*08 (Liasse Réel Simplifié — Campagne 2026)",
            "2035-SD": "Cerfa 11176*28 (Liasse BNC Déclaration Contrôlée — 2035-A/B/E)",
            "2072-S-SD": "Cerfa 10338*28 (Liasse SCI Simplifiée — 2072-S-A1/A2)",
            "2072-C-SD": "Cerfa 14349*17 (Liasse SCI Complète)",
            "3310-CA3-SD": "Cerfa 10963*28 (TVA Réel Normal — Ouverture EDI-TVA 09/02/2026)",
            "3517-S-SD": "Cerfa 11417*27 (TVA CA12 — Campagne 2026)",
            "2571-SD": "Cerfa 12403*24 (Acomptes IS 2026 + CEBGE si CA ≥ 1,5 Md€)",
            "2572-SD": "Cerfa 12404*24 (Relevé de solde IS — Campagne 2026)",
            "2573-SD": "Cerfa 12486*19 (Remboursement créances IS 2026)",
            "2069-RCI-SD": "Cerfa 15252*11 (Réductions & crédits d'impôt 2026)",
            "2069-A-SD": "Cerfa 11081*28 (CIR 40 % / CII 20 % — Campagne 2026)",
            "1329-AC": "Cerfa 14031*16 (Acomptes CVAE 2026 — taux gelé 0,28 %)",
            "1329-DEF": "Cerfa 14357*16 (Liquidation CVAE 2026 — suppression reportée 2030)",
            "2501-SD": "Cerfa 11060*26 (Acomptes Taxe sur les salaires 2026)",
            "2502-SD": "Cerfa 11824*26 (Liquidation Taxe sur les salaires 2026)",
            "2067-SD": "Cerfa 11093*28 (Relevé des frais généraux 2026)",
        },
        "is_reduced_rate": 0.15,
        "is_reduced_threshold": 42500.0,
        "is_normal_rate": 0.25,
        "cebge_active": True,
        "cebge_threshold": 1_500_000_000.0,
        "cir_operating_rate": 0.40,
        "cii_rate": 0.20,
        "tva_rates": [20.0, 10.0, 5.5, 2.1, 0.0],
        "cvae_rate_max": 0.0028,
        "cvae_surtax_2025": 0.0,
        "ts_brackets": {"t1_max": 9229.0, "t2_max": 18423.0, "osbl_abatement": 24257.0},
        "e_invoicing_status": "Réception obligatoire TOUTES entreprises & Émission GE/ETI dès 01/09/2026",
        "notes": [
            "Ouvertures officielles campagnes DGFiP 2026 : EDI-TVA le 09/02/2026, EDI-TDFC le 01/04/2026.",
            "Facturation électronique (Factur-X / EN16931 via PA/PDP) : réception obligatoire pour toutes les entreprises dès le 01/09/2026.",
            "CVAE 2026 : taux maximal gelé à 0,28 % pour 2026-2027 (suppression reportée à 2030 par LF 2026).",
            "Taxe sur les salaires 2026 : tranches 9 229 € / 18 423 € (abattement OSBL 24 257 €).",
        ],
        "forms_registry": _default_forms_registry(),
        "tables_schema": build_default_tables_schema(anc_2022_06_active=True),
    },
}


def get_modular_schemas_dir(year: int) -> Path:
    return DATA_DIR / str(year) / "schemas"


def _bootstrap_modular_schemas(year: int, anc_2022_06_active: bool) -> None:
    sdir = get_modular_schemas_dir(year)
    sdir.mkdir(parents=True, exist_ok=True)
    packs = build_modular_schema_packs(anc_2022_06_active=anc_2022_06_active)
    for pack_name, forms_dict in packs.items():
        fp = sdir / f"{pack_name}.json"
        if not fp.exists():
            payload = {
                "millesime": year,
                "pack": pack_name,
                "anc_2022_06_active": anc_2022_06_active,
                "forms": forms_dict,
            }
            fp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_modular_schemas(year: int, pack_names: Optional[List[str]] = None) -> Dict[str, dict]:
    """
    Charge les schémas modulaires JSON depuis `backend/data/millesimes/{year}/schemas/*.json`.
    Si le dossier de l'année demandée n'existe pas, bascule sur le millésime le plus récent disponible.
    """
    _bootstrap_files()
    sdir = get_modular_schemas_dir(year)
    if not sdir.exists():
        # Fallback dynamique vers le millésime le plus récent disposant d'un dossier schemas/
        available_years = sorted(
            int(p.name) for p in DATA_DIR.iterdir() if p.is_dir() and p.name.isdigit() and (p / "schemas").exists()
        )
        if available_years:
            sdir = get_modular_schemas_dir(available_years[-1])
        else:
            return build_default_tables_schema(anc_2022_06_active=year >= 2025)

    merged: Dict[str, dict] = {}
    targets = [f"{name}.json" for name in pack_names] if pack_names else sorted(p.name for p in sdir.glob("*.json"))
    for fname in targets:
        fp = sdir / fname
        if not fp.exists():
            continue
        raw = json.loads(fp.read_text(encoding="utf-8"))
        forms = raw.get("forms", raw) if isinstance(raw, dict) else {}
        if isinstance(forms, dict):
            for fc, fschema in forms.items():
                merged[fc] = fschema
    return _ensure_stock_production_zones(merged)


def _bootstrap_files():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for yr, data in DEFAULT_MILLESIMES.items():
        fp = DATA_DIR / f"{yr}.json"
        if not fp.exists():
            fp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        _bootstrap_modular_schemas(yr, bool(data.get("anc_2022_06_active", yr >= 2025)))


def _ensure_plaquette_registry_entries(forms_registry: List[dict]) -> List[dict]:
    """Garantit la séparation Page de garde (PLAQUETTE-COUV) / Attestation EC (PLAQUETTE-ATTEST) et le titre de l'Annexe légale."""
    reg = list(forms_registry or [])
    has_attest = any(f.get("code") == "PLAQUETTE-ATTEST" for f in reg)
    couv_idx = -1
    for i, f in enumerate(reg):
        code = f.get("code")
        if code == "PLAQUETTE-COUV":
            couv_idx = i
            f["title"] = "Page de garde — Comptes Annuels"
            f["cerfa_base"] = "OEC-COUV"
            f["cgi_article"] = "Plaquette Comptable — Présentation générale"
        elif code == "PLAQUETTE-ANNEXE":
            f["title"] = "Annexe Légale aux Comptes Annuels (Code de commerce & PCG)"
            f["cgi_article"] = "Code de commerce art. L.123-12 à L.123-17 & R.123-195"
    if not has_attest:
        attest_entry = {
            "code": "PLAQUETTE-ATTEST",
            "title": "Attestation de l'Expert-Comptable (Norme NP 2300)",
            "category": "PLAQUETTE",
            "cerfa_base": "OEC-NP2300",
            "edifact_code": "",
            "regimes": ["ALL"],
            "tax_systems": ["ALL"],
            "mandatory": False,
            "edi_tdfc_eligible": False,
            "cgi_article": "Norme OEC NP 2300 — Mission de présentation",
        }
        insert_at = couv_idx + 1 if couv_idx >= 0 else 0
        reg.insert(insert_at, attest_entry)
    return reg


def _ensure_stock_production_zones(tables_schema: Dict[str, dict]) -> Dict[str, dict]:
    """Ajoute de manière non destructive les zones officielles 71x/72x (FM/FN sur 2052-SD, 222/224/226 sur 2033-B-SD)."""
    if not isinstance(tables_schema, dict):
        return tables_schema

    f2052 = tables_schema.get("2052-SD")
    if isinstance(f2052, dict) and isinstance(f2052.get("fields"), list):
        fields_2052 = f2052["fields"]
        if not any(fld.get("zone_code") == "FM" for fld in fields_2052):
            fm_field = {"zone_code": "FM", "column": "MONTANT", "label": "Production stockée (71)", "type": "NUMERIC", "pcg_rules": [{"prefixes": ["71"], "side": "CREDIT"}]}
            fn_field = {"zone_code": "FN", "column": "MONTANT", "label": "Production immobilisée (72)", "type": "NUMERIC", "pcg_rules": [{"prefixes": ["72"], "side": "CREDIT"}]}
            fl_idx = next((idx for idx, fld in enumerate(fields_2052) if fld.get("zone_code") == "FL"), -1)
            ins_idx = fl_idx + 1 if fl_idx >= 0 else 0
            fields_2052.insert(ins_idx, fm_field)
            fields_2052.insert(ins_idx + 1, fn_field)
        for fld in fields_2052:
            if fld.get("zone_code") == "FR" and fld.get("formula") == "FL + FO + FQ":
                fld["formula"] = "FL + FM + FN + FO + FQ"

    f2033b = tables_schema.get("2033-B-SD")
    if isinstance(f2033b, dict) and isinstance(f2033b.get("fields"), list):
        fields_2033b = f2033b["fields"]
        if not any(fld.get("zone_code") == "222" for fld in fields_2033b):
            z222 = {"zone_code": "222", "column": "MONTANT", "label": "Production stockée (71)", "type": "NUMERIC", "pcg_rules": [{"prefixes": ["71"], "side": "CREDIT"}]}
            z224 = {"zone_code": "224", "column": "MONTANT", "label": "Production immobilisée (72)", "type": "NUMERIC", "pcg_rules": [{"prefixes": ["72"], "side": "CREDIT"}]}
            z226 = {"zone_code": "226", "column": "MONTANT", "label": "Subventions d'exploitation reçues (74)", "type": "NUMERIC", "pcg_rules": [{"prefixes": ["74"], "side": "CREDIT"}]}
            old_224_idx = next((idx for idx, fld in enumerate(fields_2033b) if fld.get("zone_code") == "224"), -1)
            if old_224_idx >= 0:
                fields_2033b[old_224_idx:old_224_idx + 1] = [z222, z224, z226]
            else:
                z218_idx = next((idx for idx, fld in enumerate(fields_2033b) if fld.get("zone_code") == "218"), -1)
                ins_idx = z218_idx + 1 if z218_idx >= 0 else 0
                fields_2033b[ins_idx:ins_idx] = [z222, z224, z226]
        for fld in fields_2033b:
            if fld.get("zone_code") == "232" and fld.get("formula") == "210 + 218 + 224 + 230":
                fld["formula"] = "210 + 218 + 222 + 224 + 226 + 230"

    return tables_schema


def _load_all() -> Dict[int, dict]:
    _bootstrap_files()
    result: Dict[int, dict] = {}
    for fp in sorted(DATA_DIR.glob("*.json")):
        if not fp.stem.isdigit():
            continue
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
            yr = int(obj["millesime"])
            if "forms_registry" not in obj or not obj["forms_registry"]:
                obj["forms_registry"] = _default_forms_registry()
            else:
                obj["forms_registry"] = _ensure_plaquette_registry_entries(obj["forms_registry"])
            if "cerfa_revisions" not in obj:
                latest_def = DEFAULT_MILLESIMES[max(DEFAULT_MILLESIMES.keys())]
                obj["cerfa_revisions"] = DEFAULT_MILLESIMES.get(yr, latest_def)["cerfa_revisions"]
            if "tables_schema" not in obj or not obj["tables_schema"]:
                obj["tables_schema"] = build_default_tables_schema(bool(obj.get("anc_2022_06_active", yr >= 2025)))
            # Fusionne les schémas modulaires s'ils existent sur disque sans écraser les surcharges explicites
            sdir = get_modular_schemas_dir(yr)
            if sdir.exists():
                for sfp in sorted(sdir.glob("*.json")):
                    raw_s = json.loads(sfp.read_text(encoding="utf-8"))
                    forms_s = raw_s.get("forms", {}) if isinstance(raw_s, dict) else {}
                    for fc, fschema in forms_s.items():
                        if fc not in obj["tables_schema"]:
                            obj["tables_schema"][fc] = fschema
            _ensure_stock_production_zones(obj["tables_schema"])
            result[yr] = obj
        except Exception:
            continue
    return result


def get_millesime(year: int) -> dict:
    all_m = _load_all()
    if year in all_m:
        return all_m[year]
    # Fallback dynamique sur le millésime le plus récent disponible
    return all_m[max(all_m.keys())]


def list_millesimes() -> List[dict]:
    all_m = _load_all()
    return [all_m[y] for y in sorted(all_m.keys())]


def save_millesime_pack(pack: dict) -> dict:
    yr = int(pack["millesime"])
    all_m = _load_all()
    if (DATA_DIR / f"{yr}.json").exists() and yr in all_m:
        base = copy.deepcopy(all_m[yr])
    else:
        base = copy.deepcopy(all_m[max(all_m.keys())])
    base.update(pack)
    base["millesime"] = yr
    if not base.get("forms_registry"):
        base["forms_registry"] = _default_forms_registry()
    if not base.get("tables_schema"):
        base["tables_schema"] = build_default_tables_schema(bool(base.get("anc_2022_06_active", yr >= 2025)))
    fp = DATA_DIR / f"{yr}.json"
    fp.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
    return base


def _bump_cerfa_revision(rev_str: str) -> str:
    if "*" in rev_str:
        prefix, num = rev_str.split("*", 1)
        if num.isdigit():
            return f"{prefix}*{int(num) + 1:02d}"
    return rev_str


def clone_millesime(from_year: int, to_year: int, overrides: Optional[dict] = None) -> dict:
    src = copy.deepcopy(get_millesime(from_year))
    src["millesime"] = int(to_year)
    src["label"] = f"Millésime {to_year} — Campagne DGFiP {to_year} (PCG ANC 2022-06)"
    src["campaign_open_tdfc"] = f"{to_year}-04-01"
    src["campaign_open_tva"] = f"{to_year}-02-01"
    src["campaign_open_paiement"] = f"{to_year}-03-15"
    src["dgfip_acceptance_deadline"] = f"{int(to_year) + 1}-03-31"
    # Auto-bump CERFA revision numbers (*08 -> *09)
    new_revs = {}
    for k, v in (src.get("cerfa_revisions") or {}).items():
        new_revs[k] = _bump_cerfa_revision(v)
    src["cerfa_revisions"] = new_revs
    # Garantie explicite de conservation intégrale de tables_schema lors du clonage N -> N+1
    if "tables_schema" in src:
        src["tables_schema"] = copy.deepcopy(src["tables_schema"])
    if overrides:
        src.update(overrides)
    saved = save_millesime_pack(src)
    # Clonage du sous-dossier modulaire `{from_year}/schemas/` -> `{to_year}/schemas/` s'il existe
    src_sdir = get_modular_schemas_dir(from_year)
    dst_sdir = get_modular_schemas_dir(int(to_year))
    if src_sdir.exists():
        dst_sdir.mkdir(parents=True, exist_ok=True)
        for sfp in src_sdir.glob("*.json"):
            raw = json.loads(sfp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw["millesime"] = int(to_year)
            (dst_sdir / sfp.name).write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return saved


def import_millesime_json(raw_bytes: bytes) -> dict:
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Fichier JSON Millésime invalide : {exc}")
    if "millesime" not in parsed:
        raise ValueError("Le fichier JSON doit contenir le champ obligatoire 'millesime' (ex. 2027).")
    return save_millesime_pack(parsed)


def compute_is_french(resultat_fiscal: float, millesime: int, pme_eligible: bool = True) -> dict:
    cfg = get_millesime(millesime)
    if resultat_fiscal <= 0:
        return {
            "millesime": millesime,
            "resultat_fiscal": round(resultat_fiscal, 2),
            "taxable_income": 0.0,
            "tranche_reduite_15": 0.0,
            "is_15": 0.0,
            "is_reduced": 0.0,
            "tranche_normale_25": 0.0,
            "is_25": 0.0,
            "is_normal": 0.0,
            "is_total": 0.0,
            "total_is": 0.0,
        }
    seuil = cfg["is_reduced_threshold"] if pme_eligible else 0.0
    t15 = min(resultat_fiscal, seuil)
    t25 = max(0.0, resultat_fiscal - seuil)
    is15 = round(t15 * cfg["is_reduced_rate"], 2)
    is25 = round(t25 * cfg["is_normal_rate"], 2)
    tot = round(is15 + is25, 2)
    return {
        "millesime": millesime,
        "resultat_fiscal": round(resultat_fiscal, 2),
        "taxable_income": round(resultat_fiscal, 2),
        "tranche_reduite_15": round(t15, 2),
        "is_15": is15,
        "is_reduced": is15,
        "tranche_normale_25": round(t25, 2),
        "is_25": is25,
        "is_normal": is25,
        "is_total": tot,
        "total_is": tot,
    }


def compute_corporate_tax_is(resultat_fiscal: float, millesime: int, pme_eligible: bool = True) -> dict:
    return compute_is_french(resultat_fiscal, millesime, pme_eligible)

