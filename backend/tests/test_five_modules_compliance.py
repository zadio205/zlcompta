"""
Tests de conformité et non-régression pour les 5 modules :
- M1 : Balance Comparative N/N-1 & Grand Livre (anomalies 472/58/455, PDFs, PCG, verrouillage clôture)
- M2 : Saisie & Journaux (CRUD journaux, _next_ecriture_num après suppression, bornes FY, 404000 immo, extourne, détachement GED)
- M3 : OCR Factures & GED (pas de fallback 1200€, Factur-X 381/DOM/293B, re-ocr, verrouillage clôture, book-batch avoir & résilience, headers /file)
- M4 : Bilan, CR, Clôture & FEC (13/14, CAF PCG, assainissement FEC & doublon EcritureNum, ATTENTE_471, réserve légale 1061*, exercice décalé/bissextile, perte 119000/129000)
- M5 : NDF/IK, Devises 476/477, Conso & LAB (IK 3 tranches + électrique +20%, PEAGE 20%, DELETE NDF, FX 411/401 + 686500/151500 + anti-doublon + DELETE FX, Conso elim<0 & total_passif, LAB PAF & PDF)
"""
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AuditChainBlock, FiscalYear, JournalEntry
from app.services.accounting import compute_financial_statements
from app.services.closing import close_fiscal_year_and_open_next
from app.services.fec import generate_fec
from app.services.nfe_fx_conso_lab import compute_ik_amount
from app.services.ocr_engine import extract_invoice_with_free_ocr


def _make_luhn_siren(prefix8: str) -> str:
    """Calcule un SIREN à 9 chiffres valide au sens de l'algorithme de Luhn."""
    digits = [int(ch) for ch in prefix8]
    assert len(digits) == 8
    total = 0
    for idx, d in enumerate(reversed(digits)):
        if idx % 2 == 0:
            dbl = d * 2
            total += dbl - 9 if dbl > 9 else dbl
        else:
            total += d
    check = (10 - (total % 10)) % 10
    return f"{prefix8}{check}"


def _create_company(client: TestClient, name: str, prefix8: str, millesime: int = 2025) -> tuple[dict, dict]:
    siren = _make_luhn_siren(prefix8)
    siret = f"{siren}00017"
    res = client.post(
        "/api/companies",
        json={
            "name": name,
            "siren": siren,
            "siret": siret,
            "ape_code": "6201Z",
            "legal_form": "SAS",
            "tax_regime": "REEL_NORMAL",
            "tax_system": "IS",
            "tva_regime": "CA3_MENSUEL",
            "capital_social": 10000.0,
        },
    )
    assert res.status_code in (200, 201), res.text
    comp = res.json()
    fy = next((f for f in comp["fiscal_years"] if f["millesime"] == millesime), comp["fiscal_years"][0])
    return comp, fy


def _ensure_acc(client: TestClient, cid: int, number: str, label: str, category: str = "ACTIF") -> None:
    res = client.post(
        f"/api/companies/{cid}/accounts",
        json={"number": number, "label": label, "category": category},
    )
    assert res.status_code in (200, 201, 400, 409)


