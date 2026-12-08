"""Tests du moteur OCR gratuit hybride et de l'Agent IA multi-modules (Cloud & Local + découverte de modèles)."""
from fastapi.testclient import TestClient

from app.main import app
from app.services.ocr_engine import extract_invoice_with_free_ocr


def test_ai_providers_config_and_model_discovery():
    with TestClient(app) as client:
        # 1. Catalogue complet des fournisseurs Cloud & Local + outils multi-modules
        prov_res = client.get("/api/ai/providers")
        assert prov_res.status_code == 200
        pdata = prov_res.json()
        providers = pdata["providers"]
        provider_ids = {p["id"] for p in providers}
        assert {"ollama", "lmstudio", "local_openai", "gemini", "openai", "anthropic", "mistral", "groq", "openrouter", "deepseek"} <= provider_ids
        categories = {p["category"] for p in providers}
        assert categories == {"LOCAL", "CLOUD"}
        assert pdata["tools_count"] >= 18

        # 2. Sauvegarde configuration fournisseur Cloud avec clé API chiffrée (jamais renvoyée en clair)
        save_res = client.put(
            "/api/ai/config",
            json={
                "provider_type": "gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "api_key": "AIzaSy-TEST-SECRET-KEY-12345",
                "model_name": "gemini-2.5-flash",
                "temperature": 0.15,
                "use_ai_for_ocr": True,
            },
        )
        assert save_res.status_code == 200
        cfg = save_res.json()
        assert cfg["provider_type"] == "gemini"
        assert cfg["model_name"] == "gemini-2.5-flash"
        assert cfg["has_api_key"] is True
        assert cfg["use_ai_for_ocr"] is True
        assert "AIzaSy-TEST-SECRET-KEY-12345" not in str(cfg)

        # 3. Relecture configuration persistée + statut OCR reflétant l'affinage IA
        get_cfg = client.get("/api/ai/config")
        assert get_cfg.status_code == 200
        assert get_cfg.json()["has_api_key"] is True

        ocr_status = client.get("/api/ai/ocr-status")
        assert ocr_status.status_code == 200
        ost = ocr_status.json()
        assert ost["use_ai_for_ocr"] is True
        assert ost["ai_model"] == "gemini-2.5-flash"
        assert "engines" in ost and ost["engines"]["facturx_xml"] is True

        # 4. Découverte de modèles (renvoie une liste exploitable pour le menu déroulant + bypass proxy sur localhost)
        from app.services.ai_agent import _is_local_url

        assert _is_local_url("http://127.0.0.1:11434") is True
        assert _is_local_url("http://localhost:1234/v1") is True
        assert _is_local_url("https://api.openai.com/v1") is False

        disc_local = client.post(
            "/api/ai/models/discover",
            json={"provider_type": "ollama", "base_url": "http://127.0.0.1:11434"},
        )
        assert disc_local.status_code == 200
        dl = disc_local.json()
        assert isinstance(dl["models"], list) and len(dl["models"]) >= 1
        assert all("id" in m and "label" in m for m in dl["models"])

        # Revenir à Ollama (sans clé API) pour tester le mode autonome/hors-ligne de l'agent
        client.put(
            "/api/ai/config",
            json={
                "provider_type": "ollama",
                "base_url": "http://127.0.0.1:19999",  # port volontairement inactif -> fallback agent local intégré
                "clear_api_key": True,
                "model_name": "qwen2.5:14b",
                "temperature": 0.2,
                "use_ai_for_ocr": False,
            },
        )


def test_ai_agent_multi_module_interactions_and_free_ocr_parser():
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        assert len(companies) >= 1
        company_id = companies[0]["id"]
        fy_id = companies[0]["fiscal_years"][0]["id"]

        # Force fallback local déterministe pour garantir la reproductibilité en CI sans clé réseau
        client.put(
            "/api/ai/config",
            json={
                "provider_type": "ollama",
                "base_url": "http://127.0.0.1:19999",
                "clear_api_key": True,
                "model_name": "qwen2.5:14b",
                "temperature": 0.2,
                "use_ai_for_ocr": False,
            },
        )

        # Interaction Module Révision & Anomalies
        res_anom = client.post(
            "/api/ai/chat",
            json={
                "company_id": company_id,
                "fiscal_year_id": fy_id,
                "message": "Audit les anomalies comptables du dossier",
                "active_page": "dashboard",
            },
        )
        assert res_anom.status_code == 200
        da = res_anom.json()
        assert da["reply"]
        assert any(t["tool"] == "get_anomalies" for t in da["tools_used"])

        # Interaction Module TVA CA3
        res_tva = client.post(
            "/api/ai/chat",
            json={
                "company_id": company_id,
                "fiscal_year_id": fy_id,
                "message": "Fais le cadrage TVA CA3 de l'exercice",
                "active_page": "tva",
            },
        )
        assert res_tva.status_code == 200
        dt = res_tva.json()
        assert any(t["tool"] == "get_tva_cadrage" for t in dt["tools_used"])

        # Interaction Module États Financiers / Bilan / SIG
        res_bilan = client.post(
            "/api/ai/chat",
            json={
                "company_id": company_id,
                "fiscal_year_id": fy_id,
                "message": "Résume le bilan, le résultat net et les SIG",
                "active_page": "statements",
            },
        )
        assert res_bilan.status_code == 200
        dbil = res_bilan.json()
        assert any(t["tool"] == "get_financial_statements" for t in dbil["tools_used"])

        # Interaction Action active : Lettrage automatique
        res_let = client.post(
            "/api/ai/chat",
            json={
                "company_id": company_id,
                "fiscal_year_id": fy_id,
                "message": "Lance le lettrage automatique des comptes 411 et 401",
                "active_page": "ledger",
            },
        )
        assert res_let.status_code == 200
        dlet = res_let.json()
        assert any(t["tool"] == "run_auto_lettrage" for t in dlet["tools_used"])

        # Test direct de l'analyseur OCR gratuit sur texte de facture française
        sample_invoice = (
            "OVHCLOUD SAS\n"
            "2 rue Kellermann 59100 Roubaix\n"
            "SIREN : 424 761 419 - TVA FR22424761419\n"
            "FACTURE N° FA-2025-8842\n"
            "Date : 15/06/2025\n"
            "Hébergement serveur cloud mensuel\n"
            "Total HT : 1 250,00 EUR\n"
            "TVA 20% : 250,00 EUR\n"
            "NET A PAYER TTC : 1 500,00 EUR\n"
        ).encode("utf-8")
        ocr = extract_invoice_with_free_ocr(sample_invoice, "facture_ovh.txt")
        assert ocr["siren"] == "424761419"
        assert ocr["invoice_number"] == "FA-2025-8842"
        assert ocr["issue_date"] == "2025-06-15"
        assert abs(ocr["amount_ht"] - 1250.0) < 0.01
        assert abs(ocr["amount_tva"] - 250.0) < 0.01
        assert abs(ocr["amount_ttc"] - 1500.0) < 0.01
        assert ocr["suggested_account"] in ("626000", "613500", "606400", "615000", "607000")
