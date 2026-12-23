import json
from datetime import datetime
from fastapi.testclient import TestClient
from app.database import SessionLocal
from app.main import app
from app.models import BankConnection
from app.services.banking import compute_powens_hmac


def test_full_zlcompta_v2_end_to_end():
    with TestClient(app) as client:
        # 1. Health & Local Users (3 roles)
        assert client.get("/api/health").status_code == 200
        users = client.get("/api/users").json()
        assert len(users) == 3
        assert {u["role"] for u in users} == {"EXPERT_COMPTABLE", "COLLABORATEUR", "DIRIGEANT"}

        # 2. Companies & Fiscal Years
        companies = client.get("/api/companies").json()
        assert len(companies) >= 2
        c1 = companies[0]
        c2 = companies[1]
        fy2025 = next(fy for fy in c1["fiscal_years"] if fy["millesime"] == 2025)
        fy_c2 = c2["fiscal_years"][0]

        # 3. PCG 2025 ANC 2022-06 blocks 791000
        bad = client.post(
            f"/api/companies/{c1['id']}/entries",
            json={
                "fiscal_year_id": fy2025["id"],
                "journal_code": "OD",
                "ecriture_date": "2025-11-10",
                "piece_ref": "TEST-791",
                "label": "Test 791",
                "lines": [
                    {"account_num": "512000", "line_label": "Banque", "debit": 100.0, "credit": 0.0},
                    {"account_num": "791000", "line_label": "Transfert", "debit": 0.0, "credit": 100.0},
                ],
            },
        )
        assert bad.status_code == 400 and "ANC 2022-06" in bad.json()["detail"]

        # 4. Écriture Ouverte modifiable (PUT) & supprimable (DELETE)
        created = client.post(
            f"/api/companies/{c1['id']}/entries",
            json={
                "fiscal_year_id": fy2025["id"],
                "journal_code": "AC",
                "ecriture_date": "2025-11-12",
                "piece_ref": "MOD-001",
                "label": "Achat fournitures",
                "validate_immediately": False,
                "lines": [
                    {"account_num": "606400", "line_label": "Fournitures", "debit": 200.0, "credit": 0.0},
                    {"account_num": "401000", "line_label": "Fournisseur", "debit": 0.0, "credit": 200.0},
                ],
            },
        ).json()
        assert created["status"] == "OUVERTE"
        updated = client.put(
            f"/api/companies/{c1['id']}/entries/{created['id']}",
            json={
                "fiscal_year_id": fy2025["id"],
                "journal_code": "AC",
                "ecriture_date": "2025-11-12",
                "piece_ref": "MOD-001",
                "label": "Achat fournitures modifié",
                "lines": [
                    {"account_num": "606400", "line_label": "Fournitures modifiées", "debit": 250.0, "credit": 0.0},
                    {"account_num": "401000", "line_label": "Fournisseur", "debit": 0.0, "credit": 250.0},
                ],
            },
        )
        assert updated.status_code == 200
        assert updated.json()["label"] == "Achat fournitures modifié"
        assert client.delete(f"/api/companies/{c1['id']}/entries/{created['id']}").status_code == 200

        # 5. Statements PDFs (Bilan, CR, Balance, Grand Livre, Liasse, TVA)
        for doc_type in ["bilan", "cr", "balance", "grand-livre", "liasse", "tva"]:
            r = client.get(f"/api/companies/{c1['id']}/statements/pdf/{doc_type}?fiscal_year_id={fy2025['id']}")
            assert r.status_code == 200
            assert r.content.startswith(b"%PDF")

        # 6. Immobilisations full overview + 5 PDFs (dotations, rapprochement, inventaire, plan, cessions)
        assets = client.get(f"/api/companies/{c1['id']}/assets/full?fiscal_year_id={fy2025['id']}").json()
        assert len(assets["inventory"]) >= 3
        assert len(assets["reconciliation"]) >= 3
        for rtype in ["dotations", "rapprochement", "inventaire", "plan", "cessions"]:
            r = client.get(f"/api/companies/{c1['id']}/assets/pdf/{rtype}?fiscal_year_id={fy2025['id']}")
            assert r.status_code == 200 and r.content.startswith(b"%PDF")

        # 7. Catalogue Fiscal Complet (2571-SD, 2572-SD, 2573-SD, 2069-RCI/A/M, 1329-DEF, 2502-SD, 2067-SD, 2054-2059) + PDFs
        tf = client.get(f"/api/companies/{c1['id']}/tax-forms?fiscal_year_id={fy2025['id']}").json()
        codes = {f["code"] for f in tf["forms"]}
        for expected_code in ["2571-SD", "2572-SD", "2573-SD", "2069-RCI-SD", "2069-A-SD", "2069-M-FC-SD", "1329-DEF", "2502-SD", "2067-SD", "2054-2059"]:
            assert expected_code in codes
            r_pdf = client.get(f"/api/companies/{c1['id']}/tax-forms/{expected_code}/pdf?fiscal_year_id={fy2025['id']}")
            assert r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF")

        # 8. Passerelle Bancaire Powens & EBICS jedeclare (CFONB 120) + Webhook HMAC-SHA256 + Reconciliation PDF
        bstate = client.get(f"/api/companies/{c1['id']}/banking/state?fiscal_year_id={fy2025['id']}").json()
        assert len(bstate["connections"]) == 2
        powens_conn = next(c for c in bstate["connections"] if c["provider"] == "POWENS")
        ebics_conn = next(c for c in bstate["connections"] if c["provider"] == "EBICS_JEDECLARE")

        sync_p = client.post(f"/api/companies/{c1['id']}/banking/connections/{powens_conn['id']}/sync").json()
        assert sync_p["provider"] == "POWENS" and sync_p["inserted"] >= 2

        sync_e = client.post(f"/api/companies/{c1['id']}/banking/connections/{ebics_conn['id']}/sync").json()
        assert sync_e["provider"] == "EBICS_JEDECLARE"
        assert sync_e["statement_report"]["balance_check_ok"] is True

        # Powens HMAC-SHA256 webhook verification
        with SessionLocal() as db:
            webhook_secret = db.get(BankConnection, powens_conn["id"]).webhook_secret
        wh_path = f"/api/companies/{c1['id']}/banking/webhooks/powens"
        wh_body = json.dumps({"event": "ACCOUNT_SYNCED", "account_id": 1}).encode("utf-8")
        wh_date = datetime.utcnow().isoformat() + "Z"
        sig = compute_powens_hmac("POST", wh_path, wh_date, wh_body, webhook_secret)
        r_wh = client.post(wh_path, content=wh_body, headers={"BI-Signature": sig, "BI-Signature-Date": wh_date})
        assert r_wh.status_code == 200 and r_wh.json()["hmac_verified"] is True

        r_bpdf = client.get(f"/api/companies/{c1['id']}/banking/reconciliation/pdf?fiscal_year_id={fy2025['id']}")
        assert r_bpdf.status_code == 200 and r_bpdf.content.startswith(b"%PDF")

        # 9. Factur-X Hybride PDF/A-3 Roundtrip (Export PDF -> Import PDF -> Extract XML)
        fx_list = client.get(f"/api/companies/{c1['id']}/facturx").json()
        r_fx_pdf = client.get(f"/api/companies/{c1['id']}/facturx/{fx_list[0]['id']}/pdf")
        assert r_fx_pdf.status_code == 200 and r_fx_pdf.content.startswith(b"%PDF")
        r_fx_imp = client.post(
            f"/api/companies/{c1['id']}/facturx/import-pdf?fiscal_year_id={fy2025['id']}",
            files={"file": ("facture-entrante.pdf", r_fx_pdf.content, "application/pdf")},
        )
        # Le XML est bien relu, mais une vente du dossier ne peut pas y entrer comme achat (aller-retour : test_facturx_import)
        assert r_fx_imp.status_code == 400 and "ne peut pas être importée dans ce sens" in r_fx_imp.json()["detail"]

        # 10. Clôture d'exercice réelle + Affectation + À-Nouveaux N+1 (sur Dossier 2 pour laisser Dossier 1 ouvert)
        pre = client.get(f"/api/companies/{c2['id']}/fiscal-years/{fy_c2['id']}/pre-close").json()
        assert pre["can_close"] is True
        # Collaborateur blocked from closing (403)
        r_forbid = client.post(
            f"/api/companies/{c2['id']}/fiscal-years/{fy_c2['id']}/close",
            headers={"X-ZL-Role": "COLLABORATEUR", "X-ZL-Actor": "Lucas Bernard"},
        )
        assert r_forbid.status_code == 403
        # Expert-Comptable closes cleanly
        r_close = client.post(
            f"/api/companies/{c2['id']}/fiscal-years/{fy_c2['id']}/close",
            headers={"X-ZL-Role": "EXPERT_COMPTABLE", "X-ZL-Actor": "Claire Moreau (EC)"},
        )
        assert r_close.status_code == 200
        assert r_close.json()["an_ecriture_num"].startswith("AN-")
        # L'affectation attend la décision de l'assemblée
        next_label = r_close.json()["next_fiscal_year_label"]
        r_aff = client.post(
            f"/api/companies/{c2['id']}/fiscal-years/{fy_c2['id']}/allocate-result",
            json={"assembly_date": f"{fy_c2['millesime'] + 1}-05-15", "dividendes_amount": 2000.0},
        )
        assert r_aff.status_code == 200, r_aff.text
        assert r_aff.json()["ecriture_num"].startswith("OD-") and r_aff.json()["fiscal_year_label"] == next_label

        # 11. PAF SHA-256 Chain intact with actor tracing
        paf = client.get(f"/api/companies/{c2['id']}/paf-chain").json()
        assert paf["is_intact"] is True
        assert any(b["event_type"] == "CLOTURE_EXERCICE" and b["actor_role"] == "EXPERT_COMPTABLE" for b in paf["blocks"])