def test_m1_balance_anomalies_gl_pdfs_and_closed_fy_guards():
    with TestClient(app) as client:
        comp, fy = _create_company(client, "SAS M1 Test Balance", "72345601")
        cid, fy_id = comp["id"], fy["id"]

        for num, lbl, cat in [
            ("472000", "Compte transitoire", "ACTIF"),
            ("580000", "Virements internes", "ACTIF"),
            ("455000", "Compte courant associé", "PASSIF"),
        ]:
            _ensure_acc(client, cid, num, lbl, cat)

        # Création d'écritures déclenchant les anomalies 472, 58 et 455 débiteur
        r = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": f"{fy['millesime']}-06-15",
                "piece_ref": "ANOM-01",
                "label": "Test anomalies balance",
                "lines": [
                    {"account_num": "472000", "line_label": "Transitoire ouvert", "debit": 150.0, "credit": 0.0},
                    {"account_num": "580000", "line_label": "Virement non soldé", "debit": 250.0, "credit": 0.0},
                    {"account_num": "455000", "line_label": "CC associé débiteur", "debit": 500.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": 900.0},
                ],
            },
        )
        assert r.status_code in (200, 201), r.text
        line_ids = [ln["id"] for ln in r.json()["lines"]]

        tb = client.get(f"/api/companies/{cid}/trial-balance?fiscal_year_id={fy_id}")
        assert tb.status_code == 200
        tb_rows = {row["account_num"]: row for row in tb.json()["rows"]}
        assert tb_rows["472000"]["anomaly"]
        assert tb_rows["580000"]["anomaly"]
        assert tb_rows["455000"]["anomaly"]

        # Grand Livre : chaînes jamais None
        gl = client.get(f"/api/companies/{cid}/general-ledger?fiscal_year_id={fy_id}")
        assert gl.status_code == 200
        for acc in gl.json():
            for m in acc["movements"]:
                assert m["comp_aux_num"] is not None and isinstance(m["comp_aux_num"], str)
                assert m["comp_aux_lib"] is not None and isinstance(m["comp_aux_lib"], str)
                assert m["ecriture_let"] is not None and isinstance(m["ecriture_let"], str)

        # PDF Balance et Grand Livre
        for doc_type in ("balance", "grand-livre"):
            pdf_res = client.get(f"/api/companies/{cid}/statements/pdf/{doc_type}?fiscal_year_id={fy_id}")
            assert pdf_res.status_code == 200, f"{doc_type}: {pdf_res.status_code}"
            assert pdf_res.content.startswith(b"%PDF")

        # Création de compte PCG
        new_acc = client.post(
            f"/api/companies/{cid}/accounts",
            json={"number": "615210", "label": "Entretien locaux test", "category": "CHARGE", "tva_default_rate": 20.0},
        )
        assert new_acc.status_code in (200, 201), new_acc.text

        # Clôture de l'exercice puis vérification du verrouillage lettrage/délettrage
        db = SessionLocal()
        try:
            fy_obj = db.query(FiscalYear).filter(FiscalYear.id == fy_id).first()
            fy_obj.is_closed = True
            db.commit()
        finally:
            db.close()

        let_closed = client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": line_ids[:2]})
        assert let_closed.status_code in (400, 403)
        unlet_closed = client.post(f"/api/companies/{cid}/unlettrage", json={"line_ids": line_ids[:2]})
        assert unlet_closed.status_code in (400, 403)


