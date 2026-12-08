"""
Interface Strategy Pattern `EdiProviderAdapter` pour l'envoi de fichiers `.edi` EDIFICAS
et la récupération des comptes rendus DGFiP (ADS, ACS, ARS).
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class EdiAckRecord:
    """Compte rendu de traitement EDI (ADS, ACS ou ARS)."""
    ack_type: str  # ADS (Accusé de Dépôt / Synthèse), ACS (Accepté DGFiP), ARS (Rejeté DGFiP)
    status: str  # ENVOYE_ADS | ACCEPTE_ACS | REJETE_ARS
    code: str
    message: str
    timestamp: str
    dgfip_ref: Optional[str] = None
    rejection_reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "type": self.ack_type,
            "status": self.status,
            "code": self.code,
            "message": self.message,
            "timestamp": self.timestamp,
            "dgfip_ref": self.dgfip_ref,
            "rejection_reasons": self.rejection_reasons,
        }


@dataclass
class EdiSendResponse:
    """Résultat de la transmission initiale d'un fichier `.edi` vers un portail EDI."""
    partner: str
    external_tracking_id: str
    status: str  # ENVOYE_ADS
    ack: EdiAckRecord


class EdiAdapterTransportError(RuntimeError):
    """Erreur réseau ou HTTP lors de la communication avec le WebService partenaire."""


class EdiProviderAdapter(ABC):
    """Interface Strategy Pattern implémentée par `JeDeclareAdapter` et `NetDeclarationAdapter`."""

    partner_code: str = "ABSTRACT"
    default_endpoint_url: str = ""

    def __init__(
        self,
        environment: str = "SANDBOX",
        endpoint_url: str = "",
        login: str = "",
        password: str = "",
        sender_siret: str = "",
        partner_number: str = "",
    ) -> None:
        self.environment = (environment or "SANDBOX").strip().upper()
        self.endpoint_url = (endpoint_url or self.default_endpoint_url).rstrip("/")
        self.login = (login or "").strip()
        self.password = password or ""
        self.sender_siret = (sender_siret or "").strip()
        self.partner_number = (partner_number or "").strip()

    @abstractmethod
    def send_edi_file(
        self,
        flow_type: str,
        filename: str,
        edi_content: str,
        metadata: Optional[dict] = None,
    ) -> EdiSendResponse:
        """Dépose un fichier `.edi` EDIFICAS et retourne l'Accusé de Dépôt initial (`ENVOYE_ADS`)."""

    @abstractmethod
    def fetch_acknowledgements(
        self,
        external_tracking_id: str,
        flow_type: str = "TDFC",
        simulate_outcome: Optional[str] = None,
    ) -> EdiAckRecord:
        """Récupère le dernier compte rendu (ADS, ACS ou ARS) auprès du portail partenaire."""
