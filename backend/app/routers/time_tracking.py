"""Temps passés du cabinet : saisie, suivi et réglages."""
from datetime import date, timedelta
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import TimeUserRate
from ..schemas import ApiModel
from ..services import time_tracking as svc

router = APIRouter(prefix="/api/time", tags=["Temps passés"])


class TimeEntryIn(ApiModel):
    company_id: Optional[int] = None  # vide : temps interne au cabinet
    user_id: Optional[int] = None
    work_date: date
    minutes: int = Field(ge=1, le=svc.MAX_MINUTES_PER_DAY)
    mission: str
    comment: str = Field(default="", max_length=500)
    billable: bool = True


class TimeSettingsIn(ApiModel):
    default_rate: float = Field(ge=0, le=10000)
    cabinet_dossier_id: Optional[int] = None
    user_rates: Dict[int, Optional[float]] = {}  # vide : taux par défaut
    apply_from: Optional[date] = None  # revalorise les temps déjà saisis depuis cette date


def _period(date_from: Optional[date], date_to: Optional[date]) -> tuple[date, date]:
    """Sans période demandée : la semaine en cours."""
    start = date_from or (date_to or date.today()) - timedelta(days=(date_to or date.today()).weekday())
    end = date_to or start + timedelta(days=6)
    if end < start:
        raise HTTPException(status_code=400, detail="La fin de la période est avant son début.")
    return start, end


@router.get("/options")
def time_options(db: Session = Depends(get_db)):
    return {
        "can_manage": svc.is_manager(),
        "users": [{"id": u.id, "full_name": u.full_name} for u in svc.team(db)],
        "client_missions": [{"code": c, "label": label} for c, label in svc.CLIENT_MISSIONS.items()],
        "internal_missions": [{"code": c, "label": label} for c, label in svc.INTERNAL_MISSIONS.items()],
    }


@router.get("/entries")
def time_entries(
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    user_id: Optional[int] = Query(default=None),
    company_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    start, end = _period(date_from, date_to)
    return svc.serialize(svc.list_entries(db, start, end, user_id, company_id), db)


@router.post("/entries")
def create_time_entry(payload: TimeEntryIn, db: Session = Depends(get_db)):
    return svc.serialize([svc.save_entry(db, payload.model_dump())], db)[0]


@router.put("/entries/{entry_id}")
def update_time_entry(entry_id: int, payload: TimeEntryIn, db: Session = Depends(get_db)):
    return svc.serialize([svc.save_entry(db, payload.model_dump(), svc.get_entry(db, entry_id))], db)[0]


@router.delete("/entries/{entry_id}")
def delete_time_entry(entry_id: int, db: Session = Depends(get_db)):
    db.delete(svc.get_entry(db, entry_id))
    db.commit()
    return {"status": "deleted"}


@router.get("/report")
def time_report(
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
):
    svc.require_manager()
    return svc.build_report(db, *_period(date_from, date_to))


@router.get("/settings")
def time_settings(db: Session = Depends(get_db)):
    svc.require_manager()
    default_rate, cabinet_id = svc.get_settings(db)
    own = {r.user_id: r.hourly_rate for r in db.query(TimeUserRate)}
    return {
        "default_rate": default_rate,
        "cabinet_dossier_id": cabinet_id,
        "users": [{"id": u.id, "full_name": u.full_name, "hourly_rate": own.get(u.id)} for u in svc.team(db)],
    }


@router.put("/settings")
def update_time_settings(payload: TimeSettingsIn, db: Session = Depends(get_db)):
    svc.require_manager()
    if any(rate is not None and not 0 <= rate <= 10000 for rate in payload.user_rates.values()):
        raise HTTPException(status_code=400, detail="Un taux horaire va de 0 à 10 000 €.")
    svc.save_settings(db, payload.default_rate, payload.cabinet_dossier_id, payload.user_rates, payload.apply_from)
    return time_settings(db)
