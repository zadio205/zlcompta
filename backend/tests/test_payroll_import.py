"""
Import des écritures de paie.

Fichiers fabriqués d'après les modèles d'export publiés par des utilisateurs de Silae et d'après le format FEC : aucun
export réel de Silae ou de PayFit n'a servi à ces tests.
"""
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.payroll_import import parse_amount, parse_date
from tests.helpers import balances, new_company

FIXTURE = Path(__file__).parent / "fixtures" / "paie-silae-modele-pennylane.xls"
FEC = "JournalCode\tJournalLib\tEcritureNum\tEcritureDate\tCompteNum\tCompteLib\tCompAuxNum\tCompAuxLib\tPieceRef\tPieceDate\tEcritureLib\tDebit\tCredit\tEcritureLet\tDateLet\tValidDate\tMontantdevise\tIdevise"
SIMPLE = "Date;Compte;Libellé;Débit;Crédit\n31/03/2025;641000;Bruts;3 000,00;\n31/03/2025;421000;Nets;;2 340,00\n31/03/2025;431000;Urssaf;;660,00\n"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def dossier(client):
    company = new_company(client)
    return company["id"], company["fiscal_years"][0]["id"]


def _send(client, dossier, action, content, name="paie.csv", **options):
    cid, fy = dossier
    raw = content.encode("utf-8") if isinstance(content, str) else content
    return client.post(
        f"/api/companies/{cid}/v3/payroll-file/{action}?fiscal_year_id={fy}", files={"file": (name, raw)}, data={"options": json.dumps(options)}
    )


def _preview(client, dossier, content, **options):
    res = _send(client, dossier, "preview", content, **options)
    assert res.status_code == 200, res.text
    return res.json()


def _entries(client, dossier):
    cid, fy = dossier
    return client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy}").json()


def _xlsx(*sheets):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets:
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_silae_excel_model_is_read_and_booked_as_a_draft(client, dossier):
    raw = FIXTURE.read_bytes()
    seen = _preview(client, dossier, raw)
    assert seen["problems"] == [] and seen["recognised"]
    assert {t["label"].split(" (")[0]: t["amount"] for t in seen["totals"]} == {
        "Rémunérations": 5000.0, "Charges sociales patronales": 1500.0, "Net dû au personnel": 3700.0,
        "Dû aux organismes sociaux": 2550.0, "Prélèvement à la source": 250.0,
    }
    assert {a["target"] for a in seen["accounts"] if not a["exists"]} == {"641100"}
    assert _entries(client, dossier) == []  # l'aperçu n'enregistre rien

    refused = _send(client, dossier, "import", raw)
    assert refused.status_code == 400 and "641100" in refused.json()["detail"]
    done = _send(client, dossier, "import", raw, create_accounts=True)
    assert done.status_code == 200, done.text
    assert done.json()["accounts_created"] == ["641100"]
    entry, = _entries(client, dossier)
    assert (entry["status"], entry["journal_code"], entry["ecriture_date"], entry["label"], entry["piece_ref"]) == (
        "OUVERTE", "OD", "2025-03-31", "Paie - 03/2025", "PAIE-2025-03")
    assert balances(client, *dossier)["421000"] == -3700.0


def test_silae_model_with_ec_li_titles(client, dossier):
    text = (
        "EC_NUMERO;EC_DATE;EC_CODE_JOURNAL;EC_EXERCICE;LI_COMPTE;LI_LIBELLE;LI_DEBIT;LI_CREDIT;LI_DEVISE;LI_PIECE;LI_ANAL01\n"
        "1;31/03/2025;OD;25;641000;Paie;100,00;;EUR;;\n2;31/03/2025;OD;25;421000;Paie;;100,00;EUR;;\n"
    )
    seen = _preview(client, dossier, text)
    assert seen["problems"] == [] and len(seen["entries"]) == 1 and seen["entries"][0]["lines_count"] == 2


