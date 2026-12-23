"""Déclarations de TVA et relevé de solde d'IS sur les imprimés officiels : cases, totaux, édition, montants écrits."""
import io
from datetime import date

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.cerfa_editions import CERFA_NUMBERS, OFFICIAL_EDITIONS, filing_edition
from app.database import SessionLocal
from app.main import app
from app.models import Company, FiscalYear, TaxFormAdjustment
from app.services.cerfa_officiel import _pages, _positions
from app.services.edi import EdificasBuilderService
from app.services.payment_forms import corporate_tax_balance, euros
from app.services.plaquette_cerfa import form_start_pages

from helpers import new_company, post_entry

FORMS = {"3310-CA3-SD": "10963", "3517-S-SD": "11417", "2572-SD": "12404"}


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _set(cid, **fields):
    with SessionLocal() as db:
        company = db.get(Company, cid)
        for key, value in fields.items():
            setattr(company, key, value)
        db.commit()


def _written(pdf: bytes, edition: int, form: str) -> dict:
    """Texte ajouté par ZLCompta dans chaque case : lu à son emplacement, sans les pointillés de l'imprimé."""
    spec, pages, out = _positions(edition)[form], PdfReader(io.BytesIO(pdf)).pages, {}
    pieces = []
    for number, page in enumerate(pages):
        height = float(page.mediabox.height)

        def visit(text, cm, tm, font, size, number=number, height=height):
            if text.strip() and font and font.get("/BaseFont") == "/Helvetica":
                pieces.append((number, tm[4] * cm[0] + cm[4], height - (tm[5] * cm[3] + cm[5]), text.strip()))
        page.extract_text(visitor_text=visit)
    for key, (page, left, top, right, bottom) in spec["zones"].items():
        hits = [t for n, x, y, t in pieces if n == page and left - 1 <= x <= right and top <= y <= bottom + 2]
        if hits:
            out[key] = hits[0]
    return out


@pytest.mark.parametrize("form, closing, edition, status", [
    ("3310-CA3-SD", date(2025, 11, 30), 2025, "OFFICIELLE"),
    ("3310-CA3-SD", date(2025, 12, 31), 2026, "OFFICIELLE"),  # décembre se dépose en janvier
    ("3517-S-SD", date(2025, 9, 30), 2025, "OFFICIELLE"),
    ("3517-S-SD", date(2025, 12, 31), 2026, "OFFICIELLE"),
    ("2572-SD", date(2025, 8, 31), 2025, "OFFICIELLE"),  # solde dû le 15 décembre 2025
    ("2572-SD", date(2025, 9, 30), 2026, "OFFICIELLE"),  # solde dû le 15 janvier 2026
    ("2572-SD", date(2026, 12, 31), 2026, "PROVISOIRE"),
])
def test_edition_is_the_filing_year(form, closing, edition, status):
    found = filing_edition(form, closing)
    assert (found["edition"], found["status"]) == (edition, status)


@pytest.mark.parametrize("edition", OFFICIAL_EDITIONS)
@pytest.mark.parametrize("form", FORMS)
def test_every_edition_carries_the_printed_cerfa_number(form, edition):
    spec = _positions(edition)[form]
    text = PdfReader(io.BytesIO(_pages(edition, spec["pdf"]))).pages[spec["pages"][0]].extract_text().replace(" ", "")
    assert CERFA_NUMBERS[edition][FORMS[form]] in text


