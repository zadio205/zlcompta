"""Tests détaillés post-FEC : détection & reprise 1-clic Immobilisations/Emprunts/Crédits-Bails, import CSV/Excel Immo, rapprochement 164* multi-comptes & Annexe Note 8."""
import io

import openpyxl
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.main import app


def _make_fec_bytes() -> bytes:
    header = "JournalCode\tJournalLib\tEcritureNum\tEcritureDate\tCompteNum\tCompteLib\tCompAuxNum\tCompAuxLib\tPieceRef\tPieceDate\tEcritureLib\tDebit\tCredit\tEcritureLet\tDateLet\tValidDate\tMontantdevise\tIdevise"
    rows = [
        # À-nouveau Immo + Amort + Capitaux
        "AN\tÀ Nouveau\tAN-01\t20250101\t215400\tMatériel industriel\t\t\tAN1\t20250101\tTour CNC Atelier\t12000,00\t0,00\t\t\t20250101\t\tEUR",
        "AN\tÀ Nouveau\tAN-01\t20250101\t281540\tAmort matériel ind.\t\t\tAN1\t20250101\tCumul amort AN\t0,00\t4000,00\t\t\t20250101\t\tEUR",
        "AN\tÀ Nouveau\tAN-01\t20250101\t512000\tBanque\t\t\tAN1\t20250101\tTrésorerie\t20000,00\t0,00\t\t\t20250101\t\tEUR",
        "AN\tÀ Nouveau\tAN-01\t20250101\t101000\tCapital\t\t\tAN1\t20250101\tCapital social\t0,00\t10000,00\t\t\t20250101\t\tEUR",
        "AN\tÀ Nouveau\tAN-01\t20250101\t164100\tEmprunt BNP Equipement\t\t\tAN1\t20250101\tSolde init BNP\t0,00\t10000,00\t\t\t20250101\t\tEUR",
        "AN\tÀ Nouveau\tAN-01\t20250101\t164200\tEmprunt BPI Innovation\t\t\tAN1\t20250101\tSolde init BPI\t0,00\t8000,00\t\t\t20250101\t\tEUR",
        # Acquisition Immo en cours d'exercice
        "AC\tAchats\tAC-01\t20250215\t218300\tMatériel informatique\t\t\tFA-IMMO-1\t20250215\tServeur Dell PowerEdge\t3000,00\t0,00\t\t\t20250215\t\tEUR",
        "AC\tAchats\tAC-01\t20250215\t404000\tFournisseurs immo\tFRN-DELL\tDELL SAS\tFA-IMMO-1\t20250215\tServeur Dell PowerEdge\t0,00\t3000,00\t\t\t20250215\t\tEUR",
        # Intérêts emprunt 661100
        "BQ\tBanque\tBQ-01\t20250305\t661100\tIntérêts des emprunts\t\t\tEMP-INT\t20250305\tIntérêts emprunt\t420,00\t0,00\t\t\t20250305\t\tEUR",
        "BQ\tBanque\tBQ-01\t20250305\t512000\tBanque\t\t\tEMP-INT\t20250305\tIntérêts emprunt\t0,00\t420,00\t\t\t20250305\t\tEUR",
        # Loyers crédit-bail mobilier (612200) et immobilier (612500)
        "AC\tAchats\tAC-02\t20250401\t612200\tCrédit-bail mobilier\tBAIL1\tALD AUTOMOTIVE\tCB-01\t20250401\tLocation LLD Renault Trafic\t500,00\t0,00\t\t\t20250401\t\tEUR",
        "AC\tAchats\tAC-02\t20250401\t401000\tFournisseurs\tBAIL1\tALD AUTOMOTIVE\tCB-01\t20250401\tLocation LLD Renault Trafic\t0,00\t500,00\t\t\t20250401\t\tEUR",
        "AC\tAchats\tAC-03\t20250501\t612200\tCrédit-bail mobilier\tBAIL1\tALD AUTOMOTIVE\tCB-02\t20250501\tLocation LLD Renault Trafic\t500,00\t0,00\t\t\t20250501\t\tEUR",
        "AC\tAchats\tAC-03\t20250501\t401000\tFournisseurs\tBAIL1\tALD AUTOMOTIVE\tCB-02\t20250501\tLocation LLD Renault Trafic\t0,00\t500,00\t\t\t20250501\t\tEUR",
        "AC\tAchats\tAC-04\t20250601\t612500\tCrédit-bail immobilier\tBAIL2\tNATIXIS LEASE IMMO\tCB-03\t20250601\tEntrepôt logistique Lyon\t2000,00\t0,00\t\t\t20250601\t\tEUR",
        "AC\tAchats\tAC-04\t20250601\t401000\tFournisseurs\tBAIL2\tNATIXIS LEASE IMMO\tCB-03\t20250601\tEntrepôt logistique Lyon\t0,00\t2000,00\t\t\t20250601\t\tEUR",
    ]
    return ("\n".join([header] + rows)).encode("utf-8")


