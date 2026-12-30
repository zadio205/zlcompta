"""
Routes Système & Exploitation Production ZLCompta :
- Informations d'installation (version, dossier de données, classement par dossier_<id>, sauvegardes)
- Sauvegarde & restauration sélective par dossier(s) au choix (`dossiers/dossier_<id>/`)
- Chargement optionnel des dossiers de démonstration
- Sauvegarde à chaud SQLite cabinet complet (archive .zip avec dossiers/ + ged/ + millésimes, ou export .db brut)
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
from typing import Callable, List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from .. import client_door
from .. import database as _db_mod
from ..auth.context import is_server_mode
from ..auth.service import drop_client_access, reinstate_accounts, snapshot_accounts
from ..database import get_db, upkeep
from ..mcp_server.security import revoke_all_tokens
from ..migrations import SCHEMA_VERSION, open_database
from ..models import Company, GedDocument, JournalEntry
from ..seed import ensure_default_users, seed_demo_companies
from ..services.usage import refuse_demo_dossiers
from ..services import backup_vault, cabinet_sending, upkeep_alerts
from ..services.auto_backup import AUTO_BACKUP_PREFIX
from ..services.paf import adopt_foreign_chains
from ..services.data_checkup import run_checkup
from ..services.dossier_backup import (
    build_dossiers_backup_zip,
    inspect_backup_zip_manifest,
    restore_dossiers_backup_zip,
)
from ..services.edi.crypto import KEY_FILE as EDI_KEY_FILE
from ..services.ged_ocr import relink_moved_documents
from ..services.storage import (
    get_cabinet_backups_dir,
    get_dossier_backups_dir,
    get_dossier_disk_stats,
    get_selection_backups_dir,
    migrate_ged_to_dossier_layout,
)


def _app_version() -> str:
    """Numéro inscrit par le script de construction à côté des données livrées ; sinon, celui du code source (`backend/VERSION`)."""
    bundled = os.environ.get("ZLCOMPTA_BUNDLED_DATA_DIR", "")
    for path in (*((Path(bundled) / "VERSION", Path(bundled).parent / "VERSION") if bundled else ()), Path(__file__).parents[2] / "VERSION"):
        if path.is_file():
            return path.read_text(encoding="ascii").strip()
    return "0.0.0"


APP_VERSION = _app_version()

router = APIRouter(prefix="/api/system", tags=["Système & Sauvegardes"])


class DossiersBackupReq(BaseModel):
    company_ids: List[int]


def _data_dir() -> Path:
    return Path(_db_mod.DATA_DIR)


def _db_path() -> Path:
    return Path(_db_mod.DB_PATH)


def _backups_dir() -> Path:
    return Path(_db_mod.BACKUPS_DIR)


def _safe_sqlite_snapshot(dest_path: Path) -> None:
    """Effectue une copie cohérente à chaud de la base SQLite (compatible WAL)."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(_db_path()))
    dst_conn = sqlite3.connect(str(dest_path))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _build_backup_zip_to_path(zip_path: Path) -> dict:
    """Construit une archive ZIP cabinet complète (zlcompta.db + dossiers/ + ged/ résiduel + millesimes/ + manifest.json)."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    data_dir = _data_dir()
    ged_files = 0
    millesime_files = 0

    with tempfile.TemporaryDirectory(prefix="zlcompta_bkp_") as tmpdir:
        tmp_db = Path(tmpdir) / "zlcompta.db"
        _safe_sqlite_snapshot(tmp_db)

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.write(tmp_db, arcname="zlcompta.db")

            dossiers_dir = data_dir / "dossiers"
            if dossiers_dir.is_dir():
                for f in dossiers_dir.rglob("*"):
                    if f.is_file():
                        zf.write(f, arcname=f"dossiers/{f.relative_to(dossiers_dir).as_posix()}")
                        if "/ged/" in f"/{f.relative_to(dossiers_dir).as_posix()}":
                            ged_files += 1

            ged_dir = data_dir / "ged"
            if ged_dir.is_dir():
                for f in ged_dir.rglob("*"):
                    if f.is_file():
                        zf.write(f, arcname=f"ged/{f.relative_to(ged_dir).as_posix()}")
                        ged_files += 1

            millesimes_dir = data_dir / "millesimes"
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
                "scope": "cabinet",
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "db_size_bytes": tmp_db.stat().st_size,
                "ged_files_count": ged_files,
                "millesime_files_count": millesime_files,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))

    return {
        "filename": zip_path.name,
        "path": str(zip_path),
        "scope": "cabinet",
        "size_bytes": zip_path.stat().st_size,
        "ged_files_count": ged_files,
        "millesime_files_count": millesime_files,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }


def create_local_snapshot(prefix: str = "zlcompta-backup") -> dict:
    target_dir = _backups_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    zip_path = target_dir / f"{prefix}-{stamp}.zip"
    # Écrite à côté puis renommée : une sauvegarde interrompue ne passe jamais pour complète
    partial = zip_path.with_suffix(".partiel")
    try:
        info = _build_backup_zip_to_path(partial)
        partial.replace(zip_path)
    finally:
        partial.unlink(missing_ok=True)
    info["rel_path"] = zip_path.relative_to(_backups_dir()).as_posix()
    info.update(filename=zip_path.name, path=str(zip_path))
    return info


_create_local_snapshot = create_local_snapshot


def _prune_old_zips(directory: Path, keep: int = 30) -> None:
    if not directory.is_dir():
        return
    zips = sorted(directory.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in zips[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def _rotate_backups() -> None:
    """Limite le nombre de sauvegardes faites par l'application. Celles de l'utilisateur ne sont jamais effacées."""
    by_age = sorted(_backups_dir().glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for prefix, keep in (("zlcompta-auto-", 14), ("zlcompta-avant-", 30)):
        for old in [p for p in by_age if p.name.startswith(prefix)][keep:]:
            try:
                old.unlink()
            except OSError:
                pass


def _list_local_backups() -> list[dict]:
    root = _backups_dir()
    if not root.is_dir():
        return []
    files = sorted(
        (p for p in root.rglob("*.zip") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    out = []
    for f in files:
        st = f.stat()
        rel = f.relative_to(root).as_posix()
        meta = inspect_backup_zip_manifest(f)
        out.append(
            {
                "filename": f.name,
                "rel_path": rel,
                "scope": meta["scope"],
                "company_ids": meta["company_ids"],
                "dossier_labels": meta["dossier_labels"],
                "size_bytes": st.st_size,
                "created_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            }
        )
    return out


def _build_dossiers_storage_summary(db: Session) -> list[dict]:
    companies = db.query(Company).order_by(Company.id.asc()).all()
    items = []
    for c in companies:
        stats = get_dossier_disk_stats(c.id)
        entries_count = db.query(JournalEntry).filter(JournalEntry.company_id == c.id).count()
        ged_count = db.query(GedDocument).filter(GedDocument.company_id == c.id).count()
        bkp_dir = _backups_dir() / f"dossier_{c.id}"
        backups_count = len(list(bkp_dir.glob("*.zip"))) if bkp_dir.is_dir() else 0
        items.append(
            {
                "id": c.id,
                "name": c.name,
                "siren": c.siren,
                "folder": f"dossier_{c.id}",
                "relative_dir": stats["relative_dir"],
                "entries_count": entries_count,
                "ged_count": ged_count,
                "ged_files_count": stats["ged_files_count"],
                "ged_disk_bytes": stats["ged_disk_bytes"],
                "previews_disk_bytes": stats["previews_disk_bytes"],
                "backups_count": backups_count,
            }
        )
    return items


def _validate_sqlite_file(db_file: Path) -> None:
    """Refuse, avant de toucher à la base en place, un fichier qui n'est pas une base ZLCompta lisible."""
    try:
        _check_sqlite_file(db_file)
    except sqlite3.DatabaseError as exc:
        raise HTTPException(status_code=400, detail="Cette sauvegarde est abîmée : rien n'a été modifié. Choisissez-en une autre.") from exc


