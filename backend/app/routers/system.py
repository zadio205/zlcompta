"""
Routes Système & Exploitation Production ZLCompta :
- Informations d'installation (version, dossier de données, taille base, sauvegardes)
- Chargement optionnel des dossiers de démonstration
- Sauvegarde à chaud SQLite (archive complète .zip avec GED + millésimes, ou export .db brut)
- Restauration sécurisée avec contrôle d'intégrité SQLite et instantané de sécurité automatique
- Réinitialisation en base vierge (avec sauvegarde préalable automatique)
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session

from ..auth.context import is_server_mode
from ..auth.service import reinstate_accounts, snapshot_accounts
from ..database import BACKUPS_DIR, DATA_DIR, DB_PATH, Base, SessionLocal, engine, get_db
from ..models import Company, GedDocument, JournalEntry
from ..seed import ensure_default_users, seed_demo_companies
from ..services.data_checkup import run_checkup
from ..services.edi.crypto import KEY_FILE as EDI_KEY_FILE
from ..services.ged_ocr import relink_moved_documents

APP_VERSION = "0.0.2"

router = APIRouter(prefix="/api/system", tags=["Système & Sauvegardes"])


def _safe_sqlite_snapshot(dest_path: Path) -> None:
    """Effectue une copie cohérente à chaud de la base SQLite (compatible WAL)."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(DB_PATH))
    dst_conn = sqlite3.connect(str(dest_path))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _build_backup_zip_to_path(zip_path: Path) -> dict:
    """Construit une archive ZIP complète (zlcompta.db cohérent + ged/ + millesimes/ + manifest.json)."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    ged_files = 0
    millesime_files = 0

    with tempfile.TemporaryDirectory(prefix="zlcompta_bkp_") as tmpdir:
        tmp_db = Path(tmpdir) / "zlcompta.db"
        _safe_sqlite_snapshot(tmp_db)

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.write(tmp_db, arcname="zlcompta.db")

            ged_dir = DATA_DIR / "ged"
            if ged_dir.is_dir():
                for f in ged_dir.rglob("*"):
                    if f.is_file():
                        zf.write(f, arcname=f"ged/{f.relative_to(ged_dir).as_posix()}")
                        ged_files += 1

            millesimes_dir = DATA_DIR / "millesimes"
            if millesimes_dir.is_dir():
                for f in millesimes_dir.rglob("*.json"):
                    if f.is_file():
                        zf.write(f, arcname=f"millesimes/{f.relative_to(millesimes_dir).as_posix()}")
                        millesime_files += 1

            # Sans cette clé, les mots de passe des partenaires EDI resteraient illisibles après restauration
            if EDI_KEY_FILE.is_file():
                zf.write(EDI_KEY_FILE, arcname=EDI_KEY_FILE.name)

            manifest = {
                "app": "ZLCompta",
                "version": APP_VERSION,
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "db_size_bytes": tmp_db.stat().st_size,
                "ged_files_count": ged_files,
                "millesime_files_count": millesime_files,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))

    return {
        "filename": zip_path.name,
        "path": str(zip_path),
        "size_bytes": zip_path.stat().st_size,
        "ged_files_count": ged_files,
        "millesime_files_count": millesime_files,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }


def create_local_snapshot(prefix: str = "zlcompta-backup") -> dict:
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    zip_path = BACKUPS_DIR / f"{prefix}-{stamp}.zip"
    # Écrite à côté puis renommée : une sauvegarde interrompue ne passe jamais pour complète
    partial = zip_path.with_suffix(".partiel")
    try:
        info = _build_backup_zip_to_path(partial)
        partial.replace(zip_path)
    finally:
        partial.unlink(missing_ok=True)
    info.update(filename=zip_path.name, path=str(zip_path))
    _rotate_backups()
    return info


def _rotate_backups() -> None:
    """Limite le nombre de sauvegardes faites par l'application. Celles de l'utilisateur ne sont jamais effacées."""
    by_age = sorted(BACKUPS_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for prefix, keep in (("zlcompta-auto-", 14), ("zlcompta-avant-", 30)):
        for old in [p for p in by_age if p.name.startswith(prefix)][keep:]:
            try:
                old.unlink()
            except OSError:
                pass


def _list_local_backups() -> list[dict]:
    if not BACKUPS_DIR.is_dir():
        return []
    files = sorted(BACKUPS_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for f in files:
        st = f.stat()
        out.append(
            {
                "filename": f.name,
                "size_bytes": st.st_size,
                "created_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            }
        )
    return out


def _validate_sqlite_file(db_file: Path) -> None:
    if not db_file.exists() or db_file.stat().st_size < 4096:
        raise HTTPException(status_code=400, detail="Le fichier SQLite est vide ou invalide.")
    header = db_file.read_bytes()[:16]
    if header != b"SQLite format 3\x00":
        raise HTTPException(status_code=400, detail="Format invalide : le fichier ne correspond pas à une base SQLite 3.")

    conn = sqlite3.connect(str(db_file))
    try:
        integrity = conn.execute("PRAGMA integrity_check;").fetchone()
        if not integrity or integrity[0] != "ok":
            raise HTTPException(status_code=400, detail=f"Base SQLite corrompue : {integrity}")
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        required = {"companies", "fiscal_years", "accounts", "journal_entries"}
        missing = required - tables
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"Cette base SQLite n'est pas une sauvegarde ZLCompta valide (tables manquantes : {', '.join(sorted(missing))}).",
            )
    finally:
        conn.close()


def _replace_database(source: Path | str) -> None:
    """Remplace le contenu de la base par celui de `source`, dans une seule transaction SQLite.

    Le fichier n'est jamais supprimé ni recopié à la main : le serveur MCP peut l'avoir ouvert dans un autre
    processus, et ses écritures seraient perdues ou mêlées à l'ancien journal WAL.
    """
    deadline = time.monotonic() + 15

    def give_up_if_locked(_status: int, _remaining: int, _total: int) -> None:
        if time.monotonic() > deadline:
            raise HTTPException(status_code=503, detail="La base est occupée par un autre programme : réessayez dans un instant.")

    engine.dispose()
    src_conn = sqlite3.connect(str(source))
    dst_conn = sqlite3.connect(str(DB_PATH))
    try:
        src_conn.backup(dst_conn, progress=give_up_if_locked)
    finally:
        dst_conn.close()
        src_conn.close()


@router.get("/info")
def system_info(db: Session = Depends(get_db)):
    companies_count = db.query(Company).count()
    entries_count = db.query(JournalEntry).count()
    ged_count = db.query(GedDocument).count()
    db_size = DB_PATH.stat().st_size if DB_PATH.exists() else 0

    ged_dir = DATA_DIR / "ged"
    ged_disk_bytes = sum(f.stat().st_size for f in ged_dir.rglob("*") if f.is_file()) if ged_dir.is_dir() else 0
    backups = _list_local_backups()

    return {
        "app": "ZLCompta",
        "version": APP_VERSION,
        "environment": os.environ.get("ZLCOMPTA_ENV", "development"),
        "data_dir": str(DATA_DIR),
        "db_path": str(DB_PATH),
        "backups_dir": str(BACKUPS_DIR),
        "db_size_bytes": db_size,
        "ged_disk_bytes": ged_disk_bytes,
        "companies_count": companies_count,
        "entries_count": entries_count,
        "ged_count": ged_count,
        "backups_count": len(backups),
        "last_backup": backups[0] if backups else None,
        "backups": backups[:15],
    }


@router.get("/data-checkup")
def get_data_checkup(db: Session = Depends(get_db)):
    """Données supposées par d'anciennes versions, à corriger ou à vérifier (aucune modification)."""
    return run_checkup(db)


