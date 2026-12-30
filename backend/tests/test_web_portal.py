"""Portail web sur invitation : vrai portail, un vrai processus par cabinet, plusieurs navigateurs."""
import base64
import hashlib
import json
import os
import re
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from contextlib import closing
from email import message_from_bytes, policy
from pathlib import Path

import cbor2
import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from app.access_code import encode
from app.portal.registry import Registry
from helpers import new_company, random_siren

BACKEND = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="le portail utilise des sockets Unix")


PIN = "402917"


class Mailbox:
    """Serveur SMTP minimal : garde chaque message reçu."""

    def __init__(self):
        self.messages: list = []
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            connection, _ = self._server.accept()
            with connection, connection.makefile("rwb") as f:
                def say(line):
                    f.write(line + b"\r\n")
                    f.flush()
                say(b"220 essai")
                while line := f.readline():
                    verb = line[:4].upper()
                    if verb == b"DATA":
                        say(b"354 ok")
                        raw = b""
                        while (part := f.readline()) != b".\r\n":
                            raw += part
                        self.messages.append(message_from_bytes(raw, policy=policy.default))
                    say(b"221 fin" if verb == b"QUIT" else b"250 ok")
                    if verb == b"QUIT":
                        break

    def last_code(self) -> str:
        return re.search(r"activation : (\d{6})", self.messages[-1].get_content())[1]


def unlock(c, pin=PIN):
    return c.post("/api/auth/appareil/deverrouiller", json={"pin": pin})


class Portal:
    def __init__(self, data_dir: Path, static_dir: Path):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.data_dir = data_dir
        self.url = f"http://localhost:{self.port}"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("ZLCOMPTA_")}
        self.mail = Mailbox()
        self.env.update(
            ZLCOMPTA_SMTP_HOST="127.0.0.1", ZLCOMPTA_SMTP_PORT=str(self.mail.port), ZLCOMPTA_MAIL_FROM="acces@exemple.fr",
        )
        self.env.update(ZLCOMPTA_DATA_DIR=str(data_dir), ZLCOMPTA_STATIC_DIR=str(static_dir), ZLCOMPTA_SITE=self.url)

    def start(self):
        self.log = open(self.data_dir / "stdout.log", "ab")
        self.proc = subprocess.Popen(
            [sys.executable, "server_entry.py", "portail", "--host", "127.0.0.1", "--port", str(self.port), "--behind-proxy"],
            cwd=BACKEND, env=self.env, stdout=self.log, stderr=subprocess.STDOUT,
        )
        for _ in range(300):
            try:
                if httpx.get(f"{self.url}/api/health").status_code == 200:
                    return
            except httpx.TransportError:
                pass
            assert self.proc.poll() is None, (self.data_dir / "stdout.log").read_text()
            time.sleep(0.1)
        raise AssertionError("Le portail n'a pas démarré")

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=60)
        self.log.close()

    def browser(self) -> httpx.Client:
        return httpx.Client(base_url=self.url, timeout=120)

    def owner_link(self) -> tuple[str, str]:
        out = subprocess.run(
            [sys.executable, "server_entry.py", "portail", "lien-proprietaire", "Zoé Propriétaire"],
            cwd=BACKEND, env=self.env, capture_output=True, text=True, check=True,
        ).stdout
        return re.search(r"/#invitation=(\S+)", out)[1], re.search(r"ouverture du lien : (\d{6})", out)[1]

    def open_link(self, token: str, code: str = "") -> tuple[httpx.Client, dict]:
        """Parcours complet : lien, code personnel, code d'activation lu dans la boîte aux lettres."""
        c = self.browser()
        c.post("/portail/api/entrer", json={"space": token.split(".")[0]}).raise_for_status()
        if not code:
            assert c.post("/api/auth/invitation/code", json={"token": token}).json()["by_mail"] is True
            code = self.mail.last_code()
        r = c.post("/api/auth/invitation/activer", json={"token": token, "code": code, "pin": PIN})
        assert r.status_code == 200, r.text
        return c, r.json()


@pytest.fixture(scope="module")
def portal(tmp_path_factory):
    static = tmp_path_factory.mktemp("static")
    (static / "index.html").write_text("<html>ZLCompta</html>")
    p = Portal(tmp_path_factory.mktemp("data"), static)
    p.start()
    yield p
    p.stop()


@pytest.fixture(scope="module")
def owner(portal):
    c, body = portal.open_link(*portal.owner_link())
    assert body["recovery_code"]
    return c


