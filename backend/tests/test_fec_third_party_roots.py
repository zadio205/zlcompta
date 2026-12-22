"""Tests détaillés de détection et normalisation des racines Clients/Fournisseurs lors d'import & reprise FEC multi-logiciels."""
from fastapi.testclient import TestClient

from app.main import app


def _fec_bytes(rows: list[str]) -> bytes:
    header = "JournalCode\tJournalLib\tEcritureNum\tEcritureDate\tCompteNum\tCompteLib\tCompAuxNum\tCompAuxLib\tPieceRef\tPieceDate\tEcritureLib\tDebit\tCredit\tEcritureLet\tDateLet\tValidDate\tMontantdevise\tIdevise"
    return ("\n".join([header] + rows)).encode("utf-8")


# Scénario 1 : ACD / Quadratus (401000 / 411000 + auxiliaires 09, 08, 01)
FEC_ACD_QUADRATUS = _fec_bytes(
    [
        "AC\tAchats\tAC-01\t20250210\t606300\tFournitures\t\t\tF1\t20250210\tAchat OVH\t1000,00\t0,00\t\t\t20250210\t\tEUR",
        "AC\tAchats\tAC-01\t20250210\t445660\tTVA ded\t\t\tF1\t20250210\tAchat OVH\t200,00\t0,00\t\t\t20250210\t\tEUR",
        "AC\tAchats\tAC-01\t20250210\t401000\tFournisseurs\t09OVH\tOVHCLOUD SAS\tF1\t20250210\tAchat OVH\t0,00\t1200,00\t\t\t20250210\t\tEUR",
        "AC\tAchats\tAC-02\t20250212\t626000\tTélécoms\t\t\tF2\t20250212\tAchat Orange\t500,00\t0,00\t\t\t20250212\t\tEUR",
        "AC\tAchats\tAC-02\t20250212\t401000\tFournisseurs\t08ORANGE\tORANGE PRO\tF2\t20250212\tAchat Orange\t0,00\t500,00\t\t\t20250212\t\tEUR",
        "VE\tVentes\tVE-01\t20250301\t411000\tClients\t01ALPHA\tALPHA CONSEIL\tV1\t20250301\tVente Alpha\t2400,00\t0,00\t\t\t20250301\t\tEUR",
        "VE\tVentes\tVE-01\t20250301\t706000\tPrestations\t\t\tV1\t20250301\tVente Alpha\t0,00\t2000,00\t\t\t20250301\t\tEUR",
        "VE\tVentes\tVE-01\t20250301\t445710\tTVA coll\t\t\tV1\t20250301\tVente Alpha\t0,00\t400,00\t\t\t20250301\t\tEUR",
    ]
)

# Scénario 2 : Sage / Cegid (FRN01, FOVH, CLI02, CBETA — teste le tri par longueur FRN avant F, CLI avant C)
FEC_SAGE_CEGID = _fec_bytes(
    [
        "AC\tAchats\tAC-10\t20250401\t607000\tAchats\t\t\tS1\t20250401\tAchat FRN\t300,00\t0,00\t\t\t20250401\t\tEUR",
        "AC\tAchats\tAC-10\t20250401\t401000\tFournisseurs\tFRN01\tFRN UN\tS1\t20250401\tAchat FRN\t0,00\t300,00\t\t\t20250401\t\tEUR",
        "AC\tAchats\tAC-11\t20250402\t626000\tCloud\t\t\tS2\t20250402\tAchat OVH\t100,00\t0,00\t\t\t20250402\t\tEUR",
        "AC\tAchats\tAC-11\t20250402\t401000\tFournisseurs\tFOVH\tOVH\tS2\t20250402\tAchat OVH\t0,00\t100,00\t\t\t20250402\t\tEUR",
        "VE\tVentes\tVE-10\t20250405\t411000\tClients\tCLI02\tCLIENT DEUX\tS3\t20250405\tVente CLI\t900,00\t0,00\t\t\t20250405\t\tEUR",
        "VE\tVentes\tVE-10\t20250405\t706000\tPrestations\t\t\tS3\t20250405\tVente CLI\t0,00\t900,00\t\t\t20250405\t\tEUR",
        "VE\tVentes\tVE-11\t20250406\t411000\tClients\tCBETA\tCLIENT BETA\tS4\t20250406\tVente BETA\t600,00\t0,00\t\t\t20250406\t\tEUR",
        "VE\tVentes\tVE-11\t20250406\t706000\tPrestations\t\t\tS4\t20250406\tVente BETA\t0,00\t600,00\t\t\t20250406\t\tEUR",
    ]
)

