"""Fichiers TXT et CSV de banque et d'immobilisations : colonnes absentes, sans titres, largeur fixe, valeurs par défaut."""
import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.helpers import new_company


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def cid(client):
    return new_company(client)["id"]


def _post(client, url, content, name, **options):
    raw = content.encode("utf-8") if isinstance(content, str) else content
    return client.post(url, files={"file": (name, raw)}, data={"options": json.dumps(options)})


def bank(client, cid, content, action="preview", name="releve.txt", **options):
    res = _post(client, f"/api/companies/{cid}/banking/{action}-statement", content, name, **options)
    if action == "import":
        return res
    assert res.status_code == 200, res.text
    return res.json()["preview"]


def assets(client, cid, content, action="preview", name="immos.txt", **options):
    res = _post(client, f"/api/companies/{cid}/assets/{action}-file", content, name, **options)
    if action == "import":
        return res
    assert res.status_code == 200, res.text
    return res.json()


def _moves(preview):
    return [(r["values"]["date"], r["values"]["label"], r["values"]["amount"]) for r in preview["rows"]]


def _added(preview):
    return {d["role"]: (d["value"], d["lines"], d["absent"]) for d in preview["defaults"] if d["kind"] != "info"}


EXPECTED = [("2025-01-15", "VIR DUPONT SARL", 1234.56), ("2025-01-16", "PRLV EDF ENERGIE", -80.0), ("2025-01-17", "CB PAPETERIE", -12.5)]


@pytest.mark.parametrize("content", [
    "Date;Libellé;Débit;Crédit\n15/01/2025;VIR DUPONT SARL;;1 234,56\n16/01/2025;PRLV EDF ENERGIE;80,00;\n17/01/2025;CB PAPETERIE;12,50;\n",
    "Date op.\tDate val.\tLibellé opération\tMontant en EUR\n15/01/25\t15/01/25\tVIR DUPONT SARL\t1.234,56\n16/01/25\t16/01/25\tPRLV EDF ENERGIE\t-80\n17/01/25\t17/01/25\tCB PAPETERIE\t-12,50\n",
    "Date|Description|Montant|Sens\n20250115|VIR DUPONT SARL|1234.56|C\n20250116|PRLV EDF ENERGIE|80.00|D\n20250117|CB PAPETERIE|12.50|D\n",
    "date,label,amount\n2025-01-15,VIR DUPONT SARL,1234.56\n2025-01-16,PRLV EDF ENERGIE,-80.00\n2025-01-17,CB PAPETERIE,-12.50\n",
    # Sans titres : montant signé, puis débit et crédit avec un solde qui dit lequel est lequel
    "15/01/2025;VIR DUPONT SARL;1234,56\n16/01/2025;PRLV EDF ENERGIE;-80,00\n17/01/2025;CB PAPETERIE;-12,50\n",
    "15/01/2025;VIR DUPONT SARL;1234,56;;2234,56\n16/01/2025;PRLV EDF ENERGIE;;80,00;2154,56\n17/01/2025;CB PAPETERIE;;12,50;2142,06\n",
    "15/01/2025;VIR DUPONT SARL;1234,56;2234,56\n16/01/2025;PRLV EDF ENERGIE;-80,00;2154,56\n17/01/2025;CB PAPETERIE;-12,50;2142,06\n",
    # Aligné par des espaces, avec et sans titres
    "BANQUE EXEMPLE\nRelevé du 01/01/2025 au 31/01/2025\n\nDate        Libellé                   Débit       Crédit\n15/01/2025  VIR DUPONT SARL                    1 234,56\n16/01/2025  PRLV EDF ENERGIE          80,00\n17/01/2025  CB PAPETERIE              12,50\n",
    "15/01/2025  VIR DUPONT SARL     1 234,56\n16/01/2025  PRLV EDF ENERGIE      -80,00\n17/01/2025  CB PAPETERIE          -12,50\n",
])
def test_bank_layouts_give_the_same_movements(client, cid, content):
    seen = bank(client, cid, content)
    assert seen["problems"] == [], seen
    assert _moves(seen) == EXPECTED
    assert bank(client, cid, content, "import").json()["inserted"] == 3
    again = bank(client, cid, content)
    assert again["duplicates"] == 3 and all(r["duplicate"] for r in again["rows"])


