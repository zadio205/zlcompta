"""Audit de la base : ce que deux actions simultanées ou une suppression ne doivent pas abîmer."""
import json
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal, engine
from app.main import app
from app.models import (
    BankTransaction,
    EntryLine,
    ExpenseReport,
    FiscalYear,
    GedDocument,
    JournalEntry,
    RevisionCycle,
    TaxFormAdjustment,
)
from app.schemas import JournalEntryCreate
from app.services import accounting, closing
from app.services.data_checkup import remove_empty_duplicates
from app.services.revision import _default_guide_items
from app.services.paf import verify_audit_chain

from helpers import mark_as_older_version
from helpers import entry_payload, new_company


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def dossier(client):
    c = new_company(client)
    return c["id"], c["fiscal_years"][0]["id"]


def create(client, cid, fy, **kw):
    res = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy, **kw))
    assert res.status_code == 200, res.text
    return res.json()["id"]


def together(*calls):
    """Lance les appels au même moment et renvoie leurs résultats."""
    barrier, results = threading.Barrier(len(calls)), [None] * len(calls)

    def run(i, call):
        barrier.wait()
        results[i] = call()

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return results


def add_row(row) -> int:
    with SessionLocal() as db:
        db.add(row)
        db.commit()
        return row.id


def bank_move(cid: int, **fields) -> int:
    values = dict(source_channel="CSV", external_id="X1", dedup_hash="h", label="LOYER", amount_cents=-50000, suggested_account="613200")
    from datetime import date

    return add_row(BankTransaction(company_id=cid, booking_date=date(2025, 5, 2), **{**values, **fields}))


# --- 1. Clôture ---


def test_closing_twice_at_once_opens_the_next_year_once(client, dossier):
    cid, fy = dossier
    for _ in range(3):
        create(client, cid, fy)
    url = f"/api/companies/{cid}/fiscal-years/{fy}/close"
    headers = {"X-ZL-Role": "EXPERT_COMPTABLE", "X-ZL-Actor": "Test"}
    responses = together(*[lambda: client.post(url, json={}, headers=headers)] * 2)
    assert sorted(r.status_code for r in responses) == [200, 400], [r.text for r in responses]
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter_by(company_id=cid, journal_code="AN").count() == 1
        assert db.query(FiscalYear).filter_by(company_id=cid).count() == 2


def test_interrupted_closing_changes_nothing(client, dossier, monkeypatch):
    cid, fy = dossier
    for _ in range(4):
        create(client, cid, fy)
    real = closing.validate_all_open_entries

    def fails_once_validated(*args, **kwargs):
        assert real(*args, **kwargs) == 4
        raise RuntimeError("coupure")

    monkeypatch.setattr(closing, "validate_all_open_entries", fails_once_validated)
    with SessionLocal() as db, pytest.raises(RuntimeError):
        closing.close_fiscal_year_and_open_next(db, cid, fy)
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter_by(company_id=cid, status="VALIDE").count() == 0
        assert db.get(FiscalYear, fy).is_closed is False


# --- 2. Liens vers une écriture supprimée ---


def test_deleting_an_entry_frees_what_was_attached_to_it(client, dossier):
    from datetime import date

    cid, fy = dossier
    entry = create(client, cid, fy)
    doc = add_row(GedDocument(company_id=cid, filename="a.pdf", file_path="/x/a.pdf", linked_entry_id=entry, status="COMPTABILISE"))
    move = bank_move(cid, reconciled=True, linked_entry_id=entry)
    report = add_row(
        ExpenseReport(
            company_id=cid, fiscal_year_id=fy, employee_name="A", report_date=date(2025, 3, 1), expense_type="REPAS",
            description="x", amount_ttc=10.0, status="COMPTABILISE", linked_entry_id=entry,
        )
    )
    assert client.delete(f"/api/companies/{cid}/entries/{entry}").status_code == 200
    assert create(client, cid, fy) == entry  # SQLite réutilise l'identifiant : le lien ne doit pas suivre
    with SessionLocal() as db:
        doc, move, report = db.get(GedDocument, doc), db.get(BankTransaction, move), db.get(ExpenseReport, report)
        assert (doc.linked_entry_id, doc.status) == (None, "A_TRAITER")
        assert (move.linked_entry_id, move.reconciled) == (None, False)
        assert (report.linked_entry_id, report.status) == (None, "SOUMIS")


def test_links_broken_by_an_older_version_are_freed_at_startup(client, dossier):
    cid, _fy = dossier
    move = bank_move(cid, reconciled=True, linked_entry_id=987654)
    mark_as_older_version()
    with TestClient(app):
        pass
    with SessionLocal() as db:
        assert (db.get(BankTransaction, move).linked_entry_id, db.get(BankTransaction, move).reconciled) == (None, False)


# --- 3. Écriture validée ---


def _validate_during(monkeypatch, cid, entry_id):
    """Fait valider l'écriture par quelqu'un d'autre pendant qu'une première action est en cours."""
    real, result = accounting._check_entry_date, []

    def validate_elsewhere():
        with SessionLocal() as other:
            accounting.validate_entry(other, cid, entry_id)

    def check(fy, day):
        real(fy, day)
        if not result:
            result.append(threading.Thread(target=validate_elsewhere))
            result[0].start()
            result[0].join(timeout=0.5)

    monkeypatch.setattr(accounting, "_check_entry_date", check)
    return result


def test_an_edit_never_lands_on_an_entry_validated_meanwhile(client, dossier, monkeypatch):
    cid, fy = dossier
    entry = create(client, cid, fy)
    other = _validate_during(monkeypatch, cid, entry)
    with SessionLocal() as db:
        accounting.update_open_entry(db, cid, entry, JournalEntryCreate(**entry_payload(fy, amount=777.0)))
    other[0].join()
    with SessionLocal() as db:
        assert db.get(JournalEntry, entry).status == "VALIDE"
        assert verify_audit_chain(db, cid)["is_intact"] is True


