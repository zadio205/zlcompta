"""Version entreprise : liaison avec le cabinet d'expertise comptable et envoi automatique des factures."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Company
from ..schemas import ApiModel
from ..services import cabinet_sending as sending
from ..services.usage import ENTREPRISE, get_usage


def _own_company(company_id: int, db: Session = Depends(get_db)) -> None:
    """Un cabinet, ou un serveur, n'envoie pas les factures de ses dossiers à un confrère."""
    if get_usage(db) != ENTREPRISE:
        raise HTTPException(status_code=403, detail="L'envoi au comptable est réservé à la version entreprise.")
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")


router = APIRouter(prefix="/api/companies/{company_id}/entreprise/comptable", tags=["Envoi au comptable"], dependencies=[Depends(_own_company)])


class CodeIn(ApiModel):
    code: str = Field(max_length=2000)


class ConnectIn(CodeIn):
    activation_code: str = Field(max_length=20)


class SettingsIn(ApiModel):
    dossier_id: Optional[int] = None  # chez le cabinet
    since: date
    purchases: bool
    sales: bool
    active: bool


@router.get("")
def read_state(company_id: int, db: Session = Depends(get_db)):
    return sending.state(db, company_id)


@router.post("/code")
def check_code(company_id: int, payload: CodeIn):
    return sending.check_code(payload.code)


@router.post("/connexion")
def connect(company_id: int, payload: ConnectIn, db: Session = Depends(get_db)):
    return sending.connect(db, company_id, payload.code, payload.activation_code)


@router.put("")
def configure(company_id: int, payload: SettingsIn, db: Session = Depends(get_db)):
    return sending.configure(db, company_id, **payload.model_dump())


@router.delete("")
def disconnect(company_id: int, db: Session = Depends(get_db)):
    return sending.disconnect(db, company_id)


@router.post("/envoi")
def send_now(company_id: int, db: Session = Depends(get_db)):
    return sending.send_now(db, company_id)


@router.post("/documents/{sending_id}/renvoi")
def send_again(company_id: int, sending_id: int, db: Session = Depends(get_db)):
    return sending.send_again(db, company_id, sending_id)