def test_zlcompta_v3_all_six_benchmark_packs():
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c1 = companies[0]
        fy2025 = next(fy for fy in c1["fiscal_years"] if fy["millesime"] == 2025)

        # Pack 1: Révision par cycles + Flux Analysis N/N-1 + Cadrage TVA
        rev = client.get(f"/api/companies/{c1['id']}/v3/revision?fiscal_year_id={fy2025['id']}").json()
        assert len(rev["cycles"]) == 8
        assert rev["has_n1_comparison"] is True
        assert "cadrage_tva" in rev
        cy0 = rev["cycles"][0]
        assert client.patch(
            f"/api/companies/{c1['id']}/v3/revision/cycles/{cy0['id']}",
            json={"status": "REVISE", "reviewer_comment": "Rapprochement vérifié", "client_question": "Justificatif à fournir ?"},
        ).status_code == 200

        # Pack 2: Import FEC, Import OD Paie Silae/DSN, Lettrage auto & Réimputation en masse
        fec_txt = client.get(f"/api/companies/{c1['id']}/fec/download?fiscal_year_id={fy2025['id']}").text
        r_fec_imp = client.post(
            f"/api/companies/{c1['id']}/v3/import-fec?fiscal_year_id={fy2025['id']}",
            files={"file": ("reprise.txt", fec_txt.encode("utf-8"), "text/plain")},
        )
        assert r_fec_imp.status_code == 200 and r_fec_imp.json()["imported_entries"] >= 1

        r_pay = client.post(
            f"/api/companies/{c1['id']}/v3/import-payroll",
            json={
                "fiscal_year_id": fy2025["id"],
                "period_label": "Décembre 2025",
                "od_date": "2025-12-31",
                "salaires_bruts": 12000.0,
                "charges_patronales": 4800.0,
                "charges_salariales": 2640.0,
                "pas_impot_source": 950.0,
            },
        )
        assert r_pay.status_code == 200 and r_pay.json()["net_a_payer"] == 8410.0

        r_let = client.post(f"/api/companies/{c1['id']}/v3/auto-lettrage?fiscal_year_id={fy2025['id']}")
        assert r_let.status_code == 200 and r_let.json()["matched_pairs"] >= 1

        # Pack 3: OCR Factures + GED (Upload & Download inline)
        sample_invoice = b"FACTURE FA-OCR-999\nSIREN 424761419\nOVHcloud SAS\nDate: 15/11/2025\nTotal HT 1000.00 EUR\nTVA 20% 200.00 EUR\nTotal TTC 1200.00 EUR"
        r_ged = client.post(
            f"/api/companies/{c1['id']}/v3/ged/upload?fiscal_year_id={fy2025['id']}&folder=ANNUEL&category=FACTURE",
            files={"file": ("facture-ovh.txt", sample_invoice, "text/plain")},
        )
        assert r_ged.status_code == 200
        ocr = r_ged.json()["ocr_data"]
        assert ocr["siren"] == "424761419"
        assert ocr["suggested_account"] == "626000"
        assert client.get(f"/api/companies/{c1['id']}/v3/ged/{r_ged.json()['id']}/file").status_code == 200

        # Pack 4: Emprunts / ICNE & Analytique / Budgets
        loans = client.get(f"/api/companies/{c1['id']}/v3/loans?fiscal_year_id={fy2025['id']}").json()
        assert len(loans["loans"]) >= 1
        assert len(loans["loans"][0]["schedule"]) == 60
        r_icne = client.post(f"/api/companies/{c1['id']}/v3/loans/{loans['loans'][0]['id']}/book-icne?fiscal_year_id={fy2025['id']}")
        assert r_icne.status_code == 200 and r_icne.json()["icne"] > 0

        ana = client.get(f"/api/companies/{c1['id']}/v3/analytics?fiscal_year_id={fy2025['id']}").json()
        assert len(ana["axes"]) >= 2 and len(ana["budget_vs_actual"]) >= 4

        # Pack 5: CRM Tiers (INSEE lookup), Devis -> Facture Factur-X -> Avoir, Balance Âgée & Relances
        insee = client.get("/api/v3/insee/lookup?q=552100554").json()
        assert insee["siren"] == "552100554" and insee["tva_intracom"].startswith("FR")

        crm = client.get(f"/api/companies/{c1['id']}/v3/crm?fiscal_year_id={fy2025['id']}").json()
        assert len(crm["third_parties"]) >= 3 and "clients" in crm["aged_balance"]
        quote = next(d for d in crm["documents"] if d["doc_type"] == "DEVIS")
        r_conv = client.post(f"/api/companies/{c1['id']}/v3/crm/documents/{quote['id']}/convert")
        assert r_conv.status_code == 200 and r_conv.json()["doc_number"].startswith("FAC")
        r_av = client.post(f"/api/companies/{c1['id']}/v3/crm/documents/{r_conv.json()['invoice_id']}/credit-note")
        assert r_av.status_code == 200 and r_av.json()["doc_number"].startswith("AV")

        # Pack 6: NDF/IK, Multi-Devises (476/477), Consolidation Groupe & LAB/KYC PDF
        gov = client.get(f"/api/companies/{c1['id']}/v3/governance?fiscal_year_id={fy2025['id']}").json()
        assert len(gov["expenses"]) >= 2
        assert gov["fx"]["total_476_perte_latente"] > 0 or gov["fx"]["total_477_gain_latent"] > 0
        assert gov["consolidation"]["entities_count"] >= 2

        r_book_exp = client.post(f"/api/companies/{c1['id']}/v3/expenses/{gov['expenses'][0]['id']}/book")
        assert r_book_exp.status_code == 200
        r_book_fx = client.post(f"/api/companies/{c1['id']}/v3/fx/book-conversion?fiscal_year_id={fy2025['id']}")
        assert r_book_fx.status_code == 200 and len(r_book_fx.json()["created_entries"]) >= 1
        r_lab_pdf = client.get(f"/api/companies/{c1['id']}/v3/lab/pdf")
        assert r_lab_pdf.status_code == 200 and r_lab_pdf.content.startswith(b"%PDF")