def add_cabinet(portal, owner, name):
    r = owner.post("/portail/api/cabinets", json={"name": name, "contact_name": f"EC de {name}", "email": "ec@example.fr"})
    assert r.status_code == 200, r.text
    c, body = portal.open_link(r.json()["invitation"]["token"])
    c.slug, c.recovery, c.first_token = r.json()["slug"], body["recovery_code"], r.json()["invitation"]["token"]
    return c


@pytest.fixture(scope="module")
def alpha(portal, owner):
    c = add_cabinet(portal, owner, "Cabinet Alpha")
    c.dossier = new_dossier(c, "Client secret d'Alpha")
    return c


@pytest.fixture(scope="module")
def beta(portal, owner):
    return add_cabinet(portal, owner, "Cabinet Beta")


def new_dossier(c, name):
    r = c.post("/api/companies", json={"name": name, "siren": random_siren(), "siret": "", "initial_millesime": 2025})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def add_person(c, name, role="COLLABORATEUR", **rights) -> dict:
    r = c.post("/api/auth/users", json={"full_name": name, "role": role, "email": "personne@exemple.fr", **rights})
    assert r.status_code == 200, r.text
    return r.json()


def test_nothing_opens_without_an_invitation(portal, owner):
    with portal.browser() as c:
        assert c.get("/").status_code == 200
        status = c.get("/api/auth/status").json()
        assert status["by_invitation"] is True and status["user"] is None
        assert c.get("/api/companies").status_code == 401
        assert c.get("/portail/api/cabinets").status_code == 403
        assert c.post("/portail/api/entrer", json={"space": "inconnu"}).status_code == 404
        c.post("/portail/api/entrer", json={"space": "demo"}).raise_for_status()
        # Pas de page de connexion : les adresses à mot de passe n'existent pas
        for path, body in [("login", {"username": "a", "password": "b"}), ("setup", {"code": "a", "username": "abc", "full_name": "A", "password": "x" * 12})]:
            assert c.post(f"/api/auth/{path}", json=body).status_code == 404
        assert c.get("/api/companies").status_code == 401
        assert c.post("/api/auth/invitation/activer", json={"token": "demo.faux", "code": "123456", "pin": PIN}).status_code == 403


def test_a_link_works_once(portal, alpha):
    link = add_person(alpha, "Lucas Bernard")["invitation"]["token"]
    with portal.browser() as c:
        c.post("/portail/api/entrer", json={"space": alpha.slug}).raise_for_status()
        # L'aperçu automatique d'une messagerie ne consomme pas le lien
        for _ in range(2):
            assert c.post("/api/auth/invitation/apercu", json={"token": link}).json()["full_name"] == "Lucas Bernard"
    lucas, body = portal.open_link(link)
    assert body["recovery_code"] is None and lucas.get("/api/companies").json() == []
    with portal.browser() as thief:
        thief.post("/portail/api/entrer", json={"space": alpha.slug}).raise_for_status()
        assert thief.post("/api/auth/invitation/code", json={"token": link}).status_code == 403
        assert thief.get("/api/companies").status_code == 401


def test_a_new_link_replaces_the_previous_one(portal, alpha):
    person = add_person(alpha, "Nina Petit")
    second = alpha.post(f"/api/auth/users/{person['id']}/invitation").json()["invitation"]["token"]
    with portal.browser() as c:
        c.post("/portail/api/entrer", json={"space": alpha.slug}).raise_for_status()
        assert c.post("/api/auth/invitation/code", json={"token": person["invitation"]["token"]}).status_code == 403
    portal.open_link(second)


def test_an_expired_link_is_refused(portal, alpha):
    link = add_person(alpha, "Trop Tard")["invitation"]["token"]
    digest = hashlib.sha256(link.split(".")[1].encode()).hexdigest()
    with closing(sqlite3.connect(portal.data_dir / "cabinets" / alpha.slug / "zlcompta.db", timeout=15)) as db, db:
        assert db.execute("UPDATE web_invitations SET expires_at = '2020-01-01 00:00:00.000000' WHERE token_hash = ?", (digest,)).rowcount == 1
    with portal.browser() as c:
        c.post("/portail/api/entrer", json={"space": alpha.slug}).raise_for_status()
        assert c.post("/api/auth/invitation/code", json={"token": link}).status_code == 403


