"""Génération de documents (PDF, Excel, Word) demandés à l'assistant IA.

Principe : ZLCompta assemble lui-même le contenu du document à partir des calculs comptables du dossier
(états financiers, balance, grand livre, TVA, liasse, immobilisations). Le modèle choisit seulement le
document et le format : aucun chiffre du fichier ne vient du texte du modèle.

Un document est une structure neutre :
    {"titre", "sous_titre", "entete", "paragraphes": [str], "sections": [
        {"titre", "colonnes": [str], "types": ["texte"|"montant"|"pourcent"], "lignes": [[...]],
         "lignes_fortes": [index des lignes de total], "note": str}
    ]}
puis rendue dans le format demandé. Les montants restent des nombres jusqu'au rendu : vrais nombres
dans Excel, texte formaté « 1 234,56 € » dans le PDF et le Word.
"""
from __future__ import annotations

import io
import re
import secrets
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from ..database import DATA_DIR
from ..models import Company, FiscalYear, FixedAsset

DOSSIER_DOCUMENTS = DATA_DIR / "documents_ia"
DUREE_CONSERVATION_S = 7 * 24 * 3600
FORMATS = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
DOCUMENTS = {
    "note_synthese": "Note de synthèse — analyse financière",
    "etats_synthese": "États de synthèse (bilan, compte de résultat, SIG)",
    "bilan": "Bilan",
    "compte_resultat": "Compte de résultat",
    "sig": "Soldes intermédiaires de gestion",
    "balance": "Balance générale",
    "grand_livre": "Grand livre",
    "tva": "Déclaration de TVA",
    "liasse": "Liasse fiscale",
    "immobilisations": "Registre des immobilisations",
}
_ALIAS_FORMAT = {"excel": "xlsx", "xls": "xlsx", "word": "docx", "doc": "docx"}
_JETON = re.compile(r"^[A-Za-z0-9_-]{12,40}$")


# --------------------------------------------------------------------------- contenu


def _section(titre: str, colonnes: List[str], types: List[str], lignes: List[list], fortes: Optional[List[int]] = None, note: str = "") -> dict:
    return {"titre": titre, "colonnes": colonnes, "types": types, "lignes": lignes, "lignes_fortes": fortes or [], "note": note}


def _r(v: Any) -> float:
    return round(float(v or 0.0), 2)


def _sections_bilan(st: dict) -> List[dict]:
    a, p = st["bilan"]["actif"], st["bilan"]["passif"]
    actif = [
        ["Immobilisations incorporelles", _r(a["immobilisations_incorporelles"]["brut"]), _r(a["immobilisations_incorporelles"]["amort"]), _r(a["immobilisations_incorporelles"]["net"])],
        ["Immobilisations corporelles", _r(a["immobilisations_corporelles"]["brut"]), _r(a["immobilisations_corporelles"]["amort"]), _r(a["immobilisations_corporelles"]["net"])],
        ["Immobilisations financières", _r(a["immobilisations_financieres"]["brut"]), _r(a["immobilisations_financieres"]["amort"]), _r(a["immobilisations_financieres"]["net"])],
        ["Total actif immobilisé", None, None, _r(a["total_actif_immobilise"])],
        ["Stocks et en-cours", None, None, _r(a["stocks"])],
        ["Créances clients", None, None, _r(a["creances_clients"])],
        ["Créances fiscales et sociales", None, None, _r(a["creances_fiscales_sociales"])],
        ["Charges constatées d'avance", None, None, _r(a["charges_constatees_avance"])],
        ["Disponibilités", None, None, _r(a["disponibilites"])],
        ["Total actif circulant", None, None, _r(a["total_actif_circulant"])],
        ["TOTAL ACTIF", None, None, _r(a["total_actif"])],
    ]
    passif = [
        ["Capital social", _r(p["capital_social"])],
        ["Réserves", _r(p["reserves"])],
        ["Report à nouveau", _r(p["report_a_nouveau"])],
        ["Résultat de l'exercice", _r(p["resultat_exercice"])],
        ["Subventions d'investissement", _r(p["subventions_investissement"])],
        ["Provisions réglementées", _r(p["provisions_reglementees"])],
        ["Total capitaux propres", _r(p["total_capitaux_propres"])],
        ["Provisions pour risques et charges", _r(p["provisions_risques_charges"])],
        ["Emprunts et dettes financières", _r(p["dettes_financieres"])],
        ["Concours bancaires courants", _r(p["concours_bancaires"])],
        ["Dettes fournisseurs", _r(p["dettes_fournisseurs"])],
        ["Dettes fiscales", _r(p["dettes_fiscales"])],
        ["Dettes sociales", _r(p["dettes_sociales"])],
        ["Produits constatés d'avance", _r(p["produits_constates_avance"])],
        ["Total dettes", _r(p["total_dettes"])],
        ["TOTAL PASSIF", _r(p["total_passif"])],
    ]
    ecart = _r(st["bilan"].get("ecart_equilibre", a["total_actif"] - p["total_passif"]))
    note = "" if abs(ecart) < 0.01 else f"Attention : écart actif / passif de {ecart:,.2f} €".replace(",", " ").replace(".", ",")
    return [
        _section("Bilan — Actif", ["Rubrique", "Brut", "Amort. et dépréc.", "Net"], ["texte", "montant", "montant", "montant"], actif, [3, 9, 10]),
        _section("Bilan — Passif", ["Rubrique", "Montant"], ["texte", "montant"], passif, [6, 14, 15], note),
    ]