# Scénario 3 : EBP / Ciel sans colonne auxiliaire (CompAuxNum vide) + collectif générique + règlement pour lettrage
FEC_EBP_NO_AUX = _fec_bytes(
    [
        "AC\tAchats\tAC-20\t20250501\t626000\tCloud\t\t\tE1\t20250501\tFact OVH\t400,00\t0,00\t\t\t20250501\t\tEUR",
        "AC\tAchats\tAC-20\t20250501\t401OVH\tOVHCLOUD\t\t\tE1\t20250501\tFact OVH\t0,00\t400,00\t\t\t20250501\t\tEUR",
        "BQ\tBanque\tBQ-20\t20250510\t401OVH\tOVHCLOUD\t\t\tR1\t20250510\tRegl OVH\t400,00\t0,00\t\t\t20250510\t\tEUR",
        "BQ\tBanque\tBQ-20\t20250510\t512000\tBanque\t\t\tR1\t20250510\tRegl OVH\t0,00\t400,00\t\t\t20250510\t\tEUR",
        "AC\tAchats\tAC-21\t20250502\t606000\tAchats\t\t\tE2\t20250502\tFact Num\t250,00\t0,00\t\t\t20250502\t\tEUR",
        "AC\tAchats\tAC-21\t20250502\t40100012\tFOURN NUMERIQUE\t\t\tE2\t20250502\tFact Num\t0,00\t250,00\t\t\t20250502\t\tEUR",
        "AC\tAchats\tAC-22\t20250503\t606300\tPetit materiel\t\t\tE3\t20250503\tFourn divers\t50,00\t0,00\t\t\t20250503\t\tEUR",
        "AC\tAchats\tAC-22\t20250503\t401000\tFournisseurs\t\t\tE3\t20250503\tFourn divers\t0,00\t50,00\t\t\t20250503\t\tEUR",
        "VE\tVentes\tVE-20\t20250504\t411DUPONT\tSAS DUPONT\t\t\tE4\t20250504\tFact Dupont\t1200,00\t0,00\t\t\t20250504\t\tEUR",
        "VE\tVentes\tVE-20\t20250504\t706000\tPrestations\t\t\tE4\t20250504\tFact Dupont\t0,00\t1200,00\t\t\t20250504\t\tEUR",
        "VE\tVentes\tVE-21\t20250505\t41100045\tCLIENT 45\t\t\tE5\t20250505\tFact C45\t800,00\t0,00\t\t\t20250505\t\tEUR",
        "VE\tVentes\tVE-21\t20250505\t706000\tPrestations\t\t\tE5\t20250505\tFact C45\t0,00\t800,00\t\t\t20250505\t\tEUR",
    ]
)

