"""Lancement du mode serveur cabinet : HTTPS, sauvegarde quotidienne et dépannage des comptes.

    python server_entry.py server                         (ou « zlcompta-backend server »)
    python server_entry.py server reset-password <identifiant>
"""
from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger("zlcompta.server")

CERT_DAYS = 397  # au-delà, Safari et Chrome refusent le certificat
AUTO_BACKUP_PREFIX = "zlcompta-auto"
AUTO_BACKUP_EVERY_SECONDS = 24 * 3600


def _local_addresses() -> set[str]:
    addresses = {"127.0.0.1", "::1"}
    try:
        # Aucun paquet n'est envoyé : sert à connaître l'adresse de la carte réseau principale.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            addresses.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        addresses.update(i[4][0].split("%")[0] for i in socket.getaddrinfo(socket.gethostname(), None))
    except OSError:
        pass
    return addresses


def ensure_self_signed_cert(directory: Path, extra_names: list[str]) -> tuple[Path, Path]:
    """Certificat auto-signé conservé d'un démarrage à l'autre, refait s'il expire ou si les noms changent."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    cert_path, key_path = directory / "serveur.crt", directory / "serveur.key"
    now = datetime.now(timezone.utc)
    if cert_path.is_file() and key_path.is_file():
        current = x509.load_pem_x509_certificate(cert_path.read_bytes())
        san = current.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        known = set(san.get_values_for_type(x509.DNSName)) | {str(i) for i in san.get_values_for_type(x509.IPAddress)}
        if current.not_valid_after_utc > now + timedelta(days=30) and set(extra_names) <= known:
            return cert_path, key_path

    names: list[x509.GeneralName] = []
    for name in dict.fromkeys(["localhost", socket.gethostname(), *sorted(_local_addresses()), *extra_names]):
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            try:
                names.append(x509.DNSName(name))
            except ValueError:
                logger.warning("Nom ignoré dans le certificat : %s", name)

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ZLCompta - serveur du cabinet")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=CERT_DAYS))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def _backup_if_due() -> None:
    from .database import BACKUPS_DIR
    from .routers.system import _create_local_snapshot

    latest = max((p.stat().st_mtime for p in BACKUPS_DIR.glob(f"{AUTO_BACKUP_PREFIX}-*.zip")), default=0)
    if time.time() - latest >= AUTO_BACKUP_EVERY_SECONDS:
        info = _create_local_snapshot(prefix=AUTO_BACKUP_PREFIX)
        logger.info("Sauvegarde automatique : %s", info["path"])


def start_auto_backup() -> None:
    def loop() -> None:
        while True:
            try:
                _backup_if_due()
            except Exception:
                logger.exception("Échec de la sauvegarde automatique")
            time.sleep(900)

    threading.Thread(target=loop, name="zlcompta-auto-backup", daemon=True).start()


def _default_paths() -> None:
    """Version installée (Windows / macOS) : mêmes données, interface et référentiels que l'application."""
    if not getattr(sys, "frozen", False):
        os.environ.setdefault("ZLCOMPTA_SERVE_STATIC", "1")
        return
    if sys.platform == "win32":
        data_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ZLCompta"
    elif sys.platform == "darwin":
        data_dir = Path.home() / "Library" / "Application Support" / "ZLCompta"
    else:
        data_dir = Path.home() / ".local" / "share" / "zlcompta"
    os.environ.setdefault("ZLCOMPTA_DATA_DIR", str(data_dir))
    exe_dir = Path(sys.executable).resolve().parent
    for root in (exe_dir, exe_dir.parent):
        if (root / "frontend" / "index.html").is_file():
            os.environ.setdefault("ZLCOMPTA_STATIC_DIR", str(root / "frontend"))
        if (root / "bundled_data" / "millesimes").is_dir():
            os.environ.setdefault("ZLCOMPTA_BUNDLED_DATA_DIR", str(root / "bundled_data"))


def _reset_password(username: str) -> int:
    from .auth.context import ROLE_EC
    from .auth.service import WEB_ROLES, close_sessions, generate_temporary_password, set_password
    from .database import Base, SessionLocal, engine
    from .models import LocalUser

    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        user = db.query(LocalUser).filter(LocalUser.username == username.strip().lower()).first()
        if not user or user.role not in WEB_ROLES:
            print(f"Compte introuvable ou sans accès web : {username}", file=sys.stderr)
            return 1
        password = generate_temporary_password()
        set_password(db, user.id, password, must_change=True)
        if user.role == ROLE_EC:
            user.is_active = True
        close_sessions(db, user.id)
        db.commit()
    print(f"Mot de passe temporaire de {username} : {password}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="zlcompta-backend server", description="ZLCompta en mode serveur cabinet")
    parser.add_argument("--host", default=os.environ.get("ZLCOMPTA_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("ZLCOMPTA_PORT", "8443")))
    parser.add_argument("--tls-cert", default=os.environ.get("ZLCOMPTA_TLS_CERT", ""), help="certificat PEM du cabinet")
    parser.add_argument("--tls-key", default=os.environ.get("ZLCOMPTA_TLS_KEY", ""), help="clé privée PEM")
    parser.add_argument(
        "--name",
        action="append",
        default=[n.strip() for n in os.environ.get("ZLCOMPTA_SERVER_NAMES", "").split(",") if n.strip()],
        help="nom ou adresse IP du serveur à inscrire dans le certificat auto-signé (répétable)",
    )
    parser.add_argument(
        "--behind-proxy",
        action="store_true",
        default=os.environ.get("ZLCOMPTA_BEHIND_PROXY", "") == "1",
        help="HTTP simple, uniquement derrière un reverse proxy qui assure le HTTPS",
    )
    sub = parser.add_subparsers(dest="command")
    reset = sub.add_parser("reset-password", help="donne un mot de passe temporaire à un compte")
    reset.add_argument("username")
    args = parser.parse_args(argv)

    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert et --tls-key vont ensemble.")

    os.environ["ZLCOMPTA_SERVER_MODE"] = "1"
    os.environ.setdefault("ZLCOMPTA_ENV", "production")
    os.environ.setdefault("ZLCOMPTA_SEED_DEMO", "0")
    _default_paths()

    if args.command == "reset-password":
        return _reset_password(args.username)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    import uvicorn

    from .database import DATA_DIR
    from .main import app, _STATIC_DIR

    if _STATIC_DIR is None:
        print("Interface web introuvable : lancez « npm run build » dans frontend/.", file=sys.stderr)
        return 1

    tls: dict = {}
    if not args.behind_proxy:
        if args.tls_cert:
            cert, key = args.tls_cert, args.tls_key
        else:
            cert, key = ensure_self_signed_cert(DATA_DIR / "tls", args.name)
        tls = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}

    scheme = "http" if args.behind_proxy else "https"
    print(f"ZLCompta, mode serveur : {scheme}://{socket.gethostname()}:{args.port} (données : {DATA_DIR})", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", access_log=False, workers=1, timeout_graceful_shutdown=5, **tls)
    return 0