def test_fec_with_several_entries_and_employee_accounts(client, dossier):
    rows = [FEC]
    for num, day, employee in (("1", "20250131", "DUP"), ("2", "20250131", "MAR"), ("3", "20250228", "DUP")):
        rows.append(f"OD\tOD\t{num}\t{day}\t641000\tBruts\t\t\tB{num}\t{day}\tPaie {employee}\t1000,00\t0,00\t\t\t\t\t")
        rows.append(f"OD\tOD\t{num}\t{day}\t421000\tNets\t{employee}\tSalarié {employee}\tB{num}\t{day}\tPaie {employee}\t0,00\t1000,00\t\t\t\t\t")
    text = "\n".join(rows)
    assert _send(client, dossier, "import", text).status_code == 200
    entries = _entries(client, dossier)
    assert sorted((e["ecriture_date"], e["piece_ref"]) for e in entries) == [("2025-01-31", "B1"), ("2025-01-31", "B2"), ("2025-02-28", "B3")]
    assert {l["comp_aux_num"] for e in entries for l in e["lines"]} == {"", "DUP", "MAR"}


def test_numbered_entries_whose_gaps_cancel_out_are_not_merged(client, dossier):
    text = (
        "Date;N° écriture;Pièce;Compte;Débit;Crédit\n31/03/2025;1;A;641000;100,00;\n31/03/2025;1;A;421000;;90,00\n"
        "31/03/2025;2;B;641000;50,00;\n31/03/2025;2;B;421000;;60,00\n"
    )
    assert any("Écriture(s) 1, 2" in p for p in _preview(client, dossier, text)["problems"])
    assert _send(client, dossier, "import", text).status_code == 400
    # Sans numéro d'écriture, la pièce seule ne sépare pas : l'utilisateur est prévenu de la réunion
    seen = _preview(client, dossier, text, header_row=0, columns={"date": 0, "piece": 2, "account": 3, "debit": 4, "credit": 5})
    assert seen["problems"] == [] and len(seen["entries"]) == 1
    assert any("réunies" in w for w in seen["warnings"])


def test_xlsx_with_title_lines_totals_and_no_date(client, dossier):
    raw = _xlsx(
        ("Synthèse", [["Bulletins", 2]]),
        ("Journal", [
            ["Société Exemple"], [], ["N° de compte", "Intitulé du compte", "Débit (€)", "Crédit (€)"],
            [641000.0, "Rémunérations", 0.1 + 0.2, None], [421, "Personnel", None, 0.3], ["Total", None, 0.3, 0.3],
        ]),
    )
    seen = _preview(client, dossier, raw)
    assert seen["sheet"] == 1 and seen["needs_date"]
    assert any("sans date" in p for p in seen["problems"])
    seen = _preview(client, dossier, raw, entry_date="2025-04-30")
    assert seen["problems"] == [] and seen["needs_date"]
    assert [(a["source"], a["target"], a["exists"]) for a in seen["accounts"]] == [("421", "421000", True), ("641000", "641000", True)]
    assert any("total" in w for w in seen["warnings"])


def test_columns_can_be_given_by_hand(client, dossier):
    text = "03/2025;641000;Bruts;D;100,00\n03/2025;421000;Nets;C;100,00\n"
    seen = _preview(client, dossier, text)
    assert seen["guessed"] and seen["needs_date"] and seen["sample"][0][1] == "641000"
    options = {"header_row": -1, "columns": {"account": 1, "label": 2, "sense": 3, "amount": 4}, "entry_date": "2025-03-31"}
    assert _preview(client, dossier, text, **options)["problems"] == []
    assert _send(client, dossier, "import", text, **options).status_code == 200
    assert balances(client, *dossier)["641000"] == 100.0


@pytest.mark.parametrize("text, expected", [
    (SIMPLE.replace("660,00", "659,00"), "déséquilibrée : 1,00 € de trop au débit"),
    (SIMPLE.replace("3 000,00", "3000,0x"), "Ligne 2 : montant ou sens illisible"),
    (SIMPLE.replace("31/03/2025;421000", "31/02/2025;421000"), "Ligne 3 : date"),
    (SIMPLE.replace("31/03/2025", "31/03/2024"), "hors de l'exercice"),
    (SIMPLE.replace(";421000;", ";;"), "Ligne 3 : montant sans numéro de compte"),
    (SIMPLE.replace("421000", "42-DUPONT"), "invalide"),
])
def test_a_doubtful_file_is_explained_and_never_booked(client, dossier, text, expected):
    assert any(expected in p for p in _preview(client, dossier, text)["problems"])
    assert _send(client, dossier, "import", text, create_accounts=True).status_code == 400
    assert _entries(client, dossier) == []