# Scénario 4 : Racines hors-PCG directement dans CompteNum + racine inconnue 05MYSTERE + comptes PCG classes 1-8
FEC_NON_PCG_ROOTS = _fec_bytes(
    [
        "AN\tÀ Nouveau\tAN-01\t20250101\t101000\tCapital\t\t\tAN1\t20250101\tCapital\t0,00\t10000,00\t\t\t20250101\t\tEUR",
        "AN\tÀ Nouveau\tAN-01\t20250101\t512000\tBanque\t\t\tAN1\t20250101\tSolde init\t10000,00\t0,00\t\t\t20250101\t\tEUR",
        "AC\tAchats\tAC-30\t20250601\t606000\tFournitures\t\t\tNP1\t20250601\tAchat OVH\t1000,00\t0,00\t\t\t20250601\t\tEUR",
        "AC\tAchats\tAC-30\t20250601\t09OVH\tOVH SAS\t\t\tNP1\t20250601\tAchat OVH\t0,00\t1000,00\t\t\t20250601\t\tEUR",
        "AC\tAchats\tAC-31\t20250602\t606100\tEnergie\t\t\tNP2\t20250602\tAchat EDF\t500,00\t0,00\t\t\t20250602\t\tEUR",
        "AC\tAchats\tAC-31\t20250602\t08EDF\tEDF PRO\t\t\tNP2\t20250602\tAchat EDF\t0,00\t500,00\t\t\t20250602\t\tEUR",
        "AC\tAchats\tAC-32\t20250603\t615000\tTravaux\t\t\tNP3\t20250603\tAchat Bouygues\t700,00\t0,00\t\t\t20250603\t\tEUR",
        "AC\tAchats\tAC-32\t20250603\tF_BOUYGUES\tBOUYGUES SA\t\t\tNP3\t20250603\tAchat Bouygues\t0,00\t700,00\t\t\t20250603\t\tEUR",
        "AC\tAchats\tAC-33\t20250604\t622600\tHonoraires\t\t\tNP4\t20250604\tAchat Mystere\t300,00\t0,00\t\t\t20250604\t\tEUR",
        "AC\tAchats\tAC-33\t20250604\t05MYSTERE\tCABINET MYSTERE\t\t\tNP4\t20250604\tAchat Mystere\t0,00\t300,00\t\t\t20250604\t\tEUR",
        "VE\tVentes\tVE-30\t20250610\t01CLIENTA\tCLIENT ALPHA\t\t\tNP5\t20250610\tVente Alpha\t1800,00\t0,00\t\t\t20250610\t\tEUR",
        "VE\tVentes\tVE-30\t20250610\t706000\tPrestations\t\t\tNP5\t20250610\tVente Alpha\t0,00\t1800,00\t\t\t20250610\t\tEUR",
        "VE\tVentes\tVE-31\t20250611\tC_MARTIN\tMARTIN EURL\t\t\tNP6\t20250611\tVente Martin\t600,00\t0,00\t\t\t20250611\t\tEUR",
        "VE\tVentes\tVE-31\t20250611\t706000\tPrestations\t\t\tNP6\t20250611\tVente Martin\t0,00\t600,00\t\t\t20250611\t\tEUR",
        "BQ\tBanque\tBQ-30\t20250620\t512000\tBanque\t\t\tNP7\t20250620\tRegl Alpha\t1800,00\t0,00\t\t\t20250620\t\tEUR",
        "BQ\tBanque\tBQ-30\t20250620\t01CLIENTA\tCLIENT ALPHA\t\t\tNP7\t20250620\tRegl Alpha\t0,00\t1800,00\t\t\t20250620\t\tEUR",
    ]
)

