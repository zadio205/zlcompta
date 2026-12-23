import json
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.millesimes import get_millesime, load_modular_schemas
from app.routers.edi_gateway import compute_edi_webhook_signature
from app.services.edi import (
    EdiDeclarant,
    MockEdiAdapter,
    PartnerApiAdapter,
    PartnerApiConfigError,
    get_edi_provider,
)
from app.services.liasse import LiasseBuilderService


def test_millesime_2026_modular_schemas_and_forms_registry():
    m2026 = get_millesime(2026)
    for pack, form in (("2033", "2033-A-SD"), ("2050_2059", "2050-SD"), ("2065", "2065-SD"), ("2035", "2035-SD"), ("2072", "2072-S-SD")):
        assert form in load_modular_schemas(2026, pack_names=[pack])

    reg_by_code = {f["code"]: f for f in m2026["forms_registry"]}
    for code in ["2035-SD", "2035-A-SD", "2035-B-SD", "2035-E-SD", "2072-S-SD", "2072-S-A1-SD", "2072-S-A2-SD", "2072-C-SD"]:
        assert code in reg_by_code
        assert reg_by_code[code]["edifact_code"].strip() != ""

    # Numéros relevés sur les formulaires officiels de l'édition 2026 (impots.gouv.fr)
    revs = m2026["cerfa_revisions"]
    assert {k: revs[k] for k in ("11176", "15945", "15949", "11084")} == {
        "11176": "11176*28", "15945": "15945*08", "15949": "15949*08", "11084": "11084*28",
    }
    # 2035-A et 2035-B portent le numéro 15945 : ces trois numéros n'existent pas dans la liasse
    assert not {"11177", "11178", "10338"} & set(revs)


