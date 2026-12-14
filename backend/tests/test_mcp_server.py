"""Tests du serveur MCP ZLCompta : jetons, périmètres, OAuth 2.1 (DCR + PKCE), outils et piste d'audit."""
import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from starlette.testclient import TestClient as StarletteClient

from app.main import app
from app.mcp_server.server import build_http_app

BASE = "http://localhost:8765"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


def _rpc_result(resp):
    """Réponse JSON-RPC, en JSON simple ou en flux SSE (data: …)."""
    assert resp.status_code == 200, resp.text
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        payloads = [json.loads(l[5:]) for l in resp.text.splitlines() if l.startswith("data:") and l[5:].strip()]
        return payloads[-1]
    return resp.json()


class McpSession:
    def __init__(self, client: StarletteClient, token: str):
        self.c = client
        self.h = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        self._id = 0
        init = self.c.post("/mcp", headers=self.h, json=self._msg("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "1"},
        }))
        _rpc_result(init)
        sid = init.headers.get("mcp-session-id")
        if sid:
            self.h["Mcp-Session-Id"] = sid
        self.h["MCP-Protocol-Version"] = "2025-06-18"
        self.c.post("/mcp", headers=self.h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _msg(self, method, params):
        self._id += 1
        return {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}

    def list_tools(self):
        return _rpc_result(self.c.post("/mcp", headers=self.h, json=self._msg("tools/list", {})))["result"]["tools"]

    def call(self, name, **arguments):
        res = _rpc_result(self.c.post("/mcp", headers=self.h, json=self._msg("tools/call", {"name": name, "arguments": arguments})))["result"]
        text = res["content"][0]["text"]
        if res.get("isError"):
            return False, text
        return True, json.loads(text)


def _create_pat(client, **payload):
    r = client.post("/api/mcp/tokens", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token"].startswith("zlc_pat_")
    return body


def test_mcp_tokens_scopes_tools_and_audit():
    with TestClient(app) as api:
        full = _create_pat(api, name="Pytest complet", scopes=["lecture", "revision", "saisie"])
        companies = api.get("/api/companies").json()
        c1 = companies[0]
        fy = next(f for f in c1["fiscal_years"] if f["millesime"] == 2025 and not f["is_closed"])
        other = companies[1]["id"]
        ro = _create_pat(api, name="Pytest lecture", scopes=["lecture"], company_ids=[c1["id"]])

        with StarletteClient(build_http_app(BASE), base_url=BASE) as mcp_http:
            # Sans jeton : 401 + métadonnées OAuth publiées
            assert mcp_http.post("/mcp", json={}).status_code == 401
            meta = mcp_http.get("/.well-known/oauth-authorization-server").json()
            assert set(meta["scopes_supported"]) == {"zlcompta:lecture", "zlcompta:revision", "zlcompta:saisie"}
            assert mcp_http.get("/.well-known/oauth-protected-resource/mcp").status_code == 200

            s = McpSession(mcp_http, full["token"])
            tools = {t["name"]: t for t in s.list_tools()}
            for name in ("lister_dossiers", "grand_livre", "balance_generale", "saisir_ecriture", "lettrer", "pointer_lignes", "annoter_compte"):
                assert name in tools
            assert tools["balance_generale"]["annotations"]["readOnlyHint"] is True
            assert tools["saisir_ecriture"]["annotations"]["readOnlyHint"] is False

            ok, data = s.call("lister_dossiers")
            assert ok and len(data["dossiers"]) >= 2

            cid, fid = c1["id"], fy["id"]
            unbalanced = [
                {"compte": "606100", "libelle": "Fournitures", "debit": 100},
                {"compte": "401000", "libelle": "Fournisseur", "credit": 99, "comp_aux_num": "F-PYTEST"},
            ]
            ok, err = s.call("saisir_ecriture", company_id=cid, fiscal_year_id=fid, journal="AC", date_ecriture="2025-10-03",
                             piece_ref="PYT-1", libelle="Achat test", lignes=unbalanced)
            assert not ok and "déséquilibrée" in err

            lines = [
                {"compte": "606100", "libelle": "Fournitures", "debit": 100},
                {"compte": "445660", "libelle": "TVA", "debit": 20},
                {"compte": "401000", "libelle": "Fournisseur", "credit": 120, "comp_aux_num": "F-PYTEST"},
            ]
            ok, sim = s.call("saisir_ecriture", company_id=cid, fiscal_year_id=fid, journal="AC", date_ecriture="2025-10-03",
                             piece_ref="PYT-1", libelle="Achat test", lignes=lines, simulation=True)
            assert ok and sim["simulation"] and sim["valide"]

            ok, created = s.call("saisir_ecriture", company_id=cid, fiscal_year_id=fid, journal="AC", date_ecriture="2025-10-03",
                                 piece_ref="PYT-1", libelle="Achat test", lignes=lines)
            assert ok and created["ecriture"]["statut"] == "OUVERTE" and created["ecriture"]["source"] == "IA_MCP"

            ok, _ = s.call("saisir_ecriture", company_id=cid, fiscal_year_id=fid, journal="BQ", date_ecriture="2025-10-20",
                           piece_ref="PYT-VIR", libelle="Règlement test",
                           lignes=[{"compte": "401000", "libelle": "Fournisseur", "debit": 120, "comp_aux_num": "F-PYTEST"},
                                   {"compte": "512000", "libelle": "Banque", "credit": 120}])
            assert ok

            ok, props = s.call("propositions_lettrage", company_id=cid, fiscal_year_id=fid, compte="401000", comp_aux_num="F-PYTEST")
            assert ok and props["propositions"]
            ids = props["propositions"][0]["ligne_ids"]
            ok, let = s.call("lettrer", company_id=cid, ligne_ids=ids)
            assert ok and let["matched_lines"] == 2
            ok, err = s.call("lettrer", company_id=cid, ligne_ids=ids)
            assert not ok and "déjà lettrées" in err
            ok, _ = s.call("delettrer", company_id=cid, code_lettrage=let["letter_code"])
            assert ok

            ok, pt = s.call("pointer_lignes", company_id=cid, ligne_ids=ids, pointe=True)
            assert ok and pt["lignes_mises_a_jour"] == 2

            ok, note = s.call("annoter_compte", company_id=cid, fiscal_year_id=fid, compte="401000", note="Contrôle fournisseur PYTEST", statut="REVISE")
            assert ok and "Pytest complet" in note["note"]
            ok, err = s.call("annoter_compte", company_id=cid, fiscal_year_id=fid, compte="401000", statut="VALIDE_EC")
            assert not ok  # réservé à l'expert-comptable

            ok, gl = s.call("grand_livre", company_id=cid, fiscal_year_id=fid, compte_prefixe="401")
            assert ok and gl["comptes"]
            ok, audit = s.call("verifier_piste_audit", company_id=cid)
            assert ok and audit["verification"]["is_intact"]
            assert any(e["role"] == "IA_MCP" and e["evenement"] == "MCP_SAISIE_ECRITURE" for e in audit["derniers_evenements"])

            # Jeton lecture seule restreint au dossier c1
            r = McpSession(mcp_http, ro["token"])
            ok, data = r.call("lister_dossiers")
            assert ok and [d["company_id"] for d in data["dossiers"]] == [cid]
            ok, err = r.call("fiche_dossier", company_id=other)
            assert not ok and "pas autorisé" in err
            ok, err = r.call("ajouter_note_dossier", company_id=cid, note="interdit")
            assert not ok and "zlcompta:revision" in err

            # Révocation immédiate
            assert api.delete(f"/api/mcp/tokens/{ro['id']}").status_code == 200
            assert mcp_http.post("/mcp", headers=r.h, json=r._msg("tools/list", {})).status_code == 401

        logs = api.get("/api/mcp/logs", params={"company_id": cid}).json()
        assert any(l["tool_name"] == "saisir_ecriture" and l["status"] == "OK" for l in logs)
        assert any(l["status"] == "REFUSE" for l in api.get("/api/mcp/logs").json())


def test_mcp_oauth_flow_with_dcr_pkce_refresh_and_revocation():
    with TestClient(app) as api:
        pat = _create_pat(api, name="Pytest OAuth", scopes=["lecture", "revision"])
        with StarletteClient(build_http_app(BASE), base_url=BASE, follow_redirects=False) as c:
            reg = c.post("/register", json={
                "client_name": "Claude", "redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            })
            assert reg.status_code == 201, reg.text
            client_id = reg.json()["client_id"]

            verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            auth = c.get("/authorize", params={
                "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "code_challenge": challenge,
                "code_challenge_method": "S256", "state": "st", "scope": "zlcompta:lecture zlcompta:revision zlcompta:saisie",
            })
            assert auth.status_code == 302
            consent_url = urlparse(auth.headers["location"])
            assert consent_url.path == "/oauth/consent"
            rid = parse_qs(consent_url.query)["rid"][0]
            assert "Claude" in c.get(f"/oauth/consent?rid={rid}").text

            bad = c.post("/oauth/consent", data={"rid": rid, "pat": "zlc_pat_faux", "action": "approve"})
            assert bad.status_code == 200 and "invalide" in bad.text

            ok = c.post("/oauth/consent", data={"rid": rid, "pat": pat["token"], "action": "approve",
                                                "scope": ["zlcompta:lecture", "zlcompta:revision", "zlcompta:saisie"]})
            assert ok.status_code == 302
            q = parse_qs(urlparse(ok.headers["location"]).query)
            assert q["state"] == ["st"]
            code = q["code"][0]

            tok = c.post("/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                                         "client_id": client_id, "code_verifier": verifier})
            assert tok.status_code == 200, tok.text
            t = tok.json()
            # Jamais plus que les droits de la clé : saisie non accordée
            assert t["scope"].split() == ["zlcompta:lecture", "zlcompta:revision"]
            assert c.post("/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                                          "client_id": client_id, "code_verifier": verifier}).status_code == 400

            s = McpSession(c, t["access_token"])
            ok_call, res = s.call("lister_dossiers")
            assert ok_call
            ok_call, err = s.call("lettrer", company_id=res["dossiers"][0]["company_id"], ligne_ids=[1, 2])
            assert not ok_call and "zlcompta:saisie" in err

            ref = c.post("/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": client_id})
            assert ref.status_code == 200
            assert c.post("/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": client_id}).status_code == 400

            clients = next(x for x in api.get("/api/mcp/tokens").json() if x["id"] == pat["id"])["connected_clients"]
            assert clients == ["Claude"]

            # Révoquer la clé coupe aussi les jetons OAuth qui en dérivent
            api.delete(f"/api/mcp/tokens/{pat['id']}")
            new_access = ref.json()["access_token"]
            assert c.post("/mcp", headers={**s.h, "Authorization": f"Bearer {new_access}"}, json=s._msg("tools/list", {})).status_code == 401


def test_mcp_token_permanent_deletion_cascades_oauth_and_keeps_logs():
    with TestClient(app) as api:
        # 1. Suppression définitive d'une clé PAT active après un appel MCP (conserve McpCallLog)
        pat_active = _create_pat(api, name="Pytest Delete Active", scopes=["lecture"])
        with StarletteClient(build_http_app(BASE), base_url=BASE) as mcp_http:
            s = McpSession(mcp_http, pat_active["token"])
            ok_call, _ = s.call("lister_dossiers")
            assert ok_call

            del_res = api.delete(f"/api/mcp/tokens/{pat_active['id']}?permanent=true")
            assert del_res.status_code == 200, del_res.text
            ddata = del_res.json()
            assert ddata["deleted"] is True
            assert ddata["deleted_count"] >= 1
            assert ddata["token_id"] == pat_active["id"]

            # Absente de la liste, 404 si ré-appelée, 401 sur Bearer et logs préservés
            assert all(t["id"] != pat_active["id"] for t in api.get("/api/mcp/tokens").json())
            assert api.delete(f"/api/mcp/tokens/{pat_active['id']}?permanent=true").status_code == 404
            assert mcp_http.post("/mcp", headers=s.h, json=s._msg("tools/list", {})).status_code == 401

        assert any(l["tool_name"] == "lister_dossiers" and "Pytest Delete Active" in (l["actor_name"] or "") for l in api.get("/api/mcp/logs").json())

        # 2. Suppression définitive d'une clé PAT révoquée liée à des jetons OAuth + codes OAuth
        pat_oauth = _create_pat(api, name="Pytest Delete OAuth", scopes=["lecture", "revision"])
        with StarletteClient(build_http_app(BASE), base_url=BASE, follow_redirects=False) as c:
            reg = c.post("/register", json={
                "client_name": "Claude QA", "redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            })
            assert reg.status_code == 201, reg.text
            client_id = reg.json()["client_id"]

            verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            auth = c.get("/authorize", params={
                "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
                "code_challenge": challenge, "code_challenge_method": "S256", "state": "del",
                "scope": "zlcompta:lecture zlcompta:revision",
            })
            rid = parse_qs(urlparse(auth.headers["location"]).query)["rid"][0]
            ok = c.post("/oauth/consent", data={
                "rid": rid, "pat": pat_oauth["token"], "action": "approve",
                "scope": ["zlcompta:lecture", "zlcompta:revision"],
            })
            assert ok.status_code == 302
            code = parse_qs(urlparse(ok.headers["location"]).query)["code"][0]

            tok = c.post("/token", data={
                "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                "client_id": client_id, "code_verifier": verifier,
            })
            assert tok.status_code == 200, tok.text
            oauth_access = tok.json()["access_token"]

            # Révocation préalable : toujours listée avec revoked=True
            assert api.delete(f"/api/mcp/tokens/{pat_oauth['id']}").status_code == 200
            row_revoked = next(t for t in api.get("/api/mcp/tokens").json() if t["id"] == pat_oauth["id"])
            assert row_revoked["revoked"] is True

            # Suppression définitive : supprime PAT + OAUTH_ACCESS + OAUTH_REFRESH + McpOAuthCode sans erreur FK
            perm_res = api.delete(f"/api/mcp/tokens/{pat_oauth['id']}?permanent=true")
            assert perm_res.status_code == 200, perm_res.text
            assert perm_res.json()["deleted_count"] >= 3
            assert all(t["id"] != pat_oauth["id"] for t in api.get("/api/mcp/tokens").json())

            assert c.post(
                "/mcp",
                headers={"Authorization": f"Bearer {oauth_access}", "Accept": "application/json, text/event-stream", "Content-Type": "application/json"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            ).status_code == 401


def test_mcp_info_exposes_desktop_dmg_and_local_paths():
    with TestClient(app) as api:
        res = api.get("/api/mcp/info")
        assert res.status_code == 200, res.text
        info = res.json()
        assert info["mcp_url"].endswith("/mcp")
        assert info["dmg_command"] == "/Applications/ZLCompta.app/Contents/Resources/backend/zlcompta-backend"
        assert info["dmg_args"] == ["mcp", "stdio"]
        assert info["dmg_data_dir"].endswith("/Library/Application Support/ZLCompta")
        assert info["data_dir"]
        assert info["local_command"]
        assert isinstance(info["local_args"], list) and len(info["local_args"]) >= 2
        assert isinstance(info["mcp_port"], int) and info["mcp_port"] > 0


def test_mcp_desktop_one_click_install_merge_backup_and_uninstall(tmp_path, monkeypatch):
    monkeypatch.setenv("ZLCOMPTA_DESKTOP_CONFIG_HOME", str(tmp_path))
    with TestClient(app) as api:
        # 1. Statut initial (aucun installé dans tmp_path)
        st_res = api.get("/api/mcp/desktop-clients")
        assert st_res.status_code == 200, st_res.text
        clients = st_res.json()["clients"]
        assert {c["id"] for c in clients} == {"claude", "antigravity", "cursor", "gemini_cli"}
        assert all(not c["installed"] for c in clients)

        # 2. Pré-créer ~/.gemini/config/mcp_config.json avec un autre serveur MCP à préserver
        ag_cfg = tmp_path / ".gemini" / "config" / "mcp_config.json"
        ag_cfg.parent.mkdir(parents=True, exist_ok=True)
        ag_cfg.write_text(json.dumps({"mcpServers": {"autre": {"command": "echo", "args": ["ok"]}}}), encoding="utf-8")

        ins_res = api.post(
            "/api/mcp/desktop-clients/antigravity/install",
            json={"install_mode": "dmg", "scopes": ["lecture", "revision"]},
        )
        assert ins_res.status_code == 200, ins_res.text
        ins = ins_res.json()
        assert ins["installed"] is True
        assert ins["token_created"] is True
        assert ins["backup_path"] and ag_cfg.with_name("mcp_config.json.zlcompta.bak").exists()

        written = json.loads(ag_cfg.read_text(encoding="utf-8"))
        assert written["mcpServers"]["autre"] == {"command": "echo", "args": ["ok"]}
        zlc = written["mcpServers"]["zlcompta"]
        assert zlc["command"] == "/Applications/ZLCompta.app/Contents/Resources/backend/zlcompta-backend"
        assert zlc["args"] == ["mcp", "stdio"]
        assert zlc["env"]["ZLCOMPTA_MCP_TOKEN"].startswith("zlc_pat_")
        assert any(t["id"] == ins["token_id"] for t in api.get("/api/mcp/tokens").json())

        # 3. Installation dans Claude en réutilisant une clé PAT existante
        pat = _create_pat(api, name="Claude Existant", scopes=["lecture", "saisie"])
        tokens_before = len(api.get("/api/mcp/tokens").json())
        claude_res = api.post(
            "/api/mcp/desktop-clients/claude/install",
            json={"install_mode": "local", "token": pat["token"]},
        )
        assert claude_res.status_code == 200, claude_res.text
        cdata = claude_res.json()
        assert cdata["token_created"] is False
        assert cdata["token_id"] == pat["id"]
        assert len(api.get("/api/mcp/tokens").json()) == tokens_before

        # 4. JSON corrompu → 400 sans écraser le fichier
        cursor_cfg = tmp_path / ".cursor" / "mcp.json"
        cursor_cfg.parent.mkdir(parents=True, exist_ok=True)
        cursor_cfg.write_text("{json invalide", encoding="utf-8")
        bad_res = api.post("/api/mcp/desktop-clients/cursor/install", json={"install_mode": "dmg"})
        assert bad_res.status_code == 400
        assert cursor_cfg.read_text(encoding="utf-8") == "{json invalide"

        # 5. Désinstallation Antigravity : supprime uniquement zlcompta et garde 'autre'
        un_res = api.delete("/api/mcp/desktop-clients/antigravity/install")
        assert un_res.status_code == 200, un_res.text
        assert un_res.json()["removed"] is True
        after = json.loads(ag_cfg.read_text(encoding="utf-8"))
        assert "zlcompta" not in after["mcpServers"]
        assert after["mcpServers"]["autre"] == {"command": "echo", "args": ["ok"]}

        # 6. Échec d'écriture (PermissionError) → HTTP 403 JSON + rollback de la clé auto-créée
        from app.mcp_server import desktop_install

        def _deny_write(path, data):
            raise PermissionError(f"Impossible d'écrire dans {path} (Permission denied).")

        monkeypatch.setattr(desktop_install, "_write_json_config_safely", _deny_write)
        tokens_count_before = len(api.get("/api/mcp/tokens").json())
        perm_res = api.post("/api/mcp/desktop-clients/gemini_cli/install", json={"install_mode": "dmg"})
        assert perm_res.status_code == 403
        assert "Impossible d'écrire" in perm_res.json()["detail"]
        assert len(api.get("/api/mcp/tokens").json()) == tokens_count_before