def test_ca3_is_filled_on_the_official_form(client):
    company = new_company(client, name="Menuiserie du Port", postal_code="75011")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    _set(cid, tva_regime="CA3_MENSUEL")
    post_entry(client, cid, fid, "2025-03-10", [("411000", 12000.60, "C1"), ("706000", -10000.50), ("445710", -2000.10)])
    post_entry(client, cid, fid, "2025-03-12", [("607000", 1000.0), ("445660", 200.0), ("445200", -200.0), ("401000", -1000.0, "F1")])
    post_entry(client, cid, fid, "2025-03-15", [("218300", 2502.0), ("445620", 500.40), ("404000", -3002.40, "F2")])
    params = {"fiscal_year_id": fid, "period_code": "M03"}
    decl = client.get(f"/api/companies/{cid}/edi/tva", params=params).json()
    res = client.get(f"/api/companies/{cid}/edi/tva/pdf", params=params)
    assert res.status_code == 200 and "3310-CA3-SD-20250301-20250331" in res.headers["content-disposition"]
    boxes = _written(res.content, 2025, "3310-CA3-SD")
    assert (boxes["A1"], boxes["B2"], boxes["08:B"], boxes["08:T"]) == ("10 001", "1 000", "11 001", "2 200")
    assert (boxes["16"], boxes["17"], boxes["19"], boxes["20"], boxes["23"]) == ("2 200", "200", "500", "200", "700")
    assert (boxes["TD"], boxes["28"], boxes["32"]) == ("1 500", "1 500", "1 500") and "25" not in boxes and "@NEANT" not in boxes
    assert "MENUISERIE" in boxes["@NAME"].upper() and (boxes["@DAY2"], boxes["@MONTH2"], boxes["@YEAR2"]) == ("31", "03", "2025")
    assert decl["total_a_payer"] == 1500 and decl["cerfa"] == "Cerfa 10963*30 (édition 2025)"
    assert {l["code"]: l["amount"] for l in decl["lines"]}["32"] == 1500


def test_ca3_credit_and_nil_return(client):
    company = new_company(client)
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    _set(cid, tva_regime="CA3_MENSUEL")
    post_entry(client, cid, fid, "2025-04-12", [("606000", 1000.0), ("445660", 200.0), ("401000", -1200.0, "F1")])
    url = f"/api/companies/{cid}/edi/tva/pdf"
    credit = _written(client.get(url, params={"fiscal_year_id": fid, "period_code": "M04"}).content, 2025, "3310-CA3-SD")
    assert (credit["25"], credit["27"]) == ("200", "200") and "32" not in credit
    nil = _written(client.get(url, params={"fiscal_year_id": fid, "period_code": "M07"}).content, 2025, "3310-CA3-SD")
    assert nil["@NEANT"] == "X" and "16" not in nil


def test_ca12_separates_its_lines_and_deducts_instalments(client):
    company = new_company(client, postal_code="75011")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    _set(cid, tva_regime="CA12")
    post_entry(client, cid, fid, "2025-02-10", [("411000", 12000.0, "C1"), ("706000", -10000.0), ("445710", -2000.0)])
    post_entry(client, cid, fid, "2025-03-12", [("604000", 500.0), ("445660", 100.0), ("445200", -100.0), ("401000", -500.0, "F1")])
    post_entry(client, cid, fid, "2025-07-15", [("445810", 550.0), ("512000", -550.0)], journal_code="BQ")
    post_entry(client, cid, fid, "2025-12-15", [("445810", 400.0), ("512000", -400.0)], journal_code="BQ")
    params = {"fiscal_year_id": fid}
    decl = client.get(f"/api/companies/{cid}/edi/tva", params=params).json()
    boxes = _written(client.get(f"/api/companies/{cid}/statements/pdf/tva", params=params).content, 2026, "3517-S-SD")
    assert (boxes["5A:B"], boxes["5A:T"], boxes["AC:B"], boxes["AC:T"]) == ("10 000", "2 000", "500", "100")
    assert (boxes["16"], boxes["19"], boxes["22"], boxes["26"], boxes["28"]) == ("2 100", "2 100", "100", "100", "2 000")
    assert (boxes["ACOMPTE1"], boxes["ACOMPTE2"]) == ("550", "400")
    assert (boxes["TOT1"], boxes["30"], boxes["33"], boxes["54"], boxes["56"], boxes["57"]) == ("950", "950", "1 050", "1 050", "1 050", "2 000")
    assert decl["form_code"] == "3517-S-SD" and decl["total_a_payer"] == decl["tva_a_payer"] == 1050

    post_entry(client, cid, fid, "2025-12-20", [("445810", 1100.0), ("512000", -1100.0)], journal_code="BQ")
    refund = _written(client.get(f"/api/companies/{cid}/edi/tva/pdf", params=params).content, 2026, "3517-S-SD")
    assert (refund["34"], refund["35"], refund["49"], refund["51"]) == ("50", "50", "50", "50") and "56" not in refund