@router.post("/data-checkup/clean")
def clean_data_checkup(db: Session = Depends(get_db)):
    safety_backup = create_local_snapshot(prefix="zlcompta-avant-correction")
    report = run_checkup(db, clean=True)
    return {**report, "safety_backup": safety_backup["filename"]}


@router.post("/seed-demo")
def trigger_seed_demo(db: Session = Depends(get_db)):
    created = seed_demo_companies(db)
    if not created:
        return {
            "status": "already_present",
            "message": "Les dossiers de démonstration sont déjà présents dans la base.",
            "created": [],
        }
    return {
        "status": "created",
        "message": f"{len(created)} dossier(s) de démonstration créé(s) avec succès.",
        "created": created,
    }


@router.get("/backups")
def list_backups():
    return {"backups_dir": str(BACKUPS_DIR), "backups": _list_local_backups()}


@router.post("/backup/create-local")
def create_local_backup():
    info = create_local_snapshot(prefix="zlcompta-manuel")
    return {"status": "ok", "backup": info, "backups": _list_local_backups()[:15]}


@router.get("/backups/{filename}")
def download_local_backup(filename: str):
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name.endswith(".zip"):
        raise HTTPException(status_code=400, detail="Nom de sauvegarde invalide.")
    target = (BACKUPS_DIR / safe_name).resolve()
    if not str(target).startswith(str(BACKUPS_DIR.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="Sauvegarde introuvable.")
    return FileResponse(
        path=target,
        media_type="application/zip",
        filename=safe_name,
    )


@router.get("/backup/download")
def download_backup(format: Literal["zip", "db"] = Query(default="zip")):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if format == "db":
        with tempfile.TemporaryDirectory(prefix="zlcompta_dl_") as tmpdir:
            tmp_db = Path(tmpdir) / f"zlcompta-{stamp}.db"
            _safe_sqlite_snapshot(tmp_db)
            data = tmp_db.read_bytes()
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.sqlite3",
            headers={"Content-Disposition": f'attachment; filename="zlcompta-{stamp}.db"'},
        )

    with tempfile.TemporaryDirectory(prefix="zlcompta_dl_") as tmpdir:
        tmp_zip = Path(tmpdir) / f"zlcompta-backup-{stamp}.zip"
        _build_backup_zip_to_path(tmp_zip)
        data = tmp_zip.read_bytes()
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="zlcompta-backup-{stamp}.zip"'},
    )