def test_liasse_builder_all_four_regimes_2026():
    builder = LiasseBuilderService()

    # 1. REEL_SIMPLIFIE + IS (2033 + 2065)
    bal_bic = [
        {"account_num": "101000", "debit": 0.0, "credit": 10000.0},
        {"account_num": "218300", "debit": 12000.0, "credit": 0.0},
        {"account_num": "281830", "debit": 0.0, "credit": 3000.0},
        {"account_num": "512000", "debit": 61000.0, "credit": 0.0},
        {"account_num": "401000", "debit": 0.0, "credit": 5000.0},
        {"account_num": "706000", "debit": 0.0, "credit": 100000.0},
        {"account_num": "613200", "debit": 15000.0, "credit": 0.0},
        {"account_num": "641000", "debit": 27000.0, "credit": 0.0},
        {"account_num": "681100", "debit": 3000.0, "credit": 0.0},
    ]
    # Vérification équilibre : D = 12k + 61k + 15k + 27k + 3k = 118k ; C = 10k + 3k + 5k + 100k = 118k -> Résultat = +55 000 €
    dec_is = EdiDeclarant(siren="552100554", siret="55210055400012", name="SAS Demo RS", rof="IS1")
    pivot_rs, rep_rs = builder.build_with_report(
        balance=bal_bic,
        millesime=2026,
        regime="REEL_SIMPLIFIE",
        tax_system="IS",
        declarant=dec_is,
        strict=True,
    )
    assert rep_rs["is_valid"] is True
    assert pivot_rs.form_type == "2033"
    assert {"2033-A-SD", "2033-B-SD", "2065-SD", "2065-bis-SD"}.issubset(set(pivot_rs.forms.keys()))
    actif = pivot_rs.forms["2033-A-SD"]
    assert (actif["110"], actif["112"]) == (73000.0, 3000.0)  # brut, amortissements
    assert actif["110"] - actif["112"] == actif["180"] == 70000.0
    assert pivot_rs.forms["2033-B-SD"]["310"] == 55000.0
    assert pivot_rs.forms["2065-SD"]["302"] == 42500.0
    assert pivot_rs.forms["2065-SD"]["300"] == 12500.0
    assert pivot_rs.forms["2065-SD"]["315"] == 9500.0  # 42500*15% (6375) + 12500*25% (3125)

    # 2. REEL_NORMAL + IS (2050..2053 + 2058-A + 2065)
    pivot_rn, rep_rn = builder.build_with_report(
        balance=bal_bic,
        millesime=2026,
        regime="REEL_NORMAL",
        tax_system="IS",
        declarant=dec_is,
        strict=True,
    )
    assert rep_rn["is_valid"] is True
    assert pivot_rn.form_type == "2050"
    assert {"2050-SD", "2051-SD", "2052-SD", "2053-SD", "2058-A-SD", "2065-SD"}.issubset(set(pivot_rn.forms.keys()))
    actif = pivot_rn.forms["2050-SD"]
    assert (actif["CO"], actif["1A"]) == (73000.0, 3000.0)
    assert actif["CO"] - actif["1A"] == pivot_rn.forms["2051-SD"]["EE"] == 70000.0
    assert pivot_rn.forms["2051-SD"]["DI"] == pivot_rn.forms["2053-SD"]["HN"] == 55000.0
    assert pivot_rn.forms["2058-A-SD"]["XN"] == 55000.0

    # 3. BNC + IR (2035-SD, 2035-A-SD, 2035-B-SD, 2035-E-SD)
    bal_bnc = [
        {"account_num": "706000", "debit": 0.0, "credit": 120000.0},  # Honoraires
        {"account_num": "709000", "debit": 5000.0, "credit": 0.0},    # Rétrocessions
        {"account_num": "613200", "debit": 14000.0, "credit": 0.0},   # Loyers cabinet
        {"account_num": "622600", "debit": 6000.0, "credit": 0.0},    # Services extérieurs
        {"account_num": "646000", "debit": 22000.0, "credit": 0.0},   # Cotisations TNS/Madelin
        {"account_num": "681100", "debit": 4000.0, "credit": 0.0},    # Amortissements
        {"account_num": "218300", "debit": 20000.0, "credit": 0.0},
        {"account_num": "281830", "debit": 0.0, "credit": 8000.0},
        {"account_num": "512000", "debit": 57000.0, "credit": 0.0},
    ]
    dec_bnc = EdiDeclarant(siren="812345676", name="Dr Alice Martin (BNC)", rof="BNC1")
    pivot_bnc, rep_bnc = builder.build_with_report(
        balance=bal_bnc,
        millesime=2026,
        regime="BNC",
        tax_system="IR",
        declarant=dec_bnc,
        strict=True,
    )
    assert rep_bnc["is_valid"] is True
    assert pivot_bnc.form_type == "2035"
    assert set(pivot_bnc.forms.keys()) == {"2035-SD", "2035-A-SD", "2035-B-SD", "2035-E-SD"}
    assert pivot_bnc.forms["2035-A-SD"]["AD"] == 115000.0  # 120k - 5k
    assert pivot_bnc.forms["2035-A-SD"]["BR"] == 42000.0   # 14k + 6k + 22k
    assert pivot_bnc.forms["2035-B-SD"]["CA"] == 73000.0   # 115k - 42k
    assert pivot_bnc.forms["2035-B-SD"]["CP"] == 69000.0   # 73k - 4k amort
    assert pivot_bnc.forms["2035-SD"]["RES_BNC"] == 69000.0
    assert pivot_bnc.forms["2035-E-SD"]["EX"] == 95000.0   # 115k - (14k + 6k)

    # 4. SCI + IR (2072-S-SD + 2072-S-A1/A2, puis 2072-C-SD)
    bal_sci = [
        {"account_num": "752000", "debit": 0.0, "credit": 36000.0},  # Loyers nus
        {"account_num": "615200", "debit": 4500.0, "credit": 0.0},   # Travaux entretien
        {"account_num": "616000", "debit": 900.0, "credit": 0.0},    # Assurance PNO
        {"account_num": "635120", "debit": 2600.0, "credit": 0.0},   # Taxe foncière
        {"account_num": "661100", "debit": 5000.0, "credit": 0.0},   # Intérêts emprunt
        {"account_num": "681100", "debit": 8000.0, "credit": 0.0},   # Amortissements (pour 2072-C)
        {"account_num": "512000", "debit": 15000.0, "credit": 0.0},
    ]
    dec_sci = EdiDeclarant(siren="901234567", name="SCI Les Tilleuls", rof="RF1")
    pivot_sci_s, rep_sci_s = builder.build_with_report(
        balance=bal_sci,
        millesime=2026,
        regime="SCI",
        tax_system="IR",
        declarant=dec_sci,
        adjustments={"forfait_gestion_sci": 20.0},
        company_ctx={"owner_pct": 50.0, "owner_summary": "Mme Claire Moreau (50%)"},
        sci_complete=False,
        strict=True,
    )
    assert rep_sci_s["is_valid"] is True
    assert pivot_sci_s.form_type == "2072"
    assert set(pivot_sci_s.forms.keys()) == {"2072-S-SD", "2072-S-A1-SD", "2072-S-A2-SD"}
    assert pivot_sci_s.forms["2072-S-A1-SD"]["AR5"] == 36000.0
    assert pivot_sci_s.forms["2072-S-A1-SD"]["AR16"] == 8020.0  # 4500 + 900 + 2600 + 20
    assert pivot_sci_s.forms["2072-S-A1-SD"]["AR23"] == 22980.0  # 36000 - 8020 - 5000
    assert pivot_sci_s.forms["2072-S-SD"]["R5"] == 22980.0
    assert pivot_sci_s.forms["2072-S-A2-SD"]["A2_NET"] == 11490.0  # 50%

    pivot_sci_c, rep_sci_c = builder.build_with_report(
        balance=bal_sci,
        millesime=2026,
        regime="SCI",
        tax_system="IR",
        declarant=dec_sci,
        adjustments={"forfait_gestion_sci": 20.0},
        sci_complete=True,
        strict=True,
    )
    assert rep_sci_c["is_valid"] is True
    assert "2072-C-SD" in pivot_sci_c.forms
    assert pivot_sci_c.forms["2072-C-SD"]["C5"] == 22980.0


def test_edi_provider_factory_and_partner_adapter_httpx_mock():
    assert isinstance(get_edi_provider("mock"), MockEdiAdapter)
    assert isinstance(get_edi_provider("partner"), PartnerApiAdapter)

    # PartnerApiAdapter sans config lève PartnerApiConfigError
    unconfigured = PartnerApiAdapter(base_url="", api_key="")
    builder = LiasseBuilderService()
    pivot = builder.build(
        balance=[
            {"account_num": "512000", "debit": 1000.0, "credit": 0.0},
            {"account_num": "101000", "debit": 0.0, "credit": 1000.0},
        ],
        millesime=2026,
        regime="REEL_SIMPLIFIE",
        tax_system="IS",
        declarant=EdiDeclarant(siren="552100554", name="Test Partner", rof="IS1"),
    )
    with pytest.raises(PartnerApiConfigError):
        unconfigured.validate(pivot)

    # PartnerApiAdapter avec httpx.MockTransport (simule Teledec REST sans réseau)
    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer secret-teledec-key"
        if request.url.path.endswith("/declarations/validate"):
            return httpx.Response(200, json={"errors": []})
        if request.url.path.endswith("/declarations"):
            return httpx.Response(201, json={"tracking_id": "TLDC-2026-999", "status": "SUBMITTED"})
        if request.url.path.endswith("/declarations/TLDC-2026-999/status"):
            return httpx.Response(
                200,
                json={"status": "ACCEPTED", "dgfip_ack_ref": "DGFIP-2026-OK", "receipt_available": True},
            )
        if request.url.path.endswith("/declarations/TLDC-2026-999/receipt"):
            return httpx.Response(200, content=b"%PDF-1.4\n%MockTeledecReceipt", headers={"Content-Type": "application/pdf"})
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(_handler))
    partner = PartnerApiAdapter(
        base_url="https://api.teledec.local/v1",
        api_key="secret-teledec-key",
        partner_name="teledec",
        http_client=mock_client,
    )
    assert partner.validate(pivot) == []
    sub = partner.submit(pivot)
    assert sub.provider == "teledec" and sub.external_tracking_id == "TLDC-2026-999" and sub.status == "SUBMITTED"
    st = partner.get_status("TLDC-2026-999")
    assert st.status == "ACCEPTED" and st.dgfip_ack_ref == "DGFIP-2026-OK"
    assert partner.download_receipt("TLDC-2026-999").startswith(b"%PDF")


