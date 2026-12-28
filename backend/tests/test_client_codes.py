"""Accès par code entre deux applications installées : celle du cabinet et celle du client, dans deux moteurs séparés."""
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import client_door
from app.access_code import InvalidCode, clean_site, decode, encode
from app.auth.devices import WebDevice
from app.database import DATA_DIR, SessionLocal
from app.main import app
from app.models import GedDocument
from app.server_mode import ensure_self_signed_cert
from app.services.storage import resolve_ged_path
from helpers import entry_payload, new_company

BACKEND = Path(__file__).resolve().parents[1]
PDF = b"%PDF-1.4\n%%EOF"
PIN = "482915"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def desk():
    with TestClient(app) as c:
        yield c
    client_door.close_door()


@pytest.fixture(scope="module")
def door(desk):
    """Accès des clients ouvert par le cabinet, sur l'adresse locale."""
    port = _free_port()
    state = desk.put("/api/acces-clients", json={"enabled": True, "address": "127.0.0.1", "port": port})
    assert state.status_code == 200, state.text
    assert state.json()["open"] and state.json()["site"] == f"https://127.0.0.1:{port}"
    return port


@pytest.fixture(scope="module")
def world(desk, door):
    mine, other = new_company(desk, name="Boulangerie Martin"), new_company(desk, name="CONFIDENTIEL-B")
    return {"mine": mine["id"], "other": other["id"]}


@pytest.fixture(scope="module")
def laptop(tmp_path_factory):
    """Application du client : un autre moteur, avec ses propres données."""
    port = _free_port()
    env = {**os.environ, "ZLCOMPTA_DATA_DIR": str(tmp_path_factory.mktemp("client")), "ZLCOMPTA_PORT": str(port), "ZLCOMPTA_ENV": "production"}
    process = subprocess.Popen([sys.executable, "server_entry.py"], cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30)
    try:
        for _ in range(240):
            try:
                if client.get("/api/health").status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.25)
        else:
            pytest.fail("l'application du client ne démarre pas")
        client.data_dir = Path(env["ZLCOMPTA_DATA_DIR"])
        yield client
    finally:
        client.close()
        process.terminate()
        process.wait(timeout=15)


def _give(desk, name, company_id) -> dict:
    r = desk.post("/api/acces-clients/clients", json={"full_name": name, "company_ids": [company_id]})
    assert r.status_code == 200, r.text
    return r.json()


def _enter(laptop, given) -> httpx.Response:
    joined = laptop.post("/api/acces-cabinet", json={"code": given["code"]})
    assert joined.status_code == 200, joined.text
    return laptop.post("/api/auth/invitation/activer", json={"token": joined.json()["token"], "pin": PIN, "code": given["activation_code"]})


def test_code_survives_copy_and_paste_but_not_a_cut():
    code = encode("https://192.168.1.20:18443", "un-secret", "empreinte")
    spaced = " " + code[:30] + "\n  " + code[30:] + " "
    assert decode(spaced) == decode(code)
    assert (decode(code).site, decode(code).token, decode(code).pin) == ("https://192.168.1.20:18443", "un-secret", "empreinte")
    for bad in (code[:-4], code[4:], "ZLC-", "", "bonjour", code.replace(code[20], "é", 1)):
        with pytest.raises(InvalidCode):
            decode(bad)
    assert decode("https://www.zlcompta.re/#invitation=cab.secret").token == "cab.secret"


@pytest.mark.parametrize("address", ["http://compta.fr", "compta.fr/chemin", "a b", "https://moi@compta.fr", "compta.fr:abc", ""])
def test_unusable_addresses_are_refused(address):
    with pytest.raises(InvalidCode):
        clean_site(address)


def test_the_door_only_knows_the_client_space(desk, door):
    """Toutes les routes de l'application, y compris celles qui seront ajoutées."""
    allowed = client_door._OPEN_PATHS
    checked = 0
    with httpx.Client(base_url=f"https://127.0.0.1:{door}", verify=False, timeout=30) as outside:
        for path, methods in app.openapi()["paths"].items():
            url = re.sub(r"\{[^}]+\}", "1", path)
            for method in methods:
                if path in allowed:
                    continue
                expected = 401 if path.startswith("/api/espace-client/") else 404
                # En-têtes d'auteur et d'hôte falsifiés : sans effet
                r = outside.request(method.upper(), url, headers={"x-zl-role": "EXPERT_COMPTABLE", "host": "127.0.0.1"})
                assert r.status_code == expected, (method, path, r.status_code)
                checked += 1
        assert outside.get("/openapi.json").status_code == 404
        assert outside.get("/").status_code == 404
        assert outside.get("/api/auth/status").json()["by_invitation"] is True
    assert checked > 250
    # Le poste du cabinet, lui, travaille toujours sans connexion
    assert desk.get("/api/auth/status").json()["server_mode"] is False
    assert desk.get("/api/companies").status_code == 200


def test_from_the_code_to_the_document(desk, world, laptop):
    cid = world["mine"]
    assert desk.post(f"/api/companies/{cid}/client-space/requests", json={"title": "Kbis", "category": "JURIDIQUE"}).status_code == 200
    given = _give(desk, "Paul Martin", cid)
    assert laptop.get("/api/auth/status").json()["server_mode"] is False
    wrong = laptop.post("/api/acces-cabinet", json={"code": given["code"][:-5]})
    assert wrong.status_code == 400 and "mal copié" in wrong.json()["detail"]

    refused = _enter(laptop, {**given, "activation_code": "000000" if given["activation_code"] != "000000" else "111111"})
    assert refused.status_code == 403
    entered = _enter(laptop, given)
    assert entered.status_code == 200, entered.text
    assert "set-cookie" not in entered.headers

    status = laptop.get("/api/auth/status").json()
    assert (status["user"]["full_name"], status["user"]["role"], status["through_app"]) == ("Paul Martin", "DIRIGEANT", True)
    assert [d["name"] for d in laptop.get("/api/espace-client/dossiers").json()] == ["Boulangerie Martin"]
    root = f"/api/espace-client/dossiers/{cid}"
    request_id = laptop.get(root).json()["requests"][0]["id"]
    sent = laptop.post(f"{root}/envois", data={"request_id": request_id}, files={"file": ("kbis.pdf", PDF, "application/pdf")})
    assert sent.status_code == 200, sent.text
    seen = desk.get(f"/api/companies/{cid}/client-space").json()
    assert seen["deposits"][0]["filename"] == "kbis.pdf" and seen["clients"] == ["Paul Martin"]
    back = laptop.get(f"{root}/envois/{sent.json()['id']}/fichier")
    assert back.content == PDF and "kbis.pdf" in back.headers["content-disposition"]

    # Rien d'autre : ni l'autre dossier, ni la comptabilité
    assert laptop.get(f"/api/espace-client/dossiers/{world['other']}").status_code == 404
    assert laptop.get("/api/companies").status_code == 404
    assert "CONFIDENTIEL" not in laptop.get(root).text

    device = desk.get("/api/acces-clients").json()["clients"][0]["devices"][0]
    assert "Application ZLCompta" in device["label"]
    assert "Paul Martin" not in [u["full_name"] for u in desk.get("/api/users").json()]  # pas un profil du poste
    # Jetons chiffrés sur le disque du client
    assert "zlc_appareil" not in (laptop.data_dir / "acces-cabinet.json").read_text()

    # Un code ne sert qu'une fois
    assert _enter(laptop, given).status_code == 403


def test_a_document_goes_from_the_client_app_to_the_cabinet_disk(desk, world, laptop):
    """Déposé depuis l'application du client : fichier au cabinet, dans la GED, puis accepté ou refusé."""
    cid = world["mine"]
    root, office = f"/api/espace-client/dossiers/{cid}", f"/api/companies/{cid}/client-space"

    def send(title, content):
        assert desk.post(f"{office}/requests", json={"title": title, "category": "JURIDIQUE"}).status_code == 200
        request_id = next(r["id"] for r in laptop.get(root).json()["requests"] if r["title"] == title)
        assert laptop.post(f"{root}/envois", data={"request_id": request_id}, files={"file": (f"{title}.pdf", content, "application/pdf")}).status_code == 200
        deposit = desk.get(office).json()["deposits"][0]
        with SessionLocal() as db:
            doc = db.get(GedDocument, deposit["ged_document_id"])
            assert doc.company_id == cid
            return request_id, deposit["id"], doc.id, resolve_ged_path(doc.file_path, cid)

    def seen_by_client(request_id, deposit_id):
        view = laptop.get(root).json()
        deposit = next(d for d in view["deposits"] if d["id"] == deposit_id)
        return next(r["state"] for r in view["requests"] if r["id"] == request_id), deposit["status"], deposit["refusal_reason"]

    def in_ged(doc_id):
        with SessionLocal() as db:
            return db.get(GedDocument, doc_id) is not None

    statuts, bail = PDF + b"\n% statuts", PDF + b"\n% bail"
    request_id, deposit_id, doc_id, path = send("Statuts", statuts)
    assert path.read_bytes() == statuts and path.is_relative_to(DATA_DIR)
    assert not [f for f in laptop.data_dir.rglob("*") if f.is_file() and b"% statuts" in f.read_bytes()]  # rien ne reste chez le client
    assert seen_by_client(request_id, deposit_id)[0] == "A_VERIFIER"
    assert desk.post(f"{office}/deposits/{deposit_id}/accept").status_code == 200
    assert seen_by_client(request_id, deposit_id) == ("ACCEPTEE", "ACCEPTEE", "")
    assert in_ged(doc_id) and path.is_file()

    request_id, deposit_id, doc_id, path = send("Bail", bail)
    assert path.read_bytes() == bail
    assert desk.post(f"{office}/deposits/{deposit_id}/refuse", json={"reason": "Page 2 illisible"}).status_code == 200
    assert seen_by_client(request_id, deposit_id) == ("A_RENVOYER", "REFUSEE", "Page 2 illisible")
    assert not in_ged(doc_id) and not path.exists()


