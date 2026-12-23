"""Lot 2 de l'audit : numérotation, dates, contrôle du FEC et scellement des écritures."""
import threading
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.main import app
from app.models import AuditChainBlock, Company, FiscalYear, JournalEntry

from helpers import entry_payload, lift_database_guards, new_company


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
    return res.json()


def validate(client, cid, entry_id):
    return client.post(f"/api/companies/{cid}/entries/{entry_id}/validate").json()


def fec_report(client, cid, fy):
    return client.get(f"/api/companies/{cid}/fec/validate?fiscal_year_id={fy}").json()


def test_deleting_a_draft_leaves_neither_gap_nor_duplicate(client, dossier):
    cid, fy = dossier
    a, b, c = (create(client, cid, fy, day=f"2025-03-1{i}") for i in range(3))
    assert a["ecriture_num"].startswith("OD-BR-")
    assert validate(client, cid, a["id"])["ecriture_num"] == "OD-2025-00001"
    assert client.delete(f"/api/companies/{cid}/entries/{b['id']}").status_code == 200
    assert validate(client, cid, c["id"])["ecriture_num"] == "OD-2025-00002"
    assert create(client, cid, fy, validate_immediately=True)["ecriture_num"] == "OD-2025-00003"
    report = fec_report(client, cid, fy)
    assert report["dgfip_compliant"] is True and report["errors"] == [] and report["warnings"] == []


def test_validate_all_numbers_entries_by_date(client, dossier):
    cid, fy = dossier
    for day in ("2025-06-01", "2025-02-01", "2025-04-01"):
        create(client, cid, fy, day=day)
    assert client.post(f"/api/companies/{cid}/entries/validate-all?fiscal_year_id={fy}").json()["validated_count"] == 3
    entries = sorted(client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy}").json(), key=lambda e: e["ecriture_num"])
    assert [e["ecriture_date"] for e in entries] == ["2025-02-01", "2025-04-01", "2025-06-01"]


def test_concurrent_validations_get_distinct_numbers(client, dossier):
    cid, fy = dossier
    ids = [create(client, cid, fy)["id"] for _ in range(16)]
    threads = [threading.Thread(target=validate, args=(client, cid, i)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with SessionLocal() as db:
        nums = sorted(n for (n,) in db.query(JournalEntry.ecriture_num).filter(JournalEntry.company_id == cid))
    assert nums == [f"OD-2025-{i:05d}" for i in range(1, 17)]
    assert client.get(f"/api/companies/{cid}/paf-chain").json()["is_intact"] is True


def test_dates_outside_the_fiscal_year_are_refused(client, dossier):
    cid, fy = dossier
    res = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy, day="2031-01-01"))
    assert res.status_code == 400 and "hors de l'exercice" in res.json()["detail"]
    e = create(client, cid, fy)
    assert client.put(f"/api/companies/{cid}/entries/{e['id']}", json=entry_payload(fy, day="2024-12-31")).status_code == 400


def test_valid_date_is_the_day_of_validation(client, dossier):
    cid, fy = dossier
    e = create(client, cid, fy, validate_immediately=True)
    assert e["valid_date"] == str(date.today()) and e["ecriture_date"] == "2025-03-10"


def test_reversal_goes_to_the_fiscal_year_of_its_date(client, dossier):
    cid, fy = dossier
    e = create(client, cid, fy, validate_immediately=True)
    url = f"/api/companies/{cid}/entries/{e['id']}/extourne"
    assert client.post(url, json={"extourne_date": "2026-01-01"}).status_code == 400
    nxt = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "2026", "millesime": 2026, "start_date": "2026-01-01", "end_date": "2026-12-31"},
    ).json()
    assert client.post(url, json={"extourne_date": "2026-01-01"}).json()["fiscal_year_id"] == nxt["id"]


def test_closed_year_draft_cannot_be_deleted_or_validated(client, dossier):
    cid, fy = dossier
    e = create(client, cid, fy)
    with SessionLocal() as db:
        db.get(FiscalYear, fy).is_closed = True
        db.commit()
    assert client.delete(f"/api/companies/{cid}/entries/{e['id']}").status_code == 400
    assert client.post(f"/api/companies/{cid}/entries/{e['id']}/validate").status_code == 400


def test_fec_fields_cannot_break_the_columns(client, dossier):
    cid, fy = dossier
    create(client, cid, fy, piece_ref="A\tB\r\nC|D", validate_immediately=True)
    for sep in ("\t", "|"):
        raw = client.get(f"/api/companies/{cid}/fec/download", params={"fiscal_year_id": fy, "separator": sep}).content.decode("utf-8-sig")
        rows = raw.split("\r\n")
        used = "\t" if "\t" in rows[0] else "|"
        assert len(rows) == 3 and all(len(r.split(used)) == 18 for r in rows)


def test_fec_with_drafts_is_not_reported_as_compliant(client, dossier):
    cid, fy = dossier
    create(client, cid, fy)
    report = fec_report(client, cid, fy)
    assert report["dgfip_compliant"] is False and report["draft_entries_count"] == 1


def test_fec_reports_missing_numbers(client, dossier):
    cid, fy = dossier
    e = [create(client, cid, fy, validate_immediately=True) for _ in range(3)][1]
    with SessionLocal() as db:
        lift_database_guards(db)
        db.delete(db.get(JournalEntry, e["id"]))
        db.commit()
    report = fec_report(client, cid, fy)
    assert report["dgfip_compliant"] is False
    assert any("OD-2025-00002" in w for w in report["warnings"])
    paf = client.get(f"/api/companies/{cid}/paf-chain").json()
    assert paf["is_intact"] is False and "disparue" in paf["anomalies"][0]