def _section_compte_resultat(st: dict) -> dict:
    cr = st["compte_de_resultat"]
    lignes = [
        ["Chiffre d'affaires net", _r(cr["chiffre_affaires"])],
        ["Production stockée", _r(cr["production_stockee"])],
        ["Production immobilisée", _r(cr["production_immobilisee"])],
        ["Subventions d'exploitation", _r(cr["subventions_exploitation"])],
        ["Autres produits d'exploitation", _r(cr["autres_produits_exploitation"])],
        ["Total produits d'exploitation", _r(cr["total_produits_exploitation"])],
        ["Achats consommés", _r(cr["achats_consommes"])],
        ["Autres achats et charges externes", _r(cr["autres_achats_charges_externes"])],
        ["Impôts et taxes", _r(cr["impots_taxes"])],
        ["Charges de personnel", _r(cr["charges_personnel"])],
        ["Autres charges d'exploitation", _r(cr["autres_charges_exploitation"])],
        ["Dotations aux amortissements et provisions", _r(cr["dotations_amortissements"])],
        ["Total charges d'exploitation", _r(cr["total_charges_exploitation"])],
        ["RÉSULTAT D'EXPLOITATION", _r(cr["resultat_exploitation"])],
        ["Produits financiers", _r(cr["produits_financiers"])],
        ["Charges financières", _r(cr["charges_financieres"])],
        ["Résultat financier", _r(cr["resultat_financier"])],
        ["RÉSULTAT COURANT AVANT IMPÔTS", _r(cr["resultat_courant_avant_impots"])],
        ["Produits exceptionnels", _r(cr["produits_exceptionnels"])],
        ["Charges exceptionnelles", _r(cr["charges_exceptionnelles"])],
        ["Résultat exceptionnel", _r(cr["resultat_exceptionnel"])],
        ["Impôt sur les bénéfices", _r(cr["impot_sur_benefices"])],
        ["RÉSULTAT NET DE L'EXERCICE", _r(cr["resultat_net"])],
    ]
    return _section("Compte de résultat", ["Rubrique", "Montant"], ["texte", "montant"], lignes, [5, 12, 13, 17, 22])


def _section_sig(st: dict) -> dict:
    s = st["sig"]
    lignes = [
        ["Chiffre d'affaires", _r(s.get("chiffre_affaires"))],
        ["Valeur ajoutée", _r(s.get("valeur_ajoutee"))],
        ["Excédent brut d'exploitation (EBE)", _r(s.get("ebe"))],
        ["Résultat d'exploitation", _r(s.get("resultat_exploitation"))],
        ["Résultat courant avant impôts", _r(s.get("resultat_courant"))],
        ["Résultat net", _r(s.get("resultat_net"))],
        ["Capacité d'autofinancement (CAF)", _r(s.get("caf"))],
    ]
    types = ["texte", "montant"]
    sec = _section("Soldes intermédiaires de gestion", ["Solde", "Montant"], types, lignes, [2, 5])
    sec["note"] = f"Taux de marge d'EBE : {float(s.get('taux_marge_ebe') or 0.0):.1f} % du chiffre d'affaires".replace(".", ",")
    return sec


def _section_balance(db: Session, co: Company, fy: FiscalYear) -> dict:
    from .accounting import compute_trial_balance

    rows = compute_trial_balance(db, co.id, fy.id)
    lignes = [[r["account_num"], r["account_label"], _r(r["debit"]), _r(r["credit"]), _r(r["solde_debiteur"]), _r(r["solde_crediteur"])] for r in rows]
    tot = [sum(l[i] for l in lignes) for i in range(2, 6)]
    lignes.append(["", "TOTAUX", *[_r(t) for t in tot]])
    return _section(
        "Balance générale", ["Compte", "Libellé", "Débit", "Crédit", "Solde débiteur", "Solde créditeur"],
        ["texte", "texte", "montant", "montant", "montant", "montant"], lignes, [len(lignes) - 1],
        f"{len(rows)} comptes mouvementés",
    )


def _section_grand_livre(db: Session, co: Company, fy: FiscalYear) -> dict:
    from .accounting import compute_general_ledger

    lignes, fortes = [], []
    for acc in compute_general_ledger(db, co.id, fy.id):
        for m in acc["movements"]:
            lignes.append([acc["account_num"], str(m["ecriture_date"]), m.get("piece_ref") or "", m.get("line_label") or "", _r(m["debit"]), _r(m["credit"]), _r(m["solde_cumule"])])
        lignes.append([acc["account_num"], "", "", f"Total {acc['account_num']} {acc.get('account_label') or ''}".strip(),
                       _r(sum(float(m["debit"]) for m in acc["movements"])), _r(sum(float(m["credit"]) for m in acc["movements"])), None])
        fortes.append(len(lignes) - 1)
    return _section(
        "Grand livre", ["Compte", "Date", "Pièce", "Libellé", "Débit", "Crédit", "Solde cumulé"],
        ["texte", "texte", "texte", "texte", "montant", "montant", "montant"], lignes, fortes,
    )


def _section_tva(db: Session, co: Company, fy: FiscalYear) -> dict:
    from .edi import compute_tva_declaration

    tva = compute_tva_declaration(db, co.id, fy.id)
    lignes = [[l["code"], l["label"], _r(l["amount"])] for l in tva["lines"]]
    return _section(f"Déclaration de TVA — {tva.get('form', '')}".strip(" —"), ["Ligne", "Désignation", "Montant"], ["texte", "texte", "montant"], lignes)