def test_edi_gateway_endpoints_lifecycle_and_signed_webhook(monkeypatch):
    monkeypatch.setenv("EDI_WEBHOOK_SECRET", "secret-de-test")
    MockEdiAdapter.reset()
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c_rn = companies[0]
        fy_rn = next(fy for fy in c_rn["fiscal_years"] if fy["millesime"] == 2025)

        # 1. POST /api/edi/validate (dossier RN depuis DB)
        r_val = client.post("/api/edi/validate", json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"]})
        assert r_val.status_code == 200
        vdata = r_val.json()
        assert vdata["valid"] is True and vdata["provider"] == "mock" and vdata["form_type"] == "2050"

        # Validation bloquante sur pivot avec SIREN invalide
        bad_pivot = vdata["pivot"]
        bad_pivot["declarant"]["siren"] = "123"
        r_bad_val = client.post("/api/edi/validate", json={"pivot": bad_pivot})
        assert r_bad_val.status_code == 200 and r_bad_val.json()["valid"] is False
        assert any(i["code"] == "MOCK-SIREN-INVALID" for i in r_bad_val.json()["provider_issues"])

        # 2. POST /api/edi/submit (ACCEPTED flow) -> status initial SUBMITTED + snapshot pivot_json figé
        r_sub = client.post(
            "/api/edi/submit",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "simulate_outcome": "ACCEPTED"},
        )
        assert r_sub.status_code == 200
        tx = r_sub.json()
        assert tx["status"] == "SUBMITTED"
        assert tx["external_tracking_id"].startswith("MOCK-TDFC-2025-")
        assert tx["pivot_json"] is not None and "2050-SD" in tx["pivot_json"]["forms"]

        # 3. GET /api/edi/transmissions/{id}/status -> bascule vers ACCEPTED
        r_st = client.get(f"/api/edi/transmissions/{tx['id']}/status")
        assert r_st.status_code == 200
        st_data = r_st.json()
        assert st_data["status"] == "ACCEPTED" and st_data["receipt_available"] is True

        # 4. GET /api/edi/transmissions/{id}/receipt -> PDF généré par MockEdiAdapter
        r_pdf = client.get(f"/api/edi/transmissions/{tx['id']}/receipt")
        assert r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF")

        # 5. POST /api/edi/submit (REJECTED flow) -> status REJECTED avec motifs
        r_sub_rej = client.post(
            "/api/edi/submit",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "simulate_outcome": "REJECTED"},
        )
        assert r_sub_rej.status_code == 200 and r_sub_rej.json()["status"] == "SUBMITTED"
        tx_rej_id = r_sub_rej.json()["id"]
        r_st_rej = client.get(f"/api/edi/transmissions/{tx_rej_id}/status")
        assert r_st_rej.status_code == 200
        assert r_st_rej.json()["status"] == "REJECTED"
        assert len(r_st_rej.json()["rejection_reasons"]) >= 1

        # 6. POST /api/edi/webhook : sécurité HMAC-SHA256 + mise à jour asynchrone en base
        wh_payload = {
            "external_tracking_id": r_sub_rej.json()["external_tracking_id"],
            "status": "ACCEPTED",
            "dgfip_ack_ref": "DGFIP-WEBHOOK-2025-OK",
            "rejection_reasons": [],
        }
        raw_body = json.dumps(wh_payload).encode("utf-8")

        # Sans header -> 401
        assert client.post("/api/edi/webhook", content=raw_body).status_code == 401
        # Mauvaise signature -> 401
        assert (
            client.post(
                "/api/edi/webhook",
                content=raw_body,
                headers={"X-EDI-Signature": "sha256=deadbeef"},
            ).status_code
            == 401
        )
        # Signature HMAC-SHA256 valide -> 200 et statut mis à jour en base
        good_sig = compute_edi_webhook_signature(raw_body, "secret-de-test")
        r_wh = client.post(
            "/api/edi/webhook",
            content=raw_body,
            headers={"X-EDI-Signature": good_sig, "Content-Type": "application/json"},
        )
        assert r_wh.status_code == 200
        assert r_wh.json()["acknowledged"] is True
        assert r_wh.json()["transmission"]["status"] == "ACCEPTED"
        assert r_wh.json()["transmission"]["dgfip_ack_ref"] == "DGFIP-WEBHOOK-2025-OK"

        # 7. POST /api/edi/preview + surcharge manuelle déséquilibrée -> blocage 422 + GET /api/edi/transmissions
        r_prev = client.post(
            "/api/edi/preview",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "millesime": 2026},
        )
        assert r_prev.status_code == 200
        assert r_prev.json()["millesime"] == 2026 and len(r_prev.json()["forms_ui"]) >= 5

        # Surcharge manuelle de AB sur 2050-SD -> déséquilibre Actif (CO) != Passif (EE)
        r_ov_val = client.post(
            "/api/edi/validate",
            json={
                "company_id": c_rn["id"],
                "fiscal_year_id": fy_rn["id"],
                "millesime": 2026,
                "zone_overrides": {"2050-SD": {"AB": 999999.0}},
            },
        )
        assert r_ov_val.status_code == 200
        assert r_ov_val.json()["valid"] is False
        assert any(e["code"] == "2050-EQ-BILAN" for e in r_ov_val.json()["blocking_errors"])

        r_ov_sub = client.post(
            "/api/edi/submit",
            json={
                "company_id": c_rn["id"],
                "fiscal_year_id": fy_rn["id"],
                "millesime": 2026,
                "zone_overrides": {"2050-SD": {"AB": 999999.0}},
            },
        )
        assert r_ov_sub.status_code == 422

        r_hist = client.get(f"/api/edi/transmissions?company_id={c_rn['id']}")
        assert r_hist.status_code == 200 and len(r_hist.json()) >= 2


