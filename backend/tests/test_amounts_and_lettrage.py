"""Montants qui ne sont pas des nombres, et lettrage après suppression ou modification (audit de la base, constats 5 et 6)."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import StatementError

from app.database import SessionLocal
from app.main import app
from app.models import BankTransaction, EntryLine, JournalEntry
from app.services.imports_mass import _parse_fec_amount
from app.services.payroll_import import parse_amount
from app.services.ocr_engine import _parse_amount_fr

from helpers import mark_as_older_version
from helpers import entry_payload, lift_database_guards, new_company, post_entry


@pytest.fixture
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def dossier(client):
    c = new_company(client)
    return c["id"], c["fiscal_years"][0]["id"]


def send(client, method, url, body):
    """json.dumps écrit NaN et Infinity tels quels, comme le ferait un client fautif."""
    return client.request(method, url, content=json.dumps(body), headers={"Content-Type": "application/json"})


def screens(client, cid, fy):
    return {
        path: client.get(f"/api/companies/{cid}/{path}?fiscal_year_id={fy}").status_code
        for path in ("entries", "trial-balance", "general-ledger", "auxiliary-balance", "financial-statements")
    }


def letters(cid):
    with SessionLocal() as db:
        rows = db.query(EntryLine).join(JournalEntry).filter(JournalEntry.company_id == cid, EntryLine.ecriture_let != "")
        return sorted((l.account_num, l.debit, l.credit) for l in rows)


# --- 5. Montants ---


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), "nan"])
def test_an_amount_that_is_not_a_number_is_refused(client, dossier, bad):
    cid, fy = dossier
    url = f"/api/companies/{cid}/entries"
    entry = client.post(url, json=entry_payload(fy)).json()["id"]
    for immediate in (False, True):
        assert send(client, "POST", url, entry_payload(fy, amount=bad, validate_immediately=immediate)).status_code == 422
    assert send(client, "PUT", f"{url}/{entry}", entry_payload(fy, amount=bad)).status_code == 422
    with SessionLocal() as db:
        assert [l.debit for l in db.query(EntryLine).join(JournalEntry).filter(JournalEntry.company_id == cid)] == [100.0, 0.0]
    assert set(screens(client, cid, fy).values()) == {200}


def test_other_forms_refuse_it_too(client, dossier):
    cid, fy = dossier
    asset = {"name": "PC", "acquisition_date": "2025-01-10", "acquisition_value": float("nan")}
    assert send(client, "POST", f"/api/companies/{cid}/continuous/assets", asset).status_code == 422
    assert send(client, "PUT", f"/api/companies/{cid}", {"capital_social": float("inf")}).status_code == 422


def test_the_database_refuses_it_whatever_the_path(client, dossier):
    cid, fy = dossier
    entry = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy)).json()["id"]
    for bad in (float("nan"), float("inf")):
        with SessionLocal() as db:
            db.query(EntryLine).filter(EntryLine.entry_id == entry).first().debit = bad
            with pytest.raises(StatementError):
                db.commit()


def test_file_readers_do_not_take_nan_for_an_amount():
    for raw in ("nan", "NaN", "inf", "-Infinity"):
        assert _parse_fec_amount(raw) == 0.0
        with pytest.raises(ValueError):
            parse_amount(raw)
        assert _parse_amount_fr(raw) is None


def test_a_dossier_already_damaged_opens_again(client, dossier):
    """SQLite range NaN comme une valeur vide : l'écriture doit rester visible pour être corrigée ou supprimée."""
    cid, fy = dossier
    url = f"/api/companies/{cid}/entries"
    entry = client.post(url, json=entry_payload(fy)).json()["id"]
    with SessionLocal() as db:
        db.execute(text("UPDATE entry_lines SET debit = NULL WHERE entry_id = :id AND debit > 0"), {"id": entry})
        db.execute(text("UPDATE entry_lines SET credit = 9e999 WHERE entry_id = :id AND credit > 0"), {"id": entry})
        db.commit()
    mark_as_older_version()
    with TestClient(app, raise_server_exceptions=False) as restarted:
        assert set(screens(restarted, cid, fy).values()) == {200}, screens(restarted, cid, fy)
        assert restarted.put(f"{url}/{entry}", json=entry_payload(fy)).status_code == 200


def test_an_unreadable_entry_validated_by_an_older_version_does_not_block_the_screens(client, dossier):
    """NaN des deux côtés : l'ancienne version laissait valider, et une écriture validée ne se corrige plus."""
    cid, fy = dossier
    url = f"/api/companies/{cid}/entries"
    entry = client.post(url, json=entry_payload(fy)).json()["id"]
    with SessionLocal() as db:
        db.execute(text("UPDATE entry_lines SET debit = NULL, credit = NULL WHERE entry_id = :id"), {"id": entry})
        db.commit()
    assert client.post(f"{url}/{entry}/validate").status_code == 400  # refusé aujourd'hui : on force l'ancien état
    with SessionLocal() as db:
        lift_database_guards(db)
        db.execute(text("UPDATE journal_entries SET status = 'VALIDE' WHERE id = :id"), {"id": entry})
        db.commit()
    with TestClient(app, raise_server_exceptions=False) as restarted:
        assert set(screens(restarted, cid, fy).values()) == {200}, screens(restarted, cid, fy)
        assert restarted.get(f"/api/companies/{cid}/fec/validate?fiscal_year_id={fy}").status_code == 200
        assert restarted.get(f"/api/companies/{cid}/v3/revision?fiscal_year_id={fy}").status_code == 200
        assert restarted.post(f"{url}/{entry}/extourne", json={}).status_code != 500


# --- 6. Lettrage ---


