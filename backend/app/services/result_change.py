"""« Pourquoi le résultat a-t-il baissé ? » : l'écart avec l'exercice précédent, décomposé par famille et par compte. Ne modifie rien."""
import calendar
from datetime import date
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import EntryLine, FiscalYear, JournalEntry
from .annual_legal import add_months
from .tax_rules import year_share

_FAMILIES = (
    (("70",), "Chiffre d'affaires"),
    (("71", "72"), "Production stockée et immobilisée"),
    (("74",), "Subventions d'exploitation"),
    (("75", "79"), "Autres produits et transferts de charges"),
    (("60",), "Achats et variation de stocks"),
    (("61", "62"), "Charges externes"),
    (("63",), "Impôts et taxes"),
    (("64",), "Personnel"),
    (("65",), "Autres charges de gestion"),
    (("68", "78"), "Amortissements et provisions"),
    (("66", "76"), "Résultat financier"),
    (("67", "77"), "Résultat exceptionnel"),
    (("69",), "Impôt sur les bénéfices et participation"),
)
_LISTED = 100


def _family(account: str) -> str:
    return next((name for prefixes, name in _FAMILIES if account.startswith(prefixes)), "Autres comptes")


def _month_end(day: date) -> bool:
    return day.day == calendar.monthrange(day.year, day.month)[1]


def _profit_by_account(db: Session, company_id: int, fy: FiscalYear, until: date) -> Dict[str, dict]:
    """Apport de chaque compte au résultat, du début de l'exercice à cette date : produit positif, charge négative."""
    rows = (
        db.query(EntryLine.account_num, func.max(EntryLine.account_label), func.sum(EntryLine.credit - EntryLine.debit))
        .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.ecriture_date <= until)
        .filter(EntryLine.account_num.like("6%") | EntryLine.account_num.like("7%"))
        .group_by(EntryLine.account_num)
    )
    return {num: {"label": label or num, "amount": round(amount or 0.0, 2)} for num, label, amount in rows}