def test_fiche_client_cabinet_and_crm_third_party_360():
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c1 = companies[0]
        fy1 = next(fy for fy in c1["fiscal_years"] if fy["millesime"] == 2025)

        # 1. Fiche Client Cabinet : GET + PUT (dirigeant, associés, mission, KYC) + blocage > 100%
        prof = client.get(f"/api/companies/{c1['id']}").json()
        assert prof["siren"] == c1["siren"] and "associates" in prof and "stats" in prof

        r_bad_assoc = client.put(
            f"/api/companies/{c1['id']}",
            json={
                "associates": [
                    {"name": "A", "role": "Président", "shares_pct": 70.0, "shares_count": 700, "capital_amount": 35000.0},
                    {"name": "B", "role": "Associé", "shares_pct": 50.0, "shares_count": 500, "capital_amount": 25000.0},
                ]
            },
        )
        assert r_bad_assoc.status_code == 400

        r_upd = client.put(
            f"/api/companies/{c1['id']}",
            json={
                "director_name": "Jean-Luc Moreau",
                "director_email": "jl.moreau@pistache.fr",
                "mission_fee_annual": 4800.0,
                "kyc_status": "VALIDE",
                "internal_notes": "Dossier prioritaire suivi mensuel",
                "associates": [
                    {"name": "Jean-Luc Moreau", "role": "Président", "shares_pct": 60.0, "shares_count": 600, "capital_amount": 30000.0},
                    {"name": "Holding Pistache", "role": "Associé", "shares_pct": 40.0, "shares_count": 400, "capital_amount": 20000.0},
                ],
            },
        )
        assert r_upd.status_code == 200
        upd_data = r_upd.json()
        assert upd_data["director_name"] == "Jean-Luc Moreau"
        assert upd_data["mission_fee_annual"] == 4800.0
        assert len(upd_data["associates"]) == 2

        # 2. Fiche Tiers Client 360° CRM : Création -> GET 360° -> PUT -> DELETE
        r_new = client.post(
            f"/api/companies/{c1['id']}/v3/crm/third-parties",
            json={
                "party_type": "CLIENT",
                "code_aux": "C-ACME",
                "name": "ACME Solutions SAS",
                "siren": "443061841",
                "contact_name": "Sophie Bernard",
                "email": "compta@acme.fr",
                "phone": "0142001122",
                "payment_terms_days": 45,
                "payment_method": "VIREMENT",
                "credit_limit": 25000.0,
            },
        )
        assert r_new.status_code == 200
        pid = r_new.json()["id"]

        r_det = client.get(f"/api/companies/{c1['id']}/v3/crm/third-parties/{pid}?fiscal_year_id={fy1['id']}")
        assert r_det.status_code == 200
        det = r_det.json()
        assert det["party"]["contact_name"] == "Sophie Bernard"
        assert det["party"]["credit_limit"] == 25000.0
        assert "kpis" in det and "documents" in det and "accounting_movements" in det

        r_put = client.put(
            f"/api/companies/{c1['id']}/v3/crm/third-parties/{pid}",
            json={"payment_terms_days": 60, "notes": "Client grand compte", "status": "ACTIF"},
        )
        assert r_put.status_code == 200 and r_put.json()["payment_terms_days"] == 60

        r_del = client.delete(f"/api/companies/{c1['id']}/v3/crm/third-parties/{pid}")
        assert r_del.status_code == 200 and r_del.json()["deleted"] is True


