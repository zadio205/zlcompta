"""
Interface Strategy Pattern `EdiProviderAdapter` pour l'envoi de fichiers `.edi` EDIFICAS
et la récupération des comptes rendus DGFiP (ADS, ACS, ARS).
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional
import httpx


ACK_STATUS = {"ACS": "ACCEPTE_ACS", "ARS": "REJETE_ARS", "ADS": "ENVOYE_ADS"}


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


class EdiDepositUnconfirmed(EdiAdapterTransportError):
    """Le fichier est peut-être parti, mais rien ne prouve son dépôt : à vérifier chez le partenaire avant tout renvoi."""


_CHECK_FIRST = "Dépôt non confirmé. Vérifiez sur le portail du partenaire avant de renvoyer, pour ne pas déclarer deux fois."


def post_deposit(partner: str, send, reference_keys: tuple) -> tuple:
    """
    Dépose un fichier par `send()` et renvoie (numéro de dépôt, réponse). Le numéro est celui du partenaire, jamais un
    numéro fabriqué : sans lui, la déclaration n'est pas considérée comme envoyée.
    """
    try:
        resp = send()
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code >= 500:
            raise EdiDepositUnconfirmed(f"{partner} a répondu par une erreur {exc.response.status_code}. {_CHECK_FIRST}") from exc
        raise EdiAdapterTransportError(f"{partner} a refusé le dépôt (erreur {exc.response.status_code}) : rien n'a été envoyé.") from exc
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol, httpx.PoolTimeout) as exc:
        raise EdiAdapterTransportError(f"{partner} est injoignable : rien n'a été envoyé ({exc}).") from exc
    except httpx.HTTPError as exc:  # coupure ou délai dépassé une fois l'envoi commencé
        raise EdiDepositUnconfirmed(f"La liaison avec {partner} a été coupée pendant l'envoi. {_CHECK_FIRST}") from exc
    body = _json_object(resp)
    reference = next((str(body[k]).strip() for k in reference_keys if isinstance(body.get(k), (str, int)) and str(body[k]).strip()), "")
    if not reference:
        raise EdiDepositUnconfirmed(f"{partner} a répondu sans numéro de dépôt. {_CHECK_FIRST}")
    return reference, body


def read_acknowledgement(partner: str, fetch) -> dict:
    """Lit un compte rendu par `fetch()`. Un compte rendu sans type connu est refusé : le statut ne change pas."""
    try:
        resp = fetch()
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise EdiAdapterTransportError(f"Compte rendu {partner} indisponible : {exc}") from exc
    body = _json_object(resp)
    ack_type = str(body.get("ack_type") or "").strip().upper()
    if ack_type not in ACK_STATUS:
        raise EdiAdapterTransportError(f"Compte rendu {partner} illisible : le statut de la déclaration n'a pas été modifié.")
    return {**body, "ack_type": ack_type}


def _json_object(resp: httpx.Response) -> dict:
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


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
