"""Bloquants relevés par l'audit de mise en production : chaque test rejoue le défaut constaté."""
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from app.database import DB_PATH, SessionLocal, engine
from app.main import app
from app.models import EntryLine, FiscalYear, JournalEntry, TvaPeriodLock

from app.services.accounting import validate_all_open_entries

from helpers import entry_payload, new_company, post_entry


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def dossier(client):
    c = new_company(client)
    return c["id"], c["fiscal_years"][0]["id"]


def _lines(*amounts):
    """Montants signés : débit positif, crédit négatif."""
    return [{"account_num": "606400" if a > 0 else "512000", "line_label": "L", "debit": max(a, 0.0), "credit": max(-a, 0.0)} for a in amounts]


# --- 2. Équilibre au centime ---
@pytest.mark.parametrize("immediate", [True, False])
@pytest.mark.parametrize("amounts", [(10.004, 10.004, 10.004, -30.01), (0.005, 0.005, -0.01), (100.0, -99.99)])
def test_unbalanced_once_rounded_is_refused(client, dossier, amounts, immediate):
    cid, fy = dossier
    res = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy, lines=_lines(*amounts), validate_immediately=immediate))
    assert res.status_code == 400 and "déséquilibrée" in res.json()["detail"], res.text
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter(JournalEntry.company_id == cid).count() == 0


def test_float_remainders_do_not_refuse_a_balanced_entry(client, dossier):
    cid, fy = dossier
    lines = _lines(*[0.1] * 30, 1234567.89, -1234570.89)
    res = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy, lines=lines, validate_immediately=True))
    assert res.status_code == 200 and res.json()["status"] == "VALIDE", res.text


def test_editing_a_draft_cannot_unbalance_it(client, dossier):
    cid, fy = dossier
    e = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy)).json()
    res = client.put(f"/api/companies/{cid}/entries/{e['id']}", json=entry_payload(fy, lines=_lines(10.004, 10.004, 10.004, -30.01)))
    assert res.status_code == 400 and "déséquilibrée" in res.json()["detail"], res.text


def test_guided_invoice_with_fraction_of_cent_stays_balanced(client, dossier):
    cid, fy = dossier
    for ht in (99.995, 33.333, 0.125):
        res = client.post(
            f"/api/companies/{cid}/entries/guided",
            json={
                "fiscal_year_id": fy, "operation_type": "ACHAT", "ecriture_date": "2025-04-01", "piece_ref": "F1", "counterparty_name": "Tiers",
                "description": "Achat", "base_account": "606400", "amount_ht": ht, "tva_rate": 20, "validate_immediately": True,
            },
        )
        assert res.status_code == 200, res.text


def test_database_itself_refuses_to_validate_an_unbalanced_entry(client, dossier):
    cid, fy = dossier
    e = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy)).json()
    with SessionLocal() as db:
        db.query(EntryLine).filter(EntryLine.entry_id == e["id"], EntryLine.debit > 0).update({"debit": 99.99})
        db.commit()
        with pytest.raises(IntegrityError, match="déséquilibrée"):
            db.execute(text("UPDATE journal_entries SET status = 'VALIDE' WHERE id = :i"), {"i": e["id"]})
        db.rollback()
    assert client.post(f"/api/companies/{cid}/entries/{e['id']}/validate").status_code == 400


# --- 3. Changer le journal d'un brouillard ---
def test_a_draft_can_move_to_another_journal(client, dossier):
    cid, fy = dossier
    url = f"/api/companies/{cid}/entries"
    e = client.post(url, json=entry_payload(fy, journal="OD")).json()
    moved = client.put(f"{url}/{e['id']}", json=entry_payload(fy, journal="ac"))
    assert moved.status_code == 200, moved.text
    assert (moved.json()["journal_code"], moved.json()["ecriture_num"]) == ("AC", f"AC-BR-{e['id']:05d}")
    done = client.post(f"{url}/{e['id']}/validate").json()
    assert (done["status"], done["ecriture_num"]) == ("VALIDE", "AC-2025-00001")  # la suite d'OD n'a pas de trou
    other = client.post(url, json=entry_payload(fy, journal="OD", validate_immediately=True)).json()
    assert other["ecriture_num"] == "OD-2025-00001"