def test_liasse_zone_drilldown_and_persisted_overrides():
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c_rn = next(c for c in companies if c["tax_regime"] == "REEL_NORMAL")
        fy_rn = next(fy for fy in c_rn["fiscal_years"] if fy["millesime"] == 2025)

        # 1. Drill-down PCG sur case NUMERIC (2050-SD : CF Disponibilités = 512000)
        r_bd = client.get(
            f"/api/edi/zone-breakdown?company_id={c_rn['id']}&fiscal_year_id={fy_rn['id']}&form_code=2050-SD&zone_code=CF&millesime=2025"
        )
        assert r_bd.status_code == 200
        bd = r_bd.json()
        assert bd["form_code"] == "2050-SD" and bd["zone_code"] == "CF"
        assert bd["type"] == "NUMERIC"
        assert any(a["account_num"].startswith("512") for a in bd["pcg_breakdown"]["accounts"])
        assert len(bd["recent_movements"]) >= 1
        orig_cf = bd["base_value"]

        # 2. Drill-down sur case COMPUTED (2050-SD : CO Total Actif) -> source_zones renseignées
        r_comp = client.get(
            f"/api/edi/zone-breakdown?company_id={c_rn['id']}&fiscal_year_id={fy_rn['id']}&form_code=2050-SD&zone_code=CO&millesime=2025"
        )
        assert r_comp.status_code == 200
        comp = r_comp.json()
        assert comp["type"] == "COMPUTED" and len(comp["source_zones"]) >= 2

        # 3. Enregistrer une surcharge manuelle persistée avec motif + scellement PAF
        new_cf = round(orig_cf + 1000.0, 2)
        r_put = client.put(
            "/api/edi/overrides",
            json={
                "company_id": c_rn["id"],
                "fiscal_year_id": fy_rn["id"],
                "millesime": 2025,
                "form_code": "2050-SD",
                "zone_code": "CF",
                "override_value": new_cf,
                "reason": "Retraitement trésorerie validé par l'EC",
            },
            headers={"X-ZL-Actor": "Claire Moreau (EC)"},
        )
        assert r_put.status_code == 200
        put_data = r_put.json()
        assert put_data["overrides_count"] >= 1
        assert put_data["override"]["reason"] == "Retraitement trésorerie validé par l'EC"

        # Vérifier la répercussion automatique sur /api/edi/preview ET sur le catalogue Plaquette CERFA
        r_prev = client.post(
            "/api/edi/preview",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "millesime": 2025},
        )
        assert r_prev.status_code == 200
        f2050 = next(f for f in r_prev.json()["forms_ui"] if f["form_code"] == "2050-SD")
        cf_field = next(fl for fl in f2050["fields"] if fl["zone_code"] == "CF")
        assert cf_field["is_overridden"] is True
        assert cf_field["effective_value"] == new_cf
        assert cf_field["override_reason"] == "Retraitement trésorerie validé par l'EC"

        cat = client.get(f"/api/companies/{c_rn['id']}/plaquette/catalog?fiscal_year_id={fy_rn['id']}").json()
        cat_2050 = next(f for f in cat["forms"] if f["code"] == "2050-SD")
        assert cat_2050["overrides_count"] >= 1
        assert cat_2050["drilldown_supported"] is True

        # Vérifier le bloc PAF SURCHARGE_LIASSE
        paf = client.get(f"/api/companies/{c_rn['id']}/paf-chain").json()
        assert paf["is_intact"] is True
        assert any(b["event_type"] == "SURCHARGE_LIASSE" for b in paf["blocks"])

        # 4. Supprimer la surcharge -> retour à la valeur comptable exacte
        r_del = client.delete(
            f"/api/edi/overrides?company_id={c_rn['id']}&fiscal_year_id={fy_rn['id']}&millesime=2025&form_code=2050-SD&zone_code=CF"
        )
        assert r_del.status_code == 200 and r_del.json()["deleted"] is True
        f2050_after = next(f for f in r_del.json()["forms_ui"] if f["form_code"] == "2050-SD")
        cf_after = next(fl for fl in f2050_after["fields"] if fl["zone_code"] == "CF")
        assert cf_after["is_overridden"] is False
        assert cf_after["effective_value"] == orig_cf


def test_cadrage_tva_multitaux_and_od_generation():
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c1 = companies[0]
        fy2025 = next(fy for fy in c1["fiscal_years"] if fy["millesime"] == 2025)

        # 1. Cadrage TVA détaillé multi-taux
        r_cad = client.get(f"/api/companies/{c1['id']}/v3/revision/tva/cadrage?fiscal_year_id={fy2025['id']}")
        assert r_cad.status_code == 200
        cad = r_cad.json()
        rates = [b["rate"] for b in cad["by_rate"]]
        assert {20.0, 10.0, 5.5, 2.1, 0.0}.issubset(set(rates))
        assert len(cad["collected_accounts"]) >= 1
        assert len(cad["deductible_accounts"]) >= 1
        assert cad["can_generate_ca3"] is True

        # 2. Créer une écriture de vente avec un écart volontaire de TVA (TVA collectée manquante de 100 €)
        r_entry = client.post(
            f"/api/companies/{c1['id']}/entries",
            json={
                "fiscal_year_id": fy2025["id"],
                "journal_code": "VE",
                "ecriture_date": "2025-11-20",
                "piece_ref": "VE-ECART-TVA",
                "piece_date": "2025-11-20",
                "label": "Prestation test écart TVA 10%",
                "validate_immediately": False,
                "lines": [
                    {"account_num": "411000", "line_label": "Client test TVA", "debit": 1100.0, "credit": 0.0},
                    {"account_num": "706000", "line_label": "Prestation taux 10%", "debit": 0.0, "credit": 1000.0, "tva_rate": 10.0},
                    {"account_num": "445710", "line_label": "TVA collectée sous-évaluée", "debit": 0.0, "credit": 60.0},
                    {"account_num": "445800", "line_label": "TVA en attente", "debit": 0.0, "credit": 40.0},
                ],
            },
        )
        assert r_entry.status_code == 200

        cad2 = client.get(f"/api/companies/{c1['id']}/v3/revision/tva/cadrage?fiscal_year_id={fy2025['id']}").json()
        row_10 = next(b for b in cad2["by_rate"] if b["rate"] == 10.0)
        assert row_10["base_ht"] >= 1000.0 and row_10["tva_theorique"] >= 100.0
        assert cad2["can_generate_regularisation"] is True

        # 3. Générer OD de régularisation en 1 clic -> résorbe l'écart collectée
        r_reg = client.post(
            f"/api/companies/{c1['id']}/v3/revision/tva/generate-od",
            json={
                "fiscal_year_id": fy2025["id"],
                "mode": "REGULARISATION",
                "period_label": "Régul 2025",
            },
        )
        assert r_reg.status_code == 200
        assert r_reg.json()["ecriture_num"].startswith("OD-")
        assert abs(r_reg.json()["cadrage_tva"]["ecart_collectee"]) < 0.05

        # 4. Générer OD de déclaration CA3 en 1 clic -> solde 4457* et 4456* vers 445510 / 445670 sans créer de faux écart
        r_ca3 = client.post(
            f"/api/companies/{c1['id']}/v3/revision/tva/generate-od",
            json={
                "fiscal_year_id": fy2025["id"],
                "mode": "CA3",
                "period_label": "CA3 Annuelle 2025",
            },
        )
        assert r_ca3.status_code == 200
        ca3_data = r_ca3.json()
        assert ca3_data["ecriture_num"].startswith("OD-")
        assert abs(ca3_data["cadrage_tva"]["tva_collectee_solde_restant"]) < 0.05
        assert abs(ca3_data["cadrage_tva"]["tva_deductible_solde_restant"]) < 0.05
        assert abs(ca3_data["cadrage_tva"]["ecart_collectee"]) < 0.05
        assert ca3_data["cadrage_tva"]["ca3_entries_count"] >= 1


