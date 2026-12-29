"""« Où en est ma trésorerie, et dans trente jours ? » : solde des comptes, puis chaque mouvement daté déjà connu. Ne modifie rien.

Aucun coefficient ni moyenne : seules les factures ouvertes, les échéanciers, les échéances fiscales calculées et les écritures de banque
déjà saisies comptent. Ce qui n'a pas de date est signalé à part.
"""
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import BankConnection, BankTransaction, CommercialDoc, Company, EntryLine, FacturXInvoice, FiscalYear, JournalEntry, ThirdParty
from .loans_analytics import _installment_date, get_leasings_overview, get_loans_overview
from .tax_calendar import tax_deadlines

MAX_DAYS = 180
_CASH = ("512", "514", "53")
_OPENING = ("AN", "RAN")
NOT_INCLUDED = [
    "ventes et achats pas encore facturés, abonnements à émettre",
    "salaires et cotisations des prochains mois, s'ils ne sont pas saisis",
    "échéances fiscales sans montant connu",
]


def _years_read(db: Session, company_id: int, start: date) -> List[FiscalYear]:
    """L'exercice en cours, et ceux d'avant tant que les à-nouveaux n'ont pas repris leurs soldes."""
    years = db.query(FiscalYear).filter(FiscalYear.company_id == company_id, FiscalYear.start_date <= start).order_by(FiscalYear.start_date.desc()).all()
    out = []
    for fy in years:
        out.append(fy)
        if db.query(JournalEntry.id).filter(JournalEntry.fiscal_year_id == fy.id, JournalEntry.journal_code.in_(_OPENING)).first():
            break
    return out


def _open_items(db: Session, company_id: int, lines: List[tuple]) -> List[dict]:
    """Factures ouvertes par tiers. Un règlement ou un avoir non lettré s'impute sur les plus anciennes."""
    due_dates: Dict[int, date] = {}
    for model in (CommercialDoc, FacturXInvoice):
        due_dates.update(db.query(model.linked_entry_id, model.due_date).filter(
            model.company_id == company_id, model.linked_entry_id.is_not(None), model.due_date.is_not(None)).all())
    terms = {
        (kind, (code or "").strip().upper()): 30 if days is None else days
        for kind, code, days in db.query(ThirdParty.party_type, ThirdParty.code_aux, ThirdParty.payment_terms_days).filter(ThirdParty.company_id == company_id)
    }
    parties: Dict[tuple, dict] = {}
    for line, entry in lines:
        if line.ecriture_let or not line.account_num.startswith(("401", "404", "411")):
            continue
        client = line.account_num.startswith("411")
        aux = (line.comp_aux_num or "").strip()
        party = parties.setdefault((client, line.account_num, aux.upper()), {"client": client, "name": "", "invoices": [], "paid": 0.0})
        party["name"] = party["name"] or (line.comp_aux_lib or "").strip() or aux or line.account_label or line.account_num
        amount = round((line.debit - line.credit) * (1 if client else -1), 2)
        if amount <= 0:
            party["paid"] = round(party["paid"] - amount, 2)
            continue
        due = entry.piece_date or entry.ecriture_date
        if entry.journal_code not in _OPENING:
            due = due_dates.get(entry.id) or due + timedelta(days=terms.get(("CLIENT" if client else "FOURNISSEUR", aux.upper()), 30))
        party["invoices"].append({"due": due, "ref": entry.piece_ref or entry.ecriture_num, "amount": amount})
    out = []
    for party in parties.values():
        paid = party["paid"]
        for invoice in sorted(party["invoices"], key=lambda i: i["due"]):
            used = min(paid, invoice["amount"])
            paid, left = round(paid - used, 2), round(invoice["amount"] - used, 2)
            if left >= 0.01:
                out.append({"client": party["client"], "tiers": party["name"], "piece": invoice["ref"], "due": invoice["due"], "amount": left})
    return out