# Scénario 5 : Autres comptes PCG Tiers (404, 409, 416, 419)
FEC_OTHER_PCG_TIERS = _fec_bytes(
    [
        "AC\tAchats\tAC-40\t20250701\t218300\tMatériel IT\t\t\tT1\t20250701\tImmo\t2000,00\t0,00\t\t\t20250701\t\tEUR",
        "AC\tAchats\tAC-40\t20250701\t404IMMO1\tDELL FRANCE\t\t\tT1\t20250701\tImmo\t0,00\t2000,00\t\t\t20250701\t\tEUR",
        "BQ\tBanque\tBQ-41\t20250702\t409100\tFournisseurs - Avances et acomptes\t09ACOMPTE\tFRN ACOMPTE\tT2\t20250702\tAcompte\t450,00\t0,00\t\t\t20250702\t\tEUR",
        "BQ\tBanque\tBQ-41\t20250702\t512000\tBanque\t\t\tT2\t20250702\tAcompte\t0,00\t450,00\t\t\t20250702\t\tEUR",
        "OD\tOD\tOD-42\t20250703\t416BADCLI\tCLIENT DOUTEUX\t\t\tT3\t20250703\tDouteux\t950,00\t0,00\t\t\t20250703\t\tEUR",
        "OD\tOD\tOD-42\t20250703\t411000\tClients\t\t\tT3\t20250703\tDouteux\t0,00\t950,00\t\t\t20250703\t\tEUR",
        "BQ\tBanque\tBQ-43\t20250704\t512000\tBanque\t\t\tT4\t20250704\tAcompte cli\t350,00\t0,00\t\t\t20250704\t\tEUR",
        "BQ\tBanque\tBQ-43\t20250704\t419100\tClients - Avances et acomptes reçus\t01ACOMPTECLI\tCLI ACOMPTE\tT4\t20250704\tAcompte cli\t0,00\t350,00\t\t\t20250704\t\tEUR",
    ]
)

# Scénario 6 : Anti-collision (09DUPONT + 08DUPONT en AUTO_NORMALIZE)
FEC_COLLISION = _fec_bytes(
    [
        "AC\tAchats\tAC-50\t20250801\t606000\tAchat A\t\t\tC1\t20250801\tDupont 09\t100,00\t0,00\t\t\t20250801\t\tEUR",
        "AC\tAchats\tAC-50\t20250801\t401000\tFournisseurs\t09DUPONT\tDUPONT NORD\tC1\t20250801\tDupont 09\t0,00\t100,00\t\t\t20250801\t\tEUR",
        "AC\tAchats\tAC-51\t20250802\t606000\tAchat B\t\t\tC2\t20250802\tDupont 08\t200,00\t0,00\t\t\t20250802\t\tEUR",
        "AC\tAchats\tAC-51\t20250802\t401000\tFournisseurs\t08DUPONT\tDUPONT SUD\tC2\t20250802\tDupont 08\t0,00\t200,00\t\t\t20250802\t\tEUR",
    ]
)


def _create_empty_company(client: TestClient, siren: str, name: str) -> tuple[int, int]:
    r = client.post(
        "/api/companies",
        json={
            "name": name,
            "siren": siren,
            "siret": f"{siren}00015",
            "legal_form": "SAS",
            "tax_regime": "REEL_NORMAL",
            "tax_system": "IS",
            "tva_regime": "CA3_MENSUEL",
            "initial_millesime": 2025,
        },
    )
    assert r.status_code == 200, r.text
    c = r.json()
    return c["id"], c["fiscal_years"][0]["id"]