@pytest.fixture
def paid(client, dossier):
    """Une facture client et son règlement, lettrés."""
    cid, fy = dossier
    invoice = post_entry(client, cid, fy, "2025-03-01", [("411000", 120, "C1"), ("706000", -120)])
    payment = post_entry(client, cid, fy, "2025-03-20", [("512000", 120), ("411000", -120, "C1")])
    ids = [l["id"] for e in (invoice, payment) for l in e["lines"] if l["account_num"] == "411000"]
    res = client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": ids})
    assert res.status_code == 200, res.text
    assert len(letters(cid)) == 2
    return cid, fy, payment


def payment_payload(fy, amount=120, aux="C1", label="Virement"):
    line = {"line_label": label, "debit": 0, "credit": 0}
    return {
        "fiscal_year_id": fy, "journal_code": "OD", "ecriture_date": "2025-03-21", "piece_ref": "P", "label": label,
        "lines": [{**line, "account_num": "512000", "debit": amount}, {**line, "account_num": "411000", "comp_aux_num": aux, "credit": amount}],
    }


def test_deleting_a_payment_reopens_the_invoice(client, paid):
    cid, fy, payment = paid
    assert client.delete(f"/api/companies/{cid}/entries/{payment['id']}").status_code == 200
    assert letters(cid) == []


@pytest.mark.parametrize("change", [{"amount": 50}, {"aux": "C2"}])
def test_changing_the_paid_line_reopens_the_invoice(client, paid, change):
    cid, fy, payment = paid
    assert client.put(f"/api/companies/{cid}/entries/{payment['id']}", json=payment_payload(fy, **change)).status_code == 200
    assert letters(cid) == []


def test_changing_only_the_label_keeps_lettrage_and_pointage(client, paid):
    cid, fy, payment = paid
    with SessionLocal() as db:
        db.query(EntryLine).filter(EntryLine.entry_id == payment["id"]).update({"is_pointed": True})
        db.commit()
    assert client.put(f"/api/companies/{cid}/entries/{payment['id']}", json=payment_payload(fy, label="Autre")).status_code == 200
    assert len(letters(cid)) == 2
    with SessionLocal() as db:
        lines = db.query(EntryLine).filter(EntryLine.entry_id == payment["id"]).all()
        assert [l.is_pointed for l in lines] == [True, True]
        assert all(l.date_let for l in lines if l.ecriture_let)


def test_reclassifying_one_side_reopens_the_other(client, paid):
    from app.services.revision import reclassify_single_line

    cid, fy, payment = paid
    line = next(l["id"] for l in payment["lines"] if l["account_num"] == "411000")
    with SessionLocal() as db:
        reclassify_single_line(db, cid, line, "467000")
    assert letters(cid) == []


def test_reclassifying_both_sides_keeps_the_lettrage(client, paid):
    from app.services.imports_mass import mass_reclassify_account

    cid, fy, _payment = paid
    with SessionLocal() as db:
        mass_reclassify_account(db, cid, fy, "411000", "411100")
    assert [l[0] for l in letters(cid)] == ["411100", "411100"]


def test_the_lettrage_of_a_closed_year_is_not_undone(client, paid):
    cid, fy, _ = paid
    url = f"/api/companies/{cid}"
    invoice = post_entry(client, cid, fy, "2025-12-01", [("411000", 60, "C1"), ("706000", -60)])
    nxt = client.post(f"{url}/fiscal-years", json={"label": "2026", "millesime": 2026, "start_date": "2026-01-01", "end_date": "2026-12-31"})
    assert nxt.status_code == 200, nxt.text
    late = post_entry(client, cid, nxt.json()["id"], "2026-01-05", [("512000", 60), ("411000", -60, "C1")])
    ids = [l["id"] for e in (invoice, late) for l in e["lines"] if l["account_num"] == "411000"]
    assert client.post(f"{url}/lettrage", json={"line_ids": ids}).status_code == 200
    with SessionLocal() as db:
        db.execute(text("UPDATE fiscal_years SET is_closed = 1 WHERE id = :id"), {"id": fy})
        db.commit()
    assert client.delete(f"{url}/entries/{late['id']}").status_code == 400
    assert len(letters(cid)) == 4


def test_a_letter_left_alone_by_an_older_version_is_reported(client, paid):
    cid, _fy, payment = paid
    with SessionLocal() as db:
        db.execute(text("DELETE FROM entry_lines WHERE entry_id = :id"), {"id": payment["id"]})
        db.execute(text("DELETE FROM journal_entries WHERE id = :id"), {"id": payment["id"]})
        db.commit()
    items = [i for d in client.get("/api/system/data-checkup").json()["dossiers"] if d["company_id"] == cid for i in d["items"]]
    assert [(i["count"], i["action"]) for i in items if i["code"] == "LETTRAGE_SEUL"] == [(1, "VERIFIER")]


def test_a_bank_move_can_be_booked_again_after_its_entry_is_deleted(client, dossier):
    cid, fy = dossier
    with SessionLocal() as db:
        tx = BankTransaction(company_id=cid, booking_date=date(2025, 5, 2), source_channel="CSV", external_id="X1", dedup_hash="h", label="LOYER", amount_cents=-50000, suggested_account="613200")
        db.add(tx)
        db.commit()
        tx_id = tx.id
    url = f"/api/companies/{cid}/banking/transactions/book-batch"
    body = {"fiscal_year_id": fy, "items": [{"tx_id": tx_id}]}
    for _ in range(2):
        assert client.post(url, json=body).status_code == 200
        (entry,) = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy}").json()
        assert client.delete(f"/api/companies/{cid}/entries/{entry['id']}").status_code == 200
