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
        assert "BLOCKING" not in da["reply"] and "WARNING" not in da["reply"]
        anom_res = next(t["result"] for t in da["tools_used"] if t["tool"] == "get_anomalies")
        if anom_res.get("items"):
            assert "BLOQUANT" in da["reply"] or "ALERTE" in da["reply"]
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


def test_ai_agent_no_fallback_footer_clean_think_and_ollama_native_loop(monkeypatch):
    import app.services.ai_agent as ai_mod
    from app.database import SessionLocal
    from app.models import Company, FiscalYear

    # 1. _clean_llm_reply supprime <think>...</think> tout en préservant le Markdown
    raw = "<think>\nraisonnement caché\n</think>\n\n### Synthèse Bilan\n- Total : **12 500,00 €**\r\n"
    cleaned = ai_mod._clean_llm_reply(raw)
    assert "<think>" not in cleaned
    assert "raisonnement caché" not in cleaned
    assert cleaned == "### Synthèse Bilan\n- Total : **12 500,00 €**"

    # 2. En mode BUILTIN_FALLBACK, reply ne doit jamais contenir le pied de repli
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        cid = companies[0]["id"]
        fy_id = companies[0]["fiscal_years"][0]["id"]
        client.put(
            "/api/ai/config",
            json={
                "provider_type": "ollama",
                "base_url": "http://127.0.0.1:19999",
                "clear_api_key": True,
                "model_name": "qwen3.5:9b",
                "temperature": 0.2,
                "use_ai_for_ocr": False,
            },
        )
        res = client.post(
            "/api/ai/chat",
            json={
                "company_id": cid,
                "fiscal_year_id": fy_id,
                "message": "Synthèse financière du dossier",
                "active_page": "dashboard",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["mode"] == "BUILTIN_FALLBACK"
        assert "Mode autonome local utilisé" not in body["reply"]
        assert "Connexion & Modèles" not in body["reply"]
        assert "indisponible" not in body["reply"]

    # 3. _call_ollama_loop : /api/chat, think=False, keep_alive="15m", fallback modèle 404 -> /api/tags, tool_calls dict
    captured_posts = []

    class _FakeResp:
        def __init__(self, status_code: int, json_data: dict, text: str = ""):
            self.status_code = status_code
            self._json = json_data
            self.text = text or str(json_data)

        def json(self):
            return self._json

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}: {self.text}")

    class _FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, **kwargs):
            assert url.endswith("/api/tags")
            return _FakeResp(200, {"models": [{"name": "qwen3.5:9b"}]})

        def post(self, url, headers=None, json=None):
            assert url == "http://127.0.0.1:11434/api/chat"
            captured_posts.append(json)
            if json["model"] == "llama3.2":
                return _FakeResp(404, {"error": "model 'llama3.2' not found"}, text="model 'llama3.2' not found")
            if len([p for p in captured_posts if p["model"] == "qwen3.5:9b"]) == 1:
                assert json["think"] is False
                assert json["keep_alive"] == "15m"
                return _FakeResp(
                    200,
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {"function": {"name": "get_company_profile", "arguments": {}}}
                            ],
                        }
                    },
                )
            return _FakeResp(
                200,
                {
                    "message": {
                        "role": "assistant",
                        "content": "<think>check</think>### Fiche\n- Dossier vérifié.",
                    }
                },
            )

    monkeypatch.setattr(ai_mod, "_http_client", lambda url, timeout=6.0: _FakeClient())
    db = SessionLocal()
    try:
        comp = db.query(Company).first()
        fy = db.query(FiscalYear).filter(FiscalYear.company_id == comp.id).first()
        reply, trace, _ui, used_model = ai_mod._call_ollama_loop(
            "http://127.0.0.1:11434",
            "",
            "llama3.2",
            0.2,
            "System",
            [],
            "Lis le profil",
            db,
            comp,
            fy,
        )
        assert used_model == "qwen3.5:9b"
        assert len(trace) == 1 and trace[0]["tool"] == "get_company_profile"
        assert reply == "### Fiche\n- Dossier vérifié."
    finally:
        db.close()