def _section_liasse(db: Session, co: Company, fy: FiscalYear) -> dict:
    from .edi import compute_liasse_fiscale

    liasse = compute_liasse_fiscale(db, co.id, fy.id)
    lignes = [[t["form"], c["code"], c["label"], _r(c["value"])] for t in liasse["tables"] for c in t["codes"]]
    return _section(f"Liasse fiscale {liasse.get('form_set', '')}".strip(), ["Tableau", "Code", "Rubrique", "Montant"], ["texte", "texte", "texte", "montant"], lignes)


def _section_immobilisations(db: Session, co: Company, fy: FiscalYear) -> dict:
    from .assets import compute_asset_year_values

    lignes = []
    for a in db.query(FixedAsset).filter(FixedAsset.company_id == co.id).order_by(FixedAsset.asset_account, FixedAsset.acquisition_date).all():
        v = compute_asset_year_values(a, fy.start_date, fy.end_date)
        if not v.get("exists_in_fy"):
            continue
        lignes.append([a.asset_account, a.name, a.acquisition_date.isoformat(), _r(a.acquisition_value), f"{a.useful_life_years} ans {a.method.lower()}",
                       _r(v["dotation_economique"]), _r(v["cumul_economique"]), _r(v["vnc"])])
    if lignes:
        lignes.append(["", "TOTAUX", "", _r(sum(l[3] for l in lignes)), "", _r(sum(l[5] for l in lignes)), _r(sum(l[6] for l in lignes)), _r(sum(l[7] for l in lignes))])
    return _section(
        "Registre des immobilisations", ["Compte", "Désignation", "Acquisition", "Valeur brute", "Plan", "Dotation de l'exercice", "Amort. cumulés", "VNC"],
        ["texte", "texte", "texte", "montant", "texte", "montant", "montant", "montant"], lignes, [len(lignes) - 1] if lignes else [],
    )


def construire_document(db: Session, co: Company, fy: FiscalYear, document: str, commentaires: Optional[str] = None) -> dict:
    """Assemble le contenu d'un document à partir des calculs de ZLCompta (jamais du texte du modèle).

    Seule exception : le commentaire d'une note de synthèse, accepté uniquement si chacun de ses chiffres
    figure dans les indicateurs calculés (sinon ValueError, et aucun fichier n'est produit).
    """
    from .accounting import compute_financial_statements

    if document not in DOCUMENTS:
        raise ValueError(f"document inconnu « {document} » (choix : {', '.join(DOCUMENTS)})")
    sections: List[dict]
    if document == "note_synthese":
        return _document_note_synthese(db, co, fy, commentaires)
    if document in ("etats_synthese", "bilan", "compte_resultat", "sig"):
        st = compute_financial_statements(db, co.id, fy.id)
        sections = {
            "etats_synthese": lambda: _sections_bilan(st) + [_section_compte_resultat(st), _section_sig(st)],
            "bilan": lambda: _sections_bilan(st),
            "compte_resultat": lambda: [_section_compte_resultat(st)],
            "sig": lambda: [_section_sig(st)],
        }[document]()
    else:
        sections = [{
            "balance": _section_balance, "grand_livre": _section_grand_livre, "tva": _section_tva,
            "liasse": _section_liasse, "immobilisations": _section_immobilisations,
        }[document](db, co, fy)]
    return {
        "titre": DOCUMENTS[document],
        "sous_titre": f"{fy.label} — du {fy.start_date.strftime('%d/%m/%Y')} au {fy.end_date.strftime('%d/%m/%Y')}",
        "entete": f"{co.name} • SIREN {co.siren or 'non renseigné'}",
        "paragraphes": [],
        "sections": sections,
    }


# --------------------------------------------------------------------------- note de synthèse

_NOMBRE = re.compile(r"(?<![\w.,])-?\d{1,3}(?:[ \u202f\u00a0]\d{3})+(?:,\d+)?(?![\d])|(?<![\w.,])-?\d+(?:[.,]\d+)?(?![\d])")
_LIBELLES_INDICATEURS = [
    ("chiffre_affaires", "Chiffre d'affaires"),
    ("valeur_ajoutee", "Valeur ajoutée"),
    ("ebe", "Excédent brut d'exploitation (EBE)"),
    ("resultat_exploitation", "Résultat d'exploitation"),
    ("resultat_net", "Résultat net"),
    ("caf", "Capacité d'autofinancement (CAF)"),
    ("capitaux_propres", "Capitaux propres"),
    ("dettes_financieres", "Dettes financières"),
    ("tresorerie_nette", "Trésorerie nette"),
    ("total_bilan", "Total du bilan"),
]
_LIBELLES_RATIOS = [
    ("taux_marge_ebe", "Taux de marge d'EBE (EBE / CA)", "pourcent"),
    ("taux_resultat_net", "Rentabilité nette (résultat net / CA)", "pourcent"),
    ("autonomie_financiere", "Autonomie financière (capitaux propres / total bilan)", "pourcent"),
    ("endettement", "Endettement (dettes financières / capitaux propres)", "pourcent"),
    ("delai_clients_jours", "Délai clients (créances / CA HT × 365), en jours", "nombre"),
    ("delai_fournisseurs_jours", "Délai fournisseurs (dettes / achats HT × 365), en jours", "nombre"),
]


def _exercice_precedent(co: Company, fy: FiscalYear) -> Optional[FiscalYear]:
    avant = [f for f in co.fiscal_years if f.end_date < fy.start_date]
    return max(avant, key=lambda f: f.end_date) if avant else None


