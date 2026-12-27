"""
Temps passés du cabinet : saisie par dossier et par mission, valorisation au taux horaire, rentabilité.

- Un collaborateur connecté ne voit et ne modifie que ses propres temps ; l'expert-comptable voit tout le cabinet.
  L'application de bureau n'a pas de comptes : tout y est accessible.
- Les honoraires sont les factures du « dossier du cabinet », rapprochées de chaque dossier client par le SIREN.
  Tant qu'il n'est pas choisi, le suivi prend les honoraires annuels de la fiche client, au prorata de la période.
- Rien n'est estimé : sans temps saisi, il n'y a ni valeur ni marge.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..auth.context import current_user
from ..models import CommercialDoc, Company, LocalUser, ThirdParty, TimeEntry, TimeSettings, TimeUserRate

DEFAULT_RATE = 130.0
MAX_MINUTES_PER_DAY = 24 * 60

CLIENT_MISSIONS = {
    "TENUE": "Tenue comptable",
    "REVISION": "Révision",
    "TVA": "Déclarations de TVA",
    "BILAN": "Bilan et liasse",
    "SOCIAL": "Paie et social",
    "JURIDIQUE": "Juridique",
    "CONSEIL": "Conseil",
    "ECHANGE": "Rendez-vous et échanges",
    "AUTRE": "Autre mission",
}
INTERNAL_MISSIONS = {
    "ADMINISTRATIF": "Administratif du cabinet",
    "FORMATION": "Formation et veille",
    "COMMERCIAL": "Développement commercial",
    "INTERNE_AUTRE": "Autre temps interne",
}
MISSIONS = {**CLIENT_MISSIONS, **INTERNAL_MISSIONS}


def is_manager() -> bool:
    """Voir les temps des autres, les taux et la rentabilité."""
    user = current_user()
    return user is None or user.is_admin


def require_manager() -> None:
    if not is_manager():
        raise HTTPException(status_code=403, detail="Suivi des temps du cabinet : réservé à l'expert-comptable.")


# --- Réglages et taux ---------------------------------------------------------------
def get_settings(db: Session) -> tuple[float, Optional[int]]:
    """Taux horaire par défaut et dossier du cabinet (None s'il n'est pas choisi ou n'existe plus)."""
    row = db.get(TimeSettings, 1)
    if row is None:
        return DEFAULT_RATE, None
    cabinet = db.get(Company, row.cabinet_dossier_id) if row.cabinet_dossier_id else None
    return float(row.default_rate), cabinet.id if cabinet else None


def rate_for(db: Session, user_id: int) -> float:
    own = db.get(TimeUserRate, user_id)
    return float(own.hourly_rate) if own else get_settings(db)[0]


def save_settings(db: Session, default_rate: float, cabinet_dossier_id: Optional[int], user_rates: dict, apply_from: Optional[date]) -> None:
    if cabinet_dossier_id is not None and db.get(Company, cabinet_dossier_id) is None:
        raise HTTPException(status_code=404, detail="Dossier du cabinet introuvable.")
    row = db.get(TimeSettings, 1)
    if row is None:
        row = TimeSettings(id=1)
        db.add(row)
    row.default_rate, row.cabinet_dossier_id = default_rate, cabinet_dossier_id
    known = {i for (i,) in db.query(LocalUser.id)}
    for user_id, rate in user_rates.items():
        if user_id not in known:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable.")
        own = db.get(TimeUserRate, user_id)
        if rate is None:
            if own:
                db.delete(own)
        elif own:
            own.hourly_rate = rate
        else:
            db.add(TimeUserRate(user_id=user_id, hourly_rate=rate))
    db.flush()
    if apply_from:
        own_rates = {r.user_id: r.hourly_rate for r in db.query(TimeUserRate)}
        archived = select(Company.id).where(Company.archived_at.is_not(None))
        # Un dossier archivé est figé, ses temps aussi
        entries = db.query(TimeEntry).filter(
            TimeEntry.work_date >= apply_from, or_(TimeEntry.company_id.is_(None), TimeEntry.company_id.not_in(archived))
        )
        for entry in entries:
            if entry.user_id is not None:
                entry.hourly_rate = own_rates.get(entry.user_id, default_rate)
    db.commit()


def team(db: Session) -> list[LocalUser]:
    """Personnes qui peuvent saisir du temps : le cabinet, pas les dirigeants clients."""
    query = db.query(LocalUser).filter(LocalUser.is_active.is_(True), LocalUser.role != "DIRIGEANT")
    if not is_manager():
        query = query.filter(LocalUser.id == current_user().id)
    return query.order_by(LocalUser.full_name).all()


# --- Saisie -------------------------------------------------------------------------
def _author(db: Session, user_id: Optional[int]) -> LocalUser:
    me = current_user()
    if me is not None and not me.is_admin:
        if user_id is not None and user_id != me.id:
            raise HTTPException(status_code=403, detail="Vous ne pouvez saisir que vos propres temps.")
        user_id = me.id
    elif user_id is None and me is not None:
        user_id = me.id
    if user_id is None:
        raise HTTPException(status_code=400, detail="Indiquez la personne qui a passé ce temps.")
    user = db.get(LocalUser, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable.")
    return user


def get_entry(db: Session, entry_id: int) -> TimeEntry:
    entry = db.get(TimeEntry, entry_id)
    if entry is None or (not is_manager() and entry.user_id != current_user().id):
        raise HTTPException(status_code=404, detail="Temps introuvable.")
    return entry


def save_entry(db: Session, data: dict, entry: Optional[TimeEntry] = None) -> TimeEntry:
    user = _author(db, data["user_id"] if data["user_id"] is not None or entry is None else entry.user_id)
    company_id, mission = data["company_id"], data["mission"]
    if company_id is not None and db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    if mission not in (INTERNAL_MISSIONS if company_id is None else CLIENT_MISSIONS):
        raise HTTPException(status_code=400, detail="Cette mission ne convient pas : choisissez une mission du dossier, ou un temps interne.")
    # Un jour d'avance : le serveur peut être dans un autre fuseau horaire que le cabinet
    if data["work_date"] > date.today() + timedelta(days=1):
        raise HTTPException(status_code=400, detail="Cette date est dans le futur : on saisit un temps déjà passé.")
    others = db.query(func.coalesce(func.sum(TimeEntry.minutes), 0)).filter(TimeEntry.user_id == user.id, TimeEntry.work_date == data["work_date"])
    if entry is not None:
        others = others.filter(TimeEntry.id != entry.id)
    if others.scalar() + data["minutes"] > MAX_MINUTES_PER_DAY:
        raise HTTPException(status_code=400, detail=f"Le total de {user.full_name} dépasserait 24 heures ce jour-là.")

    if entry is None:
        entry = TimeEntry()
        db.add(entry)
    if entry.user_id != user.id:
        entry.user_id, entry.user_name, entry.hourly_rate = user.id, user.full_name, rate_for(db, user.id)
    entry.company_id, entry.mission = company_id, mission
    entry.work_date, entry.minutes = data["work_date"], data["minutes"]
    entry.comment = data["comment"].strip()
    entry.billable = bool(data["billable"]) and company_id is not None
    db.commit()
    db.refresh(entry)
    return entry


def list_entries(db: Session, date_from: date, date_to: date, user_id: Optional[int] = None, company_id: Optional[int] = None) -> list[TimeEntry]:
    query = db.query(TimeEntry).filter(TimeEntry.work_date >= date_from, TimeEntry.work_date <= date_to)
    if not is_manager():
        user_id = current_user().id
    if user_id is not None:
        query = query.filter(TimeEntry.user_id == user_id)
    if company_id is not None:
        query = query.filter(TimeEntry.company_id == company_id)
    return query.order_by(TimeEntry.work_date, TimeEntry.id).all()


def value_of(entry: TimeEntry) -> float:
    return entry.minutes / 60.0 * float(entry.hourly_rate)


def serialize(entries: Iterable[TimeEntry], db: Session) -> list[dict]:
    names = dict(db.query(Company.id, Company.name).all())
    show_value = is_manager()
    return [
        {
            "id": e.id,
            "company_id": e.company_id,
            "company_name": names.get(e.company_id, "") if e.company_id else "Temps interne",
            "user_id": e.user_id,
            "user_name": e.user_name,
            "work_date": e.work_date.isoformat(),
            "minutes": e.minutes,
            "mission": e.mission,
            "mission_label": MISSIONS.get(e.mission, e.mission),
            "comment": e.comment,
            "billable": e.billable,
            "value": round(value_of(e), 2) if show_value else None,
        }
        for e in entries
    ]


# --- Rentabilité --------------------------------------------------------------------
def margin_pct(fees: float, minutes: int, value: float) -> Optional[float]:
    """Sans honoraires ou sans temps saisi, une marge n'aurait pas de sens (elle vaudrait 100 %)."""
    return round((fees - value) / fees * 100.0, 1) if fees > 0 and minutes > 0 else None


def party_siren(party: ThirdParty) -> str:
    return (party.siren or "").strip() or (party.siret or "").strip()[:9]


def _add(totals: dict, key, entry: TimeEntry) -> None:
    minutes, value = totals.get(key, (0, 0.0))
    totals[key] = (minutes + entry.minutes, value + value_of(entry))


@dataclass
class CabinetTime:
    available: bool = False
    reason: str = ""  # RESERVE | CABINET_A_CHOISIR | AUTRE_DOSSIER
    minutes: int = 0
    value: float = 0.0
    by_client: dict = field(default_factory=dict)
    by_user: dict = field(default_factory=dict)
    value_by_month: dict = field(default_factory=lambda: defaultdict(float))
    unmatched: list = field(default_factory=list)  # dossiers avec du temps mais sans fiche client au même SIREN


def cabinet_time(db: Session, company_id: int, clients: list[ThirdParty], date_from=None, date_to=None, user_id=None) -> CabinetTime:
    """
    Temps passés chez les clients du cabinet, pour le CRM. Disponible seulement dans le dossier du cabinet : ailleurs,
    les tiers sont les clients d'un client, et le temps du cabinet n'y a rien à faire.
    """
    if not is_manager():
        return CabinetTime(reason="RESERVE")
    cabinet_id = get_settings(db)[1]
    if cabinet_id != company_id:
        return CabinetTime(reason="AUTRE_DOSSIER" if cabinet_id else "CABINET_A_CHOISIR")
    result = CabinetTime(available=True)
    client_by_siren: dict = {}
    for party in clients:
        if party_siren(party):
            client_by_siren.setdefault(party_siren(party), party.id)
    dossiers = {c_id: (siren, name) for c_id, siren, name in db.query(Company.id, Company.siren, Company.name)}
    unmatched = set()
    for entry in list_entries(db, date_from or date.min, date_to or date.max, user_id=user_id):
        if entry.company_id in (None, cabinet_id):  # temps interne : ni client, ni honoraires
            continue
        siren, name = dossiers[entry.company_id]
        result.minutes += entry.minutes
        result.value += value_of(entry)
        result.value_by_month[entry.work_date.month] += value_of(entry)
        _add(result.by_user, entry.user_id, entry)
        if siren in client_by_siren:
            _add(result.by_client, client_by_siren[siren], entry)
        else:
            unmatched.add(name)
    result.unmatched = sorted(unmatched)
    return result


def _fees_by_siren(db: Session, cabinet_id: int, date_from: date, date_to: date) -> dict:
    fees: dict = defaultdict(float)
    rows = (
        db.query(CommercialDoc, ThirdParty)
        .join(ThirdParty, ThirdParty.id == CommercialDoc.third_party_id)
        .filter(
            CommercialDoc.company_id == cabinet_id,
            CommercialDoc.doc_type.in_(("FACTURE", "AVOIR")),
            CommercialDoc.issue_date >= date_from,
            CommercialDoc.issue_date <= date_to,
        )
    )
    for doc, party in rows:
        if party_siren(party):
            fees[party_siren(party)] += float(doc.amount_ht or 0) * (1 if doc.doc_type == "FACTURE" else -1)
    return fees


def _years_covered(date_from: date, date_to: date) -> float:
    """Durée en années civiles : une année entière compte pour 1, bissextile ou non."""
    total = 0.0
    for year in range(date_from.year, date_to.year + 1):
        first, last = date(year, 1, 1), date(year, 12, 31)
        total += ((min(date_to, last) - max(date_from, first)).days + 1) / ((last - first).days + 1)
    return total


def build_report(db: Session, date_from: date, date_to: date) -> dict:
    """Suivi du cabinet sur une période : par dossier (avec les honoraires facturés), par personne et par mission."""
    cabinet_id = get_settings(db)[1]
    entries = list_entries(db, date_from, date_to)
    invoiced = _fees_by_siren(db, cabinet_id, date_from, date_to) if cabinet_id else {}
    years = _years_covered(date_from, date_to)

    def fees_of(company: Company) -> float:
        if cabinet_id:
            return round(invoiced.get(company.siren, 0.0), 2)
        # La mission d'un dossier archivé est terminée
        return 0.0 if company.archived_at else round(float(company.mission_fee_annual or 0) * years, 2)

    def blank() -> dict:
        return {"minutes": 0, "client_minutes": 0, "billable_minutes": 0, "value": 0.0}

    dossiers, people, missions = defaultdict(blank), defaultdict(blank), defaultdict(blank)
    total, names = blank(), {}
    for entry in entries:
        internal = entry.company_id in (None, cabinet_id)
        person = entry.user_id if entry.user_id is not None else entry.user_name
        names[person] = entry.user_name
        for line in (total, dossiers[None if internal else entry.company_id], people[person], missions[entry.mission]):
            line["minutes"] += entry.minutes
            line["client_minutes"] += 0 if internal else entry.minutes
            line["billable_minutes"] += entry.minutes if entry.billable and not internal else 0
            line["value"] += value_of(entry)

    internal_line = dossiers.pop(None, blank())
    rows = []
    for company in db.query(Company).order_by(Company.name):
        fee = fees_of(company)
        if company.id == cabinet_id or (company.id not in dossiers and not fee):
            continue
        line = dossiers[company.id]
        rows.append({
            "company_id": company.id,
            "company_name": company.name,
            **line,
            "value": round(line["value"], 2),
            "fees": fee,
            "margin_pct": margin_pct(fee, line["minutes"], line["value"]),
        })
    rows.sort(key=lambda r: -r["minutes"])
    full_names = dict(db.query(LocalUser.id, LocalUser.full_name).all())

    def table(lines: dict, label) -> list:
        found = [{"key": k, "label": label(k), **v, "value": round(v["value"], 2)} for k, v in lines.items()]
        return sorted(found, key=lambda r: -r["minutes"])

    return {
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "cabinet_dossier_id": cabinet_id,
        "total": {**total, "value": round(total["value"], 2), "fees": round(sum(r["fees"] for r in rows), 2)},
        "internal": {**internal_line, "value": round(internal_line["value"], 2)},
        "by_dossier": rows,
        "by_user": table(people, lambda k: full_names.get(k) or names[k]),
        "by_mission": table(missions, lambda k: MISSIONS.get(k, k)),
    }
