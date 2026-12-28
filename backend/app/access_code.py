"""Code d'accès à coller dans l'application installée (Mac, Windows) pour ouvrir l'espace d'un cabinet.

Il contient ce que l'application du client ne peut pas deviner : l'adresse du cabinet, le secret de l'invitation et, si le
certificat du cabinet est auto-signé, l'empreinte de sa clé. L'application refuse alors toute autre machine qui répondrait
à la même adresse. Le code ne suffit pas pour entrer : le code d'activation est remis à part.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

_PREFIX = "ZLC-"
_CHECK = 3  # octets de contrôle : signale un code mal copié


class InvalidCode(ValueError):
    """Code illisible. Le message s'adresse à la personne qui le saisit."""


@dataclass(frozen=True)
class AccessCode:
    site: str  # https://hôte[:port]
    token: str
    pin: str = ""  # vide : certificat reconnu par tous, vérifié normalement


def key_pin(certificate_der: bytes) -> str:
    """Empreinte de la clé publique. Elle reste la même quand le certificat est renouvelé."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    key = x509.load_der_x509_certificate(certificate_der).public_key()
    public = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.urlsafe_b64encode(hashlib.sha256(public).digest()).decode().rstrip("=")


def clean_site(address: str) -> str:
    """« compta.cabinet.fr:8443 » ou une adresse complète, ramené à https://hôte[:port]."""
    address = address.strip()
    try:
        parts = urlsplit(address if "://" in address else f"https://{address}")
        host, port = parts.hostname or "", parts.port
    except ValueError:
        host, port, parts = "", None, None
    if not parts or parts.scheme != "https" or not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?|[0-9a-f:]+", host) or parts.username or parts.path.strip("/"):
        raise InvalidCode("Adresse invalide. Exemples : 192.168.1.20 ou compta.moncabinet.fr:8443.")
    return f"https://{f'[{host}]' if ':' in host else host}{f':{port}' if port and port != 443 else ''}"


def encode(site: str, token: str, pin: str = "") -> str:
    body = "\n".join((site.removeprefix("https://"), token, pin)).encode()
    return _PREFIX + base64.urlsafe_b64encode(body + hashlib.sha256(body).digest()[:_CHECK]).decode().rstrip("=")


def decode(text: str) -> AccessCode:
    text = re.sub(r"\s", "", text)
    if "#invitation=" in text:  # lien d'invitation d'un cabinet en ligne, collé à la place du code
        site, token = text.split("#invitation=", 1)
        return AccessCode(clean_site(site), token)
    raw = text[len(_PREFIX):] if text.upper().startswith(_PREFIX) else ""
    try:
        packed = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
        body, check = packed[:-_CHECK], packed[-_CHECK:]
        if not body or hashlib.sha256(body).digest()[:_CHECK] != check:
            raise ValueError
        site, token, pin = body.decode().split("\n")
        return AccessCode(clean_site(site), token, pin)
    except (ValueError, binascii.Error):
        raise InvalidCode("Ce code est incomplet ou mal copié. Copiez-le en entier : il commence par « ZLC- ».") from None
