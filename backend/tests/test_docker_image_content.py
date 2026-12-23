"""L'image du serveur se construit depuis un poste qui contient des dossiers clients : aucun ne doit y entrer.

Règles de Docker rejouées ici ; l'image réelle est contrôlée par .github/workflows/serveur.yml.
"""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _regex(pattern: str) -> re.Pattern:
    out, i = "", 0
    while i < len(pattern):
        if pattern[i : i + 3] == "**/":
            out, i = out + "(?:.*/)?", i + 3
        elif pattern[i : i + 2] == "**":
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "[":
            end = pattern.index("]", i) + 1
            out, i = out + pattern[i:end], end
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out)


def _in_image(path: str) -> bool:
    """La dernière règle qui correspond au fichier, ou à l'un de ses dossiers, l'emporte."""
    parts = path.split("/")
    candidates = ["/".join(parts[: n + 1]) for n in range(len(parts))]
    kept = True
    for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines():
        rule = line.strip()
        if not rule or rule.startswith("#"):
            continue
        allow = rule.startswith("!")
        if any(_regex(rule.lstrip("!")).fullmatch(c) for c in candidates):
            kept = allow
    return kept


@pytest.mark.parametrize(
    "path",
    [
        "dossiers/1_SARL/ged/facture.pdf", "documents_ia/note.pdf", "ged/a.pdf", "backups/sauvegarde.zip", "logs/zlcompta.log",
        "tls/serveur.key", "tls/serveur.crt", "zlcompta.db", "zlcompta.db-wal", "zlcompta.db-shm", ".edi_master.key",
        "code-premier-demarrage.txt", "edi/declaration-client.edi", "millesimes/secret.key", "millesimes/2029.json",
        "millesimes/notes.json", "millesimes/2026/note-client.json", "millesimes/2026/schemas/client.json", "dossier_ajoute_plus_tard/client.txt",
    ],
)
def test_client_data_stays_out_of_the_image(path):
    assert not _in_image(f"backend/data/{path}")


def test_every_published_file_is_kept_and_nothing_else_from_this_computer():
    listed = subprocess.run(["git", "ls-files", "backend/data"], cwd=ROOT, capture_output=True, text=True)
    if listed.returncode or not listed.stdout:
        pytest.skip("hors d'un dépôt git")
    tracked = set(listed.stdout.split())
    assert {p for p in tracked if not _in_image(p)} == set()
    present = {str(p.relative_to(ROOT)) for p in (ROOT / "backend/data").rglob("*") if p.is_file()}
    assert {p for p in present - tracked if _in_image(p) and not p.endswith(".DS_Store")} == set()
    assert _in_image("backend/app/main.py") and _in_image("frontend/package.json") and not _in_image("README.md")