def test_fec_acd_quadratus_and_sage_cegid_modes():
    with TestClient(app) as client:
        # 1. Prévisualisation ACD/Quadratus en KEEP_RAW vs AUTO_NORMALIZE (avec F- / C-)
        p_raw = client.post(
            "/api/companies/fec-preview",
            files={"file": ("fec_acd.txt", FEC_ACD_QUADRATUS, "text/plain")},
            data={"third_party_mode": "KEEP_RAW"},
        ).json()
        ana_raw = p_raw["third_party_analysis"]
        assert ana_raw["mode_applied"] == "KEEP_RAW"
        assert set(ana_raw["supplier_aux_prefixes_detected"]) == {"08", "09"}
        assert set(ana_raw["client_aux_prefixes_detected"]) == {"01"}
        assert ana_raw["suppliers_detected_count"] == 2
        assert ana_raw["clients_detected_count"] == 1

        p_norm = client.post(
            "/api/companies/fec-preview",
            files={"file": ("fec_acd.txt", FEC_ACD_QUADRATUS, "text/plain")},
            data={
                "third_party_mode": "AUTO_NORMALIZE",
                "target_supplier_prefix": "F-",
                "target_client_prefix": "C-",
            },
        ).json()
        samples_norm = {(s["from_aux"], s["to_aux"], s["party_type"]) for s in p_norm["third_party_analysis"]["mapping_samples"]}
        assert ("09OVH", "F-OVH", "FOURNISSEUR") in samples_norm
        assert ("08ORANGE", "F-ORANGE", "FOURNISSEUR") in samples_norm
        assert ("01ALPHA", "C-ALPHA", "CLIENT") in samples_norm

        # Import réel en AUTO_NORMALIZE sans préfixe (prefixes vides -> OVH, ORANGE, ALPHA)
        cid, fyid = _create_empty_company(client, "111222337", "SAS Test ACD")
        imp = client.post(
            f"/api/companies/{cid}/v3/import-fec?fiscal_year_id={fyid}",
            files={"file": ("fec_acd.txt", FEC_ACD_QUADRATUS, "text/plain")},
            data={"third_party_mode": "AUTO_NORMALIZE", "target_supplier_prefix": "", "target_client_prefix": ""},
        )
        assert imp.status_code == 200, imp.text
        idata = imp.json()
        assert idata["third_parties_created"] == 3
        crm = client.get(f"/api/companies/{cid}/v3/crm?fiscal_year_id={fyid}").json()
        aux_codes = {(tp["party_type"], tp["code_aux"]) for tp in crm["third_parties"]}
        assert ("FOURNISSEUR", "OVH") in aux_codes
        assert ("FOURNISSEUR", "ORANGE") in aux_codes
        assert ("CLIENT", "ALPHA") in aux_codes

        # 2. Sage / Cegid : FRN01 -> 01 (et non RN01) et CLI02 -> 02 (et non LI02) + FOVH -> OVH
        p_sage = client.post(
            "/api/companies/fec-preview",
            files={"file": ("fec_sage.txt", FEC_SAGE_CEGID, "text/plain")},
            data={"third_party_mode": "AUTO_NORMALIZE"},
        ).json()
        ana_sage = p_sage["third_party_analysis"]
        assert "Sage" in ana_sage["detected_software_hint"]
        assert set(ana_sage["supplier_aux_prefixes_detected"]) == {"F", "FRN"}
        assert set(ana_sage["client_aux_prefixes_detected"]) == {"C", "CLI"}
        sage_map = {s["from_aux"]: s["to_aux"] for s in ana_sage["mapping_samples"]}
        assert sage_map["FRN01"] == "01"
        assert sage_map["FOVH"] == "OVH"
        assert sage_map["CLI02"] == "02"
        assert sage_map["CBETA"] == "BETA"


