import json
from datetime import date

import uuid

from app.database import Base, SessionLocal, engine
from app.models import BankTransaction, Company, FiscalYear, GedDocument
from app.services.banking import get_bank_reconciliation_state

from helpers import add_accounts


def test_bank_debit_matches_supplier_invoice_from_ged_ocr():
    """Une sortie bancaire doit être rapprochée de la facture fournisseur GED de même montant TTC."""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        siren = str(uuid.uuid4().int)[:9]
        co = Company(name="Test Rappro GED", siren=siren, siret=siren + "00011")
        db.add(co)
        db.flush()
        fy = FiscalYear(company_id=co.id, label="Exercice 2025", start_date=date(2025, 1, 1), end_date=date(2025, 12, 31), millesime=2025)
        db.add(fy)
        db.flush()
        ged = GedDocument(
            company_id=co.id,
            fiscal_year_id=fy.id,
            filename="facture_orange.pdf",
            file_path="/tmp/facture_orange.pdf",
            ocr_summary=json.dumps({"amount_ttc": 123.45, "supplier_name": "Orange"}),
        )
        tx = BankTransaction(
            company_id=co.id,
            source_channel="CSV",
            external_id="T-GED-1",
            dedup_hash="t-ged-1",
            booking_date=date(2025, 3, 10),
            label="PRLV ORANGE",
            amount_cents=-12345,
        )
        db.add_all([ged, tx])
        db.commit()

        state = get_bank_reconciliation_state(db, co.id, fy.id)
        row = next(t for t in state["transactions"] if t["id"] == tx.id)
        assert row["invoice_match"] is not None
        assert row["invoice_match"]["kind"] == "FACTURE_FOURNISSEUR_GED"
        assert row["invoice_match"]["ged_id"] == ged.id
        assert "Orange" in row["invoice_match"]["label"]
    finally:
        db.close()


def test_entries_list_and_unletter_handle_null_ecriture_let():
    """Une ligne ayant ecriture_let=NULL en base ne doit pas faire 500 sur GET /entries ni après délettrage."""
    from fastapi.testclient import TestClient
    from sqlalchemy import text
    from app.main import app
    from app.models import EntryLine, JournalEntry
    from app.services.accounting import unlettrage_lines

    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        cid = companies[0]["id"]
        fy_id = next(
            (f["id"] for f in companies[0]["fiscal_years"] if f["millesime"] == 2025),
            companies[0]["fiscal_years"][0]["id"],
        )

        add_accounts(client, cid, "411000", "706000")
        created = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": "2025-11-20",
                "piece_ref": "NULL-LET-01",
                "label": "Test null ecriture_let",
                "lines": [
                    {"account_num": "411000", "line_label": "Client test", "debit": 120.0, "credit": 0.0},
                    {"account_num": "706000", "line_label": "Prestation", "debit": 0.0, "credit": 120.0},
                ],
            },
        )
        assert created.status_code in (200, 201), created.text
        entry_id = created.json()["id"]
        line_ids = [ln["id"] for ln in created.json()["lines"]]

        db = SessionLocal()
        try:
            db.execute(
                text("UPDATE entry_lines SET ecriture_let = NULL WHERE entry_id = :eid"),
                {"eid": entry_id},
            )
            db.commit()
        finally:
            db.close()

        # GET /entries doit répondre 200 avec ecriture_let == ""
        res_entries = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}")
        assert res_entries.status_code == 200
        target = next(e for e in res_entries.json() if e["id"] == entry_id)
        assert all(ln["ecriture_let"] == "" for ln in target["lines"])

        # Simule un lettrage puis un délettrage via unletter_lines -> doit remettre "" (pas None)
        db = SessionLocal()
        try:
            for ln in db.query(EntryLine).filter(EntryLine.id.in_(line_ids)).all():
                ln.ecriture_let = "ZZ"
            db.commit()
            unlettrage_lines(db, cid, line_ids=line_ids)
            refreshed = db.query(EntryLine).filter(EntryLine.id.in_(line_ids)).all()
            assert all(ln.ecriture_let == "" for ln in refreshed)
            # Nettoyage
            entry = db.query(JournalEntry).filter(JournalEntry.id == entry_id).first()
            if entry:
                db.delete(entry)
                db.commit()
        finally:
            db.close()


