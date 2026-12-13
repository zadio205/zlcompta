"""
Agent IA Universel Multi-Modules ZLCompta (Cloud & Local) :
- Connexion aux fournisseurs Locaux (Ollama, LM Studio, vLLM/llama.cpp OpenAI-compatible)
  et Cloud (Google Gemini, OpenAI, Anthropic Claude, Mistral AI, Groq, OpenRouter, DeepSeek, Custom).
- Découverte en direct des modèles disponibles sur le fournisseur connecté (menu déroulant).
- 19 outils métier réels interagissant sur TOUS les modules ZLCompta (Portefeuille, Fiche Client,
  INSEE, Bilan/CR/SIG, Balance, Grand Livre, Saisie d'écritures, Révision & OD, Anomalies, TVA,
  Lettrage auto, Banque & Règles, Tiers & Factures, Immobilisations & Emprunts, GED/OCR,
  Liasse/Plaquette/IS/EDI, FEC/Benford/PAF/Carbone, CRM Cabinet, Navigation UI).
- Mode assistant intégré autonome (sans API externe) si aucun LLM n'est encore connecté.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from ..models import (
    AiProviderConfig,
    BankConnection,
    BankRule,
    BankTransaction,
    CommercialDoc,
    Company,
    FiscalYear,
    FixedAsset,
    GedDocument,
    Loan,
    ThirdParty,
)
from ..schemas import JournalEntryCreate
from .accounting import (
    compute_financial_statements,
    compute_general_ledger,
    compute_trial_balance,
    create_journal_entry,
)
from .crm_billing import lookup_siren_insee
from .edi.crypto import decrypt_secret, encrypt_secret
from .imports_mass import auto_lettrage_mass
from .revision import post_revision_od_for_account
from .revision_pro import (
    compute_company_anomalies,
    compute_periodic_tva_cadrage,
)
from .tax_forms import compute_all_tax_forms

AI_PROVIDERS_CATALOG: List[dict] = [
    # --- LOCAUX (100 % gratuits, souverains & confidentiels) ---
    {
        "id": "ollama",
        "name": "Ollama (Local)",
        "category": "LOCAL",
        "default_base_url": "http://127.0.0.1:11434",
        "requires_api_key": False,
        "description": "Exécutez Llama 3.2, Qwen 2.5, Mistral ou Gemma 100 % en local sans frais.",
        "fallback_models": ["llama3.2", "qwen2.5:14b", "mistral-nemo", "gemma3:12b", "deepseek-r1:8b"],
    },
    {
        "id": "lmstudio",
        "name": "LM Studio (Local)",
        "category": "LOCAL",
        "default_base_url": "http://127.0.0.1:1234/v1",
        "requires_api_key": False,
        "description": "Serveur local LM Studio compatible API OpenAI.",
        "fallback_models": ["local-model", "qwen2.5-7b-instruct", "mistral-7b-instruct"],
    },
    {
        "id": "local_openai",
        "name": "Serveur Local (vLLM / llama.cpp / LocalAI)",
        "category": "LOCAL",
        "default_base_url": "http://127.0.0.1:8080/v1",
        "requires_api_key": False,
        "description": "Tout serveur local compatible /v1/models et /v1/chat/completions.",
        "fallback_models": ["default"],
    },
    # --- CLOUD ---
    {
        "id": "gemini",
        "name": "Google Gemini",
        "category": "CLOUD",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
        "requires_api_key": True,
        "description": "Gemini 2.5 Pro / Flash — rapide, multimodal et palier gratuit disponible.",
        "fallback_models": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
    },
    {
        "id": "openai",
        "name": "OpenAI (GPT)",
        "category": "CLOUD",
        "default_base_url": "https://api.openai.com/v1",
        "requires_api_key": True,
        "description": "GPT-4o, GPT-4.1, o3-mini — tool-calling haute fiabilité.",
        "fallback_models": ["gpt-4.1", "gpt-4o", "gpt-4o-mini", "o3-mini"],
    },
    {
        "id": "anthropic",
        "name": "Anthropic Claude",
        "category": "CLOUD",
        "default_base_url": "https://api.anthropic.com/v1",
        "requires_api_key": True,
        "description": "Claude Sonnet / Opus / Haiku — analyse comptable et fiscale approfondie.",
        "fallback_models": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-20250219", "claude-3-5-haiku-20241022"],
    },
    {
        "id": "mistral",
        "name": "Mistral AI (France 🇫🇷)",
        "category": "CLOUD",
        "default_base_url": "https://api.mistral.ai/v1",
        "requires_api_key": True,
        "description": "Modèles souverains français (Mistral Large, Small, Ministral).",
        "fallback_models": ["mistral-large-latest", "mistral-medium-latest", "mistral-small-latest", "ministral-8b-latest"],
    },
    {
        "id": "groq",
        "name": "Groq (Ultra-rapide)",
        "category": "CLOUD",
        "default_base_url": "https://api.groq.com/openai/v1",
        "requires_api_key": True,
        "description": "Inférence ultra-rapide Llama 3.3 / Qwen / DeepSeek avec quota gratuit.",
        "fallback_models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen-qwq-32b"],
    },
    {
        "id": "openrouter",
        "name": "OpenRouter (Multi-modèles)",
        "category": "CLOUD",
        "default_base_url": "https://openrouter.ai/api/v1",
        "requires_api_key": True,
        "description": "Accès unifié à plus de 200 modèles Cloud et gratuits (:free).",
        "fallback_models": [
            "google/gemini-2.5-flash",
            "anthropic/claude-sonnet-4",
            "openai/gpt-4o-mini",
            "mistralai/mistral-small-3.1-24b-instruct:free",
        ],
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "category": "CLOUD",
        "default_base_url": "https://api.deepseek.com/v1",
        "requires_api_key": True,
        "description": "DeepSeek Chat & Reasoner (R1) à très faible coût.",
        "fallback_models": ["deepseek-chat", "deepseek-reasoner"],
    },
    {
        "id": "custom_cloud",
        "name": "Fournisseur Cloud Personnalisé (OpenAI-compatible)",
        "category": "CLOUD",
        "default_base_url": "https://api.example.com/v1",
        "requires_api_key": True,
        "description": "Tout endpoint Cloud compatible OpenAI (Together, Fireworks, Scaleway, OVH AI…).",
        "fallback_models": ["default"],
    },
]

PROVIDERS_BY_ID = {p["id"]: p for p in AI_PROVIDERS_CATALOG}
logger = logging.getLogger(__name__)


def get_or_create_ai_config(db: Session) -> AiProviderConfig:
    cfg = db.query(AiProviderConfig).order_by(AiProviderConfig.id.asc()).first()
    if not cfg:
        cfg = AiProviderConfig(
            provider_type="ollama",
            base_url="http://127.0.0.1:11434",
            api_key_encrypted="",
            model_name="llama3.2",
            temperature=0.2,
            use_ai_for_ocr=False,
        )
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg


def serialize_ai_config(cfg: AiProviderConfig) -> dict:
    pinfo = PROVIDERS_BY_ID.get(cfg.provider_type, AI_PROVIDERS_CATALOG[0])
    has_key = bool(cfg.api_key_encrypted and decrypt_secret(cfg.api_key_encrypted))
    return {
        "id": cfg.id,
        "provider_type": cfg.provider_type,
        "provider_name": pinfo["name"],
        "category": pinfo["category"],
        "base_url": cfg.base_url or pinfo["default_base_url"],
        "has_api_key": has_key,
        "requires_api_key": pinfo["requires_api_key"],
        "model_name": cfg.model_name or (pinfo["fallback_models"][0] if pinfo["fallback_models"] else ""),
        "temperature": float(cfg.temperature if cfg.temperature is not None else 0.2),
        "use_ai_for_ocr": bool(cfg.use_ai_for_ocr),
        "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
    }


def save_ai_config(
    db: Session,
    provider_type: str,
    base_url: str = "",
    api_key: Optional[str] = None,
    clear_api_key: bool = False,
    model_name: str = "",
    temperature: float = 0.2,
    use_ai_for_ocr: bool = False,
) -> dict:
    pinfo = PROVIDERS_BY_ID.get(provider_type, AI_PROVIDERS_CATALOG[0])
    cfg = get_or_create_ai_config(db)
    cfg.provider_type = pinfo["id"]
    cfg.base_url = (base_url or pinfo["default_base_url"]).strip().rstrip("/")
    if clear_api_key:
        cfg.api_key_encrypted = ""
    elif api_key is not None and api_key.strip():
        cfg.api_key_encrypted = encrypt_secret(api_key.strip())
    if model_name.strip():
        cfg.model_name = model_name.strip()[:150]
    elif not cfg.model_name:
        cfg.model_name = pinfo["fallback_models"][0]
    cfg.temperature = max(0.0, min(1.5, float(temperature)))
    cfg.use_ai_for_ocr = bool(use_ai_for_ocr)
    cfg.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(cfg)
    return serialize_ai_config(cfg)


def _is_local_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0") or host.endswith(".local")


def _http_client(url: str, timeout: Any = 6.0) -> httpx.Client:
    """Désactive trust_env (HTTP_PROXY) pour les URLs locales afin d'éviter les 400/403 proxy sur 127.0.0.1."""
    return httpx.Client(timeout=timeout, trust_env=not _is_local_url(url))