def test_account_by_account_revision_and_official_dgfip_millesimes():
    with TestClient(app) as client:
        # 1. Verified DGFiP / EDIFICAS Millésimes 2024, 2025, 2026
        catalog = client.get("/api/companies/millesimes/catalog").json()
        by_year = {m["millesime"]: m for m in catalog}
        assert {2024, 2025, 2026}.issubset(set(by_year.keys()))
        m2026 = by_year[2026]
        assert m2026["campaign_open_tva"] == "2026-02-09"
        assert m2026["campaign_open_tdfc"] == "2026-04-01"
        assert "11084" in m2026["cerfa_catalog"]["2065-SD"]
        assert "12404" in m2026["cerfa_catalog"]["2572-SD"]
        assert m2026["cvae_rate_max"] == 0.0028

        # 2. EDI-TDFC Vol. IV controls & RFF+ROF:IS1
        companies = client.get("/api/companies").json()
        c1 = companies[0]
        fy2025 = next(fy for fy in c1["fiscal_years"] if fy["millesime"] == 2025)

        liasse = client.get(f"/api/companies/{c1['id']}/edi/liasse?fiscal_year_id={fy2025['id']}").json()
        assert liasse["rof_is"] == "IS1"
        assert len(liasse["vol4_controls"]) >= 4
        assert all(ctrl["ok"] is True for ctrl in liasse["vol4_controls"])

        gen_tdfc = client.post(
            f"/api/companies/{c1['id']}/edi/generate",
            json={"fiscal_year_id": fy2025["id"], "procedure": "EDI-TDFC"},
        )
        assert gen_tdfc.status_code == 200
        assert "RFF+ROF:IS1" in gen_tdfc.json()["edifact_payload"]

        # 3. Interactive Account-by-Account Revision Workbench
        wp = client.get(f"/api/companies/{c1['id']}/v3/revision/accounts/512000?fiscal_year_id={fy2025['id']}").json()
        assert wp["account_num"] == "512000"
        assert len(wp["movements"]) >= 1
        line_id = wp["movements"][0]["line_id"]

        # Toggle pointage on single line & point-all
        toggled = client.post(f"/api/companies/{c1['id']}/v3/revision/lines/{line_id}/toggle-point").json()
        assert toggled["line_id"] == line_id and toggled["is_pointed"] is True

        p_all = client.post(f"/api/companies/{c1['id']}/v3/revision/accounts/512000/point-all?fiscal_year_id={fy2025['id']}&pointed=true").json()
        assert p_all["updated_lines"] >= 1

        # Update account workpaper note, client question & REVISE status
        upd = client.patch(
            f"/api/companies/{c1['id']}/v3/revision/accounts/512000?fiscal_year_id={fy2025['id']}",
            json={"status": "REVISE", "note": "Solde bancaire rapproché au relevé 31/12.", "client_question": "Justificatif virement 15/12 ?"},
        )
        assert upd.status_code == 200 and upd.json()["status"] == "REVISE"

        # Inline OD de révision (CCA)
        od_res = client.post(
            f"/api/companies/{c1['id']}/v3/revision/od",
            json={
                "fiscal_year_id": fy2025["id"],
                "account_num": "622600",
                "od_type": "CCA",
                "amount_ht": 450.0,
                "label": "CCA Honoraires N+1",
            },
        )
        assert od_res.status_code == 200 and od_res.json()["ecriture_num"].startswith("OD-")

        # Inline line reclassification on an Open Entry
        open_e = client.post(
            f"/api/companies/{c1['id']}/entries",
            json={
                "fiscal_year_id": fy2025["id"],
                "journal_code": "AC",
                "ecriture_date": "2025-11-20",
                "piece_ref": "RECL-01",
                "label": "Test réimputation compte à compte",
                "validate_immediately": False,
                "lines": [
                    {"account_num": "606400", "line_label": "Charge à réimputer", "debit": 150.0, "credit": 0.0},
                    {"account_num": "401000", "line_label": "Fournisseur", "debit": 0.0, "credit": 150.0},
                ],
            },
        ).json()
        target_line_id = open_e["lines"][0]["id"]
        recl = client.post(
            f"/api/companies/{c1['id']}/v3/revision/lines/{target_line_id}/reclassify",
            json={"new_account_num": "622600"},
        )
        assert recl.status_code == 200 and recl.json()["to_account"] == "622600"

        # Feuille Maîtresse PDF for Cycle A + Cycle Revision Guide persistence
        rev_all = client.get(f"/api/companies/{c1['id']}/v3/revision?fiscal_year_id={fy2025['id']}").json()
        cyc_a = next(c for c in rev_all["cycles"] if c["cycle_code"] == "A")
        assert cyc_a["guide_total_count"] == 5 and len(cyc_a["guide_items"]) == 5
        guide_updated = [{**g, "answer": "OUI", "comment": "Contrôlé au 31/12"} for g in cyc_a["guide_items"]]
        r_guide = client.patch(
            f"/api/companies/{c1['id']}/v3/revision/cycles/{cyc_a['id']}",
            json={"status": "REVISE", "reviewer_comment": "Cycle A conforme", "guide_items": guide_updated},
        )
        assert r_guide.status_code == 200 and r_guide.json()["guide_completed_count"] == 5

        fm_pdf = client.get(f"/api/companies/{c1['id']}/v3/revision/cycles/A/pdf?fiscal_year_id={fy2025['id']}")
        assert fm_pdf.status_code == 200 and fm_pdf.content.startswith(b"%PDF")

        # 3b. Collective 411000 / 401000 Auxiliary drill-down, per-tiers pointage & revision state
        wp_411 = client.get(f"/api/companies/{c1['id']}/v3/revision/accounts/411000?fiscal_year_id={fy2025['id']}").json()
        assert wp_411["is_collective"] is True
        assert len(wp_411["auxiliaries"]) >= 5
        first_aux = wp_411["auxiliaries"][0]["aux_num"]
        wp_aux = client.get(
            f"/api/companies/{c1['id']}/v3/revision/accounts/411000?fiscal_year_id={fy2025['id']}&comp_aux_num={first_aux}"
        ).json()
        assert wp_aux["comp_aux_num"] == first_aux
        assert len(wp_aux["movements"]) >= 1
        assert all((m["comp_aux_num"] or "__NON_AFFECTE__") == first_aux for m in wp_aux["movements"])
        r_paux = client.post(
            f"/api/companies/{c1['id']}/v3/revision/accounts/411000/point-all?fiscal_year_id={fy2025['id']}&pointed=true&comp_aux_num={first_aux}"
        )
        assert r_paux.status_code == 200 and r_paux.json()["updated_lines"] == len(wp_aux["movements"])
        r_saux = client.patch(
            f"/api/companies/{c1['id']}/v3/revision/accounts/411000?fiscal_year_id={fy2025['id']}&comp_aux_num={first_aux}",
            json={"status": "REVISE", "note": "Tiers client contrôlé et pointé"},
        )
        assert r_saux.status_code == 200 and r_saux.json()["comp_aux_num"] == first_aux and r_saux.json()["status"] == "REVISE"

        # 4. Loan installment booking, CRM mark-paid & Consolidation intercompany elimination
        loans = client.get(f"/api/companies/{c1['id']}/v3/loans?fiscal_year_id={fy2025['id']}").json()
        r_inst = client.post(
            f"/api/companies/{c1['id']}/v3/loans/{loans['loans'][0]['id']}/book-installment?fiscal_year_id={fy2025['id']}&installment_num=1"
        )
        assert r_inst.status_code == 200 and r_inst.json()["ecriture_num"].startswith("BQ-")

        crm = client.get(f"/api/companies/{c1['id']}/v3/crm?fiscal_year_id={fy2025['id']}").json()
        inv = next(d for d in crm["documents"] if d["doc_type"] == "FACTURE")
        r_pay = client.patch(f"/api/companies/{c1['id']}/v3/crm/documents/{inv['id']}/pay")
        assert r_pay.status_code == 200 and r_pay.json()["status"] == "PAYE"

        conso = client.get("/api/v3/consolidation?millesime=2025&intercompany_elim=10000").json()
        assert conso["intercompany_eliminations"] == 10000.0


def test_plaquette_cerfa_selective_and_annual_millesime_update():
    from pathlib import Path
    from app.millesimes import DATA_DIR

    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c_rn = companies[0]  # SAS Atelier Pistache (REEL_NORMAL, IS)
        c_rs = companies[1]  # EURL Studio Verveine (REEL_SIMPLIFIE, IS)
        fy_rn = next(fy for fy in c_rn["fiscal_years"] if fy["millesime"] == 2025)
        fy_rs = c_rs["fiscal_years"][0]

        # 1. Plaquette catalog filters automatically by company regime (RN = 2050..2059-G, RS = 2033-A..G)
        cat_rn = client.get(f"/api/companies/{c_rn['id']}/plaquette/catalog?fiscal_year_id={fy_rn['id']}").json()
        rn_codes = {f["code"] for f in cat_rn["forms"]}
        assert {"PLAQUETTE-COUV", "2065-SD", "2065-bis-SD", "2050-SD", "2051-SD", "2052-SD", "2053-SD", "2058-A-SD", "2059-E-SD", "2059-F-SD", "2059-G-SD"}.issubset(rn_codes)
        assert "2033-A-SD" not in rn_codes

        cat_rs = client.get(f"/api/companies/{c_rs['id']}/plaquette/catalog?fiscal_year_id={fy_rs['id']}").json()
        rs_codes = {f["code"] for f in cat_rs["forms"]}
        assert {"PLAQUETTE-COUV", "2065-SD", "2033-A-SD", "2033-B-SD", "2033-C-SD", "2033-D-SD", "2033-E-SD", "2033-F-SD", "2033-G-SD"}.issubset(rs_codes)
        assert "2050-SD" not in rs_codes

        # 2. Selective multi-page official CERFA PDF preview/print
        r_pdf = client.get(
            f"/api/companies/{c_rn['id']}/plaquette/pdf?fiscal_year_id={fy_rn['id']}&codes=PLAQUETTE-COUV,2065-SD,2050-SD,2051-SD,2058-A-SD"
        )
        assert r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF") and len(r_pdf.content) > 4000

        # 3. Selective EDI-TDFC transmission directly from Plaquette
        r_edi = client.post(
            f"/api/companies/{c_rn['id']}/plaquette/send-edi-tdfc",
            json={"fiscal_year_id": fy_rn["id"], "selected_codes": ["PLAQUETTE-COUV", "2065-SD", "2050-SD", "2051-SD"]},
        )
        assert r_edi.status_code == 200
        tx = r_edi.json()
        assert tx["procedure"] == "EDI-TDFC" and tx["status"] == "GENERE_NON_TRANSMIS"
        assert tx["transmission_kind"] == "NON_TRANSMIS" and not tx["contrl_ack"]
        assert "RFF+ROF:IS1" in tx["edifact_payload"]
        assert "GIS+2065      :TDFC:2025" in tx["edifact_payload"]
        assert "GIS+2050      :TDFC:2025" in tx["edifact_payload"]
        assert "GIS+2051      :TDFC:2025" in tx["edifact_payload"]

        # 4. Annual Millesime Update Manager (Clone 2026 -> 2032, Edit, Export, Import)
        r_clone = client.post("/api/millesimes/clone", json={"from_year": 2026, "to_year": 2032})
        assert r_clone.status_code == 200
        m2032 = r_clone.json()
        assert m2032["millesime"] == 2032
        # La révision suivante n'est connue qu'à sa publication : elle n'est pas inventée
        assert m2032["cerfa_revisions"]["15949"] == "15949*08"

        r_exp = client.get("/api/millesimes/2032/export")
        assert r_exp.status_code == 200 and b'"millesime": 2032' in r_exp.content

        r_upd = client.put("/api/millesimes/2032", json={"cvae_rate_max": 0.0025})
        assert r_upd.status_code == 200 and r_upd.json()["cvae_rate_max"] == 0.0025

        r_imp = client.post("/api/millesimes/import", files={"file": ("millesime-2032.json", r_exp.content, "application/json")})
        assert r_imp.status_code == 200 and r_imp.json()["millesime"] == 2032

        # Cleanup test-generated 2032.json so live app stays on verified 2024-2027
        f2032 = Path(DATA_DIR) / "2032.json"
        if f2032.exists():
            f2032.unlink()