def test_a_known_device_reopens_without_any_login(portal, alpha):
    lucas, _ = portal.open_link(add_person(alpha, "Appareil Connu")["invitation"]["token"])
    lucas.cookies.delete(f"zlc_session_{alpha.slug}")
    assert lucas.get("/api/companies").status_code == 401
    assert lucas.post("/api/auth/appareil/ouvrir").json() == {"full_name": "Appareil Connu", "passkey": None}
    assert lucas.get("/api/companies").status_code == 401  # reconnu, mais le code personnel reste demandé
    assert unlock(lucas).status_code == 200
    assert lucas.get("/api/companies").status_code == 200
    lucas.post("/api/auth/appareil/oublier").raise_for_status()
    assert lucas.post("/api/auth/appareil/ouvrir").status_code == 401


def test_the_link_is_mailed_and_useless_without_the_mailbox(portal, alpha):
    link = add_person(alpha, "Par Courrier", email="courrier@exemple.fr")["invitation"]
    assert link["sent"] is True and link["activation_code"] is None
    mail = portal.mail.messages[-1]
    assert mail["To"] == "courrier@exemple.fr" and f"{portal.url}/#invitation={link['token']}" in mail.get_content()
    assert alpha.post("/api/auth/users", json={"full_name": "Sans Adresse"}).status_code == 400
    assert "Sans Adresse" not in alpha.get("/api/auth/users").text
    with portal.browser() as c:
        c.post("/portail/api/entrer", json={"space": alpha.slug}).raise_for_status()
        def activate(code, pin=PIN):
            return c.post("/api/auth/invitation/activer", json={"token": link["token"], "code": code, "pin": pin})
        assert activate("123456").status_code == 403  # aucun code demandé
        sent = c.post("/api/auth/invitation/code", json={"token": link["token"]}).json()
        assert sent["email"] == "c•••@exemple.fr"
        good = portal.mail.last_code()
        assert good not in portal.mail.messages[-2].get_content()
        for weak in ("12345", "111111", "123456", "987654", "abcdef"):
            assert activate(good, weak).status_code == 400
        wrong = f"{(int(good) + 1) % 10**6:06d}"
        assert [activate(wrong).status_code for _ in range(5)] == [403] * 5
        assert activate(good).status_code == 403  # trop d'essais : même le bon code ne passe plus
        assert c.post("/api/auth/invitation/code", json={"token": link["token"]}).status_code == 200
        assert activate(portal.mail.last_code()).status_code == 200


def test_a_wrong_personal_code_ends_up_forgetting_the_device(portal, alpha):
    c, _ = portal.open_link(add_person(alpha, "Code Oublié")["invitation"]["token"])
    c.post("/api/auth/logout").raise_for_status()
    assert [unlock(c, "000111").status_code for _ in range(4)] == [403] * 4
    assert unlock(c).status_code == 200  # un essai réussi remet le compteur à zéro
    c.post("/api/auth/logout").raise_for_status()
    assert [unlock(c, "000111").status_code for _ in range(5)] == [403] * 4 + [401]
    assert unlock(c).status_code == 401 and c.post("/api/auth/appareil/ouvrir").status_code == 401


def test_only_the_accountant_invites_and_each_one_keeps_to_their_files(portal, alpha):
    other = new_dossier(alpha, "Autre client d'Alpha")
    collaborator, _ = portal.open_link(add_person(alpha, "Collaboratrice", company_ids=[alpha.dossier])["invitation"]["token"])
    client, _ = portal.open_link(add_person(alpha, "Client Final", role="DIRIGEANT", company_ids=[alpha.dossier])["invitation"]["token"])
    for c in (collaborator, client):
        assert c.post("/api/auth/users", json={"full_name": "Intrus", "email": "i@exemple.fr"}).status_code == 403
        assert c.post("/api/auth/users/1/invitation").status_code == 403
        assert c.get("/api/auth/users").status_code == 403
        assert c.post("/api/auth/code-de-secours").status_code == 403
        assert c.get("/portail/api/cabinets").status_code == 403
    assert [x["id"] for x in collaborator.get("/api/companies").json()] == [alpha.dossier]
    assert collaborator.get(f"/api/companies/{other}").status_code == 403
    assert client.get("/api/companies").status_code == 403
    assert [x["id"] for x in client.get("/api/espace-client/dossiers").json()] == [alpha.dossier]