def _edi_values(content: str, form: str) -> dict:
    """Valeur de chaque donnée du formulaire, par code EDI et segment. Une donnée répétée serait rejetée."""
    out, key = {}, None
    for line in content.splitlines():
        if line.startswith("IND++"):
            key = f"{line[25:27]}/{line[27:30]}" if line[5:15].strip() == form else None
            assert key not in out
        elif key and line.startswith(("MOA+ZZZ:", "DTM+ZZZ:", "CAV+")):
            out[key] = line.split("+")[1].rstrip("'") if line.startswith("CAV") else line.split(":")[1].rstrip("'")
    return out


def _edi_files(client, cid, fid, period="ANNUEL", form="3517SCA12"):
    """Les deux chemins qui produisent le fichier : l'onglet EDI-TVA et la fenêtre de télétransmission."""
    tx = client.post(f"/api/companies/{cid}/edi/generate", json={"fiscal_year_id": fid, "procedure": "EDI-TVA", "period_code": period}).json()
    with SessionLocal() as db:
        built = EdificasBuilderService().build_tva_edi(db, cid, fid, period_code=period)
        assert built["syntax_check"]["valid"] is True
        tab, window = _edi_values(tx["edifact_payload"], form), _edi_values(built["content"], form)
    assert tab == window and tx["amount_due"] == built["amount_due"]
    # Le fichier se télécharge depuis l'historique
    row = next(t for t in client.get("/api/edi/transmissions", params={"company_id": cid}).json() if t["id"] == tx["id"])
    download = client.get(f"/api/edi-edificas/transmissions/{tx['id']}/download")
    assert row["has_file"] and download.content.decode("iso-8859-15") == tx["edifact_payload"]
    return tab, built


def test_ca12_edi_file_carries_the_boxes_of_the_form(client):
    company = new_company(client, postal_code="75011")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    _set(cid, tva_regime="CA12", siret=company["siren"] + "00013")
    nil, _built = _edi_files(client, cid, fid)
    assert nil == {"SD/CCI": "X:TBX:211"}  # « néant » : SD sur la CA12, KF y désigne une autre taxe

    post_entry(client, cid, fid, "2025-02-10", [("411000", 12000.6, "C1"), ("706000", -10000.5), ("445710", -2000.1)])
    post_entry(client, cid, fid, "2025-03-12", [("604000", 500.0), ("445660", 100.0), ("445200", -100.0), ("401000", -500.0, "F1")])
    post_entry(client, cid, fid, "2025-07-15", [("445810", 550.0), ("512000", -550.0)], journal_code="BQ")
    due, built = _edi_files(client, cid, fid)
    assert due == {
        "EW/MOA": "10001", "FW/MOA": "2000", "EH/MOA": "500", "EZ/MOA": "100", "FR/MOA": "2100", "GC/MOA": "2100",
        "HA/MOA": "100", "HC/MOA": "100", "KD/MOA": "100", "LA/MOA": "2000", "MD/MOA": "550", "MM/MOA": "550", "MA/MOA": "550",
        "NA/MOA": "1450", "SA/MOA": "1450", "SC/MOA": "1450", "VA/MOA": "2000", "TB/CCI": "X:TBX:211", "UB/DTM": "2025",
    }
    form = client.get(f"/api/companies/{cid}/edi/tva", params={"fiscal_year_id": fid, "period_code": "ANNUEL"}).json()
    assert built["amount_due"] == 1450 == next(l["amount"] for l in form["lines"] if l["code"] == "56")

    post_entry(client, cid, fid, "2025-12-15", [("445810", 1500.0), ("512000", -1500.0)], journal_code="BQ")
    refund, built = _edi_files(client, cid, fid)
    assert (refund["MF/MOA"], refund["MA/MOA"], refund["TD/CCI"], refund["UD/DTM"]) == ("1500", "2050", "X:TBX:211", "2025")
    assert (refund["NB/MOA"], refund["NC/MOA"], refund["RA/MOA"], refund["RC/MOA"]) == ("50", "50", "50", "50")
    assert "SC/MOA" not in refund and (built["amount_due"], built["credit_tva"]) == (0, 50)


