"""
Dialogue avec Super PDP, plateforme agréée de facturation électronique (https://api.superpdp.tech/openapi).

L'entreprise y a son propre compte et y crée une « application » : ses deux identifiants suffisent, sans mot de passe.
Ce module ne connaît ni la base ni les écrans. Chaque échec devient l'une des trois erreurs ci-dessous.
"""
from __future__ import annotations

import os
import re
from typing import Iterator, List, Optional
from urllib.parse import urlsplit

import httpx

API = "https://api.superpdp.tech"
_TIMEOUT = httpx.Timeout(60, connect=10)
_PAGE = 100


class Unreachable(RuntimeError):
    """Pas de réponse exploitable : la demande a pu être reçue. À réessayer plus tard."""


class AccessRemoved(RuntimeError):
    """Identifiants refusés : rien ne sert de réessayer."""


class Refused(RuntimeError):
    """Super PDP a compris la demande et la refuse. Rien n'a été enregistré chez lui."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _api() -> str:
    """Les tests visent une fausse plateforme, qui ne peut être que sur ce poste : les identifiants n'en sortent pas."""
    other = os.environ.get("ZLCOMPTA_SUPERPDP_URL", "")
    return other if urlsplit(other).hostname == "127.0.0.1" else API


class SuperPdp:
    """Session ouverte avec les identifiants d'une application. Le jeton, valable une demi-heure, n'est jamais gardé."""

    def __init__(self, client_id: str, client_secret: str):
        self._credentials = {"client_id": client_id, "client_secret": client_secret}
        self._http = httpx.Client(base_url=_api(), timeout=_TIMEOUT, headers={"user-agent": "ZLCompta"})

    def __enter__(self) -> "SuperPdp":
        try:
            self._sign_in()
        except BaseException:
            self._http.close()
            raise
        return self

    def __exit__(self, *_exc) -> None:
        self._http.close()

    def _send(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            answer = self._http.request(method, path, **kw)
        except httpx.HTTPError:
            raise Unreachable("Super PDP ne répond pas. Vérifiez votre connexion internet.") from None
        if answer.status_code >= 500:
            raise Unreachable("Super PDP est momentanément indisponible.")
        return answer

    def _sign_in(self) -> None:
        answer = self._send("POST", "/oauth2/token", data={"grant_type": "client_credentials", **self._credentials})
        if answer.status_code in (400, 401):
            raise AccessRemoved("Super PDP ne reconnaît pas ces identifiants d'application.")
        self._http.headers["authorization"] = f"Bearer {self._read(answer)['access_token']}"

    @staticmethod
    def _read(answer: httpx.Response) -> dict:
        try:
            content = answer.json()
        except ValueError:
            content = None
        if answer.status_code == 429:
            raise Refused("Super PDP reçoit trop de demandes : réessayez dans quelques minutes.", 429)
        if answer.status_code >= 400:
            message = content.get("message") if isinstance(content, dict) else None
            raise Refused(str(message or f"refus sans explication (code {answer.status_code})")[:900], answer.status_code)
        if not isinstance(content, dict):
            raise Unreachable("Super PDP a envoyé une réponse illisible.")
        return content

    def _call(self, method: str, path: str, **kw) -> httpx.Response:
        answer = self._send(method, path, **kw)
        if answer.status_code == 401:  # jeton expiré
            self._sign_in()
            answer = self._send(method, path, **kw)
        if answer.status_code == 401:
            raise AccessRemoved("Super PDP ne reconnaît plus ces identifiants d'application.")
        return answer

    def _get(self, path: str, **params) -> dict:
        return self._read(self._call("GET", path, params=params))

    # --- Compte ---
    def account(self) -> dict:
        """Entreprise reliée. Tant qu'elle n'est pas vérifiée, toutes les autres demandes sont refusées."""
        if self._get("/v1.beta/oauth2_sessions/me")["company_verification_status"] != "verified":
            raise Refused("Super PDP n'a pas fini de vérifier votre entreprise. Terminez les étapes demandées dans votre compte Super PDP.", 403)
        return self._get("/v1.beta/companies/me")

    def reception_addresses(self) -> List[str]:
        """Adresses ouvertes pour recevoir des factures, sans les adresses techniques de retour."""
        entries = self._get("/v1.beta/directory_entries")["data"]
        return [e["identifier"].removeprefix("0225:") for e in entries if e["identifier"].startswith("0225:") and e["status"] == "created" and not e.get("is_replyto")]

    # --- Factures ---
    def send(self, pdf: bytes, external_id: str, rule: str) -> int:
        params = {"external_id": external_id, "processing_rule": rule}
        return self._read(self._call("POST", "/v1.beta/invoices", params=params, content=pdf, headers={"content-type": "application/pdf"}))["id"]

    def invoices_after(self, last_id: int) -> Iterator[List[dict]]:
        """Factures envoyées et reçues, page par page. Leurs numéros ne font que croître : aucune n'est sautée."""
        yield from self._pages("/v1.beta/invoices", last_id, **{"expand[]": ["en_invoice", "en_invoice.seller", "en_invoice.buyer"]})

    def invoice(self, invoice_id: int) -> dict:
        return self._get(f"/v1.beta/invoices/{invoice_id}")

    def pdf(self, invoice_id: int) -> bytes:
        """Facture lisible ; Super PDP la dessine quand le fournisseur n'a envoyé que des données."""
        answer = self._call("GET", f"/v1.beta/invoices/{invoice_id}", params={"format": "factur-x"})
        if answer.status_code >= 400:
            self._read(answer)
        if not answer.content.startswith(b"%PDF"):
            raise Refused("le fichier de cette facture n'est pas un PDF", 422)
        return answer.content

    # --- Statuts ---
    def events_after(self, last_id: int) -> Iterator[List[dict]]:
        yield from self._pages("/v1.beta/invoice_events", last_id)

    def declare(self, invoice_id: int, code: str, reason: str = "", comment: str = "") -> None:
        body: dict = {"invoice_id": invoice_id, "status_code": code}
        if reason:
            body["details"] = [{"reason": reason, "notes": [{"contents": [{"content": comment}]}]}]
        self._read(self._call("POST", "/v1.beta/invoice_events", json=body))

    def _pages(self, path: str, last_id: int, **params) -> Iterator[List[dict]]:
        while True:
            page = self._get(path, starting_after_id=last_id, limit=_PAGE, **params)
            if page["data"]:
                yield page["data"]
                last_id = page["data"][-1]["id"]
            if not page["has_after"] or not page["data"]:
                return


def event_reason(event: dict) -> tuple[str, str]:
    """Code du motif, et ce que l'autre partie ou la plateforme en a écrit."""
    details = event.get("details") or []
    code = next((d["reason"] for d in details if d.get("reason")), "")
    notes = [c.get("content", "") for d in details for n in d.get("notes") or [] for c in n.get("contents") or []]
    said = [*notes, (event.get("data") or {}).get("reason") or ""]
    return code, re.sub(r"\s+", " ", " ".join(dict.fromkeys(s.strip() for s in said if s and s.strip())))[:900]


def invoice_summary(item: dict) -> Optional[dict]:
    """Ce que ZLCompta garde d'une facture de la plateforme. `None` tant que Super PDP ne l'a pas lue."""
    invoice = item.get("en_invoice")
    if not invoice or not invoice.get("number"):
        return None
    party = invoice.get("seller" if item["direction"] == "in" else "buyer") or {}
    legal = party.get("legal_registration_identifier") or {}
    siren = re.sub(r"\D", "", str(legal.get("value") or ""))[:9]
    total = (invoice.get("totals") or {}).get("total_with_vat")
    return {
        "number": str(invoice["number"])[:60], "party": str(party.get("name") or "")[:200], "siren": siren, "issue_date": invoice.get("issue_date") or None,
        "type_code": str(invoice.get("type_code") or ""), "amount_ttc": float(total) if total not in (None, "") else None,
    }
