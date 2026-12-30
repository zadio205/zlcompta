"""Lancement du mode serveur cabinet : HTTPS et dépannage des comptes.

    python server_entry.py server                         (ou « zlcompta-backend server »)
    python server_entry.py server reset-password <identifiant>
    python server_entry.py server --invitation            (accès par lien, sans mot de passe)
    python server_entry.py server inviter "Prénom Nom"    (lien d'un expert-comptable)
    python server_entry.py server rattacher <portail> <clé>
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import os
import socket
import ssl
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .access_code import key_pin

logger = logging.getLogger("zlcompta.server")

CERT_DAYS = 397  # au-delà, Safari et Chrome refusent le certificat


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

    # La clé survit au renouvellement : les applications des clients la reconnaissent par son empreinte
    key = serialization.load_pem_private_key(key_path.read_bytes(), None) if key_path.is_file() else ec.generate_private_key(ec.SECP256R1())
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
    from .database import SessionLocal
    from .migrations import open_database
    from .models import LocalUser

    open_database()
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


def create_accountant_link(full_name: str, email: str = "") -> dict:
    """Premier accès ou dépannage : ajoute un appareil à un expert-comptable, créé s'il n'existe pas.

    Réservé à qui a déjà la main sur la machine, donc sur les données.
    """
    from .auth import devices
    from .auth.context import ROLE_EC
    from .database import SessionLocal
    from .migrations import open_database
    from .models import LocalUser

    open_database()
    with SessionLocal() as db:
        user = db.query(LocalUser).filter(LocalUser.full_name == full_name.strip(), LocalUser.role == ROLE_EC).first()
        if user is None:
            user = devices.add_person(db, full_name=full_name, email=email, role=ROLE_EC)
        user.is_active = True
        link = devices.invite(db, user, "l'administrateur du serveur", by_hand=True)
        db.commit()
    return link


def print_link(link: dict, address: str) -> None:
    print(
        f"\n  LIEN D'INVITATION de {link['full_name']}, valable 7 jours et une seule fois :\n  {address}/#invitation={link['token']}\n"
        f"\n  CODE D'ACTIVATION, demandé après l'ouverture du lien : {link['activation_code']}\n",
        flush=True,
    )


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
    parser.add_argument(
        "--invitation",
        action="store_true",
        default=os.environ.get("ZLCOMPTA_ACCESS", "") == "invitation",
        help="accès par lien d'invitation et appareil reconnu, sans identifiant ni mot de passe",
    )
    parser.add_argument("--uds", default="", help=argparse.SUPPRESS)  # lancé par le portail web
    sub = parser.add_subparsers(dest="command")
    link = sub.add_parser("inviter", help="crée le lien d'invitation d'un expert-comptable")
    link.add_argument("full_name", help="prénom et nom, entre guillemets")
    link.add_argument("--email", default="")
    link.add_argument("--json", action="store_true", help=argparse.SUPPRESS)  # demandé par le portail web
    reset = sub.add_parser("reset-password", help="donne un mot de passe temporaire à un compte")
    reset.add_argument("username")
    attach = sub.add_parser("rattacher", help="envoie au portail web la liste des personnes du cabinet (jamais les dossiers)")
    attach.add_argument("portal", help="adresse du portail, par exemple https://app.exemple.fr")
    attach.add_argument("key", help="clé remise par le propriétaire du logiciel")
    sub.add_parser("detacher", help="arrête cet envoi")
    args = parser.parse_args(argv)

    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert et --tls-key vont ensemble.")

    os.environ["ZLCOMPTA_SERVER_MODE"] = "1"
    if args.invitation or args.command in ("inviter", "rattacher", "detacher"):
        os.environ["ZLCOMPTA_ACCESS"] = "invitation"
    os.environ.setdefault("ZLCOMPTA_ENV", "production")
    os.environ.setdefault("ZLCOMPTA_SEED_DEMO", "0")
    _default_paths()
    address = f"{'http' if args.behind_proxy else 'https'}://{(args.name or [socket.gethostname()])[0]}:{args.port}"

    if args.command == "inviter":
        created = create_accountant_link(args.full_name, args.email)
        print(json.dumps(created)) if args.json else print_link(created, address)
        return 0

    if args.command == "reset-password":
        return _reset_password(args.username)

    if args.command in ("rattacher", "detacher"):
        from .migrations import open_database
        from .services.portal_report import ReportError, attach as attach_portal, detach

        open_database()
        try:
            attach_portal(args.portal, args.key) if args.command == "rattacher" else detach()
        except ReportError as exc:
            print(exc, file=sys.stderr)
            return 1
        print("Cabinet rattaché au portail." if args.command == "rattacher" else "Cabinet détaché du portail.")
        return 0

    if args.uds:  # cabinet hébergé sur le portail : enfermé dans son dossier avant toute autre chose
        from .portal.confinement import confine_space

        if not confine_space(Path(args.uds).parent):
            print("Noyau sans Landlock : pas de barrière entre les fichiers des cabinets.", file=sys.stderr)

    import uvicorn

    from .database import DATA_DIR
    from .log_files import configure_logging
    from .main import app, _STATIC_DIR

    # Sur le portail, la sortie va dans demarrage.log, qui grossirait sans limite
    configure_logging(DATA_DIR / "logs", "zlcompta-serveur.log", console=not args.uds)

    if _STATIC_DIR is None:
        print("Interface web introuvable : lancez « npm run build » dans frontend/.", file=sys.stderr)
        return 1

    if args.uds:
        # Seul le portail ouvre cette socket : l'adresse du navigateur et le HTTPS viennent de ses en-têtes
        uvicorn.run(app, uds=args.uds, forwarded_allow_ips="*", log_level="warning", access_log=False, workers=1, timeout_graceful_shutdown=5)
        return 0

    tls: dict = {}
    if not args.behind_proxy:
        if args.tls_cert:
            cert, key = args.tls_cert, args.tls_key
        else:
            cert, key = ensure_self_signed_cert(DATA_DIR / "tls", args.name)
            os.environ["ZLCOMPTA_TLS_PIN"] = key_pin(ssl.PEM_cert_to_DER_cert(cert.read_text()))
        tls = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}

    scheme = "http" if args.behind_proxy else "https"
    print(f"ZLCompta, mode serveur : {scheme}://{socket.gethostname()}:{args.port} (données : {DATA_DIR})", flush=True)
    if args.invitation:
        from .auth.devices import has_active_accountant
        from .database import SessionLocal
        from .migrations import open_database

        open_database()
        with SessionLocal() as db:
            first_start = not has_active_accountant(db)
        if first_start:
            print('\n  PREMIER DÉMARRAGE : créez votre lien avec  python server_entry.py server inviter "Prénom Nom"\n', flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", access_log=False, workers=1, timeout_graceful_shutdown=5, **tls)
    return 0