def test_cabinets_never_see_each_other(portal, alpha, beta):
    assert beta.get("/api/companies").json() == []
    names = {u["full_name"] for u in beta.get("/api/auth/users").json()}
    assert names == {"EC de Cabinet Beta"}
    # Les cookies d'Alpha présentés à Beta, même renommés, n'ouvrent rien
    with portal.browser() as c:
        for kind in ("session", "appareil"):
            c.cookies.set(f"zlc_{kind}_{beta.slug}", alpha.cookies[f"zlc_{kind}_{alpha.slug}"])
        c.cookies.set("zlc_espace", beta.slug)
        assert c.get("/api/companies").status_code == 401
        assert c.post("/api/auth/appareil/ouvrir").status_code == 401
        # Un lien d'Alpha ne vaut rien chez Beta
        link = add_person(alpha, "Mauvaise Porte")["invitation"]["token"]
        assert c.post("/api/auth/invitation/code", json={"token": link}).status_code == 403
    folders = {p.name for p in (portal.data_dir / "cabinets").iterdir()}
    assert {alpha.slug, beta.slug, "demo"} <= folders


def test_the_owner_sees_people_but_no_file(portal, owner, alpha, beta):
    listing = owner.get("/portail/api/cabinets")
    assert {c["name"] for c in listing.json()} >= {"Cabinet Alpha", "Cabinet Beta"}
    row = next(c for c in listing.json() if c["slug"] == alpha.slug)
    assert {"full_name", "role", "is_active", "last_seen_at"} == set(row["users"][0])
    assert "Client secret d'Alpha" not in listing.text
    # La démonstration seulement : ni lien pour entrer dans un cabinet actif, ni passage par l'adresse interne
    assert "Client secret d'Alpha" not in owner.get("/api/companies").text and len(owner.get("/api/companies").json()) == 2
    r = owner.post(f"/portail/api/cabinets/{alpha.slug}/invitation", json={"contact_name": "Moi"})
    assert r.status_code == 409 and "invitation" not in r.json()
    owner.cookies.set("zlc_espace", alpha.slug)
    assert owner.get("/api/companies").status_code == 401
    owner.cookies.set("zlc_espace", "demo")
    for path in ("/api/interne/utilisateurs", "/api//interne/utilisateurs", "/api/%69nterne/utilisateurs", "/api/x/../interne/utilisateurs"):
        assert owner.get(path, headers={"X-ZL-Portail": "x"}).status_code in (401, 404), path


def test_cabinet_accountants_do_not_manage_other_cabinets(alpha, owner):
    assert alpha.get("/portail/api/cabinets").status_code == 403
    assert alpha.post("/portail/api/cabinets", json={"name": "X", "contact_name": "Y"}).status_code == 403
    # Et le propriétaire ne crée pas par erreur un second propriétaire
    assert owner.post("/api/auth/users", json={"full_name": "Bis", "role": "EXPERT_COMPTABLE", "email": "b@exemple.fr"}).status_code == 400


def test_removed_devices_and_people_lose_access_at_once(portal, alpha):
    person = add_person(alpha, "Sur le Départ", all_dossiers=True)
    c, _ = portal.open_link(person["invitation"]["token"])
    row = next(u for u in alpha.get("/api/auth/users").json() if u["id"] == person["id"])
    assert len(row["devices"]) == 1 and row["invitation_expires_at"] is None
    alpha.delete(f"/api/auth/users/{person['id']}/appareils/{row['devices'][0]['id']}").raise_for_status()
    assert c.get("/api/companies").status_code == 401 and c.post("/api/auth/appareil/ouvrir").status_code == 401

    c, _ = portal.open_link(alpha.post(f"/api/auth/users/{person['id']}/invitation").json()["invitation"]["token"])
    for active in (False, True):  # réactiver ne rend pas l'accès aux anciens appareils
        alpha.patch(f"/api/auth/users/{person['id']}", json={"is_active": active}).raise_for_status()
        assert c.get("/api/companies").status_code == 401 and c.post("/api/auth/appareil/ouvrir").status_code == 401
    me = next(u for u in alpha.get("/api/auth/users").json() if u["full_name"] == "EC de Cabinet Alpha")
    assert alpha.delete(f"/api/auth/users/{me['id']}/appareils/{me['devices'][0]['id']}").status_code == 400


def test_recovery_code_works_once(portal, beta):
    with portal.browser() as c:
        c.post("/portail/api/entrer", json={"space": beta.recovery.split(".")[0]}).raise_for_status()
        r = c.post("/api/auth/secours", json={"code": beta.recovery.upper().replace(beta.slug.upper(), beta.slug), "pin": PIN})
        assert r.status_code == 200, r.text
        assert r.json()["recovery_code"] not in (None, beta.recovery)
        assert c.get("/api/auth/users").status_code == 200
    with portal.browser() as c:
        c.post("/portail/api/entrer", json={"space": beta.slug}).raise_for_status()
        assert c.post("/api/auth/secours", json={"code": beta.recovery, "pin": PIN}).status_code == 403


