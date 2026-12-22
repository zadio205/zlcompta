"""Tests complets de conformité du module Immobilisations :
- Dérivation PCG 28x à 6 chiffres (218300 -> 281830, 205000 -> 280500)
- Plan linéaire avec prorata temporis (acquisition en cours d'année -> années + 1, reliquat exact)
- Plan dégressif & dérogatoire CGI art. 39 A (coeff 1,75 sur 5 ans, prorata mois entiers année 1, solde 145000 = 0,00 € en fin de plan)
- Bien non amortissable (211000 Terrain)
- Comptabilisation des dotations (6811/28x + 687250/145000) + anti-doublon + rapprochement 0 écart
- Cession PCG 2025 en cours d'exercice (dotation complémentaire + reprise 145000 + 462000/657000/757000 + TVA configurable)
  + qualification 2059-A IS vs IR/BIC (CGI art. 39 duodecies)
- CRUD Modifier / Supprimer, filtrage par exercice, 5 PDF officiels valides (%PDF-).
"""
from datetime import date

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import FixedAsset, JournalEntry
from app.services.assets import build_asset_multiyear_plan, derive_depreciation_account


def _create_company(client: TestClient, name: str, siren: str, siret: str, tax_system: str = "IS", millesime: int = 2025) -> tuple[int, int]:
    r = client.post(
        "/api/companies",
        json={
            "name": name,
            "siren": siren,
            "siret": siret,
            "legal_form": "SAS" if tax_system == "IS" else "EI",
            "tax_regime": "REEL_NORMAL",
            "tax_system": tax_system,
            "tva_regime": "CA3_MENSUEL",
            "initial_millesime": millesime,
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    return d["id"], d["fiscal_years"][0]["id"]


def test_asset_plans_pcg_and_cgi_39a():
    # 1. Dérivation PCG 28x à 6 chiffres
    assert derive_depreciation_account("218300") == "281830"
    assert derive_depreciation_account("205000") == "280500"
    assert derive_depreciation_account("215400") == "281540"
    assert derive_depreciation_account("211000") == ""

    # 2. Linéaire acquis en cours d'année (01/07/2025, 5 ans, 10 000 €) -> 6 années civiles
    a_lin = FixedAsset(
        company_id=1,
        name="Machine Lin",
        asset_account="215400",
        depreciation_account="281540",
        expense_account="681120",
        acquisition_date=date(2025, 7, 1),
        acquisition_value=10000.0,
        residual_value=0.0,
        useful_life_years=5,
        method="LINEAIRE",
    )
    plan_lin = build_asset_multiyear_plan(a_lin)
    assert len(plan_lin) == 6
    assert round(sum(r["dotation_economique"] for r in plan_lin), 2) == 10000.0
    assert plan_lin[0]["dotation_economique"] < plan_lin[1]["dotation_economique"]
    assert plan_lin[-1]["dotation_economique"] < plan_lin[1]["dotation_economique"]
    assert plan_lin[-1]["vnc_fin"] == 0.0

    # 3. Dérogatoire 5 ans acquis le 15/03/2025 (12 000 €) -> coeff 1.75 (35%), prorata 10 mois/12 année 1, 145 soldé à 0 €
    a_der = FixedAsset(
        company_id=1,
        name="Serveur Dérog",
        asset_account="218300",
        depreciation_account="281830",
        expense_account="681120",
        acquisition_date=date(2025, 3, 15),
        acquisition_value=12000.0,
        residual_value=0.0,
        useful_life_years=5,
        method="DEROGATOIRE",
    )
    plan_der = build_asset_multiyear_plan(a_der)
    assert len(plan_der) == 6
    assert plan_der[0]["dotation_fiscale"] == round(12000.0 * 0.35 * (10.0 / 12.0), 2)
    assert round(sum(r["dotation_economique"] for r in plan_der), 2) == 12000.0
    assert round(sum(r["dotation_fiscale"] for r in plan_der), 2) == 12000.0
    assert round(sum(r["dotation_derogatoire"] for r in plan_der), 2) == round(sum(r["reprise_derogatoire"] for r in plan_der), 2)
    assert plan_der[-1]["cumul_derogatoire"] == 0.0
    assert plan_der[0]["dotation_derogatoire"] > 0

    # 4. Non amortissable (Terrain 211000)
    a_ter = FixedAsset(
        company_id=1,
        name="Terrain Paris",
        asset_account="211000",
        depreciation_account="",
        expense_account="681120",
        acquisition_date=date(2025, 1, 1),
        acquisition_value=50000.0,
        useful_life_years=10,
        method="LINEAIRE",
    )
    assert build_asset_multiyear_plan(a_ter) == []


def test_assets_book_depreciations_disposal_crud_and_5_pdfs():
    with TestClient(app) as client:
        cid, fyid = _create_company(client, "SAS Immo Conformité", "712345636", "71234563600013", tax_system="IS", millesime=2025)

        # Comptabiliser les acquisitions 218300 (12 000 €) et 211000 (50 000 €) pour rapprocher la classe 2
        e_acq = client.post(
            f"/api/companies/{cid}/entries",
            json={
                "fiscal_year_id": fyid,
                "journal_code": "OD",
                "ecriture_date": "2025-01-01",
                "piece_ref": "ACQ-INIT",
                "label": "Acquisitions initiales",
                "validate_immediately": True,
                "lines": [
                    {"account_num": "218300", "line_label": "Serveur", "debit": 12000.0, "credit": 0.0},
                    {"account_num": "211000", "line_label": "Terrain", "debit": 50000.0, "credit": 0.0},
                    {"account_num": "101000", "line_label": "Capital", "debit": 0.0, "credit": 62000.0},
                ],
            },
        )
        assert e_acq.status_code == 200

        # Créer 1 bien dérogatoire, 1 terrain, 1 bien futur (2026 exclu de 2025)
        r_der = client.post(
            f"/api/companies/{cid}/continuous/assets",
            json={
                "name": "Cluster GPU",
                "asset_account": "218300",
                "acquisition_date": "2025-01-01",
                "acquisition_value": 12000.0,
                "useful_life_years": 5,
                "method": "DEROGATOIRE",
            },
        )
        assert r_der.status_code == 200
        assert r_der.json()["depreciation_account"] == "281830"
        der_id = r_der.json()["id"]

        r_ter = client.post(
            f"/api/companies/{cid}/continuous/assets",
            json={
                "name": "Terrain Lyon",
                "asset_account": "211000",
                "acquisition_date": "2025-01-01",
                "acquisition_value": 50000.0,
                "useful_life_years": 10,
                "method": "LINEAIRE",
            },
        )
        assert r_ter.status_code == 200
        assert r_ter.json()["method"] == "NON_AMORTISSABLE"
        assert r_ter.json()["depreciation_account"] == ""

        r_fut = client.post(
            f"/api/companies/{cid}/continuous/assets",
            json={
                "name": "Mac Futur 2026",
                "asset_account": "218300",
                "acquisition_date": "2026-02-01",
                "acquisition_value": 3000.0,
                "useful_life_years": 3,
                "method": "LINEAIRE",
            },
        )
        assert r_fut.status_code == 200
        fut_id = r_fut.json()["id"]

        # Filtrage par exercice : le bien 2026 ne doit pas apparaître en 2025
        ov_before = client.get(f"/api/companies/{cid}/assets/full?fiscal_year_id={fyid}").json()
        names_2025 = [a["name"] for a in ov_before["inventory"]]
        assert "Cluster GPU" in names_2025 and "Terrain Lyon" in names_2025
        assert "Mac Futur 2026" not in names_2025
        assert ov_before["summary"]["depreciation_already_booked"] is False

        # Modifier & supprimer le bien futur
        upd = client.put(f"/api/companies/{cid}/assets/{fut_id}", json={"name": "Mac Studio 2026", "location": "Lyon"})
        assert upd.status_code == 200 and upd.json()["name"] == "Mac Studio 2026"
        delf = client.delete(f"/api/companies/{cid}/assets/{fut_id}?fiscal_year_id={fyid}")
        assert delf.status_code == 200

        # Comptabiliser les dotations 2025 -> 681120/281830 = 2 400 € + 687250/145000 = 1 800 €
        bk = client.post(f"/api/companies/{cid}/assets/book-depreciations?fiscal_year_id={fyid}")
        assert bk.status_code == 200, bk.text
        assert bk.json()["total_depreciation"] == 2400.0
        assert bk.json()["total_derogatoire"] == 1800.0

        # Anti-doublon : 2e appel idempotent -> created: False (rien de recréé)
        bk2 = client.post(f"/api/companies/{cid}/assets/book-depreciations?fiscal_year_id={fyid}")
        assert bk2.status_code == 200 and bk2.json()["created"] is False

        # Rapprochement Immo <-> Compta : 0 écart sur 218300, 211000, 281830, 681120 et 145000 !
        ov_after = client.get(f"/api/companies/{cid}/assets/full?fiscal_year_id={fyid}").json()
        assert ov_after["summary"]["depreciation_already_booked"] is True
        assert ov_after["summary"]["reconciliation_gaps"] == 0
        rec_145 = next(r for r in ov_after["reconciliation"] if r["account_num"] == "145000")
        assert rec_145["status"] == "OK" and rec_145["montant_comptabilite"] == 1800.0

        # Vérifier les 5 PDF officiels
        for rt in ("dotations", "rapprochement", "inventaire", "plan", "cessions"):
            pr = client.get(f"/api/companies/{cid}/assets/pdf/{rt}?fiscal_year_id={fyid}")
            assert pr.status_code == 200, f"{rt} failed"
            assert pr.content.startswith(b"%PDF-")

        # Type PDF invalide -> 400
        assert client.get(f"/api/companies/{cid}/assets/pdf/inconnu?fiscal_year_id={fyid}").status_code == 400

        # Cession du bien dérogatoire au 31/12/2025 -> reprise 145000->787250 + 462000/657000/757000/445710
        disp = client.post(
            f"/api/companies/{cid}/assets/{der_id}/dispose",
            json={"fiscal_year_id": fyid, "disposal_date": "2025-12-31", "disposal_price": 11000.0, "disposal_type": "CESSION", "tva_rate": 20.0},
        )
        assert disp.status_code == 200, disp.text
        dd = disp.json()
        assert dd["reprise_derogatoire"] == 1800.0
        assert dd["vnc"] == 9600.0
        assert dd["plus_moins_value"] == 1400.0
        assert dd["qualification_2059a"] == "COURT_TERME"  # IS

        db = SessionLocal()
        try:
            ent = db.query(JournalEntry).filter(JournalEntry.company_id == cid, JournalEntry.ecriture_num == dd["ecriture_num"]).first()
            accs = {ln.account_num for ln in ent.lines}
            assert {"281830", "657000", "218300", "145000", "787250", "462000", "757000", "445710"}.issubset(accs)
            assert round(sum(ln.debit for ln in ent.lines), 2) == round(sum(ln.credit for ln in ent.lines), 2)
        finally:
            db.close()


def test_asset_disposal_ir_bic_ct_lt_and_zero_tva():
    with TestClient(app) as client:
        cid, fyid = _create_company(client, "EI Artisans IR", "712345644", "71234564400017", tax_system="IR", millesime=2025)
        r = client.post(
            f"/api/companies/{cid}/continuous/assets",
            json={
                "name": "Véhicule Tourisme",
                "asset_account": "218200",
                "acquisition_date": "2022-01-01",
                "acquisition_value": 10000.0,
                "useful_life_years": 5,
                "method": "LINEAIRE",
            },
        )
        aid = r.json()["id"]

        # Cédé 3 ans plus tard (2025-06-30) pour 12 000 € avec TVA 0 % (véhicule tourisme non récupérable)
        # Cumul = 2000*3 + 2000*(181/365) ≈ 6991.78 €, VNC ≈ 3008.22 €, PV ≈ 8991.78 €
        # IR/BIC >= 2 ans : CT = min(PV, cumul) = 6991.78 €, LT = PV - CT = 2000.00 €
        disp = client.post(
            f"/api/companies/{cid}/assets/{aid}/dispose",
            json={"fiscal_year_id": fyid, "disposal_date": "2025-06-30", "disposal_price": 12000.0, "disposal_type": "CESSION", "tva_rate": 0.0},
        )
        assert disp.status_code == 200, disp.text
        dd = disp.json()
        assert dd["qualification_2059a"] == "MIXTE_CT_LT"
        assert dd["pv_court_terme"] == dd["cumul_amortissements"]
        assert dd["pv_long_terme"] == 2000.0
        assert dd["dotation_complementaire"] > 0

        db = SessionLocal()
        try:
            ent = db.query(JournalEntry).filter(JournalEntry.company_id == cid, JournalEntry.ecriture_num == dd["ecriture_num"]).first()
            accs = {ln.account_num for ln in ent.lines}
            assert "445710" not in accs  # TVA 0%
            assert "462000" in accs
            assert round(sum(ln.debit for ln in ent.lines), 2) == round(sum(ln.credit for ln in ent.lines), 2)
        finally:
            db.close()