def _valeurs_exercice(db: Session, co: Company, fy: FiscalYear) -> Dict[str, Any]:
    from .accounting import compute_financial_statements

    st = compute_financial_statements(db, co.id, fy.id)
    a, p, cr, sig = st["bilan"]["actif"], st["bilan"]["passif"], st["compte_de_resultat"], st["sig"]
    ca = _r(cr["chiffre_affaires"])
    cp = _r(p["total_capitaux_propres"])
    achats = _r(cr["achats_consommes"]) + _r(cr["autres_achats_charges_externes"])
    v = {
        "chiffre_affaires": ca,
        "valeur_ajoutee": _r(sig.get("valeur_ajoutee")),
        "ebe": _r(sig.get("ebe")),
        "resultat_exploitation": _r(cr["resultat_exploitation"]),
        "resultat_net": _r(cr["resultat_net"]),
        "caf": _r(sig.get("caf")),
        "capitaux_propres": cp,
        "dettes_financieres": _r(p["dettes_financieres"]),
        "tresorerie_nette": _r(a["disponibilites"]) - _r(p["concours_bancaires"]),
        "total_bilan": _r(a["total_actif"]),
        "capital_social": _r(p["capital_social"]),
        "ecart_bilan": _r(a["total_actif"] - p["total_passif"]),
    }
    pc = lambda num, den: round(100 * num / den, 1) if den else None  # noqa: E731
    v["ratios"] = {
        "taux_marge_ebe": pc(v["ebe"], ca),
        "taux_resultat_net": pc(v["resultat_net"], ca),
        "autonomie_financiere": pc(cp, v["total_bilan"]),
        "endettement": pc(v["dettes_financieres"], cp) if cp > 0 else None,
        "delai_clients_jours": round(_r(a["creances_clients"]) / ca * 365) if ca > 0 else None,
        "delai_fournisseurs_jours": round(_r(p["dettes_fournisseurs"]) / achats * 365) if achats > 0 else None,
    }
    return v


def calculer_indicateurs(db: Session, co: Company, fy: FiscalYear) -> Dict[str, Any]:
    """Indicateurs de gestion N et N-1, variations, ratios et points d'attention, calculés par ZLCompta."""
    n = _valeurs_exercice(db, co, fy)
    fy_p = _exercice_precedent(co, fy)
    n1 = _valeurs_exercice(db, co, fy_p) if fy_p else None
    if n1 and not any(abs(n1[k]) > 0.005 for k, _ in _LIBELLES_INDICATEURS):
        n1 = None  # exercice précédent sans écriture : pas de comparaison
    indicateurs = []
    for cle, lib in _LIBELLES_INDICATEURS:
        ligne = {"cle": cle, "libelle": lib, "n": n[cle], "n_1": n1[cle] if n1 else None, "variation": None, "variation_pct": None}
        if n1:
            ligne["variation"] = _r(n[cle] - n1[cle])
            if abs(n1[cle]) > 0.005:
                ligne["variation_pct"] = round(100 * (n[cle] - n1[cle]) / abs(n1[cle]), 1)
        indicateurs.append(ligne)
    ratios = [{"cle": c, "libelle": lib, "unite": u, "n": n["ratios"][c], "n_1": n1["ratios"][c] if n1 else None} for c, lib, u in _LIBELLES_RATIOS]

    alertes = []
    if abs(n["ecart_bilan"]) >= 0.01:
        alertes.append(f"Bilan déséquilibré : écart actif / passif de {_eur(n['ecart_bilan'])} à analyser avant toute diffusion.")
    if n["resultat_net"] < 0:
        alertes.append(f"Exercice déficitaire : résultat net de {_eur(n['resultat_net'])}.")
    if n["capital_social"] > 0 and n["capitaux_propres"] < n["capital_social"] / 2:
        alertes.append(
            f"Capitaux propres ({_eur(n['capitaux_propres'])}) inférieurs à la moitié du capital social ({_eur(n['capital_social'])}) : "
            "les associés doivent être consultés sur la dissolution anticipée dans les quatre mois suivant l'approbation des comptes "
            "(Code de commerce, art. L. 223-42 pour les SARL, art. L. 225-248 pour les SA et SAS)."
        )
    if n["tresorerie_nette"] < 0:
        alertes.append(f"Trésorerie nette négative : {_eur(n['tresorerie_nette'])}.")
    if n["capitaux_propres"] > 0 and n["dettes_financieres"] > n["capitaux_propres"]:
        alertes.append("Dettes financières supérieures aux capitaux propres : endettement élevé.")
    ca_l = indicateurs[0]
    if ca_l["variation_pct"] is not None and ca_l["variation_pct"] <= -10:
        alertes.append(f"Chiffre d'affaires en baisse de {abs(ca_l['variation_pct']):.1f} % sur un an.".replace(".", ",", 1))
    return {
        "dossier": co.name,
        "exercice": fy.label,
        "millesime": fy.millesime,
        "exercice_precedent": fy_p.label if (fy_p and n1) else None,
        "millesime_precedent": fy_p.millesime if (fy_p and n1) else None,
        "indicateurs": indicateurs,
        "ratios": ratios,
        "points_attention": alertes,
    }


def _fmt_nb(v: float, dec: int = 2) -> str:
    return f"{v:,.{dec}f}".replace(",", "\u202f").replace(".", ",")