def test_ocr_supplier_memory_and_batch_booking():
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c1 = companies[0]
        fy2025 = next(fy for fy in c1["fiscal_years"] if fy["millesime"] == 2025)

        # 1. Dépôt par lot de 2 factures fournisseurs
        f1 = b"ACME Maintenance SAS\nFACTURE FA-2025-801\nSIREN 775664410\nDate: 15/10/2025\nTotal HT 500,00 EUR\nTotal TTC 600,00 EUR"
        f2 = b"Beta Conseil SARL\nFACTURE FA-2025-802\nSIREN 552100554\nDate: 18/10/2025\nTotal HT 1000,00 EUR\nTotal TTC 1200,00 EUR"
        r_up = client.post(
            f"/api/companies/{c1['id']}/v3/ged/upload-batch?fiscal_year_id={fy2025['id']}&folder=ANNUEL&category=FACTURE",
            files=[
                ("files", ("facture_acme_801.txt", f1, "text/plain")),
                ("files", ("facture_beta_802.txt", f2, "text/plain")),
            ],
        )
        assert r_up.status_code == 200
        docs = r_up.json()["documents"]
        assert len(docs) == 2
        d1, d2 = docs[0], docs[1]
        assert d1["status"] == "A_VALIDER" and d2["status"] == "A_VALIDER"

        # 2. Comptabiliser la sélection en un clic avec personnalisation compte 615500 + journal OD + mémorisation SIREN
        r_batch = client.post(
            f"/api/companies/{c1['id']}/v3/ged/book-batch",
            json={
                "fiscal_year_id": fy2025["id"],
                "items": [
                    {
                        "doc_id": d1["id"],
                        "siren": "775664410",
                        "supplier_name": "ACME Maintenance SAS",
                        "invoice_number": "FA-2025-801",
                        "issue_date": "2025-10-15",
                        "journal_code": "OD",
                        "account_num": "615500",
                        "tva_rate": 10.0,
                        "amount_ht": 500.0,
                        "amount_tva": 50.0,
                        "amount_ttc": 550.0,
                        "memorize_rule": True,
                    },
                    {
                        "doc_id": d2["id"],
                        "siren": "552100554",
                        "supplier_name": "Beta Conseil SARL",
                        "invoice_number": "FA-2025-802",
                        "issue_date": "2025-10-18",
                        "journal_code": "AC",
                        "account_num": "622600",
                        "tva_rate": 20.0,
                        "amount_ht": 1000.0,
                        "amount_tva": 200.0,
                        "amount_ttc": 1200.0,
                        "memorize_rule": True,
                    },
                ],
            },
        )
        assert r_batch.status_code == 200
        bres = r_batch.json()
        assert bres["booked_count"] == 2 and bres["rules_updated"] == 2

        # Vérifier que les pièces passent en COMPTABILISE avec linked_entry_id
        ged_list = client.get(f"/api/companies/{c1['id']}/v3/ged").json()
        g1 = next(x for x in ged_list if x["id"] == d1["id"])
        assert g1["status"] == "COMPTABILISE" and g1["linked_entry_id"] is not None

        # 3. Nouveau dépôt d'une facture du même fournisseur (SIREN 775664410) -> auto-préremplissage depuis SupplierOcrRule
        f3 = b"ACME Maintenance SAS\nFACTURE FA-2025-999\nSIREN 775664410\nDate: 20/11/2025\nTotal TTC 1100,00 EUR"
        r_up3 = client.post(
            f"/api/companies/{c1['id']}/v3/ged/upload?fiscal_year_id={fy2025['id']}&folder=ANNUEL&category=FACTURE",
            files={"file": ("facture_acme_999.txt", f3, "text/plain")},
        )
        assert r_up3.status_code == 200
        ocr3 = r_up3.json()["ocr_data"]
        assert ocr3["rule_matched"] is True
        assert ocr3["suggested_account"] == "615500"
        assert ocr3["suggested_journal"] == "OD"
        assert ocr3["tva_rate"] == 10.0
        assert ocr3["supplier_name"] == "ACME Maintenance SAS"

        # 4. Vérifier la liste et suppression d'une règle fournisseur
        rules = client.get(f"/api/companies/{c1['id']}/v3/ged/supplier-rules").json()
        acme_rule = next(r for r in rules if r["siren"] == "775664410")
        r_del_rule = client.delete(f"/api/companies/{c1['id']}/v3/ged/supplier-rules/{acme_rule['id']}")
        assert r_del_rule.status_code == 200 and r_del_rule.json()["deleted"] is True


def test_edificas_module_config_validator_builder_and_adapters():
    from app.services.edi.crypto import decrypt_secret, encrypt_secret

    # 0. Chiffrement authentifié du mot de passe partenaire
    ct = encrypt_secret("SuperSecretEDI!2026")
    assert ct and ct != "SuperSecretEDI!2026"
    assert decrypt_secret(ct) == "SuperSecretEDI!2026"

    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c_rn = next(c for c in companies if c["tax_regime"] == "REEL_NORMAL")
        c_rs = next(c for c in companies if c["tax_regime"] == "REEL_SIMPLIFIE")
        fy_rn = next(fy for fy in c_rn["fiscal_years"] if fy["millesime"] == 2025)
        fy_rs = next(fy for fy in c_rs["fiscal_years"] if fy["millesime"] == 2025)

        # 1. Configuration EDI Cabinet (JEDECLARE) — mot de passe chiffré jamais exposé
        r_cfg = client.put(
            "/api/edi-edificas/config",
            json={
                "company_id": None,
                "partner": "JEDECLARE",
                "environment": "SANDBOX",
                "login": "CABINET-ZL-001",
                "password": "my-secret-password",
                "sender_siret": "89245120300018",
                "partner_number": "JDC-9901",
                "default_rof_tdfc": "IS1",
                "default_rof_tva": "TVA1",
            },
        )
        assert r_cfg.status_code == 200
        cfg = r_cfg.json()
        assert cfg["partner"] == "JEDECLARE" and cfg["has_password"] is True
        assert "password" not in cfg and "encrypted_password" not in cfg

        # 2. Contrôle pré-envoi TDFC Réel Normal (valide) -> génération .edi brouillon -> téléchargement
        r_val = client.post(
            "/api/edi-edificas/validate",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "flow_type": "TDFC"},
        )
        assert r_val.status_code == 200
        assert r_val.json()["is_valid"] is True

        r_build = client.post(
            "/api/edi-edificas/build",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "flow_type": "TDFC"},
        )
        assert r_build.status_code == 200
        draft = r_build.json()["transmission"]
        assert draft["status"] == "BROUILLON"
        assert draft["edi_filename"].startswith("TDFC_") and draft["edi_filename"].endswith(".edi")
        assert draft["edi_content"].startswith("UNA:+,? '")
        assert "INFENT:D:00B:UN:TD" in draft["edi_content"]
        assert "IND++2050      " in draft["edi_content"] and "IND++2065      " in draft["edi_content"]

        r_dl = client.get(f"/api/edi-edificas/transmissions/{draft['id']}/download")
        assert r_dl.status_code == 200 and b"UNB+UNOL:3+" in r_dl.content

        # 3. Envoi via JeDeclareAdapter -> ENVOYE_ADS -> sync-ack -> ACCEPTE_ACS
        r_send = client.post(
            "/api/edi-edificas/send",
            json={
                "company_id": c_rn["id"],
                "fiscal_year_id": fy_rn["id"],
                "flow_type": "TDFC",
                "transmission_id": draft["id"],
            },
        )
        assert r_send.status_code == 200
        sent = r_send.json()["transmission"]
        assert sent["status"] == "ENVOYE_ADS"
        assert sent["partner"] == "JEDECLARE"
        assert sent["external_tracking_id"].startswith("JDC-TDFC-")
        assert len(sent["ack_history"]) == 1 and sent["ack_history"][0]["type"] == "ADS"

        r_acs = client.post(
            f"/api/edi-edificas/transmissions/{sent['id']}/sync-ack",
            json={"simulate_outcome": "ACS"},
        )
        assert r_acs.status_code == 200
        assert r_acs.json()["transmission"]["status"] == "ACCEPTE_ACS"
        assert len(r_acs.json()["transmission"]["ack_history"]) == 2

        # 4. Vérifier blocage EdiValidatorService quand Actif != Passif (via surcharge manuelle déséquilibrée)
        client.put(
            "/api/edi/overrides",
            json={
                "company_id": c_rn["id"],
                "fiscal_year_id": fy_rn["id"],
                "millesime": 2025,
                "form_code": "2050-SD",
                "zone_code": "CF",
                "override_value": 999999.0,
                "reason": "Test blocage déséquilibre bilan",
            },
        )
        r_blocked = client.post(
            "/api/edi-edificas/build",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "flow_type": "TDFC"},
        )
        assert r_blocked.status_code == 422
        # Nettoyer la surcharge
        client.delete(
            f"/api/edi/overrides?company_id={c_rn['id']}&fiscal_year_id={fy_rn['id']}&millesime=2025&form_code=2050-SD&zone_code=CF"
        )

        # 5. Flux EDI-TVA (3310-CA3) + NetDeclarationAdapter + test rejet ARS
        r_cfg_nd = client.put(
            "/api/edi-edificas/config",
            json={
                "company_id": c_rs["id"],
                "partner": "NET_DECLARATION",
                "environment": "SANDBOX",
                "login": "ND-USER",
                "password": "nd-api-key-secret",
                "sender_siret": "89245120300018",
                "partner_number": "ND-5502",
            },
        )
        assert r_cfg_nd.status_code == 200 and r_cfg_nd.json()["scope"] == "DOSSIER"

        r_tva_send = client.post(
            "/api/edi-edificas/send",
            json={
                "company_id": c_rs["id"],
                "fiscal_year_id": fy_rs["id"],
                "flow_type": "TVA",
                "period_label": "CA3 Décembre 2025",
            },
        )
        assert r_tva_send.status_code == 200
        tva_tx = r_tva_send.json()["transmission"]
        assert tva_tx["flow_type"] == "TVA"
        assert tva_tx["partner"] == "NET_DECLARATION"
        assert tva_tx["status"] == "ENVOYE_ADS"
        assert "BGM+IDT:71:211+" in tva_tx["edi_content"] and "IND++3517SCA12 " in tva_tx["edi_content"]

        # Vérifier aussi 3310-CA3 sur le dossier Réel Normal (CA3_MENSUEL)
        r_ca3_build = client.post(
            "/api/edi-edificas/build",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "flow_type": "TVA"},
        )
        assert r_ca3_build.status_code == 200
        assert "IND++3310CA3   " in r_ca3_build.json()["transmission"]["edi_content"]

        r_ars = client.post(
            f"/api/edi-edificas/transmissions/{tva_tx['id']}/sync-ack",
            json={"simulate_outcome": "ARS"},
        )
        assert r_ars.status_code == 200
        assert r_ars.json()["transmission"]["status"] == "REJETE_ARS"
        assert len(r_ars.json()["transmission"]["rejection_reasons"]) >= 1

        # 6. Historique filtré + intégrité chaîne PAF
        hist = client.get(f"/api/edi-edificas/transmissions?company_id={c_rn['id']}&flow_type=TDFC").json()
        assert len(hist) >= 1 and hist[0]["status"] == "ACCEPTE_ACS"
        paf = client.get(f"/api/companies/{c_rn['id']}/paf-chain").json()
        assert paf["is_intact"] is True
        assert any(b["event_type"] == "EDI_EDIFICAS_SEND" for b in paf["blocks"])
        assert any(b["event_type"] == "EDI_EDIFICAS_ACK" for b in paf["blocks"])


