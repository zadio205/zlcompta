import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import StatementError
from .access import LocalAccessMiddleware, dev_origin_regex
from .actor import set_current_actor
from .auth.context import is_server_mode
from .auth.middleware import ServerAuthMiddleware
from .auth.service import prepare_first_start
from .database import (
    Base,
    NotANumber,
    SessionLocal,
    clear_unreadable_amounts,
    create_validated_num_index,
    engine,
    release_missing_entry_links,
)
from .routers import accounting, ai_agent, assets_tax_pdf, auth, banking, companies, crm_mzc, edi, edi_edificas, edi_gateway, innovations, mcp_admin, statements, system, v3_suite, veille
from .seed import seed_database
from .services.auto_backup import start_auto_backup
from .services.data_checkup import remove_empty_duplicates
from .services.ged_ocr import relink_moved_documents
from .services.storage import migrate_ged_to_dossier_layout
from .services.veille.scheduler import start_scheduler, stop_scheduler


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


def _run_lightweight_migrations():
    """Ajoute les colonnes récentes sur les bases SQLite déjà existantes sans perte de données."""
    from sqlalchemy import text

    with engine.connect() as conn:
        cols = [row[1] for row in conn.execute(text("PRAGMA table_info(local_users)")).fetchall()]
        if cols and "avatar_url" not in cols:
            conn.execute(text("ALTER TABLE local_users ADD COLUMN avatar_url TEXT DEFAULT ''"))
            conn.commit()
        credential_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(user_credentials)")).fetchall()]
        if credential_cols and "all_dossiers" not in credential_cols:
            # Les comptes créés avant les droits par dossier voyaient tout : ils gardent cet accès
            conn.execute(text("ALTER TABLE user_credentials ADD COLUMN all_dossiers BOOLEAN NOT NULL DEFAULT 1"))
            conn.commit()
        entry_line_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(entry_lines)")).fetchall()]
        if entry_line_cols:
            conn.execute(text("UPDATE entry_lines SET ecriture_let = '' WHERE ecriture_let IS NULL"))
            conn.execute(text("UPDATE entry_lines SET comp_aux_num = '' WHERE comp_aux_num IS NULL"))
            conn.execute(text("UPDATE entry_lines SET comp_aux_lib = '' WHERE comp_aux_lib IS NULL"))
            conn.execute(text("UPDATE entry_lines SET idevise = '' WHERE idevise IS NULL"))
            conn.commit()
        for table, col_name, col_def in (
            ("journal_entries", "origin_num", "VARCHAR(60) DEFAULT ''"),
            ("journal_entries", "origin_valid_date", "DATE"),
            ("bank_transactions", "bank_account", "VARCHAR(20) DEFAULT '512000'"),
        ):
            existing = [row[1] for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()]
            if existing and col_name not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}"))
        conn.commit()
        loan_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(loans)")).fetchall()]
        if loan_cols:
            for col_name, col_def in (
                ("account_bank", "VARCHAR(20) DEFAULT '512000'"),
                ("account_icne", "VARCHAR(20) DEFAULT '168840'"),
                ("journal_code", "VARCHAR(10) DEFAULT 'BQ'"),
                ("icne_journal_code", "VARCHAR(10) DEFAULT 'OD'"),
                ("custom_schedule_json", "TEXT DEFAULT ''"),
            ):
                if col_name not in loan_cols:
                    conn.execute(text(f"ALTER TABLE loans ADD COLUMN {col_name} {col_def}"))
            conn.commit()
        leasing_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(leasing_contracts)")).fetchall()]
        if leasing_cols:
            for col_name, col_def in (
                ("account_tva", "VARCHAR(20) DEFAULT '445660'"),
                ("account_counterparty", "VARCHAR(20) DEFAULT '401000'"),
                ("account_deposit", "VARCHAR(20) DEFAULT '275000'"),
                ("account_option_asset", "VARCHAR(20) DEFAULT '218200'"),
                ("tva_rate", "FLOAT DEFAULT 20.0"),
                ("journal_code", "VARCHAR(10) DEFAULT 'AC'"),
                ("custom_schedule_json", "TEXT DEFAULT ''"),
            ):
                if col_name not in leasing_cols:
                    conn.execute(text(f"ALTER TABLE leasing_contracts ADD COLUMN {col_name} {col_def}"))
            conn.commit()
        bank_conn_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(bank_connections)")).fetchall()]
        if bank_conn_cols:
            for col_name, col_def in (
                ("account_num", "VARCHAR(20) DEFAULT '512000'"),
                ("config_client_secret", "VARCHAR(200) DEFAULT ''"),
                ("access_token", "TEXT DEFAULT ''"),
                ("powens_account_id", "VARCHAR(80) DEFAULT ''"),
                ("redirect_uri", "VARCHAR(300) DEFAULT ''"),
            ):
                if col_name not in bank_conn_cols:
                    conn.execute(text(f"ALTER TABLE bank_connections ADD COLUMN {col_name} {col_def}"))
            conn.commit()


        if [row[1] for row in conn.execute(text("PRAGMA table_info(bank_connections)")).fetchall()]:
            # L'ancien secret par défaut est public (dépôt ouvert) : chaque connexion reçoit le sien
            conn.execute(
                text(
                    "UPDATE bank_connections SET webhook_secret = lower(hex(randomblob(32))) "
                    "WHERE webhook_secret IS NULL OR webhook_secret IN ('', 'zlcompta-local-hmac-secret')"
                )
            )
            conn.commit()
        create_validated_num_index(conn)
        release_missing_entry_links(conn)
        clear_unreadable_amounts(conn)
    with SessionLocal() as db:
        remove_empty_duplicates(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    _run_lightweight_migrations()
    db = SessionLocal()
    try:
        seed_database(db, seed_demo=_should_seed_demo())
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
    yield
    stop_scheduler()


app = FastAPI(
    title="ZLCompta API — Suite Comptable & Fiscale Française Nouvelle Génération",
    version="0.0.2",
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
    raise exc


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    set_current_actor(request.headers.get("X-ZL-Actor"), request.headers.get("X-ZL-Role"))
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if is_server_mode():
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return response


if is_server_mode():
    # Interface et API partagent la même adresse : la session remplace le filtre d'accès local.
    app.add_middleware(ServerAuthMiddleware)
    # Un grand livre de plusieurs Mo passe à quelques centaines de Ko sur le réseau du cabinet ou en 4G
    app.add_middleware(GZipMiddleware, minimum_size=2000, compresslevel=4)
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_origin_regex=dev_origin_regex(),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Ajouté en dernier, donc exécuté en premier
    app.add_middleware(LocalAccessMiddleware)


app.include_router(auth.router)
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
app.include_router(v3_suite.router)
app.include_router(crm_mzc.router)
app.include_router(ai_agent.router)
app.include_router(system.router)
app.include_router(mcp_admin.router)
app.include_router(veille.router)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "app": "ZLCompta",
        "version": "0.0.2",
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
        if full_path and str(candidate).startswith(str(_STATIC_DIR.resolve())) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(
            _STATIC_DIR / "index.html",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )
