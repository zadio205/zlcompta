"""Tests des évolutions Pennylane & MyUnisoft dans ZLCompta :
- Portefeuille multi-dossiers cabinet
- Règles d'affectation bancaires CRUD + ré-application + comptabilisation en lot
- Balance comparative N / N-1 + détection d'anomalies
- Lettrage & Délettrage
- Balance auxiliaire & âgée (411 / 401)
- Cadrage TVA périodique (M01..M12, T1..T4, Débits/Encaissements) + verrouillage bloquant les écritures rétroactives
- Seuil de signification (Materiality), Cut-Off prorata temporis + extourne auto N+1, Créances douteuses (416/491/68174)
- Export PDF consolidé du Dossier de Révision Complet
"""
from fastapi.testclient import TestClient

from app.main import app


def test_pennylane_myunisoft_upgrades():
    with TestClient(app) as client:
        # 1. Portefeuille multi-dossiers cabinet
        port = client.get("/api/companies/cabinet/portfolio")
        assert port.status_code == 200
        pdata = port.json()
        assert pdata["totals"]["companies_count"] >= 1
        assert len(pdata["dossiers"]) >= 1
        first_dossier = pdata["dossiers"][0]
        assert "revision_pct" in first_dossier
        assert "bank_pending" in first_dossier
        assert "ged_pending" in first_dossier

        companies = client.get("/api/companies").json()
        c1 = companies[0]
        cid = c1["id"]
        fy = next(f for f in c1["fiscal_years"] if f["millesime"] == 2025)
        fy_id = fy["id"]

        # 2. Banque : Règles d'affectation CRUD + apply + import CSV + batch booking
        r_create = client.post(
            f"/api/companies/{cid}/banking/rules",
            json={
                "keyword": "FIGMA-PRO",
                "target_account": "613500",
                "tva_rate": 20.0,
                "label_override": "Abonnement Figma",
            },
        )
        assert r_create.status_code == 200
        rule_id = r_create.json()["id"]

        r_list = client.get(f"/api/companies/{cid}/banking/rules")
        assert r_list.status_code == 200
        assert any(r["id"] == rule_id for r in r_list.json())

        r_upd = client.put(
            f"/api/companies/{cid}/banking/rules/{rule_id}",
            json={
                "keyword": "FIGMA-PRO",
                "target_account": "651000",
                "tva_rate": 20.0,
                "label_override": "Licence SaaS Figma",
            },
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["target_account"] == "651000"

        # Import 2 opérations bancaires via CSV puis apply rules + book batch
        csv_content = (
            "date;label;amount\n"
            "2025-05-10;PRELEVEMENT FIGMA-PRO MAI;-48.00\n"
            "2025-05-12;VIR CLIENT TEST BATCH;1200.00\n"
        ).encode("utf-8")
        imp = client.post(
            f"/api/companies/{cid}/banking/import-statement?format_type=CSV",
            files={"file": ("releve_test.csv", csv_content, "text/csv")},
        )
        assert imp.status_code == 200

        r_apply = client.post(f"/api/companies/{cid}/banking/rules/apply")
        assert r_apply.status_code == 200

        b_state = client.get(f"/api/companies/{cid}/banking/state?fiscal_year_id={fy_id}").json()
        pending_txs = [t for t in b_state["transactions"] if not t["reconciled"]]
        figma_tx = next((t for t in pending_txs if "FIGMA-PRO" in t["label"]), None)
        assert figma_tx is not None
        assert figma_tx["suggested_account"] == "651000"

        batch_res = client.post(
            f"/api/companies/{cid}/banking/transactions/book-batch",
            json={
                "fiscal_year_id": fy_id,
                "items": [{"tx_id": figma_tx["id"], "target_account": "651000"}],
            },
        )
        assert batch_res.status_code == 200
        assert batch_res.json()["booked_count"] == 1

        r_del = client.delete(f"/api/companies/{cid}/banking/rules/{rule_id}")
        assert r_del.status_code == 200

        # 3. Balance comparative N / N-1 + détection anomalies
        tb = client.get(f"/api/companies/{cid}/trial-balance?fiscal_year_id={fy_id}")
        assert tb.status_code == 200
        tb_data = tb.json()
        assert len(tb_data["rows"]) > 0
        row0 = tb_data["rows"][0]
        assert "solde_n1" in row0
        assert "variation_eur" in row0
        assert "anomaly" in row0

        # 4. Grand livre + Lettrage + Délettrage + Balance auxiliaire & âgée
        gl = client.get(f"/api/companies/{cid}/general-ledger?fiscal_year_id={fy_id}&account_prefix=411")
        assert gl.status_code == 200
        gl_data = gl.json()
        assert isinstance(gl_data, list) and len(gl_data) >= 1
        assert "ged_doc_id" in gl_data[0]["movements"][0]
        # Créer 2 écritures équilibrées sur 411000 pour tester lettrage + délettrage proprement
        e1 = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": "2025-06-15",
                "piece_ref": "LET-TEST-1",
                "label": "Test lettrage débit 411",
                "lines": [
                    {"account_num": "411000", "comp_aux_num": "CLITEST", "comp_aux_lib": "Client Test Lettrage", "line_label": "Facture test", "debit": 240.0, "credit": 0.0},
                    {"account_num": "706000", "line_label": "Produit test", "debit": 0.0, "credit": 240.0},
                ],
            },
        )
        assert e1.status_code == 200
        e2 = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "BQ",
                "ecriture_date": "2025-06-20",
                "piece_ref": "LET-TEST-2",
                "label": "Test lettrage crédit 411",
                "lines": [
                    {"account_num": "512000", "line_label": "Règlement test", "debit": 240.0, "credit": 0.0},
                    {"account_num": "411000", "comp_aux_num": "CLITEST", "comp_aux_lib": "Client Test Lettrage", "line_label": "Règlement client", "debit": 0.0, "credit": 240.0},
                ],
            },
        )
        assert e2.status_code == 200
        l1_id = next(l["id"] for l in e1.json()["lines"] if l["account_num"] == "411000")
        l2_id = next(l["id"] for l in e2.json()["lines"] if l["account_num"] == "411000")

        let_res = client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": [l1_id, l2_id]})
        assert let_res.status_code == 200
        letter_code = let_res.json()["letter_code"]

        unlet_res = client.post(f"/api/companies/{cid}/unlettrage", json={"letter_code": letter_code})
        assert unlet_res.status_code == 200
        assert unlet_res.json()["unmatched_lines"] >= 2

        aux_res = client.get(f"/api/companies/{cid}/auxiliary-balance?fiscal_year_id={fy_id}")
        assert aux_res.status_code == 200
        aux_data = aux_res.json()
        assert "clients" in aux_data and "suppliers" in aux_data and "totals" in aux_data

        # 5. Paramètres de révision (seuil de signification)
        s_get = client.get(f"/api/companies/{cid}/v3/revision/settings")
        assert s_get.status_code == 200
        s_put = client.put(
            f"/api/companies/{cid}/v3/revision/settings",
            json={"materiality_amount": 750.0, "materiality_pct_ca": 1.5},
        )
        assert s_put.status_code == 200
        assert s_put.json()["materiality_amount"] == 750.0

        # 6. Cadrage TVA périodique (M01, T1, ENCAISSEMENTS) + Verrouillage bloquant les écritures rétroactives
        tva_t1 = client.get(
            f"/api/companies/{cid}/v3/revision/tva/periodic?fiscal_year_id={fy_id}&period_code=T1&exigibilite=ENCAISSEMENTS"
        )
        assert tva_t1.status_code == 200
        assert tva_t1.json()["period_code"] == "T1"
        assert tva_t1.json()["exigibilite"] == "ENCAISSEMENTS"

        lock_res = client.post(
            f"/api/companies/{cid}/v3/revision/tva/lock-period",
            json={"fiscal_year_id": fy_id, "period_code": "M01", "exigibilite": "DEBITS"},
        )
        assert lock_res.status_code == 200
        lock_id = lock_res.json()["id"]

        # Une écriture datée en janvier 2025 doit être refusée (400) tant que M01 est verrouillé
        blocked_entry = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": "2025-01-15",
                "piece_ref": "BLOCKED-M01",
                "label": "Tentative rétroactive en période verrouillée",
                "lines": [
                    {"account_num": "616000", "line_label": "Assurance", "debit": 100.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": 100.0},
                ],
            },
        )
        assert blocked_entry.status_code == 400
        assert "verrouill" in blocked_entry.json()["detail"].lower()

        unlock_res = client.delete(f"/api/companies/{cid}/v3/revision/tva/lock-period/{lock_id}")
        assert unlock_res.status_code == 200

        # 7. Cut-Off Prorata Temporis + Extourne auto 01/01/N+1
        cutoff = client.post(
            f"/api/companies/{cid}/v3/revision/cutoff-prorata",
            json={
                "fiscal_year_id": fy_id,
                "cutoff_type": "CCA",
                "base_account": "616000",
                "label": "Assurance multirisque 2025-2026",
                "total_amount_ht": 3650.0,
                "period_start": "2025-07-01",
                "period_end": "2026-06-30",
                "auto_extourne_n1": True,
            },
        )
        assert cutoff.status_code == 200
        cdata = cutoff.json()
        assert cdata["prorata_days_total"] == 365
        assert cdata["prorata_days_n1"] == 181
        assert abs(cdata["cutoff_ht"] - 1810.0) < 0.05
        assert cdata["extourne_ecriture_num"] is not None

        # 8. Créance douteuse (416/411 + 68174/491)
        doubtful = client.post(
            f"/api/companies/{cid}/v3/revision/doubtful-receivable",
            json={
                "fiscal_year_id": fy_id,
                "client_name": "SARL Client Litige",
                "comp_aux_num": "CLILIT",
                "amount_ttc": 6000.0,
                "tva_rate": 20.0,
                "provision_pct": 60.0,
            },
        )
        assert doubtful.status_code == 200
        dd = doubtful.json()
        assert dd["amount_ht"] == 5000.0
        assert dd["depreciation_ht"] == 3000.0
        assert dd["reclass_ecriture_num"]
        assert dd["depreciation_ecriture_num"]

        # 9. Export PDF Dossier de Révision Complet
        pdf_res = client.get(f"/api/companies/{cid}/v3/revision/dossier-pdf?fiscal_year_id={fy_id}")
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"].startswith("application/pdf")
        assert pdf_res.content[:5] == b"%PDF-"

        # 10. Centre d'Anomalies Bloquantes (un compte 471 non soldé doit remonter en BLOQUANT avec deep-link)
        e471 = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fy_id,
                "journal_code": "OD",
                "ecriture_date": "2025-07-10",
                "piece_ref": "ATT-471",
                "label": "Montant en attente d'affectation",
                "lines": [
                    {"account_num": "471000", "line_label": "Compte d'attente test", "debit": 350.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": 350.0},
                ],
            },
        )
        assert e471.status_code == 200

        anom_res = client.get(f"/api/companies/{cid}/v3/anomalies?fiscal_year_id={fy_id}")
        assert anom_res.status_code == 200
        adata = anom_res.json()
        assert adata["blocking_count"] >= 1
        assert adata["status"] == "BLOQUANT"
        item_471 = next((i for i in adata["items"] if i["code"] == "471000"), None)
        assert item_471 is not None
        assert item_471["severity"] == "BLOCKING"
        assert item_471["target_page"] == "revision"
        assert item_471["target_account"] == "471000"
