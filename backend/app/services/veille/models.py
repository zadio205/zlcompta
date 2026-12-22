"""Tables SQLite de la veille réglementaire."""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from ...database import Base


def utcnow() -> datetime:
    """Horodatage UTC naïf (stockage SQLite homogène)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class VeilleArticle(Base):
    """Une actualité officielle collectée (BOFiP, ANC, Service-public Pro, etc.)."""

    __tablename__ = "veille_articles"

    id = Column(Integer, primary_key=True, index=True)
    source_id = Column(String(40), index=True, nullable=False)
    source_name = Column(String(120), default="")
    domaines = Column(String(200), default="", index=True)  # ex: "fiscal,social"
    title = Column(String(500), nullable=False)
    url = Column(String(800), unique=True, nullable=False)
    published_at = Column(DateTime, nullable=True, index=True)
    summary = Column(Text, default="")
    content = Column(Text, default="")  # texte extrait de la page (tronqué)
    content_fetched = Column(Boolean, default=False)
    fetched_at = Column(DateTime, default=utcnow)


class VeilleSourceState(Base):
    """État de collecte d'une source (dernier passage, erreurs, activation)."""

    __tablename__ = "veille_source_states"

    source_id = Column(String(40), primary_key=True)
    enabled = Column(Boolean, default=True)
    last_run_at = Column(DateTime, nullable=True)
    last_status = Column(String(20), default="")  # OK / ERREUR / BLOQUEE
    last_error = Column(String(500), default="")
    last_new_items = Column(Integer, default=0)