def test_dynamic_millesime_engine_rs_rn_and_pcg_diff():
    from app.millesimes import get_millesime
    from app.services.liasse_engine import evaluate_liasse_from_millesime

    # 1. Tous les millésimes donnent les tableaux officiels (RS 2033-A..G + RN 2050..2053)
    expected_forms = {
        "2033-A-SD", "2033-B-SD", "2033-C-SD", "2033-D-SD", "2033-E-SD", "2033-F-SD", "2033-G-SD",
        "2050-SD", "2051-SD", "2052-SD", "2053-SD",
    }
    for yr in (2024, 2025, 2026):
        pack = get_millesime(yr)
        assert expected_forms.issubset(set(pack["tables_schema"].keys()))
        assert pack["anc_2022_06_active"] is (yr >= 2025)

    # 2. Vérification dynamique sur API réelle (RN = Atelier Pistache, RS = Studio Verveine)
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c_rn = companies[0]
        c_rs = companies[1]
        fy_rn = next(fy for fy in c_rn["fiscal_years"] if fy["millesime"] == 2025)
        fy_rs = c_rs["fiscal_years"][0]

        cat_rs = client.get(f"/api/companies/{c_rs['id']}/plaquette/catalog?fiscal_year_id={fy_rs['id']}").json()
        assert cat_rs["blocking_errors"] == []
        rs_by_code = {f["code"]: f for f in cat_rs["forms"]}
        z2033a = rs_by_code["2033-A-SD"]["zones"]
        z2033b = rs_by_code["2033-B-SD"]["zones"]
        # Formulaire officiel : 010/014/028 = brut, 012/016/030 = amortissements
        assert abs(z2033a["010"] + z2033a["014"] + z2033a["028"] + z2033a["040"] - z2033a["044"]) <= 0.01
        assert abs((z2033a["110"] - z2033a["112"]) - z2033a["180"]) <= 0.05
        assert abs(z2033a["136"] - z2033b["310"]) <= 0.05

        cat_rn = client.get(f"/api/companies/{c_rn['id']}/plaquette/catalog?fiscal_year_id={fy_rn['id']}").json()
        assert cat_rn["blocking_errors"] == []
        rn_by_code = {f["code"]: f for f in cat_rn["forms"]}
        z2050 = rn_by_code["2050-SD"]["zones"]
        z2051 = rn_by_code["2051-SD"]["zones"]
        z2053 = rn_by_code["2053-SD"]["zones"]
        assert abs((z2050["CO"] - z2050["1A"]) - z2051["EE"]) <= 0.05
        assert abs(z2051["DI"] - z2053["HN"]) <= 0.05

    # 3. Différenciation PCG 2014 (2024.json) vs PCG 2025 ANC 2022-06 (2025.json) sur 791 / 675 / 775 / 657 / 757
    synthetic_bal = [
        {"account_num": "512000", "debit": 10000.0, "credit": 0.0},
        {"account_num": "791000", "debit": 0.0, "credit": 1000.0},
        {"account_num": "775000", "debit": 0.0, "credit": 5000.0},
        {"account_num": "675000", "debit": 3000.0, "credit": 0.0},
        {"account_num": "757000", "debit": 0.0, "credit": 4000.0},
        {"account_num": "657000", "debit": 1500.0, "credit": 0.0},
        {"account_num": "101000", "debit": 0.0, "credit": 4500.0},
    ]
    res_2024 = evaluate_liasse_from_millesime(get_millesime(2024), synthetic_bal)
    res_2025 = evaluate_liasse_from_millesime(get_millesime(2025), synthetic_bal)

    # 2024 (PCG 2014): 791 inclus en 230 et en FP « reprises et transferts de charges » (+1000), 775/675 en exceptionnel 290/300
    assert res_2024["values"]["2033-B-SD"]["230"] == 5000.0
    assert (res_2024["values"]["2052-SD"]["FP"], res_2024["values"]["2052-SD"]["FQ"]) == (1000.0, 4000.0)
    assert res_2024["values"]["2033-B-SD"]["290"] == 5000.0
    assert res_2024["values"]["2033-B-SD"]["300"] == 3000.0

    # 2025 (PCG 2025 ANC 2022-06): le compte 79 est supprimé ; 757 et 657 ont leurs cases F1 et G1 (édition 2026).
    # Un 775/675 saisi par erreur reste dans l'exceptionnel : l'écarter fausserait le résultat.
    assert res_2025["values"]["2033-B-SD"]["230"] == 4000.0
    assert res_2025["values"]["2052-SD"]["F1"] == 4000.0
    assert res_2025["values"]["2052-SD"]["G1"] == 1500.0
    assert res_2025["values"]["2052-SD"]["FQ"] == 0.0
    assert res_2025["values"]["2033-B-SD"]["290"] == 5000.0
    assert res_2025["values"]["2033-B-SD"]["300"] == 3000.0


def test_safe_ast_evaluator_and_blocking_validation_rules():
    import pytest
    from fastapi import HTTPException
    from app.millesimes import get_millesime
    from app.services.liasse_engine import (
        FormulaSecurityError,
        evaluate_liasse_from_millesime,
        safe_eval_expression,
        validate_selected_forms_or_raise,
    )

    vals = {
        "2033-A-SD": {"010": 15000.0, "012": 4500.0, "110": 50000.0, "180": 50000.0},
        "2033-B-SD": {"352": 12000.0},
        "2033-D-SD": {"982": 8000.0},
    }
    known = {k: set(v.keys()) for k, v in vals.items()}

    # Formules valides (intra-formulaire, inter-formulaire, fonctions autorisées)
    assert safe_eval_expression("010 - 012", "2033-A-SD", vals, known) == 10500.0
    assert safe_eval_expression("min(982, max(0, 2033-B-SD:352))", "2033-D-SD", vals, known) == 8000.0
    assert safe_eval_expression("abs(110 - 180) <= 0.05", "2033-A-SD", vals, known) is True

    # Tentatives d'injection rejetées par la liste blanche AST
    for payload in [
        "__import__('os').system('echo pwn')",
        "open('/etc/passwd')",
        "().__class__.__base__",
        "eval('1+1')",
        "(lambda x: x)(1)",
    ]:
        with pytest.raises(FormulaSecurityError):
            safe_eval_expression(payload, "2033-A-SD", vals, known)

    # Contrôle bloquant DGFiP : une balance volontairement déséquilibrée bloque l'export (HTTP 422)
    unbalanced = [
        {"account_num": "512000", "debit": 10000.0, "credit": 0.0},
        {"account_num": "101000", "debit": 0.0, "credit": 6000.0},
    ]
    eval_bad = evaluate_liasse_from_millesime(get_millesime(2025), unbalanced)
    assert any(e["code"] == "2033A-EQ-BILAN" for e in eval_bad["blocking_errors"])
    with pytest.raises(HTTPException) as exc_info:
        validate_selected_forms_or_raise(eval_bad, ["2033-A-SD"])
    assert exc_info.value.status_code == 422
    assert "2033A-EQ-BILAN" in exc_info.value.detail


