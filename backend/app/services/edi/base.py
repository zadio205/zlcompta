"""
Interface abstraite (Pattern Adapter) pour les connecteurs de télétransmission EDI-TDFC.
"""
from abc import ABC, abstractmethod
from typing import List
from .schemas import EdiDeclarationPivot, EdiStatusResponse, EdiSubmissionResult


class EdiProvider(ABC):
    """Contrat unique implémenté par chaque adaptateur EDI (Mock local, Teledec, jedeclare, etc.)."""

    provider_name: str = "abstract"

    @abstractmethod
    def validate(self, payload: EdiDeclarationPivot) -> List[dict]:
        """
        Exécute les contrôles pré-envoi (SIREN/ROF, structure, conformité partenaire).
        Retourne une liste d'anomalies (`{"code", "severity": "ERROR"|"WARNING", "message", "field"}`).
        Une liste vide (ou sans sévérité ERROR) indique un dossier recevable.
        """

    @abstractmethod
    def submit(self, payload: EdiDeclarationPivot) -> EdiSubmissionResult:
        """Transmet le payload pivot au partenaire EDI et retourne le suivi initial (`SUBMITTED`)."""

    @abstractmethod
    def get_status(self, external_tracking_id: str) -> EdiStatusResponse:
        """Interroge le partenaire EDI pour récupérer l'état actualisé d'une télétransmission."""

    @abstractmethod
    def download_receipt(self, external_tracking_id: str) -> bytes:
        """Télécharge l'accusé de réception officiel (PDF) auprès du partenaire EDI."""