def test_mzc_saisie_extourne_batch_validate_and_ged_workflow():
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c1 = companies[0]
        fy2025 = next(fy for fy in c1["fiscal_years"] if fy["millesime"] == 2025)

        # 1. Création écriture ouverte -> validation par lot -> extourne
        r_e = client.post(
            f"/api/companies/{c1['id']}/entries",
            json={
                "fiscal_year_id": fy2025["id"],
                "journal_code": "AC",
                "ecriture_date": "2025-11-12",
                "piece_ref": "MZC-001",
                "piece_date": "2025-11-12",
                "label": "Achat fournitures test mode pièce",
                "validate_immediately": False,
                "lines": [
                    {"account_num": "606400", "line_label": "Fournitures", "debit": 250.0, "credit": 0.0},
                    {"account_num": "445660", "line_label": "TVA 20%", "debit": 50.0, "credit": 0.0},
                    {"account_num": "401000", "line_label": "Fournisseur", "debit": 0.0, "credit": 300.0},
                ],
            },
        )
        assert r_e.status_code == 200
        eid = r_e.json()["id"]

        r_vb = client.post(
            f"/api/companies/{c1['id']}/entries/validate-batch",
            json={"entry_ids": [eid]},
        )
        assert r_vb.status_code == 200 and r_vb.json()["validated_count"] == 1

        r_ext = client.post(
            f"/api/companies/{c1['id']}/entries/{eid}/extourne",
            json={"extourne_date": "2025-11-15", "validate_immediately": True},
        )
        assert r_ext.status_code == 200
        assert r_ext.json()["piece_ref"].startswith("EXT-")
        assert r_ext.json()["status"] == "VALIDE"

        # 2. GED : dépôt (catégorie ACHATS avec OCR) -> patch catégorie -> attach -> detach -> auto-match -> delete
        raw_inv = b"Papeterie Lyon SAS\nFACTURE FA-2025-777\nSIREN 443061841\nDate: 12/11/2025\nTotal TTC 300,00 EUR"
        r_up = client.post(
            f"/api/companies/{c1['id']}/v3/ged/upload?fiscal_year_id={fy2025['id']}&folder=ANNUEL&category=ACHATS",
            files={"file": ("papeterie_777.txt", raw_inv, "text/plain")},
        )
        assert r_up.status_code == 200
        doc = r_up.json()
        assert doc["ocr_data"]["amount_ttc"] == 300.0 and doc["file_size"] > 0

        r_patch = client.patch(
            f"/api/companies/{c1['id']}/v3/ged/{doc['id']}",
            json={"category": "FISCAL"},
        )
        assert r_patch.status_code == 200 and r_patch.json()["category"] == "FISCAL"

        # Attach / Detach sur un brouillard (une écriture validée est protégée PAF Art. L.102 B LPF)
        r_draft = client.post(
            f"/api/companies/{c1['id']}/entries",
            json={
                "fiscal_year_id": fy2025["id"],
                "journal_code": "OD",
                "ecriture_date": "2025-11-12",
                "piece_ref": "OD-GED-TEST",
                "piece_date": "2025-11-12",
                "label": "Brouillard test détachement GED",
                "validate_immediately": False,
                "lines": [
                    {"account_num": "606400", "line_label": "Papeterie", "debit": 250.0, "credit": 0.0},
                    {"account_num": "401000", "line_label": "Fournisseur", "debit": 0.0, "credit": 250.0},
                ],
            },
        )
        assert r_draft.status_code == 200
        draft_id = r_draft.json()["id"]
        r_att = client.post(
            f"/api/companies/{c1['id']}/v3/ged/{doc['id']}/attach",
            json={"entry_id": draft_id},
        )
        assert r_att.status_code == 200 and r_att.json()["status"] == "RATTACHEE" and r_att.json()["linked_entry_id"] == draft_id

        r_det = client.post(f"/api/companies/{c1['id']}/v3/ged/{doc['id']}/detach")
        assert r_det.status_code == 200 and r_det.json()["status"] == "A_VALIDER" and r_det.json()["linked_entry_id"] is None

        r_del = client.delete(f"/api/companies/{c1['id']}/v3/ged/{doc['id']}")
        assert r_del.status_code == 200 and r_del.json()["deleted"] is True
