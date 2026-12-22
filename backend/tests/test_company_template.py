"""Tests : PCG & journaux par défaut sur dossier vierge + création à partir d'un dossier modèle existant."""
from datetime import date

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import (
    Account,
    BankRule,
    CompanyRevisionSetting,
    EntryLine,
    Journal,
    JournalEntry,
    SupplierOcrRule,
    ThirdParty,
)
from app.pcg_data import DEFAULT_JOURNALS, PCG_2025_ACCOUNTS


def test_defaults_summary_and_clone_from_existing_company_template():
    with TestClient(app) as client:
        # 1. GET /api/companies/defaults/summary -> 80 comptes PCG 2025 + 5 journaux standards
        defaults_res = client.get("/api/companies/defaults/summary")
        assert defaults_res.status_code == 200
        dsum = defaults_res.json()
        assert dsum["pcg_version"] == "PCG 2025 (ANC 2022-06)"
        assert dsum["accounts_count"] == len(PCG_2025_ACCOUNTS)
        assert dsum["journals_count"] == len(DEFAULT_JOURNALS) == 5
        assert [j["code"] for j in dsum["journals"]] == ["AC", "VE", "BQ", "OD", "AN"]

        # 2. Création d'un dossier vide par défaut -> 80 comptes, 5 journaux, 1 exercice, 0 écriture
        src_res = client.post(
            "/api/companies",
            json={
                "name": "SAS Modèle Cabinet",
                "siren": "811223346",
                "siret": "81122334600018",
                "legal_form": "SAS",
                "tax_regime": "REEL_NORMAL",
                "tax_system": "IS",
                "tva_regime": "CA3_MENSUEL",
                "initial_millesime": 2026,
            },
        )
        assert src_res.status_code == 200, src_res.text
        src_company = src_res.json()
        src_id = src_company["id"]
        src_fy_id = src_company["fiscal_years"][0]["id"]

        assert len(client.get(f"/api/companies/{src_id}/accounts").json()) == len(PCG_2025_ACCOUNTS)
        assert sorted(j["code"] for j in client.get(f"/api/companies/{src_id}/journals").json()) == ["AC", "AN", "BQ", "OD", "VE"]
        assert client.get(f"/api/companies/{src_id}/entries?fiscal_year_id={src_fy_id}").json() == []

        # 3. Enrichissement du dossier source avec éléments personnalisés et une écriture
        target_siren = "822334454"
        with SessionLocal() as db:
            # Compte général personnalisé
            db.add(
                Account(
                    company_id=src_id,
                    number="606999",
                    label="Fournitures atelier sur mesure",
                    account_class=6,
                    category="CHARGES_EXPLOIT",
                    is_auxiliary=False,
                    pcg_2025_status="ACTIVE",
                    tva_default_rate=20.0,
                )
            )
            # Compte auxiliaire (ne doit être copié que si copy_third_parties=True)
            db.add(
                Account(
                    company_id=src_id,
                    number="401CUSTOM",
                    label="Fournisseur Spécifique Aux",
                    account_class=4,
                    category="DETTES_EXPLOIT",
                    is_auxiliary=True,
                    pcg_2025_status="ACTIVE",
                )
            )
            # Journal personnalisé
            db.add(Journal(company_id=src_id, code="CA", label="Journal de Caisse", journal_type="TRESORERIE"))
            # Règle bancaire
            db.add(
                BankRule(
                    company_id=src_id,
                    keyword="ORANGE PRO",
                    target_account="626000",
                    tva_rate=20.0,
                    label_override="Télécom Orange",
                )
            )
            # 2 règles OCR fournisseurs : une normale et une portant le SIREN du futur dossier cible
            db.add(
                SupplierOcrRule(
                    company_id=src_id,
                    siren="444555668",
                    supplier_name="Fournisseur Papier SAS",
                    default_account_num="606400",
                    default_journal_code="AC",
                    default_tva_rate=20.0,
                    usage_count=4,
                )
            )
            db.add(
                SupplierOcrRule(
                    company_id=src_id,
                    siren=target_siren,
                    supplier_name="Futur Dossier Cible",
                    default_account_num="607000",
                    default_journal_code="AC",
                    default_tva_rate=20.0,
                    usage_count=2,
                )
            )
            # Seuil de révision personnalisé
            db.add(CompanyRevisionSetting(company_id=src_id, materiality_amount=1250.0, materiality_pct_ca=1.5))
            # Tiers
            db.add(
                ThirdParty(
                    company_id=src_id,
                    party_type="FOURNISSEUR",
                    code_aux="FPAP",
                    name="Fournisseur Papier SAS",
                    siren="444555668",
                    payment_terms_days=30,
                    payment_method="VIREMENT",
                )
            )
            # Écriture comptable sur le modèle (ne doit JAMAIS être copiée)
            entry = JournalEntry(
                company_id=src_id,
                fiscal_year_id=src_fy_id,
                journal_code="AC",
                journal_label="Journal des Achats",
                ecriture_num="AC-2026-00001",
                ecriture_date=date(2026, 2, 10),
                piece_ref="F-001",
                piece_date=date(2026, 2, 10),
                label="Achat modèle",
                status="OUVERTE",
                source="MANUEL",
            )
            db.add(entry)
            db.flush()
            db.add(
                EntryLine(
                    entry_id=entry.id,
                    account_num="606999",
                    account_label="Fournitures atelier sur mesure",
                    line_label="Achat modèle",
                    debit=100.0,
                    credit=0.0,
                )
            )
            db.add(
                EntryLine(
                    entry_id=entry.id,
                    account_num="401000",
                    account_label="Fournisseurs",
                    line_label="Achat modèle",
                    debit=0.0,
                    credit=100.0,
                )
            )
            db.commit()

        # 4. GET /api/companies/{id}/template-summary -> vérification des compteurs
        tsum_res = client.get(f"/api/companies/{src_id}/template-summary")
        assert tsum_res.status_code == 200, tsum_res.text
        tsum = tsum_res.json()
        assert tsum["general_accounts_count"] == len(PCG_2025_ACCOUNTS) + 1
        assert tsum["auxiliary_accounts_count"] == 1
        assert tsum["journals_count"] == 6
        assert [j["code"] for j in tsum["journals"]] == ["AC", "VE", "BQ", "OD", "AN", "CA"]
        assert tsum["bank_rules_count"] == 1
        assert tsum["ocr_rules_count"] == 2
        assert tsum["third_parties_count"] == 1
        assert tsum["has_revision_settings"] is True
        assert tsum["materiality_amount"] == 1250.0
        assert tsum["materiality_pct_ca"] == 1.5

        # 5. Création depuis modèle avec copy_third_parties=False
        clone1_res = client.post(
            "/api/companies",
            json={
                "name": "SARL Clone Sans Tiers",
                "siren": target_siren,
                "siret": f"{target_siren}00012",
                "legal_form": "SARL",
                "tax_regime": "REEL_NORMAL",
                "tax_system": "IS",
                "tva_regime": "CA3_MENSUEL",
                "initial_millesime": 2026,
                "template_company_id": src_id,
                "copy_accounts": True,
                "copy_journals": True,
                "copy_bank_rules": True,
                "copy_ocr_rules": True,
                "copy_revision_settings": True,
                "copy_third_parties": False,
            },
        )
        assert clone1_res.status_code == 200, clone1_res.text
        clone1 = clone1_res.json()
        c1_id = clone1["id"]
        c1_fy_id = clone1["fiscal_years"][0]["id"]

        c1_accounts = client.get(f"/api/companies/{c1_id}/accounts").json()
        c1_nums = {a["number"] for a in c1_accounts}
        assert len(c1_accounts) == len(PCG_2025_ACCOUNTS) + 1
        assert "606999" in c1_nums
        assert "401CUSTOM" not in c1_nums

        c1_journals = [j["code"] for j in client.get(f"/api/companies/{c1_id}/journals").json()]
        assert sorted(c1_journals) == sorted(["AC", "VE", "BQ", "OD", "AN", "CA"])

        # Aucune écriture ni tiers copiés
        assert client.get(f"/api/companies/{c1_id}/entries?fiscal_year_id={c1_fy_id}").json() == []

        with SessionLocal() as db:
            assert db.query(ThirdParty).filter(ThirdParty.company_id == c1_id).count() == 0
            b_rules = db.query(BankRule).filter(BankRule.company_id == c1_id).all()
            assert len(b_rules) == 1 and b_rules[0].keyword == "ORANGE PRO"

            # Règle OCR du futur SIREN exclue, celle du fournisseur 444555668 copiée avec usage_count=1
            o_rules = db.query(SupplierOcrRule).filter(SupplierOcrRule.company_id == c1_id).all()
            assert len(o_rules) == 1
            assert o_rules[0].siren == "444555668"
            assert o_rules[0].usage_count == 1

            rev = db.query(CompanyRevisionSetting).filter(CompanyRevisionSetting.company_id == c1_id).first()
            assert rev is not None and rev.materiality_amount == 1250.0 and rev.materiality_pct_ca == 1.5

        # 6. Création depuis modèle avec copy_third_parties=True, copy_accounts=False, copy_journals=False + 404
        clone2_res = client.post(
            "/api/companies",
            json={
                "name": "SAS Clone Avec Tiers",
                "siren": "833445562",
                "siret": "83344556200019",
                "legal_form": "SAS",
                "tax_regime": "REEL_NORMAL",
                "tax_system": "IS",
                "tva_regime": "CA3_MENSUEL",
                "initial_millesime": 2026,
                "template_company_id": src_id,
                "copy_accounts": False,
                "copy_journals": False,
                "copy_bank_rules": False,
                "copy_ocr_rules": False,
                "copy_revision_settings": False,
                "copy_third_parties": True,
            },
        )
        assert clone2_res.status_code == 200, clone2_res.text
        c2_id = clone2_res.json()["id"]

        c2_accounts = client.get(f"/api/companies/{c2_id}/accounts").json()
        c2_nums = {a["number"] for a in c2_accounts}
        assert len(c2_accounts) == len(PCG_2025_ACCOUNTS)  # Repli PCG 2025 par défaut
        assert "606999" not in c2_nums
        assert sorted(j["code"] for j in client.get(f"/api/companies/{c2_id}/journals").json()) == ["AC", "AN", "BQ", "OD", "VE"]

        with SessionLocal() as db:
            tps = db.query(ThirdParty).filter(ThirdParty.company_id == c2_id).all()
            assert len(tps) == 1 and tps[0].code_aux == "FPAP"
            assert db.query(BankRule).filter(BankRule.company_id == c2_id).count() == 0
            assert db.query(SupplierOcrRule).filter(SupplierOcrRule.company_id == c2_id).count() == 0
            assert db.query(CompanyRevisionSetting).filter(CompanyRevisionSetting.company_id == c2_id).first() is None

        # Modèle inexistant -> 404
        bad_res = client.post(
            "/api/companies",
            json={
                "name": "SAS Modèle Inexistant",
                "siren": "844556670",
                "siret": "84455667000014",
                "template_company_id": 999999,
            },
        )
        assert bad_res.status_code == 404
