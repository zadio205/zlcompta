"""
Chiffrement authentifié au repos des identifiants / mots de passe partenaires EDI
(jedeclare.com, Net-Déclaration).

- Utilise `cryptography.fernet.Fernet` si installé dans l'environnement.
- Bascule sinon sur un chiffrement authentifié 100 % stdlib (PBKDF2-HMAC-SHA256 + flux CTR SHA-256 + HMAC-SHA256).
- La clé maître est lue depuis `EDI_CONFIG_SECRET_KEY` ou générée automatiquement dans `backend/data/.edi_master.key`.
"""
import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path
from ...database import DATA_DIR

_KEY_FILE = DATA_DIR / ".edi_master.key"


def _get_master_key() -> bytes:
    env_key = os.getenv("EDI_CONFIG_SECRET_KEY", "").strip()
    if env_key:
        return hashlib.sha256(env_key.encode("utf-8")).digest()

    if _KEY_FILE.exists():
        raw = _KEY_FILE.read_text(encoding="utf-8").strip()
        if raw:
            return hashlib.sha256(raw.encode("utf-8")).digest()

    generated = secrets.token_urlsafe(48)
    _KEY_FILE.write_text(generated, encoding="utf-8")
    try:
        os.chmod(_KEY_FILE, 0o600)
    except OSError:
        pass
    return hashlib.sha256(generated.encode("utf-8")).digest()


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


def decrypt_secret(ciphertext: str) -> str:
    """Déchiffre un secret stocké en base (`fernet:...` ou `enc1:...`)."""
    if not ciphertext:
        return ""

    master = _get_master_key()
    if ciphertext.startswith("fernet:"):
        from cryptography.fernet import Fernet  # type: ignore

        fkey = base64.urlsafe_b64encode(master)
        return Fernet(fkey).decrypt(ciphertext[7:].encode("ascii")).decode("utf-8")

    if ciphertext.startswith("enc1:"):
        raw = base64.urlsafe_b64decode(ciphertext[5:].encode("ascii"))
        if len(raw) < 64:
            raise ValueError("Secret chiffré corrompu.")
        salt, nonce, tag, ct = raw[:16], raw[16:32], raw[32:64], raw[64:]
        derived = hashlib.pbkdf2_hmac("sha256", master, salt, 120_000, dklen=64)
        enc_key, mac_key = derived[:32], derived[32:]
        expected_tag = hmac.new(mac_key, b"enc1" + salt + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise ValueError("Échec d'authentification HMAC lors du déchiffrement du secret EDI.")
        stream = _keystream(enc_key, nonce, len(ct))
        pt = bytes(a ^ b for a, b in zip(ct, stream))
        return pt.decode("utf-8")

    return ciphertext
