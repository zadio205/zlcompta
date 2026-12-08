"""Tests auto-remplissage INSEE par SIREN, prévisualisation FEC, reprise de dossier par FEC et attachement GED par PieceRef."""
import io
import zipfile

from fastapi.testclient import TestClient

from app.main import app


SAMPLE_FEC = "\n".join(
    [
        "JournalCode\tJournalLib\tEcritureNum\tEcritureDate\tCompteNum\tCompteLib\tCompAuxNum\tCompAuxLib\tPieceRef\tPieceDate\tEcritureLib\tDebit\tCredit\tEcritureLet\tDateLet\tValidDate\tMontantdevise\tIdevise",
        "VE\tVentes\tVE-0001\t20250315\t411000\tClients\tCLI01\tClient Alpha SAS\tFA-2025-101\t20250315\tFacture Alpha\t1200,00\t0,00\tAA\t20250320\t20250315\t\tEUR",
        "VE\tVentes\tVE-0001\t20250315\t706000\tPrestations de services\t\t\tFA-2025-101\t20250315\tFacture Alpha\t0,00\t1000,00\t\t\t20250315\t\tEUR",
        "VE\tVentes\tVE-0001\t20250315\t445710\tTVA collectée\t\t\tFA-2025-101\t20250315\tFacture Alpha\t0,00\t200,00\t\t\t20250315\t\tEUR",
        "AC\tAchats\tAC-0001\t20250410\t606300\tFournitures entretien\t\t\tACH-2025-202\t20250410\tAchat fournitures\t500,00\t0,00\t\t\t20250410\t\tEUR",
        "AC\tAchats\tAC-0001\t20250410\t445660\tTVA déductible\t\t\tACH-2025-202\t20250410\tAchat fournitures\t100,00\t0,00\t\t\t20250410\t\tEUR",
        "AC\tAchats\tAC-0001\t20250410\t401000\tFournisseurs\tFRN01\tFournisseur Beta\tACH-2025-202\t20250410\tAchat fournitures\t0,00\t600,00\t\t\t20250410\t\tEUR",
    ]
).encode("utf-8")


def test_insee_siren_auto_fill_and_fec_reprise_with_piece_ref_documents():
    with TestClient(app) as client:
        # 1. Lookup INSEE enrichi par SIREN (remplissage automatique complet)
        insee_res = client.get("/api/v3/insee/lookup?q=987654321")
        assert insee_res.status_code == 200
        idata = insee_res.json()
        assert idata["siren"] == "987654321"
        assert len(idata["siret"]) == 14
        assert idata["tva_intracom"].startswith("FR")
        for key in ("name", "legal_form", "ape_code", "address", "postal_code", "city", "tax_regime", "tax_system", "tva_regime"):
            assert key in idata and idata[key], f"Champ {key} manquant dans lookup INSEE"

        # 2. Prévisualisation FEC : détection SIREN dans le nom DGFiP + PieceRef
        prev_res = client.post(
            "/api/companies/fec-preview",
            files={"file": ("987654321FEC20251231.txt", SAMPLE_FEC, "text/plain")},
        )
        assert prev_res.status_code == 200
        prev = prev_res.json()
        assert prev["detected_siren"] == "987654321"
        assert prev["millesime"] == 2025
        assert prev["entries_count"] == 2
        assert prev["lines_count"] == 6
        assert prev["is_balanced"] is True
        assert set(prev["piece_refs"]) == {"FA-2025-101", "ACH-2025-202"}

        # 3. Reprise complète de dossier par FEC + attachement GED condition PieceRef == nom du fichier (y compris via ZIP)
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as zf:
            zf.writestr("ach-2025-202.png", b"\x89PNG\r\n\x1a\nFAKEPNG")
            zf.writestr("IGNORED-DOC.pdf", b"%PDF-1.4 unmatched inside zip")
        zip_bytes = zip_buf.getvalue()

        reprise_res = client.post(
            "/api/companies/reprise-fec",
            data={
                "attach_documents": "true",
                "name": "SAS Reprise Test FEC",
                "legal_form": "SAS",
                "tax_regime": "REEL_NORMAL",
                "tax_system": "IS",
            },
            files=[
                ("fec_file", ("987654321FEC20251231.txt", SAMPLE_FEC, "text/plain")),
                ("documents", ("FA-2025-101.pdf", b"%PDF-1.4 fake invoice pdf", "application/pdf")),
                ("documents", ("NON-CONCORDANT-999.pdf", b"%PDF-1.4 no match", "application/pdf")),
                ("documents", ("pieces_justificatives.zip", zip_bytes, "application/zip")),
            ],
        )
        assert reprise_res.status_code == 200, reprise_res.text
        rep = reprise_res.json()
        assert rep["company_created"] is True
        assert rep["company"]["siren"] == "987654321"
        assert rep["company"]["name"] == "SAS Reprise Test FEC"
        assert rep["millesime"] == 2025

        imp = rep["import_report"]
        assert imp["imported_entries"] == 2
        assert imp["imported_lines"] == 6
        # Exactement 2 documents matchés : FA-2025-101.pdf et ach-2025-202.png (depuis le ZIP)
        assert imp["attached_documents_count"] == 2
        attached_refs = {d["piece_ref"] for d in imp["attached_details"]}
        assert attached_refs == {"FA-2025-101", "ACH-2025-202"}
        # Les 2 documents sans PieceRef correspondant ne sont PAS rattachés
        assert set(imp["unmatched_documents"]) == {"NON-CONCORDANT-999.pdf", "IGNORED-DOC.pdf"}

        # Vérifier la présence effective des 2 pièces dans la GED avec linked_entry_id renseigné
        ged_res = client.get(f"/api/companies/{rep['company']['id']}/v3/ged")
        assert ged_res.status_code == 200
        ged_docs = ged_res.json()
        assert len(ged_docs) == 2
        assert all(d["linked_entry_id"] is not None for d in ged_docs)
        assert {d["filename"] for d in ged_docs} == {"FA-2025-101.pdf", "ach-2025-202.png"}

        # 4. Vérifier aussi l'import FEC avec attachement de documents sur un dossier existant (/v3/import-fec)
        c0 = client.get("/api/companies").json()[0]
        fy0 = c0["fiscal_years"][0]
        imp2_res = client.post(
            f"/api/companies/{c0['id']}/v3/import-fec?fiscal_year_id={fy0['id']}",
            data={"attach_documents": "true"},
            files=[
                ("file", ("import_existant.txt", SAMPLE_FEC, "text/plain")),
                ("documents", ("FA-2025-101.pdf", b"%PDF-1.4 existing match", "application/pdf")),
                ("documents", ("MAUVAIS-NOM.pdf", b"%PDF-1.4 wrong name", "application/pdf")),
            ],
        )
        assert imp2_res.status_code == 200, imp2_res.text
        imp2 = imp2_res.json()
        assert imp2["imported_entries"] == 2
        assert imp2["attached_documents_count"] == 1
        assert imp2["attached_details"][0]["piece_ref"] == "FA-2025-101"
        assert imp2["unmatched_documents"] == ["MAUVAIS-NOM.pdf"]
