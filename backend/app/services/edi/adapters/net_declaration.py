"""
Adaptateur WebService `Net-Déclaration` (`NetDeclarationAdapter`) :
- Mode `PRODUCTION` : client REST `httpx` vers l'API Net-Déclaration (payload base64 `.edi` + polling CR ADS/ACS/ARS).
- Mode `SANDBOX` : simulateur local fidèle du cycle `ENVOYE_ADS -> ACCEPTE_ACS | REJETE_ARS`.
"""
import base64
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Optional
import httpx
from .base import EdiAckRecord, EdiAdapterTransportError, EdiProviderAdapter, EdiSendResponse


class NetDeclarationAdapter(EdiProviderAdapter):
    """Connecteur EDI-TDFC & EDI-TVA pour le partenaire Net-Déclaration."""

    partner_code = "NET_DECLARATION"
    default_endpoint_url = "https://api.net-declaration.fr/v1"

    def _auth_headers(self) -> dict:
        headers = {
            "Authorization": f"Bearer {self.password}",
            "X-ND-Login": self.login,
            "X-ND-Sender-Siret": self.sender_siret,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ZLCompta-EDI/1.0 (EDIFICAS-D00B)",
        }
        if self.partner_number:
            headers["X-ND-Partner-Id"] = self.partner_number
        return headers

    def send_edi_file(
        self,
        flow_type: str,
        filename: str,
        edi_content: str,
        metadata: Optional[dict] = None,
    ) -> EdiSendResponse:
        now_iso = datetime.now(timezone.utc).isoformat()
        flow_u = (flow_type or "TDFC").upper()

        if self.environment == "PRODUCTION":
            if not self.login or not self.password:
                raise EdiAdapterTransportError(
                    "Identifiant et clé/mot de passe Net-Déclaration obligatoires en mode PRODUCTION."
                )
            payload = {
                "flow_type": flow_u,
                "filename": filename,
                "sender_siret": self.sender_siret,
                "partner_number": self.partner_number,
                "edi_base64": base64.b64encode(edi_content.encode("utf-8")).decode("ascii"),
                "metadata": metadata or {},
            }
            try:
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(
                        f"{self.endpoint_url}/transmissions/{flow_u.lower()}",
                        headers=self._auth_headers(),
                        json=payload,
                    )
                    resp.raise_for_status()
                    body = resp.json()
            except httpx.HTTPError as exc:
                raise EdiAdapterTransportError(f"Erreur API Net-Déclaration : {exc}") from exc

            tracking_id = str(body.get("tracking_id") or body.get("reference") or f"NDC-{uuid.uuid4().hex[:10].upper()}")
            ack = EdiAckRecord(
                ack_type="ADS",
                status="ENVOYE_ADS",
                code=str(body.get("code", "ADS-ND-200")),
                message=str(body.get("message", f"Transmission Net-Déclaration déposée ({filename}) — ADS émis.")),
                timestamp=str(body.get("timestamp", now_iso)),
                dgfip_ref=body.get("dgfip_ref"),
            )
            return EdiSendResponse(
                partner=self.partner_code,
                external_tracking_id=tracking_id,
                status="ENVOYE_ADS",
                ack=ack,
            )

        # Mode SANDBOX local
        digest = hashlib.sha256(edi_content.encode("utf-8")).hexdigest()[:8].upper()
        tracking_id = f"NDC-{flow_u}-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{digest}"
        ack = EdiAckRecord(
            ack_type="ADS",
            status="ENVOYE_ADS",
            code="ADS-ND-001",
            message=(
                f"[Net-Déclaration SANDBOX] Flux {flow_u} ({filename}) pris en charge par la passerelle EDIFICAS. "
                f"ADS émis sous la référence {tracking_id}."
            ),
            timestamp=now_iso,
            dgfip_ref=f"ADS-ND-{digest}",
        )
        return EdiSendResponse(
            partner=self.partner_code,
            external_tracking_id=tracking_id,
            status="ENVOYE_ADS",
            ack=ack,
        )

    def fetch_acknowledgements(
        self,
        external_tracking_id: str,
        flow_type: str = "TDFC",
        simulate_outcome: Optional[str] = None,
    ) -> EdiAckRecord:
        now_iso = datetime.now(timezone.utc).isoformat()

        if self.environment == "PRODUCTION":
            try:
                with httpx.Client(timeout=20.0) as client:
                    resp = client.get(
                        f"{self.endpoint_url}/transmissions/{external_tracking_id}/acknowledgements",
                        headers=self._auth_headers(),
                    )
                    resp.raise_for_status()
                    body = resp.json()
            except httpx.HTTPError as exc:
                raise EdiAdapterTransportError(f"Erreur polling CR Net-Déclaration : {exc}") from exc

            ack_type = str(body.get("ack_type", "ADS")).upper()
            status_map = {"ACS": "ACCEPTE_ACS", "ARS": "REJETE_ARS", "ADS": "ENVOYE_ADS"}
            return EdiAckRecord(
                ack_type=ack_type,
                status=status_map.get(ack_type, "ENVOYE_ADS"),
                code=str(body.get("code", f"{ack_type}-ND")),
                message=str(body.get("message", "Compte rendu récupéré depuis Net-Déclaration.")),
                timestamp=str(body.get("timestamp", now_iso)),
                dgfip_ref=body.get("dgfip_ref"),
                rejection_reasons=list(body.get("rejection_reasons", [])),
            )

        outcome = (simulate_outcome or "ACS").strip().upper()
        ref_tail = external_tracking_id[-8:] if len(external_tracking_id) >= 8 else external_tracking_id
        if outcome in ("ARS", "REJECTED", "REJETE_ARS"):
            return EdiAckRecord(
                ack_type="ARS",
                status="REJETE_ARS",
                code="ARS-ND-508",
                message=(
                    f"[Net-Déclaration SANDBOX] Compte rendu négatif DGFiP (ARS) pour {external_tracking_id} : "
                    "rejet simulé sur contrôle de cohérence inter-tableaux."
                ),
                timestamp=now_iso,
                dgfip_ref=f"ARS-ND-{ref_tail}",
                rejection_reasons=[
                    "[DGFiP-508] Incohérence détectée par la chaîne de contrôle DGFiP (simulation ARS)."
                ],
            )
        return EdiAckRecord(
            ack_type="ACS",
            status="ACCEPTE_ACS",
            code="ACS-ND-000",
            message=(
                f"[Net-Déclaration SANDBOX] Compte rendu positif DGFiP (ACS) confirmé pour {external_tracking_id} "
                f"— Flux {flow_type} accepté et archivé."
            ),
            timestamp=now_iso,
            dgfip_ref=f"DGFIP-ND-{ref_tail}",
        )
