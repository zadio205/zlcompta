"""Tests export FEC avec documents justificatifs attachés aux écritures (ZIP, index_pieces.csv et ré-import)."""
import csv
import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import GedDocument


def test_fec_export_with_attached_documents_zip_and_roundtrip():
    with TestClient(app) as client:
        # 1. Créer une société avec exercice 2025 et un second exercice 2026
        c_res = client.post(
            "/api/companies/",
            json={
                "name": "SAS Export Pieces Test",
                "siren": "812345678",
                "siret": "81234567800015",
                "initial_millesime": 2025,
            },
        )
        assert c_res.status_code == 200, c_res.text
        company = c_res.json()
        cid = company["id"]
        fy2025 = next(f for f in company["fiscal_years"] if f["millesime"] == 2025)

        fy2026_res = client.post(
            f"/api/companies/{cid}/fiscal-years",
            json={
                "label": "Exercice 2026",
                "millesime": 2026,
                "start_date": "2026-01-01",
                "end_date": "2026-12-31",
            },
        )
        assert fy2026_res.status_code == 200, fy2026_res.text
        fy2026 = fy2026_res.json()

        # 2. Créer 3 écritures sur 2025 + 1 écriture sur 2026
        def _create_guided(fy_id: int, op: str, dt: str, ref: str, cp: str, acc: str, ht: float) -> dict:
            res = client.post(
                f"/api/companies/{cid}/entries/guided",
                json={
                    "fiscal_year_id": fy_id,
                    "operation_type": op,
                    "ecriture_date": dt,
                    "piece_ref": ref,
                    "counterparty_name": cp,
                    "description": f"Opération {ref}",
                    "base_account": acc,
                    "amount_ht": ht,
                    "tva_rate": 20.0,
                    "validate_immediately": True,
                },
            )
            assert res.status_code == 200, res.text
            return res.json()

        e1 = _create_guided(fy2025["id"], "VENTE", "2025-03-10", "FA-2025-001", "Client Alpha", "706000", 1000.0)
        e2 = _create_guided(fy2025["id"], "ACHAT", "2025-04-12", "FAC/2025/002", "Fournisseur Beta", "606300", 500.0)
        e3 = _create_guided(fy2025["id"], "ACHAT", "2025-05-15", "FA-MISSING-003", "Fournisseur Gamma", "606400", 250.0)
        e4_2026 = _create_guided(fy2026["id"], "VENTE", "2026-02-01", "FA-2026-999", "Client Futur", "706000", 800.0)

        # 3. Uploader et attacher les documents GED
        def _upload_and_attach(fy_id: int, fname: str, payload_bytes: bytes, entry_id: int | None) -> int:
            up = client.post(
                f"/api/companies/{cid}/v3/ged/upload?fiscal_year_id={fy_id}&folder=ANNUEL&category=FACTURE",
                files={"file": (fname, payload_bytes, "application/pdf")},
            )
            assert up.status_code == 200, up.text
            doc_id = up.json()["id"]
            if entry_id is not None:
                att = client.post(
                    f"/api/companies/{cid}/v3/ged/{doc_id}/attach",
                    json={"entry_id": entry_id},
                )
                assert att.status_code == 200, att.text
            return doc_id

        bytes_alpha = b"%PDF-1.4\n%Facture Alpha FA-2025-001\n%%EOF"
        bytes_b1 = b"%PDF-1.4\n%Justificatif Beta 1\n%%EOF"
        bytes_b2 = b"%PDF-1.4\n%Annexe Beta 2\n%%EOF"
        bytes_missing = b"%PDF-1.4\n%Fichier qui sera supprime du disque\n%%EOF"
        bytes_unlinked = b"%PDF-1.4\n%Document non rattache\n%%EOF"
        bytes_2026 = b"%PDF-1.4\n%Document exercice 2026\n%%EOF"

        _upload_and_attach(fy2025["id"], "facture_client_alpha.pdf", bytes_alpha, e1["id"])
        _upload_and_attach(fy2025["id"], "doc_b1.pdf", bytes_b1, e2["id"])
        _upload_and_attach(fy2025["id"], "doc_b2.pdf", bytes_b2, e2["id"])
        missing_doc_id = _upload_and_attach(fy2025["id"], "missing.pdf", bytes_missing, e3["id"])
        _upload_and_attach(fy2025["id"], "libre.pdf", bytes_unlinked, None)
        _upload_and_attach(fy2026["id"], "doc_2026.pdf", bytes_2026, e4_2026["id"])

        # Supprimer physiquement le fichier du doc e3 pour tester missing_documents_count & StatutFichier
        with SessionLocal() as db:
            mdoc = db.query(GedDocument).filter(GedDocument.id == missing_doc_id).first()
            assert mdoc is not None and mdoc.file_path
            Path(mdoc.file_path).unlink(missing_ok=True)

        # 4. Vérifier /fec/validate (compteurs pièces attachées & manquantes)
        val_res = client.get(f"/api/companies/{cid}/fec/validate?fiscal_year_id={fy2025['id']}")
        assert val_res.status_code == 200, val_res.text
        val = val_res.json()
        assert val["filename"] == "812345678FEC20251231.txt"
        assert val["attached_documents_count"] == 3
        assert val["attached_entries_count"] == 2
        assert val["missing_documents_count"] == 1
        assert val["attached_documents_total_bytes"] == len(bytes_alpha) + len(bytes_b1) + len(bytes_b2)

        # 5. Vérifier /fec/download par défaut (.txt inchangé)
        txt_res = client.get(f"/api/companies/{cid}/fec/download?fiscal_year_id={fy2025['id']}")
        assert txt_res.status_code == 200
        assert "text/plain" in txt_res.headers.get("content-type", "")
        assert "812345678FEC20251231.txt" in txt_res.headers.get("content-disposition", "")
        expected_fec_bytes = txt_res.content

        # 6. Vérifier /fec/download?include_documents=true (ZIP par PieceRef)
        zip_res = client.get(
            f"/api/companies/{cid}/fec/download?fiscal_year_id={fy2025['id']}&include_documents=true"
        )
        assert zip_res.status_code == 200, zip_res.text
        assert "application/zip" in zip_res.headers.get("content-type", "")
        assert "812345678FEC20251231_avec_pieces.zip" in zip_res.headers.get("content-disposition", "")
        assert zip_res.headers.get("x-fec-attached-documents") == "3"
        assert zip_res.headers.get("x-fec-missing-documents") == "1"

        with zipfile.ZipFile(io.BytesIO(zip_res.content), "r") as zf:
            names = set(zf.namelist())
            assert "812345678FEC20251231.txt" in names
            assert "index_pieces.csv" in names
            assert "justificatifs/FA-2025-001.pdf" in names
            assert "justificatifs/FAC_2025_002.pdf" in names
            assert "justificatifs/FAC_2025_002_2.pdf" in names
            # Vérifier l'exclusion du doc libre et du doc 2026
            assert not any("libre" in n.lower() for n in names)
            assert not any("2026" in n.lower() for n in names)

            # Vérifier l'intégrité octet par octet du FEC et des PDF
            assert zf.read("812345678FEC20251231.txt") == expected_fec_bytes
            assert zf.read("justificatifs/FA-2025-001.pdf") == bytes_alpha
            assert zf.read("justificatifs/FAC_2025_002.pdf") == bytes_b1
            assert zf.read("justificatifs/FAC_2025_002_2.pdf") == bytes_b2

            # Vérifier index_pieces.csv (UTF-8 BOM, séparateur ;)
            raw_csv = zf.read("index_pieces.csv")
            assert raw_csv.startswith(b"\xef\xbb\xbf")
            rows = list(csv.DictReader(io.StringIO(raw_csv.decode("utf-8-sig")), delimiter=";"))
            assert len(rows) == 4
            by_orig = {r["NomFichierOriginal"]: r for r in rows}
            assert by_orig["facture_client_alpha.pdf"]["PieceRef"] == "FA-2025-001"
            assert by_orig["facture_client_alpha.pdf"]["NomFichierArchive"] == "justificatifs/FA-2025-001.pdf"
            assert by_orig["facture_client_alpha.pdf"]["StatutFichier"] == "INCLUS"
            assert by_orig["doc_b1.pdf"]["NomFichierArchive"] == "justificatifs/FAC_2025_002.pdf"
            assert by_orig["doc_b2.pdf"]["NomFichierArchive"] == "justificatifs/FAC_2025_002_2.pdf"
            assert by_orig["missing.pdf"]["NomFichierArchive"] == ""
            assert by_orig["missing.pdf"]["StatutFichier"] == "FICHIER_MANQUANT"

        # 7. Vérifier naming=original
        zip_orig_res = client.get(
            f"/api/companies/{cid}/fec/download?fiscal_year_id={fy2025['id']}&include_documents=true&naming=original"
        )
        assert zip_orig_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_orig_res.content), "r") as zf_orig:
            orig_names = set(zf_orig.namelist())
            assert "justificatifs/facture_client_alpha.pdf" in orig_names
            assert "justificatifs/doc_b1.pdf" in orig_names
            assert "justificatifs/doc_b2.pdf" in orig_names

        # 8. Round-trip : ré-importer le FEC + l'archive ZIP exportée dans un second dossier
        c2_res = client.post(
            "/api/companies/",
            json={
                "name": "SAS Réimport FEC ZIP",
                "siren": "899999991",
                "siret": "89999999100011",
                "initial_millesime": 2025,
            },
        )
        assert c2_res.status_code == 200, c2_res.text
        c2 = c2_res.json()
        cid2 = c2["id"]
        fy2_2025 = next(f for f in c2["fiscal_years"] if f["millesime"] == 2025)

        imp_res = client.post(
            f"/api/companies/{cid2}/v3/import-fec?fiscal_year_id={fy2_2025['id']}",
            data={"attach_documents": "true"},
            files=[
                ("file", ("812345678FEC20251231.txt", expected_fec_bytes, "text/plain")),
                ("documents", ("812345678FEC20251231_avec_pieces.zip", zip_res.content, "application/zip")),
            ],
        )
        assert imp_res.status_code == 200, imp_res.text
        imp_data = imp_res.json()
        assert imp_data["imported_entries"] == 3
        attached_refs = {d["piece_ref"] for d in imp_data["attached_details"]}
        assert "FA-2025-001" in attached_refs
