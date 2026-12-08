"""
Adaptateur WebService `jedeclare.com` (`JeDeclareAdapter`) :
- Mode `PRODUCTION` : appel HTTP via `httpx` vers le WebService jedeclare.com (dépôt fichier `.edi` + polling CR ADS/ACS/ARS).
- Mode `SANDBOX` : simulateur local réaliste reproduisant fidèlement le cycle jedeclare.com
  (`ENVOYE_ADS` -> `ACCEPTE_ACS` ou `REJETE_ARS`) pour tester sans identifiants de production.
"""
import base64
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Optional
import httpx
from .base import EdiAckRecord, EdiAdapterTransportError, EdiProviderAdapter, EdiSendResponse


class JeDeclareAdapter(EdiProviderAdapter):
    """Connecteur EDI-TDFC & EDI-TVA pour le portail jedeclare.com (OEC / Infogreffe)."""

    partner_code = "JEDECLARE"
    default_endpoint_url = "https://ws.jedeclare.com/v2"

    def _auth_headers(self) -> dict:
        raw = f"{self.login}:{self.password}".encode("utf-8")
        token = base64.b64encode(raw).decode("ascii")
        headers = {
            "Authorization": f"Basic {token}",
            "Accept": "application/json",
            "User-Agent": "ZLCompta-EDI/1.0 (EDIFICAS-D00B)",
        }
        if self.partner_number:
            headers["X-JeDeclare-Partner"] = self.partner_number
        if self.sender_siret:
            headers["X-JeDeclare-Sender-Siret"] = self.sender_siret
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
                    "Identifiant et mot de passe jedeclare.com obligatoires en mode PRODUCTION."
                )
            try:
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(
                        f"{self.endpoint_url}/edificas/{flow_u.lower()}/deposit",
                        headers=self._auth_headers(),
                        files={"file": (filename, edi_content.encode("utf-8"), "application/edifact")},
                        data={
                            "flow_type": flow_u,
                            "sender_siret": self.sender_siret,
                            "partner_number": self.partner_number,
                        },
                    )
                    resp.raise_for_status()
                    body = resp.json()
            except httpx.HTTPError as exc:
                raise EdiAdapterTransportError(f"Erreur WebService jedeclare.com : {exc}") from exc

            tracking_id = str(body.get("tracking_id") or body.get("id_depot") or f"JDC-{uuid.uuid4().hex[:10].upper()}")
            ack = EdiAckRecord(
                ack_type="ADS",
                status="ENVOYE_ADS",
                code=str(body.get("code", "ADS-200")),
                message=str(body.get("message", f"Dépôt jedeclare.com enregistré ({filename}) — ADS émis.")),
                timestamp=str(body.get("timestamp", now_iso)),
                dgfip_ref=body.get("dgfip_ref"),
            )
            return EdiSendResponse(
                partner=self.partner_code,
                external_tracking_id=tracking_id,
                status="ENVOYE_ADS",
                ack=ack,
            )

        # Mode SANDBOX local (simulation complète jedeclare.com)
        digest = hashlib.sha256(edi_content.encode("utf-8")).hexdigest()[:8].upper()
        tracking_id = f"JDC-{flow_u}-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{digest}"
        ack = EdiAckRecord(
            ack_type="ADS",
            status="ENVOYE_ADS",
            code="ADS-JDC-001",
            message=(
                f"[jedeclare.com SANDBOX] Fichier {filename} reçu et validé syntaxiquement (CONTRL OK). "
                f"En attente du compte rendu DGFiP (ACS/ARS) — N° dépôt {tracking_id}."
            ),
            timestamp=now_iso,
            dgfip_ref=f"ADS-{digest}",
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
                        f"{self.endpoint_url}/edificas/cr/{external_tracking_id}",
                        headers=self._auth_headers(),
                    )
                    resp.raise_for_status()
                    body = resp.json()
            except httpx.HTTPError as exc:
                raise EdiAdapterTransportError(f"Erreur polling CR jedeclare.com : {exc}") from exc

            ack_type = str(body.get("ack_type", "ADS")).upper()
            status_map = {"ACS": "ACCEPTE_ACS", "ARS": "REJETE_ARS", "ADS": "ENVOYE_ADS"}
            return EdiAckRecord(
                ack_type=ack_type,
                status=status_map.get(ack_type, "ENVOYE_ADS"),
                code=str(body.get("code", f"{ack_type}-JDC")),
                message=str(body.get("message", "Compte rendu récupéré depuis jedeclare.com.")),
                timestamp=str(body.get("timestamp", now_iso)),
                dgfip_ref=body.get("dgfip_ref"),
                rejection_reasons=list(body.get("rejection_reasons", [])),
            )

        # Mode SANDBOX local
        outcome = (simulate_outcome or "ACS").strip().upper()
        ref_tail = external_tracking_id[-8:] if len(external_tracking_id) >= 8 else external_tracking_id
        if outcome in ("ARS", "REJECTED", "REJETE_ARS"):
            return EdiAckRecord(
                ack_type="ARS",
                status="REJETE_ARS",
                code="ARS-DGFIP-412",
                message=(
                    f"[jedeclare.com SANDBOX] Rejet DGFiP (ARS) sur le dépôt {external_tracking_id} : "
                    "anomalie bloquante simulée sur l'identification ROF / période."
                ),
                timestamp=now_iso,
                dgfip_ref=f"ARS-JDC-{ref_tail}",
                rejection_reasons=[
                    "[DGFiP-412] Référence d'Obligation Fiscale (ROF) non rattachée à la période déclarée (simulation ARS)."
                ],
            )
        return EdiAckRecord(
            ack_type="ACS",
            status="ACCEPTE_ACS",
            code="ACS-DGFIP-000",
            message=(
                f"[jedeclare.com SANDBOX] Compte rendu positif DGFiP (ACS) reçu pour {external_tracking_id} "
                f"— Déclaration {flow_type} intégrée par la DGFiP."
            ),
            timestamp=now_iso,
            dgfip_ref=f"DGFIP-ACS-{ref_tail}",
        )