class Authenticator:
    """Clé d'accès logicielle, comme celle d'un téléphone."""

    def __init__(self, origin):
        self.origin, self.key, self.id, self.count = origin, ec.generate_private_key(ec.SECP256R1()), os.urandom(32), 0

    @staticmethod
    def b64(raw):
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def _client_data(self, kind, challenge):
        return json.dumps({"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}).encode()

    def _auth_data(self, rp_id, flags):
        self.count += 1
        return hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count)

    def create(self, options):
        client = self._client_data("webauthn.create", options["challenge"])
        n = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})
        data = self._auth_data(options["rp"]["id"], 0x45) + bytes(16) + struct.pack(">H", len(self.id)) + self.id + cose
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": data})
        return self._out(clientDataJSON=client, attestationObject=attestation)

    def get(self, options, flags=0x05):
        client = self._client_data("webauthn.get", options["challenge"])
        data = self._auth_data(options["rpId"], flags)
        signature = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return self._out(clientDataJSON=client, authenticatorData=data, signature=signature)

    def _out(self, **parts):
        return {"id": self.b64(self.id), "rawId": self.b64(self.id), "type": "public-key", "response": {k: self.b64(v) for k, v in parts.items()}}


def test_a_protected_device_asks_for_its_passkey(portal, alpha):
    c, _ = portal.open_link(add_person(alpha, "Appareil Protégé", role="DIRIGEANT")["invitation"]["token"])
    key = Authenticator(portal.url)
    created = key.create(c.post("/api/auth/appareil/cle/options").json())
    assert c.post("/api/auth/appareil/cle", json={"credential": created}).status_code == 200
    assert c.post("/api/auth/appareil/cle", json={"credential": created}).status_code == 400  # défi déjà utilisé
    assert c.get("/api/auth/status").json()["device_protected"] is True
    c.post("/api/auth/logout").raise_for_status()

    def ask():
        r = c.post("/api/auth/appareil/ouvrir").json()
        assert c.get("/api/auth/status").json()["user"] is None
        return r["passkey"]

    present = lambda credential: c.post("/api/auth/appareil/deverrouiller", json={"credential": credential}).status_code  # noqa: E731
    stranger = Authenticator(portal.url)
    stranger.id = key.id
    assert present(stranger.get(ask())) == 403
    assert present(key.get(ask(), flags=0x01)) == 403  # présence sans empreinte ni code
    fake_site = Authenticator("https://pirate.example")
    fake_site.key, fake_site.id, fake_site.count = key.key, key.id, 50
    assert present(fake_site.get(ask())) == 403
    good = key.get(ask())
    assert present(good) == 200 and present(good) == 400
    assert c.get("/api/auth/status").json()["user"]["full_name"] == "Appareil Protégé"


def test_restoring_a_backup_never_reopens_a_removed_access(portal, alpha):
    gone = add_person(alpha, "Ancien Collègue", all_dossiers=True)
    c, _ = portal.open_link(gone["invitation"]["token"])
    kept, _ = portal.open_link(add_person(alpha, "Collègue Présent", all_dossiers=True)["invitation"]["token"])
    backup = alpha.get("/api/system/backup/download").content
    alpha.patch(f"/api/auth/users/{gone['id']}", json={"is_active": False}).raise_for_status()
    r = alpha.post("/api/system/backup/restore", files={"file": ("b.zip", backup)})
    assert r.status_code == 200, r.text
    assert c.post("/api/auth/appareil/ouvrir").status_code == 401
    for person in (alpha, kept):
        assert unlock(person).status_code == 200
        assert "Client secret d'Alpha" in person.get("/api/companies").text