def test_fec_ebp_no_aux_subaccounts_and_auto_lettrage():
    with TestClient(app) as client:
        # Mode COLLECTIVE_ONLY (par défaut) sur FEC EBP sans CompAuxNum
        prev = client.post(
            "/api/companies/fec-preview",
            files={"file": ("fec_ebp.txt", FEC_EBP_NO_AUX, "text/plain")},
        ).json()
        ana = prev["third_party_analysis"]
        assert "EBP" in ana["detected_software_hint"]
        assert ana["subaccounts_without_aux_count"] == 4  # 401OVH, 40100012, 411DUPONT, 41100045 (pas 401000 "Fournisseurs")
        assert ana["suppliers_detected_count"] == 2
        assert ana["clients_detected_count"] == 2

        cid, fyid = _create_empty_company(client, "111222345", "SAS Test EBP")
        imp = client.post(
            f"/api/companies/{cid}/v3/import-fec?fiscal_year_id={fyid}",
            files={"file": ("fec_ebp.txt", FEC_EBP_NO_AUX, "text/plain")},
            data={"third_party_mode": "COLLECTIVE_ONLY"},
        )
        assert imp.status_code == 200, imp.text
        idata = imp.json()
        assert idata["third_parties_created"] == 4
        assert idata["third_party_analysis"]["remapped_lines_count"] == 5  # 2 lignes 401OVH + 1 40100012 + 1 411DUPONT + 1 41100045

        # Balance auxiliaire : les 4 tiers apparaissent individuellement + 401000-GEN à 50 €
        aux = client.get(f"/api/companies/{cid}/auxiliary-balance?fiscal_year_id={fyid}").json()
        sup_by_code = {s["code_aux"]: s for s in aux["suppliers"]}
        cli_by_code = {c["code_aux"]: c for c in aux["clients"]}
        assert "401OVH" in sup_by_code and abs(sup_by_code["401OVH"]["solde"]) < 0.01  # 400 crédit - 400 débit
        assert "40100012" in sup_by_code and abs(sup_by_code["40100012"]["solde"] - 250.0) < 0.01
        assert "401000-GEN" in sup_by_code and abs(sup_by_code["401000-GEN"]["solde"] - 50.0) < 0.01
        assert "411DUPONT" in cli_by_code and abs(cli_by_code["411DUPONT"]["solde"] - 1200.0) < 0.01
        assert "41100045" in cli_by_code and abs(cli_by_code["41100045"]["solde"] - 800.0) < 0.01

        # Auto-lettrage doit lettrer la paire 401OVH (400 € débit / 400 € crédit)
        let_res = client.post(f"/api/companies/{cid}/v3/auto-lettrage?fiscal_year_id={fyid}")
        assert let_res.status_code == 200
        assert let_res.json()["matched_pairs"] == 1
        assert abs(let_res.json()["matched_amount"] - 400.0) < 0.01

        # Vérifier aussi le mode KEEP_RAW sur un autre dossier : les fiches ThirdParty + balance auxiliaire restent créées sans -GEN
        cid_raw, fyid_raw = _create_empty_company(client, "111222352", "SAS Test EBP Raw")
        imp_raw = client.post(
            f"/api/companies/{cid_raw}/v3/import-fec?fiscal_year_id={fyid_raw}",
            files={"file": ("fec_ebp.txt", FEC_EBP_NO_AUX, "text/plain")},
            data={"third_party_mode": "KEEP_RAW"},
        )
        assert imp_raw.status_code == 200
        assert imp_raw.json()["third_parties_created"] == 4
        aux_raw = client.get(f"/api/companies/{cid_raw}/auxiliary-balance?fiscal_year_id={fyid_raw}").json()
        assert any(s["code_aux"] == "401OVH" for s in aux_raw["suppliers"])
        assert any(c["code_aux"] == "411DUPONT" for c in aux_raw["clients"])


