"""Exporte le schéma OpenAPI de l'API FastAPI de ZLCompta (JSON sur la sortie standard).

Nécessite les dépendances du backend (backend/requirements.txt). La base SQLite est créée
dans un dossier temporaire pour ne jamais toucher aux données réelles.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

backend = Path(sys.argv[1]).resolve()
os.environ.setdefault("ZLCOMPTA_DATA_DIR", tempfile.mkdtemp(prefix="zlc-docs-"))
os.chdir(backend)
sys.path.insert(0, str(backend))

from app.main import app  # noqa: E402

print(json.dumps(app.openapi(), ensure_ascii=False))