def commentaire_automatique(ind: Dict[str, Any]) -> str:
    """Commentaire factuel rédigé par ZLCompta à partir des seuls indicateurs (utilisé si le modèle n'en fournit pas)."""
    I = {l["cle"]: l for l in ind["indicateurs"]}
    R = {r["cle"]: r for r in ind["ratios"]}
    comp = ind["exercice_precedent"] is not None

    def evol(cle: str) -> str:
        l = I[cle]
        if not comp or l["variation_pct"] is None:
            return ""
        sens = "en hausse" if l["variation_pct"] > 0 else "en baisse" if l["variation_pct"] < 0 else "stable"
        return f" ({sens} de {_fmt_nb(abs(l['variation_pct']), 1)} % par rapport à {ind['millesime_precedent']})" if sens != "stable" else " (stable sur un an)"

    p = []
    p.append(f"Activité : le chiffre d'affaires de l'exercice s'établit à {_eur(I['chiffre_affaires']['n'])}{evol('chiffre_affaires')}.")
    phr = f"Rentabilité : l'excédent brut d'exploitation atteint {_eur(I['ebe']['n'])}"
    if R["taux_marge_ebe"]["n"] is not None:
        phr += f", soit {_fmt_nb(R['taux_marge_ebe']['n'], 1)} % du chiffre d'affaires"
    phr += f". Le résultat net ressort à {_eur(I['resultat_net']['n'])}{evol('resultat_net')}"
    phr += f" et la capacité d'autofinancement à {_eur(I['caf']['n'])}."
    p.append(phr)
    phr = f"Structure financière : les capitaux propres s'élèvent à {_eur(I['capitaux_propres']['n'])}"
    if R["autonomie_financiere"]["n"] is not None:
        phr += f" ({_fmt_nb(R['autonomie_financiere']['n'], 1)} % du total du bilan)"
    phr += f", pour des dettes financières de {_eur(I['dettes_financieres']['n'])} et une trésorerie nette de {_eur(I['tresorerie_nette']['n'])}."
    p.append(phr)
    if ind["points_attention"]:
        p.append("Points d'attention — " + " ".join(ind["points_attention"]))
    else:
        p.append("Points d'attention : aucun signal d'alerte n'est relevé sur les indicateurs calculés.")
    if not comp:
        p.append("Aucun exercice précédent n'est disponible dans le dossier : la note ne présente pas de comparaison.")
    return "\n\n".join(p)


def _nombres_autorises(ind: Dict[str, Any]) -> List[float]:
    vals: List[float] = []
    for l in ind["indicateurs"]:
        vals += [x for x in (l["n"], l["n_1"], l["variation"], l["variation_pct"]) if x is not None]
    for r in ind["ratios"]:
        vals += [x for x in (r["n"], r["n_1"]) if x is not None]
    for y in (ind.get("millesime"), ind.get("millesime_precedent")):
        if y:
            vals.append(float(y))
    for alerte in ind["points_attention"]:
        vals += [v for v in (_lire_nombre(m) for m in _NOMBRE.findall(alerte)) if v is not None]
    return vals


def _lire_nombre(txt: str) -> Optional[float]:
    t = txt.replace("\u202f", "").replace("\u00a0", "").replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def verifier_chiffres(texte: str, ind: Dict[str, Any]) -> List[str]:
    """Renvoie les nombres du texte qui ne correspondent à aucun indicateur calculé (arrondis admis)."""
    autorises = _nombres_autorises(ind)
    candidats = set()
    for v in autorises:
        for x in (v, abs(v)):
            candidats.update({round(x, 2), round(x, 1), float(round(x)), round(x / 1000, 1), float(round(x / 1000)), round(x / 1e6, 2), round(x / 1e6, 1)})
    inconnus = []
    for m in _NOMBRE.finditer(texte or ""):
        brut = m.group(0)
        v = _lire_nombre(brut)
        if v is None:
            continue
        # petits entiers (numéros d'article, « 4 mois », « 2 exercices »…) et références juridiques admis
        if float(v).is_integer() and abs(v) <= 12:
            continue
        if any(abs(abs(v) - c) <= 0.011 for c in candidats):
            continue
        inconnus.append(brut.strip())
    return inconnus


def _document_note_synthese(db: Session, co: Company, fy: FiscalYear, commentaires: Optional[str]) -> dict:
    ind = calculer_indicateurs(db, co, fy)
    texte = (commentaires or "").strip()
    if texte:
        texte = re.sub(r"(?m)^#+\s*", "", texte).replace("**", "")
        inconnus = verifier_chiffres(texte, ind)
        if inconnus:
            raise ValueError(
                "Commentaire refusé, aucun fichier produit : ces chiffres ne figurent pas dans les indicateurs calculés par ZLCompta : "
                + ", ".join(inconnus[:8])
                + ". Reprends uniquement les montants, variations et ratios renvoyés par get_indicateurs_gestion, ou laisse le commentaire vide "
                "pour que ZLCompta le rédige."
            )
        origine = "Commentaire rédigé par l'assistant IA ; chaque chiffre a été contrôlé par ZLCompta contre les indicateurs du dossier."
    else:
        texte = commentaire_automatique(ind)
        origine = "Commentaire rédigé automatiquement par ZLCompta à partir des indicateurs du dossier."
    comp = ind["exercice_precedent"] is not None
    n_lbl, n1_lbl = str(fy.millesime), str(ind["millesime_precedent"] or "N-1")
    lignes_ind = [[l["libelle"], l["n"], l["n_1"], l["variation"], l["variation_pct"]] for l in ind["indicateurs"]]
    sections = [
        _section(
            "Indicateurs clés",
            ["Indicateur", f"Exercice {n_lbl}", f"Exercice {n1_lbl}", "Variation", "Variation %"] if comp else ["Indicateur", f"Exercice {n_lbl}"],
            ["texte", "montant", "montant", "montant", "pourcent"] if comp else ["texte", "montant"],
            lignes_ind if comp else [l[:2] for l in lignes_ind],
            [4],
        ),
    ]
    lignes_r = []
    for r in ind["ratios"]:
        conv = (lambda x: x) if r["unite"] == "pourcent" else (lambda x: f"{int(x)} j" if x is not None else None)
        lignes_r.append([r["libelle"], conv(r["n"]), conv(r["n_1"])] if comp else [r["libelle"], conv(r["n"])])
    sections.append(_section("Ratios", ["Ratio", n_lbl, n1_lbl] if comp else ["Ratio", n_lbl], ["texte", "pourcent", "pourcent"] if comp else ["texte", "pourcent"], lignes_r))
    if ind["points_attention"]:
        sections.append(_section("Points d'attention", ["Constat"], ["texte"], [[a] for a in ind["points_attention"]]))
    return {
        "titre": DOCUMENTS["note_synthese"],
        "sous_titre": f"{fy.label} — du {fy.start_date.strftime('%d/%m/%Y')} au {fy.end_date.strftime('%d/%m/%Y')}"
        + (f" — comparaison avec {ind['exercice_precedent']}" if comp else ""),
        "entete": f"{co.name} • SIREN {co.siren or 'non renseigné'}",
        "paragraphes": [*texte.split("\n\n"), origine],
        "sections": sections,
    }


