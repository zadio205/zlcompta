"""
Fin de vie d'un dossier : archivage (lecture seule, masqué des listes), puis suppression définitive.

La suppression efface les données personnelles du dossier, mais la loi impose de conserver la comptabilité dix ans
(art. L123-22 du Code de commerce) : avant ce délai, elle demande une confirmation de plus. Une archive est toujours
écrite avant, et il ne reste ensuite qu'une ligne de registre : quel dossier, quand, par qui.
"""
import logging
import re
import shutil
from datetime import date, datetime
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import event, func, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from .. import database as _db_mod
from ..actor import current_actor_name
from ..database import guards_lifted, take_write_lock
from ..models import (
    AuditChainBlock,
    AuditChainHead,
    Company,
    DossierAccess,
    DossierDeletion,
    EdiTransmission,
    EntryLine,
    FiscalYear,
    GedDocument,
    JournalEntry,
    McpCallLog,
)
from .dossier_backup import _delete_company_rows, build_dossiers_backup_zip
from .paf import append_audit_block
from .storage import get_selection_backups_dir, resolve_ged_path

logger = logging.getLogger("zlcompta.dossiers")

RETENTION_YEARS = 10
ARCHIVED = "Ce dossier est archivé, donc en lecture seule. Désarchivez-le pour le modifier."
_READ_ONLY_ALLOWED = re.compile(r"/api/companies/\d+(/unarchive)?/?")
_DOSSIER_PATH = re.compile(r"/api/companies/(\d+)(/|$)")
# Traces et droits d'accès : tout le reste d'un dossier archivé est figé, y compris les tables ajoutées plus tard
_STILL_WRITTEN = (AuditChainBlock, AuditChainHead, DossierAccess, DossierDeletion, McpCallLog)
# Calculs et éditions demandés en POST : ils ne modifient rien
_READS_BY_POST = re.compile(r"/api/companies/\d+/(?!.*import).*(preview|pdf|export|simulate|download)[^/]*/?")


def _get(db: Session, company_id: int) -> Company:
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    return company


def archived_refusal(db: Session, method: str, path: str) -> str | None:
    """Motif de refus d'une modification dans un dossier archivé."""
    match = _DOSSIER_PATH.match(path)
    if method in ("GET", "HEAD", "OPTIONS") or not match or _READS_BY_POST.fullmatch(path):
        return None
    if _READ_ONLY_ALLOWED.fullmatch(path) and method in ("DELETE", "POST"):
        return None
    archived = db.execute(select(Company.archived_at).where(Company.id == int(match[1]))).scalar()
    return ARCHIVED if archived else None


def refuse_if_archived(db: Session, company_id: int) -> None:
    """À appeler avant un envoi à l'extérieur : le refus à l'enregistrement arriverait trop tard."""
    if db.execute(select(Company.archived_at).where(Company.id == company_id)).scalar():
        raise HTTPException(status_code=409, detail=ARCHIVED)


@event.listens_for(Session, "before_flush")
def _keep_archived_books(session, _context, _instances) -> None:
    """Même règle pour l'assistant IA, le serveur MCP et les routes qui reçoivent le dossier autrement que dans l'adresse."""
    if session.info.get("upkeep"):
        return
    touched, entries = set(), set()
    for obj in (*session.new, *(o for o in session.dirty if session.is_modified(o)), *session.deleted):
        if isinstance(obj, EntryLine):
            entries.add(obj.entry_id)  # vide pour une écriture nouvelle, déjà comptée
        elif isinstance(obj, Company):
            if not inspect(obj).attrs.archived_at.history.has_changes():  # archiver et désarchiver restent possibles
                touched.add(obj.id)
        elif isinstance(obj, EdiTransmission) and inspect(obj).persistent and obj not in session.deleted:
            continue  # la réponse de l'administration à une déclaration déjà envoyée doit être enregistrée
        elif not isinstance(obj, _STILL_WRITTEN):
            touched.add(getattr(obj, "company_id", None))
    touched.discard(None)
    entries.discard(None)
    if not touched and not entries:
        return
    conn = session.connection()
    archived = set(conn.execute(select(Company.id).where(Company.archived_at.is_not(None))).scalars())
    if not archived:
        return
    ids = sorted(entries)
    for i in range(0, len(ids), 500):
        touched.update(conn.execute(select(JournalEntry.company_id).where(JournalEntry.id.in_(ids[i : i + 500])).distinct()).scalars())
    if touched & archived:
        raise HTTPException(status_code=409, detail=ARCHIVED)


@event.listens_for(Company, "before_insert")
def _never_reuse_an_id(_mapper, conn, target) -> None:
    """SQLite redonne le numéro du dernier dossier supprimé : ses droits d'accès ou ses sauvegardes seraient hérités."""
    if target.id is None:
        gone = conn.execute(select(func.max(DossierDeletion.company_id))).scalar() or 0
        if gone > (conn.execute(select(func.max(Company.id))).scalar() or 0):
            target.id = gone + 1


