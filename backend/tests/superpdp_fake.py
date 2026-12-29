"""
Fausse plateforme Super PDP, sur ce poste : les tests n'envoient jamais rien à la vraie.

Elle suit la spécification publique (api.superpdp.tech/openapi) pour ce qu'utilise ZLCompta, et refuse ce que la vraie refuse.
Lancée seule (`python tests/superpdp_fake.py 18460`), elle sert aux tests du navigateur, qui la pilotent par `/_test/…`.
"""
import io
import json
import re
import sys
import threading
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from facturx import get_facturx_xml_from_pdf  # noqa: E402

from app.services.pdf_engine import build_facturx_hybrid_pdf  # noqa: E402

REFUSAL = {"TX_TVA_ERR", "MONTANTTOTAL_ERR", "CALCUL_ERR", "NON_CONFORME", "DOUBLON", "DEST_ERR", "TRANSAC_INC", "EMMET_INC", "CONTRAT_TERM", "DOUBLE_FACT", "CMD_ERR", "ADR_ERR", "REF_CT_ABSENT"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _find(xml: str, pattern: str) -> str:
    found = re.search(pattern, xml, re.S)
    return found.group(1) if found else ""


def describe(xml: str) -> dict:
    """Ce que Super PDP rend dans `en_invoice`, réduit à ce que lit ZLCompta."""
    day = _find(xml, r"<ram:IssueDateTime>.*?>(\d{8})<")
    party = lambda tag: _find(xml, rf"<ram:{tag}>(.*?)</ram:{tag}>")  # noqa: E731
    name = lambda tag: _find(party(tag), r"<ram:Name>(.*?)</ram:Name>")  # noqa: E731
    siren = lambda tag: _find(party(tag), r"<ram:SpecifiedLegalOrganization>\s*<ram:ID[^>]*>(\d+)<")  # noqa: E731
    return {
        "number": _find(xml, r"<rsm:ExchangedDocument>\s*<ram:ID>(.*?)</ram:ID>"), "type_code": int(_find(xml, r"</ram:ID>\s*<ram:TypeCode>(\d+)<")),
        "issue_date": f"{day[:4]}-{day[4:6]}-{day[6:]}", "currency_code": "EUR",
        "seller": {"name": name("SellerTradeParty"), "legal_registration_identifier": {"value": siren("SellerTradeParty"), "scheme": "0002"}},
        "buyer": {"name": name("BuyerTradeParty")}, "totals": {"total_with_vat": _find(xml, r"<ram:GrandTotalAmount>([\d.-]+)<")},
    }


def supplier_xml(number, siren, buyer):
    """Facture d'un fournisseur équipé d'un logiciel conforme."""
    day = f"{date.today():%Y%m%d}"
    party = lambda tag, name, i: (  # noqa: E731
        f'<ram:{tag}><ram:Name>{name}</ram:Name><ram:SpecifiedLegalOrganization><ram:ID schemeID="0002">{i}</ram:ID></ram:SpecifiedLegalOrganization>'
        f"<ram:PostalTradeAddress><ram:CountryID>FR</ram:CountryID></ram:PostalTradeAddress></ram:{tag}>"
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100" xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100" xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
<rsm:ExchangedDocumentContext><ram:GuidelineSpecifiedDocumentContextParameter><ram:ID>urn:cen.eu:en16931:2017</ram:ID></ram:GuidelineSpecifiedDocumentContextParameter></rsm:ExchangedDocumentContext>
<rsm:ExchangedDocument><ram:ID>{number}</ram:ID><ram:TypeCode>380</ram:TypeCode><ram:IssueDateTime><udt:DateTimeString format="102">{day}</udt:DateTimeString></ram:IssueDateTime></rsm:ExchangedDocument>
<rsm:SupplyChainTradeTransaction><ram:IncludedSupplyChainTradeLineItem><ram:SpecifiedTradeProduct><ram:Name>Planches</ram:Name></ram:SpecifiedTradeProduct></ram:IncludedSupplyChainTradeLineItem>
<ram:ApplicableHeaderTradeAgreement>{party("SellerTradeParty", "Scierie du Nord", siren)}{party("BuyerTradeParty", "Menuiserie Lafarge", buyer)}</ram:ApplicableHeaderTradeAgreement>
<ram:ApplicableHeaderTradeDelivery/><ram:ApplicableHeaderTradeSettlement><ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
<ram:ApplicableTradeTax><ram:CalculatedAmount>200.00</ram:CalculatedAmount><ram:TypeCode>VAT</ram:TypeCode><ram:BasisAmount>1000.00</ram:BasisAmount><ram:CategoryCode>S</ram:CategoryCode><ram:RateApplicablePercent>20.00</ram:RateApplicablePercent></ram:ApplicableTradeTax>
<ram:SpecifiedTradePaymentTerms><ram:DueDateDateTime><udt:DateTimeString format="102">{day}</udt:DateTimeString></ram:DueDateDateTime></ram:SpecifiedTradePaymentTerms>
<ram:SpecifiedTradeSettlementHeaderMonetarySummation><ram:LineTotalAmount>1000.00</ram:LineTotalAmount><ram:TaxBasisTotalAmount>1000.00</ram:TaxBasisTotalAmount><ram:TaxTotalAmount currencyID="EUR">200.00</ram:TaxTotalAmount><ram:GrandTotalAmount>1200.00</ram:GrandTotalAmount><ram:DuePayableAmount>1200.00</ram:DuePayableAmount></ram:SpecifiedTradeSettlementHeaderMonetarySummation>
</ram:ApplicableHeaderTradeSettlement></rsm:SupplyChainTradeTransaction></rsm:CrossIndustryInvoice>"""


class Refusal(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message


class FakePlatform:
    def __init__(self, port: int = 0):
        self.companies, self.apps, self.tokens = {}, {}, {}
        self.invoices, self.events, self.posted = [], [], []
        self.directory = set()  # adresses connues de l'annuaire
        self.down = False
        self.lose_answers = False
        self.calls = []
        self._ids = iter(range(101, 10**6, 7))
        self._lock = threading.RLock()
        self.http = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def start(self) -> "FakePlatform":
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    # --- Pilotage par les tests ---
    def open_account(self, siren: str, name: str = "Menuiserie Lafarge", env: str = "production", verified: bool = True, reception: bool = True, vat_regime: str = "monthly") -> dict:
        number = len(self.companies) + 1
        address = siren if env == "production" else f"315143296_{number}"
        self.companies[number] = {
            "id": number, "env": env, "formal_name": name, "trade_name": name, "number": siren if env == "production" else "000000001",
            "number_scheme": "fr_siren" if env == "production" else "sandbox", "vat_regime": vat_regime, "has_vat_on_debits": False,
            "address": "", "postcode": "", "city": "", "country": "FR", "created_at": _now(),
        }
        self.companies[number]["_"] = {"address": address, "reception": reception, "status": "verified" if verified else "needs_review"}
        self.directory.add(address)
        app = {"client_id": f"app-{number}", "client_secret": f"secret-tres-long-{number}"}
        self.apps[app["client_id"]] = (app["client_secret"], number)
        return {**app, "company": number, "address": address}

    def revoke(self, account: dict) -> None:
        self.apps.pop(account["client_id"], None)
        self.tokens = {t: c for t, c in self.tokens.items() if c != account["company"]}

    def add_event(self, invoice_id: int, code: str, reason: str = "", note: str = "") -> dict:
        details = [{"reason": reason, "notes": [{"contents": [{"content": note}]}] if note else []}] if reason else []
        with self._lock:
            event = {"id": next(self._ids), "invoice_id": invoice_id, "status_code": code, "status_text": code, "created_at": _now(), "data": {}, "details": details}
            self.events.append(event)
        return event

    def process(self, invoice_id: int, *codes: str) -> None:
        for code in codes or ("api:validated", "fr:200", "fr:201", "fr:202"):
            self.add_event(invoice_id, code)

    def deliver(self, account: dict, pdf: bytes, direction: str = "in", external_id: str = "") -> int:
        with self._lock:
            invoice = {"id": next(self._ids), "company_id": account["company"], "created_at": _now(), "direction": direction, "external_id": external_id, "_pdf": pdf, "_xml": xml_of(pdf)}
            self.invoices.append(invoice)
            self.add_event(invoice["id"], "api:received" if direction == "in" else "api:uploaded")
        return invoice["id"]

    def codes(self, invoice_id: int) -> list:
        return [e["status_code"] for e in self.events if e["invoice_id"] == invoice_id]

    # --- Réponses ---
    def _company(self, headers) -> dict:
        token = (headers.get("Authorization") or "").removeprefix("Bearer ")
        if token not in self.tokens:
            raise Refusal(401, "unauthorized")
        return self.companies[self.tokens[token]]

    def answer(self, method: str, path: str, query: dict, headers, body: bytes):
        one = lambda key, default="": query.get(key, [default])[0]  # noqa: E731
        if path == "/oauth2/token":
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            secret, number = self.apps.get(form.get("client_id"), (None, None))
            if form.get("grant_type") != "client_credentials" or secret is None or secret != form.get("client_secret"):
                raise Refusal(401, "invalid_client")
            token = f"jeton-{len(self.tokens) + 1}-{number}"
            self.tokens[token] = number
            return {"access_token": token, "token_type": "bearer", "expires_in": 1800}
        company = self._company(headers)
        private = company["_"]
        public = {k: v for k, v in company.items() if k != "_"}
        if path == "/v1.beta/oauth2_sessions/me":
            return {"client_id": "app", "created_at": _now(), "company_verification_status": private["status"]}
        if private["status"] != "verified":
            raise Refusal(403, "company not verified")
        if path == "/v1.beta/companies/me":
            return public
        if path == "/v1.beta/directory_entries":
            entry = {"id": 1, "company": public, "created_at": _now(), "directory": "peppol", "identifier": f"0225:{private['address']}", "status": "created", "is_replyto": False}
            return {"data": [entry, {**entry, "id": 2, "identifier": f"0225:{private['address']}_replyto", "is_replyto": True}] if private["reception"] else []}
        mine = [i for i in self.invoices if i["company_id"] == company["id"]]
        after, limit = int(one("starting_after_id", "0")), int(one("limit", "100"))
        if path == "/v1.beta/invoices" and method == "GET":
            rows = [i for i in mine if i["id"] > after]
            shown = [{**self._out(i), **({"en_invoice": describe(i["_xml"])} if "en_invoice" in query.get("expand[]", []) else {})} for i in rows[:limit]]
            return {"data": shown, "count": len(rows), "has_after": len(rows) > limit, "has_before": False}
        if path == "/v1.beta/invoices":
            return self._receive(company, headers, one, body)
        single = re.fullmatch(r"/v1\.beta/invoices/(\d+)", path)
        if single:
            invoice = next((i for i in mine if i["id"] == int(single[1])), None)
            if invoice is None:
                raise Refusal(404, "not found")
            return invoice["_pdf"] if one("format") == "factur-x" else {**self._out(invoice), "en_invoice": describe(invoice["_xml"])}
        if path == "/v1.beta/invoice_events" and method == "GET":
            rows = [e for e in self.events if e["id"] > after and any(i["id"] == e["invoice_id"] for i in mine)]
            return {"data": rows[:limit], "has_after": len(rows) > limit}
        if path == "/v1.beta/invoice_events":
            sent = json.loads(body)
            if not any(i["id"] == sent["invoice_id"] for i in mine):
                raise Refusal(400, "invoice not found")
            detail = (sent.get("details") or [{}])[0]
            note = "".join(c["content"] for n in detail.get("notes", []) for c in n["contents"])
            if sent["status_code"] in ("fr:207", "fr:210") and not (detail.get("reason") and note):
                raise Refusal(400, "BR-FR-CDV-15: reason is mandatory")
            if sent["status_code"] == "fr:210" and detail["reason"] not in REFUSAL:
                raise Refusal(400, "BR-FR-CDV-CL-09: reason not allowed")
            return self.add_event(sent["invoice_id"], sent["status_code"], detail.get("reason", ""), note)
        raise Refusal(404, f"route inconnue : {path}")

    @staticmethod
    def _out(invoice: dict) -> dict:
        return {k: v for k, v in invoice.items() if not k.startswith("_")}

    def _receive(self, company: dict, headers, one, body: bytes) -> dict:
        if headers.get("Content-Type") != "application/pdf":
            raise Refusal(400, "unsupported content type")
        xml, external_id = xml_of(body), one("external_id")
        address = lambda tag: re.search(rf'<ram:{tag}>.*?<ram:URIID schemeID="(\w+)">(.*?)</ram:URIID>.*?</ram:{tag}>', xml, re.S)  # noqa: E731
        seller, buyer = address("SellerTradeParty"), address("BuyerTradeParty")
        if len(external_id) > 64 or not seller or not buyer:
            raise Refusal(400, "BR-FR-12: electronic address is mandatory")
        rule = "B2C" if re.search(r"<ram:Content>B2C</ram:Content>\s*<ram:SubjectCode>BAR<", xml) else "B2B"
        if one("processing_rule") != rule:
            raise Refusal(400, f"processing rule mismatch: computed {rule}")
        if rule == "B2B" and (buyer[1] != "0225" or buyer[2] not in self.directory):
            raise Refusal(400, "pre-check: receiver address does not exist in peppol directory")
        invoice_id = self.deliver({"company": company["id"]}, body, "out", external_id)
        self.posted.append({"id": invoice_id, "external_id": external_id, "rule": rule, "xml": xml, "seller": seller[2], "buyer": buyer[2]})
        return self._out(next(i for i in self.invoices if i["id"] == invoice_id))

    def _handler(platform):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _reply(self, status: int, content) -> None:
                raw = content if isinstance(content, bytes) else json.dumps(content).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/pdf" if isinstance(content, bytes) else "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _serve(self) -> None:
                url = urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if url.path.startswith("/_test/"):
                    return self._reply(200, platform.test_call(url.path, body))
                platform.calls.append(f"{self.command} {url.path}")
                if platform.down:
                    return self._reply(503, {"http_status_code": 503, "message": "maintenance"})
                try:
                    content = platform.answer(self.command, url.path, parse_qs(url.query), self.headers, body)
                except Refusal as exc:
                    return self._reply(exc.status, {"http_status_code": exc.status, "message": exc.message})
                if platform.lose_answers and self.command == "POST" and url.path == "/v1.beta/invoices":
                    self.close_connection = True
                    return self.connection.close()
                self._reply(200, content)

            do_GET = do_POST = _serve

        return Handler

    def test_call(self, path: str, body: bytes):
        given = json.loads(body) if body[:1] == b"{" else {}
        if path == "/_test/compte":
            return self.open_account(**given)
        if path == "/_test/annuaire":
            self.directory.add(given["address"])
        elif path == "/_test/statut":
            invoice = next(i for i in reversed(self.invoices) if describe(i["_xml"])["number"] == given["number"])
            self.add_event(invoice["id"], given["code"], given.get("reason", ""), given.get("note", ""))
        elif path == "/_test/livraison":
            self.deliver({"company": given["company"]}, build_facturx_hybrid_pdf(supplier_xml(given["number"], "732829320", given["buyer"])))
        elif path == "/_test/etat":
            return {"envoyees": [describe(p["xml"])["number"] for p in self.posted], "statuts": [e["status_code"] for e in self.events]}
        return {}


def xml_of(pdf: bytes) -> str:
    return get_facturx_xml_from_pdf(io.BytesIO(pdf), check_xsd=False)[1].decode()


if __name__ == "__main__":
    FakePlatform(int(sys.argv[1])).http.serve_forever()
