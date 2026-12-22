"""Lot 1 de l'audit : l'application n'invente ni montant, ni identité, ni accusé de réception."""
import json

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AuditChainBlock, BankTransaction, Company, EdiTransmission, LabAssessment, TaxFormAdjustment
from app.seed import ensure_default_users
from app.services.cabinet import PLACEHOLDER_FULL_NAME

from helpers import entry_payload, new_company

ACTOR = {"X-ZL-Actor": "Nadia Test", "X-ZL-Role": "EXPERT_COMPTABLE"}


def test_new_company_starts_empty():
    with TestClient(app) as client:
        c = new_company(client, address="", postal_code="", city="")
        fy = c["fiscal_years"][0]["id"]
        profile = client.get(f"/api/companies/{c['id']}").json()
        for field in ("siret", "city", "postal_code", "iban", "bic", "rcs_city", "sie_name"):
            assert profile[field] == "", field
        assert profile["capital_social"] == 0 and profile["mission_fee_annual"] == 0
        assert profile["kyc_status"] == "A_COMPLETER"

        forms = client.get(f"/api/companies/{c['id']}/tax-forms?fiscal_year_id={fy}").json()
        assert not any(v for k, v in forms["adjustments"].items() if k not in ("id", "company_id", "fiscal_year_id"))
        assert forms["is_calculation"]["is_total"] == 0 if "is_calculation" in forms else True

        lab = client.get(f"/api/companies/{c['id']}/v3/governance?fiscal_year_id={fy}")
        if lab.status_code == 200:
            assert lab.json()["lab"]["rbe_verified"] is False
            assert lab.json()["lab"]["vigilance_level"] == "A_EVALUER"

        catalog = client.get(f"/api/companies/{c['id']}/plaquette/catalog?fiscal_year_id={fy}").text
        for invented in ("Moreau", "912 458 763", "1 000"):
            assert invented not in catalog, invented


def test_shareholders_come_from_the_client_file():
    with TestClient(app) as client:
        c = new_company(client, tax_regime="REEL_NORMAL")
        fy = c["fiscal_years"][0]["id"]
        associates = [{"name": "Ana Lopes", "role": "Gérante", "shares_pct": 60.0, "shares_count": 60, "capital_amount": 600.0}]
        res = client.put(f"/api/companies/{c['id']}", json={"associates": associates, "capital_social": 1000.0})
        assert res.status_code == 200, res.text
        catalog = client.get(f"/api/companies/{c['id']}/plaquette/catalog?fiscal_year_id={fy}").json()
        form = next(f for f in catalog["forms"] if f["code"] == "2059-F-SD")
        assert "Ana Lopes" in json.dumps(form, ensure_ascii=False)
        assert client.get(f"/api/companies/{c['id']}/plaquette/pdf?fiscal_year_id={fy}").status_code == 200


def test_bank_sync_never_creates_fake_movements_on_a_real_file():
    with TestClient(app) as client:
        c = new_company(client)
        for provider in ("POWENS", "EBICS_JEDECLARE"):
            for mode in ("LIVE", "SIMULATOR"):
                conn = client.post(
                    f"/api/companies/{c['id']}/banking/connections",
                    json={"provider": provider, "mode": mode, "bank_name": "Banque", "iban": "FR76"},
                ).json()
                res = client.post(f"/api/companies/{c['id']}/banking/connections/{conn['id']}/sync")
                assert res.status_code == 409
        with SessionLocal() as db:
            assert db.query(BankTransaction).filter(BankTransaction.company_id == c["id"]).count() == 0


def test_local_edi_file_is_never_reported_as_accepted():
    with TestClient(app) as client:
        demo = next(x for x in client.get("/api/companies").json() if x["siren"] == "892451203")
        fy = next(f for f in demo["fiscal_years"] if f["millesime"] == 2025)["id"]
        tx = client.post(f"/api/companies/{demo['id']}/edi/generate", json={"fiscal_year_id": fy, "procedure": "EDI-TVA"}).json()
        assert tx["status"] == "GENERE_NON_TRANSMIS" and tx["transmission_kind"] == "NON_TRANSMIS"
        assert not tx["contrl_ack"] and not tx["autack_signature"]
        sub = client.post(
            "/api/edi/submit", json={"company_id": demo["id"], "fiscal_year_id": fy, "simulate_outcome": "ACCEPTED"}
        ).json()
        st = client.get(f"/api/edi/transmissions/{sub['id']}/status").json()
        assert st["transmission_kind"] == "SIMULATION" and "rien n'a été envoyé" in st["status_label"]