def test_bank_missing_columns_get_visible_defaults(client, cid):
    content = "Montant;Référence\n100,00;A1\n-20,00;A2\n"
    seen = bank(client, cid, content, columns={"amount": 0}, header_row=0)
    assert _added(seen) == {"date": ("", 2, True), "label": ("Opération CSV", 2, True)}
    assert seen["problems"] == ["2 opération(s) sans date : indiquez la date à utiliser"]
    res = bank(client, cid, content, "import", columns={"amount": 0}, header_row=0)
    assert res.status_code == 400 and "sans date" in res.json()["detail"]  # une date ne s'invente pas
    chosen = dict(columns={"amount": 0}, header_row=0, defaults={"date": "2025-01-31", "label": "Virement de janvier"})
    seen = bank(client, cid, content, **chosen)
    assert seen["problems"] == [] and _moves(seen) == [("2025-01-31", "Virement de janvier", 100.0), ("2025-01-31", "Virement de janvier", -20.0)]
    assert seen["rows"][0]["added"] == ["date", "label"]
    assert bank(client, cid, content, "import", **chosen).json()["inserted"] == 2


def test_bank_never_invents_an_amount(client, cid):
    seen = bank(client, cid, "Date;Libellé\n15/01/2025;VIR\n")
    assert not seen["recognised"] and "Montants non reconnus" in seen["problems"][0]
    seen = bank(client, cid, "Date;Libellé;Montant\n15/01/2025;VIR;\n16/01/2025;X;1,234\n")
    assert seen["problems"] == ["ligne 2 (montant illisible)", "ligne 3 (montant illisible)"]  # 1,234 : mille ou un virgule deux ?
    seen = bank(client, cid, "date,label,amount\n15/01/2025,VIR,12,50\n")
    assert "virgule" in seen["problems"][0]
    # Deux colonnes de nombres sans titres ni centimes : rien n'est proposé
    assert not bank(client, cid, "15/01/2025;VIR;125;7\n16/01/2025;CB;30;9\n")["recognised"]


def test_bank_balance_lines_and_signs(client, cid):
    seen = bank(client, cid, "Date;Libellé;Montant\n01/01/2025;Ancien solde;500,00\n15/01/2025;SOLDE FACTURE 12;100,00\n16/01/2025;VIR;50,00\nTotal;;150,00\n")
    assert [m[1] for m in _moves(seen)] == ["SOLDE FACTURE 12", "VIR"]
    assert any("ignorées : 2, 5" in w for w in seen["warnings"]) and any("positifs" in w for w in seen["warnings"])


def test_standard_bank_formats_are_not_sent_to_the_column_screen(client, cid):
    ofx = "OFXHEADER:100\n<OFX><STMTTRN><DTPOSTED>20250115<TRNAMT>10.00<NAME>VIR</STMTTRN></OFX>"
    res = _post(client, f"/api/companies/{cid}/banking/preview-statement", ofx, "releve.txt")
    assert res.json() == {"format": "OFX", "preview": None}


def _sheets(preview):
    return [(r["values"]["name"], r["values"]["account"], r["values"]["date"], r["values"]["years"], r["values"]["value"]) for r in preview["rows"]]


