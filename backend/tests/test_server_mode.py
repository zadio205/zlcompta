"""Mode serveur cabinet : vrai serveur HTTPS lancé à part, avec son propre dossier de données."""
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from helpers import random_siren

BACKEND = Path(__file__).resolve().parents[1]
ADMIN = {"username": "marie.ec", "password": "correct cheval pile agrafe"}


class Server:
    def __init__(self, data_dir: Path, static_dir: Path):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.data_dir = data_dir
        self.url = f"https://localhost:{self.port}"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("ZLCOMPTA_")}
        self.env.update(ZLCOMPTA_DATA_DIR=str(data_dir), ZLCOMPTA_STATIC_DIR=str(static_dir), ZLCOMPTA_SEED_DEMO="0")
        self.proc = None

    def start(self):
        self.log = open(self.data_dir / "stdout.log", "ab")
        self.proc = subprocess.Popen(
            [sys.executable, "server_entry.py", "server", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=BACKEND, env=self.env, stdout=self.log, stderr=subprocess.STDOUT,
        )
        for _ in range(300):
            try:
                self.tls = ssl.create_default_context(cafile=str(self.data_dir / "tls" / "serveur.crt"))
                if httpx.get(f"{self.url}/api/health", verify=self.tls).status_code == 200:
                    return
            except (OSError, httpx.TransportError):
                pass
            assert self.proc.poll() is None, (self.data_dir / "stdout.log").read_text()
            time.sleep(0.1)
        raise AssertionError("Le serveur n'a pas démarré")

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=15)
        self.log.close()

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.url, verify=self.tls, timeout=60)

    def login(self, username, password) -> httpx.Client:
        c = self.client()
        r = c.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return c

    def admin(self) -> httpx.Client:
        return self.login(**ADMIN)

    def collaborator(self, username, full_name="Lucas Bernard", all_dossiers=True) -> httpx.Client:
        with closing(self.admin()) as a:
            r = a.post("/api/auth/users", json={"username": username, "full_name": full_name, "all_dossiers": all_dossiers})
            assert r.status_code == 200, r.text
        temporary = r.json()["temporary_password"]
        c = self.login(username, temporary)
        assert c.get("/api/companies").json()["code"] == "password_change_required"
        assert c.post("/api/auth/password", json={"current_password": temporary, "new_password": "un nouveau secret"}).status_code == 200
        return c


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    static = tmp_path_factory.mktemp("static")
    (static / "index.html").write_text("<html>ZLCompta</html>")
    srv = Server(tmp_path_factory.mktemp("data"), static)
    srv.start()
    yield srv
    srv.stop()


@pytest.fixture(scope="module", autouse=True)
def first_admin(server):
    """Premier démarrage : le code affiché par le serveur est exigé, et ne sert qu'une fois."""
    code_file = server.data_dir / "code-premier-demarrage.txt"
    code = code_file.read_text().strip()
    body = {**ADMIN, "full_name": "Marie Dœuff", "email": "marie@example.fr"}
    with server.client() as c:
        assert c.get("/api/auth/status").json()["setup_required"] is True
        assert c.post("/api/auth/setup", json={**body, "code": "faux"}).status_code == 403
        assert c.post("/api/auth/setup", json={**body, "code": code, "password": "court"}).status_code == 400
        r = c.post("/api/auth/setup", json={**body, "code": code})
        assert r.status_code == 200, r.text
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
        assert c.get("/api/auth/status").json()["user"]["full_name"] == "Marie Dœuff"
        assert c.post("/api/auth/setup", json={**body, "code": code, "username": "pirate"}).status_code == 409
    assert not code_file.exists()


@pytest.fixture(scope="module")
def dossier(server, first_admin):
    with closing(server.admin()) as c:
        c.post("/api/system/seed-demo").raise_for_status()
        company = c.get("/api/companies").json()[0]
    fy = next(f for f in company["fiscal_years"] if f["millesime"] == 2025)
    return company["id"], fy["id"]