def test_audit_trail_names_the_real_author():
    with TestClient(app) as client:
        c = new_company(client)
        fy = c["fiscal_years"][0]["id"]
        for headers in (ACTOR, {}):
            e = client.post(f"/api/companies/{c['id']}/entries", json=entry_payload(fy), headers=headers).json()
            assert client.post(f"/api/companies/{c['id']}/entries/{e['id']}/validate", headers=headers).status_code == 200
        with SessionLocal() as db:
            authors = {b.actor_name for b in db.query(AuditChainBlock).filter(AuditChainBlock.company_id == c["id"])}
        assert "Nadia Test" in authors and "Utilisateur non identifié" in authors
        assert not any("Moreau" in a for a in authors)


def test_first_launch_without_demo_creates_one_profile_to_name(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.database import Base
    from app.models import LocalUser

    engine = create_engine(f"sqlite:///{tmp_path / 'neuve.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        ensure_default_users(db)
        assert [u.full_name for u in db.query(LocalUser)] == [PLACEHOLDER_FULL_NAME]


def test_checkup_finds_and_clears_old_invented_values_only():
    with TestClient(app) as client:
        c, typed = new_company(client), new_company(client)
        with SessionLocal() as db:
            old = dict(
                reintegrations_fiscales=1200, acomptes_is_verses=4500, depenses_cir_personnel=15000, depenses_cir_amort=2400,
                depenses_cii_pme=5000, dons_mecenat=2000, effectif_moyen=8, frais_reception=4200, cadeaux_clients=1800,
            )
            db.add(TaxFormAdjustment(company_id=c["id"], fiscal_year_id=c["fiscal_years"][0]["id"], **old))
            # Une seule valeur différente : c'est une vraie saisie, elle doit rester
            db.add(TaxFormAdjustment(company_id=typed["id"], fiscal_year_id=typed["fiscal_years"][0]["id"], **{**old, "effectif_moyen": 9}))
            db.add(
                LabAssessment(
                    company_id=c["id"], beneficial_owner="M. Jean-Luc Moreau (100% détention directe)", rbe_verified=True,
                    vigilance_level="NORMALE", risk_score=18,
                    notes="Vérification Kbis, CNI dirigeant et RBE effectuée conformément aux normes OEC.",
                )
            )
            db.add(EdiTransmission(company_id=c["id"], millesime=2025, status="ACCEPTE_DGFIP", contrl_ack="ACK"))
            db.get(Company, c["id"]).iban = "FR7630006000011234567890189"
            db.commit()

        report = client.get("/api/system/data-checkup").json()
        assert [d["company_id"] for d in report["dossiers"]] == [c["id"]]
        assert {i["code"] for i in report["dossiers"][0]["items"]} == {"RETRAITEMENTS", "LAB", "IBAN", "EDI"}

        cleaned = client.post("/api/system/data-checkup/clean").json()
        assert cleaned["to_fix_count"] == 4 and cleaned["safety_backup"].endswith(".zip")
        assert client.get("/api/system/data-checkup").json()["dossiers"] == []
        with SessionLocal() as db:
            adj = {a.company_id: a for a in db.query(TaxFormAdjustment)}
            assert adj[c["id"]].acomptes_is_verses == 0 and adj[typed["id"]].acomptes_is_verses == 4500
            assert db.query(EdiTransmission).filter_by(company_id=c["id"]).one().status == "GENERE_NON_TRANSMIS"
            assert db.get(Company, c["id"]).iban == ""


def test_checkup_reports_a_kyc_validated_by_default_without_changing_it():
    def kyc_items(client, company_id):
        dossiers = client.get("/api/system/data-checkup").json()["dossiers"]
        return [i["action"] for d in dossiers if d["company_id"] == company_id for i in d["items"] if i["code"] == "KYC"]

    with TestClient(app) as client:
        c = new_company(client)
        assert kyc_items(client, c["id"]) == []
        with SessionLocal() as db:
            db.get(Company, c["id"]).kyc_status = "VALIDE"
            db.commit()
        assert kyc_items(client, c["id"]) == ["VERIFIER"]
        client.post("/api/system/data-checkup/clean")
        with SessionLocal() as db:
            assert db.get(Company, c["id"]).kyc_status == "VALIDE"
            # Une vigilance réellement évaluée justifie le statut
            db.add(LabAssessment(company_id=c["id"], beneficial_owner="Mme Test", vigilance_level="NORMALE", risk_score=20))
            db.commit()
        assert kyc_items(client, c["id"]) == []