def test_ged_inline_preview_ocr_invoice_number_and_auto_book():
    """Vérifie : 1) Content-Disposition inline + rendu PNG /preview-info & /preview-page/1, 2) extraction & guérison n° facture OCR + 8,5 %, 3) book-batch -> COMPTABILISE."""
    import io
    from fastapi.testclient import TestClient
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from app.database import SessionLocal
    from app.main import app
    from app.models import GedDocument
    from app.services.ocr_engine import extract_invoice_with_free_ocr

    # 1. Extraction n° de facture + TVA 8,5 % DOM sans faux positif "Facture"
    txt_invoice = (
        "SAS ATELIER PISTACHE\n"
        "SIREN : 914 820 345\n"
        "FACTURE\n"
        "Facture N° : 2026-005\n"
        "Date d'émission : 24/11/2026\n"
        "Total HT : 1 430,00 EUR\n"
        "TVA 8,5% : 121,55 EUR\n"
        "TOTAL TTC : 1 551,55 EUR\n"
    ).encode("utf-8")
    ocr = extract_invoice_with_free_ocr(txt_invoice, "facture-2026-005.txt")
    assert ocr["invoice_number"] == "2026-005"
    assert ocr["tva_rate"] == 8.5

    # Génération d'un vrai PDF ReportLab (1 page A4)
    pdf_buf = io.BytesIO()
    c = canvas.Canvas(pdf_buf, pagesize=A4)
    c.drawString(60, 780, "SAS ATELIER PISTACHE")
    c.drawString(60, 760, "SIREN : 914 820 345")
    c.drawString(60, 740, "FACTURE")
    c.drawString(60, 720, "Facture N° : 2026-005")
    c.drawString(60, 700, "Total HT : 1 430,00 EUR - TVA 8,5% : 121,55 EUR - TOTAL TTC : 1 551,55 EUR")
    c.showPage()
    c.save()
    real_pdf = pdf_buf.getvalue()

    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        cid = companies[0]["id"]
        fy_id = next(
            (f["id"] for f in companies[0]["fiscal_years"] if f["millesime"] == 2025),
            companies[0]["fiscal_years"][0]["id"],
        )

        # Dépôt vrai PDF dans la GED
        up = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("facture-2026-005-test.pdf", real_pdf, "application/pdf")},
        )
        assert up.status_code == 200
        doc = up.json()
        assert doc["status"] == "A_VALIDER"

        # Un document sans montant OCR (ex. Kbis / Juridique) reste bien en A_TRAITER
        up_jur = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=PERMANENT&category=JURIDIQUE",
            files={"file": ("kbis-societe.txt", b"EXTRAIT KBIS\nRCS Saint-Denis", "text/plain")},
        )
        assert up_jur.status_code == 200
        assert up_jur.json()["status"] == "A_TRAITER"

        # 2. L'endpoint /file doit répondre en inline (jamais attachment)
        f_res = client.get(f"/api/companies/{cid}/v3/ged/{doc['id']}/file")
        assert f_res.status_code == 200
        assert "application/pdf" in f_res.headers.get("content-type", "").lower()
        disp = f_res.headers.get("content-disposition", "").lower()
        assert disp.startswith("inline") and "attachment" not in disp

        # 2b. /preview-info et /preview-page/1 doivent rendre le PDF en vrai PNG non vide
        pinfo = client.get(f"/api/companies/{cid}/v3/ged/{doc['id']}/preview-info")
        assert pinfo.status_code == 200
        pjson = pinfo.json()
        assert pjson["kind"] == "pdf"
        assert pjson["page_count"] == 1
        assert pjson["pages"] == [f"/api/companies/{cid}/v3/ged/{doc['id']}/preview-page/1"]

        p1 = client.get(pjson["pages"][0])
        assert p1.status_code == 200
        assert "image/png" in p1.headers.get("content-type", "").lower()
        assert p1.headers.get("content-disposition", "").lower().startswith("inline")
        assert p1.content.startswith(b"\x89PNG")
        assert len(p1.content) > 1000

        # 2c. Guérison d'un ancien ocr_summary avec "invoice_number": "Facture"
        db = SessionLocal()
        try:
            row = db.query(GedDocument).filter(GedDocument.id == doc["id"]).first()
            summary = json.loads(row.ocr_summary or "{}")
            summary["invoice_number"] = "Facture"
            summary["raw_excerpt"] = "FACTURE\nFacture N° : 2026-005\nTotal TTC : 1 551,55 EUR"
            row.ocr_summary = json.dumps(summary, ensure_ascii=False)
            db.commit()
        finally:
            db.close()

        healed_list = client.get(f"/api/companies/{cid}/v3/ged").json()
        healed_doc = next(d for d in healed_list if d["id"] == doc["id"])
        assert healed_doc["ocr_data"]["invoice_number"] == "2026-005"

        # 3. Comptabilisation automatique en lot (1 clic) -> statut COMPTABILISE + linked_entry_id
        bk = client.post(
            f"/api/companies/{cid}/v3/ged/book-batch",
            json={
                "fiscal_year_id": fy_id,
                "items": [
                    {
                        "doc_id": doc["id"],
                        "siren": "914820345",
                        "supplier_name": "SAS ATELIER PISTACHE",
                        "invoice_number": "2026-005",
                        "issue_date": "2025-11-24",
                        "journal_code": "AC",
                        "account_num": "606100",
                        "tva_rate": 8.5,
                        "amount_ht": 1430.0,
                        "amount_tva": 121.55,
                        "amount_ttc": 1551.55,
                        "memorize_rule": True,
                    }
                ],
            },
        )
        assert bk.status_code == 200
        bk_data = bk.json()
        assert bk_data["booked_count"] == 1
        entry_id = bk_data["results"][0]["entry_id"]

        listed = client.get(f"/api/companies/{cid}/v3/ged").json()
        updated_doc = next(d for d in listed if d["id"] == doc["id"])
        assert updated_doc["status"] == "COMPTABILISE"
        assert updated_doc["linked_entry_id"] == entry_id


