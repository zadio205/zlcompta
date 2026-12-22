"""Tests complets de conformité du module Banque :
- 6 formats de relevés (CFONB 120, CAMT.053 XML, MT940 SWIFT, OFX/QFX, CSV FR Débit/Crédit, Excel .xlsx) + détection AUTO
- Déduplication IBAN normalisé & non-double-comptage du solde relevé sur même IBAN (Powens + EBICS)
- Powens API v2 LIVE (mock httpx) : échange OAuth, /accounts, /transactions, 401 -> SCA_REQUIRED, erreur 400 si token manquant
- Webhook Powens HMAC-SHA256 : rejet 401 signature invalide, ingestion réelle transactions & solde si signature valide
- Comptabilisation normative : multi-512, TVA sur règle (445660/445710), label_override, auto-lettrage 411000,
  gardes exercice clôturé & hors exercice, unreconcile brouillard vs blocage PAF sur écriture validée, PDF valide.
"""
import io
import json
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import openpyxl
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import (
    CommercialDoc,
    EntryLine,
    FiscalYear,
    JournalEntry,
    ThirdParty,
)
from app.services.banking import (
    build_sample_cfonb120_jedeclare,
    compute_powens_hmac,
)


def _create_company(client: TestClient, name: str, siren: str, siret: str, iban: str = "FR76 3000 4008 1200 0102 4589 652") -> tuple[int, int]:
    r = client.post(
        "/api/companies",
        json={
            "name": name,
            "siren": siren,
            "siret": siret,
            "legal_form": "SAS",
            "tax_regime": "REEL_NORMAL",
            "tax_system": "IS",
            "tva_regime": "CA3_MENSUEL",
            "initial_millesime": 2025,
            "iban": iban,
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    return data["id"], data["fiscal_years"][0]["id"]


def test_bank_import_all_formats_and_auto_detection():
    with TestClient(app) as client:
        cid, fyid = _create_company(client, "SAS Imports Bancaires", "712345602", "71234560200015", iban="FR7630004008120009998887771")
        conn_r = client.post(
            f"/api/companies/{cid}/banking/connections",
            json={
                "provider": "EBICS_JEDECLARE",
                "mode": "SIMULATOR",
                "bank_name": "BNP Test",
                "iban": "FR76 3000 4008 1200 0999 8887 771",
                "account_num": "512100",
            },
        )
        assert conn_r.status_code == 200
        conn_id = conn_r.json()["id"]

        # 1. CFONB 120 (AUTO) -> overpunch + contrôle soldes + maj bank_balance
        cfonb_bytes = build_sample_cfonb120_jedeclare("FR7630004008120009998887771").encode("ascii")
        r1 = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=AUTO&connection_id={conn_id}",
            files={"file": ("releve.txt", cfonb_bytes, "text/plain")},
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["report"]["format"] == "CFONB 120"
        assert d1["report"]["balance_check_ok"] is True
        assert d1["report"]["updated_connection_balance"] == 102660.0
        assert d1["inserted"] == 3

        # Re-import identique sans espaces vs avec espaces -> 0 inséré, 3 doublons
        r1_dup = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=CFONB120",
            files={"file": ("releve.txt", cfonb_bytes, "text/plain")},
        )
        assert r1_dup.status_code == 200
        assert r1_dup.json()["inserted"] == 0
        assert r1_dup.json()["skipped_duplicates"] == 3

        # 2. CAMT.053 XML valide (avec OPBD/CLBD, DtTm, Dbtr/Cdtr)
        camt_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">
          <BkToCstmrStmt>
            <Stmt>
              <Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
              <Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1350.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
              <Ntry>
                <Amt Ccy="EUR">500.00</Amt>
                <CdtDbtInd>CRDT</CdtDbtInd>
                <BookgDt><DtTm>2025-05-10T08:30:00Z</DtTm></BookgDt>
                <AcctSvcrRef>CAMT-REF-1</AcctSvcrRef>
                <NtryDtls><TxDtls>
                  <RltdPties><Dbtr><Nm>Client Alpha</Nm></Dbtr></RltdPties>
                  <RmtInf><Ustrd>Facture F-2025-10</Ustrd></RmtInf>
                </TxDtls></NtryDtls>
              </Ntry>
              <Ntry>
                <Amt Ccy="EUR">150.00</Amt>
                <CdtDbtInd>DBIT</CdtDbtInd>
                <BookgDt><Dt>2025-05-12</Dt></BookgDt>
                <AcctSvcrRef>CAMT-REF-2</AcctSvcrRef>
                <NtryDtls><TxDtls>
                  <RltdPties><Cdtr><Nm>OVHcloud</Nm></Cdtr></RltdPties>
                  <RmtInf><Ustrd>Hébergement VPS</Ustrd></RmtInf>
                </TxDtls></NtryDtls>
              </Ntry>
            </Stmt>
          </BkToCstmrStmt>
        </Document>""".encode("utf-8")
        r2 = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=AUTO&connection_id={conn_id}",
            files={"file": ("extrait.xml", camt_xml, "application/xml")},
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["report"]["format"] == "CAMT.053 (ISO 20022)"
        assert r2.json()["report"]["balance_check_ok"] is True
        assert r2.json()["report"]["old_balance_eur"] == 1000.0
        assert r2.json()["report"]["new_balance_eur"] == 1350.0
        assert r2.json()["inserted"] == 2

        # CAMT.053 malformé -> 400 (jamais 500)
        r_bad_xml = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=CAMT053",
            files={"file": ("broken.xml", b"<BkToCstmrStmt><broken", "application/xml")},
        )
        assert r_bad_xml.status_code == 400

        # 3. MT940 SWIFT (:60F:, :62F:, RC/RD, :86: multi-lignes)
        mt940 = (
            ":20:STMT2025\n"
            ":60F:C250601EUR2000,00\n"
            ":61:2506050605C500,00NTRFNONREF\n"
            ":86:VIR CLIENT BETA\n"
            "SUITE LIBELLE FACTURE 88\n"
            ":61:2506060606RC100,00NTRFNONREF\n"
            ":86:EXTOURNE CREDIT\n"
            ":61:2506070607RD40,00NTRFNONREF\n"
            ":86:REMBOURSEMENT FRAIS\n"
            ":62F:C250630EUR2440,00\n"
        ).encode("utf-8")
        r3 = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=AUTO&connection_id={conn_id}",
            files={"file": ("extrait.sta", mt940, "text/plain")},
        )
        assert r3.status_code == 200, r3.text
        assert r3.json()["report"]["format"] == "MT940 (SWIFT)"
        assert r3.json()["report"]["balance_check_ok"] is True
        assert r3.json()["report"]["sum_movements_eur"] == 440.0  # +500 - 100 + 40
        assert r3.json()["inserted"] == 3

        # 4. CSV français (CP1252, lignes d'en-tête préliminaires, DD/MM/YYYY, Débit/Crédit séparés, €)
        csv_fr = (
            "Banque Populaire;Relevé de compte\n"
            "Solde au;30/06/2025;2 440,00 €\n"
            "Date opération;Libellé;Débit;Crédit\n"
            "15/07/2025;Frais télécom Orange;1\u00a0200,00 €;\n"
            "18/07/2025;Règlement client Gamma;;3\u00a0000,50 €\n"
        ).encode("cp1252")
        r4 = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=AUTO&connection_id={conn_id}",
            files={"file": ("releve_fr.csv", csv_fr, "text/csv")},
        )
        assert r4.status_code == 200, r4.text
        assert r4.json()["report"]["format"] == "CSV"
        assert r4.json()["inserted"] == 2
        assert r4.json()["report"]["sum_movements_eur"] == 1800.5

        # 5. OFX / QFX (SGML)
        ofx = (
            "OFXHEADER:100\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR\n"
            "<BANKTRANLIST>\n"
            "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20250802<TRNAMT>-75.40<FITID>OFX-1<NAME>SNCF VOYAGEURS<MEMO>Billet Lyon\n"
            "</BANKTRANLIST>\n"
            "<LEDGERBAL><BALAMT>4165.10<DTASOF>20250831</LEDGERBAL>\n"
            "</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"
        ).encode("utf-8")
        r5 = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=AUTO&connection_id={conn_id}",
            files={"file": ("releve.ofx", ofx, "application/octet-stream")},
        )
        assert r5.status_code == 200, r5.text
        assert r5.json()["report"]["format"] == "OFX / QFX"
        assert r5.json()["report"]["new_balance_eur"] == 4165.10
        assert r5.json()["inserted"] == 1

        # 6. Excel (.xlsx)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Date", "Libellé", "Débit", "Crédit"])
        ws.append([date(2025, 9, 10), "Loyer Bureau", 850.0, None])
        ws.append([date(2025, 9, 12), "Virement Client Delta", None, 2100.0])
        buf = io.BytesIO()
        wb.save(buf)
        r6 = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=AUTO&connection_id={conn_id}",
            files={"file": ("banque.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r6.status_code == 200, r6.text
        assert r6.json()["report"]["format"] == "Excel (.xlsx)"
        assert r6.json()["inserted"] == 2
        assert r6.json()["report"]["sum_movements_eur"] == 1250.0

        # Vérifier qu'une seconde connexion Powens sur le même IBAN ne double-compte PAS le solde
        # (la synchro simulée étant interdite sur un dossier réel, on simule 2 connexions avec soldes distincts)
        c2 = client.post(
            f"/api/companies/{cid}/banking/connections",
            json={
                "provider": "POWENS",
                "mode": "SIMULATOR",
                "bank_name": "BNP Powens",
                "iban": "FR7630004008120009998887771",
                "account_num": "512100",
            },
        ).json()
        assert client.post(f"/api/companies/{cid}/banking/connections/{c2['id']}/sync").status_code == 409
        from datetime import datetime as _dt
        from app.database import SessionLocal as _SL
        from app.models import BankConnection as _BC
        with _SL() as _db:
            bc1 = _db.get(_BC, conn_id)
            bc2 = _db.get(_BC, c2["id"])
            bc1.bank_balance, bc1.last_sync_at = 4165.10, _dt(2025, 10, 1)
            bc2.bank_balance, bc2.last_sync_at = 109450.00, _dt(2025, 10, 2)
            _db.commit()
        state = client.get(f"/api/companies/{cid}/banking/state?fiscal_year_id={fyid}").json()
        # Même IBAN -> une seule valeur retenue (109 450.00 €, la plus récente, pas 109 450 + 4 165.10)
        assert state["solde_releve_bancaire"] == 109450.00

        # Vérifier l'export PDF rapprochement
        pdf_r = client.get(f"/api/companies/{cid}/banking/reconciliation/pdf?fiscal_year_id={fyid}")
        assert pdf_r.status_code == 200
        assert pdf_r.content.startswith(b"%PDF-")


def test_powens_live_oauth_sync_sca_and_webhook_ingestion():
    with TestClient(app) as client:
        cid, fyid = _create_company(client, "SAS Powens Live", "712345610", "71234561000018", iban="FR7612345678901234567890123")
        conn = client.post(
            f"/api/companies/{cid}/banking/connections",
            json={
                "provider": "POWENS",
                "mode": "LIVE",
                "bank_name": "Qonto Live",
                "iban": "FR7612345678901234567890123",
                "config_domain": "demo-live.biapi.pro",
                "config_client_id": "cid-123",
                "config_client_secret": "sec-456",
                "redirect_uri": "http://127.0.0.1:5173/",
                "webhook_secret": "my-hmac-secret-0123",
            },
        ).json()
        conn_id = conn["id"]
        assert conn["has_client_secret"] is True
        assert conn["has_access_token"] is False
        assert "access_token" not in conn

        # LIVE sans access_token -> 400
        r_no_tok = client.post(f"/api/companies/{cid}/banking/connections/{conn_id}/sync")
        assert r_no_tok.status_code == 400

        # Webview URL officielle
        wv = client.get(f"/api/companies/{cid}/banking/connections/{conn_id}/powens-webview-url").json()
        assert "https://webview.powens.com/fr/connect" in wv["webview_url"]
        assert "client_id=cid-123" in wv["webview_url"]

        # Mock OAuth exchange + LIVE sync
        mock_http = MagicMock()
        mock_http.__enter__.return_value = mock_http

        tok_resp = MagicMock(status_code=200)
        tok_resp.json.return_value = {"access_token": "powens-live-token-xyz"}
        mock_http.post.return_value = tok_resp

        with patch("app.services.banking.httpx.Client", return_value=mock_http):
            ex = client.post(
                f"/api/companies/{cid}/banking/connections/{conn_id}/powens-exchange-code",
                json={"code": "oauth-code-99"},
            )
        assert ex.status_code == 200
        assert ex.json()["has_access_token"] is True

        # Mock accounts + transactions sync
        acc_resp = MagicMock(status_code=200)
        acc_resp.json.return_value = {"accounts": [{"id": 77, "iban": "FR7612345678901234567890123", "balance": 15432.10, "type": "checking"}]}
        tx_resp = MagicMock(status_code=200)
        tx_resp.json.return_value = {
            "transactions": [
                {"id": 9001, "date": "2025-10-05", "original_wording": "VIREMENT CLIENT LIVE", "value": 4500.0, "currency": {"id": "EUR"}, "coming": False},
                {"id": 9002, "date": "2025-10-06", "original_wording": "CB RESTAURANT", "value": -42.5, "currency": {"id": "EUR"}, "coming": True},
            ]
        }
        mock_http.get.side_effect = [acc_resp, tx_resp]
        with patch("app.services.banking.httpx.Client", return_value=mock_http):
            sr = client.post(f"/api/companies/{cid}/banking/connections/{conn_id}/sync")
        assert sr.status_code == 200, sr.text
        assert sr.json()["mode"] == "LIVE"
        assert sr.json()["inserted"] == 2
        assert sr.json()["bank_balance"] == 15432.10

        # Mock HTTP 401 -> SCA_REQUIRED
        mock_http.get.side_effect = None
        sca_resp = MagicMock(status_code=401)
        mock_http.get.return_value = sca_resp
        with patch("app.services.banking.httpx.Client", return_value=mock_http):
            r_sca = client.post(f"/api/companies/{cid}/banking/connections/{conn_id}/sync")
        assert r_sca.status_code == 401

        state_after_sca = client.get(f"/api/companies/{cid}/banking/state?fiscal_year_id={fyid}").json()
        assert state_after_sca["connections"][0]["status"] == "SCA_REQUIRED"

        # Webhook Powens : mauvaise signature -> 401
        wh_path = f"/api/companies/{cid}/banking/webhooks/powens"
        wh_body = json.dumps({
            "account": {"balance": 16000.0},
            "transactions": [
                {"id": 9999, "date": "2025-10-09", "original_wording": "WEBHOOK CLIENT PAYMENT", "value": 567.90, "coming": False}
            ],
        }).encode("utf-8")
        bad_wh = client.post(wh_path, content=wh_body, headers={"BI-Signature": "invalid", "BI-Signature-Date": "2025-10-09T12:00:00Z"})
        assert bad_wh.status_code == 401

        # Webhook Powens : signature HMAC valide -> ingestion effective & maj solde
        sig_dt = datetime.now(timezone.utc).isoformat()
        sig = compute_powens_hmac("POST", wh_path, sig_dt, wh_body, "my-hmac-secret-0123")
        ok_wh = client.post(wh_path, content=wh_body, headers={"BI-Signature": sig, "BI-Signature-Date": sig_dt})
        assert ok_wh.status_code == 200, ok_wh.text
        assert ok_wh.json()["inserted"] == 1
        assert ok_wh.json()["updated_balance"] == 16000.0

        # Suppression connexion sans perdre l'historique des transactions
        del_r = client.delete(f"/api/companies/{cid}/banking/connections/{conn_id}")
        assert del_r.status_code == 200
        state_after_del = client.get(f"/api/companies/{cid}/banking/state?fiscal_year_id={fyid}").json()
        assert len(state_after_del["connections"]) == 0
        assert len(state_after_del["transactions"]) == 3


def test_bank_booking_tva_rule_multi512_autolettrage_guards_and_unreconcile():
    with TestClient(app) as client:
        cid, fyid = _create_company(client, "SAS Compta Banque Norme", "712345628", "71234562800010", iban="FR7699990000111122223333444")
        conn = client.post(
            f"/api/companies/{cid}/banking/connections",
            json={
                "provider": "POWENS",
                "mode": "SIMULATOR",
                "bank_name": "Banque Multi 512100",
                "iban": "FR7699990000111122223333444",
                "account_num": "512100",
            },
        ).json()

        # Règle avec TVA 20% + label_override
        client.post(
            f"/api/companies/{cid}/banking/rules",
            json={"keyword": "OVHCLOUD", "target_account": "626000", "tva_rate": 20.0, "label_override": "Abonnement Cloud OVH"},
        )

        # Importer 2 txs (1 OVH TTC 120 €, 1 virement client 1200 €, 1 tx hors exercice 2024)
        csv_bytes = (
            "Date;Libellé;Montant\n"
            "2025-04-10;PRLV OVHCLOUD SAS;-120,00\n"
            "2025-04-15;VIR CLIENT SOLEIL;1200,00\n"
            "2024-12-20;VIREMENT ANCIEN;-50,00\n"
        ).encode("utf-8")
        client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=CSV&connection_id={conn['id']}",
            files={"file": ("ops.csv", csv_bytes, "text/csv")},
        )

        # Créer facture client + écriture VE correspondante pour vérifier auto-lettrage
        db = SessionLocal()
        try:
            tp = ThirdParty(company_id=cid, name="Client Soleil", party_type="CLIENT", code_aux="C-SOL1", siren="552100554")
            db.add(tp)
            db.commit()
            tp_id = tp.id
            tp_name = tp.name
        finally:
            db.close()

        inv_entry_r = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fyid,
                "journal_code": "VE",
                "ecriture_date": "2025-04-01",
                "piece_ref": "FA-SOL-1",
                "label": "Facture Client Soleil",
                "validate_immediately": True,
                "lines": [
                    {"account_num": "411000", "comp_aux_num": f"C-{tp_id:04d}", "comp_aux_lib": tp_name, "line_label": "Client Soleil", "debit": 1200.0, "credit": 0.0},
                    {"account_num": "706000", "line_label": "Prestation", "debit": 0.0, "credit": 1000.0},
                    {"account_num": "445710", "line_label": "TVA", "debit": 0.0, "credit": 200.0},
                ],
            },
        )
        assert inv_entry_r.status_code == 200

        db = SessionLocal()
        try:
            doc = CommercialDoc(
                company_id=cid,
                fiscal_year_id=fyid,
                third_party_id=tp_id,
                doc_type="FACTURE",
                doc_number="FA-SOL-1",
                issue_date=date(2025, 4, 1),
                due_date=date(2025, 5, 1),
                status="VALIDE",
                amount_ht=1000.0,
                amount_tva=200.0,
                amount_ttc=1200.0,
                linked_entry_id=inv_entry_r.json()["id"],
            )
            db.add(doc)
            db.commit()
            doc_id = doc.id
        finally:
            db.close()

        state = client.get(f"/api/companies/{cid}/banking/state?fiscal_year_id={fyid}").json()
        assert state["out_of_fy_count"] == 1
        ovh_tx = next(t for t in state["transactions"] if "OVHCLOUD" in t["label"])
        cli_tx = next(t for t in state["transactions"] if "SOLEIL" in t["label"])
        assert cli_tx["invoice_match"]["doc_id"] == doc_id

        # 1. Comptabiliser OVH -> 512100 = 120 C, 626000 = 100 D, 445660 = 20 D + label_override
        bk_ovh = client.post(f"/api/companies/{cid}/banking/transactions/{ovh_tx['id']}/book?fiscal_year_id={fyid}")
        assert bk_ovh.status_code == 200, bk_ovh.text
        assert bk_ovh.json()["bank_account"] == "512100"
        assert bk_ovh.json()["tva_rate"] == 20.0

        db = SessionLocal()
        try:
            ovh_entry = db.query(JournalEntry).filter(JournalEntry.id == bk_ovh.json()["entry_id"]).first()
            line_map = {ln.account_num: ln for ln in ovh_entry.lines}
            assert round(line_map["512100"].credit, 2) == 120.0
            assert round(line_map["626000"].debit, 2) == 100.0
            assert round(line_map["445660"].debit, 2) == 20.0
            assert "Abonnement Cloud OVH" in line_map["626000"].line_label
        finally:
            db.close()

        # 2. Comptabiliser règlement client -> PAYE + auto-lettrage 411000
        bk_cli = client.post(
            f"/api/companies/{cid}/banking/transactions/book-batch",
            json={
                "fiscal_year_id": fyid,
                "items": [{"tx_id": cli_tx["id"], "target_account": "411000", "matched_doc_id": doc_id}],
            },
        )
        assert bk_cli.status_code == 200
        assert bk_cli.json()["booked_count"] == 1
        letter_code = bk_cli.json()["booked"][0]["letter_code"]
        assert letter_code

        db = SessionLocal()
        try:
            doc_after = db.query(CommercialDoc).filter(CommercialDoc.id == doc_id).first()
            assert doc_after.status == "PAYE"
            lettred = db.query(EntryLine).filter(EntryLine.ecriture_let == letter_code).all()
            assert len(lettred) == 2
        finally:
            db.close()

        # 3. Dé-rapprocher OVH (BROUILLON) -> succès & écriture supprimée
        unrec_ok = client.post(f"/api/companies/{cid}/banking/transactions/{ovh_tx['id']}/unreconcile")
        assert unrec_ok.status_code == 200
        assert unrec_ok.json()["reconciled"] is False

        # 4. Garde date hors exercice
        state_all = client.get(f"/api/companies/{cid}/banking/state?fiscal_year_id={fyid}&include_all_years=true").json()
        old_tx = next(t for t in state_all["transactions"] if t["booking_date"].startswith("2024-"))
        r_out = client.post(f"/api/companies/{cid}/banking/transactions/{old_tx['id']}/book?fiscal_year_id={fyid}")
        assert r_out.status_code == 400

        # 5. Garde PAF : valider l'écriture BQ du client puis refuser unreconcile
        db = SessionLocal()
        try:
            cli_entry = db.query(JournalEntry).filter(JournalEntry.id == bk_cli.json()["booked"][0]["entry_id"]).first()
            cli_entry.status = "VALIDE"
            db.commit()
        finally:
            db.close()
        unrec_blocked = client.post(f"/api/companies/{cid}/banking/transactions/{cli_tx['id']}/unreconcile")
        assert unrec_blocked.status_code == 400

        # 6. Garde exercice clôturé
        db = SessionLocal()
        try:
            fy = db.query(FiscalYear).filter(FiscalYear.id == fyid).first()
            fy.is_closed = True
            db.commit()
        finally:
            db.close()
        r_closed = client.post(f"/api/companies/{cid}/banking/transactions/{ovh_tx['id']}/book?fiscal_year_id={fyid}")
        assert r_closed.status_code == 400