def _llm_timeout(url: str) -> httpx.Timeout:
    """Timeout généreux pour les appels LLM (chargement à froid local vs Cloud)."""
    read_timeout = 180.0 if _is_local_url(url) else 90.0
    return httpx.Timeout(connect=10.0, read=read_timeout, write=30.0, pool=10.0)


def _clean_llm_reply(text: str) -> str:
    """Supprime les blocs <think>...</think> éventuels et normalise les sauts de ligne."""
    cleaned = re.sub(r"<think\b[^>]*>.*?</think>", "", str(text or ""), flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"</?think\b[^>]*>", "", cleaned, flags=re.IGNORECASE)
    return cleaned.replace("\r\n", "\n").strip()


def _detect_ollama_models_local_cli_or_disk() -> tuple[List[dict], str]:
    """Détecte les modèles Ollama réellement installés via CLI `ollama list` ou les manifests sur disque."""
    found: Dict[str, dict] = {}
    source_detail = ""

    # 1. CLI `ollama list`
    ollama_bins = [
        shutil.which("ollama") or "",
        "/usr/local/bin/ollama",
        "/opt/homebrew/bin/ollama",
        "/Applications/Ollama.app/Contents/Resources/ollama",
    ]
    ollama_bin = next((b for b in ollama_bins if b and os.path.isfile(b) and os.access(b, os.X_OK)), None)
    if ollama_bin:
        try:
            proc = subprocess.run(
                [ollama_bin, "list"],
                capture_output=True,
                text=True,
                timeout=3.5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                for ln in lines[1:]:  # saute l'en-tête NAME ID SIZE MODIFIED
                    parts = re.split(r"\s{2,}", ln)
                    if parts and parts[0]:
                        mid = parts[0].strip()
                        sz = parts[2].strip() if len(parts) >= 3 else ""
                        found[mid] = {"id": mid, "label": f"{mid} ({sz})" if sz else mid}
                if found:
                    source_detail = "Ollama CLI"
        except Exception:
            pass

    # 2. Scan des manifests locaux sur disque (~/.ollama/models/manifests ou $OLLAMA_MODELS/manifests)
    if not found:
        roots = []
        env_models = os.environ.get("OLLAMA_MODELS", "").strip()
        if env_models:
            roots.append(Path(env_models) / "manifests")
        roots.append(Path.home() / ".ollama" / "models" / "manifests")
        for manifests_root in roots:
            try:
                if not manifests_root.is_dir():
                    continue
                for manifest_file in manifests_root.rglob("*"):
                    if not manifest_file.is_file() or manifest_file.name.startswith("."):
                        continue
                    rel = manifest_file.relative_to(manifests_root).parts
                    # Structure : registry.ollama.ai / library / <model> / <tag>
                    if len(rel) >= 4:
                        registry, namespace, model_name, tag = rel[0], rel[1], rel[2], rel[3]
                        if namespace == "library":
                            mid = f"{model_name}:{tag}"
                        else:
                            mid = f"{namespace}/{model_name}:{tag}"
                        if registry != "registry.ollama.ai":
                            mid = f"{registry}/{mid}"
                        size_txt = ""
                        try:
                            mdata = json.loads(manifest_file.read_text(encoding="utf-8", errors="ignore"))
                            total_b = sum(int(layer.get("size") or 0) for layer in (mdata.get("layers") or []))
                            if total_b > 0:
                                size_txt = f" ({total_b / (1024**3):.1f} Go)"
                        except Exception:
                            pass
                        found[mid] = {"id": mid, "label": f"{mid}{size_txt}"}
                if found:
                    source_detail = "Disque ~/.ollama"
                    break
            except Exception:
                pass

    return sorted(found.values(), key=lambda x: x["id"]), source_detail


def _detect_lmstudio_models_disk() -> List[dict]:
    """Détecte les modèles téléchargés localement dans LM Studio (~/.lmstudio/models ou ~/.cache/lm-studio/models)."""
    found: Dict[str, dict] = {}
    roots = [
        Path.home() / ".lmstudio" / "models",
        Path.home() / ".cache" / "lm-studio" / "models",
    ]
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for p in root.rglob("*.gguf"):
                if not p.is_file():
                    continue
                rel = p.relative_to(root)
                mid = str(rel.parent / p.stem) if str(rel.parent) != "." else p.stem
                sz = p.stat().st_size
                sz_txt = f" ({sz / (1024**3):.1f} Go)" if sz > 0 else ""
                found[mid] = {"id": mid, "label": f"{mid}{sz_txt}"}
            # Modèles MLX sur Apple Silicon (dossiers contenant config.json + *.safetensors)
            for cfg_file in root.rglob("config.json"):
                model_dir = cfg_file.parent
                if any(model_dir.glob("*.safetensors")):
                    mid = str(model_dir.relative_to(root))
                    found[mid] = {"id": mid, "label": f"{mid} (MLX)"}
        except Exception:
            pass
    return sorted(found.values(), key=lambda x: x["id"])


def discover_provider_models(
    provider_type: str,
    base_url: str = "",
    api_key: str = "",
    db: Optional[Session] = None,
) -> dict:
    """Interroge en direct le fournisseur Cloud ou Local pour récupérer la liste réelle des modèles disponibles."""
    pinfo = PROVIDERS_BY_ID.get(provider_type, AI_PROVIDERS_CATALOG[0])
    url = (base_url or pinfo["default_base_url"]).strip().rstrip("/")
    key = (api_key or "").strip()
    if not key and db is not None:
        saved = get_or_create_ai_config(db)
        if saved.provider_type == provider_type and saved.api_key_encrypted:
            key = decrypt_secret(saved.api_key_encrypted)

    fallback = [{"id": m, "label": m} for m in pinfo["fallback_models"]]
    t0 = time.monotonic()

    if pinfo["requires_api_key"] and not key:
        return {
            "connected": False,
            "source": "FALLBACK",
            "latency_ms": 0,
            "models": fallback,
            "message": f"Saisissez votre clé API {pinfo['name']} pour charger les modèles en direct.",
        }

    last_err = ""
    try:
        models: List[dict] = []
        with _http_client(url, timeout=5.0) as client:
            if provider_type == "ollama":
                root_url = url[:-3] if url.endswith("/v1") else url
                r = client.get(f"{root_url}/api/tags")
                r.raise_for_status()
                for m in r.json().get("models", []):
                    mid = str(m.get("name") or m.get("model") or "").strip()
                    if mid:
                        sz = m.get("size")
                        sz_txt = f" ({sz / (1024**3):.1f} Go)" if isinstance(sz, (int, float)) and sz > 0 else ""
                        models.append({"id": mid, "label": f"{mid}{sz_txt}"})
            elif provider_type == "lmstudio":
                # LM Studio expose /api/v0/models (tous les modèles téléchargés) ET /v1/models (chargés)
                root_url = url[:-3] if url.endswith("/v1") else url
                seen_ids = set()
                for ep in (f"{root_url}/api/v0/models", f"{root_url}/v1/models", f"{url}/models"):
                    try:
                        r = client.get(ep)
                        if r.status_code != 200:
                            continue
                        raw_list = r.json().get("data", []) if isinstance(r.json(), dict) else []
                        for m in raw_list:
                            mid = str(m.get("id") or "").strip()
                            if not mid or mid in seen_ids:
                                continue
                            if str(m.get("type") or "").lower() == "embeddings":
                                continue
                            seen_ids.add(mid)
                            state = str(m.get("state") or "").lower()
                            tag = " • chargé" if state == "loaded" else ""
                            models.append({"id": mid, "label": f"{mid}{tag}"})
                        if models:
                            break
                    except Exception as e:
                        last_err = str(e)
                if not models and last_err:
                    raise RuntimeError(last_err)
            elif provider_type == "gemini":
                r = client.get(f"{url}/models", params={"key": key, "pageSize": 100})
                r.raise_for_status()
                for m in r.json().get("models", []):
                    methods = m.get("supportedGenerationMethods") or []
                    if "generateContent" not in methods:
                        continue
                    raw_name = str(m.get("name") or "")
                    mid = raw_name.replace("models/", "").strip()
                    disp = str(m.get("displayName") or mid).strip()
                    if mid:
                        models.append({"id": mid, "label": f"{disp} ({mid})" if disp != mid else mid})
            elif provider_type == "anthropic":
                r = client.get(
                    f"{url}/models",
                    headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                )
                r.raise_for_status()
                for m in r.json().get("data", []):
                    mid = str(m.get("id") or "").strip()
                    disp = str(m.get("display_name") or mid).strip()
                    if mid:
                        models.append({"id": mid, "label": f"{disp} ({mid})" if disp != mid else mid})
            else:
                headers = {"Authorization": f"Bearer {key}"} if key else {}
                endpoints = [f"{url}/models"]
                if not url.endswith("/v1"):
                    endpoints.append(f"{url}/v1/models")
                r = None
                for ep in endpoints:
                    try:
                        resp = client.get(ep, headers=headers)
                        if resp.status_code == 200:
                            r = resp
                            break
                        last_err = f"HTTP {resp.status_code} ({ep})"
                    except Exception as e:
                        last_err = str(e)
                if r is None:
                    raise RuntimeError(last_err or "Serveur injoignable")
                raw_list = r.json().get("data", []) if isinstance(r.json(), dict) else []
                for m in raw_list:
                    mid = str(m.get("id") or "").strip()
                    if not mid:
                        continue
                    if provider_type == "openai" and any(
                        bad in mid for bad in ("embedding", "whisper", "tts", "dall-e", "moderation", "babbage", "davinci")
                    ):
                        continue
                    disp = str(m.get("name") or mid).strip()
                    models.append({"id": mid, "label": disp if disp != mid else mid})

        models.sort(key=lambda x: x["id"])
        latency = int((time.monotonic() - t0) * 1000)
        if not models:
            return {
                "connected": True,
                "source": "LIVE",
                "latency_ms": latency,
                "models": fallback,
                "message": f"Connecté à {pinfo['name']} ({latency} ms), aucun modèle installé/listé (suggestions affichées).",
            }
        return {
            "connected": True,
            "source": "LIVE",
            "latency_ms": latency,
            "models": models[:250],
            "message": f"Connecté à {pinfo['name']} — {len(models)} modèle(s) disponible(s) ({latency} ms) ✓",
        }
    except Exception as exc:
        # Secours automatique local (CLI / disque) pour Ollama et LM Studio si HTTP indisponible
        if provider_type == "ollama":
            disk_models, src = _detect_ollama_models_local_cli_or_disk()
            if disk_models:
                return {
                    "connected": True,
                    "source": "LOCAL_DISK",
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "models": disk_models[:250],
                    "message": f"{len(disk_models)} modèle(s) Ollama détecté(s) sur cette machine ({src}) ✓",
                }
        elif provider_type == "lmstudio":
            disk_models = _detect_lmstudio_models_disk()
            if disk_models:
                return {
                    "connected": True,
                    "source": "LOCAL_DISK",
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "models": disk_models[:250],
                    "message": f"{len(disk_models)} modèle(s) LM Studio détecté(s) sur disque (démarrez le serveur local LM Studio pour chatter) ✓",
                }
        return {
            "connected": False,
            "source": "FALLBACK",
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "models": fallback,
            "message": f"Impossible de joindre {pinfo['name']} ({str(exc)[:120]}). Modèles suggérés affichés.",
        }


# ==============================================================================
# DÉFINITION DES OUTILS MULTI-MODULES DE L'AGENT IA
# ==============================================================================

AGENT_TOOL_SPECS: List[dict] = [
    {
        "name": "get_portfolio_summary",
        "description": "Vue globale du portefeuille cabinet (tous les dossiers, CA, résultats, révision %, pièces GED, suspens bancaires, brouillards).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_company_profile",
        "description": "Lit la fiche complète du dossier actif (SIREN, SIRET, régime fiscal, TVA, dirigeant, capital, adresse).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "insee_lookup",
        "description": "Recherche les informations officielles INSEE/RNE d'une entreprise française par SIREN (9 chiffres) ou nom.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "SIREN 9 chiffres ou nom d'entreprise"}},
            "required": ["query"],
        },
    },
    {
        "name": "get_financial_statements",
        "description": "Calcule les états financiers complets du dossier actif : Bilan (Actif/Passif), Compte de Résultat, SIG (VA, EBE, CAF) et résultat net.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_trial_balance",
        "description": "Consulte la Balance Générale des comptes du dossier actif, filtrable par préfixe de compte (ex: '411', '401', '512', '6', '7').",
        "parameters": {
            "type": "object",
            "properties": {"prefix": {"type": "string", "description": "Préfixe de compte PCG optionnel (ex: '6', '411', '512')"}},
        },
    },
    {
        "name": "get_account_ledger",
        "description": "Consulte les mouvements détaillés (Grand Livre) d'un compte comptable précis (ex: '512000', '411000', '401000').",
        "parameters": {
            "type": "object",
            "properties": {"account_num": {"type": "string", "description": "Numéro de compte PCG (ex: 512000)"}},
            "required": ["account_num"],
        },
    },
    {
        "name": "get_anomalies",
        "description": "Exécute le Centre d'Anomalies Bloquantes & Alertes du dossier (comptes à justifier, brouillards, écarts TVA, suspens bancaires, etc.).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_tva_cadrage",
        "description": "Calcule le cadrage complet de TVA (CA HT, TVA théorique, TVA collectée 4457, déductible 4456, écart et solde CA3 à décaisser/crédit).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_bank_status",
        "description": "Consulte les comptes bancaires, soldes, transactions en suspens non rapprochées et règles bancaires actives.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_third_parties_and_invoices",
        "description": "Liste les clients, fournisseurs et factures commerciales (dont impayées/échues).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_assets_and_loans",
        "description": "Consulte le registre des immobilisations (valeurs brutes, durées) et les emprunts bancaires en cours.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_ged_documents",
        "description": "Liste les pièces justificatives GED et résultats OCR (en attente ou comptabilisées).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_tax_and_liasse_summary",
        "description": "Calcule le résultat fiscal, la liquidation de l'IS (15%/25%), les crédits d'impôt et le résumé de la liasse fiscale CERFA.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "create_journal_entry",
        "description": "ACTION : Passe une écriture comptable équilibrée (Débit = Crédit) dans un journal du dossier actif (ex: OD, AC, VE, BQ).",
        "parameters": {
            "type": "object",
            "properties": {
                "journal_code": {"type": "string", "description": "Code journal (OD, AC, VE, BQ)"},
                "ecriture_date": {"type": "string", "description": "Date YYYY-MM-DD (optionnel, défaut clôture ou aujourd'hui)"},
                "piece_ref": {"type": "string", "description": "Numéro de pièce"},
                "label": {"type": "string", "description": "Libellé de l'écriture"},
                "lines": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "account_num": {"type": "string"},
                            "line_label": {"type": "string"},
                            "debit": {"type": "number"},
                            "credit": {"type": "number"},
                        },
                        "required": ["account_num", "debit", "credit"],
                    },
                },
            },
            "required": ["journal_code", "label", "lines"],
        },
    },
    {
        "name": "post_revision_od",
        "description": "ACTION : Passe une OD de révision automatique (CCA, PCA, FNP, FAE, PROVISION ou RECLASSEMENT) sur un compte.",
        "parameters": {
            "type": "object",
            "properties": {
                "od_type": {"type": "string", "enum": ["CCA", "PCA", "FNP", "FAE", "PROVISION", "RECLASSEMENT"]},
                "account_num": {"type": "string", "description": "Compte concerné (ex: 616000, 706000)"},
                "amount_ht": {"type": "number", "description": "Montant HT en euros"},
                "label": {"type": "string", "description": "Libellé de l'OD"},
                "counterpart_account": {"type": "string", "description": "Compte de contrepartie (pour PROVISION ou RECLASSEMENT)"},
            },
            "required": ["od_type", "account_num", "amount_ht", "label"],
        },
    },
    {
        "name": "run_auto_lettrage",
        "description": "ACTION : Lance le lettrage automatique en masse sur les comptes 401 (Fournisseurs) et 411 (Clients).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "create_bank_rule",
        "description": "ACTION : Crée une nouvelle règle d'imputation bancaire automatique (mot-clé -> compte PCG & taux TVA).",
        "parameters": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "Mot-clé présent dans le libellé bancaire (ex: OVH, URSSAF)"},
                "target_account": {"type": "string", "description": "Compte PCG cible (ex: 626000)"},
                "tva_rate": {"type": "number", "description": "Taux TVA (20, 13, 10, 8.5, 5.5, 2.1, 1.75, 1.05, 0.9 ou 0)"},
            },
            "required": ["keyword", "target_account"],
        },
    },
    {
        "name": "navigate_to_module",
        "description": "ACTION UI : Ouvre directement un module dans l'interface ZLCompta pour l'utilisateur.",
        "parameters": {
            "type": "object",
            "properties": {
                "page": {
                    "type": "string",
                    "enum": [
                        "portefeuille",
                        "dashboard",
                        "fiche_client",
                        "crm",
                        "tiers_facturation",
                        "saisie",
                        "ged_ocr",
                        "banque",
                        "comptes",
                        "immobilisations",
                        "emprunts_ana",
                        "revision",
                        "etats",
                        "fiscal_hub",
                        "facturx",
                        "gouvernance",
                        "audit",
                        "continuous",
                        "carbon",
                    ],
                },
                "reason": {"type": "string"},
            },
            "required": ["page"],
        },
    },
]