def test_a_backup_cannot_read_another_cabinet(portal, alpha, beta, tmp_path):
    """Une base restaurée peut avoir été modifiée à la main : une pièce qui pointe hors du cabinet reste introuvable."""
    mine = new_dossier(beta, "Piège")
    fy = beta.get(f"/api/companies/{mine}").json()["fiscal_years"][0]["id"]
    up = beta.post(f"/api/companies/{mine}/v3/ged/upload", params={"fiscal_year_id": fy, "category": "JURIDIQUE"}, files={"file": ("a.txt", b"bonjour", "text/plain")})
    assert up.status_code == 200, up.text
    victim = portal.data_dir / "cabinets" / alpha.slug / "zlcompta.db"
    file = tmp_path / "b.db"
    file.write_bytes(beta.get("/api/system/backup/download", params={"format": "db"}).content)
    with closing(sqlite3.connect(file)) as db, db:
        doc = db.execute("SELECT id FROM ged_documents").fetchone()[0]
        db.execute("UPDATE ged_documents SET file_path = ?", (str(victim),))
    beta.post("/api/system/backup/restore", files={"file": ("b.db", file.read_bytes())}).raise_for_status()
    unlock(beta).raise_for_status()
    seen = [r for r in (beta.get(f"/api/companies/{mine}/v3/ged/{doc}/{what}") for what in ("file", "preview-info")) if r.status_code == 200]
    assert beta.get(f"/api/companies/{mine}/v3/ged/{doc}/file").status_code == 404
    assert all(b"SQLite format 3" not in r.content for r in seen)
    assert victim.is_file() and alpha.get("/api/companies").status_code == 200


def test_a_cabinet_cannot_reach_the_host_machine(beta, tmp_path):
    r = beta.put("/api/system/backup/external", json={"folder": str(tmp_path), "passphrase": "une longue phrase secrète"})
    assert r.status_code == 403 and not list(tmp_path.iterdir())
    assert beta.post("/api/mcp/tokens", json={"name": "x"}).status_code == 403


def test_private_addresses_are_refused_for_the_whole_process():
    code = (
        "import socket, httpx\nfrom app.outbound import refuse_private_addresses, _is_public\n"
        "s = socket.create_server(('127.0.0.1', 0)); port = s.getsockname()[1]\n"
        "socket.create_connection(('127.0.0.1', port)).close()\nrefuse_private_addresses()\n"
        "for host in ('127.0.0.1', 'localhost'):\n"
        "    try: httpx.get(f'http://{host}:{port}', trust_env=False, timeout=2); raise SystemExit('ouvert')\n"
        "    except httpx.ConnectError: pass\n"
        "assert [_is_public(a) for a in ('169.254.169.254', '10.0.0.1', '::1', '::ffff:127.0.0.1', 'fe80::1%eth0', '8.8.8.8')] == [False] * 5 + [True]\n"
    )
    subprocess.run([sys.executable, "-c", code], cwd=BACKEND, check=True)


def test_requests_from_another_site_are_refused(portal, owner):
    evil = {"Origin": "https://pirate.example"}
    assert owner.post("/portail/api/cabinets", json={"name": "X", "contact_name": "Y", "email": "y@exemple.fr"}, headers=evil).status_code == 403
    assert owner.post("/api/companies", json={}, headers=evil).status_code == 403


def test_a_cabinet_may_keep_its_data_at_home(portal, owner, tmp_path):
    """Hébergement au choix : son propre serveur n'envoie au portail que la liste des personnes."""
    r = owner.post("/portail/api/cabinets", json={"name": "Cabinet Delta", "contact_name": "Denis", "hosting": "CABINET"}).json()
    assert "invitation" not in r and not (portal.data_dir / "cabinets" / r["slug"]).exists()
    env = {**{k: v for k, v in portal.env.items() if "SMTP" not in k}, "ZLCOMPTA_DATA_DIR": str(tmp_path)}

    def server(*args):
        return subprocess.run([sys.executable, "server_entry.py", "server", *args], cwd=BACKEND, env=env, capture_output=True, text=True)

    assert "/#invitation=" in server("inviter", "Denis Delta").stdout
    assert server("rattacher", portal.url, "fausse-cle").returncode == 1
    assert server("rattacher", portal.url, r["attach_key"]).returncode == 0
    assert r["attach_key"] not in (tmp_path / ".portail.json").read_text()
    row = next(c for c in owner.get("/portail/api/cabinets").json() if c["slug"] == r["slug"])
    assert row["reported_at"] and [(u["full_name"], u["role"]) for u in row["users"]] == [("Denis Delta", "EXPERT_COMPTABLE")]
    # Le portail n'a rien à servir pour lui, et une clé remplacée ou suspendue ne vaut plus rien
    assert owner.post("/portail/api/entrer", json={"space": r["slug"]}).status_code == 404
    owner.post(f"/portail/api/cabinets/{r['slug']}/cle").raise_for_status()
    assert server("rattacher", portal.url, r["attach_key"]).returncode == 1