def test_negative_amounts_change_side(client, dossier):
    text = "Date;Compte;Débit;Crédit\n31/03/2025;641000;100,00;\n31/03/2025;645000;-20,00;\n31/03/2025;421000;;80,00\n"
    assert _send(client, dossier, "import", text).status_code == 200
    assert balances(client, *dossier)["645000"] == -20.0


def test_account_79_is_redirected_since_2025(client, dossier):
    text = "Date;Compte;Débit;Crédit\n31/03/2025;641000;100,00;\n31/03/2025;791000;;100,00\n"
    account = _preview(client, dossier, text)["accounts"][1]
    assert account["target"] == "649000" and "79" in account["note"]
    assert _preview(client, dossier, text, accounts={"791000": "708000"})["accounts"][1]["target"] == "708000"
    assert any("79" in p for p in _preview(client, dossier, text, accounts={"791000": "791000"})["problems"])


def test_one_line_per_account_hides_employees(client, dossier):
    text = (
        "Date;Compte;Libellé;Débit;Crédit\n31/03/2025;641000;Dupont;100,00;\n31/03/2025;641000;Martin;50,00;\n"
        "31/03/2025;421000;Dupont;;100,00\n31/03/2025;421000;Martin;;50,00\n"
    )
    assert _send(client, dossier, "import", text, one_line_per_account=True).status_code == 200
    entry, = _entries(client, dossier)
    assert [(l["account_num"], l["debit"], l["credit"]) for l in entry["lines"]] == [("641000", 150.0, 0.0), ("421000", 0.0, 150.0)]
    assert not any(name in json.dumps(entry) for name in ("Dupont", "Martin"))
    # Même paie renvoyée avec le détail : c'est toujours un doublon
    assert "déjà enregistrée" in _send(client, dossier, "import", text).json()["detail"]


def test_the_same_payroll_is_booked_once_even_when_sent_twice_at_once(client, dossier):
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda _n: _send(client, dossier, "import", SIMPLE), range(2)))
    assert sorted(r.status_code for r in answers) == [200, 400]
    assert len(_entries(client, dossier)) == 1
    other = SIMPLE.replace("3 000,00", "3 100,00").replace("660,00", "760,00")
    seen = _preview(client, dossier, other)
    assert seen["problems"] == [] and any("même mois" in w for w in seen["warnings"])


def test_a_reversed_payroll_can_be_imported_again(client, dossier):
    cid, _fy = dossier
    entry_id = _send(client, dossier, "import", SIMPLE).json()["entries"][0]["id"]
    assert client.post(f"/api/companies/{cid}/entries/{entry_id}/validate").status_code == 200
    assert _preview(client, dossier, SIMPLE)["problems"]
    reversal = client.post(f"/api/companies/{cid}/entries/{entry_id}/extourne", json={"extourne_date": "2025-03-31"})
    assert reversal.status_code == 200, reversal.text
    assert _preview(client, dossier, SIMPLE)["problems"] == []


def test_nothing_is_kept_when_one_entry_fails(client, dossier, monkeypatch):
    from app.services import payroll_import

    calls = []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise payroll_import.HTTPException(status_code=500, detail="panne")
        return real(*args, **kwargs)

    real = payroll_import.create_journal_entry
    monkeypatch.setattr(payroll_import, "create_journal_entry", second_fails)
    text = SIMPLE + "".join(l.replace("31/03", "30/04") + "\n" for l in SIMPLE.splitlines()[1:])
    assert _send(client, dossier, "import", text).status_code == 500
    assert _entries(client, dossier) == []