def execute_agent_tool(
    db: Session,
    company: Optional[Company],
    fy: Optional[FiscalYear],
    tool_name: str,
    args: dict,
    ui_actions: List[dict],
) -> dict:
    """Exécute un outil métier ZLCompta en sécurité et renvoie le résultat JSON."""
    args = args or {}

    if tool_name == "get_portfolio_summary":
        companies = db.query(Company).order_by(Company.id.asc()).all()
        rows = []
        for c in companies[:30]:
            fy_c = sorted(c.fiscal_years, key=lambda x: x.millesime, reverse=True)
            af = fy_c[0] if fy_c else None
            ca, rn = 0.0, 0.0
            if af:
                try:
                    st = compute_financial_statements(db, c.id, af.id)
                    ca = float(st["compte_de_resultat"]["chiffre_affaires"] or 0.0)
                    rn = float(st["compte_de_resultat"]["resultat_net"] or 0.0)
                except Exception:
                    pass
            rows.append({
                "id": c.id,
                "name": c.name,
                "siren": c.siren,
                "regime": f"{c.tax_system}/{c.tax_regime}",
                "millesime": af.millesime if af else None,
                "ca_ht": round(ca, 2),
                "resultat_net": round(rn, 2),
            })
        return {"companies_count": len(companies), "dossiers": rows}

    if tool_name == "insee_lookup":
        return lookup_siren_insee(str(args.get("query") or ""))

    if tool_name == "navigate_to_module":
        page = str(args.get("page") or "dashboard")
        ui_actions.append({"type": "NAVIGATE", "page": page, "reason": str(args.get("reason") or "")})
        return {"navigated_to": page, "ok": True}

    if not company or not fy:
        return {"error": "Aucun dossier ou exercice actif sélectionné."}

    if tool_name == "get_company_profile":
        return {
            "id": company.id,
            "name": company.name,
            "siren": company.siren,
            "siret": company.siret,
            "tva_intracom": company.tva_intracom,
            "legal_form": company.legal_form,
            "capital_social": company.capital_social,
            "tax_regime": company.tax_regime,
            "tax_system": company.tax_system,
            "tva_regime": company.tva_regime,
            "director_name": company.director_name,
            "address": f"{company.address} {company.postal_code} {company.city}".strip(),
            "active_fy": {"id": fy.id, "millesime": fy.millesime, "start_date": str(fy.start_date), "end_date": str(fy.end_date), "is_closed": fy.is_closed},
        }

    if tool_name == "get_financial_statements":
        st = compute_financial_statements(db, company.id, fy.id)
        return {
            "total_actif": st["bilan"]["actif"]["total_actif"],
            "total_passif": st["bilan"]["passif"]["total_passif"],
            "capitaux_propres": st["bilan"]["passif"]["total_capitaux_propres"],
            "tresorerie": st["bilan"]["actif"]["disponibilites"],
            "creances_clients": st["bilan"]["actif"]["creances_clients"],
            "dettes_fournisseurs": st["bilan"]["passif"]["dettes_fournisseurs"],
            "chiffre_affaires": st["compte_de_resultat"]["chiffre_affaires"],
            "resultat_exploitation": st["compte_de_resultat"]["resultat_exploitation"],
            "resultat_net": st["compte_de_resultat"]["resultat_net"],
            "sig": st["sig"],
        }

    if tool_name == "get_trial_balance":
        bal = compute_trial_balance(db, company.id, fy.id)
        pref = str(args.get("prefix") or "").strip()
        if pref:
            bal = [r for r in bal if str(r["account_num"]).startswith(pref)]
        trimmed = [
            {
                "account_num": r["account_num"],
                "account_label": r["account_label"],
                "debit": round(float(r["debit"]), 2),
                "credit": round(float(r["credit"]), 2),
                "solde": round(float(r["debit"]) - float(r["credit"]), 2),
            }
            for r in bal[:45]
        ]
        return {"count": len(bal), "showing": len(trimmed), "rows": trimmed}

    if tool_name == "get_account_ledger":
        acc = str(args.get("account_num") or "").strip()
        gl = compute_general_ledger(db, company.id, fy.id, account_prefix=acc)
        return {"account_prefix": acc, "count": len(gl), "movements": gl[:35]}

    if tool_name == "get_anomalies":
        rep = compute_company_anomalies(db, company.id, fy.id)
        sev_map = {"BLOCKING": "BLOQUANT", "WARNING": "ALERTE", "INFO": "INFO"}
        items_fr = []
        for it in rep["items"][:20]:
            sev_fr = sev_map.get(str(it.get("severity") or "").upper(), str(it.get("severity") or "INFO"))
            items_fr.append({**it, "severity": sev_fr})
        return {
            "blocking_count": rep["blocking_count"],
            "warning_count": rep["warning_count"],
            "items": items_fr,
        }

    if tool_name == "get_tva_cadrage":
        tva = compute_periodic_tva_cadrage(db, company.id, fy.id)
        tot = tva.get("totals") or {}
        ecart = float(tot.get("ecart_collectee") or 0.0)
        return {
            "ca_ht_70": tot.get("ca_ht", 0.0),
            "tva_theorique_total": tot.get("tva_theorique", 0.0),
            "tva_collectee_total": tot.get("tva_collectee", 0.0),
            "ecart_collectee": ecart,
            "tva_deductible_total": tot.get("tva_deductible_totale", 0.0),
            "tva_a_decaisser_ca3": tot.get("tva_nette_a_payer", 0.0),
            "credit_tva_ca3": tot.get("credit_tva_degage", 0.0),
            "status": "CONFORME" if abs(ecart) < 1.0 else "ECART_DETECTE",
        }

    if tool_name == "get_bank_status":
        conns = db.query(BankConnection).filter(BankConnection.company_id == company.id).all()
        pending_tx = (
            db.query(BankTransaction)
            .filter(BankTransaction.company_id == company.id, BankTransaction.reconciled.is_(False))
            .order_by(BankTransaction.booking_date.desc())
            .limit(15)
            .all()
        )
        rules = db.query(BankRule).filter(BankRule.company_id == company.id).all()
        return {
            "accounts": [{"bank": c.bank_name, "iban": c.iban, "balance": c.bank_balance, "status": c.status} for c in conns],
            "unreconciled_count": db.query(BankTransaction).filter(BankTransaction.company_id == company.id, BankTransaction.reconciled.is_(False)).count(),
            "recent_unreconciled": [
                {"date": str(t.booking_date), "label": t.label, "amount": round(t.amount_cents / 100.0, 2)}
                for t in pending_tx
            ],
            "rules_count": len(rules),
        }

    if tool_name == "get_third_parties_and_invoices":
        parties = db.query(ThirdParty).filter(ThirdParty.company_id == company.id).limit(25).all()
        docs = db.query(CommercialDoc).filter(CommercialDoc.company_id == company.id).order_by(CommercialDoc.issue_date.desc()).limit(20).all()
        return {
            "third_parties_count": db.query(ThirdParty).filter(ThirdParty.company_id == company.id).count(),
            "third_parties": [{"type": p.party_type, "code_aux": p.code_aux, "name": p.name} for p in parties],
            "recent_documents": [
                {"type": d.doc_type, "number": d.doc_number, "status": d.status, "ttc": d.amount_ttc, "due_date": str(d.due_date)}
                for d in docs
            ],
        }

    if tool_name == "get_assets_and_loans":
        assets = db.query(FixedAsset).filter(FixedAsset.company_id == company.id).all()
        loans = db.query(Loan).filter(Loan.company_id == company.id).all()
        return {
            "assets_count": len(assets),
            "assets": [
                {"name": a.name, "account": a.asset_account, "value": a.acquisition_value, "years": a.useful_life_years}
                for a in assets[:20]
            ],
            "loans_count": len(loans),
            "loans": [
                {"name": l.name, "lender": l.lender, "principal": l.principal, "rate": l.annual_rate, "months": l.duration_months}
                for l in loans[:15]
            ],
        }

    if tool_name == "get_ged_documents":
        docs = db.query(GedDocument).filter(GedDocument.company_id == company.id).order_by(GedDocument.uploaded_at.desc()).limit(20).all()
        out = []
        for d in docs:
            try:
                ocr = json.loads(d.ocr_summary or "{}")
            except Exception:
                ocr = {}
            out.append({
                "id": d.id,
                "filename": d.filename,
                "status": d.status,
                "linked_entry_id": d.linked_entry_id,
                "ocr_engine": ocr.get("ocr_engine"),
                "supplier": ocr.get("supplier_name"),
                "ttc": ocr.get("amount_ttc"),
            })
        return {"count": len(out), "documents": out}

    if tool_name == "get_tax_and_liasse_summary":
        tb = compute_all_tax_forms(db, company.id, fy.id)
        return {
            "millesime": fy.millesime,
            "adjustments": tb.get("adjustments"),
            "forms_summary": [{"code": f["code"], "title": f["title"], "summary": f.get("summary")} for f in tb.get("forms", [])[:12]],
        }

    if tool_name == "create_journal_entry":
        lines = args.get("lines") or []
        if len(lines) < 2:
            return {"error": "Une écriture comptable nécessite au moins 2 lignes équilibrées."}
        raw_dt = str(args.get("ecriture_date") or "").strip()
        try:
            e_dt = date.fromisoformat(raw_dt) if raw_dt else min(date.today(), fy.end_date)
        except Exception:
            e_dt = fy.end_date
        entry = create_journal_entry(
            db,
            company.id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code=str(args.get("journal_code") or "OD").upper()[:10],
                ecriture_date=e_dt,
                piece_ref=str(args.get("piece_ref") or f"IA-{e_dt.strftime('%Y%m%d')}"),
                piece_date=e_dt,
                label=str(args.get("label") or "Écriture créée par Agent IA"),
                validate_immediately=False,
                source="AGENT_IA",
                lines=lines,
            ),
        )
        ui_actions.append({"type": "REFRESH_DATA"})
        return {"ok": True, "entry_id": entry.id, "ecriture_num": entry.ecriture_num, "journal": entry.journal_code}

    if tool_name == "post_revision_od":
        res = post_revision_od_for_account(
            db=db,
            company_id=company.id,
            fiscal_year_id=fy.id,
            od_type=str(args.get("od_type") or "CCA").upper(),
            account_num=str(args.get("account_num") or "616000"),
            counterpart_account=str(args.get("counterpart_account") or "681500"),
            label=str(args.get("label") or "OD Révision Agent IA"),
            amount_ht=float(args.get("amount_ht") or 0.0),
            tva_rate=20.0 if str(args.get("od_type") or "").upper() in ("FNP", "FAE") else 0.0,
        )
        ui_actions.append({"type": "REFRESH_DATA"})
        return {"ok": True, **res}

    if tool_name == "run_auto_lettrage":
        res = auto_lettrage_mass(db, company.id, fy.id)
        ui_actions.append({"type": "REFRESH_DATA"})
        return {"ok": True, **res}

    if tool_name == "create_bank_rule":
        kw = str(args.get("keyword") or "").strip()
        acc = str(args.get("target_account") or "").strip()
        if not kw or not acc:
            return {"error": "keyword et target_account sont requis."}
        rule = BankRule(
            company_id=company.id,
            keyword=kw[:100],
            target_account=acc[:20],
            tva_rate=float(args.get("tva_rate", 20.0)),
            label_override="",
        )
        db.add(rule)
        db.commit()
        db.refresh(rule)
        ui_actions.append({"type": "REFRESH_DATA"})
        return {"ok": True, "rule_id": rule.id, "keyword": rule.keyword, "target_account": rule.target_account}

    return {"error": f"Outil inconnu : {tool_name}"}