def test_the_cabinet_chooses_what_the_client_may_read(desk, world, laptop):
    """Le réglage de l'application du cabinet s'applique aussitôt à celle du client, sans nouveau code."""
    cid = world["mine"]
    fy = next(c for c in desk.get("/api/companies").json() if c["id"] == cid)["fiscal_years"][0]["id"]
    assert desk.post(f"/api/companies/{cid}/entries", json=entry_payload(fy)).status_code == 200
    root = f"/api/espace-client/dossiers/{cid}"
    paul = next(c for c in desk.get("/api/acces-clients").json()["clients"] if c["full_name"] == "Paul Martin")

    def share(*views):
        return desk.put(f"/api/acces-clients/clients/{paul['id']}/droits", json={"company_ids": [cid], "shared_views": list(views)})

    assert paul["shared_views"] == [] and laptop.get(root).json()["statements"] == []
    assert laptop.get(f"{root}/etats/BALANCE", params={"fiscal_year_id": fy}).status_code == 403
    assert share("GRAND_LIVRE", "BALANCE").status_code == 200
    assert [s["label"] for s in laptop.get(root).json()["statements"]] == ["Balance générale", "Grand livre"]
    assert "606400" in laptop.get(f"{root}/etats/BALANCE", params={"fiscal_year_id": fy}).text
    pdf = laptop.get(f"{root}/etats/BALANCE/pdf", params={"fiscal_year_id": fy})
    assert pdf.content.startswith(b"%PDF-") and "balance-2025.pdf" in pdf.headers["content-disposition"]
    assert laptop.get(f"{root}/etats/BILAN", params={"fiscal_year_id": fy}).status_code == 403
    assert share("INCONNU").status_code == 400
    share()
    assert laptop.get(f"{root}/etats/BALANCE", params={"fiscal_year_id": fy}).status_code == 403


def test_the_client_keeps_their_own_files(laptop):
    assert laptop.put("/api/acces-cabinet", json={"active": False}).json() == {**laptop.get("/api/acces-cabinet").json(), "linked": True, "active": False}
    assert laptop.get("/api/auth/status").json()["server_mode"] is False
    assert laptop.get("/api/companies").json() == []
    laptop.put("/api/acces-cabinet", json={"active": True})
    assert laptop.get("/api/auth/status").json()["user"]["full_name"] == "Paul Martin"


def test_another_website_cannot_use_the_link(laptop):
    assert laptop.get("/api/espace-client/dossiers", headers={"origin": "https://pirate.fr"}).status_code == 403
    assert laptop.post("/api/acces-cabinet", json={"code": "x"}, headers={"origin": "https://pirate.fr"}).status_code == 403


def test_closing_the_door_then_reopening_it(desk, door, laptop):
    settings = {"address": "127.0.0.1", "port": door}
    assert desk.put("/api/acces-clients", json={"enabled": False, **settings}).json()["open"] is False
    status = laptop.get("/api/auth/status").json()
    assert "ne répond pas" in status["unreachable"] and status["user"] is None
    assert laptop.get("/api/espace-client/dossiers").status_code == 502
    assert laptop.get("/api/health").status_code == 200  # la fenêtre de l'application s'ouvre quand même
    assert desk.post("/api/acces-clients/clients", json={"full_name": "Trop Tôt", "company_ids": [1]}).status_code == 409
    assert desk.put("/api/acces-clients", json={"enabled": True, **settings}).json()["open"] is True
    assert laptop.get("/api/auth/status").json()["user"]["full_name"] == "Paul Martin"


def test_an_impostor_at_the_same_address_receives_nothing(desk, world, laptop, tmp_path):
    """Même adresse, autre clé : le client refuse avant d'envoyer son jeton."""
    from app.access_code import key_pin
    import ssl

    given = _give(desk, "Zoé Prudente", world["mine"])
    good = decode(given["code"])
    other_cert, _ = ensure_self_signed_cert(tmp_path, [])
    forged = encode(good.site, good.token, key_pin(ssl.PEM_cert_to_DER_cert(other_cert.read_text())))
    r = laptop.post("/api/acces-cabinet", json={"code": forged})
    assert r.status_code == 502 and "n'est pas celle de votre cabinet" in r.json()["detail"]
    unpinned = laptop.post("/api/acces-cabinet", json={"code": encode(good.site, good.token)})
    assert unpinned.status_code == 502  # sans empreinte, un certificat inconnu est refusé
    assert laptop.get("/api/auth/status").json()["user"]["full_name"] == "Paul Martin"  # l'accès en place reste