def test_no_undefined_name_in_the_application():
    """Un nom oublié ne se voit qu'à l'exécution de sa ligne : on les cherche tous."""
    import ast
    import builtins
    import symtable
    from pathlib import Path

    import app as package

    missing = []
    for path in Path(package.__file__).parent.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if any(isinstance(n, ast.ImportFrom) and n.names[0].name == "*" for n in ast.walk(ast.parse(source))):
            continue
        top = symtable.symtable(source, str(path), "exec")
        known = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}

        def visit(table):
            for child in table.get_children():
                known.update(s.get_name() for s in child.get_symbols() if s.is_declared_global() and s.is_assigned())
                visit(child)

        def check(table):
            for s in table.get_symbols():
                name = s.get_name()
                if s.is_global() and s.is_referenced() and name not in known and not hasattr(builtins, name) and not name.startswith("__"):
                    missing.append(f"{path.name}: {name}")
            for child in table.get_children():
                check(child)

        visit(top)
        check(top)
    assert missing == []


# --- 4. Verrou de TVA et clôture ---
def _lock_vat(client, cid, fy, period):
    res = client.post(f"/api/companies/{cid}/v3/revision/tva/lock-period", json={"fiscal_year_id": fy, "period_code": period, "exigibilite": "DEBITS"})
    assert res.status_code == 200, res.text


def _vat(client, cid, fy, period):
    res = client.get(f"/api/companies/{cid}/v3/revision/tva/periodic?fiscal_year_id={fy}&period_code={period}&exigibilite=DEBITS")
    assert res.status_code == 200, res.text
    return res.json()["totals"]


def _sale(day="2025-12-10"):
    return {"day": day, "lines": [("411000", 120, "C1"), ("706000", -100), ("445710", -20)]}


INVENTORY = {
    "amortissement": [("681120", 50), ("281500", -50)],
    "provision": [("687500", 50), ("151000", -50)],
    "charge constatée d'avance": [("486000", 50), ("616000", -50)],
    "produit constaté d'avance": [("706000", 50), ("487000", -50)],
    "facture non parvenue": [("606400", 50), ("445860", 10), ("408100", -60)],
    "facture à établir": [("418100", 60), ("706000", -50), ("445870", -10)],
    "intérêts courus": [("661100", 50), ("168840", -50)],
    "variation de stock": [("370000", 50), ("603700", -50)],
    "impôt sur les sociétés": [("695000", 50), ("444000", -50)],
}
DECLARED = {
    "vente": [("411000", 120), ("706000", -100), ("445710", -20)],
    "achat": [("606400", 100), ("445660", 20), ("401000", -120)],
    "règlement": [("512000", 120), ("411000", -120)],
    "vente sans TVA": [("467000", 100), ("706000", -100)],
    "banque": [("627000", 10), ("512000", -10)],
}


def _payload(fy, day, lines, **extra):
    return entry_payload(fy, day=day, lines=[{"account_num": n, "line_label": n, "debit": max(a, 0), "credit": max(-a, 0)} for n, a in lines], **extra)


@pytest.mark.parametrize("name", INVENTORY)
def test_inventory_entries_stay_possible_in_a_declared_period(client, dossier, name):
    cid, fy = dossier
    post_entry(client, cid, fy, **_sale())
    _lock_vat(client, cid, fy, "M12")
    before = _vat(client, cid, fy, "M12")
    url = f"/api/companies/{cid}/entries"
    res = client.post(url, json=_payload(fy, "2025-12-31", INVENTORY[name]))
    assert res.status_code == 200, res.text
    assert _vat(client, cid, fy, "M12") == before  # la déclaration déposée ne bouge pas d'un centime
    assert client.put(f"{url}/{res.json()['id']}", json=_payload(fy, "2025-12-31", INVENTORY[name], label="Corrigée")).status_code == 200
    assert client.put(f"{url}/{res.json()['id']}", json=_payload(fy, "2025-12-31", DECLARED["achat"])).status_code == 400
    assert client.delete(f"{url}/{res.json()['id']}").status_code == 200


@pytest.mark.parametrize("name", DECLARED)
def test_declared_vat_stays_protected(client, dossier, name):
    cid, fy = dossier
    url = f"/api/companies/{cid}/entries"
    draft = client.post(url, json=_payload(fy, "2025-12-10", DECLARED[name])).json()
    _lock_vat(client, cid, fy, "M12")
    for res in (
        client.post(url, json=_payload(fy, "2025-12-11", DECLARED[name])),
        client.put(f"{url}/{draft['id']}", json=_payload(fy, "2025-12-10", INVENTORY["amortissement"])),
        client.delete(f"{url}/{draft['id']}"),
    ):
        assert res.status_code == 400 and "verrouillée" in res.json()["detail"], res.text


