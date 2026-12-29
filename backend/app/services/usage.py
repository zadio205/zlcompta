"""
À qui sert cette installation : un cabinet, qui tient plusieurs dossiers, ou une entreprise seule, qui gère ses ventes.

Le choix vaut pour toute l'installation. Il ne change aucune donnée : seuls le menu et les écrans proposés en dépendent.
"""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..auth.context import is_server_mode
from ..models import Company, InstallationSettings

CABINET = "CABINET"
ENTREPRISE = "ENTREPRISE"


def get_usage(db: Session) -> str:
    if is_server_mode():
        return CABINET
    row = db.query(InstallationSettings).first()
    return row.usage if row else CABINET


def _active_dossiers(db: Session) -> int:
    return db.query(Company.id).filter(Company.archived_at.is_(None)).count()


def set_usage(db: Session, usage: str) -> str:
    if usage == ENTREPRISE:
        if is_server_mode():
            raise HTTPException(status_code=403, detail="La version entreprise s'installe sur un poste, pas sur le serveur d'un cabinet.")
        if _active_dossiers(db) > 1:
            raise HTTPException(status_code=409, detail="La version entreprise tient un seul dossier : archivez les autres avant de la choisir.")
    row = db.query(InstallationSettings).first()
    if row is None:
        db.add(InstallationSettings(id=1, usage=usage))
    else:
        row.usage = usage
    db.commit()
    return usage


def refuse_second_company(db: Session) -> None:
    """À appeler avant de créer, de reprendre ou de désarchiver un dossier."""
    if get_usage(db) == ENTREPRISE and _active_dossiers(db) >= 1:
        raise HTTPException(status_code=409, detail="La version entreprise tient une seule entreprise. Pour en suivre plusieurs, passez à la version cabinet.")


def refuse_demo_dossiers(db: Session) -> None:
    if get_usage(db) == ENTREPRISE:
        raise HTTPException(status_code=409, detail="Les dossiers de démonstration sont ceux d'un cabinet : la version entreprise ne les propose pas.")