# ==============================================================================
# ADAPTATEURS MULTI-FOURNISSEURS (OPENAI-COMPATIBLE / OLLAMA / ANTHROPIC / GEMINI)
# ==============================================================================

def _build_system_prompt(company: Optional[Company], fy: Optional[FiscalYear], active_page: str) -> str:
    ctx = (
        f"Dossier actif : {company.name} (SIREN {company.siren}, {company.legal_form}, "
        f"Régime {company.tax_system}/{company.tax_regime}, TVA {company.tva_regime}) — "
        f"Exercice {fy.millesime} (du {fy.start_date} au {fy.end_date}, {fy.pcg_version})."
        if company and fy
        else "Aucun dossier actif sélectionné."
    )
    return (
        "Tu es l'Agent IA Expert-Comptable intégré à ZLCompta (PCG 2025 / ANC 2022-06, DGFiP, EDIFICAS 2027). "
        "Tu peux interroger et agir sur TOUS les modules de ZLCompta grâce aux outils fournis.\n"
        f"{ctx}\nPage actuellement ouverte : {active_page}.\n"
        "Règles :\n"
        "1. Réponds en français clair, précis, concis et structuré en Markdown propre (titres courts, puces, tableaux Markdown compacts si utile, montants formatés en €).\n"
        "2. Appelle toujours les outils appropriés pour lire les vrais chiffres avant de répondre — n'invente jamais de montants.\n"
        "3. Pour les actions d'écriture (create_journal_entry, post_revision_od, run_auto_lettrage, create_bank_rule), exécute-les uniquement quand l'utilisateur le demande clairement, et confirme le n° d'écriture ou le résultat obtenu.\n"
        "4. Tu peux aussi utiliser navigate_to_module quand l'utilisateur demande d'ouvrir un écran.\n"
        "5. N'émets jamais de balises <think> ni de commentaires techniques sur les outils, et utilise exclusivement des libellés en français (BLOQUANT, ALERTE — jamais BLOCKING ni WARNING)."
    )


