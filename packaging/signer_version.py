"""Signature des versions publiées, sur l'ordinateur de l'éditeur et jamais sur GitHub.

    python packaging/signer_version.py creer-cle      une seule fois : clé privée protégée par une phrase secrète
    python packaging/signer_version.py signer v1.2.3  après chaque publication, une fois les fichiers Mac et Windows en ligne

Une fois la clé créée et livrée dans une version, les applications et le portail installés refusent toute mise à jour
que cette clé n'a pas signée. Perdre la clé ou sa phrase secrète oblige donc chaque utilisateur à réinstaller à la main :
gardez-en deux copies, hors ligne.
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Path(os.environ.get("ZLCOMPTA_CLE_PUBLICATION") or Path.home() / ".zlcompta-publication" / "cle-privee.pem")
PUBLIC = ROOT / "packaging" / "cle-publication.txt"


def public_text(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def sign(key: Ed25519PrivateKey, name: str, digest: str) -> str:
    """Même message que zlcompta_launcher.py, ZLComptaApp.swift et deploy/web/mise-a-jour.sh."""
    return base64.b64encode(key.sign(f"zlcompta-publication\n{name}\n{digest}".encode())).decode()


def create_key(passphrase: str) -> Ed25519PrivateKey:
    key = Ed25519PrivateKey.generate()
    PRIVATE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # O_EXCL : une clé déjà en service n'est jamais écrasée
    with os.fdopen(os.open(PRIVATE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.BestAvailableEncryption(passphrase.encode())))
    PUBLIC.write_text(public_text(key) + "\n", encoding="ascii")
    return key


def signatures(key: Ed25519PrivateKey, tag: str, commit: str, files: list[Path]) -> dict[str, str]:
    signed = {f"web-{tag}": sign(key, f"web-{tag}", commit)}
    for path in files:
        signed[path.name] = sign(key, path.name, hashlib.sha256(path.read_bytes()).hexdigest())
    return signed


def main(argv: list[str]) -> int:
    if argv == ["creer-cle"]:
        passphrase = getpass.getpass("Phrase secrète (12 caractères au moins) : ")
        if len(passphrase) < 12 or passphrase != getpass.getpass("Encore une fois : "):
            print("Phrase trop courte, ou les deux saisies diffèrent. Rien n'a été créé.", file=sys.stderr)
            return 1
        try:
            create_key(passphrase)
        except FileExistsError:
            print(f"Une clé existe déjà : {PRIVATE}. Rien n'a été changé.", file=sys.stderr)
            return 1
        print(f"Clé privée : {PRIVATE}\nFaites-en deux copies hors ligne, puis enregistrez {PUBLIC.relative_to(ROOT)} dans le dépôt.")
        return 0
    if len(argv) == 2 and argv[0] == "signer":
        tag = argv[1]
        key = serialization.load_pem_private_key(PRIVATE.read_bytes(), getpass.getpass("Phrase secrète : ").encode())
        if public_text(key) != PUBLIC.read_text(encoding="ascii").strip():
            print("Cette clé n'est pas celle livrée avec ZLCompta (packaging/cle-publication.txt).", file=sys.stderr)
            return 1
        run = lambda *cmd: subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
        with tempfile.TemporaryDirectory() as tmp:
            run("gh", "release", "download", tag, "--dir", tmp, "--pattern", "*.dmg", "--pattern", "*-Setup.exe")
            files = sorted(Path(tmp).iterdir())
            commit = run("git", "rev-parse", f"{tag}^{{commit}}")
            print(f"Version {tag}, code {commit[:12]}, fichiers :", *(f"\n  {f.name}  {hashlib.sha256(f.read_bytes()).hexdigest()}" for f in files))
            if input("Ce sont bien les fichiers que vous avez publiés ? (oui/non) ").strip().lower() != "oui":
                return 1
            out = Path(tmp) / "signatures.json"
            out.write_text(json.dumps(signatures(key, tag, commit, files), indent=1), encoding="utf-8")
            run("gh", "release", "upload", tag, str(out), "--clobber")
        print("Signature ajoutée à la version : les mises à jour peuvent partir.")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