def set_archived(db: Session, company_id: int, archived: bool) -> Company:
    company = _get(db, company_id)
    if bool(company.archived_at) == archived:
        return company
    company.archived_at = datetime.utcnow() if archived else None
    append_audit_block(db, company_id, "DOSSIER_ARCHIVE" if archived else "DOSSIER_DESARCHIVE", f"DOSSIER-{company_id}", {})
    db.commit()
    db.refresh(company)
    return company


def retention_end(db: Session, company_id: int) -> date | None:
    """Fin de la conservation obligatoire : dix ans après la clôture du dernier exercice mouvementé."""
    last = (
        db.query(func.max(FiscalYear.end_date))
        .join(JournalEntry, JournalEntry.fiscal_year_id == FiscalYear.id)
        .filter(FiscalYear.company_id == company_id)
        .scalar()
    )
    if last is None:
        return None
    try:
        return last.replace(year=last.year + RETENTION_YEARS)
    except ValueError:  # 29 février
        return last.replace(year=last.year + RETENTION_YEARS, day=28)


def _own_files(db: Session, company_id: int) -> list[Path]:
    """Pièces du dossier rangées ailleurs que dans son répertoire, si aucun autre dossier ne s'en sert."""
    data_dir = Path(_db_mod.DATA_DIR).resolve()

    def paths(condition):
        found = (resolve_ged_path(d.file_path, d.company_id) for d in db.query(GedDocument.file_path, GedDocument.company_id).filter(condition))
        return {p.resolve() for p in found if p}

    ours = paths(GedDocument.company_id == company_id)
    return sorted(p for p in ours - paths(GedDocument.company_id != company_id) if p.is_relative_to(data_dir)) if ours else []


def _wipe_free_space() -> bool:
    """SQLite garde les lignes effacées dans les espaces libres du fichier : le réécrire les fait disparaître."""
    try:
        with _db_mod.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("VACUUM")
            return conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)").first()[0] == 0
    except OperationalError as exc:
        logger.warning("Espaces libres non effacés, la base est utilisée : %s", exc)
        return False


def delete_dossier(db: Session, company_id: int, confirm_siren: str, accept_retention: bool, app_version: str = "") -> dict:
    company = _get(db, company_id)
    if not company.archived_at:
        raise HTTPException(status_code=409, detail="Archivez d'abord le dossier : la suppression est définitive.")
    if "".join(ch for ch in confirm_siren if ch.isdigit()) != company.siren:
        raise HTTPException(status_code=400, detail="Le SIREN saisi ne correspond pas à ce dossier. Rien n'a été supprimé.")
    keep_until = retention_end(db, company_id)
    if keep_until and keep_until > date.today() and not accept_retention:
        raise HTTPException(
            status_code=409,
            detail=f"La comptabilité de ce dossier doit être conservée jusqu'au {keep_until:%d/%m/%Y} (art. L123-22 du Code de commerce). "
            "Confirmez que vous la conservez ailleurs avant de la supprimer.",
        )
    siren, name = company.siren, company.name
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = get_selection_backups_dir() / f"zlcompta-dossier-supprime_{company_id}-{stamp}.zip"
    build_dossiers_backup_zip(db, [company_id], archive, app_version=app_version)

    take_write_lock(db, company_id)
    last = db.query(AuditChainBlock).filter_by(company_id=company_id).order_by(AuditChainBlock.block_index.desc()).first()
    files = _own_files(db, company_id)
    last_hash = last.block_hash if last else ""
    db.expunge_all()
    with guards_lifted(db):
        db.query(McpCallLog).filter(McpCallLog.company_id == company_id).delete(synchronize_session=False)
        _delete_company_rows(db, company_id)
        db.add(DossierDeletion(company_id=company_id, siren=siren, deleted_by=current_actor_name() or "", last_audit_hash=last_hash, archive_name=archive.name))
    db.commit()

    # Après l'enregistrement seulement : une erreur avant n'aurait effacé aucune pièce
    left = []
    for path in (*files, Path(_db_mod.DATA_DIR) / "dossiers" / f"dossier_{company_id}"):
        try:
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
        except OSError as exc:
            left.append(path.name)
            logger.error("Dossier %s supprimé, fichier resté sur le disque : %s (%s)", company_id, path, exc)
    db.close()
    wiped = _wipe_free_space()
    logger.info("Dossier %s supprimé, archive %s", company_id, archive.name)
    return {
        "status": "deleted",
        "name": name,
        "archive": archive.relative_to(Path(_db_mod.BACKUPS_DIR)).as_posix(),
        "files_left": left,
        "free_space_wiped": wiped,
        "message": f"Dossier {name} supprimé. Une archive est conservée dans vos sauvegardes : effacez-la, ainsi que les sauvegardes "
        "plus anciennes, si les données doivent disparaître complètement.",
    }