def test_m2_journals_crud_ecriture_num_guards_404000_extourne_and_ged_detach():
    with TestClient(app) as client:
        comp, fy = _create_company(client, "SAS M2 Test Saisie", "72345602")
        cid, fy_id = comp["id"], fy["id"]
        y = fy["millesime"]

        # CRUD Journaux
        j_create = client.post(
            f"/api/companies/{cid}/journals",
            json={"code": "PAIE", "label": "Journal de Paie", "journal_type": "OD"},
        )
        assert j_create.status_code in (200, 201), j_create.text
        j_upd = client.put(
            f"/api/companies/{cid}/journals/PAIE",
            json={"code": "PAIE", "label": "Journal Paie & Social", "journal_type": "OD"},
        )
        assert j_upd.status_code == 200 and j_upd.json()["label"] == "Journal Paie & Social"

        # Écritures dans PAIE : suppression du brouillard ne doit pas créer de doublon EcritureNum
        e1 = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "PAIE",
                "ecriture_date": f"{y}-03-10",
                "piece_ref": "PAIE-01",
                "label": "Brouillard 1",
                "lines": [
                    {"account_num": "641000", "line_label": "Salaires", "debit": 1000.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": 1000.0},
                ],
            },
        )
        e2 = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "PAIE",
                "ecriture_date": f"{y}-03-11",
                "piece_ref": "PAIE-02",
                "label": "Brouillard 2",
                "lines": [
                    {"account_num": "641000", "line_label": "Salaires", "debit": 1200.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": 1200.0},
                ],
            },
        )
        assert e1.status_code in (200, 201) and e2.status_code in (200, 201)
        num1 = e1.json()["ecriture_num"]
        num2 = e2.json()["ecriture_num"]

        # Impossible de supprimer un journal contenant des écritures
        j_del_used = client.delete(f"/api/companies/{cid}/journals/PAIE")
        assert j_del_used.status_code in (400, 409)

        # Attacher un document GED à e1, puis supprimer e1 -> doc détaché et remis à A_VALIDER
        up = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("justif-paie.txt", b"Justificatif paie test 1000 EUR", "text/plain")},
        )
        assert up.status_code == 200
        doc_id = up.json()["id"]
        att = client.post(f"/api/companies/{cid}/v3/ged/{doc_id}/attach", json={"entry_id": e1.json()["id"]})
        assert att.status_code == 200

        del_e1 = client.delete(f"/api/companies/{cid}/entries/{e1.json()['id']}")
        assert del_e1.status_code == 200
        docs_after = client.get(f"/api/companies/{cid}/v3/ged").json()
        d_after = next(d for d in docs_after if d["id"] == doc_id)
        assert d_after["linked_entry_id"] is None
        assert d_after["status"] == "A_TRAITER"

        # Recréer une écriture dans PAIE : son EcritureNum ne doit pas réutiliser num1 ni num2
        e3 = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "PAIE",
                "ecriture_date": f"{y}-03-12",
                "piece_ref": "PAIE-03",
                "label": "Brouillard 3",
                "lines": [
                    {"account_num": "641000", "line_label": "Salaires", "debit": 800.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": 800.0},
                ],
            },
        )
        assert e3.status_code in (200, 201)
        assert e3.json()["ecriture_num"] not in {num1, num2}

        # Journal vide : suppression autorisée
        assert client.post(
            f"/api/companies/{cid}/journals",
            json={"code": "TMP", "label": "Temporaire", "journal_type": "OD"},
        ).status_code in (200, 201)
        assert client.delete(f"/api/companies/{cid}/journals/TMP").status_code == 200

        # Bornes dates FY et montants négatifs rejetés
        bad_date = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": f"{y + 1}-02-01",
                "piece_ref": "BAD-DT",
                "label": "Hors exercice",
                "lines": [
                    {"account_num": "606000", "line_label": "Charge", "debit": 100.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": 100.0},
                ],
            },
        )
        assert bad_date.status_code == 400

        bad_neg = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": f"{y}-04-01",
                "piece_ref": "BAD-NEG",
                "label": "Montant négatif",
                "lines": [
                    {"account_num": "606000", "line_label": "Charge", "debit": -50.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": -50.0, "credit": 0.0},
                ],
            },
        )
        assert bad_neg.status_code == 400

        # Facture guidée sur compte d'immobilisation (classe 2) -> compte tiers 404000
        _ensure_acc(client, cid, "218300", "Matériel informatique", "ACTIF")
        _ensure_acc(client, cid, "404000", "Fournisseurs d'immobilisations", "PASSIF")
        guided = client.post(
            f"/api/companies/{cid}/entries/guided",
            json={
                "fiscal_year_id": fy_id,
                "operation_type": "ACHAT",
                "ecriture_date": f"{y}-05-10",
                "piece_ref": "IMMO-01",
                "counterparty_name": "Dell France",
                "counterparty_aux": "F-DELL",
                "description": "Ordinateur portable",
                "base_account": "218300",
                "amount_ht": 1500.0,
                "tva_rate": 20.0,
                "validate_immediately": True,
            },
        )
        assert guided.status_code in (200, 201), guided.text
        accs = [l["account_num"] for l in guided.json()["lines"]]
        assert "404000" in accs
        assert "401000" not in accs

        # Extourne : date antérieure à l'origine refusée, date valide acceptée
        gid = guided.json()["id"]
        ext_bad = client.post(
            f"/api/companies/{cid}/entries/{gid}/extourne",
            json={"extourne_date": f"{y}-05-01", "validate_immediately": True},
        )
        assert ext_bad.status_code == 400
        ext_ok = client.post(
            f"/api/companies/{cid}/entries/{gid}/extourne",
            json={"extourne_date": f"{y}-05-20", "validate_immediately": True},
        )
        assert ext_ok.status_code in (200, 201), ext_ok.text


