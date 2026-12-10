"""
Client HTTP minimal pour l'API REST OpenSign (https://docs.opensignlabs.com/docs/API-docs/intro).

Configuration exclusivement par variables d'environnement (aucun secret en base ni dans le code) :

- ``OPENSIGN_API_TOKEN``      : jeton API (OpenSign → Paramètres → API Token). Obligatoire.
- ``OPENSIGN_API_URL``        : URL de base de l'API.
                                 Auto-hébergé avec ZLCompta (deploy/opensign) : http://localhost:3001/api/v1 (défaut)
                                 Instance du cabinet : https://<votre-instance>/api/v1
                                 Cloud OpenSign : https://app.opensignlabs.com/api/v1
- ``OPENSIGN_WEBHOOK_SECRET`` : secret partagé ajouté à l'URL du webhook (``?token=...``).
- ``OPENSIGN_TIMEOUT_SECONDS``: délai réseau (défaut 30 s).
- ``OPENSIGN_EXPIRY_DAYS``    : délai de signature par défaut en jours (défaut 15).
"""
from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

# Par défaut : l'instance OpenSign auto-hébergée fournie dans deploy/opensign (docker compose).
DEFAULT_API_URL = "http://localhost:3001/api/v1"


class OpenSignError(Exception):
    """Erreur renvoyée par OpenSign ou par la couche réseau."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class OpenSignNotConfigured(OpenSignError):
    pass


@dataclass
class OpenSignSettings:
    api_token: str
    api_url: str
    webhook_secret: str
    timeout: float
    expiry_days: int

    @property
    def configured(self) -> bool:
        return bool(self.api_token)

    @classmethod
    def from_env(cls) -> "OpenSignSettings":
        def _int(name: str, default: int) -> int:
            try:
                return int(os.environ.get(name, "").strip() or default)
            except ValueError:
                return default

        def _float(name: str, default: float) -> float:
            try:
                return float(os.environ.get(name, "").strip() or default)
            except ValueError:
                return default

        return cls(
            api_token=os.environ.get("OPENSIGN_API_TOKEN", "").strip(),
            api_url=(os.environ.get("OPENSIGN_API_URL", "").strip() or DEFAULT_API_URL).rstrip("/"),
            webhook_secret=os.environ.get("OPENSIGN_WEBHOOK_SECRET", "").strip(),
            timeout=_float("OPENSIGN_TIMEOUT_SECONDS", 30.0),
            expiry_days=max(1, _int("OPENSIGN_EXPIRY_DAYS", 15)),
        )


# Transport injectable (tests unitaires : httpx.MockTransport)
_transport_override: Optional[httpx.BaseTransport] = None


def set_transport_for_tests(transport: Optional[httpx.BaseTransport]) -> None:
    global _transport_override
    _transport_override = transport


class OpenSignClient:
    def __init__(self, settings: Optional[OpenSignSettings] = None):
        self.settings = settings or OpenSignSettings.from_env()
        if not self.settings.configured:
            raise OpenSignNotConfigured(
                "OpenSign n'est pas configuré : définissez la variable d'environnement OPENSIGN_API_TOKEN."
            )

    def _client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {
            "base_url": self.settings.api_url,
            "timeout": self.settings.timeout,
            "headers": {
                "x-api-token": self.settings.api_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        }
        if _transport_override is not None:
            kwargs["transport"] = _transport_override
        return httpx.Client(**kwargs)

    @staticmethod
    def _handle(resp: httpx.Response) -> Dict[str, Any]:
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400 or (isinstance(data, dict) and data.get("error")):
            msg = (data.get("error") if isinstance(data, dict) else None) or resp.text[:300] or f"HTTP {resp.status_code}"
            raise OpenSignError(f"OpenSign : {msg}", status_code=resp.status_code)
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            # Certaines versions encapsulent la réponse dans "result"
            return data["result"]
        return data if isinstance(data, dict) else {"data": data}

    def _request(self, method: str, path: str, **kwargs) -> Dict[str, Any]:
        try:
            with self._client() as client:
                resp = client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise OpenSignError(f"OpenSign injoignable : {exc}") from exc
        return self._handle(resp)

    # ------------------------------------------------------------------ API

    def create_document(
        self,
        pdf_bytes: bytes,
        title: str,
        signers: List[Dict[str, Any]],
        note: str = "",
        description: str = "",
        expiry_days: Optional[int] = None,
        send_in_order: bool = True,
        send_email: bool = True,
        email_subject: str = "",
        email_body: str = "",
    ) -> Dict[str, Any]:
        """POST /createdocument — crée le document et envoie les invitations de signature."""
        body: Dict[str, Any] = {
            "file": base64.b64encode(pdf_bytes).decode("ascii"),
            "title": title[:250],
            "note": note,
            "description": description,
            "timeToCompleteDays": int(expiry_days or self.settings.expiry_days),
            "signers": signers,
            "sendInOrder": send_in_order,
            "send_email": send_email,
        }
        if email_subject:
            body["email_subject"] = email_subject
        if email_body:
            body["email_body"] = email_body
        return self._request("POST", "/createdocument", json=body)

    def get_document(self, document_id: str) -> Dict[str, Any]:
        """GET /document/{id} — détails, statut et URL du PDF signé."""
        return self._request("GET", f"/document/{document_id}")

    def revoke_document(self, document_id: str) -> Dict[str, Any]:
        """POST /document/{id} — révoque la demande de signature."""
        return self._request("POST", f"/document/{document_id}")

    def download(self, url: str) -> bytes:
        """Télécharge le PDF signé (URL renvoyée par l'API OpenSign, jamais par le webhook)."""
        if not url.lower().startswith(("https://", "http://")):
            raise OpenSignError("URL de fichier signé invalide.")
        kwargs: Dict[str, Any] = {"timeout": self.settings.timeout, "follow_redirects": True}
        if _transport_override is not None:
            kwargs["transport"] = _transport_override
        try:
            with httpx.Client(**kwargs) as client:
                resp = client.get(url)
        except httpx.HTTPError as exc:
            raise OpenSignError(f"Téléchargement du PDF signé impossible : {exc}") from exc
        if resp.status_code >= 400:
            raise OpenSignError(f"Téléchargement du PDF signé impossible (HTTP {resp.status_code}).", resp.status_code)
        if not resp.content.startswith(b"%PDF"):
            raise OpenSignError("Le fichier signé reçu n'est pas un PDF.")
        return resp.content


# ---------------------------------------------------------------------- statuts

# Statut interne ZLCompta ← évènement / statut OpenSign
EVENT_STATUS_MAP = {
    "created": "ENVOYE",
    "sent": "ENVOYE",
    "inprogress": "ENVOYE",
    "in-progress": "ENVOYE",
    "viewed": "VU",
    "signed": "SIGNE_PARTIEL",
    "completed": "SIGNE",
    "declined": "REFUSE",
    "expired": "EXPIRE",
    "revoked": "ANNULE",
}

# Les statuts finaux ne peuvent plus régresser (un "viewed" tardif ne défait pas un "completed")
FINAL_STATUSES = {"SIGNE", "REFUSE", "EXPIRE", "ANNULE"}
STATUS_RANK = {"BROUILLON": 0, "ERREUR": 0, "ENVOYE": 1, "VU": 2, "SIGNE_PARTIEL": 3}


def status_from_document(doc: Dict[str, Any]) -> Optional[str]:
    """Déduit le statut interne à partir de la réponse GET /document/{id} (tolérant aux versions d'API)."""
    raw = str(doc.get("status") or doc.get("Status") or "").strip().lower()
    if raw in EVENT_STATUS_MAP:
        return EVENT_STATUS_MAP[raw]
    if doc.get("IsCompleted") or doc.get("isCompleted") or doc.get("is_completed"):
        return "SIGNE"
    if doc.get("IsDeclined") or doc.get("isDeclined") or doc.get("is_declined"):
        return "REFUSE"
    if doc.get("IsArchive") or doc.get("revoked"):
        return "ANNULE"
    if doc.get("certificate") or doc.get("CertificateUrl") or doc.get("certificate_url"):
        return "SIGNE"
    return None


def signed_file_url_from_document(doc: Dict[str, Any]) -> str:
    for key in ("file", "SignedUrl", "signedUrl", "signed_url", "URL", "url"):
        val = doc.get(key)
        if isinstance(val, str) and val.lower().startswith("http"):
            return val
    return ""


def certificate_url_from_document(doc: Dict[str, Any]) -> str:
    for key in ("certificate", "CertificateUrl", "certificate_url", "certificateUrl"):
        val = doc.get(key)
        if isinstance(val, str) and val.lower().startswith("http"):
            return val
    return ""
