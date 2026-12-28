"""Espace client : le client ne voit que son dossier et son espace, et ses envois arrivent dans la GED."""
import io
import json
import re
import zipfile
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.access import SIGNED_WEBHOOK
from app.auth.context import CLIENT_VIEWS
from app.auth.middleware import ServerAuthMiddleware
from app.auth.service import COOKIE_NAME, create_account, open_session, resolve_session, set_dossiers, set_shared_views
from app.database import BACKUPS_DIR, SessionLocal
from app.main import app
from app.models import ClientDeposit, DocumentRequest, DossierAccess, FiscalYear, GedDocument, JournalEntry, LocalUser, SharedDocument, UserCredential
from app.services.paf import verify_audit_chain
from helpers import balances, entry_payload, new_company, post_entry

PDF = b"%PDF-1.4\n%%EOF"


def _account(name: str, role: str, company_ids: list) -> TestClient:
    with SessionLocal() as db:
        user = create_account(db, username=name, full_name=name.title(), email="", role=role, password="un secret assez long", must_change=False)
        set_dossiers(db, user.id, all_dossiers=False, company_ids=company_ids)
        db.commit()
        token = open_session(db, user, "127.0.0.1", "test")
    return TestClient(ServerAuthMiddleware(app), cookies={COOKIE_NAME: token}, raise_server_exceptions=False)


@pytest.fixture(scope="module")
def desk():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def world(desk):
    mine, other = new_company(desk, name="Boulangerie Martin"), new_company(desk, name="CONFIDENTIEL-B")
    return {
        "mine": mine["id"], "fy": mine["fiscal_years"][0]["id"], "other": other["id"], "other_fy": other["fiscal_years"][0]["id"],
        "client": _account("paul.martin", "DIRIGEANT", [mine["id"]]), "rival": _account("zoe.rival", "DIRIGEANT", [other["id"]]),
        "collab": _account("lea.col", "COLLABORATEUR", [mine["id"]]),
    }


def _ask(desk, cid, **fields) -> int:
    assert desk.post(f"/api/companies/{cid}/client-space/requests", json={"title": "Kbis", "category": "JURIDIQUE", **fields}).status_code == 200
    return desk.get(f"/api/companies/{cid}/client-space").json()["requests"][-1]["id"]


def _send(client, cid, name="piece.pdf", content=PDF, **data):
    return client.post(f"/api/espace-client/dossiers/{cid}/envois", data=data, files={"file": (name, content, "text/html")} if name else None)


def _state(desk, cid, request_id) -> str:
    return next(r["state"] for r in desk.get(f"/api/companies/{cid}/client-space").json()["requests"] if r["id"] == request_id)