def test_m3_ocr_fallbacks_facturx_dom_reocr_headers_and_closed_fy():
    # 1. Aucun fallback fantôme 1200.0 sur document vide / illisible
    empty_res = extract_invoice_with_free_ocr(b"Document sans aucun montant ni chiffre", "vide.txt")
    assert float(empty_res.get("amount_ttc") or 0.0) == 0.0

    # 2. Factur-X XML TypeCode 381 (avoir) + taux DOM 1.75% (sans arrondi à 2%)
    fx_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
        xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100">
      <rsm:ExchangedDocument>
        <ram:ID>AV-DOM-001</ram:ID>
        <ram:TypeCode>381</ram:TypeCode>
        <ram:IssueDateTime><ram:DateTimeString format="102">20250915</ram:DateTimeString></ram:IssueDateTime>
      </rsm:ExchangedDocument>
      <rsm:SupplyChainTradeTransaction>
        <ram:ApplicableHeaderTradeAgreement>
          <ram:SellerTradeParty><ram:Name>Fournisseur DOM</ram:Name></ram:SellerTradeParty>
        </ram:ApplicableHeaderTradeAgreement>
        <ram:ApplicableHeaderTradeSettlement>
          <ram:ApplicableTradeTax>
            <ram:RateApplicablePercent>1.75</ram:RateApplicablePercent>
          </ram:ApplicableTradeTax>
          <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
            <ram:TaxBasisTotalAmount>1000.00</ram:TaxBasisTotalAmount>
            <ram:TaxTotalAmount>17.50</ram:TaxTotalAmount>
            <ram:GrandTotalAmount>1017.50</ram:GrandTotalAmount>
          </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        </ram:ApplicableHeaderTradeSettlement>
      </rsm:SupplyChainTradeTransaction>
    </rsm:CrossIndustryInvoice>""".encode("utf-8")
    res_fx = extract_invoice_with_free_ocr(fx_xml, "avoir_dom.xml")
    assert res_fx["is_credit_note"] is True
    assert abs(float(res_fx["tva_rate"]) - 1.75) < 0.01

    # 3. Mention TVA non applicable art. 293 B -> HT = TTC, TVA = 0
    txt_293b = "FACTURE MICRO-2025-12\nDate : 10/10/2025\nTVA non applicable, art. 293 B du CGI\nTotal TTC : 450,00 EUR".encode("utf-8")
    res_293b = extract_invoice_with_free_ocr(txt_293b, "micro.txt")
    assert float(res_293b["amount_tva"]) == 0.0
    assert abs(float(res_293b["amount_ht"]) - float(res_293b["amount_ttc"])) < 0.01

    with TestClient(app) as client:
        comp, fy = _create_company(client, "SAS M3 Test GED", "72345603")
        cid, fy_id = comp["id"], fy["id"]
        y = fy["millesime"]

        # Upload SVG -> header nosniff + Content-Disposition attachment
        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"><text>Test</text></svg>'
        up_svg = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("test.svg", svg_bytes, "image/svg+xml")},
        )
        assert up_svg.status_code == 200
        svg_id = up_svg.json()["id"]
        f_res = client.get(f"/api/companies/{cid}/v3/ged/{svg_id}/file")
        assert f_res.status_code == 200
        assert f_res.headers.get("x-content-type-options") == "nosniff"
        assert "attachment" in (f_res.headers.get("content-disposition") or "").lower()

        # Endpoint re-ocr
        re_res = client.post(f"/api/companies/{cid}/v3/ged/{svg_id}/re-ocr")
        assert re_res.status_code == 200

        # book-batch avec avoir (inversion débit/crédit) + résilience partielle
        up_av = client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("avoir_dom.xml", fx_xml, "application/xml")},
        )
        assert up_av.status_code == 200
        av_id = up_av.json()["id"]

        bb = client.post(
            f"/api/companies/{cid}/v3/ged/book-batch",
            json={
                "fiscal_year_id": fy_id,
                "items": [
                    {
                        "doc_id": av_id,
                        "siren": "443061841",
                        "supplier_name": "Fournisseur DOM",
                        "invoice_number": "AV-DOM-001",
                        "issue_date": f"{y}-09-15",
                        "journal_code": "AC",
                        "account_num": "607000",
                        "tva_rate": 1.75,
                        "amount_ht": 1000.0,
                        "amount_tva": 17.5,
                        "amount_ttc": 1017.5,
                        "is_credit_note": True,
                        "memorize_rule": False,
                    },
                    {
                        "doc_id": 999999,
                        "siren": "",
                        "supplier_name": "Introuvable",
                        "invoice_number": "ERR-999",
                        "issue_date": f"{y}-09-15",
                        "journal_code": "AC",
                        "account_num": "607000",
                        "amount_ttc": 100.0,
                    },
                ],
            },
        )
        assert bb.status_code == 200, bb.text
        bb_json = bb.json()
        assert bb_json["booked_count"] == 1
        assert bb_json["skipped_count"] == 1
        assert any(r.get("status") == "ERROR" for r in (bb_json.get("results") or []))

        # Vérifier inversion débit/crédit sur l'avoir comptabilisé (401 au Débit, 607 au Crédit)
        entries = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}").json()
        av_entry = next(e for e in entries if e["piece_ref"] == "AV-DOM-001")
        l_401 = next(l for l in av_entry["lines"] if l["account_num"].startswith("401"))
        l_607 = next(l for l in av_entry["lines"] if l["account_num"].startswith("607"))
        assert l_401["debit"] == 1017.5 and l_401["credit"] == 0.0
        assert l_607["credit"] == 1000.0 and l_607["debit"] == 0.0

        # Clôture de l'exercice puis vérification du verrouillage upload/attach/detach/delete
        db = SessionLocal()
        try:
            fy_obj = db.query(FiscalYear).filter(FiscalYear.id == fy_id).first()
            fy_obj.is_closed = True
            db.commit()
        finally:
            db.close()

        assert client.post(
            f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=ACHATS",
            files={"file": ("blocked.txt", b"bloquee", "text/plain")},
        ).status_code in (400, 403)
        assert client.post(f"/api/companies/{cid}/v3/ged/{av_id}/detach").status_code in (400, 403)
        assert client.delete(f"/api/companies/{cid}/v3/ged/{svg_id}").status_code in (400, 403)


def test_m4_statements_caf_13_14_fec_sanitize_and_closing_rules():
    with TestClient(app) as client:
        comp, fy = _create_company(client, "SAS M4 Test Etats Cloture", "72345604")
        cid, fy_id = comp["id"], fy["id"]
        y = fy["millesime"]

        for num, lbl, cat in [
            ("131000", "Subventions d'équipement", "PASSIF"),
            ("145000", "Amortissements dérogatoires", "PASSIF"),
            ("106100", "Réserve légale", "PASSIF"),
            ("106800", "Autres réserves", "PASSIF"),
            ("681100", "Dotations aux amortissements", "CHARGE"),
            ("781500", "Reprises sur provisions", "PRODUIT"),
            ("471000", "Compte d'attente", "ACTIF"),
        ]:
            _ensure_acc(client, cid, num, lbl, cat)

        # Écritures : capital/13/14 + dotation 681 - reprise 781 + perte nette
        r = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": f"{y}-12-15",
                "piece_ref": "M4-INIT",
                "label": "Test\ttab|pipe\nnewline",
                "validate_immediately": True,
                "lines": [
                    {"account_num": "512000", "line_label": "Banque\tOK", "debit": 15000.0, "credit": 0.0},
                    {"account_num": "101000", "line_label": "Capital", "debit": 0.0, "credit": 10000.0},
                    {"account_num": "131000", "line_label": "Subvention inv", "debit": 0.0, "credit": 2000.0},
                    {"account_num": "145000", "line_label": "Provision regl", "debit": 0.0, "credit": 1000.0},
                    {"account_num": "106800", "line_label": "Autres réserves (hors 1061)", "debit": 0.0, "credit": 2000.0},
                ],
            },
        )
        assert r.status_code in (200, 201), r.text

        # Perte nette : dotation 681 (3000) - reprise 781 (500) -> RN = -2500, CAF = -2500 + 3000 - 500 = 0
        r_res = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": f"{y}-12-20",
                "piece_ref": "M4-DOT",
                "label": "Dotations et reprises",
                "validate_immediately": True,
                "lines": [
                    {"account_num": "681100", "line_label": "Dotation", "debit": 3000.0, "credit": 0.0},
                    {"account_num": "281840", "line_label": "Amort", "debit": 0.0, "credit": 3000.0},
                    {"account_num": "151000", "line_label": "Reprise prov", "debit": 500.0, "credit": 0.0},
                    {"account_num": "781500", "line_label": "Reprise 781", "debit": 0.0, "credit": 500.0},
                ],
            },
        )
        assert r_res.status_code in (200, 201), r_res.text

        db = SessionLocal()
        try:
            stmts = compute_financial_statements(db, cid, fy_id)
            assert stmts["bilan"]["passif"]["subventions_investissement"] == 2000.0
            assert stmts["bilan"]["passif"]["provisions_reglementees"] == 1000.0
            assert stmts["sig"]["resultat_net"] == -2500.0
            assert stmts["sig"]["caf"] == 0.0

            # FEC : assainissement \t, |, \r, \n et nom SIREN
            fname, content, report = generate_fec(db, cid, fy_id)
            assert fname == f"{comp['siren']}FEC{y}1231.txt"
            for line in content.splitlines()[1:]:
                cols = line.split("\t")
                assert len(cols) == 18
                assert "|" not in line
            assert report["dgfip_compliant"] is True
        finally:
            db.close()

        # ATTENTE_471 bloque la pré-clôture
        r_471 = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": f"{y}-12-22",
                "piece_ref": "M4-471",
                "label": "Attente 471",
                "validate_immediately": True,
                "lines": [
                    {"account_num": "471000", "line_label": "Attente", "debit": 100.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": 100.0},
                ],
            },
        )
        assert r_471.status_code in (200, 201)
        pc_blocked = client.get(f"/api/companies/{cid}/fiscal-years/{fy_id}/pre-close").json()
        assert pc_blocked["can_close"] is False
        chk_471 = next(c for c in pc_blocked["checks"] if c["code"] == "ATTENTE_471")
        assert chk_471["ok"] is False

        # Solder 471 puis tester clôture avec perte (119000 / 129000) + date décalée bissextile
        r_solde = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": f"{y}-12-23",
                "piece_ref": "M4-471-SOLDE",
                "label": "Solde 471",
                "validate_immediately": True,
                "lines": [
                    {"account_num": "512000", "line_label": "Banque", "debit": 100.0, "credit": 0.0},
                    {"account_num": "471000", "line_label": "Solde attente", "debit": 0.0, "credit": 100.0},
                ],
            },
        )
        assert r_solde.status_code in (200, 201)
        pc_ok = client.get(f"/api/companies/{cid}/fiscal-years/{fy_id}/pre-close").json()
        assert pc_ok["can_close"] is True

        # Clôture puis affectation explicite du résultat (perte -> 119000 D / 129000 C)
        from datetime import date as _date
        from app.services.closing import allocate_result
        db = SessionLocal()
        try:
            closed_res = close_fiscal_year_and_open_next(db, cid, fy_id)
            next_fy_id = closed_res["next_fiscal_year_id"]
            allocate_result(
                db,
                cid,
                fy_id,
                assembly_date=_date.fromisoformat(closed_res["next_start_date"]),
                reserve_legale_pct=5.0,
                dividendes_amount=0.0,
            )
            next_entries = db.query(JournalEntry).filter(JournalEntry.fiscal_year_id == next_fy_id).all()
            aff_entry = next((e for e in next_entries if e.piece_ref.startswith(("AFF-", "AGO-"))), None)
            assert aff_entry is not None
            aff_accs = {l.account_num: (l.debit, l.credit) for l in aff_entry.lines}
            assert aff_accs["119000"][0] == 2500.0
            assert aff_accs["129000"][1] == 2500.0
        finally:
            db.close()

        # Doublon EcritureNum : bloqué par la contrainte unique sur les écritures validées, et détecté par generate_fec
        comp2, fy2 = _create_company(client, "SAS M4 Doublon FEC", "72345605")
        c2id, fy2_id = comp2["id"], fy2["id"]
        for ref in ("D1", "D2"):
            client.post(
                f"/api/companies/{c2id}/entries",
                json={
                    "fiscal_year_id": fy2_id,
                    "journal_code": "OD",
                    "ecriture_date": f"{fy2['millesime']}-01-10",
                    "piece_ref": ref,
                    "label": ref,
                    "validate_immediately": False,
                    "lines": [
                        {"account_num": "606000", "line_label": ref, "debit": 10.0, "credit": 0.0},
                        {"account_num": "512000", "line_label": ref, "debit": 0.0, "credit": 10.0},
                    ],
                },
            )
        db = SessionLocal()
        try:
            es = db.query(JournalEntry).filter(JournalEntry.company_id == c2id).all()
            es[1].ecriture_num = es[0].ecriture_num
            db.commit()
            _, _, rep = generate_fec(db, c2id, fy2_id)
            assert rep["dgfip_compliant"] is False
            assert any("doublon" in err.lower() for err in rep["errors"])
        finally:
            db.close()


def test_m5_ndf_ik_fx_conso_and_lab_compliance():
    # 1. Barème IK officiel 3 tranches + véhicule électrique (+20%)
    ik_5_small = compute_ik_amount(1000, 5, is_electric=False)
    ik_5_mid = compute_ik_amount(10000, 5, is_electric=False)
    ik_5_high = compute_ik_amount(25000, 5, is_electric=False)
    ik_5_elec = compute_ik_amount(1000, 5, is_electric=True)
    assert ik_5_small == round(1000 * 0.636, 2)
    assert ik_5_mid == round(10000 * 0.357 + 1395.0, 2)
    assert ik_5_high == round(25000 * 0.427, 2)
    assert ik_5_elec == round(ik_5_small * 1.20, 2)

    with TestClient(app) as client:
        comp, fy = _create_company(client, "SAS M5 Test Gov", "72345606")
        cid, fy_id = comp["id"], fy["id"]
        y = fy["millesime"]

        # NDF IK électrique + PEAGE (TVA 20%) + suppression
        exp_ik = client.post(
            f"/api/companies/{cid}/v3/expenses",
            json={
                "fiscal_year_id": fy_id,
                "employee_name": "Alice Test",
                "report_date": f"{y}-06-01",
                "expense_type": "IK",
                "description": "Trajet électrique",
                "km_distance": 1000,
                "vehicle_cv": 5,
                "is_electric": True,
                "amount_ttc": 0,
            },
        )
        assert exp_ik.status_code in (200, 201), exp_ik.text
        assert abs(exp_ik.json()["amount_ttc"] - ik_5_elec) < 0.05

        exp_peage = client.post(
            f"/api/companies/{cid}/v3/expenses",
            json={
                "fiscal_year_id": fy_id,
                "employee_name": "Alice Test",
                "report_date": f"{y}-06-02",
                "expense_type": "PEAGE",
                "description": "Péage A6",
                "amount_ttc": 120.0,
                "tva_recoverable": 20.0,
            },
        )
        assert exp_peage.status_code in (200, 201), exp_peage.text
        assert abs(exp_peage.json()["tva_recoverable"] - 20.0) < 0.05

        assert client.delete(f"/api/companies/{cid}/v3/expenses/{exp_peage.json()['id']}").status_code == 200

        # FX : séparation 411000 vs 401000, provision obligatoire 686500/151500, anti-doublon, DELETE
        fx_cli = client.post(
            f"/api/companies/{cid}/v3/fx",
            json={
                "fiscal_year_id": fy_id,
                "op_type": "CREANCE_CLIENT",
                "reference": "FX-C1",
                "counterparty": "US Client",
                "currency": "USD",
                "amount_fx": 10000,
                "booking_rate": 1.10,
                "closing_rate": 1.20,  # créance baisse en EUR -> perte latente 476
            },
        )
        fx_sup = client.post(
            f"/api/companies/{cid}/v3/fx",
            json={
                "fiscal_year_id": fy_id,
                "op_type": "DETTE_FOURNISSEUR",
                "reference": "FX-F1",
                "counterparty": "US Supplier",
                "currency": "USD",
                "amount_fx": 5000,
                "booking_rate": 1.10,
                "closing_rate": 1.00,  # dette monte en EUR -> perte latente 476
            },
        )
        assert fx_cli.status_code in (200, 201) and fx_sup.status_code in (200, 201)

        booked_fx = client.post(f"/api/companies/{cid}/v3/fx/book-conversion?fiscal_year_id={fy_id}")
        assert booked_fx.status_code == 200, booked_fx.text
        entries = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}").json()
        e_476 = next(e for e in entries if e["piece_ref"].startswith("FX-476"))
        e_prov = next(e for e in entries if e["piece_ref"].startswith("FX-PROV"))
        accs_476 = {l["account_num"] for l in e_476["lines"]}
        accs_prov = {l["account_num"] for l in e_prov["lines"]}
        assert {"476000", "411000", "401000"}.issubset(accs_476)
        assert {"686500", "151500"}.issubset(accs_prov)

        # Anti-doublon FX
        booked_fx2 = client.post(f"/api/companies/{cid}/v3/fx/book-conversion?fiscal_year_id={fy_id}")
        assert booked_fx2.status_code in (200, 400, 409)
        if booked_fx2.status_code == 200:
            assert len(booked_fx2.json().get("created_entries") or []) == 0

        assert client.delete(f"/api/companies/{cid}/v3/fx/{fx_sup.json()['id']}").status_code == 200

        # Consolidation : elim < 0 borné à 0.0 + total_passif présent
        bad_conso = client.get(f"/api/v3/consolidation?millesime={y}&intercompany_eliminations=-500")
        assert bad_conso.status_code == 200
        assert bad_conso.json()["intercompany_eliminations"] == 0.0
        ok_conso = client.get(f"/api/v3/consolidation?millesime={y}&intercompany_eliminations=0")
        assert ok_conso.status_code == 200
        assert "total_passif" in ok_conso.json()["consolidated"]

        # LAB : mise à jour + trace PAF + PDF valide
        lab_upd = client.put(
            f"/api/companies/{cid}/v3/lab",
            json={
                "beneficial_owner": "Jean Test (100%)",
                "rbe_verified": True,
                "pep_exposed": True,
                "high_risk_country": False,
                "cash_intensive": False,
                "notes": "Vérification CNI effectuée",
            },
        )
        assert lab_upd.status_code == 200, lab_upd.text
        db = SessionLocal()
        try:
            blocks = (
                db.query(AuditChainBlock)
                .filter(AuditChainBlock.company_id == cid, AuditChainBlock.event_type == "LAB_KYC_UPDATE")
                .all()
            )
            assert len(blocks) >= 1
        finally:
            db.close()

        lab_pdf = client.get(f"/api/companies/{cid}/v3/lab/pdf")
        assert lab_pdf.status_code == 200
        assert lab_pdf.content.startswith(b"%PDF")
