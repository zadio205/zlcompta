"""Portail web : interdit à un cabinet d'atteindre le réseau interne de l'hébergeur.

L'adresse d'un fournisseur IA ou d'un partenaire EDI est choisie par le cabinet. Sans ce filtre, elle pourrait viser une
autre machine du réseau ou le service interne de l'hébergeur qui délivre ses identifiants. Le contrôle est fait à l'ouverture de
la connexion, sur l'adresse déjà résolue : un nom de domaine qui pointe vers une adresse interne est refusé aussi.
"""
import ipaddress
import socket
import sys

# Messagerie du site, réglée par l'hébergeur : seule adresse interne permise, sur son seul port
_allowed: set[tuple[str, int]] = set()


def _is_public(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return (mapped or address).is_global


def _check(event: str, args: tuple) -> None:
    # Une adresse IP est un couple (hôte, port, ...) ; une socket Unix est une simple chaîne
    if event == "socket.connect" and isinstance(args[1], tuple) and not _is_public(str(args[1][0])) and args[1][:2] not in _allowed:
        raise ConnectionRefusedError(f"Adresse interne refusée : {args[1][0]}")


def refuse_private_addresses(mail_host: str = "", mail_port: int = 0) -> None:
    """Vaut pour tout le processus, et ne s'annule pas."""
    if mail_host:
        try:
            _allowed.update((i[4][0], mail_port) for i in socket.getaddrinfo(mail_host, mail_port, type=socket.SOCK_STREAM))
        except OSError:
            pass  # nom introuvable pour l'instant : une messagerie publique restera joignable
    sys.addaudithook(_check)