def test_renewed_certificate_keeps_the_same_key(tmp_path):
    from app.access_code import key_pin
    import ssl

    def pin():
        return key_pin(ssl.PEM_cert_to_DER_cert(cert.read_text()))

    cert, _ = ensure_self_signed_cert(tmp_path, [])
    first, text = pin(), cert.read_text()
    ensure_self_signed_cert(tmp_path, ["compta.exemple.fr"])
    assert cert.read_text() != text and pin() == first


def test_removing_a_client_is_immediate(desk, laptop):
    paul = next(c for c in desk.get("/api/acces-clients").json()["clients"] if c["full_name"] == "Paul Martin")
    assert desk.delete(f"/api/acces-clients/clients/{paul['id']}").status_code == 200
    assert laptop.get("/api/espace-client/dossiers").status_code == 401
    assert laptop.post("/api/auth/appareil/deverrouiller", json={"pin": PIN}).status_code == 401
    assert laptop.delete("/api/acces-cabinet").json()["linked"] is False
    assert not (laptop.data_dir / "acces-cabinet.json").exists()


def test_a_restored_backup_never_gives_an_access_back(desk, world, laptop):
    assert _enter(laptop, _give(desk, "Léa Retour", world["mine"])).status_code == 200
    backup = desk.get("/api/system/backup/download")
    assert backup.status_code == 200
    r = desk.post("/api/system/backup/restore", files={"file": ("sauvegarde.zip", backup.content, "application/zip")})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.query(WebDevice).count() == 0
    assert laptop.get("/api/espace-client/dossiers").status_code == 401


def test_a_busy_port_is_explained(desk, door):
    with socket.socket() as taken:
        taken.bind(("0.0.0.0", 0))
        taken.listen()
        r = desk.put("/api/acces-clients", json={"enabled": True, "address": "127.0.0.1", "port": taken.getsockname()[1]})
    assert r.status_code == 409 and "déjà pris" in r.json()["detail"]
    assert desk.get("/api/acces-clients").json()["enabled"] is False


@pytest.mark.skipif(sys.platform == "win32", reason="le portail tourne sous Linux ou macOS")
def test_the_same_code_opens_a_space_of_the_web_portal(laptop, tmp_path):
    """Cabinet hébergé : l'application passe par le portail, qui la dirige vers le bon espace."""
    from app.access_code import key_pin
    import ssl

    port = _free_port()
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html></html>")
    env = {**os.environ, "ZLCOMPTA_DATA_DIR": str(tmp_path / "portail"), "ZLCOMPTA_STATIC_DIR": str(static)}
    command = [sys.executable, "server_entry.py", "portail"]
    printed = subprocess.run([*command, "lien-proprietaire", "Zoé Propriétaire"], cwd=BACKEND, env=env, capture_output=True, text=True, check=True).stdout
    token = re.search(r"#invitation=(\S+)", printed)[1]
    activation = re.search(r"ouverture du lien : (\d{6})", printed)[1]
    portal = subprocess.Popen([*command, "--host", "127.0.0.1", "--port", str(port)], cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        certificate = tmp_path / "portail" / "tls" / "serveur.crt"
        for _ in range(240):
            with socket.socket() as s:
                if certificate.is_file() and s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.25)
        code = encode(f"https://127.0.0.1:{port}", token, key_pin(ssl.PEM_cert_to_DER_cert(certificate.read_text())))
        joined = laptop.post("/api/acces-cabinet", json={"code": code})
        assert joined.status_code == 200, joined.text
        assert laptop.post("/portail/api/entrer", json={"space": token.split(".")[0]}).status_code == 200
        assert laptop.post("/api/auth/invitation/activer", json={"token": token, "pin": PIN, "code": activation}).status_code == 200
        status = laptop.get("/api/auth/status").json()
        assert status["user"]["full_name"] == "Zoé Propriétaire" and status["hosted"] and status["through_app"]
        # Un cabinet en ligne donne lui-même le code pour l'application, à côté du lien
        invited = laptop.post("/api/auth/users", json={"full_name": "Client en ligne", "role": "DIRIGEANT", "shared_views": ["BALANCE"]}).json()
        assert invited["shared_views"] == ["BALANCE"]
        invited = invited["invitation"]
        assert decode(invited["app_code"]).site == f"https://127.0.0.1:{port}" and decode(invited["app_code"]).token == invited["token"]
    finally:
        laptop.delete("/api/acces-cabinet")
        portal.terminate()
        portal.wait(timeout=20)