def _check_sqlite_file(db_file: Path) -> None:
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
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise HTTPException(
                status_code=400, detail="Cette sauvegarde vient d'une version plus récente de ZLCompta : installez-la avant de restaurer."
            )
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

    _db_mod.engine.dispose()
    src_conn = sqlite3.connect(str(source))
    dst_conn = sqlite3.connect(str(_db_path()))
    try:
        src_conn.backup(dst_conn, progress=give_up_if_locked)
    finally:
        dst_conn.close()
        src_conn.close()


def _parse_company_ids_param(raw: str) -> List[int]:
    ids: List[int] = []
    for part in (raw or "").split(","):
        token = part.strip()
        if not token:
            continue
        if not token.isdigit():
            raise HTTPException(status_code=400, detail=f"Identifiant de dossier invalide : {token}")
        ids.append(int(token))
    if not ids:
        raise HTTPException(status_code=400, detail="Veuillez indiquer au moins un dossier (company_ids).")
    return ids


def _dir_size_bytes(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    total = 0
    for f in directory.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


@router.get("/info")
def system_info(db: Session = Depends(get_db)):
    data_dir = _data_dir()
    db_path = _db_path()
    backups_dir = _backups_dir()
    companies_count = db.query(Company).count()
    entries_count = db.query(JournalEntry).count()
    ged_count = db.query(GedDocument).count()
    db_size = db_path.stat().st_size if db_path.exists() else 0

    ged_disk_bytes = _dir_size_bytes(data_dir / "dossiers") + _dir_size_bytes(data_dir / "ged")
    backups = _list_local_backups()
    dossiers = _build_dossiers_storage_summary(db)

    return {
        "app": "ZLCompta",
        "version": APP_VERSION,
        "environment": os.environ.get("ZLCOMPTA_ENV", "development"),
        "data_dir": str(data_dir),
        "dossiers_dir": str(data_dir / "dossiers"),
        "db_path": str(db_path),
        "backups_dir": str(backups_dir),
        "db_size_bytes": db_size,
        "ged_disk_bytes": ged_disk_bytes,
        "companies_count": companies_count,
        "entries_count": entries_count,
        "ged_count": ged_count,
        "backups_count": len(backups),
        "last_backup": backups[0] if backups else None,
        "backups": backups[:20],
        "external_backup": backup_vault.status(),
        "dossiers": dossiers,
    }


@router.get("/alerts")
def system_alerts():
    """Ce que l'administrateur doit savoir sans avoir à ouvrir la fenêtre des sauvegardes."""
    return {"alerts": upkeep_alerts.current()}


@router.get("/dossiers/storage")
def list_dossiers_storage(db: Session = Depends(get_db)):
    return {
        "dossiers_dir": str(_data_dir() / "dossiers"),
        "dossiers": _build_dossiers_storage_summary(db),
    }


@router.post("/dossiers/migrate-storage")
def trigger_migrate_dossiers_storage(db: Session = Depends(get_db)):
    with upkeep(db):
        res = migrate_ged_to_dossier_layout(db)
    return {
        "status": "ok",
        **res,
        "dossiers": _build_dossiers_storage_summary(db),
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
    refuse_demo_dossiers(db)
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
    return {"backups_dir": str(_backups_dir()), "backups": _list_local_backups()}


@router.post("/backup/create-local")
def create_local_backup():
    info = create_local_snapshot(prefix="zlcompta-manuel")
    return {"status": "ok", "backup": info, "backups": _list_local_backups()[:20]}


def _copy_out_now() -> dict:
    info = create_local_snapshot(prefix=AUTO_BACKUP_PREFIX)
    _rotate_backups()
    return backup_vault.copy_out(Path(info["path"]))


class ExternalBackupReq(BaseModel):
    folder: str
    passphrase: Optional[str] = None


@router.put("/backup/external")
def configure_external_backup(req: ExternalBackupReq):
    """Règle le dossier de copie et y dépose aussitôt une première sauvegarde chiffrée, relue après écriture."""
    try:
        backup_vault.configure(req.folder, req.passphrase)
        return _copy_out_now()
    except backup_vault.VaultError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/backup/external/run")
def run_external_backup():
    try:
        return _copy_out_now()
    except backup_vault.VaultError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/backup/external")
def disable_external_backup():
    """Arrête les copies. Celles déjà faites ne sont pas effacées."""
    backup_vault.disable()
    return backup_vault.status()


def _send_then_delete(filename: str, build: Callable[[Path], object], media_type: str) -> FileResponse:
    """Construit le fichier sur le disque, l'envoie par gros blocs sans le charger en mémoire, puis l'efface."""
    folder = tempfile.TemporaryDirectory(prefix="zlcompta_dl_")
    try:
        path = Path(folder.name) / filename
        build(path)
        return FileResponse(path, media_type=media_type, filename=filename, background=BackgroundTask(folder.cleanup))
    except BaseException:
        folder.cleanup()
        raise


@router.get("/backup/dossiers/download")
def download_dossiers_backup(
    company_ids: str = Query(..., description="Liste d'IDs de dossiers séparés par des virgules (ex: 1,2)"),
    db: Session = Depends(get_db),
):
    ids = _parse_company_ids_param(company_ids)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = f"zlcompta-dossier_{ids[0]}" if len(ids) == 1 else f"zlcompta-selection-{len(ids)}-dossiers"
    zip_name = f"{prefix}-{stamp}.zip"

    return _send_then_delete(zip_name, lambda path: build_dossiers_backup_zip(db, ids, path, app_version=APP_VERSION), "application/zip")


@router.post("/backup/dossiers/create-local")
def create_dossiers_local_backup(req: DossiersBackupReq, db: Session = Depends(get_db)):
    ids = sorted({int(x) for x in (req.company_ids or [])})
    if not ids:
        raise HTTPException(status_code=400, detail="Veuillez sélectionner au moins un dossier.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if len(ids) == 1:
        target_dir = get_dossier_backups_dir(ids[0])
        zip_name = f"zlcompta-dossier_{ids[0]}-{stamp}.zip"
    else:
        target_dir = get_selection_backups_dir()
        zip_name = f"zlcompta-selection-{len(ids)}-dossiers-{stamp}.zip"

    zip_path = target_dir / zip_name
    info = build_dossiers_backup_zip(db, ids, zip_path, app_version=APP_VERSION)
    info["rel_path"] = zip_path.relative_to(_backups_dir()).as_posix()
    _prune_old_zips(target_dir, keep=30)
    return {"status": "ok", "backup": info, "backups": _list_local_backups()[:20]}


@router.post("/backup/dossiers/restore")
async def restore_dossiers_backup(
    file: UploadFile = File(...),
    company_ids: Optional[str] = Query(default=None, description="Filtre optionnel d'IDs à restaurer depuis l'archive"),
    db: Session = Depends(get_db),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Fichier de sauvegarde vide.")
    filter_ids = _parse_company_ids_param(company_ids) if company_ids else None

    safety_backup = _create_local_snapshot(prefix="zlcompta-avant-restauration-dossier") if _db_path().exists() else None
    result = restore_dossiers_backup_zip(db, raw, selected_company_ids=filter_ids)
    labels = ", ".join(f"dossier_{d['id']} ({d['name']})" for d in result["restored_dossiers"])
    result["message"] = f"{result['restored_count']} dossier(s) restauré(s) sans modifier les autres : {labels}."
    result["safety_backup"] = safety_backup["filename"] if safety_backup else None
    return result


@router.get("/backups/{backup_path:path}")
def download_local_backup(backup_path: str):
    if not backup_path or not backup_path.endswith(".zip") or ".." in Path(backup_path).parts:
        raise HTTPException(status_code=400, detail="Nom de sauvegarde invalide.")
    root = _backups_dir().resolve()
    target = (root / backup_path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status_code=404, detail="Sauvegarde introuvable.")
    return FileResponse(
        path=target,
        media_type="application/zip",
        filename=target.name,
    )


@router.get("/backup/download")
def download_backup(format: Literal["zip", "db"] = Query(default="zip")):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if format == "db":
        return _send_then_delete(f"zlcompta-{stamp}.db", _safe_sqlite_snapshot, "application/vnd.sqlite3")
    return _send_then_delete(f"zlcompta-cabinet-{stamp}.zip", _build_backup_zip_to_path, "application/zip")


def _open_vault(raw: bytes, passphrase: str) -> bytes:
    if not passphrase:
        raise HTTPException(status_code=400, detail="Sauvegarde chiffrée : saisissez la phrase de passe choisie lors du réglage.")
    with tempfile.TemporaryDirectory(prefix="zlcompta_dechiffre_") as tmp:
        source, target = Path(tmp) / "s.zlbak", Path(tmp) / "s.zip"
        source.write_bytes(raw)
        try:
            backup_vault.decrypt_file(source, target, passphrase)
        except backup_vault.VaultError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return target.read_bytes()


@router.post("/backup/restore")
async def restore_backup(file: UploadFile = File(...), passphrase: str = Form(default=""), db: Session = Depends(get_db)):
    filename = (file.filename or "").lower()
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Fichier de sauvegarde vide.")
    if backup_vault.is_vault(raw):
        raw, filename = _open_vault(raw, passphrase), "sauvegarde.zip"

    # Auto-détection d'une archive sélective par dossier(s) (scope == "dossiers")
    if filename.endswith(".zip") or zipfile.is_zipfile(io.BytesIO(raw)):
        try:
            with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                if "manifest.json" in zf.namelist():
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    if manifest.get("scope") == "dossiers":
                        safety_backup = (
                            _create_local_snapshot(prefix="zlcompta-avant-restauration-dossier")
                            if _db_path().exists()
                            else None
                        )
                        result = restore_dossiers_backup_zip(db, raw)
                        labels = ", ".join(f"dossier_{d['id']} ({d['name']})" for d in result["restored_dossiers"])
                        result["message"] = (
                            f"{result['restored_count']} dossier(s) restauré(s) sans modifier les autres : {labels}."
                        )
                        result["safety_backup"] = safety_backup["filename"] if safety_backup else None
                        return result
        except (zipfile.BadZipFile, ValueError, KeyError):
            pass  # pas une archive par dossier : la suite dit ce qui ne va pas

    data_dir = _data_dir()
    db_path = _db_path()

    with client_door.paused(), cabinet_sending.paused(), tempfile.TemporaryDirectory(prefix="zlcompta_restore_") as tmpdir:
        tmp_root = Path(tmpdir)
        extracted_db = tmp_root / "zlcompta.db"
        extracted_dossiers: Path | None = None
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
                        if not member_path.is_relative_to(tmp_root.resolve()):
                            raise HTTPException(status_code=400, detail="Archive ZIP non sécurisée.")
                        if member.is_dir():
                            member_path.mkdir(parents=True, exist_ok=True)
                        else:
                            member_path.parent.mkdir(parents=True, exist_ok=True)
                            with zf.open(member) as src, open(member_path, "wb") as dst:
                                shutil.copyfileobj(src, dst)
            except zipfile.BadZipFile:
                raise HTTPException(status_code=400, detail="Archive ZIP corrompue.")

            if (tmp_root / "dossiers").is_dir():
                extracted_dossiers = tmp_root / "dossiers"
            if (tmp_root / "ged").is_dir():
                extracted_ged = tmp_root / "ged"
            if (tmp_root / "millesimes").is_dir():
                extracted_millesimes = tmp_root / "millesimes"
        else:
            extracted_db.write_bytes(raw)

        _validate_sqlite_file(extracted_db)

        # Sauvegarde de sécurité automatique avant écrasement cabinet complet
        safety_backup = create_local_snapshot(prefix="zlcompta-avant-restauration") if db_path.exists() else None
        accounts = snapshot_accounts() if is_server_mode() else []

        _replace_database(extracted_db)

        if extracted_dossiers is not None:
            dossiers_target = data_dir / "dossiers"
            if dossiers_target.exists():
                shutil.rmtree(dossiers_target)
            shutil.copytree(extracted_dossiers, dossiers_target)

        extracted_key = tmp_root / EDI_KEY_FILE.name
        if extracted_key.is_file():
            shutil.copy2(extracted_key, EDI_KEY_FILE)
            try:
                os.chmod(EDI_KEY_FILE, 0o600)
            except OSError:
                pass

        if extracted_ged is not None:
            ged_target = data_dir / "ged"
            if ged_target.exists():
                shutil.rmtree(ged_target)
            shutil.copytree(extracted_ged, ged_target)

        if extracted_millesimes is not None:
            mil_target = data_dir / "millesimes"
            mil_target.mkdir(parents=True, exist_ok=True)
            for f in extracted_millesimes.rglob("*.json"):
                rel = f.relative_to(extracted_millesimes)
                dst = mil_target / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)

        open_database()  # la sauvegarde peut venir d'une version plus ancienne
        fresh_db = _db_mod.SessionLocal()
        try:
            ensure_default_users(fresh_db)
            with upkeep(fresh_db):  # dossiers archivés compris
                relink_moved_documents(fresh_db)  # ou d'un autre poste
                adopt_foreign_chains(fresh_db)
                migrate_ged_to_dossier_layout(fresh_db)
            companies_count = fresh_db.query(Company).count()
            revoked_keys = revoke_all_tokens(fresh_db)
            if not is_server_mode():
                drop_client_access(fresh_db)
        finally:
            fresh_db.close()
        if is_server_mode():
            reinstate_accounts(accounts)

    return {
        "status": "restored",
        "scope": "cabinet",
        "message": "Sauvegarde cabinet complète restaurée avec succès."
        + (" Par sécurité, les clés des assistants IA sont révoquées : créez-en de nouvelles." if revoked_keys else ""),
        "companies_count": companies_count,
        "safety_backup": safety_backup["filename"] if safety_backup else None,
    }


@router.post("/reset")
def reset_database_clean():
    data_dir = _data_dir()
    db_path = _db_path()
    safety_backup = create_local_snapshot(prefix="zlcompta-avant-reset") if db_path.exists() else None
    accounts = snapshot_accounts() if is_server_mode() else []

    _replace_database(":memory:")

    for sub in ("dossiers", "ged"):
        sub_dir = data_dir / sub
        if sub_dir.is_dir():
            shutil.rmtree(sub_dir)
        sub_dir.mkdir(parents=True, exist_ok=True)

    open_database()
    db = _db_mod.SessionLocal()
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