@pytest.mark.parametrize("content", [
    "Désignation;N° compte;Date de mise en service;Valeur d'origine;Durée\nPresse;215400;15/03/2024;12 000,00;5\nBureau;218400;02/01/2023;900,00;10\n",
    "Libellé\tCompte\tDate acquisition\tBase amortissable\tMontant HT\tDurée (mois)\nPresse\t2154\t15/03/2024\t1\t12000\t60\nBureau\t2184\t02/01/2023\t1\t900\t120\n",
    "Bien|Compte|Date|Valeur brute|Taux|VNC au 31/12/2025\nPresse|215400|20240315|12000.00|20 %|7000.00\nBureau|218400|20230102|900.00|10,00%|630.00\n",
    "215400;Presse;15/03/2024;12000,00;5\n218400;Bureau;02/01/2023;900,00;10\n",
    "Compte  Libellé   Date achat  Valeur origine  Durée\n215400  Presse    15/03/2024       12 000,00  5 ans\n218400  Bureau    02/01/2023          900,00  10 ans\n",
])
def test_asset_layouts_give_the_same_sheets(client, cid, content):
    seen = assets(client, cid, content)
    assert seen["problems"] == [], seen
    assert _sheets(seen) == [("Presse", "215400", "2024-03-15", "5 ans", 12000.0), ("Bureau", "218400", "2023-01-02", "10 ans", 900.0)]
    assert assets(client, cid, content, "import").json()["imported_count"] == 2
    assert assets(client, cid, content, "import").json()["skipped_count"] == 2


def test_asset_missing_columns_get_visible_defaults(client, cid):
    content = "Libellé;Valeur\nServeur;3000,00\nServeur;3000,00\n"
    seen = assets(client, cid, content)
    assert _added(seen) == {
        "date": ("", 2, True), "account": ("218300", 2, True), "years": ("", 2, True), "method": ("LINEAIRE", 2, True), "location": ("Siège social", 2, True),
    }
    assert "sans date" in seen["problems"][0]  # jamais la date du jour en silence
    assert assets(client, cid, content, "import").status_code == 400
    chosen = {"date": "2025-02-01", "account": "205000", "years": "4"}
    seen = assets(client, cid, content, defaults=chosen)
    assert _sheets(seen) == [("Serveur", "205000", "2025-02-01", "4 ans", 3000.0)] * 2
    done = assets(client, cid, content, "import", defaults=chosen).json()
    assert done["imported_count"] == 2 and done["assets"][0]["depreciation_account"] == "280500"  # deux biens identiques sont gardés
    assert assets(client, cid, content, defaults={"date": "2025-02-01", "account": "606000"})["problems"]
    assert _added(assets(client, cid, "Compte;Date;Valeur\n211000;01/01/2020;5000\n"))["name"] == ("Immobilisation", 1, True)


def test_asset_file_errors_are_shown_not_replaced(client, cid):
    head = "Libellé;Compte;Date;Valeur origine;Durée;Date de sortie;Cumul amortissements\n"
    seen = assets(client, cid, head + "A;606300;01/01/2024;100;3;;\nB;218300;31/02/2024;100;3;;\nC;218300;01/01/2024;cent;3;;\nD;218300;01/01/2024;100;60;;\n")
    assert [p.split(" (")[0] for p in seen["problems"]] == ["ligne 2", "ligne 3", "ligne 4", "ligne 5"]
    seen = assets(client, cid, head + "Vieux;218200;15/03/98;100;3;;50\nVendu;218200;01/01/2020;100;3;01/01/2024;\nTOTAL;;;200;;;\n")
    assert _sheets(seen)[0][2] == "1998-03-15" and seen["count"] == 1 and not seen["problems"]
    assert any("déjà sortis" in w for w in seen["warnings"]) and any("cumulés" in w for w in seen["warnings"])


