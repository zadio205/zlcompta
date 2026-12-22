"""Structure de la base : unicité, protections, mises à jour versionnées, piste d'audit signée et restauration d'un dossier."""
import io
import json
import sqlite3
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import migrations
from app.database import BACKUPS_DIR, DB_PATH, SessionLocal, engine
from app.main import app
from app.models import Account, AuditChainBlock, AuditChainHead, EntryLine, Journal, JournalEntry, ThirdParty

from helpers import entry_payload, lift_database_guards, mark_as_older_version, new_company, post_entry


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture()
def dossier(client):
    c = new_company(client)
    return c["id"], c["fiscal_years"][0]["id"]


def _validated(client, cid, fy, count=1):
    return [
        client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy, validate_immediately=True)).json()["id"] for _ in range(count)
    ]


def _chain(client, cid):
    return client.get(f"/api/companies/{cid}/paf-chain").json()


def _tamper(*statements):
    with SessionLocal() as db:
        lift_database_guards(db)
        for sql in statements:
            db.execute(text(sql))
        db.commit()


# --- Unicité et protections de la base ---


@pytest.mark.parametrize(
    "build",
    [
        lambda cid: Account(company_id=cid, number="606400", label="Bis", account_class=6, category="CHARGES"),
        lambda cid: Journal(company_id=cid, code="OD", label="Bis", journal_type="OD"),
    ],
    ids=["compte", "journal"],
)
def test_no_double_reference_in_a_dossier(dossier, build):
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.add(build(dossier[0]))
        db.commit()


def test_a_double_third_party_gets_a_clear_answer(client, dossier):
    url = f"/api/companies/{dossier[0]}/v3/crm/third-parties"
    party = {"party_type": "CLIENT", "code_aux": "C-DUPONT", "name": "Dupont"}
    assert client.post(url, json=party).status_code == 200
    again = client.post(url, json=party)
    assert again.status_code == 409 and "existe déjà" in again.json()["detail"]
    assert client.post(url, json={**party, "party_type": "FOURNISSEUR"}).status_code == 200


def test_the_database_itself_protects_validated_entries_and_cents(client, dossier):
    cid, fy = dossier
    entry = _validated(client, cid, fy)[0]
    draft = client.post(f"/api/companies/{cid}/entries", json=entry_payload(fy)).json()["id"]
    line = "INSERT INTO entry_lines (entry_id, account_num, account_label, line_label, debit, credit) VALUES ({}, '606400', 'x', 'x', {}, 0)"
    for sql in (
        line.format(entry, 5), line.format(draft, 5.001), f"UPDATE entry_lines SET debit = 0.333 WHERE entry_id = {draft}",
        f"DELETE FROM audit_chain_blocks WHERE company_id = {cid}", f"UPDATE audit_chain_blocks SET actor_name = 'X' WHERE company_id = {cid}",
    ):
        with SessionLocal() as db, pytest.raises(IntegrityError):
            db.execute(text(sql))
    with SessionLocal() as db:  # l'application arrondit elle-même
        db.add(EntryLine(entry_id=draft, account_num="606400", account_label="x", line_label="x", debit=0.1 + 0.2, credit=0))
        db.commit()
        assert db.query(EntryLine).filter(EntryLine.entry_id == draft, EntryLine.debit == 0.3).count() == 1


# --- Mises à jour versionnées ---


def _version():
    with engine.connect() as conn:
        return conn.exec_driver_sql("PRAGMA user_version").scalar()


def test_an_older_database_is_backed_up_then_updated(client, dossier):
    cid, fy = dossier
    entry = _validated(client, cid, fy)[0]
    reversal = client.post(f"/api/companies/{cid}/entries/{entry}/extourne", json={"extourne_date": "2025-04-01"}).json()["id"]
    before = set(BACKUPS_DIR.glob("zlcompta-avant-mise-a-jour-*.zip"))
    _tamper(
        "DROP INDEX uq_accounts_number", "DROP INDEX uq_journals_code", "DROP INDEX uq_third_parties_code", "DROP INDEX uq_journal_entries_reversal",
        "ALTER TABLE journal_entries DROP COLUMN reversal_of_id", "DELETE FROM audit_chain_heads",
        f"INSERT INTO accounts (company_id, number, label, account_class, category) VALUES ({cid}, '606400', 'Double', 6, 'X')",
        f"INSERT INTO journals (company_id, code, label, journal_type) VALUES ({cid}, 'OD', 'Double', 'OD')",
        *[f"INSERT INTO third_parties (company_id, party_type, code_aux, name) VALUES ({cid}, 'CLIENT', 'C1', '{n}')" for n in ("Un", "Deux", "Trois")],
    )
    mark_as_older_version(1)
    engine.dispose()
    migrations.open_database()
    assert _version() == migrations.SCHEMA_VERSION
    (backup,) = set(BACKUPS_DIR.glob("zlcompta-avant-mise-a-jour-*.zip")) - before
    with zipfile.ZipFile(backup) as zf:
        assert zf.read("zlcompta.db")[:15] == b"SQLite format 3"
    with SessionLocal() as db:
        assert [a.label != "Double" for a in db.query(Account).filter_by(company_id=cid, number="606400")] == [True]
        assert db.query(Journal).filter_by(company_id=cid, code="OD").count() == 1
        assert [(t.name, t.code_aux) for t in db.query(ThirdParty).filter_by(company_id=cid).order_by(ThirdParty.id)] == [
            ("Un", "C1"), ("Deux", "C1-2"), ("Trois", "C1-3"),
        ]
        assert db.get(JournalEntry, reversal).reversal_of_id == entry
    assert _chain(client, cid)["is_intact"] is True
    migrations.open_database()  # déjà à jour : ni sauvegarde ni changement
    assert len(set(BACKUPS_DIR.glob("zlcompta-avant-mise-a-jour-*.zip")) - before) == 1