def test_year_closes_while_vat_is_locked_on_both_sides(client, dossier):
    """Cas de l'audit : décembre N et janvier N+1 déclarés et verrouillés, brouillards compris."""
    cid, fy = dossier
    post_entry(client, cid, fy, **_sale())  # reste en brouillard : la clôture doit pouvoir la valider
    # L'exercice suivant est ouvert avant la clôture, avec sa première déclaration
    nxt = client.post(f"/api/companies/{cid}/fiscal-years", json={"label": "Exercice 2026", "millesime": 2026, "start_date": "2026-01-01", "end_date": "2026-12-31"})
    assert nxt.status_code == 200, nxt.text
    with SessionLocal() as db:
        fy2 = db.query(FiscalYear.id).filter(FiscalYear.company_id == cid, FiscalYear.millesime == 2026).scalar()
    post_entry(client, cid, fy2, **_sale("2026-01-15"))
    _lock_vat(client, cid, fy, "M12")
    _lock_vat(client, cid, fy2, "M01")
    before = _vat(client, cid, fy, "M12"), _vat(client, cid, fy2, "M01")

    closed = client.post(f"/api/companies/{cid}/fiscal-years/{fy}/close")
    assert closed.status_code == 200, closed.text
    assert closed.json()["next_fiscal_year_id"] == fy2 and closed.json()["an_ecriture_num"].startswith("AN-2026-")
    assert (_vat(client, cid, fy, "M12"), _vat(client, cid, fy2, "M01")) == before
    with SessionLocal() as db:
        assert db.query(TvaPeriodLock).filter(TvaPeriodLock.company_id == cid).count() == 2  # aucun verrou retiré
        assert db.query(JournalEntry).filter(JournalEntry.fiscal_year_id == fy, JournalEntry.status != "VALIDE").count() == 0
    assert client.get(f"/api/companies/{cid}/paf-chain").json()["is_intact"] is True


def test_api_cannot_ask_to_ignore_the_vat_lock(client, dossier):
    cid, fy = dossier
    _lock_vat(client, cid, fy, "M12")
    for extra in ({"source": "CLOTURE"}, {"source": "TVA_CA3", "piece_ref": "CA3-X"}, {"journal_code": "AN"}, {"ignore_vat_lock": True}):
        res = client.post(f"/api/companies/{cid}/entries", json={**_payload(fy, "2025-12-31", DECLARED["achat"]), **extra})
        assert res.status_code == 400, res.text


# --- 5. Clôture d'un gros dossier ---
def _insert_drafts(cid, fy, count):
    """Brouillards écrits directement en base : les passer par l'API prendrait trop de temps."""
    with SessionLocal() as db:
        first = (db.execute(text("SELECT COALESCE(MAX(id), 0) FROM journal_entries")).scalar() or 0) + 1
        entries, lines = [], []
        for i in range(first, first + count):
            day, amount = f"2025-{i % 12 + 1:02d}-{i % 28 + 1:02d}", round((i % 9000) / 7 + 1, 2)
            entries.append({"i": i, "c": cid, "f": fy, "n": f"AC-BR-{i:05d}", "d": day})
            lines += [{"i": i, "a": "606400", "b": amount, "k": 0}, {"i": i, "a": "401000", "b": 0, "k": amount}]
        db.execute(text(
            "INSERT INTO journal_entries (id, company_id, fiscal_year_id, journal_code, journal_label, ecriture_num, ecriture_date, piece_ref, piece_date, label, status, source)"
            " VALUES (:i, :c, :f, 'AC', 'Achats', :n, :d, 'P', :d, 'Facture', 'OUVERTE', 'IMPORT_FEC')"), entries)
        db.execute(text(
            "INSERT INTO entry_lines (entry_id, account_num, account_label, comp_aux_num, line_label, debit, credit, ecriture_let, idevise)"
            " VALUES (:i, :a, 'Compte', '', 'L', :b, :k, '', '')"), lines)
        db.commit()


def test_closing_validates_exactly_like_one_by_one(client):
    """Numéros, ordre et scellement : la validation en bloc doit donner le même résultat que l'ancienne."""
    numbers = []
    for in_one_go in (False, True):
        c = new_company(client)
        cid, fy = c["id"], c["fiscal_years"][0]["id"]
        url = f"/api/companies/{cid}/entries"
        client.post(url, json=entry_payload(fy, day="2025-06-01", journal="AC", validate_immediately=True))
        ids = [
            client.post(url, json=entry_payload(fy, day=day, journal=journal, piece_ref=f"P{n}")).json()["id"]
            for n, (day, journal) in enumerate([("2025-09-01", "AC"), ("2025-02-01", "OD"), ("2025-03-01", "AC"), ("2025-02-01", "AC"), ("2025-01-05", "BQ"), ("2025-09-01", "AC")])
        ]
        with SessionLocal() as db:  # brouillons d'une ancienne version, déjà numérotés : un numéro libre, un déjà pris
            for entry_id, num in ((ids[2], "AC-2025-00007"), (ids[3], "AC-2025-00001")):
                db.execute(text("UPDATE journal_entries SET ecriture_num = :n WHERE id = :i"), {"n": num, "i": entry_id})
            db.commit()
        if in_one_go:
            with SessionLocal() as db:
                assert validate_all_open_entries(db, db.get(FiscalYear, fy)) == 6
                db.commit()
        else:
            assert client.post(f"{url}/validate-all?fiscal_year_id={fy}").json() == {"validated_count": 6, "errors": []}
        with SessionLocal() as db:
            rows = db.query(JournalEntry).filter(JournalEntry.fiscal_year_id == fy).order_by(JournalEntry.id).all()
            assert all(e.status == "VALIDE" and e.valid_date and e.paf_hash for e in rows)
            numbers.append([(e.piece_ref, e.ecriture_num) for e in rows])
        assert client.get(f"/api/companies/{cid}/paf-chain").json()["is_intact"] is True
    assert numbers[0] == numbers[1]


