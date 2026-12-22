"""Droits par dossier du mode serveur : un collaborateur ne voit que les dossiers qui lui sont attribués.

Le filtre est posé sur les requêtes elles-mêmes, pas route par route : une route qui reçoit l'identifiant
d'un exercice, d'une pièce ou d'une transmission d'un autre dossier ne trouve rien, et une nouvelle table
rattachée à un dossier est filtrée d'office. Sans utilisateur restreint (application de bureau,
expert-comptable, tâches internes), rien ne change.

Limite : une requête SQL écrite à la main (`text(...)`) n'est pas filtrée.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import event, inspect, or_, select
from sqlalchemy.orm import Session, with_loader_criteria

from ..models import Base, Company, CrmOpportunity, CrmOpportunityHistory, DossierAccess, DossierDeletion, EntryLine, JournalEntry
from .context import current_user

_UNFILTERED = "zlc_tous_les_dossiers"
_REFUSED = "Ce dossier ne vous est pas attribué. Demandez l'accès à l'expert-comptable."
# Droits et comptes : lus par le serveur, jamais par dossier
_EXCLUDED = {DossierAccess, DossierDeletion}


def allowed_dossiers() -> Optional[set[int]]:
    """Dossiers autorisés pour la requête en cours, ou None s'il n'y a pas de restriction."""
    user = current_user()
    return user.dossiers if user is not None else None


def refuse_foreign_dossier(company_id: int) -> None:
    allowed = allowed_dossiers()
    if allowed is not None and company_id not in allowed:
        raise HTTPException(status_code=403, detail=_REFUSED)


def refuse_hidden_siren(db: Session, siren: str) -> None:
    """Le SIREN est unique dans la base : prévient quand il est pris par un dossier que l'utilisateur ne voit pas."""
    if allowed_dossiers() is None:
        return
    row = db.execute(select(Company.id).where(Company.siren == siren), execution_options={_UNFILTERED: True}).first()
    if row is not None:
        refuse_foreign_dossier(row[0])


def _only(entity, clause):
    # Recalculé à chaque requête : le reporter sur les chargements suivants ignorerait un dossier tout juste créé
    return with_loader_criteria(entity, clause, propagate_to_loaders=False)


@lru_cache(maxsize=64)
def _criteria(allowed: frozenset[int]) -> tuple:
    """Construire ces filtres coûte plus que la requête : ils sont gardés pour chaque liste de dossiers."""
    ids = sorted(allowed)
    options = [
        _only(Company, Company.id.in_(ids)),
        _only(
            EntryLine,
            EntryLine.entry_id.in_(select(JournalEntry.__table__.c.id).where(JournalEntry.__table__.c.company_id.in_(ids))),
        ),
        _only(
            CrmOpportunityHistory,
            CrmOpportunityHistory.opportunity_id.in_(
                select(CrmOpportunity.__table__.c.id).where(CrmOpportunity.__table__.c.company_id.in_(ids))
            ),
        ),
    ]
    for mapper in Base.registry.mappers:
        column = mapper.columns.get("company_id")
        if column is None or mapper.class_ in _EXCLUDED:
            continue
        attribute = mapper.class_.company_id
        clause = attribute.in_(ids)
        if column.nullable:  # réglage commun à tout le cabinet
            clause = or_(clause, attribute.is_(None))
        options.append(_only(mapper.class_, clause))
    return tuple(options)


@event.listens_for(Session, "do_orm_execute")
def _filter_statement(state) -> None:
    allowed = allowed_dossiers()
    if allowed is None or state.is_column_load or state.execution_options.get(_UNFILTERED):
        return
    if state.is_select or state.is_update or state.is_delete:
        state.statement = state.statement.options(*_criteria(frozenset(allowed)))


@event.listens_for(Session, "after_flush")
def _check_written_objects(session, _context) -> None:
    allowed = allowed_dossiers()
    if allowed is None:
        return
    for obj in session.new:
        if isinstance(obj, Company):
            # Celui qui crée un dossier y a accès
            session.connection().execute(
                DossierAccess.__table__.insert().values(user_id=current_user().id, company_id=obj.id)
            )
            allowed.add(obj.id)
    for obj in (*session.new, *session.dirty):
        if "company_id" in inspect(obj).mapper.columns and obj.company_id is not None:
            refuse_foreign_dossier(obj.company_id)
