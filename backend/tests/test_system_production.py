"""Tests des routes système de production (infos, sauvegarde .zip/.db, restauration, démo à la demande)."""
import io
import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def test_system_info_and_backups():
    with TestClient(app) as client:
        info = client.get("/api/system/info")
        assert info.status_code == 200
        data = info.json()
        assert data["app"] == "ZLCompta"
        package = Path(__file__).resolve().parents[2] / "frontend" / "package.json"
        assert data["version"] == json.loads(package.read_text(encoding="utf-8"))["version"]
        assert data["db_size_bytes"] > 0

        # Création d'un instantané local
        snap = client.post("/api/system/backup/create-local")
        assert snap.status_code == 200
        bkp_name = snap.json()["backup"]["filename"]
        assert bkp_name.endswith(".zip")

        # Téléchargement de l'instantané local
        dl_local = client.get(f"/api/system/backups/{bkp_name}")
        assert dl_local.status_code == 200
        assert zipfile.is_zipfile(io.BytesIO(dl_local.content))

        # Téléchargement direct ZIP (cohérent à chaud)
        dl_zip = client.get("/api/system/backup/download?format=zip")
        assert dl_zip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(dl_zip.content), "r") as zf:
            names = zf.namelist()
            assert "zlcompta.db" in names
            assert "manifest.json" in names

        # Téléchargement direct SQLite .db
        dl_db = client.get("/api/system/backup/download?format=db")
        assert dl_db.status_code == 200
        assert dl_db.content[:16] == b"SQLite format 3\x00"

        # Validation contre un fichier corrompu
        bad = client.post(
            "/api/system/backup/restore",
            files={"file": ("corrupted.db", b"not a sqlite file", "application/octet-stream")},
        )
        assert bad.status_code == 400

        # Restauration valide depuis l'archive ZIP générée
        restored = client.post(
            "/api/system/backup/restore",
            files={"file": ("backup.zip", dl_zip.content, "application/zip")},
        )
        assert restored.status_code == 200
        assert restored.json()["status"] == "restored"
        assert restored.json()["companies_count"] >= 1