def cash_forecast(db: Session, company_id: int, start: Optional[date] = None, days: int = 30) -> dict:
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    if not 1 <= days <= MAX_DAYS:
        raise HTTPException(status_code=400, detail=f"Le nombre de jours doit être compris entre 1 et {MAX_DAYS}.")
    start = start or date.today()
    end = start + timedelta(days=days)
    years = _years_read(db, company_id, start)
    if not years:
        raise HTTPException(status_code=400, detail=f"Aucun exercice ouvert au {start:%d/%m/%Y}.")
    points: List[dict] = []

    def point(code: str, label: str, **more) -> None:
        points.append({"code": code, "libelle": label, **more})

    every = (
        db.query(EntryLine, JournalEntry).join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
        .filter(JournalEntry.company_id == company_id, JournalEntry.ecriture_date <= end)
        .filter(JournalEntry.fiscal_year_id.in_([fy.id for fy in years]) | (JournalEntry.ecriture_date > start))
        .filter(EntryLine.account_num.like("5%") | EntryLine.account_num.like("4%")).all()
    )
    past = [(l, e) for l, e in every if e.ecriture_date <= start]
    accounts: Dict[str, float] = defaultdict(float)
    for line, _entry in past:
        if line.account_num.startswith(_CASH):
            accounts[line.account_num] += line.debit - line.credit
    opening_balance = round(sum(accounts.values()), 2)
    if len(years) > 1:
        point("A_NOUVEAUX_ABSENTS", "Les à-nouveaux ne sont pas passés : les soldes des exercices précédents sont repris directement.", exercices=[fy.label for fy in years])

    last_bank = max((e.ecriture_date for l, e in past if l.account_num.startswith(_CASH) and e.journal_code not in _OPENING), default=None)
    if last_bank is None or (start - last_bank).days > 31:
        point("BANQUE_PAS_A_JOUR", "Aucune écriture de banque depuis plus d'un mois : le solde de départ est probablement dépassé.", derniere_ecriture=str(last_bank) if last_bank else None)

    # --- mouvements datés ---
    moves: List[dict] = []

    def move(day: date, kind: str, label: str, amount: float, **more) -> None:
        if abs(amount) >= 0.01:
            moves.append({"date": str(max(day, start)), "nature": kind, "libelle": label, "montant": round(amount, 2), "en_retard": day < start, **more})

    late = []
    for item in _open_items(db, company_id, past):
        if item["due"] > end:
            continue
        if item["client"] and item["due"] < start:
            late.append({"tiers": item["tiers"], "piece": item["piece"], "montant": item["amount"], "echeance": str(item["due"]), "jours": (start - item["due"]).days})
        else:
            move(item["due"], "CLIENT" if item["client"] else "FOURNISSEUR", f"{item['tiers']} — {item['piece']}", item["amount"] if item["client"] else -item["amount"], echeance=str(item["due"]))

    current = years[0]
    for loan in get_loans_overview(db, company_id, current.id)["loans"]:
        first = date.fromisoformat(loan["start_date"])
        for row in loan["schedule"]:
            day = _installment_date(row, first.day)
            if start < day <= end and not row["booked"]:
                move(day, "EMPRUNT", f"{loan['name']}, échéance {row['installment']}", -row["total_payment"])
    leasings = get_leasings_overview(db, company_id, current.id)
    for contract in leasings["contracts"]:
        for row in contract["schedule"]:
            day = _installment_date(row, 1)
            if start < day <= end and not row["booked"]:
                move(day, "CREDIT_BAIL", f"{contract['name']}, loyer {row['installment']}", -row["rent_ttc"])

    taxes = tax_deadlines(db, company_id, start, days)
    for due in taxes["echeances"]:
        if due["montant"]:
            move(date.fromisoformat(due["date"]), due["code"], due["libelle"], -due["montant"], provisoire=due["provisoire"])
    unknown = [d["libelle"] for d in taxes["echeances"] if d["montant"] is None and d["code"] not in ("LIASSE", "CVAE_DECLARATION")]
    if unknown:
        point("ECHEANCES_SANS_MONTANT", "Échéances fiscales de la période absentes du total, faute de montant.", echeances=unknown)
    if any(d.get("autre_montant") not in (None, d["montant"]) for d in taxes["echeances"]):
        point("TVA_SELON_EXIGIBILITE", "TVA comptée selon les débits : le montant change si elle est due à l'encaissement.")

    # Écritures de banque déjà datées après le départ, sans la part qui règle une facture ouverte ci-dessus
    future: Dict[int, dict] = {}
    for line, entry in every:
        if entry.ecriture_date > start and entry.journal_code not in _OPENING:
            row = future.setdefault(entry.id, {"entry": entry, "cash": 0.0, "party": 0.0})
            if line.account_num.startswith(_CASH):
                row["cash"] += line.debit - line.credit
            elif line.account_num.startswith(("401", "404", "411")):
                row["party"] += line.debit - line.credit
    for row in future.values():
        if abs(row["cash"]) >= 0.01:
            move(row["entry"].ecriture_date, "BANQUE_SAISIE", row["entry"].label or row["entry"].piece_ref, row["cash"] + row["party"])

    moves.sort(key=lambda m: (m["date"], m["montant"] > 0))
    balance, low = opening_balance, {"date": str(start), "solde": opening_balance}
    for m in moves:
        balance = m["solde_apres"] = round(balance + m["montant"], 2)
        if balance < low["solde"]:
            low = {"date": m["date"], "solde": balance}

    # --- ce qui peut changer la réponse ---
    if low["solde"] < 0:
        point("DECOUVERT_PREVU", "Le solde passe sous zéro.", date=low["date"], montant=low["solde"])
    if late:
        point("CLIENTS_EN_RETARD", "Factures clients échues et non réglées : non comptées, car rien ne dit quand elles seront payées.", montant=round(sum(c["montant"] for c in late), 2), nombre=len(late))
    owed: Dict[str, float] = defaultdict(float)
    for line, _entry in past:
        if line.account_num.startswith(("42", "43")):
            owed[line.account_num] += line.credit - line.debit
    undated = {num: round(v, 2) for num, v in sorted(owed.items()) if v >= 0.01}
    if undated:
        point("DETTES_SANS_ECHEANCE", "Salaires et cotisations dus, sans date de paiement connue : non comptés.", montant=round(sum(undated.values()), 2), comptes=undated)
    bank = None
    connections = db.query(BankConnection).filter(BankConnection.company_id == company_id, BankConnection.mode == "LIVE", BankConnection.last_sync_at.is_not(None)).all()
    if connections:
        # Deux connexions à la même banque ne comptent qu'une fois : la plus récente par IBAN
        latest = {c.iban: c for c in sorted(connections, key=lambda c: c.last_sync_at)}
        bank = {"montant": round(sum(c.bank_balance or 0.0 for c in latest.values()), 2), "au": str(min(c.last_sync_at for c in latest.values()).date())}
        gap = round(bank["montant"] - round(sum(v for num, v in accounts.items() if num.startswith("512")), 2), 2)
        if abs(gap) >= 0.01:
            point("ECART_BANQUE", "Le solde de la banque diffère du compte 512 : pointer avant de se fier à la prévision.", montant=gap)
    missing = [c for (c,) in db.query(BankTransaction.amount_cents).filter(
        BankTransaction.company_id == company_id, BankTransaction.reconciled.is_(False), BankTransaction.booking_date <= start)]
    if missing:
        point("MOUVEMENTS_BANCAIRES_NON_SAISIS", "Opérations de banque importées et pas encore comptabilisées : le solde de départ les ignore.", montant=sum(missing) / 100, nombre=len(missing))
    drafts = len({e.id for l, e in past if e.status != "VALIDE" and l.account_num.startswith(_CASH + ("401", "404", "411"))})
    if drafts:
        point("BROUILLARD", "Écritures non validées comprises dans les soldes.", nombre=drafts)

    return {
        "du": str(start), "au": str(end), "solde_depart": opening_balance,
        "comptes": [{"compte": num, "solde": round(v, 2)} for num, v in sorted(accounts.items()) if abs(v) >= 0.005],
        "solde_banque": bank, "solde_fin": balance, "point_bas": low,
        "total_encaissements": round(sum(m["montant"] for m in moves if m["montant"] > 0), 2),
        "total_decaissements": round(-sum(m["montant"] for m in moves if m["montant"] < 0), 2),
        "mouvements": moves, "clients_en_retard": sorted(late, key=lambda c: -c["montant"]),
        "points_a_regler": points, "non_compris": NOT_INCLUDED,
    }
