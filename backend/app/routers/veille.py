"""Router FastAPI de la veille réglementaire (fiscal, social, juridique, comptable, gestion, analytique)."""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..services.veille import DOMAINES, SOURCES
from ..services.veille.fetcher import refresh_veille, set_source_enabled, source_enabled
from ..services.veille.models import VeilleArticle, VeilleSourceState
from ..services.veille.scheduler import auto_enabled, interval_hours
from ..services.veille.search import latest_articles, search_articles
from ..services.veille.web import read_web_page, web_search

router = APIRouter(prefix="/api/veille", tags=["Veille réglementaire"])


class RefreshReq(BaseModel):
    sources: Optional[List[str]] = None


class SourceToggleReq(BaseModel):
    enabled: bool


@router.get("/sources")
def list_sources(db: Session = Depends(get_db)):
    states = {s.source_id: s for s in db.query(VeilleSourceState).all()}
    out = []
    for src in SOURCES:
        st = states.get(src["id"])
        out.append({
            "id": src["id"],
            "name": src["name"],
            "url": src["url"],
            "domaines": src["domaines"],
            "enabled": source_enabled(db, src),
            "last_run_at": st.last_run_at.isoformat(timespec="seconds") if st and st.last_run_at else None,
            "last_status": st.last_status if st else "",
            "last_error": st.last_error if st else "",
            "last_new_items": st.last_new_items if st else 0,
            "articles": db.query(VeilleArticle).filter(VeilleArticle.source_id == src["id"]).count(),
        })
    db.commit()
    return {"domaines": DOMAINES, "sources": out}


@router.patch("/sources/{source_id}")
def toggle_source(source_id: str, req: SourceToggleReq, db: Session = Depends(get_db)):
    if not set_source_enabled(db, source_id, req.enabled):
        raise HTTPException(status_code=404, detail="Source inconnue")
    return {"id": source_id, "enabled": req.enabled}


@router.get("/status")
def status(db: Session = Depends(get_db)):
    from sqlalchemy import func

    return {
        "articles": db.query(VeilleArticle).count(),
        "derniere_collecte": (lambda d: d.isoformat(timespec="seconds") if d else None)(
            db.query(func.max(VeilleSourceState.last_run_at)).scalar()
        ),
        "collecte_automatique": auto_enabled(),
        "intervalle_heures": interval_hours(),
    }


@router.post("/refresh")
def refresh(req: RefreshReq = RefreshReq(), db: Session = Depends(get_db)):
    return refresh_veille(db, req.sources or None)


@router.get("/articles")
def articles(q: str = "", domaine: Optional[str] = None, depuis_jours: Optional[int] = None, limite: int = 20, db: Session = Depends(get_db)):
    if not q.strip():
        return latest_articles(db, domaine=domaine, jours=depuis_jours or 3650, limite=limite)
    return search_articles(db, q, domaine=domaine, depuis_jours=depuis_jours, limite=limite)


@router.get("/web")
def web(q: str, domaine: Optional[str] = None, limite: int = 6):
    return web_search(q, domaine=domaine, limite=limite)


@router.get("/page")
def page(url: str):
    return read_web_page(url)
