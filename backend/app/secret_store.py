"""
Secrets de l'installation : une clé maître, hors de la base, sert à chiffrer et à signer.

- Elle vient de `EDI_CONFIG_SECRET_KEY` ou du fichier `.edi_master.key` du dossier de données, créé au premier besoin.
- Chiffrement : `cryptography.fernet.Fernet` si disponible, sinon PBKDF2-HMAC-SHA256 + flux CTR SHA-256 + HMAC-SHA256.
"""
import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from .database import DATA_DIR

KEY_FILE = DATA_DIR / ".edi_master.key"


class UnreadableSecret(ValueError):
    """Secret chiffré avec une autre clé que celle de ce poste, ou abîmé."""


def _get_master_key() -> bytes:
    env_key = os.getenv("EDI_CONFIG_SECRET_KEY", "").strip()
    if env_key:
        return hashlib.sha256(env_key.encode("utf-8")).digest()
    if not (KEY_FILE.exists() and KEY_FILE.read_text(encoding="utf-8").strip()):
        _create_key_file()
    return hashlib.sha256(KEY_FILE.read_text(encoding="utf-8").strip().encode("utf-8")).digest()


def _create_key_file() -> None:
    """Le serveur MCP peut créer la clé au même instant : `link` n'écrase jamais, le premier fichier complet gagne."""
    draft = KEY_FILE.with_name(f"{KEY_FILE.name}.{secrets.token_hex(6)}")
    fd = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(secrets.token_urlsafe(48))
    try:
        if KEY_FILE.exists() and KEY_FILE.stat().st_size == 0:
            os.replace(draft, KEY_FILE)
        else:
            os.link(draft, KEY_FILE)
    except FileExistsError:
        pass
    except OSError:  # disque sans liens physiques
        if not KEY_FILE.exists():
            os.replace(draft, KEY_FILE)
    finally:
        draft.unlink(missing_ok=True)


def write_private(path: Path, text: str) -> None:
    """Fichier lisible par ce compte seulement, remplacé d'un bloc : une coupure n'en laisse jamais une moitié."""
    draft = path.with_suffix(".tmp")
    fd = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(text)
    os.replace(draft, path)


def sign(purpose: str, message: str) -> str:
    """Signature que seul un détenteur de la clé maître peut produire. Une clé dérivée par usage."""
    key = hmac.new(_get_master_key(), purpose.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).hexdigest()


def key_id() -> str:
    """Repère public de la clé maître : dit si elle a changé, sans rien en révéler."""
    return sign("identifiant", "")[:16]


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str) -> str:
    """Chiffre un secret (mot de passe / token partenaire). Retourne une chaîne vide si l'entrée est vide."""
    if not plaintext:
        return ""

    master = _get_master_key()
    try:
        from cryptography.fernet import Fernet  # type: ignore

        fkey = base64.urlsafe_b64encode(master)
        token = Fernet(fkey).encrypt(plaintext.encode("utf-8")).decode("ascii")
        return f"fernet:{token}"
    except ImportError:
        pass

    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", master, salt, 120_000, dklen=64)
    enc_key, mac_key = derived[:32], derived[32:]
    pt_bytes = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(pt_bytes))
    ct = bytes(a ^ b for a, b in zip(pt_bytes, stream))
    tag = hmac.new(mac_key, b"enc1" + salt + nonce + ct, hashlib.sha256).digest()
    packed = base64.urlsafe_b64encode(salt + nonce + tag + ct).decode("ascii")
    return f"enc1:{packed}"


def is_encrypted(value: str) -> bool:
    return value.startswith(("fernet:", "enc1:"))


def decrypt_secret(ciphertext: str) -> str:
    """Déchiffre un secret stocké en base (`fernet:...` ou `enc1:...`)."""
    if not ciphertext:
        return ""

    master = _get_master_key()
    if ciphertext.startswith("fernet:"):
        from cryptography.fernet import Fernet, InvalidToken  # type: ignore

        try:
            return Fernet(base64.urlsafe_b64encode(master)).decrypt(ciphertext[7:].encode("ascii")).decode("utf-8")
        except InvalidToken:
            raise UnreadableSecret("Secret chiffré sur un autre poste ou abîmé : saisissez-le de nouveau.") from None

    if ciphertext.startswith("enc1:"):
        raw = base64.urlsafe_b64decode(ciphertext[5:].encode("ascii"))
        if len(raw) < 64:
            raise UnreadableSecret("Secret chiffré corrompu.")
        salt, nonce, tag, ct = raw[:16], raw[16:32], raw[32:64], raw[64:]
        derived = hashlib.pbkdf2_hmac("sha256", master, salt, 120_000, dklen=64)
        enc_key, mac_key = derived[:32], derived[32:]
        expected_tag = hmac.new(mac_key, b"enc1" + salt + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise UnreadableSecret("Secret chiffré sur un autre poste ou abîmé : saisissez-le de nouveau.")
        stream = _keystream(enc_key, nonce, len(ct))
        pt = bytes(a ^ b for a, b in zip(ct, stream))
        return pt.decode("utf-8")

    return ciphertext