# --------------------------------------------------------------------------- rendu


def _eur(v: Optional[float]) -> str:
    if v is None:
        return ""
    return f"{v:,.2f} €".replace(",", "\u202f").replace(".", ",")


def _cellule(v: Any, typ: str) -> str:
    if typ == "montant":
        return _eur(v) if isinstance(v, (int, float)) else str(v or "")
    if typ == "pourcent":
        return f"{v:.1f} %".replace(".", ",") if isinstance(v, (int, float)) else str(v or "")
    return "" if v is None else str(v)


def _pied() -> str:
    return f"Généré par ZLCompta le {datetime.now().strftime('%d/%m/%Y à %H:%M')} à partir des écritures du dossier — PCG 2025 (ANC 2022-06)"


def rendre_pdf(doc: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .pdf_engine import BORDER, FOREST, PISTACHE, PISTACHE_LIGHT, ROW_ALT

    large = max((len(s["colonnes"]) for s in doc["sections"]), default=2) > 4
    taille = landscape(A4) if large else A4
    buf = io.BytesIO()
    pdf = SimpleDocTemplate(buf, pagesize=taille, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
                            title=f"{doc['titre']} — {doc['entete']}", author="ZLCompta")
    ss = getSampleStyleSheet()
    st_titre = ParagraphStyle("t", parent=ss["Heading1"], fontSize=15, textColor=FOREST, spaceAfter=2)
    st_meta = ParagraphStyle("m", parent=ss["Normal"], fontSize=8.5, textColor=PISTACHE)
    st_sous = ParagraphStyle("s", parent=ss["Normal"], fontSize=9, textColor=colors.HexColor("#4B6351"), spaceAfter=4)
    st_h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=11.5, textColor=FOREST, spaceBefore=8, spaceAfter=4)
    st_txt = ParagraphStyle("p", parent=ss["Normal"], fontSize=9.5, leading=13.5, spaceAfter=5)
    st_cel = ParagraphStyle("c", parent=ss["Normal"], fontSize=7.8, leading=9.5)
    st_cel_d = ParagraphStyle("cd", parent=st_cel, alignment=TA_RIGHT)
    st_ent = ParagraphStyle("e", parent=st_cel, textColor=colors.white)
    st_ent_d = ParagraphStyle("ed", parent=st_ent, alignment=TA_RIGHT)
    st_note = ParagraphStyle("n", parent=ss["Normal"], fontSize=8, textColor=colors.HexColor("#4B6351"), spaceBefore=3)

    def esc(t: str) -> str:
        # espace insécable classique : Helvetica n'a pas l'espace fine insécable, et un montant ne doit pas être coupé
        return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\u202f", "\u00a0").replace(" €", "\u00a0€")

    story = [Paragraph(esc(doc["entete"]), st_meta), Paragraph(esc(doc["titre"]), st_titre), Paragraph(esc(doc["sous_titre"]), st_sous), Spacer(1, 2 * mm)]
    for para in doc.get("paragraphes") or []:
        story.append(Paragraph(esc(para).replace("\n", "<br/>"), st_txt))
    largeur_utile = taille[0] - 28 * mm
    for sec in doc["sections"]:
        types = sec["types"]
        entete = [Paragraph(f"<b>{esc(c)}</b>", st_ent_d if t != "texte" else st_ent) for c, t in zip(sec["colonnes"], types)]
        data = [entete]
        for ligne in sec["lignes"] or []:
            data.append([Paragraph(esc(_cellule(v, t)), st_cel_d if t != "texte" else st_cel) for v, t in zip(ligne, types)])
        if len(data) == 1:
            data.append([Paragraph("Aucune donnée sur l'exercice", st_cel)] + [""] * (len(types) - 1))
        # largeur de chaque colonne proportionnelle à son contenu le plus long (bornée)
        poids = [
            min(45, max(8 if t != "texte" else 6, len(str(c)), *[len(_cellule(l[j], t)) for l in (sec["lignes"] or [])[:300]]))
            for j, (c, t) in enumerate(zip(sec["colonnes"], types))
        ]
        largeurs = [largeur_utile * w / sum(poids) for w in poids]
        cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), FOREST),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
            ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ]
        for i in sec.get("lignes_fortes") or []:
            if 0 <= i < len(sec["lignes"]):
                cmds.append(("BACKGROUND", (0, i + 1), (-1, i + 1), PISTACHE_LIGHT))
                for j, (v, t) in enumerate(zip(sec["lignes"][i], types)):
                    data[i + 1][j] = Paragraph(f"<b>{esc(_cellule(v, t))}</b>", st_cel_d if t != "texte" else st_cel)
        tbl = Table(data, colWidths=largeurs, repeatRows=1)
        tbl.setStyle(TableStyle(cmds))
        seul = len(doc["sections"]) == 1 and sec["titre"] == doc["titre"]
        bloc = [Spacer(1, 1 * mm) if seul else Paragraph(esc(sec["titre"]), st_h2), tbl]
        if sec.get("note"):
            bloc.append(Paragraph(esc(sec["note"]), st_note))
        story.append(KeepTogether(bloc) if len(data) < 30 else bloc[0])
        if len(data) >= 30:
            story.extend(bloc[1:])

    def pied(canvas, _doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#6B7F70"))
        canvas.drawString(14 * mm, 8 * mm, _pied())
        canvas.drawRightString(taille[0] - 14 * mm, 8 * mm, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()

    pdf.build(story, onFirstPage=pied, onLaterPages=pied)
    return buf.getvalue()


def _nom_feuille(titre: str, pris: set) -> str:
    nom = re.sub(r"[\[\]\*\?/\\:]", " ", titre).strip()[:31] or "Feuille"
    base, k = nom, 2
    while nom in pris:
        suffixe = f" ({k})"
        nom = base[: 31 - len(suffixe)] + suffixe
        k += 1
    pris.add(nom)
    return nom


def rendre_xlsx(doc: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    from .spreadsheet import without_formulas

    wb = Workbook()
    wb.remove(wb.active)
    vert, clair = "14291A", "ECFCCB"
    fin = Side(style="thin", color="DCE6D2")
    bord = Border(left=fin, right=fin, top=fin, bottom=fin)
    fmt_eur = '#,##0.00 "€";[Red]-#,##0.00 "€"'
    pris: set = set()
    if doc.get("paragraphes"):
        ws = wb.create_sheet(_nom_feuille("Synthèse", pris))
        ws["A1"], ws["A2"], ws["A3"] = doc["entete"], doc["titre"], doc["sous_titre"]
        ws["A2"].font = Font(bold=True, size=14, color=vert)
        ligne = 5
        for para in doc["paragraphes"]:
            ws.cell(row=ligne, column=1, value=para).alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[ligne].height = max(15, 15 * (len(para) // 110 + 1 + para.count("\n")))
            ligne += 1
        ws.column_dimensions["A"].width = 120
    for sec in doc["sections"]:
        ws = wb.create_sheet(_nom_feuille(sec["titre"], pris))
        ws["A1"] = doc["entete"]
        ws["A2"] = sec["titre"]
        ws["A3"] = doc["sous_titre"]
        ws["A2"].font = Font(bold=True, size=13, color=vert)
        ws["A1"].font = Font(size=9, color="65A30D")
        ws["A3"].font = Font(size=9, color="4B6351")
        l0 = 5
        for j, col in enumerate(sec["colonnes"], start=1):
            c = ws.cell(row=l0, column=j, value=col)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=vert)
            c.alignment = Alignment(horizontal="right" if sec["types"][j - 1] != "texte" else "left", vertical="center", wrap_text=True)
            c.border = bord
        fortes = set(sec.get("lignes_fortes") or [])
        for i, ligne in enumerate(sec["lignes"] or []):
            for j, (v, t) in enumerate(zip(ligne, sec["types"]), start=1):
                c = ws.cell(row=l0 + 1 + i, column=j, value=v)
                c.border = bord
                if t == "montant" and isinstance(v, (int, float)):
                    c.number_format = fmt_eur
                elif t == "pourcent" and isinstance(v, (int, float)):
                    c.value = v / 100
                    c.number_format = "0.0 %"
                if i in fortes:
                    c.font = Font(bold=True)
                    c.fill = PatternFill("solid", fgColor=clair)
        if sec.get("note"):
            ws.cell(row=l0 + 2 + len(sec["lignes"] or []), column=1, value=sec["note"]).font = Font(italic=True, size=9, color="4B6351")
        ws.cell(row=l0 + 3 + len(sec["lignes"] or []), column=1, value=_pied()).font = Font(size=8, color="6B7F70")
        for j, t in enumerate(sec["types"], start=1):
            longueur = max([len(str(sec["colonnes"][j - 1]))] + [len(_cellule(l[j - 1], t)) for l in (sec["lignes"] or [])[:500]])
            ws.column_dimensions[get_column_letter(j)].width = min(60, max(10, longueur + 2))
        ws.freeze_panes = ws.cell(row=l0 + 1, column=1)
        if sec["lignes"]:
            ws.auto_filter.ref = f"A{l0}:{get_column_letter(len(sec['colonnes']))}{l0 + len(sec['lignes'])}"
        ws.sheet_view.showGridLines = False
    without_formulas(wb)
    wb.properties.title = f"{doc['titre']} — {doc['entete']}"
    wb.properties.creator = "ZLCompta"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def rendre_docx(doc: dict) -> bytes:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    vert = RGBColor(0x14, 0x29, 0x1A)
    d = Document()
    sect = d.sections[0]
    if max((len(s["colonnes"]) for s in doc["sections"]), default=2) > 4:
        sect.orientation = WD_ORIENT.LANDSCAPE
        sect.page_width, sect.page_height = sect.page_height, sect.page_width
    for m in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sect, m, Cm(1.6))
    style = d.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10)

    def ombrer(cell, couleur: str) -> None:
        tc_pr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), couleur)
        tc_pr.append(shd)

    p = d.add_paragraph()
    r = p.add_run(doc["entete"])
    r.font.size, r.font.color.rgb = Pt(9), RGBColor(0x65, 0xA3, 0x0D)
    h = d.add_heading(doc["titre"], level=0)
    for run in h.runs:
        run.font.color.rgb = vert
    p = d.add_paragraph()
    r = p.add_run(doc["sous_titre"])
    r.font.size, r.font.color.rgb = Pt(9.5), RGBColor(0x4B, 0x63, 0x51)
    for para in doc.get("paragraphes") or []:
        d.add_paragraph(para)
    for sec in doc["sections"]:
        h2 = d.add_heading(sec["titre"], level=2)
        for run in h2.runs:
            run.font.color.rgb = vert
        lignes = sec["lignes"] or []
        tbl = d.add_table(rows=1 + max(1, len(lignes)), cols=len(sec["colonnes"]))
        tbl.style = "Table Grid"
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        for j, col in enumerate(sec["colonnes"]):
            cell = tbl.rows[0].cells[j]
            cell.text = ""
            run = cell.paragraphs[0].add_run(col)
            run.bold, run.font.size, run.font.color.rgb = True, Pt(8.5), RGBColor(0xFF, 0xFF, 0xFF)
            if sec["types"][j] != "texte":
                cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
            ombrer(cell, "14291A")
        if not lignes:
            tbl.rows[1].cells[0].text = "Aucune donnée sur l'exercice"
        fortes = set(sec.get("lignes_fortes") or [])
        for i, ligne in enumerate(lignes):
            for j, (v, t) in enumerate(zip(ligne, sec["types"])):
                cell = tbl.rows[i + 1].cells[j]
                run = cell.paragraphs[0].add_run(_cellule(v, t))
                run.font.size = Pt(8.5)
                if t != "texte":
                    cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
                if i in fortes:
                    run.bold = True
                    ombrer(cell, "ECFCCB")
        if sec.get("note"):
            p = d.add_paragraph()
            r = p.add_run(sec["note"])
            r.italic, r.font.size = True, Pt(8.5)
    p = d.add_paragraph()
    r = p.add_run(_pied())
    r.font.size, r.font.color.rgb = Pt(7.5), RGBColor(0x6B, 0x7F, 0x70)
    d.core_properties.title = f"{doc['titre']} — {doc['entete']}"
    d.core_properties.author = "ZLCompta"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------- fichiers