def test_a_failed_update_leaves_the_database_untouched(client, dossier, monkeypatch):
    def broken(conn):
        conn.exec_driver_sql("UPDATE companies SET name = 'PERDU'")
        raise RuntimeError("panne")

    version = _version()
    monkeypatch.setattr(migrations, "_STEPS", (*migrations._STEPS, broken))
    monkeypatch.setattr(migrations, "SCHEMA_VERSION", version + 1)
    with pytest.raises(RuntimeError, match="panne"):
        migrations.open_database()
    assert _version() == version
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM companies WHERE name = 'PERDU'").scalar() == 0
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM sqlite_master WHERE name = 'trg_validated_entry_update'").scalar() == 1


def test_a_database_from_a_newer_version_is_refused(client):
    version = _version()
    mark_as_older_version(version + 5)
    try:
        with pytest.raises(migrations.NewerDatabase, match="plus récente"):
            migrations.open_database()
        copy = sqlite3.connect(DB_PATH)
        copy.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        copy.close()
        raw = DB_PATH.read_bytes()
    finally:
        mark_as_older_version(version)
    res = client.post("/api/system/backup/restore", files={"file": ("z.db", raw, "application/octet-stream")})
    assert res.status_code == 400 and "plus récente" in res.json()["detail"]


# --- Piste d'audit signée ---


def test_removing_the_last_block_is_detected_even_after_new_ones(client, dossier):
    cid, fy = dossier
    _validated(client, cid, fy)
    client.put(f"/api/companies/{cid}", json={"city": "Lyon"})
    assert _chain(client, cid)["is_intact"] is True
    _tamper(f"DELETE FROM audit_chain_blocks WHERE company_id = {cid} AND block_index = (SELECT MAX(block_index) FROM audit_chain_blocks WHERE company_id = {cid})")
    assert "1 bloc(s) retiré(s) à la fin de la piste d'audit" in _chain(client, cid)["anomalies"]
    client.put(f"/api/companies/{cid}", json={"city": "Paris"})  # un nouveau bloc n'efface pas la preuve
    assert _chain(client, cid)["is_intact"] is False


def test_a_fully_recomputed_chain_is_detected(client, dossier):
    from app.services.paf import _block_hash

    cid, fy = dossier
    _validated(client, cid, fy)
    with SessionLocal() as db:
        lift_database_guards(db)
        last = db.query(AuditChainBlock).filter_by(company_id=cid).order_by(AuditChainBlock.block_index.desc()).first()
        last.actor_name = "Quelqu'un d'autre"
        last.block_hash = _block_hash(last)
        db.commit()
    assert "Fin de la piste d'audit réécrite hors de l'application" in _chain(client, cid)["anomalies"]
    _tamper(f"UPDATE audit_chain_heads SET last_hash = (SELECT block_hash FROM audit_chain_blocks WHERE company_id = {cid} ORDER BY block_index DESC LIMIT 1) WHERE company_id = {cid}")
    assert "Repère signé de la piste d'audit falsifié" in _chain(client, cid)["anomalies"]
    _tamper(f"DELETE FROM audit_chain_heads WHERE company_id = {cid}")
    assert "Repère signé de la piste d'audit absent" in _chain(client, cid)["anomalies"]


# --- Restauration d'un dossier contenant des écritures validées ---


def _backup(client, cid):
    res = client.get(f"/api/system/backup/dossiers/download?company_ids={cid}")
    assert res.status_code == 200
    return res.content


def _restore(client, raw):
    res = client.post("/api/system/backup/restore", files={"file": ("d.zip", raw, "application/zip")})
    assert res.status_code == 200, res.text
    return res.json()["restored_dossiers"][0]["id"]


