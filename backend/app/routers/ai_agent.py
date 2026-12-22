"""Router FastAPI pour l'Agent IA Multi-Modules (Cloud & Local) et le statut OCR gratuit."""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import ApiModel
from ..services.ai_agent import (
    AI_PROVIDERS_CATALOG,
    AGENT_TOOL_SPECS,
    discover_provider_models,
    get_or_create_ai_config,
    run_ai_agent_turn,
    save_ai_config,
    serialize_ai_config,
)
from ..services.documents_ia import nom_affiche, retrouver_document, type_mime
from ..services.ocr_engine import get_ocr_engine_status

router = APIRouter(prefix="/api/ai", tags=["Agent IA Multi-Modules & OCR Gratuit"])


class AiConfigUpdateReq(ApiModel):
    provider_type: str
    base_url: str = ""
    api_key: Optional[str] = None
    clear_api_key: bool = False
    model_name: str = ""
    temperature: float = 0.2
    use_ai_for_ocr: bool = False
    accept_external: bool = False  # accord pour envoyer des données du dossier à un service en ligne


class AiDiscoverModelsReq(ApiModel):
    provider_type: str
    base_url: str = ""
    api_key: str = ""


class AiChatMessage(ApiModel):
    role: str
    content: str


class AiChatReq(ApiModel):
    company_id: Optional[int] = None
    fiscal_year_id: Optional[int] = None
    message: str
    history: List[AiChatMessage] = []
    active_page: str = "dashboard"
    model_override: Optional[str] = None


@router.get("/providers")
def api_list_ai_providers():
    return {
        "providers": AI_PROVIDERS_CATALOG,
        "tools_count": len(AGENT_TOOL_SPECS),
        "tools": [{"name": t["name"], "description": t["description"]} for t in AGENT_TOOL_SPECS],
    }


@router.get("/config")
def api_get_ai_config(db: Session = Depends(get_db)):
    cfg = get_or_create_ai_config(db)
    return serialize_ai_config(cfg)


@router.put("/config")
def api_save_ai_config(payload: AiConfigUpdateReq, db: Session = Depends(get_db)):
    return save_ai_config(
        db=db,
        provider_type=payload.provider_type,
        base_url=payload.base_url,
        api_key=payload.api_key,
        clear_api_key=payload.clear_api_key,
        model_name=payload.model_name,
        temperature=payload.temperature,
        use_ai_for_ocr=payload.use_ai_for_ocr,
        accept_external=payload.accept_external,
    )


@router.post("/models/discover")
def api_discover_models(payload: AiDiscoverModelsReq, db: Session = Depends(get_db)):
    return discover_provider_models(
        provider_type=payload.provider_type,
        base_url=payload.base_url,
        api_key=payload.api_key,
        db=db,
    )


@router.post("/chat")
def api_ai_chat(payload: AiChatReq, db: Session = Depends(get_db)):
    return run_ai_agent_turn(
        db=db,
        company_id=payload.company_id,
        fiscal_year_id=payload.fiscal_year_id,
        user_message=payload.message,
        history=[m.model_dump() for m in payload.history],
        active_page=payload.active_page,
        model_override=payload.model_override,
    )


@router.get("/documents/{jeton}")
def api_ai_document(jeton: str):
    """Télécharge un document généré par l'assistant (conservé 7 jours)."""
    chemin = retrouver_document(jeton)
    if not chemin:
        raise HTTPException(status_code=404, detail="Document introuvable ou expiré : demandez à l'assistant de le générer à nouveau.")
    return FileResponse(chemin, media_type=type_mime(chemin), filename=nom_affiche(chemin))


class AiWorkflowApplyReq(BaseModel):
    selected_actions: Optional[List[str]] = None


@router.get("/workflows/proposals")
def api_list_workflow_proposals(
    company_id: int,
    fiscal_year_id: Optional[int] = None,
    limit: int = 20,
    db: Session = Depends(get_db),
):
    from ..services.ai_workflows import list_workflow_proposals

    return list_workflow_proposals(db, company_id=company_id, fiscal_year_id=fiscal_year_id, limit=limit)


@router.post("/workflows/proposals/{proposal_id}/apply")
def api_apply_workflow_proposal(
    proposal_id: int,
    payload: Optional[AiWorkflowApplyReq] = None,
    db: Session = Depends(get_db),
):
    from ..services.ai_workflows import apply_workflow_proposal

    selected = payload.selected_actions if payload else None
    return apply_workflow_proposal(db, proposal_id=proposal_id, selected_actions=selected)


@router.post("/workflows/proposals/{proposal_id}/reject")
def api_reject_workflow_proposal(
    proposal_id: int,
    db: Session = Depends(get_db),
):
    from ..services.ai_workflows import reject_workflow_proposal

    return reject_workflow_proposal(db, proposal_id=proposal_id)


@router.get("/ocr-status")
def api_ocr_status(db: Session = Depends(get_db)):
    cfg = get_or_create_ai_config(db)
    status = get_ocr_engine_status()
    status["use_ai_for_ocr"] = bool(cfg.use_ai_for_ocr)
    status["ai_provider"] = cfg.provider_type
    status["ai_model"] = cfg.model_name
    return status