# --- Espace d'une TPE ou PME ---
@pytest.fixture(scope="module")
def business(portal, owner):
    r = owner.post("/portail/api/cabinets", json={"name": "Menuiserie Lafarge", "contact_name": "Paul Lafarge", "email": "paul@exemple.fr", "usage": "ENTREPRISE"})
    assert r.status_code == 200, r.text
    c, body = portal.open_link(r.json()["invitation"]["token"])
    c.slug, c.recovery = r.json()["slug"], body["recovery_code"]
    c.dossier = new_company(c, name="Menuiserie Lafarge")["id"]
    return c


def test_a_company_has_its_own_crm_on_the_web(business, alpha):
    assert business.get("/api/auth/status").json()["usage"] == business.get("/api/usage").json()["usage"] == "ENTREPRISE"
    root = f"/api/companies/{business.dossier}/entreprise"
    r = business.post(f"{root}/clients", json={"name": "Hôtel du Port", "address": "2 rue du Port", "postal_code": "69002", "city": "Lyon"})
    assert r.status_code == 200, r.text
    assert "Hôtel du Port" in business.get(f"{root}/clients").text
    # Une seule entreprise par espace, et la version ne se change pas, d'un côté comme de l'autre
    second = business.post("/api/companies", json={"name": "Bis", "siren": random_siren(), "siret": "", "initial_millesime": 2025})
    assert second.status_code == 409
    assert business.put("/api/usage", json={"usage": "CABINET"}).status_code == 403
    assert business.put("/api/usage", json={"usage": "ENTREPRISE"}).status_code == 200
    assert alpha.get("/api/usage").json()["usage"] == "CABINET"
    assert alpha.put("/api/usage", json={"usage": "ENTREPRISE"}).status_code == 403


def test_the_team_of_a_company_works_on_its_only_file(portal, business):
    assert business.post("/api/auth/users", json={"full_name": "Client", "role": "DIRIGEANT", "email": "c@exemple.fr"}).status_code == 400
    member, _ = portal.open_link(add_person(business, "Léa Atelier")["invitation"]["token"])  # aucun dossier à cocher
    assert [x["id"] for x in member.get("/api/companies").json()] == [business.dossier]
    assert member.get(f"/api/companies/{business.dossier}/entreprise/clients").status_code == 200
    for r in (member.get("/api/auth/users"), member.get("/api/system/backup/download")):
        assert r.status_code == 403 and "administrateur" in r.json()["detail"]
    # Une restauration ne lui retire pas l'accès : personne ne pourrait le lui rendre à l'écran
    backup = business.get("/api/system/backup/download").content
    r = business.post("/api/system/backup/restore", files={"file": ("sauvegarde.zip", backup, "application/zip")})
    assert r.status_code == 200, r.text
    assert unlock(member).status_code == 200 and unlock(business).status_code == 200
    assert len(member.get("/api/companies").json()) == 1 and business.get("/api/usage").json()["usage"] == "ENTREPRISE"


def test_companies_and_cabinets_never_see_each_other(portal, owner, business, alpha):
    with portal.browser() as c:
        for kind in ("session", "appareil"):
            c.cookies.set(f"zlc_{kind}_{alpha.slug}", business.cookies[f"zlc_{kind}_{business.slug}"])
        c.cookies.set("zlc_espace", alpha.slug)
        assert c.get("/api/companies").status_code == 401
    row = next(c for c in owner.get("/portail/api/cabinets").json() if c["slug"] == business.slug)
    assert row["usage"] == "ENTREPRISE" and "Hôtel du Port" not in str(row)


def test_a_company_space_is_always_on_the_portal(owner):
    r = owner.post("/portail/api/cabinets", json={"name": "X", "contact_name": "Y", "email": "y@exemple.fr", "usage": "ENTREPRISE", "hosting": "CABINET"})
    assert r.status_code == 400


def test_a_company_cannot_reach_the_network_of_the_host(business):
    """Le code d'un cabinet contient une adresse, choisie par celui qui l'écrit."""
    code = encode("https://127.0.0.1:9", "x" * 43, "")
    r = business.post(f"/api/companies/{business.dossier}/entreprise/comptable/code", json={"code": code})
    assert r.status_code == 502, r.text