def _entries(client, cid, fy):
    rows = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy}").json()
    return sorted((e["ecriture_num"], e["status"], e["label"], [(l["account_num"], l["debit"], l["credit"]) for l in e["lines"]]) for e in rows)


def test_a_dossier_goes_back_to_its_backup(client, dossier):
    cid, fy = dossier
    _validated(client, cid, fy, 3)
    raw, before = _backup(client, cid), _entries(client, cid, fy)
    _validated(client, cid, fy, 2)
    assert _restore(client, raw) == cid
    assert _entries(client, cid, fy) == before
    chain = _chain(client, cid)
    assert chain["is_intact"] is True, chain["anomalies"]
    assert chain["blocks"][0]["event_type"] == "RESTAURATION_DOSSIER" and '"blocs": 6' in chain["blocks"][0]["payload_summary"]
    # Les protections sont revenues et la numérotation reprend sans trou
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(text(f"DELETE FROM journal_entries WHERE company_id = {cid}"))
    _validated(client, cid, fy)
    assert _entries(client, cid, fy)[-1][0] == "OD-2025-00004"


def _erase(cid):
    from app.services.dossier_backup import _delete_company_rows

    with SessionLocal() as db:
        lift_database_guards(db)
        _delete_company_rows(db, cid)
        db.commit()
    migrations.open_database()


def test_a_dossier_restored_under_new_numbers_keeps_a_sound_audit_trail(client, dossier):
    cid, fy = dossier
    first = _validated(client, cid, fy, 2)[0]
    client.post(f"/api/companies/{cid}/entries/{first}/extourne", json={"extourne_date": "2025-04-01", "validate_immediately": True})
    raw, before = _backup(client, cid), _entries(client, cid, fy)
    _erase(cid)
    other = new_company(client)  # reprend les identifiants libérés
    post_entry(client, other["id"], other["fiscal_years"][0]["id"], "2025-03-10", [("606400", 5), ("512000", -5)])
    new = _restore(client, raw)
    new_fy = client.get(f"/api/companies/{new}").json()["fiscal_years"][0]["id"]
    assert (new, new_fy) != (cid, fy)
    assert _entries(client, new, new_fy) == before
    chain = _chain(client, new)
    assert chain["is_intact"] is True, chain["anomalies"]
    with SessionLocal() as db:
        reversal = db.query(JournalEntry).filter(JournalEntry.company_id == new, JournalEntry.reversal_of_id.isnot(None)).one()
        assert db.get(JournalEntry, reversal.reversal_of_id).company_id == new
        assert db.query(AuditChainHead).filter_by(company_id=new).count() == 1


def _edit_archive(raw, change):
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/data.json"):
                tables = json.loads(data)
                change(tables)
                data = json.dumps(tables).encode()
            dst.writestr(name, data)
    return out.getvalue()


@pytest.mark.parametrize("moved", [False, True], ids=["même numéro", "nouveau numéro"])
def test_an_altered_backup_does_not_become_genuine(client, dossier, moved):
    cid, fy = dossier
    _validated(client, cid, fy, 2)

    def change(tables):
        for line in tables["entry_lines"][:2]:
            line["debit"], line["credit"] = line["debit"] * 9, line["credit"] * 9

    raw = _edit_archive(_backup(client, cid), change)
    if moved:
        _erase(cid)
        other = new_company(client)
        post_entry(client, other["id"], other["fiscal_years"][0]["id"], "2025-03-10", [("606400", 5), ("512000", -5)])
    assert "Écriture OD-2025-00001 modifiée après sa validation" in _chain(client, _restore(client, raw))["anomalies"]


def test_an_old_backup_with_duplicates_can_be_restored(client, dossier):
    cid, fy = dossier
    _validated(client, cid, fy)

    def change(tables):
        for name in ("accounts", "journals"):
            tables[name].append({**tables[name][0], "id": 900000 + len(tables[name])})
        party = {"id": 1, "company_id": cid, "party_type": "CLIENT", "code_aux": "C1", "name": "Un"}
        tables["third_parties"] = [party, {**party, "id": 2, "name": "Deux"}]

    _restore(client, _edit_archive(_backup(client, cid), change))
    with SessionLocal() as db:
        assert sorted(t.code_aux for t in db.query(ThirdParty).filter_by(company_id=cid)) == ["C1", "C1-2"]


def test_a_failed_restore_keeps_the_dossier(client, dossier):
    cid, fy = dossier
    _validated(client, cid, fy, 2)
    before = _entries(client, cid, fy)

    def change(tables):
        tables["entry_lines"][0]["account_num"] = None

    res = client.post(
        "/api/system/backup/restore", files={"file": ("d.zip", _edit_archive(_backup(client, cid), change), "application/zip")}
    )
    assert res.status_code >= 400
    assert _entries(client, cid, fy) == before and _chain(client, cid)["is_intact"] is True
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(text(f"DELETE FROM journal_entries WHERE company_id = {cid}"))