def test_a_bad_draft_stops_the_closing_and_changes_nothing(client, dossier):
    cid, fy = dossier
    _insert_drafts(cid, fy, 5)
    with SessionLocal() as db:
        db.execute(text("UPDATE journal_entries SET ecriture_date = '2024-12-31' WHERE id = (SELECT MAX(id) FROM journal_entries WHERE company_id = :c)"), {"c": cid})
        db.commit()
    assert client.post(f"/api/companies/{cid}/fiscal-years/{fy}/close").status_code == 400
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter(JournalEntry.company_id == cid, JournalEntry.status == "VALIDE").count() == 0
        assert db.get(FiscalYear, fy).is_closed is False


def test_colleagues_keep_working_during_a_large_closing(client, dossier):
    """Audit : 8 000 brouillards bloquaient la base 43 s et faisaient échouer les autres postes en erreur 500."""
    cid, fy = dossier
    _insert_drafts(cid, fy, 8000)
    other = new_company(client)
    result = {}

    def close():
        started = time.monotonic()
        result["close"] = client.post(f"/api/companies/{cid}/fiscal-years/{fy}/close")
        result["seconds"] = time.monotonic() - started

    thread = threading.Thread(target=close)
    thread.start()
    codes, slowest = [], 0.0
    while thread.is_alive() or not codes:
        started = time.monotonic()
        codes.append(client.post(f"/api/companies/{other['id']}/entries", json=entry_payload(other["fiscal_years"][0]["id"])).status_code)
        slowest = max(slowest, time.monotonic() - started)
    thread.join()
    assert result["close"].status_code == 200, result["close"].text
    assert set(codes) == {200}
    # Marge large pour une machine lente ; au-delà de 15 s, SQLite abandonne et les autres postes échouent
    assert result["seconds"] < 12 and slowest < 12, (result["seconds"], slowest)
    chain = client.get(f"/api/companies/{cid}/paf-chain").json()
    assert chain["is_intact"] is True and chain["entries_checked"] == 8001  # avec les à-nouveaux


def test_busy_database_answers_retry_later_instead_of_an_error_500(dossier):
    """Si la base reste occupée plus longtemps que l'attente permise, l'utilisateur sait qu'il peut recommencer."""
    cid, fy = dossier

    def short_wait(dbapi_connection, _record, _proxy):
        dbapi_connection.execute("PRAGMA busy_timeout=200")

    blocker = sqlite3.connect(DB_PATH, isolation_level=None)
    event.listen(engine, "checkout", short_wait)
    try:
        with TestClient(app, raise_server_exceptions=False) as c:
            blocker.execute("BEGIN IMMEDIATE")
            res = c.post(f"/api/companies/{cid}/entries", json=entry_payload(fy))
            blocker.execute("ROLLBACK")
            assert res.status_code == 503 and "réessayez" in res.json()["detail"] and res.headers["Retry-After"], res.text
            assert c.post(f"/api/companies/{cid}/entries", json=entry_payload(fy)).status_code == 200
    finally:
        event.remove(engine, "checkout", short_wait)
        blocker.close()
        engine.dispose()


def test_the_installed_application_gives_its_own_version(tmp_path, monkeypatch):
    from app.routers.system import _app_version

    (tmp_path / "bundled_data").mkdir()
    monkeypatch.setenv("ZLCOMPTA_BUNDLED_DATA_DIR", str(tmp_path / "bundled_data"))
    (tmp_path / "VERSION").write_text("1.2.3")  # Windows
    assert _app_version() == "1.2.3"
    (tmp_path / "bundled_data" / "VERSION").write_text("1.2.4\n")  # macOS
    assert _app_version() == "1.2.4"