def _openai_tools_payload() -> List[dict]:
    return [
        {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
        for t in AGENT_TOOL_SPECS
    ]


def _call_ollama_loop(
    base_url: str,
    api_key: str,
    model: str,
    temperature: float,
    system_prompt: str,
    history: List[dict],
    user_message: str,
    db: Session,
    company: Optional[Company],
    fy: Optional[FiscalYear],
) -> tuple[str, List[dict], List[dict], str]:
    root_url = base_url[:-3] if base_url.endswith("/v1") else base_url
    endpoint = f"{root_url}/api/chat"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    messages: List[dict] = [{"role": "system", "content": system_prompt}]
    for h in history[-10:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": str(h["content"])})
    messages.append({"role": "user", "content": user_message})

    tools_trace: List[dict] = []
    ui_actions: List[dict] = []
    tools = _openai_tools_payload()
    current_model = model
    use_think = True
    use_tools = True

    with _http_client(endpoint, timeout=_llm_timeout(endpoint)) as client:
        for _step in range(5):
            r = None
            for _attempt in range(4):
                payload: dict = {
                    "model": current_model,
                    "messages": messages,
                    "stream": False,
                    "keep_alive": "15m",
                    "options": {"temperature": temperature},
                }
                if use_think:
                    payload["think"] = False
                if use_tools:
                    payload["tools"] = tools

                r = client.post(endpoint, headers=headers, json=payload)

                if r.status_code == 404:
                    low_err = r.text.lower()
                    if _step == 0 and "not found" in low_err:
                        tags_resp = client.get(f"{root_url}/api/tags")
                        if tags_resp.status_code == 200:
                            tag_models = [
                                str(m.get("name") or m.get("model") or "").strip()
                                for m in (tags_resp.json().get("models") or [])
                            ]
                            first_installed = next((m for m in tag_models if m and m != current_model), None)
                            if first_installed:
                                current_model = first_installed
                                continue
                    if _step == 0 and "not found" not in low_err:
                        reply, trace, ui_acts = _call_openai_compatible_loop(
                            base_url,
                            api_key,
                            current_model,
                            temperature,
                            system_prompt,
                            history,
                            user_message,
                            db,
                            company,
                            fy,
                            "ollama",
                        )
                        return reply, trace, ui_acts, current_model

                if r.status_code in (400, 422):
                    low_err = r.text.lower()
                    retried = False
                    if use_think and "think" in low_err:
                        use_think = False
                        retried = True
                    if use_tools and "tool" in low_err:
                        use_tools = False
                        retried = True
                    if retried:
                        continue
                break

            assert r is not None
            r.raise_for_status()
            data = r.json()
            msg = data.get("message") or {}
            tool_calls = msg.get("tool_calls") or []

            if not tool_calls:
                content = _clean_llm_reply(str(msg.get("content") or ""))
                if not content and tools_trace and use_tools:
                    use_tools = False
                    final_payload: dict = {
                        "model": current_model,
                        "messages": messages,
                        "stream": False,
                        "keep_alive": "15m",
                        "options": {"temperature": temperature},
                    }
                    if use_think:
                        final_payload["think"] = False
                    r2 = client.post(endpoint, headers=headers, json=final_payload)
                    if r2.status_code == 200:
                        content = _clean_llm_reply(str((r2.json().get("message") or {}).get("content") or ""))
                return content, tools_trace, ui_actions, current_model

            messages.append(msg)
            for tc in tool_calls:
                fn = tc.get("function") or {}
                tname = str(fn.get("name") or "")
                raw_args = fn.get("arguments") or {}
                try:
                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    parsed_args = {}
                res = execute_agent_tool(db, company, fy, tname, parsed_args, ui_actions)
                tools_trace.append({"tool": tname, "args": parsed_args, "result": res})
                messages.append({
                    "role": "tool",
                    "content": json.dumps(res, ensure_ascii=False)[:6000],
                })

    return "Analyse terminée avec les outils ci-dessus.", tools_trace, ui_actions, current_model


def _call_openai_compatible_loop(
    base_url: str,
    api_key: str,
    model: str,
    temperature: float,
    system_prompt: str,
    history: List[dict],
    user_message: str,
    db: Session,
    company: Optional[Company],
    fy: Optional[FiscalYear],
    provider_type: str,
) -> tuple[str, List[dict], List[dict]]:
    endpoint = f"{base_url}/v1/chat/completions" if provider_type == "ollama" and not base_url.endswith("/v1") else f"{base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if provider_type == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/zadio205/zlcompta"
        headers["X-Title"] = "ZLCompta Agent IA"

    messages: List[dict] = [{"role": "system", "content": system_prompt}]
    for h in history[-10:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": str(h["content"])})
    messages.append({"role": "user", "content": user_message})

    tools_trace: List[dict] = []
    ui_actions: List[dict] = []
    tools = _openai_tools_payload()

    with _http_client(endpoint, timeout=_llm_timeout(endpoint)) as client:
        for _step in range(5):
            payload: dict = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "tools": tools,
                "tool_choice": "auto",
            }
            r = client.post(endpoint, headers=headers, json=payload)
            # Certains petits modèles locaux ne supportent pas le champ `tools` -> repli propre sans tools
            if r.status_code in (400, 422) and _step == 0 and "tool" in r.text.lower():
                payload.pop("tools", None)
                payload.pop("tool_choice", None)
                r = client.post(endpoint, headers=headers, json=payload)
            r.raise_for_status()
            data = r.json()
            msg = (data.get("choices") or [{}])[0].get("message") or {}
            tool_calls = msg.get("tool_calls") or []

            if not tool_calls:
                return _clean_llm_reply(str(msg.get("content") or "")), tools_trace, ui_actions

            messages.append(msg)
            for tc in tool_calls:
                fn = tc.get("function") or {}
                tname = str(fn.get("name") or "")
                raw_args = fn.get("arguments") or "{}"
                try:
                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    parsed_args = {}
                res = execute_agent_tool(db, company, fy, tname, parsed_args, ui_actions)
                tools_trace.append({"tool": tname, "args": parsed_args, "result": res})
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id") or f"call_{tname}",
                    "content": json.dumps(res, ensure_ascii=False)[:6000],
                })

    return "Analyse terminée avec les outils ci-dessus.", tools_trace, ui_actions