def test_millesime_dynamic_fallback_clone_and_tdfc_excel_parser(tmp_path):
    import importlib.util
    import json as _json
    from pathlib import Path
    import openpyxl
    from app.millesimes import DATA_DIR, clone_millesime, get_millesime, import_millesime_json

    # 1. Fallback dynamique vers le millésime le plus récent disponible (pas codé en dur sur 2025)
    latest = get_millesime(2099)
    assert latest["millesime"] >= 2026

    # 2. clone_millesime conserve intégralement tables_schema lors du clonage N -> N+1
    f2031 = Path(DATA_DIR) / "2031.json"
    try:
        m2026 = get_millesime(2026)
        m2031 = clone_millesime(2026, 2031)
        assert m2031["tables_schema"] == m2026["tables_schema"]
        assert "2033-A-SD" in m2031["tables_schema"] and "2050-SD" in m2031["tables_schema"]
    finally:
        if f2031.exists():
            f2031.unlink()

    # 3. Script scripts/parse_tdfc_excel.py : lecture Excel TDFC, diff auto vs 2026.json & import_millesime_json()
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "parse_tdfc_excel.py"
    spec = importlib.util.spec_from_file_location("parse_tdfc_excel", script_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    excel_file = tmp_path / "dictionnaire_tdfc_2027.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Dictionnaire_TDFC"
    ws.append(["Formulaire", "Code zone", "Libellé", "Colonne", "Type", "Formule"])

    # Reprendre toutes les zones de 2033-A-SD de 2026 sauf 094 (supprimée), modifier 010, ajouter 095
    m2026 = get_millesime(2026)
    for fld in m2026["tables_schema"]["2033-A-SD"]["fields"]:
        zc = fld["zone_code"]
        if zc == "094":
            continue
        lbl = "Immobilisations incorporelles — Libellé 2027 révisé" if zc == "010" else fld["label"]
        ws.append(["2033-A", zc, lbl, fld["column"], fld["type"], fld.get("formula", "")])
    ws.append(["2033-A", "095", "Nouvelle zone TDFC 2027 — Créances numériques", "BRUT", "NUMERIC", ""])

    # Ajouter aussi 2050-SD avec modification de libellé sur AB
    for fld in m2026["tables_schema"]["2050-SD"]["fields"]:
        zc = fld["zone_code"]
        if zc.endswith("_NET") or zc.endswith("_BRUT"):
            continue
        lbl = "Concessions, brevets, logiciels & actifs numériques (2027)" if zc == "AB" else fld["label"]
        ws.append(["2050", zc, lbl, fld["column"], fld["type"], fld.get("formula", "")])
    wb.save(excel_file)

    out_json = tmp_path / "2031.json"
    report_json = tmp_path / "diff_2031.json"
    rc = mod.main([
        "--excel", str(excel_file),
        "--year", "2031",
        "--base-year", "2026",
        "--millesimes-dir", str(DATA_DIR),
        "--out", str(out_json),
        "--report", str(report_json),
    ])
    assert rc == 0
    report = _json.loads(report_json.read_text(encoding="utf-8"))
    assert report["summary"]["total_added_zones"] == 1
    assert report["summary"]["total_removed_zones"] == 1
    assert report["summary"]["total_modified_labels"] == 2
    assert report["forms"]["2033-A-SD"]["added_zones"][0]["zone_code"] == "095"
    assert report["forms"]["2033-A-SD"]["removed_zones"][0]["zone_code"] == "094"

    # Vérifie que le JSON généré conserve les pcg_rules héritées sur 010 et AB et se charge via import_millesime_json()
    raw_2031 = out_json.read_bytes()
    generated = _json.loads(raw_2031.decode("utf-8"))
    f010 = next(f for f in generated["tables_schema"]["2033-A-SD"]["fields"] if f["zone_code"] == "010")
    f095 = next(f for f in generated["tables_schema"]["2033-A-SD"]["fields"] if f["zone_code"] == "095")
    assert f010["pcg_rules"][0]["prefixes"] == ["206", "207"]
    assert f095["needs_mapping"] is True

    try:
        imported = import_millesime_json(raw_2031)
        assert imported["millesime"] == 2031
        assert "2033-A-SD" in imported["tables_schema"]
        assert "2050-SD" in imported["tables_schema"]
    finally:
        if f2031.exists():
            f2031.unlink()



