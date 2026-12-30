import errno
import json
import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError, StatementError
from . import client_door
from .access import LocalAccessMiddleware, dev_origin_regex
from .actor import set_current_actor
from .auth.context import is_business_space, is_hosted, is_server_mode
from .auth.middleware import ServerAuthMiddleware
from .auth.service import prepare_first_start
from .cabinet_link import CabinetLinkMiddleware
from .database import NotANumber, SessionLocal, upkeep
from .limits import BodyLimitMiddleware
from .migrations import SCHEMA_VERSION, open_database
from .outbound import refuse_private_addresses
from .page_policy import PAGE_POLICY, isolate_active_content
from .routers import accounting, ai_agent, annual_legal, assets_tax_pdf, auth, banking, client_space, companies, crm_entreprise, crm_mzc, edi, edi_edificas, edi_gateway, innovations, mcp_admin, payments, statements, subscriptions, system, third_party_returns, time_tracking, usage, v3_suite, veille
from .routers import client_codes, comptable, invitations
from .seed import seed_database
from .services import cabinet_sending
from .services import upkeep_alerts
from .services.auto_backup import start_auto_backup
from .services.dossier_lifecycle import archived_refusal
from .services.ged_ocr import relink_moved_documents
from .services.mailer import smtp_server
from .services.portal_report import start_reports
from .services.storage import migrate_ged_to_dossier_layout
from .services.veille.scheduler import start_scheduler, stop_scheduler

logger = logging.getLogger("zlcompta")


def _should_seed_demo() -> bool:
    explicit = os.environ.get("ZLCOMPTA_SEED_DEMO", "").strip().lower()
    if explicit in ("1", "true", "yes", "on"):
        return True
    if explicit in ("0", "false", "no", "off"):
        return False
    return os.environ.get("ZLCOMPTA_ENV", "development").strip().lower() != "production"


def _resolve_static_dir() -> Path | None:
    env_dir = os.environ.get("ZLCOMPTA_STATIC_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).expanduser().resolve()
        if p.is_dir() and (p / "index.html").is_file():
            return p
    if os.environ.get("ZLCOMPTA_SERVE_STATIC", "").strip().lower() in ("1", "true", "yes"):
        candidate = Path(__file__).resolve().parents[2] / "frontend" / "dist"
        if candidate.is_dir() and (candidate / "index.html").is_file():
            return candidate
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    if is_hosted():
        refuse_private_addresses(*smtp_server())
    open_database()
    db = SessionLocal()
    try:
        seed_database(db, seed_demo=_should_seed_demo())
        with upkeep(db):  # un dossier archivé ne doit pas empêcher le démarrage
            migrate_ged_to_dossier_layout(db)
            relink_moved_documents(db)
    finally:
        db.close()
    if is_server_mode():
        code = prepare_first_start()
        if code:
            print(f"\n  PREMIER DÉMARRAGE : code à saisir dans le navigateur : {code}\n", flush=True)
    start_auto_backup()
    start_scheduler()
    if is_server_mode():
        start_reports()
        upkeep_alerts.start_release_check()
    else:
        client_door.open_if_enabled(app)
    if is_business_space() or not is_server_mode():
        cabinet_sending.start()
    yield
    cabinet_sending.stop()
    client_door.close_door()
    stop_scheduler()


app = FastAPI(
    title="ZLCompta API — Suite Comptable & Fiscale Française Nouvelle Génération",
    version=system.APP_VERSION,
    description="PCG 2025 (ANC 2022-06), Millésimes 2024-2026, EDI-TDFC/TVA/PAIEMENT EDIFACT D00B, FEC 18 colonnes, Audit Benford, PAF SHA-256, Continuous Accounting, Dual-Ledger IFRS, Carbone/CARE & Factur-X.",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def refuse_invalid_request(_request: Request, exc: RequestValidationError):
    # La réponse par défaut reprend la valeur reçue et échoue si c'est NaN, qui n'existe pas en JSON
    detail = json.loads(json.dumps(jsonable_encoder(exc.errors())), parse_constant=str)
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(StatementError)
async def refuse_unreadable_amount(_request: Request, exc: StatementError):
    if isinstance(exc.orig, NotANumber):
        return JSONResponse(status_code=400, content={"detail": str(exc.orig)})
    if isinstance(exc, OperationalError) and "disk is full" in str(exc.orig).lower():
        return _disk_full()
    if isinstance(exc, OperationalError) and "locked" in str(exc.orig).lower():
        # Un autre poste enregistre depuis plus longtemps que l'attente permise : rien n'a été écrit, on peut recommencer
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "5"},
            content={"detail": "Une opération longue est en cours sur un autre poste. Rien n'a été enregistré : réessayez dans quelques secondes."},
        )
    if isinstance(exc, IntegrityError):
        reason = str(exc.orig)
        if reason.startswith("UNIQUE"):
            return JSONResponse(status_code=409, content={"detail": "Cet élément existe déjà. Rien n'a été enregistré."})
        if not reason.startswith(("FOREIGN KEY", "NOT NULL", "CHECK")):  # message d'une protection de la base
            return JSONResponse(status_code=409, content={"detail": f"Refusé : {reason}."})
    raise exc