def test_ca3_edi_file_carries_the_boxes_of_the_form(client):
    company = new_company(client, postal_code="75011")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    _set(cid, tva_regime="CA3_MENSUEL", siret=company["siren"] + "00013")
    # Deux ventes à 0,50 € de TVA : l'arrondi se fait ligne par ligne, et les totaux suivent
    post_entry(client, cid, fid, "2025-03-10", [("411000", 1203.0, "C1"), ("706000", -1002.5), ("445710", -200.5)])
    post_entry(client, cid, fid, "2025-03-11", [("411000", 115.5, "C1"), ("706000", -105.0), ("445710", -10.5)])
    post_entry(client, cid, fid, "2025-03-12", [("607000", 100.0), ("445660", 20.0), ("445200", -20.0), ("401000", -100.0, "F1")])
    due, built = _edi_files(client, cid, fid, "M03", "3310CA3")
    assert due == {
        "CA/MOA": "1108", "CC/MOA": "100", "FP/MOA": "1103", "GP/MOA": "221", "FR/MOA": "105", "GR/MOA": "11", "GH/MOA": "232",
        "GJ/MOA": "20", "HB/MOA": "20", "HG/MOA": "20", "KA/MOA": "212", "ND/MOA": "212", "KE/MOA": "212",
    }
    decl = client.get(f"/api/companies/{cid}/edi/tva", params={"fiscal_year_id": fid, "period_code": "M03"}).json()
    assert built["amount_due"] == decl["total_a_payer"] == 212
    assert _edi_files(client, cid, fid, "M08", "3310CA3")[0] == {"KF/CCI": "X:TBX:211"}

    post_entry(client, cid, fid, "2025-04-12", [("606000", 1000.0), ("445660", 200.0), ("401000", -1200.0, "F1")])
    credit, built = _edi_files(client, cid, fid, "M04", "3310CA3")
    assert credit == {"HB/MOA": "200", "HG/MOA": "200", "JA/MOA": "200", "JC/MOA": "200"}
    assert (built["amount_due"], built["credit_tva"]) == (0, 200)


@pytest.mark.parametrize("closing, paid, box, year, warned", [
    ("2025-12-31", "2025-06-30", "acompte_juillet", 2025, False),
    ("2025-12-31", "2025-12-24", "acompte_decembre", 2025, False),
    ("2025-12-31", "2025-01-05", None, None, True),  # acompte de décembre 2024 : déduit de la déclaration précédente
    ("2026-06-30", "2026-01-05", "acompte_decembre", 2025, False),  # exercice décalé : décembre est dans l'exercice
])
def test_each_instalment_goes_to_its_month(client, closing, paid, box, year, warned):
    from app.services.payment_forms import vat_form
    from app.services.tva import compute_vat

    company = new_company(client)
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    _set(cid, tva_regime="CA12")
    with SessionLocal() as db:
        year_row, end = db.get(FiscalYear, fid), date.fromisoformat(closing)
        year_row.start_date, year_row.end_date = date(end.year - (end.month < 12), end.month % 12 + 1, 1), end
        db.commit()
    post_entry(client, cid, fid, paid, [("445810", 300.0), ("512000", -300.0)], journal_code="BQ")
    with SessionLocal() as db:
        vat = compute_vat(db, cid, fid, "ANNUEL")
        if box:
            assert vat[box] == {"amount": 300.0, "year": year} and vat["acomptes_44581"] == 300.0
        else:
            assert vat["acomptes_44581"] == 0 and vat_form(vat)["cells"]["30"] == 0
        assert any("44581" in w for w in vat["warnings"]) is warned


def test_overseas_rates_have_their_own_lines(client):
    company = new_company(client, postal_code="97400")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    entries = lambda: post_entry(client, cid, fid, "2025-02-10", [("411000", 1085.0, "C1"), ("706000", -1000.0), ("445710", -85.0)])
    entries()
    for regime, form, line in (("CA3_MENSUEL", "3310-CA3-SD", "10"), ("CA12", "3517-S-SD", "07")):
        _set(cid, tva_regime=regime)
        period = "M02" if regime == "CA3_MENSUEL" else "ANNUEL"
        edition = 2025 if regime == "CA3_MENSUEL" else 2026
        res = client.get(f"/api/companies/{cid}/edi/tva/pdf", params={"fiscal_year_id": fid, "period_code": period})
        boxes = _written(res.content, edition, form)
        assert (boxes[f"{line}:B"], boxes[f"{line}:T"]) == ("1 000", "85")


