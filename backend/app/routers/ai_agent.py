"""Router FastAPI pour l'Agent IA Multi-Modules (Cloud & Local) et le statut OCR gratuit."""
from typing import List, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..services.ai_agent import (
    AI_PROVIDERS_CATALOG,
    AGENT_TOOL_SPECS,
    discover_provider_models,
    get_or_create_ai_config,
    run_ai_agent_turn,
    save_ai_config,
    serialize_ai_config,
)
from ..services.ocr_engine import get_ocr_engine_status

router = APIRouter(prefix="/api/ai", tags=["Agent IA Multi-Modules & OCR Gratuit"])


class AiConfigUpdateReq(BaseModel):
    provider_type: str
    base_url: str = ""
    api_key: Optional[str] = None
    clear_api_key: bool = False
    model_name: str = ""
    temperature: float = 0.2
    use_ai_for_ocr: bool = False


class AiDiscoverModelsReq(BaseModel):
    provider_type: str
    base_url: str = ""
    api_key: str = ""


class AiChatMessage(BaseModel):
    role: str
    content: str


class AiChatReq(BaseModel):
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


@router.get("/ocr-status")
def api_ocr_status(db: Session = Depends(get_db)):
    cfg = get_or_create_ai_config(db)
    status = get_ocr_engine_status()
    status["use_ai_for_ocr"] = bool(cfg.use_ai_for_ocr)
    status["ai_provider"] = cfg.provider_type
    status["ai_model"] = cfg.model_name
    return status
