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


def test_dom_and_corse_tva_rates_ocr_and_cadrage():
    """Vérifie la détection OCR (8,5 % et 1,75 % DOM) et le cadrage TVA multi-taux DOM/Corse."""
    import uuid
    from datetime import date
    from app.database import SessionLocal
    from app.models import Company, EntryLine, FiscalYear, JournalEntry
    from app.services.revision import compute_detailed_tva_cadrage
    from app.services.revision_pro import compute_periodic_tva_cadrage

    # 1. OCR sur facture DOM 8,5 % et facture DOM 1,75 %
    inv_dom_85 = (
        "SOCIETE REUNION SARL\n"
        "SIREN : 512 345 678\n"
        "FACTURE N° RUN-2025-01\n"
        "Date : 10/07/2025\n"
        "Total HT : 1 000,00 EUR\n"
        "TVA 8,5% : 85,00 EUR\n"
        "TOTAL TTC : 1 085,00 EUR\n"
    ).encode("utf-8")
    ocr_85 = extract_invoice_with_free_ocr(inv_dom_85, "facture_reunion.txt")
    assert ocr_85["tva_rate"] == 8.5

    inv_dom_175 = (
        "PRESSING CARAIBES\n"
        "FACTURE N° MQ-2025-02\n"
        "Date : 12/07/2025\n"
        "Total HT : 1 000,00 EUR\n"
        "TVA 1,75% : 17,50 EUR\n"
        "TOTAL TTC : 1 017,50 EUR\n"
    ).encode("utf-8")
    ocr_175 = extract_invoice_with_free_ocr(inv_dom_175, "facture_martinique.txt")
    assert ocr_175["tva_rate"] == 1.75

    # 2. Cadrage TVA (revision_pro + revision) sur 8,5 % (DOM) et 13 % (Corse)
    db = SessionLocal()
    try:
        siren = str(uuid.uuid4().int)[:9]
        co = Company(name="Test TVA DOM Corse", siren=siren, siret=siren + "00011")
        db.add(co)
        db.flush()
        fy = FiscalYear(
            company_id=co.id,
            label="Exercice 2025",
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
            millesime=2025,
        )
        db.add(fy)
        db.flush()

        # Vente DOM 8,5 %
        e_dom = JournalEntry(
            company_id=co.id,
            fiscal_year_id=fy.id,
            journal_code="VE",
            journal_label="Ventes",
            ecriture_num="VE-DOM-1",
            ecriture_date=date(2025, 6, 15),
            piece_ref="DOM-1",
            piece_date=date(2025, 6, 15),
            label="Vente Réunion 8,5%",
            status="VALIDE",
            valid_date=date(2025, 6, 15),
        )
        db.add(e_dom)
        db.flush()
        db.add_all([
            EntryLine(entry_id=e_dom.id, account_num="411000", account_label="Clients", line_label="Vente DOM", debit=1085.0, credit=0.0, ecriture_let="A1"),
            EntryLine(entry_id=e_dom.id, account_num="706000", account_label="Prestations DOM", line_label="Vente DOM HT", debit=0.0, credit=1000.0, tva_rate=8.5),
            EntryLine(entry_id=e_dom.id, account_num="445710", account_label="TVA collectée", line_label="TVA 8,5%", debit=0.0, credit=85.0, tva_rate=8.5),
        ])

        # Vente Corse 13 %
        e_cor = JournalEntry(
            company_id=co.id,
            fiscal_year_id=fy.id,
            journal_code="VE",
            journal_label="Ventes",
            ecriture_num="VE-COR-1",
            ecriture_date=date(2025, 6, 20),
            piece_ref="COR-1",
            piece_date=date(2025, 6, 20),
            label="Vente Corse 13%",
            status="VALIDE",
            valid_date=date(2025, 6, 20),
        )
        db.add(e_cor)
        db.flush()
        db.add_all([
            EntryLine(entry_id=e_cor.id, account_num="411000", account_label="Clients", line_label="Vente Corse", debit=1130.0, credit=0.0, ecriture_let="A2"),
            EntryLine(entry_id=e_cor.id, account_num="707000", account_label="Ventes Corse", line_label="Vente Corse HT", debit=0.0, credit=1000.0, tva_rate=13.0),
            EntryLine(entry_id=e_cor.id, account_num="445710", account_label="TVA collectée", line_label="TVA 13%", debit=0.0, credit=130.0, tva_rate=13.0),
        ])
        db.commit()

        per = compute_periodic_tva_cadrage(db, co.id, fy.id)
        per_by_rate = {r["rate"]: r for r in per["by_rate"]}
        assert 8.5 in per_by_rate and per_by_rate[8.5]["base_ht"] == 1000.0 and per_by_rate[8.5]["ecart"] == 0.0
        assert 13.0 in per_by_rate and per_by_rate[13.0]["base_ht"] == 1000.0 and per_by_rate[13.0]["ecart"] == 0.0
        assert per["totals"]["ecart_collectee"] == 0.0

        det = compute_detailed_tva_cadrage(db, co.id, fy.id)
        det_by_rate = {r["rate"]: r for r in det["by_rate"]}
        assert 8.5 in det_by_rate and det_by_rate[8.5]["base_ht"] == 1000.0 and det_by_rate[8.5]["tva_theorique"] == 85.0
        assert 13.0 in det_by_rate and det_by_rate[13.0]["base_ht"] == 1000.0 and det_by_rate[13.0]["tva_theorique"] == 130.0
    finally:
        db.close()