def test_ged_duplicate_detection_keep_and_delete_decisions():
    """Vérifie la détection des doublons GED (SHA-256, n° facture/fournisseur, lot) et les décisions DELETE / KEEP."""
    import io
    from fastapi.testclient import TestClient
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from app.main import app

    def _build_pdf(extra_line: str = "") -> bytes:
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        c.drawString(60, 780, "SARL DOUBLON TEST")
        c.drawString(60, 760, "SIREN : 812 345 679")
        c.drawString(60, 740, "Facture N° : 2026-099")
        c.drawString(60, 720, "Date d'émission : 10/11/2026")
        c.drawString(60, 700, "Total HT : 500,00 EUR - TVA 20% : 100,00 EUR - TOTAL TTC : 600,00 EUR")
        if extra_line:
            c.drawString(60, 680, extra_line)
        c.showPage()
        c.save()
        return buf.getvalue()

    pdf_v1 = _build_pdf()
    pdf_v2_same_invoice = _build_pdf("Mention copie conforme")

    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        cid = companies[0]["id"]
        fy_id = next(
            (f["id"] for f in companies[0]["fiscal_years"] if f["millesime"] == 2025),
            companies[0]["fiscal_years"][0]["id"],
        )

        # 1. Dépôt original -> pas un doublon
        r1 = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("facture-2026-099.pdf", pdf_v1, "application/pdf")},
        )
        assert r1.status_code == 200
        orig = r1.json()
        assert orig["is_duplicate"] is False

        # 2. Re-dépôt identique (SHA-256) -> doublon détecté avec match vers orig
        r2 = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("facture-2026-099-copie.pdf", pdf_v1, "application/pdf")},
        )
        assert r2.status_code == 200
        dup_exact = r2.json()
        assert dup_exact["is_duplicate"] is True
        assert dup_exact["duplicate_matches"][0]["matched_doc_id"] == orig["id"]
        assert any("SHA-256" in reason for reason in dup_exact["duplicate_reasons"])

        # 3. Décision utilisateur : DELETE -> suppression effective, original préservé
        d_del = client.post(
            f"/api/companies/{cid}/v3/ged/{dup_exact['id']}/duplicate-decision",
            json={"decision": "DELETE"},
        )
        assert d_del.status_code == 200
        assert d_del.json()["deleted"] is True
        listed_after_del = client.get(f"/api/companies/{cid}/v3/ged").json()
        ids_after_del = {d["id"] for d in listed_after_del}
        assert dup_exact["id"] not in ids_after_del
        assert orig["id"] in ids_after_del

        # 4. Dépôt d'un PDF différent en octets mais même fournisseur + même n° facture 2026-099
        r3 = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("facture-2026-099-bis.pdf", pdf_v2_same_invoice, "application/pdf")},
        )
        assert r3.status_code == 200
        dup_inv = r3.json()
        assert dup_inv["is_duplicate"] is True
        assert any("2026-099" in reason for reason in dup_inv["duplicate_reasons"])

        # 5. Décision utilisateur : KEEP -> marquée conservée et non signalée ensuite
        d_keep = client.post(
            f"/api/companies/{cid}/v3/ged/{dup_inv['id']}/duplicate-decision",
            json={"decision": "KEEP"},
        )
        assert d_keep.status_code == 200
        kept_doc = d_keep.json()["document"]
        assert kept_doc["is_duplicate"] is False
        assert kept_doc["duplicate_decision"] == "KEEP"

        listed_after_keep = client.get(f"/api/companies/{cid}/v3/ged").json()
        reloaded_kept = next(d for d in listed_after_keep if d["id"] == dup_inv["id"])
        assert reloaded_kept["is_duplicate"] is False
        assert reloaded_kept["duplicate_decision"] == "KEEP"

        # 6. Import par lot avec deux fichiers identiques -> duplicate_count >= 1
        batch_bytes = "FACTURE LOT\nSIREN : 812 345 679\nFacture N° : LOT-2026-77\nTotal TTC : 120,00 EUR\n".encode("utf-8")
        rb = client.post(
            f"/api/companies/{cid}/v3/ged/upload-batch?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files=[
                ("files", ("lot_a.txt", batch_bytes, "text/plain")),
                ("files", ("lot_b.txt", batch_bytes, "text/plain")),
            ],
        )
        assert rb.status_code == 200
        bjson = rb.json()
        assert bjson["uploaded_count"] == 2
        assert bjson["duplicate_count"] == 1
        assert bjson["documents"][0]["is_duplicate"] is False
        assert bjson["documents"][1]["is_duplicate"] is True


