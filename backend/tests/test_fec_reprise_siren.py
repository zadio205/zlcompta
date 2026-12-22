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
        # 1. Lookup INSEE par SIREN : jamais de fausses données inventées hors-ligne, et parsing exact API officielle
        insee_res = client.get("/api/v3/insee/lookup?q=987654324")
        assert insee_res.status_code == 200
        idata = insee_res.json()
        assert idata["siren"] == "987654324"
        assert idata["tva_intracom"].startswith("FR")
        if not idata.get("found"):
            assert "name" not in idata  # Jamais de fausse raison sociale inventée
            assert idata["source"] in ("OFFLINE", "NOT_FOUND")

        from app.services.crm_billing import _parse_api_gouv_entity

        parsed_real = _parse_api_gouv_entity(
            {
                "siren": "953600004",
                "nom_complet": "SEBAT MACONNERIE TERRASSEMENT (SMT)",
                "nature_juridique": "5710",
                "date_creation": "2023-07-01",
                "etat_administratif": "A",
                "siege": {
                    "siret": "95360000400014",
                    "activite_principale": "43.99C",
                    "geo_adresse": "8 Chemin de Saint-Gobain 69190 Saint-Fons",
                    "code_postal": "69190",
                    "libelle_commune": "SAINT-FONS",
                },
                "dirigeants": [{"nom": "DUPONT", "prenoms": "Jean", "type_dirigeant": "personne physique"}],
            }
        )
        assert parsed_real["found"] is True
        assert parsed_real["name"] == "SEBAT MACONNERIE TERRASSEMENT (SMT)"
        assert parsed_real["siret"] == "95360000400014"
        assert parsed_real["tva_intracom"] == "FR73953600004"
        assert parsed_real["legal_form"] == "SAS"
        assert parsed_real["ape_code"] == "4399C"
        assert parsed_real["postal_code"] == "69190"
        assert parsed_real["city"] == "Saint-Fons"
        assert parsed_real["director_name"] == "Jean DUPONT"

        # 2. Prévisualisation FEC : détection SIREN dans le nom DGFiP + PieceRef
        prev_res = client.post(
            "/api/companies/fec-preview",
            files={"file": ("987654324FEC20251231.txt", SAMPLE_FEC, "text/plain")},
        )
        assert prev_res.status_code == 200
        prev = prev_res.json()
        assert prev["detected_siren"] == "987654324"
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
                ("fec_file", ("987654324FEC20251231.txt", SAMPLE_FEC, "text/plain")),
                ("documents", ("FA-2025-101.pdf", b"%PDF-1.4 fake invoice pdf", "application/pdf")),
                ("documents", ("NON-CONCORDANT-999.pdf", b"%PDF-1.4 no match", "application/pdf")),
                ("documents", ("pieces_justificatives.zip", zip_bytes, "application/zip")),
            ],
        )
        assert reprise_res.status_code == 200, reprise_res.text
        rep = reprise_res.json()
        assert rep["company_created"] is True
        assert rep["company"]["siren"] == "987654324"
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
        fy0 = next(f for f in c0["fiscal_years"] if f["millesime"] == 2025)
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


def test_user_profile_update_and_avatar_photo():
    with TestClient(app) as client:
        users = client.get("/api/users").json()
        assert len(users) >= 1
        u0 = users[0]

        fake_avatar = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/"
        upd = client.put(
            f"/api/users/{u0['id']}",
            json={
                "full_name": "Claire Moreau-Dupont (Expert-Comptable)",
                "role": "EXPERT_COMPTABLE",
                "email": "claire.md@cabinet-zl.fr",
                "avatar_url": fake_avatar,
            },
        )
        assert upd.status_code == 200, upd.text
        u_after = upd.json()
        assert u_after["full_name"] == "Claire Moreau-Dupont (Expert-Comptable)"
        assert u_after["avatar_url"] == fake_avatar

        # Création d'un nouveau profil collaborateur avec photo
        created = client.post(
            "/api/users",
            json={
                "full_name": "Nadia Benali (Collaborateur)",
                "role": "COLLABORATEUR",
                "email": "nadia@cabinet-zl.fr",
                "avatar_url": fake_avatar,
            },
        )
        assert created.status_code == 200, created.text
        assert created.json()["avatar_url"] == fake_avatar

