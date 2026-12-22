"""
Factory Strategy Pattern pour instancier l'adaptateur EDI (`JeDeclareAdapter` ou `NetDeclarationAdapter`)
à partir d'une `EdiConfiguration` stockée en base.
"""
from typing import Optional
from ....models import EdiConfiguration
from ..crypto import decrypt_secret
from .base import EdiAckRecord, EdiAdapterTransportError, EdiDepositUnconfirmed, EdiProviderAdapter, EdiSendResponse
from .jedeclare import JeDeclareAdapter
from .net_declaration import NetDeclarationAdapter


def resolve_edi_adapter(config: Optional[EdiConfiguration] = None, partner_override: Optional[str] = None) -> EdiProviderAdapter:
    partner = (partner_override or (config.partner if config else "JEDECLARE") or "JEDECLARE").strip().upper()
    env = (config.environment if config else "SANDBOX") or "SANDBOX"
    endpoint = (config.endpoint_url if config else "") or ""
    login = (config.login if config else "") or ""
    password = decrypt_secret(config.encrypted_password) if (config and config.encrypted_password) else ""
    sender_siret = (config.sender_siret if config else "") or ""
    partner_number = (config.partner_number if config else "") or ""

    kwargs = dict(
        environment=env,
        endpoint_url=endpoint,
        login=login,
        password=password,
        sender_siret=sender_siret,
        partner_number=partner_number,
    )
    if partner == "NET_DECLARATION":
        return NetDeclarationAdapter(**kwargs)
    if partner == "JEDECLARE":
        return JeDeclareAdapter(**kwargs)
    raise ValueError(f"Partenaire EDI inconnu : '{partner}'. Valeurs supportées : JEDECLARE, NET_DECLARATION.")


__all__ = [
    "EdiAckRecord",
    "EdiAdapterTransportError",
    "EdiDepositUnconfirmed",
    "EdiProviderAdapter",
    "EdiSendResponse",
    "JeDeclareAdapter",
    "NetDeclarationAdapter",
    "resolve_edi_adapter",
]