def test_fec_post_import_detection_and_one_click_creation():
    fec_bytes = _make_fec_bytes()
    with TestClient(app) as client:
        # 1. Prévisualisation FEC : vérifier post_import_hints
        prev = client.post(
            "/api/companies/fec-preview",
            files={"file": ("333444552FEC20251231.txt", fec_bytes, "text/plain")},
        )
        assert prev.status_code == 200, prev.text
        hints = prev.json()["post_import_hints"]
        assert hints["asset_lines_count"] == 2
        assert hints["loan_accounts_164"] == ["164100", "164200"]
        assert hints["leasing_accounts_612"] == ["612200", "612500"]

        # 2. Reprise complète de dossier depuis ce FEC
        rep = client.post(
            "/api/companies/reprise-fec",
            data={"attach_documents": "false", "name": "SAS Reprise Immo Emp CB", "siren": "333444552"},
            files={"fec_file": ("333444552FEC20251231.txt", fec_bytes, "text/plain")},
        )
        assert rep.status_code == 200, rep.text
        cid = rep.json()["company"]["id"]
        fyid = rep.json()["fiscal_year_id"]

        # 3. Récupérer les suggestions post-FEC
        sug_res = client.get(f"/api/companies/{cid}/v3/fec-post-import-suggestions?fiscal_year_id={fyid}")
        assert sug_res.status_code == 200
        sug = sug_res.json()
        assert len(sug["assets"]) == 2
        origins = {a["asset_account"]: a["origin"] for a in sug["assets"]}
        assert origins == {"215400": "A_NOUVEAU", "218300": "ACQUISITION"}

        assert len(sug["loans"]) == 2
        assert {l["account_loan"]: l["crd_comptable"] for l in sug["loans"]} == {"164100": 10000.0, "164200": 8000.0}
        assert all(abs(l["interest_661_detected"] - 420.0) < 0.01 for l in sug["loans"])

        assert len(sug["leasings"]) == 2
        cb_map = {c["account_num"]: c for c in sug["leasings"]}
        assert cb_map["612200"]["contract_type"] == "MOBILIER"
        assert abs(cb_map["612200"]["total_rent_fy"] - 1000.0) < 0.01
        assert abs(cb_map["612200"]["monthly_rent_ht"] - 500.0) < 0.01
        assert cb_map["612500"]["contract_type"] == "IMMOBILIER"
        assert abs(cb_map["612500"]["total_rent_fy"] - 2000.0) < 0.01

        # 4. Appliquer toutes les suggestions en 1 clic
        apply_res = client.post(
            f"/api/companies/{cid}/v3/fec-post-import-apply",
            json={"assets": sug["assets"], "loans": sug["loans"], "leasings": sug["leasings"]},
        )
        assert apply_res.status_code == 200, apply_res.text
        adata = apply_res.json()
        assert adata == {"assets_created": 2, "loans_created": 2, "leasings_created": 2}

        # 5. Vérifier idempotence : 0 nouvelle suggestion & 0 doublon si on rappelle
        sug_after = client.get(f"/api/companies/{cid}/v3/fec-post-import-suggestions?fiscal_year_id={fyid}").json()
        assert sug_after == {"assets": [], "loans": [], "leasings": []}

        # 6. Vérifier le rapprochement Emprunts multi-comptes 164* (164100 + 164200 = 18 000 €)
        loans_ov = client.get(f"/api/companies/{cid}/v3/loans?fiscal_year_id={fyid}").json()
        r164 = loans_ov["reconciliation_164"]
        assert abs(r164["solde_comptable_164_total"] - 18000.0) < 0.01
        assert abs(r164["solde_comptable_164000"] - 18000.0) < 0.01
        assert len(r164["accounts_164_detail"]) == 2
        assert {d["account_num"]: d["solde"] for d in r164["accounts_164_detail"]} == {"164100": 10000.0, "164200": 8000.0}

        # 7. Vérifier le rapprochement Immobilisations : les valeurs brutes 215400 (12 000) et 218300 (3 000) sont désormais à OK !
        assets_ov = client.get(f"/api/companies/{cid}/assets/full?fiscal_year_id={fyid}").json()
        brut_rec = {r["account_num"]: r for r in assets_ov["reconciliation"] if r["type"].startswith("BRUT")}
        assert brut_rec["215400"]["status"] == "OK"
        assert brut_rec["218300"]["status"] == "OK"

        # 8. Vérifier l'aperçu Crédit-Bail & Rapprochement 612*
        cb_ov = client.get(f"/api/companies/{cid}/v3/leasings?fiscal_year_id={fyid}").json()
        assert cb_ov["summary"]["contracts_count"] == 2
        assert abs(cb_ov["reconciliation_612"]["solde_comptable_612"] - 3000.0) < 0.01