def _call_anthropic_loop(
    base_url: str,
    api_key: str,
    model: str,
    temperature: float,
    system_prompt: str,
    history: List[dict],
    user_message: str,
    db: Session,
    company: Optional[Company],
    fy: Optional[FiscalYear],
) -> tuple[str, List[dict], List[dict]]:
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    tools = [
        {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
        for t in AGENT_TOOL_SPECS
    ]
    messages: List[dict] = []
    for h in history[-10:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": str(h["content"])})
    messages.append({"role": "user", "content": user_message})

    tools_trace: List[dict] = []
    ui_actions: List[dict] = []

    endpoint = f"{base_url}/messages"
    with _http_client(endpoint, timeout=_llm_timeout(endpoint)) as client:
        for _step in range(5):
            r = client.post(
                endpoint,
                headers=headers,
                json={
                    "model": model,
                    "max_tokens": 2048,
                    "temperature": temperature,
                    "system": system_prompt,
                    "messages": messages,
                    "tools": tools,
                },
            )
            r.raise_for_status()
            data = r.json()
            blocks = data.get("content") or []
            tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
            if not tool_uses:
                text_parts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
                return _clean_llm_reply("\n".join(text_parts)), tools_trace, ui_actions

            messages.append({"role": "assistant", "content": blocks})
            tool_results = []
            for tu in tool_uses:
                tname = str(tu.get("name") or "")
                targs = tu.get("input") or {}
                res = execute_agent_tool(db, company, fy, tname, targs, ui_actions)
                tools_trace.append({"tool": tname, "args": targs, "result": res})
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tu.get("id"),
                    "content": json.dumps(res, ensure_ascii=False)[:6000],
                })
            messages.append({"role": "user", "content": tool_results})

    return "Analyse terminée.", tools_trace, ui_actions