def normaliser_format(fmt: Any) -> str:
    f = str(fmt or "pdf").strip().lower().lstrip(".")
    f = _ALIAS_FORMAT.get(f, f)
    if f not in FORMATS:
        raise ValueError(f"format inconnu « {fmt} » (choix : pdf, xlsx pour Excel, docx pour Word)")
    return f


def _slug(t: str) -> str:
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-").lower()[:60] or "document"


def _nettoyer_anciens() -> None:
    limite = time.time() - DUREE_CONSERVATION_S
    for f in DOSSIER_DOCUMENTS.glob("*"):
        try:
            if f.is_file() and f.stat().st_mtime < limite:
                f.unlink()
        except OSError:
            pass


def enregistrer_octets_document(contenu: bytes, fmt: str, base_nom: str) -> Dict[str, Any]:
    """Enregistre un document binaire déjà généré (ex. Dossier de Révision PDF) pour téléchargement IA."""
    fmt = normaliser_format(fmt)
    DOSSIER_DOCUMENTS.mkdir(parents=True, exist_ok=True)
    _nettoyer_anciens()
    jeton = secrets.token_urlsafe(12)
    nom = f"{_slug(base_nom)}.{fmt}"
    (DOSSIER_DOCUMENTS / f"{jeton}__{nom}").write_bytes(contenu)
    return {"jeton": jeton, "fichier": nom, "format": fmt, "taille_octets": len(contenu), "url": f"/api/ai/documents/{jeton}"}