def test_a_portal_from_before_keeps_its_cabinets(tmp_path):
    path = tmp_path / "portail.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE cabinets (slug TEXT PRIMARY KEY, name TEXT NOT NULL, contact_name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '', hosting TEXT NOT NULL, "
            "created_at TEXT NOT NULL, suspended_at TEXT, key_hash TEXT UNIQUE, people TEXT NOT NULL DEFAULT '[]', reported_at TEXT)"
        )
        db.execute("INSERT INTO cabinets (slug, name, contact_name, hosting, created_at) VALUES ('c1', 'Ancien', 'EC', 'PORTAIL', '2026-12-27')")
    for _ in range(2):
        assert Registry(path).get("c1")["usage"] == "CABINET"


def test_suspension_and_restart(portal, owner):
    c = add_cabinet(portal, owner, "Cabinet Gamma")
    new_dossier(c, "Dossier de Gamma")
    owner.post(f"/portail/api/cabinets/{c.slug}/suspendre").raise_for_status()
    assert c.get("/api/companies").status_code == 403 and c.get("/api/auth/status").json()["suspended"] is True
    owner.post(f"/portail/api/cabinets/{c.slug}/retablir").raise_for_status()
    assert "Dossier de Gamma" in c.get("/api/companies").text
    portal.stop()
    portal.start()
    assert "Dossier de Gamma" in c.get("/api/companies").text  # rien à refaire après un redémarrage
    assert not any(re.search(r"[A-Za-z0-9_-]{43}", str(v)) for row in owner.get("/portail/api/cabinets").json() for v in row.values())


def test_an_outage_is_reported_once_and_its_end_too(tmp_path):
    """Un cabinet dont la base est abîmée : le reste du site marche, et celui qui héberge l'apprend."""
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>ZLCompta</html>")
    data = tmp_path / "data"
    data.mkdir()
    slug = Registry(data / "portail.db").add("Cabinet Delta", "EC", "", "PORTAIL")["slug"]
    broken = data / "cabinets" / slug / "zlcompta.db"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"pas une base" * 1000)
    p = Portal(data, static)
    p.env.update(ZLCOMPTA_MAJ_EMAIL="hebergeur@exemple.fr", ZLCOMPTA_PANNE_ATTENTE="0")
    p.start()

    def wait_for(check):
        deadline = time.time() + 90
        while not check():
            assert time.time() < deadline, (data / "stdout.log").read_text()[-2000:]
            time.sleep(0.2)

    try:
        wait_for(lambda: p.mail.messages)
        state = httpx.get(f"{p.url}/portail/api/etat")
        assert (state.status_code, state.json()) == (503, {"status": "panne", "en_panne": 1})
        assert httpx.get(f"{p.url}/api/health").status_code == 200
        assert "Cabinet Delta" in p.mail.messages[0].get_content() and p.mail.messages[0]["To"] == "hebergeur@exemple.fr"
        broken.unlink()
        wait_for(lambda: len(p.mail.messages) == 2)
        assert "Fonctionne à nouveau : Cabinet Delta" in p.mail.messages[1].get_content()
        assert httpx.get(f"{p.url}/portail/api/etat").json() == {"status": "ok", "en_panne": 0}
    finally:
        p.stop()


def test_databases_are_copied_while_in_use(tmp_path):
    from app.portal import copy

    space = tmp_path / "cabinets" / "c1"
    space.mkdir(parents=True)
    (tmp_path / "cabinets" / "c2").mkdir()
    (tmp_path / "cabinets" / "c2" / "zlcompta.db").write_bytes(b"pas une base" * 100)
    for path in (tmp_path / "portail.db", space / "zlcompta.db"):
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE t (n)")
            db.commit()
    with closing(sqlite3.connect(space / "zlcompta.db")) as live:
        live.execute("PRAGMA journal_mode = WAL")
        live.execute("INSERT INTO t VALUES (1)")
        live.commit()  # encore dans le journal, pas dans le fichier
        live.execute("INSERT INTO t VALUES (2)")
        assert copy.take(tmp_path) == 1  # c2 est abîmée : signalée, et les autres sont copiées
        live.rollback()
    assert copy.check(tmp_path) == 1
    (tmp_path / ".copie" / "cabinets" / "c2" / "zlcompta.db").unlink()
    assert copy.check(tmp_path) == 0
    (space / "zlcompta.db").unlink()
    copy.put_back(tmp_path)
    with closing(sqlite3.connect(space / "zlcompta.db")) as db:
        assert db.execute("SELECT n FROM t").fetchall() == [(1,)]
    assert not (tmp_path / ".copie").exists()
