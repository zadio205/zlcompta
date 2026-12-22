"""Copie chiffrée des sauvegardes hors du poste, et restauration de cette copie."""
import json

import pytest
from fastapi.testclient import TestClient

from app.database import BACKUPS_DIR, DATA_DIR
from app.main import app
from app.services import auto_backup, backup_vault
from app.services.backup_vault import VaultError, decrypt_file, encrypt_file

from helpers import new_company

PHRASE = "agrafe cheval pile correct"


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c
    backup_vault.disable()
    for auto in BACKUPS_DIR.glob("zlcompta-auto-*.zip"):
        auto.unlink()


def _set(client, folder, passphrase=PHRASE):
    return client.put("/api/system/backup/external", json={"folder": str(folder), "passphrase": passphrase})


@pytest.mark.parametrize("size", [0, 1, 1024 * 1024 - 1, 1024 * 1024, 1024 * 1024 + 1, 3 * 1024 * 1024])
def test_any_size_comes_back_identical(tmp_path, size):
    source, vault, back = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    source.write_bytes(bytes(i % 251 for i in range(1000)) * (size // 1000) + b"z" * (size % 1000))
    encrypt_file(source, vault, PHRASE)
    decrypt_file(vault, back, PHRASE)
    assert back.read_bytes() == source.read_bytes()


def test_a_wrong_phrase_a_cut_or_a_changed_file_is_refused(tmp_path):
    source, vault, back = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    source.write_bytes(b"comptes" * 400_000)
    encrypt_file(source, vault, PHRASE)
    raw = vault.read_bytes()
    assert b"comptes" not in raw
    with pytest.raises(VaultError, match="Phrase de passe incorrecte"):
        decrypt_file(vault, back, PHRASE + "!")
    block = 1024 * 1024 + 16
    head = len(raw) - len(raw[31:])
    swapped = raw[:head] + raw[head + block : head + 2 * block] + raw[head : head + block] + raw[head + 2 * block :]
    changed = raw[:-1] + bytes([raw[-1] ^ 1])
    for damaged in (raw[: head + block], raw[:-100], swapped, changed):
        vault.write_bytes(damaged)
        with pytest.raises(VaultError):
            decrypt_file(vault, back, PHRASE)


def test_the_external_copy_restores_everything(client, tmp_path):
    kept = new_company(client)["id"]
    res = _set(client, tmp_path)
    assert res.status_code == 200, res.text
    assert res.json()["enabled"] and res.json()["last_error"] is None
    copy = tmp_path / res.json()["last_file"]
    assert b"SQLite format" not in copy.read_bytes()
    assert PHRASE not in (DATA_DIR / ".sauvegarde-externe.json").read_text()

    added = new_company(client)["id"]
    upload = {"file": (copy.name, copy.read_bytes(), "application/octet-stream")}
    assert "phrase de passe" in client.post("/api/system/backup/restore", files=upload).json()["detail"]
    assert client.post("/api/system/backup/restore", files=upload, data={"passphrase": "autre phrase longue"}).status_code == 400
    assert added in [c["id"] for c in client.get("/api/companies").json()]
    assert client.post("/api/system/backup/restore", files=upload, data={"passphrase": PHRASE}).status_code == 200
    ids = [c["id"] for c in client.get("/api/companies").json()]
    assert kept in ids and added not in ids
    # La restauration remplace la base, pas le réglage de la copie
    assert client.get("/api/system/info").json()["external_backup"]["enabled"]


def test_unsafe_settings_are_refused(client, tmp_path):
    assert "introuvable" in _set(client, tmp_path / "absent").json()["detail"]
    assert "hors des données" in _set(client, DATA_DIR / "backups").json()["detail"]
    assert "chemin complet" in _set(client, "copies").json()["detail"]
    assert "trop courte" in _set(client, tmp_path, "court").json()["detail"]
    assert "phrase de passe" in _set(client, tmp_path, None).json()["detail"]
    assert client.get("/api/system/info").json()["external_backup"]["enabled"] is False


def test_an_unplugged_disk_is_reported_then_caught_up(client, tmp_path):
    new_company(client)
    disk = tmp_path / "disque"
    disk.mkdir()
    assert _set(client, disk).status_code == 200
    disk.rename(tmp_path / "debranche")
    assert client.post("/api/system/backup/external/run").status_code == 400
    status = client.get("/api/system/info").json()["external_backup"]
    assert not status["folder_available"] and "Branchez le disque" in status["last_error"]

    (tmp_path / "debranche").rename(disk)
    before = len(list(disk.glob("*.zlbak")))
    auto_backup.run_once()
    status = backup_vault.status()
    assert status["last_error"] is None and len(list(disk.glob("*.zlbak"))) >= before
    auto_backup.run_once()  # même sauvegarde : pas de nouvelle copie
    assert backup_vault.status()["last_copy_at"] == status["last_copy_at"]


def test_only_the_latest_copies_are_kept_and_foreign_files_are_left_alone(client, tmp_path):
    new_company(client)
    for day in range(10, 30):
        (tmp_path / f"zlcompta-externe-202001{day}-000000.zlbak").write_bytes(b"x")
    (tmp_path / "photos.zlbak").write_bytes(b"x")
    assert _set(client, tmp_path).status_code == 200
    names = sorted(p.name for p in tmp_path.iterdir())
    assert "photos.zlbak" in names and len(names) == 15 and not [n for n in names if n.endswith(".partiel")]


def test_a_damaged_backup_is_never_copied(client, tmp_path):
    assert _set(client, tmp_path).status_code == 200
    bad = tmp_path / "mauvaise.zip"
    import zipfile

    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("zlcompta.db", b"pas une base")
    copies = set(tmp_path.glob("*.zlbak"))
    with pytest.raises(Exception):
        backup_vault.copy_out(bad)
    assert set(tmp_path.glob("*.zlbak")) == copies
    assert json.loads((DATA_DIR / ".sauvegarde-externe.json").read_text())["last_error"]


def test_a_database_from_another_computer_keeps_a_valid_audit_trail(client):
    """Fichier .db seul : la clé qui signe la piste est restée sur l'autre poste."""
    from app.database import SessionLocal
    from app.secret_store import KEY_FILE
    from app.services.paf import verify_audit_chain

    cid = new_company(client)["id"]
    base = client.get("/api/system/backup/download?format=db").content
    here = KEY_FILE.read_text()
    KEY_FILE.write_text("cle-du-nouveau-poste")
    try:
        assert client.post("/api/system/backup/restore", files={"file": ("a.db", base, "application/octet-stream")}).status_code == 200
        with SessionLocal() as db:
            assert verify_audit_chain(db, cid)["is_intact"] is True
    finally:
        KEY_FILE.write_text(here)
        client.post("/api/system/backup/restore", files={"file": ("a.db", base, "application/octet-stream")})