def test_editing_and_validating_at_once_keeps_the_audit_trail_intact(client, dossier):
    cid, fy = dossier
    for _ in range(10):
        url = f"/api/companies/{cid}/entries/{create(client, cid, fy)}"
        edited, validated = together(
            lambda: client.put(url, json=entry_payload(fy, amount=777.0)), lambda: client.post(f"{url}/validate")
        )
        assert validated.status_code == 200 and edited.status_code in (200, 400)
    assert client.get(f"/api/companies/{cid}/paf-chain").json()["is_intact"] is True


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE entry_lines SET debit = 1 WHERE entry_id = :id",
        "UPDATE entry_lines SET tva_rate = 5.5 WHERE entry_id = :id",
        "DELETE FROM entry_lines WHERE entry_id = :id",
        "UPDATE journal_entries SET ecriture_date = '2025-12-31' WHERE id = :id",
        "UPDATE journal_entries SET status = 'OUVERTE' WHERE id = :id",
    ],
)
def test_the_database_itself_refuses_to_change_a_validated_entry(client, dossier, sql):
    cid, fy = dossier
    entry = create(client, cid, fy, validate_immediately=True)
    with SessionLocal() as db, pytest.raises(IntegrityError, match="contre-passation"):
        db.execute(text(sql), {"id": entry})


def test_the_guards_are_back_after_a_reset(client):
    assert client.post("/api/system/reset").status_code == 200
    with engine.connect() as conn:
        names = {n for (n,) in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))}
    assert {"trg_entry_deleted_links", "trg_validated_entry_update", "trg_validated_line_update"} <= names


# --- 4. Comptabilisation en double ---


def test_booking_a_bank_move_twice_at_once_creates_one_entry(client, dossier):
    cid, fy = dossier
    for i in range(5):
        body = {"fiscal_year_id": fy, "items": [{"tx_id": bank_move(cid, external_id=f"X{i}")}]}
        url = f"/api/companies/{cid}/banking/transactions/book-batch"
        assert [r.status_code for r in together(*[lambda: client.post(url, json=body)] * 2)] == [200, 200]
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter_by(company_id=cid).count() == 5


def test_booking_an_invoice_twice_at_once_creates_one_entry(client, dossier):
    cid, fy = dossier
    doc = add_row(GedDocument(company_id=cid, filename="f.pdf", file_path="/x/f.pdf", ocr_summary='{"issue_date": "2025-03-03", "amount_ht": 100, "amount_ttc": 120}'))
    body = {"fiscal_year_id": fy, "items": [{"doc_id": doc}]}
    url = f"/api/companies/{cid}/v3/ged/book-batch"
    responses = together(*[lambda: client.post(url, json=body)] * 2)
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter_by(company_id=cid).count() == 1


# --- 10. Fiches uniques ---


def test_opening_the_same_page_together_creates_each_record_once(client, dossier):
    cid, fy = dossier
    for path in ("v3/revision", "tax-forms"):
        url = f"/api/companies/{cid}/{path}?fiscal_year_id={fy}"
        assert {r.status_code for r in together(*[lambda: client.get(url)] * 6)} == {200}
    with SessionLocal() as db:
        codes = [c.cycle_code for c in db.query(RevisionCycle).filter_by(company_id=cid)]
        assert codes and len(codes) == len(set(codes))
        assert db.query(TaxFormAdjustment).filter_by(company_id=cid).count() == 1


def test_a_customised_checklist_is_kept_even_without_answers(client, dossier):
    cid, fy = dossier
    cycle = {"company_id": cid, "fiscal_year_id": fy, "cycle_code": "A", "label": "A", "account_prefixes": "5"}
    guide = json.dumps([{"question": "Contrôle propre au dossier", "answer": "NON_TRAITE", "comment": ""}])
    with SessionLocal() as db:
        db.execute(text("DROP INDEX IF EXISTS uq_revision_cycles_code"))
        db.add_all([RevisionCycle(**cycle), RevisionCycle(**cycle, guide_json=json.dumps(_default_guide_items("A"))), RevisionCycle(**cycle, guide_json=guide)])
        db.commit()
        remove_empty_duplicates(db)
        assert [c.guide_json for c in db.query(RevisionCycle).filter_by(company_id=cid)] == [guide]


def test_old_duplicates_are_cleaned_without_losing_any_work(client, dossier):
    cid, fy = dossier

    def cycle(code, comment=""):
        return RevisionCycle(company_id=cid, fiscal_year_id=fy, cycle_code=code, label=code, account_prefixes="5", reviewer_comment=comment)

    with SessionLocal() as db:
        db.execute(text("DROP INDEX uq_revision_cycles_code"))
        db.add_all([cycle("A"), cycle("A", "vu"), cycle("B"), cycle("B"), cycle("C", "un"), cycle("C", "deux")])
        db.commit()
        remove_empty_duplicates(db)
        kept = sorted((c.cycle_code, c.reviewer_comment) for c in db.query(RevisionCycle).filter_by(company_id=cid))
        assert kept == [("A", "vu"), ("B", ""), ("C", "deux"), ("C", "un")]
        items = [i for d in client.get("/api/system/data-checkup").json()["dossiers"] if d["company_id"] == cid for i in d["items"]]
        assert [i["count"] for i in items if i["code"] == "FICHES_EN_DOUBLE"] == [1]
        db.query(RevisionCycle).filter_by(company_id=cid, reviewer_comment="un").delete()
        db.commit()
        remove_empty_duplicates(db)
        db.add(cycle("A"))
        with pytest.raises(IntegrityError):
            db.commit()
