"""Tests de conformité EDIFICAS 2027 (ET27V05 v26.00, 3310-CA3 2027 V4, TDFC 2027 3e épreuve & AUTACK RSA-SHA256)."""
import subprocess

from fastapi.testclient import TestClient

from app.main import app
from app.millesimes import get_millesime
from app.services.edi.autack import parse_edi_return_interchange, sign_ung_autack, verify_interchange_autack
from app.services.edi.edificas_builder import validate_edifact_syntax


def test_edificas_2027_strict_syntax_pedi_and_autack():
    with TestClient(app) as client:
        # 1. Millésime officiel 2027 + référentiel TVA 2027 (173 entrées DICO 3310CA3)
        m2027 = get_millesime(2027)
        assert m2027["millesime"] == 2027
        assert m2027["campaign_open_tdfc"] == "2027-04-01"
        assert "2079-BIO" in m2027["edificas_protocol"]["synopsis_tdfc_2027_new_forms"]

        spec_res = client.get("/api/edi-edificas/spec-2027")
        assert spec_res.status_code == 200
        sdata = spec_res.json()
        assert sdata["millesime"] == 2027
        assert sdata["ca3_dictionary_count"] >= 150
        assert sdata["protocol"]["syntax_id"] == "UNOL"
        assert sdata["protocol"]["agreement_tdt_ped_in"] == "TDT-PED-IN-TV2701"

        companies = client.get("/api/companies").json()
        c_rn = companies[0]
        fy_rn = next(f for f in c_rn["fiscal_years"] if f["millesime"] == 2025)

        # 2. Enregistrer le cartouche logiciel & attestation EDIFICAS (RFF+AUM/AUN/AUO)
        cfg_res = client.put(
            "/api/edi-edificas/config",
            json={
                "company_id": c_rn["id"],
                "partner": "JEDECLARE",
                "environment": "SANDBOX",
                "sender_siret": c_rn["siret"],
                "partner_number": "9999998",
                "editor_name": "ZLCOMPTA SAS",
                "software_name": "ZLCompta",
                "software_version": "300",
                "software_revision": "01",
                "attestation_tdfc": "2027.01.TESTTDFC",
                "attestation_tva": "2027.01.TESTTVA",
                "test_indicator": True,
            },
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json()["attestation_tva"] == "2027.01.TESTTVA"

        # 3. Construire EDI-TVA (3310-CA3 2027) et vérifier syntaxe stricte ISO-9735 / UNOL:3
        tva_build = client.post(
            "/api/edi-edificas/build",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "flow_type": "TVA", "period_code": "ANNUEL"},
        )
        assert tva_build.status_code == 200
        tva_tx = tva_build.json()["transmission"]
        edi_tva = tva_tx["edi_content"]

        syn_tva = validate_edifact_syntax(edi_tva)
        assert syn_tva["valid"] is True, syn_tva["errors"]
        assert edi_tva.startswith("UNA:+,? '")
        assert "UNB+UNOL:3+" in edi_tva
        assert "TDT-PED-IN-TV2701+1'" in edi_tva
        assert "UNG+INFENT+" in edi_tva and "UNE+1+1'" in edi_tva
        assert "UNH+00001+INFENT:D:00B:UN:TD2701'" in edi_tva
        assert "RFF+AUM:ZLCOMPTA SAS'" in edi_tva
        assert "RFF+AUN:ZLCompta::300:01'" in edi_tva
        assert "RFF+AUO:2027.01.TESTTVA'" in edi_tva
        assert "IND++T-IDENTIF 0000000000AANAD'" in edi_tva
        assert "IND++3310CA3   0000000000CAMOA'" in edi_tva

        # Vérifier le téléchargement brut en ISO-8859-15
        dl = client.get(f"/api/edi-edificas/transmissions/{tva_tx['id']}/download")
        assert dl.status_code == 200
        assert "iso-8859-15" in dl.headers["content-type"].lower()
        assert dl.content.startswith(b"UNA:+,? '")

        # 4. Construire EDI-TDFC et vérifier syntaxe stricte ISO-9735 / UNOL:3
        tdfc_build = client.post(
            "/api/edi-edificas/build",
            json={"company_id": c_rn["id"], "fiscal_year_id": fy_rn["id"], "flow_type": "TDFC"},
        )
        assert tdfc_build.status_code == 200
        edi_tdfc = tdfc_build.json()["transmission"]["edi_content"]
        syn_tdfc = validate_edifact_syntax(edi_tdfc)
        assert syn_tdfc["valid"] is True, syn_tdfc["errors"]
        assert "RFF+AUO:2027.01.TESTTDFC'" in edi_tdfc
        assert "IND++F-IDENTIF 0000000000AANAD'" in edi_tdfc
        assert "IND++2050      0000000000" in edi_tdfc

        # 5. Signature & vérification cryptographique AUTACK RSA-2048/SHA-256 + import CR retour
        priv = subprocess.check_output(["openssl", "genrsa", "2048"], stderr=subprocess.DEVNULL).decode()
        pub = subprocess.check_output(["openssl", "rsa", "-pubout"], input=priv.encode(), stderr=subprocess.DEVNULL).decode()
        contrl_ung = (
            "UNG+CONTRL+CT3:146+DP3:146+261207:2125+1+UN+4:1:PC1101'"
            "UNH+00001+CONTRL:4:1:UN:PC1101'"
            f"UCI+{tva_tx['interchange_ref']}+9999998:146+DGI_EDI_TVA+7'"
            "UNT+3+00001'"
            "UNE+1+1'"
        ).encode("iso-8859-15")
        signed = sign_ung_autack(contrl_ung, priv, "CT3:146", "DP3:146", signed_group_ref="1")
        signed_interchange = (
            b"UNA:+,? 'UNB+UNOL:3+DGI_EDI_TVA+9999998:146+261207:2125+DGIRET001+++++PED-TDT-CR-TV2701+1'"
            + contrl_ung
            + signed["autack_group"].encode("iso-8859-15")
            + b"UNZ+2+DGIRET001'"
        )
        ver = verify_interchange_autack(signed_interchange, public_key_pem=pub)
        assert ver["valid"] is True

        parsed_direct = parse_edi_return_interchange(signed_interchange, public_key_pem=pub)
        assert parsed_direct["return_type"] == "CONTRL"
        assert parsed_direct["status"] == "ACCEPTE_ACS"
        assert parsed_direct["autack"]["valid"] is True

        # Endpoint /verify-return avec mise à jour de la transmission
        up_res = client.post(
            f"/api/edi-edificas/verify-return?transmission_id={tva_tx['id']}",
            files={"file": ("retour_contrl.edi", signed_interchange, "text/plain")},
        )
        assert up_res.status_code == 200
        assert up_res.json()["parsed"]["status"] == "ACCEPTE_ACS"
        assert up_res.json()["transmission"]["status"] == "ACCEPTE_ACS"

        # 6. Plaquette & Liasse CERFA Millésime 2027 (3e épreuve TDFC)
        cat27_res = client.get(
            f"/api/companies/{c_rn['id']}/plaquette/catalog?fiscal_year_id={fy_rn['id']}&millesime=2027"
        )
        assert cat27_res.status_code == 200
        cat27 = cat27_res.json()
        assert cat27["effective_millesime"] == 2027
        assert 2027 in cat27["available_millesimes"]
        by_code = {f["code"]: f for f in cat27["forms"]}

        # 3 nouveaux formulaires TDFC 2027
        for new_code in ("2069-FA-SD", "2079-BIO-SD", "2076-SD"):
            assert new_code in by_code, f"{new_code} manquant dans le catalogue 2027"
            assert by_code[new_code]["is_new_2027"] is True
            assert len(by_code[new_code]["rows"]) >= 3

        # Nouvelles zones 2027 et zones supprimées
        rows_2065 = {r["code"]: r for r in by_code["2065-SD"]["rows"]}
        assert "BU" in rows_2065 and "BV" in rows_2065
        assert rows_2065["BV"].get("tag_2027") == "NOUVEAU_2027"

        rows_2051 = {r["code"]: r for r in by_code["2051-SD"]["rows"]}
        assert "AA" in rows_2051 and rows_2051["AA"].get("tag_2027") == "NOUVEAU_2027"

        rows_2058a = {r["code"]: r for r in by_code["2058-A-SD"]["rows"]}
        assert "AA" in rows_2058a and "AT" in rows_2058a
        assert "WG" not in rows_2058a

        rows_2056 = {r["code"]: r for r in by_code["2056-SD"]["rows"]}
        for dropped in ("VA", "TA", "TB", "TC"):
            assert dropped not in rows_2056

        # Export PDF multi-pages avec millesime=2027 incluant les nouveaux imprimés
        pdf_res = client.get(
            f"/api/companies/{c_rn['id']}/plaquette/pdf"
            f"?fiscal_year_id={fy_rn['id']}&millesime=2027&codes=2065-SD,2051-SD,2069-FA-SD,2079-BIO-SD,2076-SD"
        )
        assert pdf_res.status_code == 200
        assert pdf_res.content.startswith(b"%PDF-")
        assert len(pdf_res.content) > 2000


