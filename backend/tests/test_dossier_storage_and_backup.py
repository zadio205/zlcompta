"""
Tests complets pour :
1. Classement physique strict par `dossiers/dossier_<id>/ged/`
2. Migration automatique idempotente des anciens fichiers `ged/c{id}_...` et `ged/{id}/...`
3. Exhaustivité de `DOSSIER_TABLES_SPEC` par rapport au schéma SQLAlchemy
4. Export ZIP sélectif 1 dossier / multi-dossiers sans fuite d'autres dossiers
5. Restauration sélective d'un dossier sans altérer les autres dossiers du cabinet
6. Restauration portable vers un autre DATA_DIR avec remapping d'IDs (linked_entry_id, GED, CRM)
7. Auto-détection dans POST /api/system/backup/restore et blocage path traversal
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import database as db_mod
from app.database import Base, get_db
from app.models import (
    Account,
    Company,
    EntryLine,
    FiscalYear,
    GedDocument,
    Journal,
    JournalEntry,
    LocalUser,
    ThirdParty,
)
from app.routers import system as system_router
from app.services.dossier_backup import (
    DOSSIER_TABLES_SPEC,
    build_dossiers_backup_zip,
    restore_dossiers_backup_zip,
)
from app.services.ged_ocr import save_ged_document
from app.services.storage import (
    get_dossier_ged_dir,
    migrate_ged_to_dossier_layout,
    resolve_ged_path,
)


def _make_isolated_env(tmp_path: Path, monkeypatch, subdir: str = "env1"):
    root = tmp_path / subdir
    data_dir = root / "data"
    backups_dir = data_dir / "backups"
    dossiers_dir = data_dir / "dossiers"
    db_path = data_dir / "zlcompta.db"
    for p in (data_dir, backups_dir, dossiers_dir, data_dir / "ged"):
        p.mkdir(parents=True, exist_ok=True)

    eng = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )

    @event.listens_for(eng, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(bind=eng)
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    monkeypatch.setattr(db_mod, "DATA_DIR", data_dir)
    monkeypatch.setattr(db_mod, "DB_PATH", db_path)
    monkeypatch.setattr(db_mod, "BACKUPS_DIR", backups_dir)
    monkeypatch.setattr(db_mod, "DOSSIERS_DIR", dossiers_dir)
    monkeypatch.setattr(db_mod, "engine", eng)
    monkeypatch.setattr(db_mod, "SessionLocal", LocalSession)

    return data_dir, backups_dir, db_path, eng, LocalSession


def _seed_sample_company(db, name: str, siren: str, piece_ref: str, amount: float = 120.0):
    c = Company(name=name, siren=siren, siret=f"{siren}00011")
    db.add(c)
    db.flush()

    fy = FiscalYear(
        company_id=c.id,
        label="2025",
        millesime=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
    )
    db.add(fy)
    db.flush()

    db.add_all(
        [
            Account(company_id=c.id, number="401000", label="Fournisseurs", account_class=4, category="PASSIF"),
            Account(company_id=c.id, number="607000", label="Achats", account_class=6, category="CHARGE"),
            Journal(company_id=c.id, code="AC", label="Achats", journal_type="ACHAT"),
            ThirdParty(company_id=c.id, party_type="FOURNISSEUR", code_aux=f"F{c.id}", name=f"Fourn {name}"),
        ]
    )
    db.flush()

    je = JournalEntry(
        company_id=c.id,
        fiscal_year_id=fy.id,
        journal_code="AC",
        journal_label="Achats",
        ecriture_num=f"AC-{c.id}-0001",
        ecriture_date=date(2025, 3, 15),
        piece_ref=piece_ref,
        piece_date=date(2025, 3, 15),
        label=f"Achat {name}",
        status="OUVERTE",
    )
    db.add(je)
    db.flush()

    db.add_all(
        [
            EntryLine(entry_id=je.id, account_num="607000", account_label="Achats", line_label=f"Achat {name}", debit=amount, credit=0.0),
            EntryLine(entry_id=je.id, account_num="401000", account_label="Fournisseurs", line_label=f"Fourn {name}", debit=0.0, credit=amount),
        ]
    )
    db.flush()

    doc = save_ged_document(
        db=db,
        company_id=c.id,
        fiscal_year_id=fy.id,
        folder="ANNUEL",
        category="ACHATS",
        filename=f"{piece_ref}.pdf",
        mime_type="application/pdf",
        file_bytes=f"%PDF-1.4\n{name} {piece_ref} {amount}".encode("utf-8"),
        run_ocr=False,
    )
    doc.linked_entry_id = je.id
    doc.status = "COMPTABILISE"
    db.commit()
    db.refresh(c)
    db.refresh(doc)
    return c, fy, je, doc


def test_dossier_tables_spec_is_exhaustive():
    spec_names = {s.name for s in DOSSIER_TABLES_SPEC}
    for tname, table in Base.metadata.tables.items():
        if tname in ("mcp_call_logs", "audit_chain_heads"):  # le repère de la piste d'audit est refait à la restauration
            continue
        if tname == "companies" or "company_id" in table.columns:
            assert tname in spec_names, f"Table {tname} manquante dans DOSSIER_TABLES_SPEC"
    assert "entry_lines" in spec_names
    assert "crm_opportunity_history" in spec_names


def test_ged_saved_in_strict_dossier_layout(tmp_path, monkeypatch):
    data_dir, _, _, eng, LocalSession = _make_isolated_env(tmp_path, monkeypatch)
    with LocalSession() as db:
        c1, _, _, d1 = _seed_sample_company(db, "Alpha SAS", "111111118", "FA-A1", 100.0)
        c2, _, _, d2 = _seed_sample_company(db, "Beta SAS", "222222226", "FA-B1", 200.0)

        p1 = Path(d1.file_path).resolve()
        p2 = Path(d2.file_path).resolve()

        expected_dir_1 = (data_dir / "dossiers" / f"dossier_{c1.id}" / "ged").resolve()
        expected_dir_2 = (data_dir / "dossiers" / f"dossier_{c2.id}" / "ged").resolve()

        assert p1.is_file() and p1.is_relative_to(expected_dir_1)
        assert p2.is_file() and p2.is_relative_to(expected_dir_2)
        assert not p1.is_relative_to(expected_dir_2)
        # Aucun fichier ne doit être déposé à la racine de legacy `ged/`
        legacy_files = [f for f in (data_dir / "ged").rglob("*") if f.is_file()]
        assert legacy_files == []
    eng.dispose()


def test_migrate_legacy_ged_layout_is_idempotent(tmp_path, monkeypatch):
    data_dir, _, _, eng, LocalSession = _make_isolated_env(tmp_path, monkeypatch)
    with LocalSession() as db:
        c1 = Company(name="Legacy A", siren="333333334", siret="33333333400011")
        c2 = Company(name="Legacy B", siren="444444442", siret="44444444200011")
        db.add_all([c1, c2])
        db.flush()

        # Simule les 2 anciens emplacements : `ged/c1_...` et `ged/2/...`
        f_flat = data_dir / "ged" / f"c{c1.id}_20250101_1234_old1.pdf"
        f_flat.write_bytes(b"LEGACY_FLAT_CONTENT")
        f_sub_dir = data_dir / "ged" / str(c2.id)
        f_sub_dir.mkdir(parents=True, exist_ok=True)
        f_sub = f_sub_dir / "old2.pdf"
        f_sub.write_bytes(b"LEGACY_SUB_CONTENT")

        d1 = GedDocument(company_id=c1.id, filename="old1.pdf", file_path=str(f_flat))
        d2 = GedDocument(company_id=c2.id, filename="old2.pdf", file_path=str(f_sub))
        db.add_all([d1, d2])
        db.commit()

        res1 = migrate_ged_to_dossier_layout(db)
        assert res1 == {"migrated": 2, "already_organized": 0, "missing": 0}

        db.refresh(d1)
        db.refresh(d2)
        assert Path(d1.file_path).resolve().is_relative_to(get_dossier_ged_dir(c1.id).resolve())
        assert Path(d2.file_path).resolve().is_relative_to(get_dossier_ged_dir(c2.id).resolve())
        assert Path(d1.file_path).read_bytes() == b"LEGACY_FLAT_CONTENT"
        assert Path(d2.file_path).read_bytes() == b"LEGACY_SUB_CONTENT"
        assert not f_flat.exists()
        assert not f_sub.exists()

        # Second appel : strictement idempotent
        res2 = migrate_ged_to_dossier_layout(db)
        assert res2 == {"migrated": 0, "already_organized": 2, "missing": 0}
    eng.dispose()


def test_selective_backup_single_and_multi_excludes_other_dossiers(tmp_path, monkeypatch):
    _, _, _, eng, LocalSession = _make_isolated_env(tmp_path, monkeypatch)
    with LocalSession() as db:
        c1, _, _, _ = _seed_sample_company(db, "Un", "555555556", "FA-1")
        c2, _, _, _ = _seed_sample_company(db, "Deux", "555555564", "FA-2")
        c3, _, _, _ = _seed_sample_company(db, "Trois", "555555572", "FA-3")

        z_single = tmp_path / "single.zip"
        build_dossiers_backup_zip(db, [c1.id], z_single)
        with zipfile.ZipFile(z_single, "r") as zf:
            names = zf.namelist()
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["scope"] == "dossiers"
            assert manifest["company_ids"] == [c1.id]
            assert any(n.startswith(f"dossiers/dossier_{c1.id}/ged/") for n in names)
            assert not any(n.startswith(f"dossiers/dossier_{c2.id}/") for n in names)
            assert not any(n.startswith(f"dossiers/dossier_{c3.id}/") for n in names)

        z_multi = tmp_path / "multi.zip"
        build_dossiers_backup_zip(db, [c1.id, c2.id], z_multi)
        with zipfile.ZipFile(z_multi, "r") as zf:
            names = zf.namelist()
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["company_ids"] == [c1.id, c2.id]
            assert any(n.startswith(f"dossiers/dossier_{c1.id}/data.json") for n in names)
            assert any(n.startswith(f"dossiers/dossier_{c2.id}/data.json") for n in names)
            assert not any(n.startswith(f"dossiers/dossier_{c3.id}/") for n in names)
    eng.dispose()


def test_restore_single_dossier_preserves_other_dossier(tmp_path, monkeypatch):
    _, _, _, eng, LocalSession = _make_isolated_env(tmp_path, monkeypatch)
    with LocalSession() as db:
        c1, _, je1, d1 = _seed_sample_company(db, "Dossier 1 Orig", "666666664", "FA-ORIG-1", 150.0)
        c2, _, je2, d2 = _seed_sample_company(db, "Dossier 2 Intact", "666666672", "FA-INTACT-2", 999.0)

        z_c1 = tmp_path / "dossier1.zip"
        build_dossiers_backup_zip(db, [c1.id], z_c1)
        raw_zip = z_c1.read_bytes()

        # On altère le dossier 1 (nom, écriture, suppression pièce GED)
        c1.name = "Dossier 1 MODIFIE"
        je1.label = "Ecriture modifiee"
        Path(d1.file_path).unlink(missing_ok=True)
        db.commit()

        # Restauration sélective du dossier 1
        res = restore_dossiers_backup_zip(db, raw_zip)
        assert res["restored_count"] == 1
        assert res["restored_dossiers"][0]["replaced_existing"] is True

        db.expire_all()
        c1_after = db.query(Company).filter(Company.siren == "666666664").first()
        c2_after = db.query(Company).filter(Company.siren == "666666672").first()
        assert c1_after is not None and c1_after.name == "Dossier 1 Orig"
        assert c2_after is not None and c2_after.name == "Dossier 2 Intact"

        je1_after = db.query(JournalEntry).filter(JournalEntry.company_id == c1_after.id).first()
        je2_after = db.query(JournalEntry).filter(JournalEntry.company_id == c2_after.id).first()
        assert je1_after is not None and je1_after.label == "Achat Dossier 1 Orig"
        assert je2_after is not None and je2_after.id == je2.id and je2_after.label == "Achat Dossier 2 Intact"

        d1_after = db.query(GedDocument).filter(GedDocument.company_id == c1_after.id).first()
        assert d1_after is not None
        assert d1_after.linked_entry_id == je1_after.id
        resolved_1 = resolve_ged_path(d1_after.file_path, c1_after.id)
        assert resolved_1 is not None and resolved_1.is_file()
        assert b"Dossier 1 Orig" in resolved_1.read_bytes()

        d2_after = db.query(GedDocument).filter(GedDocument.company_id == c2_after.id).first()
        assert d2_after is not None and d2_after.id == d2.id
        assert Path(d2_after.file_path).is_file()
    eng.dispose()


def test_portable_restore_with_id_remapping(tmp_path, monkeypatch):
    # Env 1 : export dossier 1
    _, _, _, eng1, LocalSession1 = _make_isolated_env(tmp_path, monkeypatch, subdir="src_env")
    with LocalSession1() as db1:
        c_src, _, je_src, d_src = _seed_sample_company(db1, "Portable SAS", "777777772", "FA-PORT-1", 420.0)
        z_port = tmp_path / "portable.zip"
        build_dossiers_backup_zip(db1, [c_src.id], z_port)
        raw_zip = z_port.read_bytes()
        old_entry_id = je_src.id
        assert d_src.linked_entry_id == old_entry_id
    eng1.dispose()

    # Env 2 : autre DATA_DIR, ID=1 déjà occupé par une autre société (force le remapping d'IDs)
    data_dir2, _, _, eng2, LocalSession2 = _make_isolated_env(tmp_path, monkeypatch, subdir="dst_env")
    with LocalSession2() as db2:
        c_existing, _, _, _ = _seed_sample_company(db2, "Occupant SAS", "888888880", "FA-OCC-1", 50.0)
        assert c_existing.id == 1

        res = restore_dossiers_backup_zip(db2, raw_zip)
        assert res["restored_count"] == 1
        new_cid = res["restored_dossiers"][0]["id"]
        assert new_cid != c_existing.id

        new_entry = db2.query(JournalEntry).filter(JournalEntry.company_id == new_cid).first()
        new_doc = db2.query(GedDocument).filter(GedDocument.company_id == new_cid).first()
        assert new_entry is not None and new_doc is not None
        assert new_doc.linked_entry_id == new_entry.id
        new_lines = db2.query(EntryLine).filter(EntryLine.entry_id == new_entry.id).all()
        assert sum(l.debit for l in new_lines) == 420.0
        assert sum(l.credit for l in new_lines) == 420.0

        p = Path(new_doc.file_path).resolve()
        assert p.is_file()
        assert p.is_relative_to((data_dir2 / "dossiers" / f"dossier_{new_cid}" / "ged").resolve())
        assert b"Portable SAS" in p.read_bytes()
    eng2.dispose()


def test_system_routes_autodetect_dossier_restore_and_block_traversal(tmp_path, monkeypatch):
    _, backups_dir, _, eng, LocalSession = _make_isolated_env(tmp_path, monkeypatch, subdir="api_env")
    with LocalSession() as db:
        db.add(LocalUser(username="admin", full_name="Admin", role="EXPERT_COMPTABLE", email="admin@test.local"))
        db.commit()
        c1, _, _, _ = _seed_sample_company(db, "API Alpha", "901111112", "FA-AA", 100.0)
        c2, _, _, _ = _seed_sample_company(db, "API Beta", "902222223", "FA-AB", 200.0)
        c1_id = c1.id
        _ = c2.id

    app = FastAPI()
    app.include_router(system_router.router)

    def _override_get_db():
        with LocalSession() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)

    # Create local snapshot for dossier 1 only
    r_snap = client.post("/api/system/backup/dossiers/create-local", json={"company_ids": [c1_id]})
    assert r_snap.status_code == 200, r_snap.text
    snap_info = r_snap.json()["backup"]
    assert snap_info["rel_path"].startswith(f"dossier_{c1_id}/")
    assert snap_info["scope"] == "dossiers"

    # Info lists per-dossier storage and snapshot
    r_info = client.get("/api/system/info")
    assert r_info.status_code == 200
    dossiers = r_info.json()["dossiers"]
    assert len(dossiers) == 2
    assert dossiers[0]["folder"] == f"dossier_{c1_id}"

    # Download per-dossier zip
    r_dl = client.get(f"/api/system/backup/dossiers/download?company_ids={c1_id}")
    assert r_dl.status_code == 200
    zip_bytes = r_dl.content

    # Modify dossier 1, then restore through generic `/api/system/backup/restore` (auto-detection!)
    with LocalSession() as db:
        obj = db.query(Company).filter(Company.id == c1_id).first()
        obj.name = "API Alpha ALTERE"
        db.commit()

    r_rest = client.post(
        "/api/system/backup/restore",
        files={"file": ("dossier1.zip", io.BytesIO(zip_bytes), "application/zip")},
    )
    assert r_rest.status_code == 200, r_rest.text
    body = r_rest.json()
    assert body["scope"] == "dossiers"
    assert body["restored_count"] == 1

    with LocalSession() as db:
        assert db.query(Company).filter(Company.siren == "901111112").first().name == "API Alpha"
        assert db.query(Company).filter(Company.siren == "902222223").first().name == "API Beta"

    # Local backup download works with subfolder path
    r_bkp = client.get(f"/api/system/backups/{snap_info['rel_path']}")
    assert r_bkp.status_code == 200

    # Path traversal strictly blocked
    assert client.get("/api/system/backups/../../etc/passwd.zip").status_code in (400, 404)
    assert client.get("/api/system/backups/dossier_1/..%2F..%2Fzlcompta.db").status_code in (400, 404)
    assert (backups_dir / snap_info["rel_path"]).is_file()

    eng.dispose()