def test_ged_auto_detect_sales_vs_purchase_and_fix_misclassified():
    """Vérifie la distinction auto Achat/Vente, le reclassement à l'upload et la correction + extourne d'une pièce mal orientée."""
    import io
    from fastapi.testclient import TestClient
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from app.database import SessionLocal
    from app.main import app
    from app.models import FiscalYear, GedDocument, JournalEntry, SupplierOcrRule

    def _sale_pdf(issuer_name: str, buyer_name: str, buyer_siret: str, inv_num: str) -> bytes:
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        c.drawString(60, 780, issuer_name)
        c.drawString(60, 760, "SIRET : 914 820 345 00012")
        c.drawString(60, 740, "FACTURE")
        c.drawString(60, 720, f"Facture N° : {inv_num}")
        c.drawString(60, 700, "Date d'émission : 09/09/2026")
        c.drawString(60, 675, "FACTURER À (CLIENT)")
        c.drawString(60, 660, buyer_name)
        c.drawString(60, 645, "7 Rue Jean Chatel, 97400 Saint-Denis")
        c.drawString(60, 630, f"SIRET : {buyer_siret}")
        c.drawString(60, 600, "DESCRIPTION DE LA PRESTATION   QTÉ   PRIX UNIT. HT   TVA (%)   TOTAL HT")
        c.drawString(60, 585, "Création gabarits réseaux sociaux   1   1 355,00 €   8,5 %   1 355,00 €")
        c.drawString(60, 560, "Total HT : 1 355,00 €")
        c.drawString(60, 545, "Total TVA (8,5 %) : 115,18 €")
        c.drawString(60, 530, "TOTAL TTC : 1 470,18 €")
        c.showPage()
        c.save()
        return buf.getvalue()

    def _purchase_pdf(company_name: str, company_siren_fmt: str) -> bytes:
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        c.drawString(60, 780, "Atelier Réseaux Pro SARL")
        c.drawString(60, 760, "SIRET : 443 061 841 00019")
        c.drawString(60, 740, "FACTURE")
        c.drawString(60, 720, "Facture N° : ACH-2026-44")
        c.drawString(60, 700, "Date d'émission : 15/10/2026")
        c.drawString(60, 675, "FACTURER À (CLIENT)")
        c.drawString(60, 660, company_name)
        c.drawString(60, 645, f"SIREN : {company_siren_fmt}")
        c.drawString(60, 610, "DESCRIPTION DE LA PRESTATION   QTÉ   PRIX UNIT. HT   TVA (%)   TOTAL HT")
        c.drawString(60, 595, "Lot matériel informatique   1   1 000,00 €   20 %   1 000,00 €")
        c.drawString(60, 565, "Total HT : 1 000,00 €")
        c.drawString(60, 550, "Total TVA (20 %) : 200,00 €")
        c.drawString(60, 535, "TOTAL TTC : 1 200,00 €")
        c.showPage()
        c.save()
        return buf.getvalue()

    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        comp = companies[0]
        cid = comp["id"]
        cname = comp["name"]
        csiren = comp["siren"]
        fy_id = comp["fiscal_years"][0]["id"]

        # 1. Facture de VENTE déposée par erreur dans ACHATS -> reclassée auto en VENTES
        sale_bytes = _sale_pdf(cname.upper(), "Cabinet Architecture & Sud", "798 321 654 00039", "2026-888")
        up_sale = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("vente-egaree-achats.pdf", sale_bytes, "application/pdf")},
        )
        assert up_sale.status_code == 200
        ds = up_sale.json()
        assert ds["category"] == "VENTES"
        assert ds["ocr_data"]["detected_direction"] == "VENTE"
        assert ds["ocr_data"]["auto_reclassified_to"] == "VENTES"
        assert ds["ocr_data"]["suggested_journal"] == "VE"
        assert ds["ocr_data"]["suggested_account"] == "706000"
        assert ds["ocr_data"]["supplier_name"] == "Cabinet Architecture & Sud"
        assert ds["ocr_data"]["siren"] == "798321654"
        assert ds["ocr_data"]["tva_rate"] == 8.5

        # 2. Facture d'ACHAT déposée par erreur dans VENTES -> reclassée auto en ACHATS (et "réseaux" ne déclenche pas "eau" = 606100)
        purch_bytes = _purchase_pdf(cname, csiren)
        up_purch = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=VENTES",
            files={"file": ("achat-egare-ventes.pdf", purch_bytes, "application/pdf")},
        )
        assert up_purch.status_code == 200
        dp = up_purch.json()
        assert dp["category"] == "ACHATS"
        assert dp["ocr_data"]["detected_direction"] == "ACHAT"
        assert dp["ocr_data"]["auto_reclassified_to"] == "ACHATS"
        assert dp["ocr_data"]["suggested_journal"] == "AC"
        assert dp["ocr_data"]["supplier_name"] == "Atelier Réseaux Pro SARL"
        assert dp["ocr_data"]["suggested_account"] == "607000"

        # 3. Simuler une ancienne facture de vente comptabilisée à tort en AC VALIDE + règle auto-référencée, puis corriger
        wrong_sale = _sale_pdf(cname.upper(), "Épicerie Fine Le Jardin Créole", "902 654 187 00015", "2026-889")
        up_err = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=VENTES",
            files={"file": ("vente-erronee-ac.pdf", wrong_sale, "application/pdf")},
        )
        assert up_err.status_code == 200
        err_doc_id = up_err.json()["id"]

        db = SessionLocal()
        try:
            fy_obj = db.query(FiscalYear).filter(FiscalYear.id == fy_id).first()
            add_accounts(client, cid, "607000", "445660", "401000")
            wrong_entry_res = client.post(
                f"/api/companies/{cid}/entries",
                json={
                    "fiscal_year_id": fy_id,
                    "journal_code": "AC",
                    "ecriture_date": fy_obj.end_date.isoformat(),
                    "piece_ref": "2026-889",
                    "piece_date": fy_obj.end_date.isoformat(),
                    "label": f"Facture 2026-889 — {cname}",
                    "validate_immediately": True,
                    "lines": [
                        {"account_num": "607000", "line_label": "Charge erronée", "debit": 1355.0, "credit": 0.0, "tva_rate": 8.5},
                        {"account_num": "445660", "line_label": "TVA erronée", "debit": 115.18, "credit": 0.0, "tva_rate": 8.5},
                        {"account_num": "401000", "comp_aux_num": f"F-{csiren}", "comp_aux_lib": cname, "line_label": "Fournisseur erroné", "debit": 0.0, "credit": 1470.18},
                    ],
                },
            )
            assert wrong_entry_res.status_code == 200
            wrong_eid = wrong_entry_res.json()["id"]

            row = db.query(GedDocument).filter(GedDocument.id == err_doc_id).first()
            row.category = "ACHATS"
            row.linked_entry_id = wrong_eid
            row.status = "RATTACHEE"
            ocr_s = json.loads(row.ocr_summary or "{}")
            ocr_s.update({"supplier_name": cname, "siren": "914820345", "suggested_journal": "AC"})
            row.ocr_summary = json.dumps(ocr_s, ensure_ascii=False)
            db.add(
                SupplierOcrRule(
                    company_id=cid,
                    siren="914820345",
                    supplier_name=cname.upper(),
                    default_account_num="607000",
                    default_journal_code="AC",
                    default_tva_rate=8.5,
                )
            )
            db.commit()
        finally:
            db.close()

        audit = client.get(f"/api/companies/{cid}/v3/ged/direction-audit").json()
        assert audit["mismatch_count"] >= 1
        assert any(m["doc_id"] == err_doc_id for m in audit["mismatches"])

        fixed = client.post(f"/api/companies/{cid}/v3/ged/fix-directions", json={"doc_ids": [err_doc_id]}).json()
        assert fixed["fixed_count"] == 1
        assert fixed["rules_removed"] >= 1
        assert len(fixed["extourned_entries"]) == 1
        new_eid = fixed["fixed"][0]["new_entry_id"]
        assert new_eid and new_eid != wrong_eid

        db = SessionLocal()
        try:
            refreshed = db.query(GedDocument).filter(GedDocument.id == err_doc_id).first()
            assert refreshed.category == "VENTES"
            assert refreshed.linked_entry_id == new_eid
            new_entry = db.query(JournalEntry).filter(JournalEntry.id == new_eid).first()
            assert new_entry.journal_code == "VE"
            accs = {l.account_num for l in new_entry.lines}
            assert {"411000", "706000", "445710"}.issubset(accs)
        finally:
            db.close()

        audit_after = client.get(f"/api/companies/{cid}/v3/ged/direction-audit").json()
        assert not any(m["doc_id"] == err_doc_id for m in audit_after["mismatches"])