def test_every_api_route_requires_a_session(server):
    with server.client() as c:
        assert c.get("/").status_code == 200
        assert c.get("/openapi.json").status_code == 401
    with closing(server.admin()) as a:
        spec = a.get("/openapi.json").json()
    public = {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/api/auth/logout"}
    checked = 0
    with server.client() as c:
        for path, methods in spec["paths"].items():
            if path in public:
                continue
            for method in methods:
                r = c.request(method.upper(), re.sub(r"\{[^}]+\}", "1", path))
                # Webhook EDI : signé, et désactivé tant qu'aucun secret n'est configuré
                assert r.status_code == (503 if path == "/api/edi/webhook" else 401), f"{method} {path} -> {r.status_code}"
                checked += 1
    assert checked > 150


def test_collaborator_rights_and_identity(server, dossier):
    company_id, fy_id = dossier
    c = server.collaborator("lucas.col")
    assert c.get("/api/companies").status_code == 200
    for method, path in [
        ("GET", "/api/system/backup/download"), ("POST", "/api/system/reset"), ("GET", "/api/mcp/tokens"),
        ("POST", "/api/mcp/tokens"), ("GET", "/api/auth/users"), ("POST", "/api/users"),
        ("PUT", "/api/ai/config"), ("PUT", "/api/edi-edificas/config"),
        ("PUT", "/api/acd/connection"), ("GET", "/api/acd/dossiers"), ("PUT", "/api/companies/1/acd/link"),
    ]:
        assert c.request(method, path).status_code == 403, path

    cycles = c.get(f"/api/companies/{company_id}/v3/revision", params={"fiscal_year_id": fy_id}).json()["cycles"]
    url = f"/api/companies/{company_id}/v3/revision/cycles/{cycles[0]['id']}"
    assert c.patch(url, json={"status": "VALIDE_EC"}).status_code == 403
    assert c.patch(url, json={"status": "REVISE"}).status_code == 200

    # Se prétendre expert-comptable dans les en-têtes ne donne aucun droit.
    fake = {"X-ZL-Role": "EXPERT_COMPTABLE", "X-ZL-Actor": "Marie"}
    r = c.post(f"/api/companies/{company_id}/fiscal-years/{fy_id}/close", json={}, headers=fake)
    assert r.status_code == 403, r.text

    me = c.get("/api/auth/status").json()["user"]
    r = c.put(f"/api/users/{me['id']}", json={"full_name": "Marie", "role": "EXPERT_COMPTABLE", "email": "l@example.fr"})
    assert (r.json()["full_name"], r.json()["role"], r.json()["email"]) == ("Lucas Bernard", "COLLABORATEUR", "l@example.fr")
    assert c.put("/api/users/1", json={"email": "x"}).status_code == 403

    entry = _entry(fy_id, 10, validate=True)
    with closing(server.admin()) as a:
        a.patch(f"/api/auth/users/{me['id']}", json={"can_validate": True}).raise_for_status()
    c.post(f"/api/companies/{company_id}/entries", json=entry, headers=fake).raise_for_status()
    block = c.get(f"/api/companies/{company_id}/paf-chain").json()["blocks"][0]
    assert (block["actor_name"], block["actor_role"]) == ("Lucas Bernard", "COLLABORATEUR")


def test_validation_right_is_given_account_by_account(server, dossier):
    """Sans ce droit, un collaborateur prépare des brouillards ; rien de définitif ne part de son compte."""
    company_id, fy_id = dossier
    root = f"/api/companies/{company_id}"
    c = server.collaborator("zoe.col", "Zoé")
    me = c.get("/api/auth/status").json()["user"]
    assert me["can_validate"] is False
    created = c.post(f"{root}/entries", json=_entry(fy_id, 12, validate=True)).json()
    assert created["status"] == "OUVERTE"  # saisie gardée, non validée
    lock = {"fiscal_year_id": fy_id, "period_code": "M02", "exigibilite": "DEBITS"}
    refused = [
        c.post(f"{root}/entries/{created['id']}/validate"),
        c.post(f"{root}/entries/validate-batch", json={"entry_ids": [created["id"]]}),
        c.post(f"{root}/v3/revision/tva/lock-period", json=lock),
        c.post(f"{root}/fiscal-years/{fy_id}/close", json={}),
        c.patch(f"/api/auth/users/{me['id']}", json={"can_validate": True}),
    ]
    assert [r.status_code for r in refused] == [403] * 5, [r.text for r in refused]
    assert next(e for e in c.get(f"{root}/entries?fiscal_year_id={fy_id}").json() if e["id"] == created["id"])["status"] == "OUVERTE"

    with closing(server.admin()) as a:
        assert a.get("/api/auth/status").json()["user"]["can_validate"] is True
        assert a.patch(f"/api/auth/users/{me['id']}", json={"can_validate": True}).json()["can_validate"] is True
    assert c.get("/api/auth/status").json()["user"]["can_validate"] is True  # sans se reconnecter
    assert c.post(f"{root}/entries/{created['id']}/validate").json()["status"] == "VALIDE"
    assert c.post(f"{root}/v3/revision/tva/lock-period", json=lock).status_code == 200


def test_collaborator_sees_only_assigned_files(server, dossier):
    company_id, fy_id = dossier
    url = f"/api/companies/{company_id}/entries?fiscal_year_id={fy_id}"
    c = server.collaborator("nina.col", "Nina", all_dossiers=False)
    assert c.get("/api/companies").json() == [] and c.get(url).status_code == 403
    with closing(server.admin()) as a:
        nina = next(u for u in a.get("/api/auth/users").json() if u["username"] == "nina.col")
        assert a.patch(f"/api/auth/users/{nina['id']}", json={"company_ids": [999999]}).status_code == 404
        r = a.patch(f"/api/auth/users/{nina['id']}", json={"company_ids": [company_id]})
        assert (r.json()["all_dossiers"], r.json()["company_ids"]) == (False, [company_id])
    assert [x["id"] for x in c.get("/api/companies").json()] == [company_id]  # sans se reconnecter
    assert c.get(url).status_code == 200


def test_edi_login_is_hidden_from_collaborators(server):
    with closing(server.admin()) as a:
        r = a.put("/api/edi-edificas/config", json={"partner": "JEDECLARE", "login": "cabinet-edi", "password": "secret"})
        assert r.status_code == 200, r.text
        assert a.get("/api/edi-edificas/config").json()["login"] == "cabinet-edi"
    seen = server.collaborator("edi.col", "Eddy").get("/api/edi-edificas/config")
    assert seen.status_code == 200 and "cabinet-edi" not in seen.text


def _entry(fy_id, amount, validate=False):
    return {
        "fiscal_year_id": fy_id, "journal_code": "OD", "ecriture_date": "2025-06-15", "piece_ref": f"T{amount}",
        "label": "Test simultané", "validate_immediately": validate,
        "lines": [
            {"account_num": "606400", "line_label": "Test", "debit": amount, "credit": 0},
            {"account_num": "401000", "line_label": "Test", "debit": 0, "credit": amount},
        ],
    }


def test_simultaneous_entries_keep_unique_numbers_and_intact_paf(server, dossier):
    company_id, fy_id = dossier
    clients = [server.admin() for _ in range(8)]

    def post(i):
        r = clients[i % 8].post(f"/api/companies/{company_id}/entries", json=_entry(fy_id, 100 + i, validate=True))
        assert r.status_code == 200, r.text
        return r.json()["ecriture_num"]

    with ThreadPoolExecutor(8) as pool:
        numbers = list(pool.map(post, range(64)))
    assert len(set(numbers)) == 64
    paf = clients[0].get(f"/api/companies/{company_id}/paf-chain").json()
    assert paf["is_intact"], paf["anomalies"]


def test_login_is_rate_limited_and_cross_site_refused(server):
    with server.client() as c:
        bad = {"username": "inconnu", "password": "x"}
        assert [c.post("/api/auth/login", json=bad).status_code for _ in range(6)] == [401] * 5 + [429]
        assert c.post("/api/auth/login", json=ADMIN, headers={"Origin": "https://pirate.example"}).status_code == 403
        assert c.post("/api/auth/login", json=ADMIN, headers={"Origin": server.url}).status_code == 200


def test_account_management(server):
    c = server.collaborator("paul.col", "Paul")
    with closing(server.admin()) as a:
        accounts = {u["username"]: u for u in a.get("/api/auth/users").json()}
        me, paul = accounts[ADMIN["username"]], accounts["paul.col"]
        assert a.patch(f"/api/auth/users/{me['id']}", json={"is_active": False}).status_code == 400
        assert a.patch(f"/api/auth/users/{me['id']}", json={"role": "COLLABORATEUR"}).status_code == 400
        assert a.patch(f"/api/auth/users/{paul['id']}", json={"is_active": False}).status_code == 200
        assert c.get("/api/companies").status_code == 401
        assert a.patch(f"/api/auth/users/{paul['id']}", json={"is_active": True}).status_code == 200
        temporary = a.post(f"/api/auth/users/{paul['id']}/reset-password").json()["temporary_password"]
    server.login("paul.col", temporary)


def test_password_recovery_from_the_server_console(server):
    server.collaborator("anne.col", "Anne")
    out = subprocess.run(
        [sys.executable, "server_entry.py", "server", "reset-password", "anne.col"],
        cwd=BACKEND, env=server.env, capture_output=True, text=True, check=True,
    ).stdout
    server.login("anne.col", out.strip().rsplit(" ", 1)[1])


def test_restoring_a_desktop_backup_keeps_server_accounts(server, dossier, tmp_path):
    """Passage du poste au serveur : la sauvegarde du poste n'a ni mots de passe ni tables de connexion."""
    with closing(server.admin()) as a:
        desktop = tmp_path / "poste.db"
        desktop.write_bytes(a.get("/api/system/backup/download", params={"format": "db"}).content)
        conn = sqlite3.connect(desktop)
        conn.executescript("DROP TABLE web_sessions; DROP TABLE user_credentials; DELETE FROM local_users WHERE username='marie.ec';")
        conn.close()
        r = a.post("/api/system/backup/restore", files={"file": ("poste.db", desktop.read_bytes())})
        assert r.status_code == 200, r.text
        assert r.json()["companies_count"] >= 1
        r_after = a.get("/api/companies")
        assert r_after.status_code == 401, f"status={r_after.status_code} body={r_after.text}"  # chacun se reconnecte
    with closing(server.admin()) as a:
        assert a.get("/api/companies").json()
        assert a.get("/api/auth/status").json()["setup_required"] is False


def test_restore_and_reset_keep_other_processes_on_the_live_database(server, dossier):
    """Le serveur MCP garde la base ouverte dans un autre processus : ses écritures doivent rester visibles."""
    count = "SELECT count(*) FROM companies"
    with closing(sqlite3.connect(server.data_dir / "zlcompta.db", timeout=15)) as other:
        before = other.execute(count).fetchone()[0]
        with closing(server.admin()) as a:
            backup = a.get("/api/system/backup/download").content
            assert a.post("/api/system/reset").status_code == 200
        assert other.execute(count).fetchone()[0] == 0
        with closing(server.admin()) as a:
            assert a.post("/api/system/backup/restore", files={"file": ("b.zip", backup)}).status_code == 200
        assert other.execute(count).fetchone()[0] == before
        other.execute("UPDATE companies SET name = 'Écrit par le MCP' WHERE id = ?", (dossier[0],))
        other.commit()
        assert other.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with closing(server.admin()) as a:
        assert "Écrit par le MCP" in [c["name"] for c in a.get("/api/companies").json()]


def test_daily_backup_and_restart(server):
    cert = (server.data_dir / "tls" / "serveur.crt").read_bytes()
    with closing(server.admin()) as a:
        server.stop()
        server.start()
        assert a.get("/api/companies").status_code == 200  # la session survit au redémarrage
    assert (server.data_dir / "tls" / "serveur.crt").read_bytes() == cert
    # Base remplie : la sauvegarde du jour part au démarrage
    for _ in range(100):
        if list((server.data_dir / "backups").glob("zlcompta-auto-*.zip")):
            break
        time.sleep(0.1)
    else:
        raise AssertionError("Aucune sauvegarde automatique")


def test_signed_bank_and_edi_notifications_pass_without_a_session(server, dossier):
    """Les partenaires n'ont pas de compte : la signature suffit, et elle seule."""
    import json

    from app.services.banking import compute_powens_hmac

    cid, _ = dossier
    with closing(server.admin()) as a:
        conn = a.post(f"/api/companies/{cid}/banking/connections", json={"provider": "POWENS", "mode": "LIVE", "bank_name": "B", "iban": "FR76"}).json()
    path = f"/api/companies/{cid}/banking/webhooks/powens"
    body = json.dumps({"transactions": [{"id": 1, "date": "2025-10-09", "original_wording": "VIR", "value": 5.0, "coming": False}]}).encode()
    day = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    good = {"BI-Signature": compute_powens_hmac("POST", path, day, body, conn["webhook_secret"]), "BI-Signature-Date": day}
    with closing(server.client()) as c:
        accepted = c.post(path, content=body, headers=good)
        assert accepted.status_code == 200 and accepted.json()["inserted"] == 1, accepted.text
        assert "HMAC" in c.post(path, content=body, headers={**good, "BI-Signature": "faux"}).json()["detail"]
        # Sans secret configuré, le webhook EDI répond qu'il est désactivé ; aucune autre route ne s'ouvre
        assert c.post("/api/edi/webhook", content=b"{}").status_code == 503
        assert c.get(path).status_code == 401 and c.post(f"/api/companies/{cid}/banking/rules", json={}).status_code == 401


def test_only_the_accountant_archives_or_deletes_a_dossier(server):
    with closing(server.admin()) as a:
        c = a.post("/api/companies", json={"name": "À archiver", "siren": random_siren(), "siret": "", "initial_millesime": 2025}).json()
        url, delete = f"/api/companies/{c['id']}", {"confirm_siren": c["siren"], "accept_retention": True}
        with closing(server.collaborator("leo.col", "Léo")) as leo:
            assert leo.post(f"{url}/archive").status_code == 403
            assert a.post(f"{url}/archive").status_code == 200
            assert leo.post(f"{url}/unarchive").status_code == leo.request("DELETE", url, json=delete).status_code == 403
            assert leo.get(url).status_code == 200 and leo.put(url, json={"name": "X"}).status_code == 409
        assert a.request("DELETE", url, json=delete).status_code == 200
        assert a.get(url).status_code == 404