def test_payroll_shows_the_columns_it_adds(client):
    company = new_company(client)
    cid, fy = company["id"], company["fiscal_years"][0]["id"]
    content = "Compte;Débit;Crédit\n641000;3000,00;\n421000;;3000,00\n"

    def send(action, **options):
        return _post(client, f"/api/companies/{cid}/v3/payroll-file/{action}?fiscal_year_id={fy}", content, "paie.txt", **options).json()

    assert _added(send("preview")) == {"date": ("", 2, True), "label": ("OD de paie du mois", 2, True), "piece": ("PAIE-année-mois", 2, True), "journal": ("OD", 2, True)}
    chosen = {"entry_date": "2025-03-31", "label": "Paie de mars", "piece_ref": "P03"}
    seen = send("preview", **chosen)
    assert seen["problems"] == [] and seen["entries"][0]["piece_ref"] == "P03" and seen["entries"][0]["lines"][0]["label"] == "Paie de mars"
    assert len(send("import", **chosen)["entries"]) == 1


def _removed(preview):
    return [c["name"] for c in preview["removed"]]


def test_extra_columns_are_removed_and_listed(client, cid):
    wide = (
        "Numéro de compte;Date opération;Libellé;Référence;Catégorie;Débit;Crédit;Montant;Solde;Date valeur;Vide\n"
        "123456;15/01/2025;VIR DUPONT SARL;R1;Ventes;;1234,56;1234,56;2234,56;15/01/2025;\n"
        "123456;16/01/2025;PRLV EDF ENERGIE;R2;Energie;80,00;;80,00;2154,56;à venir;\n"
        "123456;17/01/2025;CB PAPETERIE;R3;Bureau;12,50;;12,50;2142,06;17/01/2025;\n"
    )
    seen = bank(client, cid, wide)
    assert seen["problems"] == [] and _moves(seen) == EXPECTED  # le montant sans signe ne l'emporte pas sur débit et crédit
    assert _removed(seen) == ["Numéro de compte", "Référence", "Catégorie", "Solde"]
    # Le même relevé sans les colonnes en trop est reconnu comme déjà importé
    assert bank(client, cid, wide, "import").json()["inserted"] == 3
    assert bank(client, cid, "Date;Libellé;Débit;Crédit\n15/01/2025;VIR DUPONT SARL;;1234,56\n")["duplicates"] == 1
    seen = bank(client, cid, "0012;15/01/2025;VIR;REF1;1234,56;EUR\n0012;16/01/2025;EDF ENERGIE;REF2;-80,00;EUR\n")
    assert _removed(seen) == ["Colonne 1", "Colonne 4", "Colonne 6"] and seen["removed"][1]["example"] == "REF1"

    seen = assets(client, cid, (
        "Code;Famille;Libellé;Compte immobilisation;Compte amortissement;Compte dotation;Date mise en service;Valeur brute;Durée;Dotation exercice;"
        "Cumul amortissements;VNC;Fournisseur;Montant TVA;Montant TTC\n"
        "I1;MAT;Presse;215400;281540;681120;15/03/2024;12000,00;5;2400;4000;8000;X;2400;14400\n"
    ))
    assert _sheets(seen) == [("Presse", "215400", "2024-03-15", "5 ans", 12000.0)] and not seen["problems"]
    assert _removed(seen) == [
        "Code", "Famille", "Compte amortissement", "Compte dotation", "Dotation exercice", "Cumul amortissements", "VNC", "Fournisseur", "Montant TVA", "Montant TTC",
    ]


def test_payroll_extra_columns_are_removed(client):
    company = new_company(client)
    content = (
        "Matricule;Date;Journal;Compte;Libellé;Débit;Crédit;Devise;Section analytique;Établissement\n"
        "7;31/03/2025;OD;641000;Bruts;3000,00;;EUR;A1;Paris\n7;31/03/2025;OD;421000;Nets;;3000,00;EUR;A1;Paris\n"
    )
    url = f"/api/companies/{company['id']}/v3/payroll-file/preview?fiscal_year_id={company['fiscal_years'][0]['id']}"
    seen = _post(client, url, content, "paie.csv").json()
    assert seen["problems"] == [] and _removed(seen) == ["Matricule", "Devise", "Section analytique", "Établissement"]