def test_assets_csv_and_xlsx_import_and_leasing_annexe_note8():
    with TestClient(app) as client:
        r_comp = client.post(
            "/api/companies",
            json={
                "name": "SAS Import CSV XLSX & CB",
                "siren": "444555668",
                "siret": "44455566800015",
                "legal_form": "SAS",
                "tax_regime": "REEL_NORMAL",
                "tax_system": "IS",
                "tva_regime": "CA3_MENSUEL",
                "initial_millesime": 2025,
            },
        )
        assert r_comp.status_code == 200
        cid = r_comp.json()["id"]
        fyid = r_comp.json()["fiscal_years"][0]["id"]

        # 1. Téléchargement du modèle CSV
        tpl = client.get(f"/api/companies/{cid}/assets/import-template")
        assert tpl.status_code == 200 and "Libell" in tpl.text

        # 2. Import CSV d'immobilisations
        csv_payload = (
            "Libellé;Compte immo;Date acquisition;Valeur origine HT;Durée;Mode;Localisation\n"
            "MacBook Pro M4;218300;2025-01-10;3000,00;3;LINEAIRE;Siège\n"
            "Logiciel ERP;205000;2025-02-01;4500,00;3;LINEAIRE;Cloud\n"
        ).encode("utf-8")
        r_csv = client.post(
            f"/api/companies/{cid}/assets/import-file",
            files={"file": ("immo_cabinet.csv", csv_payload, "text/csv")},
        )
        assert r_csv.status_code == 200, r_csv.text
        assert r_csv.json()["imported_count"] == 2

        # Ré-import du même CSV -> 0 créé, 2 doublons ignorés
        r_csv_dup = client.post(
            f"/api/companies/{cid}/assets/import-file",
            files={"file": ("immo_cabinet.csv", csv_payload, "text/csv")},
        )
        assert r_csv_dup.json()["imported_count"] == 0 and r_csv_dup.json()["skipped_count"] == 2

        # 3. Import Excel (.xlsx) d'immobilisations
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Désignation", "Compte", "Date", "Valeur brute", "Durée (ans)", "Mode"])
        ws.append(["Fourgon électrique Kangoo", "218200", "2025-03-15", 24000.0, 5, "DEGRESSIF"])
        xbuf = io.BytesIO()
        wb.save(xbuf)
        r_xlsx = client.post(
            f"/api/companies/{cid}/assets/import-file",
            files={"file": ("immo.xlsx", xbuf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r_xlsx.status_code == 200, r_xlsx.text
        assert r_xlsx.json()["imported_count"] == 1

        assets_ov = client.get(f"/api/companies/{cid}/assets/full?fiscal_year_id={fyid}").json()
        assert len(assets_ov["inventory"]) == 3

        # 4. Créer un contrat de Crédit-Bail longue durée (7 ans = 84 mois, démarrant 2025-01-01, 1000 €/mois, option 1500 €)
        # Exercice 2025 = 12 mois écoulés (12 000 €). Reste 72 mois après 2025-12 :
        #   <= 1 an : 12 * 1000 = 12 000 €
        #   1 à 5 ans : 48 * 1000 = 48 000 €
        #   > 5 ans : 12 * 1000 = 12 000 €
        #   Option : 1 500 € -> Engagement total hors bilan = 73 500 €
        r_cb = client.post(
            f"/api/companies/{cid}/v3/leasings",
            json={
                "name": "Presse Offset Numérique",
                "lessor": "BNP Lease",
                "contract_type": "MOBILIER",
                "account_num": "612200",
                "asset_original_value": 85000.0,
                "start_date": "2025-01-01",
                "duration_months": 84,
                "monthly_rent_ht": 1000.0,
                "residual_purchase_option": 1500.0,
            },
        )
        assert r_cb.status_code == 200
        cb_id = r_cb.json()["id"]

        cb_ov = client.get(f"/api/companies/{cid}/v3/leasings?fiscal_year_id={fyid}").json()
        s = cb_ov["summary"]
        assert abs(s["total_rent_fy"] - 12000.0) < 0.01
        assert abs(s["remaining_lt_1y"] - 12000.0) < 0.01
        assert abs(s["remaining_1_to_5y"] - 48000.0) < 0.01
        assert abs(s["remaining_gt_5y"] - 12000.0) < 0.01
        assert abs(s["total_purchase_options"] - 1500.0) < 0.01
        assert abs(s["total_off_balance_commitment"] - 73500.0) < 0.01

        # 5. Vérifier que les engagements de crédit-bail remontent dans l'Annexe Légale PDF (Note 8)
        pdf_res = client.get(
            f"/api/companies/{cid}/plaquette/pdf?fiscal_year_id={fyid}&forms=PLAQUETTE-ANNEXE"
        )
        assert pdf_res.status_code == 200
        reader = PdfReader(io.BytesIO(pdf_res.content))
        pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        assert "73 500,00" in pdf_text
        assert "12 000,00" in pdf_text
        assert "48 000,00" in pdf_text

        # 6. Suppression contrat
        del_res = client.delete(f"/api/companies/{cid}/v3/leasings/{cb_id}")
        assert del_res.status_code == 200
        assert client.get(f"/api/companies/{cid}/v3/leasings?fiscal_year_id={fyid}").json()["summary"]["contracts_count"] == 0