def _disk_full() -> JSONResponse:
    return JSONResponse(status_code=507, content={"detail": "Le disque est plein : rien n'a été enregistré. Libérez de la place, puis réessayez."})


@app.exception_handler(OSError)
async def explain_full_disk(_request: Request, exc: OSError):
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        logger.error("Disque plein : %s", exc)
        return _disk_full()
    raise exc


@app.exception_handler(sqlite3.OperationalError)
async def explain_full_disk_for_backup(_request: Request, exc: sqlite3.OperationalError):
    """Les sauvegardes lisent la base sans SQLAlchemy."""
    if "disk is full" in str(exc):
        logger.error("Disque plein : %s", exc)
        return _disk_full()
    raise exc


app.add_middleware(BodyLimitMiddleware)


def _archived_refusal(method: str, path: str) -> str | None:
    if method in ("GET", "HEAD", "OPTIONS") or not path.startswith("/api/companies/"):
        return None
    with SessionLocal() as db:
        return archived_refusal(db, method, path)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    set_current_actor(request.headers.get("X-ZL-Actor"), request.headers.get("X-ZL-Role"))
    refusal = await run_in_threadpool(_archived_refusal, request.method, request.url.path)
    response = JSONResponse(status_code=409, content={"detail": refusal}) if refusal else await call_next(request)
    if request.url.path.startswith("/api/"):
        isolate_active_content(response.headers)  # une pièce déposée par un client ne doit pas agir sur les dossiers
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
    return response


if is_server_mode():
    # Interface et API partagent la même adresse : la session remplace le filtre d'accès local.
    app.add_middleware(ServerAuthMiddleware)
    # Un grand livre de plusieurs Mo passe à quelques centaines de Ko sur le réseau du cabinet ou en 4G
    app.add_middleware(GZipMiddleware, minimum_size=2000, compresslevel=4)
else:
    app.add_middleware(CabinetLinkMiddleware)  # poste d'un client relié à son cabinet
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_origin_regex=dev_origin_regex(),
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Form-Pages"],
    )
    # Ajouté en dernier, donc exécuté en premier
    app.add_middleware(LocalAccessMiddleware)


app.include_router(auth.router)
app.include_router(invitations.router)
app.include_router(invitations.portal)
app.include_router(client_space.router)
app.include_router(client_space.portal)
app.include_router(client_codes.router)
app.include_router(client_codes.link_router)
app.include_router(companies.router)
app.include_router(accounting.router)
app.include_router(statements.router)
app.include_router(edi.router)
app.include_router(edi.plaquette_router)
app.include_router(edi.millesimes_router)
app.include_router(edi_gateway.router)
app.include_router(edi_edificas.router)
app.include_router(innovations.router)
app.include_router(banking.router)
app.include_router(assets_tax_pdf.router)
app.include_router(annual_legal.router)
app.include_router(v3_suite.router)
app.include_router(crm_mzc.router)
app.include_router(usage.router)
app.include_router(crm_entreprise.router)
app.include_router(comptable.router)
app.include_router(time_tracking.router)
app.include_router(third_party_returns.router)
app.include_router(subscriptions.router)
app.include_router(payments.router)
app.include_router(ai_agent.router)
app.include_router(system.router)
app.include_router(mcp_admin.router)
app.include_router(veille.router)


@app.get("/api/health")
def health():
    """Répond « ok » seulement si la base se lit et correspond à cette version."""
    try:
        with SessionLocal() as db:
            version = db.execute(text("PRAGMA user_version")).scalar()
            db.execute(text("SELECT id FROM companies LIMIT 1")).first()
    except Exception:
        logger.exception("Base de données illisible")
        return JSONResponse(status_code=503, content={"status": "error", "app": "ZLCompta", "detail": "Base de données illisible."})
    if version != SCHEMA_VERSION:
        return JSONResponse(status_code=503, content={"status": "error", "app": "ZLCompta", "detail": "Base de données d'une autre version."})
    return {
        "status": "ok",
        "app": "ZLCompta",
        "version": system.APP_VERSION,
        "environment": os.environ.get("ZLCOMPTA_ENV", "development"),
        "standard": "PCG 2025 (ANC 2022-06)",
    }


_STATIC_DIR = _resolve_static_dir()
if _STATIC_DIR is not None:
    _assets_dir = _STATIC_DIR / "assets"
    if _assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="Endpoint introuvable")
        candidate = (_STATIC_DIR / full_path).resolve()
        if full_path and candidate.is_relative_to(_STATIC_DIR.resolve()) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(
            _STATIC_DIR / "index.html",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Content-Security-Policy": PAGE_POLICY},
        )
