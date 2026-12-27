"""
Service centralisé de classement physique par dossier client (`dossiers/dossier_<company_id>/`).

Arborescence cible sous `DATA_DIR` :
- `dossiers/dossier_<id>/ged/`       : pièces justificatives GED du dossier
- `dossiers/dossier_<id>/previews/`  : cache d'aperçus PNG PDF par document (`doc_<doc_id>/`)
- `backups/dossier_<id>/`            : instantanés locaux dédiés à ce dossier
- `backups/selection/`               : instantanés multi-dossiers
- `backups/cabinet/`                 : instantanés cabinet complets
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from .. import database as _db_mod
from ..auth.context import is_hosted
from ..models import GedDocument

DOSSIERS_DIR = _db_mod.DOSSIERS_DIR


def _data_dir() -> Path:
    return Path(_db_mod.DATA_DIR)


def _backups_dir() -> Path:
    return Path(_db_mod.BACKUPS_DIR)


def get_dossiers_root() -> Path:
    root = _data_dir() / "dossiers"
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_dossier_dir(company_id: int) -> Path:
    d = get_dossiers_root() / f"dossier_{int(company_id)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_dossier_ged_dir(company_id: int) -> Path:
    d = get_dossier_dir(company_id) / "ged"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_dossier_previews_dir(company_id: int, doc_id: Optional[int] = None) -> Path:
    base = get_dossier_dir(company_id) / "previews"
    target = base / f"doc_{int(doc_id)}" if doc_id is not None else base
    target.mkdir(parents=True, exist_ok=True)
    return target


def get_dossier_backups_dir(company_id: int) -> Path:
    d = _backups_dir() / f"dossier_{int(company_id)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_selection_backups_dir() -> Path:
    d = _backups_dir() / "selection"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_cabinet_backups_dir() -> Path:
    d = _backups_dir() / "cabinet"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _may_read(path: Path) -> bool:
    """Sur le portail web, une sauvegarde restaurée peut citer n'importe quel chemin : jamais celui d'un autre cabinet."""
    return not is_hosted() or path.resolve().is_relative_to(_data_dir().resolve() / "dossiers") or path.resolve().is_relative_to(_data_dir().resolve() / "ged")


def resolve_ged_path(file_path: Optional[str], company_id: Optional[int] = None) -> Optional[Path]:
    """Résout le chemin disque d'une pièce GED (absolu, relatif à DATA_DIR, ou déplacé/restauré)."""
    raw = str(file_path or "").strip()
    if not raw:
        return None

    data_dir = _data_dir()
    p = Path(raw)
    if p.is_file() and _may_read(p):
        return p

    if not p.is_absolute():
        rel_candidate = data_dir / p
        if rel_candidate.is_file() and _may_read(rel_candidate):
            return rel_candidate

    name = p.name
    if not name:
        return None

    candidates: list[Path] = []
    if company_id is not None:
        cid = int(company_id)
        candidates.append(data_dir / "dossiers" / f"dossier_{cid}" / "ged" / name)
        candidates.append(data_dir / "ged" / str(cid) / name)
    candidates.append(data_dir / "ged" / name)

    for cand in candidates:
        if cand.is_file():
            return cand

    return None


def _unique_dest_path(target_dir: Path, filename: str) -> Path:
    candidate = target_dir / filename
    if not candidate.exists():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    idx = 2
    while True:
        alt = target_dir / f"{stem}_{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


def _cleanup_empty_dirs(root: Path) -> None:
    if not root.is_dir():
        return
    # Parcours du plus profond au plus proche de root (sans supprimer root lui-même)
    subdirs = sorted([p for p in root.rglob("*") if p.is_dir()], key=lambda p: len(p.parts), reverse=True)
    for d in subdirs:
        try:
            if not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass


def migrate_ged_to_dossier_layout(db: Session) -> dict:
    """Migre de manière idempotente et sans perte toutes les pièces GED vers `dossiers/dossier_<id>/ged/`."""
    data_dir = _data_dir().resolve()
    legacy_ged_root = (data_dir / "ged").resolve()

    docs = db.query(GedDocument).order_by(GedDocument.id.asc()).all()
    migrated = 0
    already_organized = 0
    missing = 0
    dirty = False

    for doc in docs:
        target_dir = get_dossier_ged_dir(doc.company_id).resolve()
        current_raw = str(doc.file_path or "").strip()

        if current_raw:
            cur_p = Path(current_raw)
            try:
                if cur_p.is_file() and cur_p.resolve().is_relative_to(target_dir):
                    # Normalise en chemin absolu résolu si besoin
                    resolved_str = str(cur_p.resolve())
                    if doc.file_path != resolved_str:
                        doc.file_path = resolved_str
                        dirty = True
                    already_organized += 1
                    continue
            except OSError:
                pass

        src = resolve_ged_path(current_raw, doc.company_id)
        if not src or not src.is_file():
            missing += 1
            continue

        src_resolved = src.resolve()
        if src_resolved.is_relative_to(target_dir):
            doc.file_path = str(src_resolved)
            dirty = True
            already_organized += 1
            continue

        dest = _unique_dest_path(target_dir, src_resolved.name)
        try:
            in_legacy_ged = src_resolved.is_relative_to(legacy_ged_root)
        except Exception:
            in_legacy_ged = False

        if in_legacy_ged:
            shutil.move(str(src_resolved), str(dest))
            # Déplace aussi un éventuel cache d'aperçu legacy
            legacy_preview = legacy_ged_root / "_previews" / f"doc_{doc.id}"
            if legacy_preview.is_dir():
                new_preview_dir = get_dossier_dir(doc.company_id) / "previews" / f"doc_{doc.id}"
                if not new_preview_dir.exists():
                    new_preview_dir.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(legacy_preview), str(new_preview_dir))
                else:
                    shutil.rmtree(legacy_preview, ignore_errors=True)
        else:
            shutil.copy2(str(src_resolved), str(dest))

        doc.file_path = str(dest.resolve())
        dirty = True
        migrated += 1

    if dirty:
        db.commit()

    _cleanup_empty_dirs(legacy_ged_root)
    return {
        "migrated": migrated,
        "already_organized": already_organized,
        "missing": missing,
    }


def get_dossier_disk_stats(company_id: int) -> dict:
    """Retourne les statistiques disque du répertoire `dossiers/dossier_<id>/`."""
    cid = int(company_id)
    dossier_dir = _data_dir() / "dossiers" / f"dossier_{cid}"
    ged_dir = dossier_dir / "ged"
    previews_dir = dossier_dir / "previews"

    ged_files_count = 0
    ged_disk_bytes = 0
    if ged_dir.is_dir():
        for f in ged_dir.rglob("*"):
            if f.is_file():
                ged_files_count += 1
                try:
                    ged_disk_bytes += f.stat().st_size
                except OSError:
                    pass

    previews_disk_bytes = 0
    if previews_dir.is_dir():
        for f in previews_dir.rglob("*"):
            if f.is_file():
                try:
                    previews_disk_bytes += f.stat().st_size
                except OSError:
                    pass

    return {
        "relative_dir": f"dossiers/dossier_{cid}",
        "absolute_dir": str(dossier_dir),
        "ged_files_count": ged_files_count,
        "ged_disk_bytes": ged_disk_bytes,
        "previews_disk_bytes": previews_disk_bytes,
    }
