"""Liaison avec ACD : connexion du cabinet, dossier relié, envoi et réception d'écritures."""
from typing import List, Literal

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy.orm import Session

from ..auth.context import current_user, require_expert_comptable
from ..database import get_db
from ..models import AcdConnection
from ..schemas import ApiModel
from ..services.acd import client, exchange

router = APIRouter(prefix="/api/acd", tags=["Liaison ACD"])
dossier_router = APIRouter(prefix="/api/companies/{company_id}/acd", tags=["Liaison ACD"])


class ConnectionIn(ApiModel):
    api_url: str = Field(max_length=300)
    auth_mode: Literal["LOGIN", "API_KEY"] = "LOGIN"
    login: str = Field(default="", max_length=150)
    secret: str = Field(max_length=500)


class LinkIn(ApiModel):
    code: str = Field(max_length=60)
    confirmed: bool = False


class MappingIn(ApiModel):
    kind: Literal["JOURNAL", "GENERAL", "FOURNISSEUR", "CLIENT"]
    zl_code: str = Field(max_length=30)
    acd_code: str = Field(default="", max_length=30)


class PartyIn(ApiModel):
    kind: Literal["FOURNISSEUR", "CLIENT"]
    zl_code: str = Field(max_length=30)
    code: str = Field(max_length=30)
    label: str = Field(max_length=200)


class YearIn(ApiModel):
    fiscal_year_id: int


class SendIn(YearIn):
    entry_ids: List[int]
    with_documents: bool = True


class ReceiveIn(YearIn):
    keys: List[str]


def _shown(saved: AcdConnection | None) -> dict:
    """Le mot de passe et la clé ne ressortent jamais ; l'adresse et l'identifiant, seulement pour l'expert-comptable."""
    if saved is None:
        return {"connected": False}
    me = current_user()
    if me is not None and not me.is_admin:
        return {"connected": True, "readable": bool(saved.secret)}
    return {"connected": True, "api_url": saved.api_url, "auth_mode": saved.auth_mode, "login": saved.login, "readable": bool(saved.secret)}


@router.get("/connection")
def read_connection(db: Session = Depends(get_db)):
    return _shown(client.saved_connection(db))


@router.put("/connection")
def save_connection(payload: ConnectionIn, db: Session = Depends(get_db)):
    """Enregistrée seulement si ACD l'accepte."""
    require_expert_comptable("Connexion à ACD")
    settings = (client.normalize_url(payload.api_url), payload.auth_mode, payload.login.strip() if payload.auth_mode == "LOGIN" else "", payload.secret)
    trial = client.open_client(*settings)
    try:
        trial.connect()
    finally:
        trial.close()
    saved = client.saved_connection(db) or AcdConnection()
    saved.api_url, saved.auth_mode, saved.login, saved.secret = settings
    db.add(saved)
    db.commit()
    client.reset()
    return _shown(saved)


@router.delete("/connection")
def delete_connection(db: Session = Depends(get_db)):
    require_expert_comptable("Connexion à ACD")
    db.query(AcdConnection).delete()
    db.commit()
    client.reset()
    return _shown(None)


@router.get("/dossiers")
def acd_dossiers(db: Session = Depends(get_db)):
    require_expert_comptable("Liste des dossiers ACD")
    return exchange.list_dossiers(db)


@dossier_router.get("")
def read_state(company_id: int, db: Session = Depends(get_db)):
    return exchange.state(db, company_id)


@dossier_router.put("/link")
def link(company_id: int, payload: LinkIn, db: Session = Depends(get_db)):
    require_expert_comptable("Choix du dossier ACD")
    return exchange.link_dossier(db, company_id, payload.code, payload.confirmed)


@dossier_router.delete("/link")
def unlink(company_id: int, db: Session = Depends(get_db)):
    require_expert_comptable("Choix du dossier ACD")
    return exchange.unlink_dossier(db, company_id)


@dossier_router.put("/mappings")
def mappings(company_id: int, payload: List[MappingIn], db: Session = Depends(get_db)):
    return exchange.save_mappings(db, company_id, [m.model_dump() for m in payload])


@dossier_router.post("/parties")
def create_party(company_id: int, payload: PartyIn, db: Session = Depends(get_db)):
    return exchange.create_party(db, company_id, **payload.model_dump())


@dossier_router.post("/compare")
def compare(company_id: int, payload: YearIn, db: Session = Depends(get_db)):
    return exchange.compare(db, company_id, payload.fiscal_year_id)


@dossier_router.post("/send")
def send(company_id: int, payload: SendIn, db: Session = Depends(get_db)):
    return exchange.send(db, company_id, payload.fiscal_year_id, payload.entry_ids, payload.with_documents)


@dossier_router.post("/receive")
def receive(company_id: int, payload: ReceiveIn, db: Session = Depends(get_db)):
    return exchange.receive(db, company_id, payload.fiscal_year_id, payload.keys)