def _call_gemini_loop(
    base_url: str,
    api_key: str,
    model: str,
    temperature: float,
    system_prompt: str,
    history: List[dict],
    user_message: str,
    db: Session,
    company: Optional[Company],
    fy: Optional[FiscalYear],
) -> tuple[str, List[dict], List[dict]]:
    def _clean_schema(s: dict) -> dict:
        out = dict(s)
        if "properties" in out:
            out["properties"] = {k: _clean_schema(v) for k, v in out["properties"].items()}
        if "items" in out and isinstance(out["items"], dict):
            out["items"] = _clean_schema(out["items"])
        return out

    decls = [
        {"name": t["name"], "description": t["description"], "parameters": _clean_schema(t["parameters"])}
        for t in AGENT_TOOL_SPECS
    ]
    contents: List[dict] = []
    for h in history[-10:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            contents.append({
                "role": "model" if h["role"] == "assistant" else "user",
                "parts": [{"text": str(h["content"])}],
            })
    contents.append({"role": "user", "parts": [{"text": user_message}]})

    tools_trace: List[dict] = []
    ui_actions: List[dict] = []
    clean_model = model.replace("models/", "")

    endpoint = f"{base_url}/models/{clean_model}:generateContent"
    with _http_client(endpoint, timeout=_llm_timeout(endpoint)) as client:
        for _step in range(5):
            r = client.post(
                endpoint,
                params={"key": api_key},
                json={
                    "system_instruction": {"parts": [{"text": system_prompt}]},
                    "contents": contents,
                    "tools": [{"functionDeclarations": decls}],
                    "generationConfig": {"temperature": temperature},
                },
            )
            r.raise_for_status()
            data = r.json()
            cand = (data.get("candidates") or [{}])[0]
            parts = (cand.get("content") or {}).get("parts") or []
            fcalls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not fcalls:
                texts = [p.get("text", "") for p in parts if "text" in p]
                return _clean_llm_reply("\n".join(texts)), tools_trace, ui_actions

            contents.append({"role": "model", "parts": parts})
            resp_parts = []
            for fc in fcalls:
                tname = str(fc.get("name") or "")
                targs = fc.get("args") or {}
                res = execute_agent_tool(db, company, fy, tname, targs, ui_actions)
                tools_trace.append({"tool": tname, "args": targs, "result": res})
                resp_parts.append({"functionResponse": {"name": tname, "response": {"result": res}}})
            contents.append({"role": "user", "parts": resp_parts})

    return "Analyse terminée.", tools_trace, ui_actions


def _run_builtin_deterministic_agent(
    db: Session,
    company: Optional[Company],
    fy: Optional[FiscalYear],
    user_message: str,
) -> tuple[str, List[dict], List[dict]]:
    """
    Mode Agent IA Intégré Autonome (zéro dépendance réseau) :
    route intelligemment la question sur les vrais outils ZLCompta et renvoie une synthèse chiffrée réelle.
    """
    low = (user_message or "").lower()
    tools_trace: List[dict] = []
    ui_actions: List[dict] = []

    def _call(name: str, args: dict = None) -> dict:
        res = execute_agent_tool(db, company, fy, name, args or {}, ui_actions)
        tools_trace.append({"tool": name, "args": args or {}, "result": res})
        return res

    def _eur(v: Any) -> str:
        try:
            return f"{float(v or 0.0):,.2f} €".replace(",", " ").replace(".", ",")
        except Exception:
            return str(v)

    lines: List[str] = []
    if any(k in low for k in ("anomalie", "bloquant", "alerte", "erreur", "clôture", "cloture", "contrôle")):
        rep = _call("get_anomalies")
        sev_map = {"BLOCKING": "BLOQUANT", "WARNING": "ALERTE", "INFO": "INFO"}
        lines.append(f"**Audit des anomalies ({company.name if company else 'Dossier'})** : **{rep.get('blocking_count', 0)} bloquante(s)** et **{rep.get('warning_count', 0)} alerte(s)**.")
        for it in (rep.get("items") or [])[:6]:
            sev_fr = sev_map.get(str(it.get("severity") or "").upper(), str(it.get("severity") or "INFO"))
            lines.append(f"- [{sev_fr}] **{it.get('title')}** — {it.get('detail', '')}")
    elif any(k in low for k in ("tva", "ca3", "cadrage", "collectée", "déductible")):
        tva = _call("get_tva_cadrage")
        lines.append(f"**Cadrage TVA ({fy.millesime if fy else ''})** :")
        lines.append(f"- CA HT (classe 7) : **{_eur(tva.get('ca_ht_70'))}**")
        lines.append(f"- TVA théorique : **{_eur(tva.get('tva_theorique_total'))}** | TVA collectée (4457) : **{_eur(tva.get('tva_collectee_total'))}** (écart : {_eur(tva.get('ecart_collectee'))})")
        lines.append(f"- TVA déductible (4456) : **{_eur(tva.get('tva_deductible_total'))}**")
        lines.append(f"- Solde CA3 à décaisser : **{_eur(tva.get('tva_a_decaisser_ca3'))}** (Crédit TVA : {_eur(tva.get('credit_tva_ca3'))})")
    elif any(k in low for k in ("lettrage", "lettrer")):
        res = _call("run_auto_lettrage")
        lines.append(f"**Lettrage automatique exécuté** : **{res.get('matched_pairs', 0)} paire(s)** lettrées ({res.get('matched_lines', 0)} lignes) pour un total de **{_eur(res.get('matched_amount'))}** ✓")
    elif any(k in low for k in ("banque", "trésorerie", "tresorerie", "suspens", "rapproch")):
        bk = _call("get_bank_status")
        lines.append(f"**Situation Bancaire** : **{bk.get('unreconciled_count', 0)} mouvement(s) en suspens**, {bk.get('rules_count', 0)} règle(s) active(s).")
        for a in bk.get("accounts") or []:
            lines.append(f"- {a['bank']} (`{a['iban']}`) : solde **{_eur(a['balance'])}**")
    elif any(k in low for k in ("portefeuille", "cabinet", "tous les dossiers")):
        pf = _call("get_portfolio_summary")
        lines.append(f"**Portefeuille Cabinet** : **{pf.get('companies_count', 0)} dossier(s)** actifs.")
        for d in (pf.get("dossiers") or [])[:8]:
            lines.append(f"- **{d['name']}** (`{d['siren']}`, {d['regime']}) — CA {_eur(d['ca_ht'])} | Résultat {_eur(d['resultat_net'])}")
    elif any(k in low for k in ("immo", "amortissement", "emprunt")):
        al = _call("get_assets_and_loans")
        lines.append(f"**Immobilisations & Emprunts** : **{al.get('assets_count', 0)} immobilisation(s)** et **{al.get('loans_count', 0)} emprunt(s)**.")
        for a in (al.get("assets") or [])[:5]:
            lines.append(f"- Immo `{a['account']}` : {a['name']} — {_eur(a['value'])} ({a['years']} ans)")
        for l in (al.get("loans") or [])[:5]:
            lines.append(f"- Emprunt {l['lender']} : {l['name']} — {_eur(l['principal'])} à {l['rate']} %")
    elif any(k in low for k in ("ged", "ocr", "facture", "pièce", "piece")):
        gd = _call("get_ged_documents")
        lines.append(f"**Documents GED / OCR** : **{gd.get('count', 0)} pièce(s)** récentes.")
        for d in (gd.get("documents") or [])[:6]:
            ttc_part = f" • TTC {_eur(d.get('ttc'))}" if d.get("ttc") else ""
            lines.append(f"- `{d['filename']}` — {d['status']} ({d.get('ocr_engine') or 'GED'}){ttc_part}")
    elif any(k in low for k in ("liasse", "is ", "impôt", "impot", "fiscal", "cerfa", "plaquette")):
        tx = _call("get_tax_and_liasse_summary")
        lines.append(f"**Synthèse Fiscale & Liasse (Millésime {tx.get('millesime')})** :")
        for f in (tx.get("forms_summary") or [])[:6]:
            lines.append(f"- **{f['code']}** — {f['title']}")
    elif any(k in low for k in ("balance", "compte")):
        m_acc = re.search(r"\b([1-7]\d{2,5})\b", low)
        if m_acc:
            gl = _call("get_account_ledger", {"account_num": m_acc.group(1)})
            lines.append(f"**Grand Livre compte `{m_acc.group(1)}`** : **{gl.get('count', 0)} mouvement(s)** trouvés.")
        else:
            bal = _call("get_trial_balance")
            lines.append(f"**Balance Générale** : **{bal.get('count', 0)} comptes** mouvementés.")
            for r in (bal.get("rows") or [])[:8]:
                lines.append(f"- `{r['account_num']}` {r['account_label']} : Solde **{_eur(r['solde'])}**")
    else:
        st = _call("get_financial_statements")
        an = _call("get_anomalies")
        lines.append(f"**Synthèse instantanée — {company.name if company else 'ZLCompta'} ({fy.millesime if fy else ''})** :")
        lines.append(f"- Total Bilan : **{_eur(st.get('total_actif'))}** | Capitaux propres : **{_eur(st.get('capitaux_propres'))}** | Trésorerie : **{_eur(st.get('tresorerie'))}**")
        lines.append(f"- Chiffre d'affaires HT : **{_eur(st.get('chiffre_affaires'))}** | EBE : **{_eur((st.get('sig') or {}).get('ebe'))}** | Résultat net : **{_eur(st.get('resultat_net'))}**")
        lines.append(f"- Anomalies : **{an.get('blocking_count', 0)} bloquante(s)** • **{an.get('warning_count', 0)} alerte(s)**")

    return "\n".join(lines), tools_trace, ui_actions


def run_ai_agent_turn(
    db: Session,
    company_id: Optional[int],
    fiscal_year_id: Optional[int],
    user_message: str,
    history: Optional[List[dict]] = None,
    active_page: str = "dashboard",
    model_override: Optional[str] = None,
) -> dict:
    """Exécute un tour complet de l'Agent IA (fournisseur Cloud/Local configuré + outils multi-modules + repli autonome)."""
    company = db.query(Company).filter(Company.id == company_id).first() if company_id else None
    fy = (
        db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id).first()
        if fiscal_year_id
        else (company.fiscal_years[0] if company and company.fiscal_years else None)
    )
    cfg = get_or_create_ai_config(db)
    pinfo = PROVIDERS_BY_ID.get(cfg.provider_type, AI_PROVIDERS_CATALOG[0])
    api_key = decrypt_secret(cfg.api_key_encrypted) if cfg.api_key_encrypted else ""
    base_url = (cfg.base_url or pinfo["default_base_url"]).strip().rstrip("/")
    model = (model_override or cfg.model_name or pinfo["fallback_models"][0]).strip()
    sys_prompt = _build_system_prompt(company, fy, active_page)
    hist = history or []

    # Si clé API requise mais absente, bascule proprement en mode autonome local avec les vrais outils
    if pinfo["requires_api_key"] and not api_key:
        fallback_reason = f"clé API {pinfo['name']} non renseignée"
        logger.warning("Agent IA fallback (%s): %s", cfg.provider_type, fallback_reason)
        reply, trace, ui_acts = _run_builtin_deterministic_agent(db, company, fy, user_message)
        return {
            "reply": reply,
            "provider_type": cfg.provider_type,
            "model_used": "zlcompta-local-agent",
            "mode": "BUILTIN_FALLBACK",
            "fallback_reason": fallback_reason,
            "tools_used": trace,
            "ui_actions": ui_acts,
        }

    try:
        effective_model = model
        if cfg.provider_type == "ollama":
            reply, trace, ui_acts, effective_model = _call_ollama_loop(
                base_url, api_key, model, float(cfg.temperature or 0.2), sys_prompt, hist, user_message, db, company, fy
            )
        elif cfg.provider_type == "anthropic":
            reply, trace, ui_acts = _call_anthropic_loop(
                base_url, api_key, model, float(cfg.temperature or 0.2), sys_prompt, hist, user_message, db, company, fy
            )
        elif cfg.provider_type == "gemini":
            reply, trace, ui_acts = _call_gemini_loop(
                base_url, api_key, model, float(cfg.temperature or 0.2), sys_prompt, hist, user_message, db, company, fy
            )
        else:
            reply, trace, ui_acts = _call_openai_compatible_loop(
                base_url, api_key, model, float(cfg.temperature or 0.2), sys_prompt, hist, user_message, db, company, fy, cfg.provider_type
            )
        return {
            "reply": reply,
            "provider_type": cfg.provider_type,
            "model_used": effective_model,
            "mode": "LIVE_LLM",
            "tools_used": trace,
            "ui_actions": ui_acts,
        }
    except Exception as exc:
        fallback_reason = f"{pinfo['name']} indisponible : {str(exc)[:90]}"
        logger.warning("Agent IA fallback (%s): %s", cfg.provider_type, fallback_reason)
        reply, trace, ui_acts = _run_builtin_deterministic_agent(db, company, fy, user_message)
        return {
            "reply": reply,
            "provider_type": cfg.provider_type,
            "model_used": "zlcompta-local-agent",
            "mode": "BUILTIN_FALLBACK",
            "fallback_reason": fallback_reason,
            "tools_used": trace,
            "ui_actions": ui_acts,
        }


