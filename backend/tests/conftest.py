"""Isolation des tests : chaque lancement travaille sur une base neuve et temporaire, jamais les données du poste."""
import atexit
import os
import shutil
import tempfile

# Imposé même si la variable existe déjà : la base est effacée entre les fichiers de tests
_tmp_data_dir = tempfile.mkdtemp(prefix="zlcompta_tests_")
os.environ["ZLCOMPTA_DATA_DIR"] = _tmp_data_dir
os.environ["ZLCOMPTA_ALLOWED_HOSTS"] = "testserver"
os.environ["ZLCOMPTA_AUTO_BACKUP"] = "0"
os.environ["ZLCOMPTA_VEILLE_AUTO"] = "0"
atexit.register(shutil.rmtree, _tmp_data_dir, ignore_errors=True)

import pytest  # noqa: E402  (après le choix du dossier de données)


@pytest.fixture(scope="module", autouse=True)
def fresh_database():
    """Base neuve pour chaque fichier de tests : leur ordre n'a plus d'importance."""
    import app.models  # noqa: F401  (déclare les tables, même si le fichier de tests est lancé seul)
    from app.database import DB_PATH, Base, engine

    engine.dispose()
    for suffix in ("", "-wal", "-shm"):
        DB_PATH.with_name(DB_PATH.name + suffix).unlink(missing_ok=True)
    Base.metadata.create_all(bind=engine)
    yield