def test_vat_exempt_company_has_no_return(client):
    company = new_company(client)
    _set(company["id"], tva_regime="FRANCHISE")
    res = client.get(f"/api/companies/{company['id']}/edi/tva/pdf", params={"fiscal_year_id": company["fiscal_years"][0]["id"]})
    assert res.status_code == 400 and "franchise" in res.json()["detail"]


def test_corporate_tax_balance_is_filled_on_the_official_form(client):
    company = new_company(client, tax_regime="REEL_NORMAL", tax_system="IS")
    cid, fid = company["id"], company["fiscal_years"][0]["id"]
    post_entry(client, cid, fid, "2025-03-10", [("512000", 100000.0), ("706000", -100000.0)])
    with SessionLocal() as db:
        db.add(TaxFormAdjustment(company_id=cid, fiscal_year_id=fid, acomptes_is_verses=5000, dons_mecenat=1000))
        db.commit()
    forms = client.get(f"/api/companies/{cid}/tax-forms", params={"fiscal_year_id": fid}).json()["forms"]
    slip = next(f for f in forms if f["code"] == "2572-SD")
    assert slip["amount_due"] == 15150 and slip["totals"]["is_brut"] == 20750

    single = client.get(f"/api/companies/{cid}/tax-forms/2572-SD/pdf", params={"fiscal_year_id": fid}).content
    boxes = _written(single, 2026, "2572-SD")
    assert (boxes["I-A01:B"], boxes["I-A01"], boxes["I-A02:B"], boxes["I-A02"], boxes["I-A05"]) == ("57 500", "14 375", "42 500", "6 375", "20 750")
    assert (boxes["II-B01"], boxes["II-B22"], boxes["APRES_C"], boxes["II-D01"]) == ("600", "600", "20 150", "5 000")
    assert (boxes["01"], boxes["05"], boxes["11"]) == ("15 150", "15 150", "15 150") and "12" not in boxes
    assert (boxes["@START"], boxes["@END"]) == ("01/01/2025", "31/12/2025")

    whole = client.get(f"/api/companies/{cid}/plaquette/pdf", params={"fiscal_year_id": fid, "codes": "2065-SD,2571-SD,2572-SD"}).content
    pages = form_start_pages(whole)
    assert list(pages) == ["2065-SD", "2571-SD", "2572-SD"]
    assert "RELEVE DE SOLDE 2026" in PdfReader(io.BytesIO(whole)).pages[pages["2572-SD"] - 1].extract_text()
    catalog = client.get(f"/api/companies/{cid}/plaquette/catalog", params={"fiscal_year_id": fid}).json()
    entry = next(f for f in catalog["forms"] if f["code"] == "2572-SD")
    assert entry["cerfa_full"] == "Cerfa 12404*23 (édition 2026)" and entry["rows"][0]["code"] == "I-A01"


def test_balance_totals_are_the_sum_of_the_printed_lines():
    form = corporate_tax_balance(
        edition=2026, base_normal=10_000_000.4, tax_normal=2_500_000.5, base_reduced=0, tax_reduced=0, sponsorship=100.5, research=3_000_000,
        carry_back=0, instalments=1000, social_base=1_737_000.5, social=57_321.02,
    )
    c = form["cells"]
    assert c["I-A05"] == 2_500_001 and c["II-B22"] == 3_000_101 and c["APRES_C"] == 0  # imputation limitée à l'impôt
    assert (c["01"], c["06"], c["03"]) == (0, 1000, 57_321)  # la contribution sociale reste due, l'excédent d'IS la réduit
    assert c["11"] == 56_321 and c["12"] == 0 and form["totals"]["balance"] == 56_321
    assert [euros(v) for v in (0.5, 0.49, -0.5, 1.005, 2.5)] == [1, 0, -1, 1, 3]