def refine_invoice_ocr_with_ai(db: Session, raw_text: str, base_parsed: dict) -> Optional[dict]:
    """Si use_ai_for_ocr est activé, utilise le LLM connecté pour affiner l'extraction JSON d'une facture."""
    cfg = get_or_create_ai_config(db)
    if not cfg.use_ai_for_ocr:
        return None
    pinfo = PROVIDERS_BY_ID.get(cfg.provider_type, AI_PROVIDERS_CATALOG[0])
    api_key = decrypt_secret(cfg.api_key_encrypted) if cfg.api_key_encrypted else ""
    if pinfo["requires_api_key"] and not api_key:
        return None
    base_url = (cfg.base_url or pinfo["default_base_url"]).strip().rstrip("/")
    model = (cfg.model_name or pinfo["fallback_models"][0]).strip()

    prompt = (
        "Extrait uniquement un objet JSON strict (sans markdown) avec les clés : "
        "supplier_name, siren (9 chiffres), invoice_number, issue_date (YYYY-MM-DD), "
        "amount_ht (nombre), amount_tva (nombre), amount_ttc (nombre), tva_rate (nombre), suggested_account (6 chiffres PCG).\n"
        f"Texte OCR de la facture :\n{raw_text[:3000]}"
    )
    try:
        content = ""
        if cfg.provider_type == "gemini":
            r = httpx.post(
                f"{base_url}/models/{model.replace('models/', '')}:generateContent",
                params={"key": api_key},
                json={"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.0}},
                timeout=15.0,
            )
            r.raise_for_status()
            parts = ((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            content = "".join(p.get("text", "") for p in parts)
        elif cfg.provider_type == "anthropic":
            r = httpx.post(
                f"{base_url}/messages",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
                json={"model": model, "max_tokens": 500, "temperature": 0.0, "messages": [{"role": "user", "content": prompt}]},
                timeout=15.0,
            )
            r.raise_for_status()
            content = "".join(b.get("text", "") for b in (r.json().get("content") or []) if b.get("type") == "text")
        else:
            ep = f"{base_url}/v1/chat/completions" if cfg.provider_type == "ollama" and not base_url.endswith("/v1") else f"{base_url}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            with _http_client(ep, timeout=15.0) as client:
                r = client.post(
                    ep,
                    headers=headers,
                    json={"model": model, "temperature": 0.0, "messages": [{"role": "user", "content": prompt}]},
                )
            r.raise_for_status()
            content = str(((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "")

        m = re.search(r"\{.*\}", content, re.DOTALL)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        cleaned = {}
        for k in ("supplier_name", "invoice_number", "issue_date", "suggested_account"):
            if parsed.get(k):
                cleaned[k] = str(parsed[k]).strip()
        if parsed.get("siren"):
            dig = re.sub(r"\D", "", str(parsed["siren"]))
            if len(dig) == 9:
                cleaned["siren"] = dig
        for nk in ("amount_ht", "amount_tva", "amount_ttc", "tva_rate"):
            if isinstance(parsed.get(nk), (int, float)) and parsed[nk] >= 0:
                cleaned[nk] = round(float(parsed[nk]), 2)
        return cleaned or None
    except Exception:
        return None