def test_fec_non_pcg_roots_reprise_statements_and_custom_roots():
    with TestClient(app) as client:
        # 1. Prévisualisation par défaut : 09OVH, 08EDF, F_BOUYGUES, 01CLIENTA, C_MARTIN reconnus ; 05MYSTERE signalé non classifié
        p1 = client.post(
            "/api/companies/fec-preview",
            files={"file": ("777888991FEC20251231.txt", FEC_NON_PCG_ROOTS, "text/plain")},
            data={"third_party_mode": "AUTO_NORMALIZE"},
        ).json()
        ana1 = p1["third_party_analysis"]
        assert ana1["non_pcg_root_accounts_count"] == 5
        assert ana1["unclassified_non_pcg_accounts"] == ["05MYSTERE"]

        # 2. En ajoutant "05" aux racines fournisseurs, 05MYSTERE est reconnu & mappé en 401000 / MYSTERE !
        reprise = client.post(
            "/api/companies/reprise-fec",
            data={
                "attach_documents": "false",
                "name": "SAS Racines Externes",
                "siren": "777888991",
                "third_party_mode": "AUTO_NORMALIZE",
                "supplier_roots": "09,08,05,F,FRN,FOU",
                "client_roots": "01,C,CLI,CLT",
            },
            files={"fec_file": ("777888991FEC20251231.txt", FEC_NON_PCG_ROOTS, "text/plain")},
        )
        assert reprise.status_code == 200, reprise.text
        rdata = reprise.json()
        cid = rdata["company"]["id"]
        fyid = rdata["fiscal_year_id"]
        rep = rdata["import_report"]
        assert rep["third_party_analysis"]["unclassified_non_pcg_accounts"] == []
        assert rep["third_party_analysis"]["non_pcg_root_accounts_count"] == 6
        assert rep["third_parties_created"] == 6  # OVH, EDF, BOUYGUES, MYSTERE, CLIENTA, MARTIN

        # Vérifier que les créances clients et dettes fournisseurs remontent bien au Bilan PCG !
        # Dettes fournisseurs attendues : 1000 (OVH) + 500 (EDF) + 700 (BOUYGUES) + 300 (MYSTERE) = 2500 €
        # Créances clients attendues : 1800 - 1800 (CLIENTA soldé) + 600 (MARTIN) = 600 €
        stmts = client.get(f"/api/companies/{cid}/financial-statements?fiscal_year_id={fyid}").json()
        assert abs(stmts["bilan"]["passif"]["dettes_fournisseurs"] - 2500.0) < 0.01
        assert abs(stmts["bilan"]["actif"]["creances_clients"] - 600.0) < 0.01
        # Vérifier que les comptes PCG classes 1-8 (ex. 101000 Capital, 512000 Banque) n'ont pas été altérés
        assert abs(stmts["bilan"]["passif"]["capital_social"] - 10000.0) < 0.01
        assert abs(stmts["bilan"]["actif"]["disponibilites"] - 11800.0) < 0.01
        assert abs(stmts["bilan"]["passif"]["total_capitaux_propres"] - 9900.0) < 0.01

        # Auto-lettrage sur 411000 / CLIENTA (1800 € débit vs 1800 € crédit)
        let_res = client.post(f"/api/companies/{cid}/v3/auto-lettrage?fiscal_year_id={fyid}").json()
        assert let_res["matched_pairs"] == 1
        assert abs(let_res["matched_amount"] - 1800.0) < 0.01


def test_fec_other_pcg_tiers_and_anti_collision():
    with TestClient(app) as client:
        # 5. Autres comptes PCG Tiers (404, 409, 416, 419)
        cid5, fyid5 = _create_empty_company(client, "111222360", "SAS Autres Tiers PCG")
        imp5 = client.post(
            f"/api/companies/{cid5}/v3/import-fec?fiscal_year_id={fyid5}",
            files={"file": ("fec_404_416.txt", FEC_OTHER_PCG_TIERS, "text/plain")},
            data={"third_party_mode": "AUTO_NORMALIZE"},
        )
        assert imp5.status_code == 200, imp5.text
        assert imp5.json()["third_parties_created"] == 4
        aux5 = client.get(f"/api/companies/{cid5}/auxiliary-balance?fiscal_year_id={fyid5}").json()
        sup_codes = {s["code_aux"] for s in aux5["suppliers"]}
        cli_codes = {c["code_aux"] for c in aux5["clients"]}
        assert {"IMMO1", "ACOMPTE"} <= sup_codes
        assert {"BADCLI", "ACOMPTECLI"} <= cli_codes

        # 6. Anti-collision : 09DUPONT et 08DUPONT ne doivent jamais fusionner lors du retrait de préfixe
        cid6, fyid6 = _create_empty_company(client, "111222378", "SAS Anti Collision")
        imp6 = client.post(
            f"/api/companies/{cid6}/v3/import-fec?fiscal_year_id={fyid6}",
            files={"file": ("fec_collision.txt", FEC_COLLISION, "text/plain")},
            data={"third_party_mode": "AUTO_NORMALIZE"},
        )
        assert imp6.status_code == 200, imp6.text
        assert imp6.json()["third_parties_created"] == 2
        aux6 = client.get(f"/api/companies/{cid6}/auxiliary-balance?fiscal_year_id={fyid6}").json()
        sup_map6 = {s["code_aux"]: s["solde"] for s in aux6["suppliers"]}
        assert sup_map6 == {"DUPONT": 100.0, "DUPONT_2": 200.0}