@pytest.mark.parametrize(
    "tampering",
    [
        "UPDATE entry_lines SET account_num = '625100' WHERE entry_id = :id AND debit > 0",
        "UPDATE entry_lines SET debit = debit * 2, credit = credit * 2 WHERE entry_id = :id",
        "UPDATE journal_entries SET ecriture_date = '2025-12-31' WHERE id = :id",
    ],
)
def test_changing_a_validated_entry_breaks_the_audit_trail(client, dossier, tampering):
    cid, fy = dossier
    e = create(client, cid, fy, validate_immediately=True)
    assert client.get(f"/api/companies/{cid}/paf-chain").json()["is_intact"] is True
    with SessionLocal() as db:
        lift_database_guards(db)
        db.execute(text(tampering), {"id": e["id"]})
        db.commit()
    paf = client.get(f"/api/companies/{cid}/paf-chain").json()
    assert paf["is_intact"] is False and e["ecriture_num"] in paf["anomalies"][0]


def test_lettrage_does_not_break_the_audit_trail(client, dossier):
    cid, fy = dossier
    e = create(client, cid, fy, validate_immediately=True)
    with SessionLocal() as db:
        db.execute(text("UPDATE entry_lines SET ecriture_let='AA', is_pointed=1 WHERE entry_id=:id"), {"id": e["id"]})
        db.commit()
    assert client.get(f"/api/companies/{cid}/paf-chain").json()["is_intact"] is True


def test_old_duplicates_are_reported_then_renumbered_with_a_trace(client, dossier):
    cid, fy = dossier
    first, second = (create(client, cid, fy, validate_immediately=True) for _ in range(2))
    with SessionLocal() as db:
        db.execute(text("DROP INDEX uq_journal_entries_num_valide"))
        db.execute(text("UPDATE journal_entries SET ecriture_num='OD-2025-00001' WHERE id=:id"), {"id": second["id"]})
        db.commit()
    assert any("utilisé par 2" in e for e in fec_report(client, cid, fy)["errors"])
    report = client.post("/api/system/data-checkup/clean").json()
    assert "NUMEROS_EN_DOUBLE" in {i["code"] for d in report["dossiers"] if d["company_id"] == cid for i in d["items"]}
    with SessionLocal() as db:
        assert db.get(JournalEntry, first["id"]).ecriture_num == "OD-2025-00001"
        assert db.get(JournalEntry, second["id"]).ecriture_num == "OD-2025-00002"
        assert db.query(AuditChainBlock).filter_by(company_id=cid, event_type="CORRECTION_NUMEROTATION").count() == 1
        with pytest.raises(IntegrityError):
            db.execute(text("UPDATE journal_entries SET ecriture_num='OD-2025-00001' WHERE id=:id"), {"id": second["id"]})
    assert fec_report(client, cid, fy)["dgfip_compliant"] is True
    assert client.get(f"/api/companies/{cid}/paf-chain").json()["is_intact"] is True


def test_duplicates_of_a_demo_company_are_fixed_without_touching_its_simulated_data(client, dossier, monkeypatch):
    """Un doublon laissé dans un dossier de démonstration empêchait l'index unique pour toute la base."""
    cid, fy = dossier
    first, second = (create(client, cid, fy, validate_immediately=True) for _ in range(2))
    old_iban = "FR7630006000011234567890189"  # signalé et effacé dans un dossier réel
    with SessionLocal() as db:
        company = db.get(Company, cid)
        monkeypatch.setattr("app.services.cabinet.DEMO_SIRENS", frozenset({company.siren}))
        company.iban = old_iban
        db.execute(text("DROP INDEX uq_journal_entries_num_valide"))
        db.execute(text("UPDATE journal_entries SET ecriture_num='OD-2025-00001' WHERE id=:id"), {"id": second["id"]})
        db.commit()
    for report in (client.get("/api/system/data-checkup"), client.post("/api/system/data-checkup/clean")):
        items = [i for d in report.json()["dossiers"] if d["company_id"] == cid for i in d["items"]]
        assert [i["code"] for i in items] == ["NUMEROS_EN_DOUBLE"]
    with SessionLocal() as db:
        assert db.get(JournalEntry, first["id"]).ecriture_num == "OD-2025-00001"
        assert db.get(JournalEntry, second["id"]).ecriture_num == "OD-2025-00002"
        assert db.get(Company, cid).iban == old_iban
        assert db.execute(text("SELECT 1 FROM sqlite_master WHERE name='uq_journal_entries_num_valide'")).scalar() == 1
    assert client.get(f"/api/companies/{cid}/paf-chain").json()["is_intact"] is True


def test_fec_import_outside_the_year_is_refused_as_a_whole(client, dossier):
    cid, fy = dossier
    create(client, cid, fy, validate_immediately=True)
    raw = client.get(f"/api/companies/{cid}/fec/download?fiscal_year_id={fy}").content
    other = new_company(client, initial_millesime=2026)
    res = client.post(
        f"/api/companies/{other['id']}/v3/import-fec?fiscal_year_id={other['fiscal_years'][0]['id']}",
        files={"file": ("x.txt", raw, "text/plain")},
    )
    assert res.status_code == 400 and "Aucune écriture" in res.json()["detail"]