@router.post("/backup/restore")
async def restore_backup(file: UploadFile = File(...)):
    filename = (file.filename or "").lower()
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Fichier de sauvegarde vide.")

    with tempfile.TemporaryDirectory(prefix="zlcompta_restore_") as tmpdir:
        tmp_root = Path(tmpdir)
        extracted_db = tmp_root / "zlcompta.db"
        extracted_ged: Path | None = None
        extracted_millesimes: Path | None = None

        if filename.endswith(".zip") or zipfile.is_zipfile(io.BytesIO(raw)):
            try:
                with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                    names = zf.namelist()
                    if "zlcompta.db" not in names:
                        raise HTTPException(
                            status_code=400,
                            detail="Archive ZIP invalide : fichier zlcompta.db introuvable à la racine.",
                        )
                    for member in zf.infolist():
                        # Protection contre Zip Slip
                        member_path = (tmp_root / member.filename).resolve()
                        if not str(member_path).startswith(str(tmp_root.resolve())):
                            raise HTTPException(status_code=400, detail="Archive ZIP non sécurisée.")
                        if member.is_dir():
                            member_path.mkdir(parents=True, exist_ok=True)
                        else:
                            member_path.parent.mkdir(parents=True, exist_ok=True)
                            with zf.open(member) as src, open(member_path, "wb") as dst:
                                shutil.copyfileobj(src, dst)
            except zipfile.BadZipFile:
                raise HTTPException(status_code=400, detail="Archive ZIP corrompue.")

            if (tmp_root / "ged").is_dir():
                extracted_ged = tmp_root / "ged"
            if (tmp_root / "millesimes").is_dir():
                extracted_millesimes = tmp_root / "millesimes"
        else:
            extracted_db.write_bytes(raw)

        _validate_sqlite_file(extracted_db)

        # Sauvegarde de sécurité automatique avant écrasement
        safety_backup = create_local_snapshot(prefix="zlcompta-avant-restauration") if DB_PATH.exists() else None

        accounts = snapshot_accounts() if is_server_mode() else []

        _replace_database(extracted_db)

        extracted_key = tmp_root / EDI_KEY_FILE.name
        if extracted_key.is_file():
            shutil.copy2(extracted_key, EDI_KEY_FILE)
            try:
                os.chmod(EDI_KEY_FILE, 0o600)
            except OSError:
                pass

        if extracted_ged is not None:
            ged_target = DATA_DIR / "ged"
            if ged_target.exists():
                shutil.rmtree(ged_target)
            shutil.copytree(extracted_ged, ged_target)

        if extracted_millesimes is not None:
            mil_target = DATA_DIR / "millesimes"
            mil_target.mkdir(parents=True, exist_ok=True)
            for f in extracted_millesimes.rglob("*.json"):
                rel = f.relative_to(extracted_millesimes)
                dst = mil_target / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)

        from ..main import _run_lightweight_migrations

        Base.metadata.create_all(bind=engine)
        _run_lightweight_migrations()  # la sauvegarde peut venir d'une version plus ancienne
        db = SessionLocal()
        try:
            ensure_default_users(db)
            relink_moved_documents(db)  # ou d'un autre poste
            companies_count = db.query(Company).count()
        finally:
            db.close()
        if is_server_mode():
            reinstate_accounts(accounts)

    return {
        "status": "restored",
        "message": "Sauvegarde restaurée avec succès.",
        "companies_count": companies_count,
        "safety_backup": safety_backup["filename"] if safety_backup else None,
    }


@router.post("/reset")
def reset_database_clean():
    safety_backup = create_local_snapshot(prefix="zlcompta-avant-reset") if DB_PATH.exists() else None
    accounts = snapshot_accounts() if is_server_mode() else []

    _replace_database(":memory:")

    ged_dir = DATA_DIR / "ged"
    if ged_dir.is_dir():
        shutil.rmtree(ged_dir)
        ged_dir.mkdir(parents=True, exist_ok=True)

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        ensure_default_users(db)
    finally:
        db.close()
    if is_server_mode():
        reinstate_accounts(accounts)

    return {
        "status": "reset",
        "message": "Base réinitialisée à neuf (base vierge prête pour la production).",
        "safety_backup": safety_backup["filename"] if safety_backup else None,
    }
