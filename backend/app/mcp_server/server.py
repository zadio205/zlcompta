"""Construction du serveur MCP ZLCompta (HTTP avec OAuth/Bearer, ou stdio)."""
from __future__ import annotations

import os
from typing import Optional
from urllib.parse import urlparse

from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

from ..database import SessionLocal
from ..migrations import open_database
from ..services.usage import ENTREPRISE, get_usage
from .oauth import ZlcOAuthProvider
from .security import ALL_SCOPES, Principal, find_active_token, parse_company_ids, set_stdio_principal
from .tools import register_prompts, register_tools
from .tools_entreprise import INSTRUCTIONS as BUSINESS_INSTRUCTIONS
from .tools_entreprise import KeptTools, register_business_prompts, register_business_tools

DEFAULT_PORT = 8765

INSTRUCTIONS = """Serveur MCP de ZLCompta, logiciel de comptabilité française (PCG 2025) pour cabinets d'expertise comptable.
Commencez toujours par lister_dossiers pour obtenir company_id et fiscal_year_id.
Montants en euros, dates au format AAAA-MM-JJ. Les identifiants ligne_id (lignes d'écriture) servent au lettrage et au pointage.
Règles : les écritures créées par l'IA restent en brouillard (OUVERTE) jusqu'à validation humaine ; utilisez simulation=true
avant saisir_ecriture et demandez confirmation à l'utilisateur avant toute modification. Toute action est tracée dans la piste d'audit."""


def public_url() -> str:
    port = int(os.environ.get("ZLCOMPTA_MCP_PORT", DEFAULT_PORT))
    return os.environ.get("ZLCOMPTA_MCP_PUBLIC_URL", f"http://localhost:{port}").rstrip("/")


def _transport_security(url: str) -> TransportSecuritySettings:
    parsed = urlparse(url)
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", "127.0.0.1", "localhost"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    if parsed.netloc:
        hosts.append(parsed.netloc)
        origins.append(f"{parsed.scheme}://{parsed.netloc}")
    extra = [h.strip() for h in os.environ.get("ZLCOMPTA_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    hosts.extend(extra)
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def _init_db() -> None:
    open_database()


def _is_business() -> bool:
    """Lu au démarrage : après un changement de version, l'assistant doit être relancé."""
    with SessionLocal() as db:
        return get_usage(db) == ENTREPRISE


def _register(mcp: MCPServer, business: bool) -> None:
    if business:
        register_tools(KeptTools(mcp))
        register_business_tools(mcp)
        register_business_prompts(mcp)
    else:
        register_tools(mcp)
        register_prompts(mcp)


def build_http_server(url: Optional[str] = None) -> tuple[MCPServer, ZlcOAuthProvider]:
    url = (url or public_url()).rstrip("/")
    provider = ZlcOAuthProvider(url)
    business = _is_business()
    mcp = MCPServer(
        name="zlcompta",
        title="ZLCompta",
        description="Comptabilité, révision, lettrage et rapprochement bancaire ZLCompta.",
        instructions=BUSINESS_INSTRUCTIONS if business else INSTRUCTIONS,
        version="1.0.0",
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=url,
            resource_server_url=f"{url}/mcp",
            client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=ALL_SCOPES, default_scopes=ALL_SCOPES),
            revocation_options=RevocationOptions(enabled=True),
            # Pas de required_scopes : sinon la métadonnée de ressource n'annoncerait que la lecture et les
            # assistants ne demanderaient que ce périmètre. Chaque outil contrôle lui-même son périmètre.
            validate_token_resource=False,  # les clés PAT ne sont pas liées à une ressource
        ),
    )
    _register(mcp, business)
    mcp.custom_route("/oauth/consent", methods=["GET", "POST"], include_in_schema=False)(provider.consent_page)

    @mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
    async def health(_: Request):
        return JSONResponse({"status": "ok", "service": "zlcompta-mcp", "mcp_endpoint": f"{url}/mcp"})

    return mcp, provider


def build_http_app(url: Optional[str] = None):
    _init_db()
    url = (url or public_url()).rstrip("/")
    mcp, _ = build_http_server(url)
    return mcp.streamable_http_app(streamable_http_path="/mcp", transport_security=_transport_security(url))


def build_stdio_server(token: str) -> MCPServer:
    """Mode stdio (Claude Desktop, Gemini CLI, Cursor…) : le jeton est vérifié une fois au démarrage."""
    _init_db()
    with SessionLocal() as db:
        tok = find_active_token(db, token, kinds=["PAT"])
        if not tok:
            raise SystemExit("ZLCOMPTA_MCP_TOKEN invalide, expiré ou révoqué. Créez une clé : python -m app.mcp_server token create …")
        set_stdio_principal(
            Principal(
                token_id=tok.id,
                actor_name=tok.actor_name,
                scopes=tok.scopes.split(),
                company_ids=parse_company_ids(tok.company_ids),
                client_id="stdio",
            )
        )
    business = _is_business()
    mcp = MCPServer(name="zlcompta", title="ZLCompta", instructions=BUSINESS_INSTRUCTIONS if business else INSTRUCTIONS, version="1.0.0")
    _register(mcp, business)
    return mcp
