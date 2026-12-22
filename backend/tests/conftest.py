"""Chaque lancement des tests utilise une base neuve et temporaire, jamais les données du poste."""
import atexit
import os
import shutil
import tempfile

if not os.environ.get("ZLCOMPTA_DATA_DIR"):
    _tmp_data_dir = tempfile.mkdtemp(prefix="zlcompta_tests_")
    os.environ["ZLCOMPTA_DATA_DIR"] = _tmp_data_dir
    atexit.register(shutil.rmtree, _tmp_data_dir, ignore_errors=True)