def result_change(db: Session, company_id: int, fiscal_year_id: int, until: Optional[date] = None) -> dict:
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice introuvable.")
    previous = db.query(FiscalYear).filter(
        FiscalYear.company_id == company_id, FiscalYear.end_date < fy.start_date).order_by(FiscalYear.end_date.desc()).first()
    if not previous:
        raise HTTPException(status_code=400, detail="Aucun exercice précédent dans ce dossier : importez-le (FEC) pour comparer.")
    last_entry = (
        db.query(func.max(JournalEntry.ecriture_date)).join(EntryLine, EntryLine.entry_id == JournalEntry.id)
        .filter(JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fy.id)
        .filter(EntryLine.account_num.like("6%") | EntryLine.account_num.like("7%")).scalar()
    )
    if not last_entry:
        raise HTTPException(status_code=400, detail="Cet exercice n'a aucun produit ni charge.")
    # Exercice en cours : on s'arrête à la dernière écriture, sinon les mois pas encore saisis passeraient pour une baisse
    cut = until or (fy.end_date if fy.end_date <= date.today() else last_entry)
    if not fy.start_date <= cut <= fy.end_date:
        raise HTTPException(status_code=400, detail=f"La date doit être dans l'exercice, du {fy.start_date:%d/%m/%Y} au {fy.end_date:%d/%m/%Y}.")
    full = cut == fy.end_date
    if full:
        before = previous.end_date
    else:
        months = (fy.start_date.year - previous.start_date.year) * 12 + fy.start_date.month - previous.start_date.month
        before = add_months(cut, -months)
        if _month_end(cut):
            before = before.replace(day=calendar.monthrange(before.year, before.month)[1])
        before = min(before, previous.end_date)

    now, then = _profit_by_account(db, company_id, fy, cut), _profit_by_account(db, company_id, previous, before)
    accounts: List[dict] = []
    families: Dict[str, dict] = {}
    for num in sorted(set(now) | set(then)):
        a, b = now.get(num, {}).get("amount", 0.0), then.get(num, {}).get("amount", 0.0)
        family = families.setdefault(_family(num), {"famille": _family(num), "montant": 0.0, "precedent": 0.0})
        family["montant"], family["precedent"] = round(family["montant"] + a, 2), round(family["precedent"] + b, 2)
        if abs(a - b) >= 0.01:
            accounts.append({"compte": num, "libelle": (now.get(num) or then[num])["label"], "montant": a, "precedent": b, "effet": round(a - b, 2)})
    for family in families.values():
        family["effet"] = round(family["montant"] - family["precedent"], 2)
    accounts.sort(key=lambda r: r["effet"])
    total, total_before = round(sum(r["amount"] for r in now.values()), 2), round(sum(r["amount"] for r in then.values()), 2)

    points: List[dict] = []

    def point(code: str, label: str, **more) -> None:
        points.append({"code": code, "libelle": label, **more})

    if not then:
        point("PRECEDENT_VIDE", "Aucun produit ni charge sur la période précédente : la comparaison ne prouve rien.")
    elif not any(num.startswith("6") for num in then):
        point("PRECEDENT_SANS_CHARGES", "La période précédente n'a aucune charge : elle n'est pas complète, la comparaison ne prouve rien.")
    share, share_before = year_share(fy.start_date, cut), year_share(previous.start_date, before)
    if abs(share - share_before) > 0.05:
        point("DUREES_DIFFERENTES", "Les deux périodes n'ont pas la même durée.", mois=round(share * 12, 1), mois_precedent=round(share_before * 12, 1))
    if not full:
        point("PERIODE_PARTIELLE", "Exercice comparé jusqu'à cette date : les écritures d'inventaire (stocks, amortissements, charges à payer) n'y sont pas forcément.", au=str(cut), derniere_ecriture=str(last_entry))

    def booked(rows: Dict[str, dict], prefix: str) -> float:
        return round(-sum(r["amount"] for num, r in rows.items() if num.startswith(prefix)), 2)

    has_assets = db.query(EntryLine.id).join(JournalEntry, EntryLine.entry_id == JournalEntry.id).filter(
        JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fy.id,
        EntryLine.account_num.like("20%") | EntryLine.account_num.like("21%")).first()
    if not booked(now, "681") and (booked(then, "681") or has_assets):
        point("DOTATIONS_ABSENTES", "Aucune dotation aux amortissements sur la période : le résultat est surévalué.", precedent=booked(then, "681"))
    for prefix, code, label in (("695", "IS_ABSENT", "L'impôt sur les sociétés n'est comptabilisé que sur la période précédente."),
                                ("603", "VARIATION_DE_STOCK_ABSENTE", "La variation de stock n'est comptabilisée que sur la période précédente.")):
        if not any(num.startswith(prefix) for num in now) and any(num.startswith(prefix) for num in then):
            point(code, label, precedent=booked(then, prefix))
    # Une charge présente l'an dernier et absente cette année peut être une économie, ou un oubli de saisie
    gone = [{"compte": r["compte"], "libelle": r["libelle"], "precedent": -r["precedent"]} for r in accounts
            if r["compte"][0] == "6" and r["compte"] not in now and not r["compte"].startswith(("67", "681", "603", "695"))]
    if gone:
        point("CHARGES_DISPARUES", "Charges de la période précédente sans équivalent : économie ou facture non saisie ?", comptes=sorted(gone, key=lambda r: -r["precedent"])[:20])
    drafts = db.query(JournalEntry.id).filter(
        JournalEntry.company_id == company_id, JournalEntry.fiscal_year_id == fy.id, JournalEntry.status != "VALIDE", JournalEntry.ecriture_date <= cut).count()
    if drafts:
        point("BROUILLARD", "Écritures non validées comprises dans le résultat.", nombre=drafts)

    listed = sorted(sorted(accounts, key=lambda r: -abs(r["effet"]))[:_LISTED], key=lambda r: r["effet"])
    return {
        "du": str(fy.start_date), "au": str(cut), "precedent_du": str(previous.start_date), "precedent_au": str(before),
        "resultat": total, "resultat_precedent": total_before, "variation": round(total - total_before, 2),
        "familles": sorted(families.values(), key=lambda r: r["effet"]), "comptes": listed, "comptes_non_listes": len(accounts) - len(listed),
        "points_a_regler": points,
    }