def enregistrer_document(doc: dict, fmt: str, base_nom: str) -> Dict[str, Any]:
    """Rend le document, l'écrit dans le dossier de données et renvoie ses références de téléchargement."""
    fmt = normaliser_format(fmt)
    contenu = {"pdf": rendre_pdf, "xlsx": rendre_xlsx, "docx": rendre_docx}[fmt](doc)
    return enregistrer_octets_document(contenu, fmt, base_nom)


def retrouver_document(jeton: str) -> Optional[Path]:
    if not _JETON.match(jeton or ""):
        return None
    trouves = [p for p in DOSSIER_DOCUMENTS.glob(f"{jeton}__*") if p.is_file()]
    return trouves[0] if trouves else None


def nom_affiche(chemin: Path) -> str:
    return chemin.name.split("__", 1)[1]


def type_mime(chemin: Path) -> str:
    return FORMATS.get(chemin.suffix.lstrip(".").lower(), "application/octet-stream")


def generer_document(db: Session, co: Company, fy: FiscalYear, document: str, fmt: str, commentaires: Optional[str] = None) -> Dict[str, Any]:
    doc = construire_document(db, co, fy, document, commentaires)
    res = enregistrer_document(doc, fmt, f"{document}-{co.name}-{fy.millesime}")
    res["document"] = document
    res["titre"] = doc["titre"]
    res["sections"] = [s["titre"] for s in doc["sections"]]
    return res