@pytest.mark.parametrize("raw, expected", [
    (b"", "vide"), (b"%PDF-1.7", "PDF"), (b"<html><table></table></html>", ".xlsx"), (b"PK\x03\x04abc", "illisible"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1abc", "illisible"), (b"\x89PNG\x00\x01", "ni un tableur"),
])
def test_unusable_files_get_a_clear_answer(client, dossier, raw, expected):
    res = _send(client, dossier, "preview", raw)
    assert res.status_code == 400 and expected in res.json()["detail"]


def test_unknown_year_or_settings(client, dossier):
    assert _send(client, (dossier[0], 999999), "preview", SIMPLE).status_code == 404
    bad = client.post(f"/api/companies/{dossier[0]}/v3/payroll-file/preview?fiscal_year_id={dossier[1]}", files={"file": ("p.csv", b"a")}, data={"options": "{"})
    assert bad.status_code == 400


@pytest.mark.parametrize("cell, expected", [
    ("1 234,56", "1234.56"), ("1\u202f234,56 €", "1234.56"), ("1.234,56", "1234.56"), ("1,234.56", "1234.56"), ("1234.5", "1234.50"),
    ("(12,00)", "-12.00"), ("12,00-", "-12.00"), ("-0,01", "-0.01"), (1234.560000001, "1234.56"), (None, "0"), ("", "0"), ("1.234.567", "1234567.00"),
])
def test_amounts(cell, expected):
    assert parse_amount(cell) == Decimal(expected)


@pytest.mark.parametrize("cell", ["1,234", "12a", "NaN", float("nan"), float("inf"), True, "1;2"])
def test_an_ambiguous_amount_is_refused(cell):
    with pytest.raises(ValueError):
        parse_amount(cell)


@pytest.mark.parametrize("cell", ["31/12/2025", "2025-12-31", "20251231", "31122025", "31.12.25", "311225", 46022, datetime(2025, 12, 31, 5), "31/12/2025 00:00:00"])
def test_dates(cell):
    assert parse_date(cell) == date(2025, 12, 31)


def _quadra(account, sense, cents, label="Paie", day="310325", journal="OD", piece=""):
    line = f"M{account:<8}{journal[:2]:<2}000{day} {label[:20]:<20}{sense}{cents:+013d}{'':8}000000{'':5}{piece:<5}{'':20}{piece:<8}EUR{journal:<3}{'':3}{label:<30}"
    assert (line[41], line[42], line[110:113].strip(), line[116:146].strip()) == (sense, "+" if cents >= 0 else "-", journal, label)
    return line


def _pnm(account, sense, amount, kind="G", aux="", label="Paie", reference="BP03"):
    line = f"PAI310325OD{account:<13}{kind}{aux:<13}{reference:<13}{label:<25}S{'':6}{sense}{amount:>20}N"
    assert len(line) == 105  # plus courte des longueurs admises par Sage
    return line


def test_quadra_text_file(client, dossier):
    lines = [
        f"C{'64110000':<8}{'Salaires bruts':<30}", _quadra("64110000", "D", 500000, "Salaires de mars 2025 du siège"), "I00100+000000500000SIEGE     ",
        _quadra("42100000", "C", 380000), _quadra("43100000", "D", -120000),
    ]
    raw = "\r\n".join(lines).encode("cp1252")
    seen = _preview(client, dossier, raw)
    assert (seen["problems"], seen["layout"]) == ([], "Quadra (ASCII)")
    assert any("analytique" in w for w in seen["warnings"])
    assert seen["accounts"][-1]["file_label"] == "Salaires bruts"
    assert _send(client, dossier, "import", raw, name="paie.txt", create_accounts=True).status_code == 200
    entry, = _entries(client, dossier)
    assert entry["ecriture_date"] == "2025-03-31"
    assert [(l["account_num"], l["debit"], l["credit"]) for l in entry["lines"]] == [("64110000", 5000.0, 0.0), ("421000", 0.0, 3800.0), ("431000", 0.0, 1200.0)]
    assert entry["lines"][0]["line_label"] == "Salaires de mars 2025 du siège"


@pytest.mark.parametrize("company_line", [["Société Exemple"], []])
def test_sage_pnm_text_file(client, dossier, company_line):
    lines = company_line + [_pnm("641000", "D", "1000.00"), _pnm("421000", "C", "1000.00", "X", "DUPONT"), "", ""]
    raw = "\r\n".join(lines).encode("cp1252")
    assert _preview(client, dossier, raw)["layout"] == "Sage (PNM)"
    assert _send(client, dossier, "import", raw, name="paie.txt").status_code == 200
    entry, = _entries(client, dossier)
    assert entry["piece_ref"] == "BP03" and [l["comp_aux_num"] for l in entry["lines"]] == ["", "DUPONT"]


def test_a_damaged_fixed_width_line_is_named_not_skipped(client, dossier):
    quadra = [_quadra("641000", "D", 100), _quadra("421000", "C", 100), "M421000  OD000310325 coupée"]
    assert "Ligne 3 : montant ou sens illisible." in _preview(client, dossier, "\n".join(quadra))["problems"]
    pnm = ["Société", _pnm("641000", "D", "1.00"), _pnm("421000", "C", "1.00"), "PAI310325 coupée"]
    assert "Ligne 4 : montant ou sens illisible." in _preview(client, dossier, "\n".join(pnm))["problems"]


@pytest.mark.parametrize("text, expected", [
    ("31/03/2025;PAI;641000;Salaires;1000,00;0,00\n31/03/2025;PAI;421000;Nets;0,00;1000,00\n", {"account": 2, "date": 0, "label": 3, "debit": 4, "credit": 5}),
    ("31/03/2025;PAI;641000;Salaires;;1000,00\n31/03/2025;PAI;421000;Nets;1000,00;\n", {"account": 2, "date": 0, "label": 3, "debit": 5, "credit": 4}),
    ("1,20250331,641000,Salaires,D,1000.00\n1,20250331,421000,Nets,C,1000.00\n", {"account": 2, "date": 1, "label": 3, "sense": 4, "amount": 5}),
    ("641000\tSalaires\t1000,00\n421000\tNets\t-1000,00\nTotal\t\t0,00\n", {"account": 0, "label": 1, "amount": 2}),
    ("Paie de mars\nQ;K;X;Y\n31/03/2025;641000;1000,00;\n31/03/2025;421000;;1000,00\n", {"account": 1, "date": 0, "debit": 2, "credit": 3}),
])
def test_columns_without_titles_are_deduced_and_announced(client, dossier, text, expected):
    seen = _preview(client, dossier, text, entry_date="2025-03-31")
    assert seen["columns"] == expected and seen["guessed"] and seen["problems"] == []
    assert any("déduites" in w for w in seen["warnings"])
    assert {t["label"][:4]: t["amount"] for t in seen["totals"]} == {"Rému": 1000.0, "Net ": 1000.0}


@pytest.mark.parametrize("text", [
    "31/03/2025;641000;1000,00;\n31/03/2025;421000;;900,00\n",  # déséquilibré
    "641000;1000,00;500,00\n421000;-1000,00;-500,00\n",  # deux lectures possibles
])
def test_doubtful_columns_are_left_to_the_user(client, dossier, text):
    seen = _preview(client, dossier, text)
    assert not seen["recognised"] and not seen["guessed"]


def _rows(separator, *rows):
    return "\n".join(separator.join(r) for r in rows) + "\n"


# Modèles d'import de logiciels comptables, que visent les exports de paie. Colonnes reprises des exports de Dolibarr
# (accountancyexport.class.php).
SOFTWARE = {
    "ACD (iSuite Expert)": _rows(";", *(
        ["7", "31/03/2025", "2025", "03", "31", "BP03", "Paie de mars", a, "Paie", d, c, "1 000,00", "OD"]
        for a, d, c in (("641000", "1 000,00", "0,00"), ("421000", "0,00", "1 000,00")))),
    "Cegid": _rows(";", *(["31032025", "OD", a, "", s, "1000,00", "Paie de mars", "BP03"] for a, s in (("641000", "D"), ("421000", "C")))),
    "Cogilog": _rows("\t", *(
        ["OD", "31032025", "BP03", a, "", "Paie de mars", "31032025", d, c, "BP03", "Paie de mars"] for a, d, c in (("641000", "1000,00", ""), ("421000", "", "1000,00")))),
    "Coala": _rows(";", *(["31/03/2025", "OD", a, "7", "BP03", d, c, "E", ""] for a, d, c in (("641000", "1000,00", "0,00"), ("421000", "0,00", "1000,00")))),
    "EBP": _rows(",", *([n, "31032025", "OD", a, '"Paie, mars"', '"BP03"', "1000.00", s, "31032025"] for n, a, s in (("1", "641000", "D"), ("2", "421000", "C")))),
    "Agiris Isacompta": _rows(";", *(
        ["7", "Paie", "31032025", "Paie", a, "Compte", "BP03", d, c, "1000,00", s, "", "OD"] for a, d, c, s in (("641000", "1000,00", "0,00", "D"), ("421000", "0,00", "1000,00", "C")))),
    "eWinfic": _rows("|", *(
        ["OD", "31032025", "     1", f"{n:>6}", "310325", a, f"{d:>13}", f"{c:>13}", f"{'Paie de mars':<30}", "  ", "    7", "    ", "31032025", "1", " ", " ", "0,000000000", "  ", ""]
        for n, a, d, c in ((1, "641000", "1000,00", "0,00"), (2, "421000", "0,00", "1000,00")))),
    "Charlemagne": _rows("\t", ["Date", "Journal", "Compte", "Libellé compte", "Pièce", "Libellé opération", "Montant", "S", "Analytique 1"], *(
        ["20250331", "OD", a, "Compte", "BP03", "Paie de mars", "1000,00", s, ""] for a, s in (("641000", "D"), ("421000", "C")))),
    "Ciel (XIMPORT)": _rows("", *(
        [f"{'7':<5}", "OD", "20250331", " " * 8, f"{'BP03':<12}", f"{a:<11}", f"{'Paie de mars':<25}", f"{'1000,00':>13}", s, " " * 18, f"{'Compte':<34}", "O2003"]
        for a, s in (("641000", "D"), ("421000", "C")))),
    "texte aligné, avec présentation": (
        "Journal de paie de la société Exemple - mars 2025\n\n"
        "Compte     Désignation            Débit      Crédit\n641000     Salaires bruts      1 000,00\n421000     Nets à payer                    1 000,00\n"
    ),
    "titres abrégés": "Dt écriture;Jal;N° cpte;Lib. cpte;Lib.;Mt débit;Mt crédit\n31/03/2025;OD;641000;Bruts;Paie;1000,00;\n31/03/2025;OD;421000;Nets;Paie;;1000,00\n",
}


@pytest.mark.parametrize("software", SOFTWARE)
def test_exports_for_any_accounting_software_are_read_without_settings(client, dossier, software):
    raw = SOFTWARE[software].encode("cp1252")
    seen = _preview(client, dossier, raw, entry_date="2025-03-31")
    assert seen["problems"] == [], seen["columns"]
    assert seen["needs_date"] == software.startswith("texte aligné")
    assert _send(client, dossier, "import", raw, name="paie.txt", entry_date="2025-03-31").status_code == 200
    entry, = _entries(client, dossier)
    assert entry["ecriture_date"] == "2025-03-31"
    assert [(l["account_num"], l["debit"], l["credit"]) for l in entry["lines"]] == [("641000", 1000.0, 0.0), ("421000", 0.0, 1000.0)]


def test_any_fixed_width_text_can_be_cut_by_hand(client, dossier):
    text = "***ENTETE\nPAI31032025OD641000D000000100050Bruts\nPAI31032025OD421000C000000100050Nets\n"
    seen = _preview(client, dossier, text)
    assert not seen["recognised"] and "où commence chaque colonne" in seen["problems"][0]
    assert seen["raw_lines"][1].startswith("PAI31032025")
    options = {"cuts": [1, 4, 12, 14, 20, 21, 33], "cents": True}
    seen = _preview(client, dossier, text, **options)
    assert seen["problems"] == [] and seen["guessed"]
    assert _send(client, dossier, "import", text, **options).status_code == 200
    assert balances(client, *dossier)["641000"] == 1000.5
    # Un montant à virgule n'est pas en centimes
    assert any("illisible" in p for p in _preview(client, dossier, SIMPLE.replace("660,00", "660,50"), cents=True)["problems"])