def test_plaquette_separated_cover_np2300_attestation_and_legal_annexe():
    import io
    import pypdf

    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        c_rn = companies[0]
        fy_rn = next(f for f in c_rn["fiscal_years"] if f["millesime"] == 2025)

        cat = client.get(
            f"/api/companies/{c_rn['id']}/plaquette/catalog?fiscal_year_id={fy_rn['id']}"
        ).json()
        by_code = {f["code"]: f for f in cat["forms"]}

        # Séparation stricte Page de garde / Attestation EC NP 2300 / Annexe Légale
        assert "PLAQUETTE-COUV" in by_code
        assert "PLAQUETTE-ATTEST" in by_code
        assert "PLAQUETTE-ANNEXE" in by_code
        assert "Attestation" not in by_code["PLAQUETTE-COUV"]["title"]
        assert "NP 2300" in by_code["PLAQUETTE-ATTEST"]["title"]

        # Contenu officiel NP 2300 et 8 notes de l'Annexe Légale
        attest_codes = {r["code"] for r in by_code["PLAQUETTE-ATTEST"]["rows"]}
        assert {"CADRE", "BILAN", "CA_HT", "RESUL", "DILIG", "OPIN", "SIGN"}.issubset(attest_codes)

        annexe_codes = {r["code"] for r in by_code["PLAQUETTE-ANNEXE"]["rows"]}
        assert {"PREA", "N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8"}.issubset(annexe_codes)

        # Génération PDF combiné et vérification textuelle page par page
        pdf_res = client.get(
            f"/api/companies/{c_rn['id']}/plaquette/pdf"
            f"?fiscal_year_id={fy_rn['id']}&codes=PLAQUETTE-COUV,PLAQUETTE-ATTEST,PLAQUETTE-ANNEXE"
        )
        assert pdf_res.status_code == 200
        assert pdf_res.content.startswith(b"%PDF-")

        reader = pypdf.PdfReader(io.BytesIO(pdf_res.content))
        assert len(reader.pages) >= 4, f"Attendu >= 4 pages (Garde + Attestation + Annexe multi-pages), reçu {len(reader.pages)}"

        p1_txt = reader.pages[0].extract_text() or ""
        assert "COMPTES ANNUELS" in p1_txt
        assert "SOMMAIRE DU DOSSIER" in p1_txt
        assert "ATTESTATION DE L'EXPERT-COMPTABLE" not in p1_txt

        p2_txt = reader.pages[1].extract_text() or ""
        assert "ATTESTATION DE L'EXPERT-COMPTABLE" in p2_txt
        assert "NP 2300" in p2_txt
        assert "vraisemblance" in p2_txt

        annexe_txt = "\n".join((p.extract_text() or "") for p in reader.pages[2:])
        assert "ANNEXE LÉGALE AUX COMPTES ANNUELS" in annexe_txt
        for note_idx in range(1, 9):
            assert f"NOTE {note_idx}" in annexe_txt, f"NOTE {note_idx} manquante dans le PDF de l'Annexe Légale"

        # Sommaire exhaustif sur un dossier complet (20+ feuillets) : AUCUNE troncature ("... et X autre(s)")
        default_codes = [f["code"] for f in cat["forms"] if f["default_selected"]]
        assert len(default_codes) >= 18
        full_pdf = client.get(
            f"/api/companies/{c_rn['id']}/plaquette/pdf"
            f"?fiscal_year_id={fy_rn['id']}&codes={','.join(default_codes)}"
        )
        assert full_pdf.status_code == 200
        full_reader = pypdf.PdfReader(io.BytesIO(full_pdf.content))
        cover_txt = full_reader.pages[0].extract_text() or ""
        assert "autre(s) feuillet(s)" not in cover_txt
        for code in default_codes:
            assert code in cover_txt, f"Code {code} absent du sommaire de la Page de garde !"
