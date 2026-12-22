"""
Copie chiffrée des sauvegardes hors du poste : disque externe, partage réseau ou dossier synchronisé.

Le fichier `.zlbak` contient la sauvegarde complète, clé maître comprise : il est donc chiffré avec une phrase de passe que
l'utilisateur garde de son côté (scrypt, puis AES-256-GCM par blocs). Sans elle, personne ne peut le lire, nous non plus.
"""
import json
import logging
import os
import secrets
import sqlite3
import struct
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .. import database as _db_mod
from ..secret_store import UnreadableSecret, decrypt_secret, encrypt_secret

logger = logging.getLogger("zlcompta.sauvegarde")

SUFFIX = ".zlbak"
MIN_PASSPHRASE = 12
_MAGIC = b"ZLBAK1\x00\x00"
_CHUNK = 1024 * 1024
_KEEP = 14
_PREFIX = "zlcompta-externe-"


class VaultError(Exception):
    """Message destiné à l'utilisateur."""


def _cipher(passphrase: str, salt: bytes) -> AESGCM:
    return AESGCM(Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8")))


def encrypt_file(source: Path, target: Path, passphrase: str) -> None:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(7)
    cipher = _cipher(passphrase, salt)
    with open(source, "rb") as src, open(target, "wb") as dst:
        dst.write(_MAGIC + salt + nonce)
        number, block = 0, src.read(_CHUNK)
        while True:
            following = src.read(_CHUNK)
            last = not following
            # Le numéro et le repère de fin entrent dans le chiffrement : ni bloc déplacé, ni fichier coupé
            dst.write(cipher.encrypt(nonce + struct.pack(">IB", number, last), block, _MAGIC))
            if last:
                break
            number, block = number + 1, following
        dst.flush()
        os.fsync(dst.fileno())


def is_vault(raw: bytes) -> bool:
    return raw[: len(_MAGIC)] == _MAGIC


def decrypt_file(source: Path, target: Path, passphrase: str) -> None:
    with open(source, "rb") as src, open(target, "wb") as dst:
        header = src.read(len(_MAGIC) + 23)
        if not is_vault(header) or len(header) != len(_MAGIC) + 23:
            raise VaultError("Ce fichier n'est pas une sauvegarde chiffrée ZLCompta.")
        salt, nonce = header[len(_MAGIC) : len(_MAGIC) + 16], header[len(_MAGIC) + 16 :]
        cipher = _cipher(passphrase, salt)
        number, block = 0, src.read(_CHUNK + 16)
        while True:
            following = src.read(_CHUNK + 16)
            last = not following
            try:
                dst.write(cipher.decrypt(nonce + struct.pack(">IB", number, last), block, _MAGIC))
            except InvalidTag:
                raise VaultError(
                    "Phrase de passe incorrecte, ou fichier abîmé." if number == 0 else "Sauvegarde incomplète ou abîmée."
                ) from None
            if last:
                return
            number, block = number + 1, following


def check_backup(path: Path) -> None:
    """Ouvre vraiment la sauvegarde : une copie qu'on ne peut pas relire n'en est pas une."""
    with zipfile.ZipFile(path) as zf, tempfile.TemporaryDirectory(prefix="zlcompta_verif_") as tmp:
        broken = zf.testzip()
        if broken:
            raise VaultError(f"Sauvegarde abîmée : {broken}")
        zf.extract("zlcompta.db", tmp)
        conn = sqlite3.connect(str(Path(tmp) / "zlcompta.db"))
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            conn.close()
        if result != "ok":
            raise VaultError(f"Base sauvegardée abîmée : {result}")


# --- Réglage : un fichier, car une restauration remplace la base ---


def _settings_file() -> Path:
    return Path(_db_mod.DATA_DIR) / ".sauvegarde-externe.json"


def _load() -> dict:
    try:
        return json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(settings: dict) -> None:
    path = _settings_file()
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(draft, 0o600)
    draft.replace(path)


def configure(folder: str, passphrase: Optional[str]) -> None:
    current = _load()
    target = Path((folder or "").strip()).expanduser()
    if not (folder or "").strip() or not target.is_absolute():
        raise VaultError("Indiquez le chemin complet du dossier de copie.")
    if not target.is_dir():
        raise VaultError(f"Dossier introuvable : {target}. Branchez le disque ou créez le dossier.")
    target = target.resolve()
    if target.is_relative_to(Path(_db_mod.DATA_DIR).resolve()):
        raise VaultError("Choisissez un dossier hors des données de ZLCompta, de préférence sur un autre disque.")
    passphrase = passphrase or ""
    if not passphrase and not current.get("passphrase"):
        raise VaultError("Choisissez une phrase de passe : elle sera demandée pour restaurer.")
    if passphrase and len(passphrase) < MIN_PASSPHRASE:
        raise VaultError(f"Phrase de passe trop courte : {MIN_PASSPHRASE} caractères au moins.")
    probe = target / f".zlcompta-{secrets.token_hex(4)}"
    try:
        probe.write_bytes(b"test")
        probe.unlink()
    except OSError:
        raise VaultError(f"Impossible d'écrire dans {target}.") from None
    _save({"folder": str(target), "passphrase": encrypt_secret(passphrase) if passphrase else current["passphrase"]})


def disable() -> None:
    _settings_file().unlink(missing_ok=True)


def status() -> dict:
    settings = _load()
    folder = settings.get("folder", "")
    present = bool(folder) and Path(folder).is_dir()
    return {
        "enabled": bool(folder),
        "folder": folder,
        "folder_available": present,
        "same_disk": present and Path(folder).stat().st_dev == Path(_db_mod.DATA_DIR).stat().st_dev,
        "last_copy_at": settings.get("last_copy_at"),
        "last_file": settings.get("last_file"),
        "last_error": settings.get("last_error"),
    }


def copy_out(backup: Path) -> dict:
    """Chiffre la sauvegarde dans le dossier externe, la relit entièrement, puis ne garde que les plus récentes."""
    settings = _load()
    if not settings.get("folder"):
        raise VaultError("Aucun dossier de copie n'est réglé.")
    try:
        folder = Path(settings["folder"])
        if not folder.is_dir():
            raise VaultError(f"Dossier de copie absent : {folder}. Branchez le disque.")
        try:
            passphrase = decrypt_secret(settings["passphrase"])
        except UnreadableSecret:
            raise VaultError("Phrase de passe illisible sur ce poste : saisissez-la de nouveau.") from None
        target = folder / f"{_PREFIX}{datetime.now():%Y%m%d-%H%M%S}{SUFFIX}"
        partial = target.with_suffix(".partiel")
        try:
            encrypt_file(backup, partial, passphrase)
            with tempfile.TemporaryDirectory(prefix="zlcompta_verif_") as tmp:
                reread = Path(tmp) / "relu.zip"
                decrypt_file(partial, reread, passphrase)
                check_backup(reread)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        for old in sorted(folder.glob(f"{_PREFIX}*{SUFFIX}"), key=lambda p: p.name, reverse=True)[_KEEP:]:
            old.unlink(missing_ok=True)
    except (VaultError, OSError, KeyError, sqlite3.Error, zipfile.BadZipFile) as exc:
        message = str(exc) if isinstance(exc, VaultError) else f"Copie impossible : {exc}"
        _save({**settings, "last_error": message})
        raise VaultError(message) from None
    _save({**settings, "last_error": None, "last_copy_at": datetime.now().isoformat(timespec="seconds"), "last_file": target.name, "last_source": backup.name})
    return status()


def copy_latest_if_due(latest: Optional[Path]) -> bool:
    """Reprend la copie quand le disque revient, sans recopier deux fois la même sauvegarde."""
    settings = _load()
    done = settings.get("last_source") == (latest.name if latest else None) and not settings.get("last_error")
    if not settings.get("folder") or latest is None or done:
        return False
    copy_out(latest)
    return True
