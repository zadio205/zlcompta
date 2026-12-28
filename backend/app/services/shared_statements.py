"""
États comptables que le cabinet laisse un client consulter, en lecture seule.

Chaque état devient un tableau (titres, colonnes, lignes) qui sert à l'écran comme au PDF. Seul ce qui y est écrit part
chez le client : ni numéro interne, ni alerte de révision, ni nom des collaborateurs.
"""
from __future__ import annotations

from datetime import date
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..auth.context import CLIENT_VIEWS, current_user
from ..models import FiscalYear, JournalEntry
from .accounting import (
    compute_auxiliary_and_aged_balance,
    compute_financial_statements,
    compute_general_ledger,
    compute_trial_balance,
    shorten_ledger,
)
from .client_space import get_company
from .missions.commun import jour
from .pdf_engine import _eur, build_table_pdf

ROWS_PER_ACCOUNT = 50


def _text(*labels: str) -> List[dict]:
    return [{"label": label, "amount": False} for label in labels]


def _amounts(*labels: str) -> List[dict]:
    return [{"label": label, "amount": True} for label in labels]


def _row(*cells, strong: bool = False) -> dict:
    return {"cells": list(cells), "strong": strong}


def _group(title: str, rows: List[dict], **more) -> dict:
    return {"title": title, "rows": rows, **more}


def _lines(*lines: tuple) -> List[dict]:
    """Rubriques d'un état : une rubrique à zéro ne s'affiche pas, un total toujours."""
    return [_row(label, value, strong=strong) for label, value, strong in lines if strong or abs(value) >= 0.005]


