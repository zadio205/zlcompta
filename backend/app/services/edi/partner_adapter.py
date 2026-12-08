"""
Adaptateur REST Partenaire EDI (`PartnerApiAdapter`) utilisant `httpx`.
Prêt à être branché sur un partenaire agréé EDI-TDFC (ex. Teledec, jedeclare, etc.)
via les variables d'environnement :
- EDI_PARTNER_BASE_URL
- EDI_PARTNER_API_KEY
- EDI_PARTNER_NAME (optionnel, défaut: "partner")
- EDI_PARTNER_TIMEOUT_SECONDS (optionnel, défaut: 30)
"""
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import httpx
from .base import EdiProvider
from .schemas import EdiDeclarationPivot, EdiStatusResponse, EdiSubmissionResult


class PartnerApiConfigError(RuntimeError):
    """Levée lorsque les identifiants API partenaire (.env) ne sont pas configurés."""


class PartnerApiAdapter(EdiProvider):
    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        partner_name: Optional[str] = None,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.provider_name = partner_name or os.getenv("EDI_PARTNER_NAME", "partner")
        self.base_url = (base_url if base_url is not None else os.getenv("EDI_PARTNER_BASE_URL", "")).rstrip("/")
        self.api_key = api_key if api_key is not None else os.getenv("EDI_PARTNER_API_KEY", "")
        self.timeout = float(
            timeout_seconds if timeout_seconds is not None else os.getenv("EDI_PARTNER_TIMEOUT_SECONDS", "30")
        )
        self._injected_client = http_client

    def _ensure_configured(self) -> None:
        if not self.base_url or not self.api_key:
            raise PartnerApiConfigError(
                "Configuration partenaire EDI incomplète : renseignez EDI_PARTNER_BASE_URL et "
                "EDI_PARTNER_API_KEY dans backend/.env (ou utilisez EDI_PROVIDER_MODE=mock)."
            )

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "X-API-Key": self.api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "ZLCompta-EDI-Gateway/1.0",
        }

    def _map_pivot_to_partner_body(self, payload: EdiDeclarationPivot) -> Dict[str, Any]:
        """
        Point d'adaptation unique entre le Format Pivot Interne ZLCompta et le contrat JSON
        du partenaire REST (ex. Teledec). À ajuster selon la documentation officielle du partenaire.
        """
        return {
            "millesime": payload.millesime,
            "procedure": payload.procedure,
            "form_type": payload.form_type,
            "regime": payload.regime,
            "tax_system": payload.tax_system,
            "fiscal_period": {
                "start_date": payload.period_start.isoformat(),
                "end_date": payload.period_end.isoformat(),
            },
            "declarant": payload.declarant.model_dump(exclude_none=True),
            "forms": payload.forms,
            "metadata": payload.metadata,
        }

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        self._ensure_configured()
        url = f"{self.base_url}{path}"
        if self._injected_client is not None:
            resp = self._injected_client.request(method, url, headers=self._headers(), **kwargs)
            resp.raise_for_status()
            return resp
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.request(method, url, headers=self._headers(), **kwargs)
            resp.raise_for_status()
            return resp

    def validate(self, payload: EdiDeclarationPivot) -> List[dict]:
        resp = self._request("POST", "/declarations/validate", json=self._map_pivot_to_partner_body(payload))
        data = resp.json()
        if isinstance(data, list):
            return data
        return list(data.get("errors") or data.get("issues") or [])

    def submit(self, payload: EdiDeclarationPivot) -> EdiSubmissionResult:
        resp = self._request("POST", "/declarations", json=self._map_pivot_to_partner_body(payload))
        data = resp.json()
        tracking_id = str(data.get("tracking_id") or data.get("id") or data.get("declaration_id") or "")
        if not tracking_id:
            raise RuntimeError("La réponse du partenaire EDI ne contient pas d'identifiant de suivi.")
        raw_status = str(data.get("status", "SUBMITTED")).upper()
        status = raw_status if raw_status in ("DRAFT", "VALIDATED", "SUBMITTED", "ACCEPTED", "REJECTED") else "SUBMITTED"
        return EdiSubmissionResult(
            provider=self.provider_name,
            external_tracking_id=tracking_id,
            status=status,  # type: ignore[arg-type]
            submitted_at=datetime.now(timezone.utc),
            message=str(data.get("message", "Déclaration transmise au partenaire EDI.")),
            raw_response=data,
        )

    def get_status(self, external_tracking_id: str) -> EdiStatusResponse:
        resp = self._request("GET", f"/declarations/{external_tracking_id}/status")
        data = resp.json()
        raw_status = str(data.get("status", "SUBMITTED")).upper()
        status = raw_status if raw_status in ("DRAFT", "VALIDATED", "SUBMITTED", "ACCEPTED", "REJECTED") else "SUBMITTED"
        return EdiStatusResponse(
            provider=self.provider_name,
            external_tracking_id=external_tracking_id,
            status=status,  # type: ignore[arg-type]
            updated_at=datetime.now(timezone.utc),
            rejection_reasons=list(data.get("rejection_reasons") or data.get("errors") or []),
            dgfip_ack_ref=data.get("dgfip_ack_ref") or data.get("ack_reference"),
            receipt_available=bool(data.get("receipt_available", status == "ACCEPTED")),
            raw_response=data,
        )

    def download_receipt(self, external_tracking_id: str) -> bytes:
        resp = self._request("GET", f"/declarations/{external_tracking_id}/receipt")
        return resp.content
