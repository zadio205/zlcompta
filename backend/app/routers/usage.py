"""Version de l'installation : cabinet ou entreprise seule."""
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import ApiModel
from ..services.usage import get_usage, set_usage

router = APIRouter(prefix="/api/usage", tags=["Version de l'installation"])


class UsageIn(ApiModel):
    usage: Literal["CABINET", "ENTREPRISE"]


@router.get("")
def read_usage(db: Session = Depends(get_db)):
    return {"usage": get_usage(db)}


@router.put("")
def choose_usage(payload: UsageIn, db: Session = Depends(get_db)):
    return {"usage": set_usage(db, payload.usage)}