def _balance(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    amounts = ("debit", "credit", "solde_debiteur", "solde_crediteur")
    accounts = [r for r in compute_trial_balance(db, company_id, fiscal_year_id) if r["debit"] or r["credit"]]
    rows = [_row(r["account_num"], r["account_label"], *(r[a] for a in amounts)) for r in accounts]
    if rows:
        rows.append(_row("", "Total", *(round(sum(r[a] for r in accounts), 2) for a in amounts), strong=True))
    return {"columns": _text("Compte", "Libellé") + _amounts("Débit", "Crédit", "Solde débiteur", "Solde créditeur"), "groups": [_group("", rows)]}


def _ledger(db: Session, company_id: int, fiscal_year_id: int, *, account: str = "", search: str = "", limit: Optional[int] = None) -> dict:
    accounts = compute_general_ledger(db, company_id, fiscal_year_id, account or None)
    if account:
        accounts, limit = [a for a in accounts if a["account_num"] == account], None
    groups = []
    for acc in shorten_ledger(accounts, search=search, rows_per_account=limit):
        rows = [
            _row(jour(date.fromisoformat(m["ecriture_date"])), m["piece_ref"] or "", m["line_label"] or "", m["debit"], m["credit"], m["solde_cumule"])
            for m in acc["movements"]
        ]
        hidden = acc["movement_count"] - len(rows)
        if not hidden and not search:
            rows.append(_row("", "", "Total", acc["total_debit"], acc["total_credit"], acc["solde_final"], strong=True))
        groups.append(_group(f"{acc['account_num']} {acc['account_label']}", rows, account=acc["account_num"], balance=acc["solde_final"], hidden_rows=hidden))
    return {"columns": _text("Date", "Pièce", "Libellé") + _amounts("Débit", "Crédit", "Solde"), "groups": groups}


def _balance_sheet(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    sheet = compute_financial_statements(db, company_id, fiscal_year_id)["bilan"]
    a, p = sheet["actif"], sheet["passif"]
    assets = _lines(
        ("Capital souscrit non appelé", a["capital_souscrit_non_appele"], False),
        ("Immobilisations incorporelles", a["immobilisations_incorporelles"]["net"], False),
        ("Immobilisations corporelles", a["immobilisations_corporelles"]["net"], False),
        ("Immobilisations financières", a["immobilisations_financieres"]["net"], False),
        ("Total actif immobilisé", a["total_actif_immobilise"], True),
        ("Stocks et en-cours", a["stocks"], False),
        ("Créances clients", a["creances_clients"], False),
        ("Autres créances", a["creances_fiscales_sociales"], False),
        ("Disponibilités (banque et caisse)", a["disponibilites"], False),
        ("Charges constatées d'avance", a["charges_constatees_avance"], False),
        ("Total actif circulant", a["total_actif_circulant"], True),
        ("Total général", a["total_actif"], True),
    )
    liabilities = _lines(
        ("Capital", p["capital_social"], False),
        ("Réserves", p["reserves"], False),
        ("Report à nouveau", p["report_a_nouveau"], False),
        ("Résultat de l'exercice", p["resultat_exercice"], False),
        ("Subventions d'investissement", p["subventions_investissement"], False),
        ("Provisions réglementées", p["provisions_reglementees"], False),
        ("Total capitaux propres", p["total_capitaux_propres"], True),
        ("Provisions pour risques et charges", p["provisions_risques_charges"], False),
        ("Emprunts et dettes financières", p["dettes_financieres"], False),
        ("Découverts bancaires", p["concours_bancaires"], False),
        ("Dettes fournisseurs", p["dettes_fournisseurs"], False),
        ("Dettes sociales", p["dettes_sociales"], False),
        ("Dettes fiscales et autres dettes", p["dettes_fiscales"], False),
        ("Produits constatés d'avance", p["produits_constates_avance"], False),
        ("Total dettes", p["total_dettes"], True),
        ("Total général", p["total_passif"], True),
    )
    return {"columns": _text("Rubrique") + _amounts("Montant net"), "groups": [_group("Actif", assets), _group("Passif", liabilities)]}


def _income_statement(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    r = compute_financial_statements(db, company_id, fiscal_year_id)["compte_de_resultat"]
    rows = _lines(
        ("Chiffre d'affaires", r["chiffre_affaires"], False),
        ("Production stockée", r["production_stockee"], False),
        ("Production immobilisée", r["production_immobilisee"], False),
        ("Subventions d'exploitation", r["subventions_exploitation"], False),
        ("Autres produits d'exploitation", r["autres_produits_exploitation"], False),
        ("Total des produits d'exploitation", r["total_produits_exploitation"], True),
        ("Achats", -r["achats_consommes"], False),
        ("Autres achats et charges externes", -r["autres_achats_charges_externes"], False),
        ("Impôts et taxes", -r["impots_taxes"], False),
        ("Charges de personnel", -r["charges_personnel"], False),
        ("Autres charges de gestion", -r["autres_charges_exploitation"], False),
        ("Dotations aux amortissements et provisions", -r["dotations_amortissements"], False),
        ("Résultat d'exploitation", r["resultat_exploitation"], True),
        ("Résultat financier", r["resultat_financier"], False),
        ("Résultat exceptionnel", r["resultat_exceptionnel"], False),
        ("Impôt sur les bénéfices", -r["impot_sur_benefices"], False),
        ("Résultat net", r["resultat_net"], True),
    )
    return {"columns": _text("Rubrique") + _amounts("Montant"), "groups": [_group("", rows)]}


def _open_items(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    ages = ("non_echu", "d0_30", "d31_60", "d61_90", "d90_plus")
    aged = compute_auxiliary_and_aged_balance(db, company_id, fiscal_year_id)

    def rows(parties: List[dict]) -> List[dict]:
        waiting = [{**p, "open": round(sum(p[a] for a in ages), 2)} for p in parties]
        waiting = [p for p in waiting if p["open"] or any(p[a] for a in ages)]
        out = [_row(p["label"], p["open"], *(p[a] for a in ages)) for p in waiting]
        if out:
            out.append(_row("Total", *(round(sum(p[a] for p in waiting), 2) for a in ("open", *ages)), strong=True))
        return out

    return {
        "columns": _text("Nom") + _amounts("Reste dû", "Pas encore échu", "Retard jusqu'à 30 jours", "31 à 60 jours", "61 à 90 jours", "Plus de 90 jours"),
        "groups": [_group("Vos clients vous doivent", rows(aged["clients"])), _group("Vous devez à vos fournisseurs", rows(aged["suppliers"]))],
    }


_BUILDERS = {"BILAN": _balance_sheet, "RESULTAT": _income_statement, "BALANCE": _balance, "GRAND_LIVRE": _ledger, "TIERS": _open_items}


def choices(db: Session, company_id: int) -> dict:
    """États ouverts au client connecté, et exercices qui ont des écritures, le plus récent d'abord."""
    views = [{"id": v, "label": label} for v, label in CLIENT_VIEWS.items() if v in current_user().shared_views]
    used = db.query(JournalEntry.fiscal_year_id).filter(JournalEntry.company_id == company_id)
    years = db.query(FiscalYear).filter(FiscalYear.company_id == company_id, FiscalYear.id.in_(used)).order_by(FiscalYear.end_date.desc()) if views else ()
    return {"statements": views, "fiscal_years": [{"id": fy.id, "label": fy.label} for fy in years]}


def _open(db: Session, company_id: int, view: str, fiscal_year_id: int):
    """Contrôlé à chaque lecture : un état retiré par le cabinet se ferme aussitôt."""
    company = get_company(db, company_id)
    if view not in CLIENT_VIEWS or view not in current_user().shared_views:
        raise HTTPException(status_code=403, detail="Votre cabinet ne partage pas cet état avec vous.")
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if fy is None:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    return company, fy


def statement(db: Session, company_id: int, view: str, fiscal_year_id: int, *, account: str = "", search: str = "") -> dict:
    _, fy = _open(db, company_id, view, fiscal_year_id)
    options = {"account": account, "search": search, "limit": ROWS_PER_ACCOUNT} if view == "GRAND_LIVRE" else {}
    return {
        "id": view,
        "label": CLIENT_VIEWS[view],
        "period": f"Du {jour(fy.start_date)} au {jour(fy.end_date)}",
        "provisional": not fy.is_closed,
        **_BUILDERS[view](db, company_id, fiscal_year_id, **options),
    }


def statement_pdf(db: Session, company_id: int, view: str, fiscal_year_id: int) -> tuple[bytes, str]:
    company, fy = _open(db, company_id, view, fiscal_year_id)
    table = _BUILDERS[view](db, company_id, fiscal_year_id)
    columns = table["columns"]
    wide = len(columns) > 2
    rows = []
    for group in table["groups"]:
        if group["title"] and group["rows"]:
            rows.append([group["title"][:60], *(["" for _ in columns[1:]])])
        for row in group["rows"]:
            rows.append([_eur(cell) if column["amount"] else str(cell)[:45] for cell, column in zip(row["cells"], columns)])
    pdf = build_table_pdf(
        CLIENT_VIEWS[view],
        f"Du {jour(fy.start_date)} au {jour(fy.end_date)}" + ("" if fy.is_closed else " • Situation provisoire"),
        f"{company.name} • SIREN {company.siren}",
        [c["label"] for c in columns],
        rows,
        landscape_mode=wide,
        footer_note="Édité par ZLCompta",
    )
    return pdf, f"{view.lower().replace('_', '-')}-{fy.millesime}.pdf"
