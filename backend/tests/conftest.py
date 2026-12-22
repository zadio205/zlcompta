"""Isolation des tests : chaque session pytest travaille sur un dossier de données temporaire.

Sans cela, les tests écrivaient dans la base de développement (backend/data/zlcompta.db) : dossiers et
comptes de test s'y accumulaient, et une seconde exécution échouait (« Un dossier avec ce SIREN existe déjà »).

ZLCOMPTA_DATA_DIR doit être fixé avant le premier import de `app` (app.database lit la variable à l'import) ;
pytest importe ce fichier avant les modules de test. Les millésimes embarqués (backend/data/millesimes)
sont recopiés automatiquement dans ce dossier par app.millesimes.

Pour lancer exceptionnellement les tests sur un dossier précis : ZLCOMPTA_TEST_DATA_DIR=/chemin pytest
"""
import atexit
import os
import shutil
import tempfile

_dossier = os.environ.get("ZLCOMPTA_TEST_DATA_DIR", "").strip()
if not _dossier:
    _dossier = tempfile.mkdtemp(prefix="zlcompta-tests-")
    atexit.register(shutil.rmtree, _dossier, True)
os.environ["ZLCOMPTA_DATA_DIR"] = _dossier