def test_a_client_reaches_nothing_but_the_client_space(world):
    """Toutes les routes de l'application, y compris celles qui seront ajoutées : refusées par défaut."""
    public = {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/api/auth/logout", "/api/auth/password"}
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if path in public or path.startswith("/api/espace-client/"):
            continue
        for method in methods:
            url = re.sub(r"\{[^}]+\}", str(world["mine"]), path)
            if SIGNED_WEBHOOK.fullmatch(url):
                continue  # appel d'un partenaire : la signature est vérifiée, pas la session
            r = world["client"].request(method.upper(), url)
            assert r.status_code == 403, (method, path, r.status_code)
            checked += 1
    assert checked > 250
    assert world["client"].get("/openapi.json").status_code == 403


def test_the_client_space_is_closed_to_the_cabinet_and_to_the_desktop(desk, world):
    for c in (desk, world["collab"]):
        assert c.get("/api/espace-client/dossiers").status_code == 403


def test_one_client_never_sees_another(desk, world):
    cid, other = world["mine"], world["other"]
    assert [d["id"] for d in world["client"].get("/api/espace-client/dossiers").json()] == [cid]
    foreign = _ask(desk, other, title="Demande secrète")
    sent = _send(world["rival"], other, "secret.pdf", request_id=foreign).json()["id"]
    with SessionLocal() as db:
        doc = db.query(GedDocument).filter_by(company_id=other).first().id
    desk.post(f"/api/companies/{other}/client-space/shared", json={"ged_document_id": doc})
    shared = desk.get(f"/api/companies/{other}/client-space").json()["shared"][0]["id"]
    assert world["rival"].get(f"/api/espace-client/dossiers/{other}/documents/{shared}/fichier").content == PDF
    for cid_used in (cid, other):
        base = f"/api/espace-client/dossiers/{cid_used}"
        assert world["client"].get(f"{base}/envois/{sent}/fichier").status_code == 404
        assert world["client"].get(f"{base}/documents/{shared}/fichier").status_code == 404
        assert _send(world["client"], cid_used, request_id=foreign).status_code == 404
    assert world["client"].get(f"/api/espace-client/dossiers/{other}").status_code == 404
    assert _send(world["client"], other).status_code == 404
    assert "CONFIDENTIEL" not in world["client"].get(f"/api/espace-client/dossiers/{cid}").text
    # Un collaborateur sans droit sur l'autre dossier non plus
    assert world["collab"].get(f"/api/companies/{other}/client-space").status_code == 403
    assert all(d["company_id"] == cid for d in world["collab"].get("/api/companies/cabinet/client-space").json())


def test_a_client_account_never_gets_every_file(world):
    """Même si l'ancien réglage « tous les dossiers » est resté dans la base."""
    with SessionLocal() as db:
        cred = db.query(UserCredential).join(DossierAccess, DossierAccess.user_id == UserCredential.user_id).filter(DossierAccess.company_id == world["other"]).first()
        cred.all_dossiers = cred.can_validate = True
        db.commit()
    user = resolve_session(world["rival"].cookies[COOKIE_NAME])
    assert user.dossiers == {world["other"]} and not user.can_validate and not user.is_admin


def test_request_deposit_refusal_then_acceptance(desk, world):
    cid, client = world["mine"], world["client"]
    rid = _ask(desk, cid, title="Statuts signés", due_on=(date.today() - timedelta(days=1)).isoformat())
    before = next(r for r in client.get(f"/api/espace-client/dossiers/{cid}").json()["requests"] if r["id"] == rid)
    assert (before["state"], before["late"]) == ("A_FOURNIR", True)
    assert "Statuts signés" in desk.get(f"/api/companies/{cid}/client-space").json()["reminder"]

    first = _send(client, cid, "floue.pdf", request_id=rid).json()
    assert _state(desk, cid, rid) == "A_VERIFIER" and first["deposited_by"] == "Paul.Martin"
    root = f"/api/companies/{cid}/client-space/deposits/{first['id']}"
    assert desk.post(f"{root}/refuse", json={"reason": " "}).status_code == 400
    assert desk.post(f"{root}/refuse", json={"reason": "Photo illisible"}).status_code == 200
    assert desk.post(f"{root}/accept").status_code == 409  # déjà traité
    view = client.get(f"/api/espace-client/dossiers/{cid}").json()
    refused = next(d for d in view["deposits"] if d["id"] == first["id"])
    assert (refused["status"], refused["refusal_reason"], refused["has_file"]) == ("REFUSEE", "Photo illisible", False)
    assert _state(desk, cid, rid) == "A_RENVOYER"
    with SessionLocal() as db:
        assert db.query(GedDocument).filter_by(company_id=cid, filename="floue.pdf").count() == 0

    second = _send(client, cid, "nette.pdf", request_id=rid).json()["id"]
    assert world["collab"].post(f"/api/companies/{cid}/client-space/deposits/{second}/accept").json() == {"attached": False}
    assert _state(desk, cid, rid) == "ACCEPTEE"
    assert client.get(f"/api/espace-client/dossiers/{cid}/envois/{second}/fichier").content == PDF
    assert _send(client, cid, request_id=rid).status_code == 409
    desk.post(f"/api/companies/{cid}/client-space/requests/{rid}/close", json={"closed_as": ""})
    assert _state(desk, cid, rid) == "A_FOURNIR"
    desk.post(f"/api/companies/{cid}/client-space/requests/{rid}/close", json={"closed_as": "ANNULEE"})
    assert rid not in [r["id"] for r in client.get(f"/api/espace-client/dossiers/{cid}").json()["requests"]]
    with SessionLocal() as db:
        assert verify_audit_chain(db, cid)["is_intact"]


def test_the_client_can_answer_without_a_document(desk, world):
    cid, client = world["mine"], world["client"]
    rid = _ask(desk, cid, title="Bail")
    assert _send(client, cid, name="", request_id=rid).status_code == 400
    assert _send(client, cid, name="", comment="Bonjour").status_code == 400  # sans demande, rien à répondre
    answer = _send(client, cid, name="", request_id=rid, comment="Le bail est verbal").json()
    assert (answer["comment"], answer["has_file"]) == ("Le bail est verbal", False)
    assert desk.post(f"/api/companies/{cid}/client-space/deposits/{answer['id']}/accept").status_code == 200
    assert _state(desk, cid, rid) == "ACCEPTEE"


@pytest.mark.parametrize("name, content", [("page.html", b"<script>"), ("x.svg", b"<svg/>"), ("faux.pdf", b"<html>"), ("vide.pdf", b""), ("sans", PDF), ("a.exe", b"MZ")])
def test_unexpected_files_are_refused(world, name, content):
    assert _send(world["client"], world["mine"], name, content).status_code == 400


def test_the_browser_does_not_choose_the_name_or_the_type(world):
    assert _send(world["client"], world["mine"], "../../etc/mal.pdf", category="AUTRE").status_code == 200
    with SessionLocal() as db:
        doc = db.query(GedDocument).filter_by(company_id=world["mine"], filename="mal.pdf").one()
        assert doc.mime_type == "application/pdf" and "/dossier_%d/ged/" % world["mine"] in doc.file_path


def test_too_big(world):
    assert _send(world["client"], world["mine"], "gros.pdf", PDF + b"0" * (26 * 1024 * 1024)).status_code == 413


def test_a_deposit_survives_a_failure_of_the_ocr(world, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("OCR en panne")

    monkeypatch.setattr("app.services.ged_ocr.extract_invoice_ocr_from_bytes", broken)
    assert _send(world["client"], world["mine"], "illisible.jpg", b"\xff\xd8\xff\xe0", category="ACHATS").status_code == 200
    with SessionLocal() as db:
        assert db.query(GedDocument).filter_by(filename="illisible.jpg").one().status == "A_TRAITER"


def test_missing_invoices_are_asked_once_then_attached_to_their_entry(desk, world):
    cid, fy = world["mine"], world["fy"]
    entry = desk.post(f"/api/companies/{cid}/entries", json={
        **entry_payload(fy, day="2025-03-10"),
        "lines": [
            {"account_num": "606400", "line_label": "Fournitures", "debit": 100, "credit": 0},
            {"account_num": "445660", "line_label": "TVA", "debit": 20, "credit": 0},
            {"account_num": "401000", "line_label": "Papeterie", "debit": 0, "credit": 120, "comp_aux_num": "FPAP", "comp_aux_lib": "Papeterie Lune"},
        ],
    }).json()
    root = f"/api/companies/{cid}/client-space"
    found = desk.get(f"{root}/missing-invoices?fiscal_year_id={fy}").json()
    assert [(m["entry_id"], m["party"], m["amount"], m["vat"]) for m in found] == [(entry["id"], "Papeterie Lune", 120.0, 20.0)]
    body = {"fiscal_year_id": fy, "entry_ids": [entry["id"]]}
    assert desk.post(f"{root}/requests/missing-invoices", json=body).json() == {"created": 1}
    assert desk.post(f"{root}/requests/missing-invoices", json=body).json() == {"created": 0}
    request = desk.get(root).json()["requests"][-1]
    assert request["title"] == "Facture Papeterie Lune, 120,00 €"
    shown = world["client"].get(f"/api/espace-client/dossiers/{cid}").json()["requests"]
    assert all("linked_entry_id" not in r and "created_by" not in r for r in shown)

    sent = _send(world["client"], cid, request_id=request["id"]).json()["id"]
    assert desk.post(f"{root}/deposits/{sent}/accept").json() == {"attached": True}
    with SessionLocal() as db:
        doc = db.get(GedDocument, db.get(ClientDeposit, sent).ged_document_id)
        assert (doc.linked_entry_id, doc.status) == (entry["id"], "RATTACHEE")
    assert desk.get(f"{root}/missing-invoices?fiscal_year_id={fy}").json() == []


def test_an_invoice_attached_elsewhere_is_no_longer_asked(desk, world):
    cid, fy = world["mine"], world["fy"]
    entry = desk.post(f"/api/companies/{cid}/entries", json=entry_payload(fy, amount=55)).json()
    root = f"/api/companies/{cid}/client-space"
    desk.post(f"{root}/requests/missing-invoices", json={"fiscal_year_id": fy, "entry_ids": [entry["id"]]})
    rid = desk.get(root).json()["requests"][-1]["id"]
    doc = desk.post(f"/api/companies/{cid}/v3/ged/upload?category=AUTRE", files={"file": ("f.pdf", PDF)}).json()["id"]
    assert desk.post(f"/api/companies/{cid}/v3/ged/{doc}/attach", json={"entry_id": entry["id"]}).status_code == 200
    assert _state(desk, cid, rid) == "ACCEPTEE"


def test_monthly_requests_appear_when_the_month_is_over(desk, world):
    cid = world["mine"]
    today = date.today()
    first = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    body = {"title": "Relevé bancaire", "first_month": first.isoformat(), "last_month": today.isoformat(), "due_day": 31}
    url = f"/api/companies/{cid}/client-space/requests/monthly"
    assert desk.post(url, json=body).json() == {"created": 2}
    assert desk.post(url, json=body).json() == {"created": 0}
    assert desk.post(url, json={**body, "last_month": f"{today.year + 5}-01-01"}).status_code == 400
    assert desk.post(url, json={**body, "last_month": f"{first.year - 1}-01-01"}).status_code == 400
    mine = [r for r in desk.get(f"/api/companies/{cid}/client-space").json()["requests"] if r["title"].startswith("Relevé")]
    assert [r["upcoming"] for r in mine] == [False, True]
    visible = [r["id"] for r in world["client"].get(f"/api/espace-client/dossiers/{cid}").json()["requests"]]
    assert mine[0]["id"] in visible and mine[1]["id"] not in visible
    assert _send(world["client"], cid, request_id=mine[1]["id"]).status_code == 404


def test_a_statement_outside_every_year_is_not_filed_in_the_current_one(desk):
    company = new_company(desk, initial_millesime=date.today().year)
    cid, client = company["id"], _account("ines.hors", "DIRIGEANT", [company["id"]])
    body = {"title": "Relevé ancien", "first_month": "2019-03-01", "last_month": "2019-03-01"}
    assert desk.post(f"/api/companies/{cid}/client-space/requests/monthly", json=body).json() == {"created": 1}
    rid = desk.get(f"/api/companies/{cid}/client-space").json()["requests"][0]["id"]
    asked, free = _send(client, cid, "mars.pdf", request_id=rid), _send(client, cid, "libre.pdf", category="AUTRE")
    assert (asked.status_code, free.status_code) == (200, 200)
    with SessionLocal() as db:
        years = {d.filename: d.fiscal_year_id for d in db.query(GedDocument).filter_by(company_id=cid)}
    assert years == {"mars.pdf": None, "libre.pdf": company["fiscal_years"][0]["id"]}


def test_a_reused_number_never_opens_another_document(desk, world):
    """SQLite redonne le numéro d'une pièce supprimée : ni dépôt ni partage ne doivent désigner la suivante."""
    cid = world["mine"]
    sent = _send(world["client"], cid, "a-supprimer.pdf", category="AUTRE").json()["id"]
    with SessionLocal() as db:
        doc = db.get(ClientDeposit, sent).ged_document_id
    root = f"/api/companies/{cid}/client-space"
    desk.post(f"{root}/shared", json={"ged_document_id": doc})
    desk.post(f"{root}/shared", json={"ged_document_id": doc})
    shared = desk.get(root).json()["shared"]
    assert len(shared) == 1
    assert desk.delete(f"/api/companies/{cid}/v3/ged/{doc}").status_code == 200
    again = desk.post(f"/api/companies/{cid}/v3/ged/upload?category=AUTRE", files={"file": ("interne.pdf", PDF)}).json()["id"]
    assert again == doc
    assert world["client"].get(f"/api/espace-client/dossiers/{cid}/envois/{sent}/fichier").status_code == 404
    assert world["client"].get(f"/api/espace-client/dossiers/{cid}/documents/{shared[0]['id']}/fichier").status_code == 404
    entry = desk.post(f"/api/companies/{cid}/entries", json=entry_payload(world["fy"], amount=77)).json()["id"]
    desk.post(f"{root}/requests/missing-invoices", json={"fiscal_year_id": world["fy"], "entry_ids": [entry]})
    rid = desk.get(root).json()["requests"][-1]["id"]
    assert desk.delete(f"/api/companies/{cid}/entries/{entry}").status_code == 200
    with SessionLocal() as db:
        assert db.get(JournalEntry, entry) is None and db.get(DocumentRequest, rid).linked_entry_id is None


def test_a_piece_already_booked_cannot_be_refused(desk, world):
    cid = world["mine"]
    sent = _send(world["client"], cid, "comptabilisee.pdf", category="AUTRE").json()["id"]
    entry = desk.post(f"/api/companies/{cid}/entries", json=entry_payload(world["fy"], amount=88)).json()["id"]
    with SessionLocal() as db:
        doc = db.get(ClientDeposit, sent).ged_document_id
    desk.post(f"/api/companies/{cid}/v3/ged/{doc}/attach", json={"entry_id": entry})
    assert desk.post(f"/api/companies/{cid}/client-space/deposits/{sent}/refuse", json={"reason": "non"}).status_code == 409
    with SessionLocal() as db:
        assert db.get(ClientDeposit, sent).status == "RECUE" and db.get(GedDocument, doc) is not None


def test_backup_keeps_the_exchanges_but_not_foreign_client_accesses(desk, world):
    cid, client = world["mine"], world["client"]
    raw = desk.post("/api/system/backup/dossiers/create-local", json={"company_ids": [cid]})
    assert raw.status_code == 200, raw.text
    with SessionLocal() as db:
        rival = db.query(LocalUser.id).filter_by(username="zoe.rival").scalar()
        paul = db.query(LocalUser.id).filter_by(username="paul.martin").scalar()
        counts = [db.query(m).filter_by(company_id=cid).count() for m in (DocumentRequest, ClientDeposit, SharedDocument)]
    path = BACKUPS_DIR / raw.json()["backup"]["rel_path"]
    # Archive venue d'un autre cabinet : le numéro de compte y désigne quelqu'un d'autre
    out = io.BytesIO()
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.namelist():
            data = src.read(item)
            if item.endswith("data.json"):
                tables = json.loads(data)
                tables["dossier_access"] = [{"user_id": rival, "company_id": cid}]
                data = json.dumps(tables).encode()
            dst.writestr(item, data)
    res = desk.post("/api/system/backup/restore", files={"file": ("d.zip", out.getvalue(), "application/zip")})
    assert res.status_code == 200, res.text
    with SessionLocal() as db:
        users = {u for (u,) in db.query(DossierAccess.user_id).filter_by(company_id=cid)}
        assert paul in users and rival not in users
        assert counts == [db.query(m).filter_by(company_id=cid).count() for m in (DocumentRequest, ClientDeposit, SharedDocument)]
    assert client.get(f"/api/espace-client/dossiers/{cid}").status_code == 200


def test_an_archived_file_can_be_read_but_receives_nothing(desk, world):
    other = world["other"]
    desk.post(f"/api/companies/{other}/archive")
    assert world["rival"].get(f"/api/espace-client/dossiers/{other}").json()["read_only"] is True
    with SessionLocal() as db:
        before = db.query(GedDocument).count(), db.query(FiscalYear).count()
    assert _send(world["rival"], other).status_code == 409
    with SessionLocal() as db:
        assert before == (db.query(GedDocument).count(), db.query(FiscalYear).count())


# --- États comptables ouverts au client ---


@pytest.fixture()
def books(desk):
    """Dossier avec des écritures, et un client à qui rien n'est encore ouvert."""
    company = new_company(desk, name="Menuiserie Hoarau")
    cid, fy = company["id"], company["fiscal_years"][0]["id"]
    post_entry(desk, cid, fy, "2025-01-05", [("512000", 10000), ("101000", -10000)])
    post_entry(desk, cid, fy, "2025-02-10", [("411000", 1200, "DURAND"), ("706000", -1000), ("445710", -200)])
    post_entry(desk, cid, fy, "2025-03-10", [("606400", 300), ("401000", -300, "PAPETERIE")])
    name = f"client.{cid}"
    return {"id": cid, "fy": fy, "name": name, "client": _account(name, "DIRIGEANT", [cid])}


def _share(name: str, *views: str) -> None:
    with SessionLocal() as db:
        set_shared_views(db, db.query(LocalUser).filter(LocalUser.username == name).one(), list(views))
        db.commit()


def _read(client, books, view, **params):
    return client.get(f"/api/espace-client/dossiers/{books['id']}/etats/{view}", params={"fiscal_year_id": books["fy"], **params})


def test_nothing_is_readable_until_the_cabinet_shares_it(books):
    client = books["client"]
    root = f"/api/espace-client/dossiers/{books['id']}"
    assert (client.get(root).json()["statements"], client.get(root).json()["fiscal_years"]) == ([], [])
    for view in CLIENT_VIEWS:
        assert _read(client, books, view).status_code == 403
        assert _read(client, books, f"{view}/pdf").status_code == 403
    for view in CLIENT_VIEWS:
        _share(books["name"], view)
        assert [s["id"] for s in client.get(root).json()["statements"]] == [view]
        assert {v for v in CLIENT_VIEWS if _read(client, books, v).status_code == 200} == {view}
        assert _read(client, books, f"{view}/pdf").content.startswith(b"%PDF-")
    _share(books["name"])
    assert _read(client, books, view).status_code == 403  # retiré : fermé dès la lecture suivante
    assert _read(client, books, "LIASSE").status_code == 403


def test_the_client_reads_the_same_figures_as_the_cabinet(desk, books):
    client = books["client"]
    _share(books["name"], *CLIENT_VIEWS)
    years = client.get(f"/api/espace-client/dossiers/{books['id']}").json()["fiscal_years"]
    assert [y["id"] for y in years] == [books["fy"]]  # un exercice sans écriture n'est pas proposé

    def cells(view, group=0, **params):
        return [r["cells"] for r in _read(client, books, view, **params).json()["groups"][group]["rows"]]

    balance = cells("BALANCE")
    assert {r[0]: round(r[4] - r[5], 2) for r in balance[:-1]} == balances(desk, books["id"], books["fy"])
    assert balance[-1][1:4] == ["Total", 11500.0, 11500.0]
    assert ["Résultat net", 700.0] in cells("RESULTAT")
    assert cells("BILAN", 0)[-1] == ["Total général", 11200.0] and cells("BILAN", 1)[-1] == ["Total général", 11200.0]
    assert cells("TIERS", 0)[0][:2] == ["DURAND", 1200.0] and cells("TIERS", 1)[0][:2] == ["PAPETERIE", 300.0]
    assert _read(client, books, "BALANCE").json()["provisional"] is True
    # Rien d'interne ne part avec les chiffres
    text = "".join(_read(client, books, v).text for v in CLIENT_VIEWS)
    for private in ("entry_id", "line_id", "anomaly", "ged", "status", "ecriture_num", "journal_code"):
        assert private not in text


def test_a_long_ledger_account_opens_on_request(desk, books):
    cid, fy, client = books["id"], books["fy"], books["client"]
    for i in range(55):
        post_entry(desk, cid, fy, "2025-04-01", [("626000", 10 + i), ("512000", -10 - i)], piece_ref=f"TEL{i}")
    _share(books["name"], "GRAND_LIVRE")
    phone = next(g for g in _read(client, books, "GRAND_LIVRE").json()["groups"] if g["account"] == "626000")
    assert (len(phone["rows"]), phone["hidden_rows"], phone["balance"]) == (50, 5, 2035.0)
    (whole,) = _read(client, books, "GRAND_LIVRE", account="626000").json()["groups"]
    assert (len(whole["rows"]), whole["hidden_rows"]) == (56, 0) and whole["rows"][-1]["strong"]
    assert _read(client, books, "GRAND_LIVRE", account="62").json()["groups"] == []
    found = _read(client, books, "GRAND_LIVRE", search="tel54").json()["groups"]
    assert {g["account"]: len(g["rows"]) for g in found} == {"512000": 1, "626000": 1}


def test_shared_statements_stay_within_the_client_files(books, world):
    client = books["client"]
    _share(books["name"], *CLIENT_VIEWS)
    for view in CLIENT_VIEWS:
        assert client.get(f"/api/espace-client/dossiers/{world['mine']}/etats/{view}", params={"fiscal_year_id": world["fy"]}).status_code == 404
        # Exercice d'un autre dossier glissé dans l'adresse
        assert _read(client, books, view, fiscal_year_id=world["fy"]).status_code == 404
        assert _read(client, books, f"{view}/pdf", fiscal_year_id=world["fy"]).status_code == 404
    assert client.get(f"/api/companies/{books['id']}/trial-balance", params={"fiscal_year_id": books["fy"]}).status_code == 403


def test_the_accounts_screen_chooses_the_statements(books, monkeypatch):
    monkeypatch.setenv("ZLCOMPTA_SERVER_MODE", "1")
    admin = _account(f"ec.{books['id']}", "EXPERT_COMPTABLE", [])
    user = next(u for u in admin.get("/api/auth/users").json() if u["username"] == books["name"])
    assert user["shared_views"] == []
    r = admin.patch(f"/api/auth/users/{user['id']}", json={"shared_views": ["RESULTAT", "BILAN"]})
    assert r.status_code == 200 and r.json()["shared_views"] == ["BILAN", "RESULTAT"] and r.json()["company_ids"] == [books["id"]]
    assert _read(books["client"], books, "BILAN").status_code == 200
    new = {"username": f"neuf.{books['id']}", "full_name": "Neuf", "company_ids": [books["id"]]}
    assert admin.post("/api/auth/users", json={**new, "role": "COLLABORATEUR", "shared_views": ["BILAN"]}).status_code == 400
    assert new["username"] not in admin.get("/api/auth/users").text  # refusé avant de créer le compte
    assert admin.patch(f"/api/auth/users/{user['id']}", json={"shared_views": ["LIASSE"]}).status_code == 400
    created = admin.post("/api/auth/users", json={**new, "username": f"neuf2.{books['id']}", "role": "DIRIGEANT", "shared_views": ["BILAN"]})
    assert created.json()["shared_views"] == ["BILAN"]
