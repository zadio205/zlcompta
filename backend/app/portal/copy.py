"""Copie cohérente de toutes les bases du portail, prise pendant que les cabinets travaillent (deploy/web/copie-externe.sh).

    python -m app.portal.copy prendre       /data -> /data/.copie
    python -m app.portal.copy verifier D    contrôle les bases copiées dans D/.copie
    python -m app.portal.copy ranger D      remet les bases copiées à leur place dans D
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

FOLDER = ".copie"


def live_databases(root: Path) -> list[Path]:
    """Bases en service : celle du portail et celle de chaque espace."""
    return [p for p in (root / "portail.db", *sorted(root.glob("cabinets/*/zlcompta.db"))) if p.is_file()]


def take(root: Path) -> int:
    target = root / FOLDER
    shutil.rmtree(target, ignore_errors=True)
    failed = 0
    for source in live_databases(root):
        copy = target / source.relative_to(root)
        copy.parent.mkdir(parents=True, exist_ok=True)
        try:
            with closing(sqlite3.connect(f"{source.as_uri()}?mode=rw", uri=True, timeout=60)) as src, closing(sqlite3.connect(copy)) as dst:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode = DELETE")
        except sqlite3.Error as exc:
            # Une base abîmée ne doit pas priver les autres cabinets de leur copie : le fichier est gardé tel quel
            print(f"Base illisible, copiée telle quelle : {source.relative_to(root)} ({exc})", file=sys.stderr)
            shutil.copyfile(source, copy)
            failed += 1
        owner = source.stat()
        if os.geteuid() == 0:
            os.chown(copy, owner.st_uid, owner.st_gid)
        os.chmod(copy, owner.st_mode & 0o777)
    os.chmod(target, 0o700)
    return failed


def check(root: Path) -> int:
    copies = live_databases(root / FOLDER)
    failed = 0
    if not (root / FOLDER / "portail.db").is_file():
        print("La base du portail manque dans la copie.", file=sys.stderr)
        failed += 1
    for copy in copies:
        try:
            with closing(sqlite3.connect(f"{copy.as_uri()}?mode=ro", uri=True)) as db:
                result = db.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.Error as exc:
            result = str(exc)
        if result != "ok":
            print(f"Base abîmée dans la copie : {copy.relative_to(root / FOLDER)} ({result})", file=sys.stderr)
            failed += 1
    print(f"{len(copies)} base(s) contrôlée(s), {failed} problème(s).")
    return failed


def put_back(root: Path) -> int:
    for copy in live_databases(root / FOLDER):
        target = root / copy.relative_to(root / FOLDER)
        for suffix in ("-wal", "-shm"):
            Path(f"{target}{suffix}").unlink(missing_ok=True)
        os.replace(copy, target)
    shutil.rmtree(root / FOLDER)
    return 0


def main(argv: list[str]) -> int:
    command, root = argv[0], Path(argv[1] if len(argv) > 1 else "/data").resolve()
    return 1 if {"prendre": take, "verifier": check, "ranger": put_back}[command](root) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
