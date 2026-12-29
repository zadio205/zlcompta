"""Relecture d'une liasse avant dépôt : cases, contrôles DGFiP et concordances avec la comptabilité. Ne modifie rien."""
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import JournalEntry
from . import edi  # noqa: F401 — à charger avant `liasse`, qui en dépend
from .accounting import compute_trial_balance
from .liasse import LiasseBuilderService
from .liasse.builder import set_aside_overrides
from .tax_forms import compute_all_tax_forms

_builder = LiasseBuilderService()


def _forms(report: dict) -> List[dict]:
    return report["forms_ui"]


def review_liasse(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    """Synthèse de la liasse et points à régler, chacun avec les deux montants comparés."""
    _pivot, report, company, fy = _builder.build_from_company_db(db, company_id, fiscal_year_id)
    taxes = compute_all_tax_forms(db, company_id, fiscal_year_id, read_only=True)
    balance = compute_trial_balance(db, company_id, fiscal_year_id)
    is_company = (company.tax_system or "").upper() == "IS"

    def solde(*prefixes: str) -> float:
        return round(sum(r["solde_net"] for r in balance if r["account_num"].startswith(prefixes)), 2)

    def cell(form: str, zone: str) -> Optional[float]:
        fields = next((f["fields"] for f in _forms(report) if f["form_code"] == form), [])
        return next((float(z["effective_value"]) for z in fields if z["zone_code"] == zone), None)

    drafts = (
        db.query(JournalEntry.id)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fiscal_year_id, JournalEntry.status != "VALIDE")
        .count()
    )
    points: List[dict] = []

    def point(code: str, label: str, **amounts) -> None:
        points.append({"code": code, "libelle": label, **amounts})

    if drafts:
        point("BROUILLARD", "Écritures encore en brouillard : les cases peuvent encore bouger.", nombre=drafts)
    waiting = solde("471", "472", "473")
    if abs(waiting) >= 0.01:
        point("COMPTE_ATTENTE", "Compte d'attente non soldé.", solde=waiting)

    tax = None
    if is_company:
        total = float(taxes["is_calc"]["total_is"])
        booked = solde("695")
        tax = {"calcule": total, "comptabilise_695": booked, "detail": taxes["is_calc"]}
        if abs(total - booked) >= 1:
            point("IS_NON_CONCORDANT", "L'impôt calculé n'est pas celui passé en 695.", calcule=total, comptabilise=booked)
        credits = next((f["amount_due"] for f in taxes["forms"] if f["code"] == "2069-RCI-SD"), 0.0)
        declared = cell("2065-SD", "320")
        if declared is not None and abs(declared - credits) >= 1:
            point("CREDITS_IMPOT", "Case 320 de la 2065 différente du total de la 2069-RCI.", case_2065=declared, total_2069_rci=credits)
    result = cell("2058-A-SD", "XN") if is_company else None
    if result is not None and taxes["resultat_fiscal"] > 0 and abs(result - taxes["resultat_fiscal"]) >= 1:
        point("RESULTAT_FISCAL", "Résultat fiscal différent entre la 2058-A et le calcul de l'impôt.", case_2058a=result, calcul=taxes["resultat_fiscal"])

    movable, typed = -solde("76"), cell("2031-SD", "L2T")
    if typed == 0 and movable >= 1:
        point("REVENUS_MOBILIERS_2031", "Produits financiers à examiner : les revenus mobiliers se déduisent en ligne 2 de la 2031, à saisir.", comptes_76=movable)

    assets = {r["code"]: r["value"] for f in taxes["forms"] if f["code"] == "2054-2059" for r in f["lines"]}
    for code, label, booked in (("2054", "brut", solde("20", "21")), ("2055", "amortissements", -solde("28"))):
        if abs(assets[code] - booked) >= 1:
            point(f"IMMOBILISATIONS_{code}", f"Fichier des immobilisations et comptabilité en désaccord ({label}).", fichier=assets[code], comptabilite=booked)

    overrides = [
        {"formulaire": f["form_code"], "case": z["zone_code"], "libelle": z["label"], "calcule": z["base_value"], "retenu": z["effective_value"],
         "motif": z["override_reason"] or "", "auteur": z["override_updated_by"]}
        for f in _forms(report) for z in f["fields"] if z["is_overridden"] and not z["internal"]
    ]
    if any(not o["motif"] for o in overrides):
        point("SURCHARGE_SANS_MOTIF", "Case modifiée à la main sans motif.", nombre=sum(1 for o in overrides if not o["motif"]))

    set_aside = set_aside_overrides(db, company_id, fiscal_year_id)
    if set_aside:
        point(
            "ANCIENNES_SURCHARGES",
            "Corrections manuelles saisies avant les formulaires officiels, non appliquées : la case désigne maintenant autre chose.",
            cases=[f"{o['form_code']} {o['former_zone']} = {o['value']}" for o in set_aside],
        )
    if report["form_edition"]["status"] != "OFFICIELLE":
        point("EDITION_FORMULAIRES", report["form_edition"]["label"])

    return {
        "edition_formulaires": report["form_edition"]["label"],
        "millesime": report["millesime"],
        "regime": report["regime"],
        "imposition": report["tax_system"],
        "exercice_cloture": bool(fy.is_closed),
        "formulaires": [{"code": f["form_code"], "titre": f["title"], "montant_cle": f["summary_value"]} for f in _forms(report)],
        "controles": {
            "total": len(report["validation_results"]),
            "bloquants_en_echec": [{"formulaire": c["form"], "code": c["code"], "libelle": c["label"], "detail": c["detail"]} for c in report["blocking_errors"]],
        },
        "resultat_fiscal": taxes["resultat_fiscal"],
        "passage": taxes["passage"],
        "deficits_imputes": taxes["deficits_imputes"],
        "impot": tax,
        "retraitements": taxes["adjustments"],
        "surcharges": overrides,
        "autres_formulaires": [{"code": f["code"], "titre": f["title"], "montant": f["amount_due"]} for f in taxes["forms"]] if is_company else [],
        "points_a_regler": points,
    }


def liasse_form(db: Session, company_id: int, fiscal_year_id: int, form_code: str) -> dict:
    """Cases renseignées d'un formulaire."""
    _pivot, report, _company, _fy = _builder.build_from_company_db(db, company_id, fiscal_year_id)
    wanted = form_code.strip().upper()
    form = next((f for f in _forms(report) if f["form_code"].upper() in (wanted, f"{wanted}-SD")), None)
    if not form:
        raise HTTPException(status_code=404, detail=f"Formulaire {form_code} absent de cette liasse ({', '.join(report['forms_included'])}).")
    return {
        "formulaire": form["form_code"],
        "titre": form["title"],
        "cases": [
            {"case": z["zone_code"], "libelle": z["label"], "colonne": z["column"], "valeur": z["effective_value"], "surchargee": z["is_overridden"]}
            for z in form["fields"] if not z["internal"] and z["effective_value"] not in (0, 0.0, "", None)
        ],
        "controles": [{"code": c["code"], "libelle": c["label"], "ok": c["ok"]} for c in form["validation_results"]],
    }


def liasse_cell(db: Session, company_id: int, fiscal_year_id: int, form_code: str, zone_code: str) -> dict:
    """Comptes et formule qui composent une case."""
    code = form_code.strip().upper().replace("BIS", "bis")
    code = code if code.endswith("-SD") else f"{code}-SD"
    return _builder.get_zone_breakdown_from_db(db, company_id, fiscal_year_id, code, zone_code.strip())
