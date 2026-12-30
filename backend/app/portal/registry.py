"""Liste des cabinets et des entreprises invités. Aucune donnée comptable, aucun mot de passe, aucun lien d'invitation."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEMO = "demo"
_FIELDS = "slug, name, contact_name, email, hosting, usage, created_at, suspended_at, people, reported_at"

# Le cabinet choisit où sont ses données
ON_PORTAL = "PORTAIL"  # un espace à lui sur le portail
AT_CABINET = "CABINET"  # son propre serveur, qui n'envoie que la liste des personnes

# Ce que montre l'espace : la suite du cabinet, ou le CRM d'une TPE ou PME (mêmes valeurs que `services/usage.py`)
FOR_CABINET, FOR_BUSINESS = "CABINET", "ENTREPRISE"


class Registry:
    def __init__(self, path: Path):
        self.path = path
        with closing(self._open()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS cabinets (slug TEXT PRIMARY KEY, name TEXT NOT NULL, contact_name TEXT NOT NULL, "
                "email TEXT NOT NULL DEFAULT '', hosting TEXT NOT NULL, created_at TEXT NOT NULL, suspended_at TEXT, "
                "key_hash TEXT UNIQUE, people TEXT NOT NULL DEFAULT '[]', reported_at TEXT)"
            )
            if "usage" not in {c["name"] for c in db.execute("PRAGMA table_info(cabinets)")}:  # portail créé avant l'espace entreprise
                db.execute("ALTER TABLE cabinets ADD COLUMN usage TEXT NOT NULL DEFAULT 'CABINET'")

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def all(self) -> list[dict]:
        with closing(self._open()) as db:
            return [_out(r) for r in db.execute(f"SELECT {_FIELDS} FROM cabinets ORDER BY created_at, slug")]

    def get(self, slug: str) -> Optional[dict]:
        with closing(self._open()) as db:
            row = db.execute(f"SELECT {_FIELDS} FROM cabinets WHERE slug = ?", (slug,)).fetchone()
        return _out(row) if row else None

    def add(self, name: str, contact_name: str, email: str, hosting: str, usage: str = FOR_CABINET) -> dict:
        slug = "c" + secrets.token_hex(8)  # tiré au hasard : la liste des cabinets ne se devine pas
        with closing(self._open()) as db, db:
            db.execute(
                "INSERT INTO cabinets (slug, name, contact_name, email, hosting, usage, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (slug, name, contact_name, email, hosting, usage, _now()),
            )
        return self.get(slug)

    def set_contact(self, slug: str, contact_name: str, email: str) -> None:
        with closing(self._open()) as db, db:
            db.execute("UPDATE cabinets SET contact_name = ?, email = ? WHERE slug = ?", (contact_name, email, slug))

    def new_key(self, slug: str) -> str:
        """Clé de rattachement du serveur d'un cabinet. La précédente ne marche plus ; seule l'empreinte est gardée."""
        key = secrets.token_urlsafe(32)
        with closing(self._open()) as db, db:
            db.execute("UPDATE cabinets SET key_hash = ? WHERE slug = ?", (_hash(key), slug))
        return key

    def report(self, key: str, people: list[dict]) -> bool:
        with closing(self._open()) as db, db:
            return db.execute(
                "UPDATE cabinets SET people = ?, reported_at = ? WHERE key_hash = ? AND suspended_at IS NULL",
                (json.dumps(people, ensure_ascii=False), _now(), _hash(key)),
            ).rowcount == 1

    def suspend(self, slug: str, suspended: bool) -> None:
        with closing(self._open()) as db, db:
            db.execute("UPDATE cabinets SET suspended_at = ? WHERE slug = ?", (_now() if suspended else None, slug))


def _out(row: sqlite3.Row) -> dict:
    return {**dict(row), "people": json.loads(row["people"])}


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
