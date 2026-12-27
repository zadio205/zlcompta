"""Facturation : plusieurs lignes et taux, acomptes et solde, abonnements."""
import io
from datetime import date, timedelta
from decimal import Decimal

import pytest
from facturx import xml_check_xsd
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.database import SessionLocal
from app.main import app
from app.models import CommercialDoc, FacturXInvoice, JournalEntry
from app.schemas import InvoiceLineIn
from app.services.cii import InvalidInvoice, parse_cii, read_sheet
from app.services.invoice_lines import deposit_lines, read_lines, totals, vat_breakdown
from app.services.subscriptions import add_months, list_subscriptions, set_suspended

from helpers import balances, new_company, post_entry

THIS_YEAR = date.today().year
MIXED = [
    {"description": "Pose de cloisons", "quantity": 3, "unit_price": 333.33, "tva_rate": 20},
    {"description": "Travaux d'amélioration", "quantity": 1, "unit_price": 500, "tva_rate": 10, "account_num": "704000"},
    {"description": "Plaques de plâtre", "quantity": 12.5, "unit_price": 8.4, "tva_rate": 20, "account_num": "707000"},
    {"description": "Remise commerciale", "quantity": 1, "unit_price": -100, "tva_rate": 20},
]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def dossier(client):
    company = new_company(client, initial_millesime=THIS_YEAR)
    cid, fy = company["id"], company["fiscal_years"][0]
    return cid, fy, _party(client, cid)


def _party(client, cid, **over):
    body = {"code_aux": "C1", "name": "Dupont", "address": "2 rue du Port", "postal_code": "69002", "city": "Lyon", **over}
    return client.post(f"/api/companies/{cid}/v3/crm/third-parties", json=body).json()["id"]


def _doc(client, dossier, lines, doc_type="DEVIS", **over):
    cid, fy, party = dossier
    body = {
        "fiscal_year_id": fy["id"], "third_party_id": party, "doc_type": doc_type, "issue_date": f"{THIS_YEAR}-01-01",
        "due_date": f"{THIS_YEAR}-02-01", "description": "Chantier Lyon", "lines": lines, **over,
    }
    return client.post(f"/api/companies/{cid}/v3/crm/documents", json=body)


def _documents(client, dossier):
    cid, fy, _party_id = dossier
    return {d["doc_number"]: d for d in client.get(f"/api/companies/{cid}/v3/crm?fiscal_year_id={fy['id']}").json()["documents"]}


def _post(client, dossier, doc_id, action, **body):
    return client.post(f"/api/companies/{dossier[0]}/v3/crm/documents/{doc_id}/{action}", json=body)


def _xml(number, cid):
    with SessionLocal() as db:
        return db.query(FacturXInvoice).filter_by(company_id=cid, invoice_number=number).one().xml_payload


def _check_file(xml):
    """Schéma officiel, puis les règles de calcul de la norme que le schéma ne contrôle pas."""
    assert xml_check_xsd(xml.encode(), flavor="factur-x", level="en16931")
    invoice, sheet = parse_cii(xml), read_sheet(xml)
    lines = [(Decimal(q), Decimal(p), Decimal(r), Decimal(t)) for _n, q, p, r, t in sheet.lines]
    assert sum(t for *_x, t in lines) == invoice.amount_ht == sum(t.basis for t in invoice.taxes)  # BR-CO-10, BR-CO-13
    assert all(p >= 0 for _q, p, _r, _t in lines)  # BR-27
    assert all(abs(q * p - t) <= Decimal("0.005") for q, p, _r, t in lines)
    for tax in invoice.taxes:
        assert tax.basis == sum(t for *_x, r, t in lines if r == tax.rate)  # BR-S-08
        assert abs(tax.amount - tax.basis * tax.rate / 100) <= Decimal("0.005")  # BR-CO-17
    assert invoice.amount_tva == sum(t.amount for t in invoice.taxes) and invoice.amount_ht + invoice.amount_tva == invoice.amount_ttc
    return invoice, sheet


# --- Lignes et taux ---
def test_an_invoice_with_several_rates_is_consistent_everywhere(client, dossier):
    cid, fy, _p = dossier
    res = _doc(client, dossier, MIXED, "FACTURE")
    assert res.status_code == 200, res.text
    # 20 % : 999,99 + 105,00 - 100,00 = 1 004,99 ; 10 % : 500,00
    assert res.json()["amount_ttc"] == 1004.99 + 201.0 + 550.0
    number = res.json()["doc_number"]
    invoice, sheet = _check_file(_xml(number, cid))
    assert [(float(t.rate), float(t.basis), float(t.amount)) for t in invoice.taxes] == [(20.0, 1004.99, 201.0), (10.0, 500.0, 50.0)]
    assert sheet.lines[3][1:3] == ("-1.0000", "100.0000") and "livraison de biens et prestation de services" in sheet.notes[0]
    assert balances(client, cid, fy["id"]) == {"411000": 1755.99, "706000": -899.99, "704000": -500.0, "707000": -105.0, "445710": -251.0}
    doc = _documents(client, dossier)[number]
    assert len(doc["lines"]) == 4 and doc["facturx_id"] and doc["tva_rate"] == 16.68
    assert _vat(dossier, "DEBITS") == (1504.99, 251.0, 0.0)


def test_the_printed_invoice_shows_each_line_and_rate(client, dossier):
    cid = dossier[0]
    number = _doc(client, dossier, MIXED, "FACTURE").json()["doc_number"]
    fx = _documents(client, dossier)[number]["facturx_id"]
    pdf = PdfReader(io.BytesIO(client.get(f"/api/companies/{cid}/facturx/{fx}/pdf").content))
    text = " ".join(" ".join(p.extract_text() for p in pdf.pages).split()).replace("\xa0", " ")
    for shown in ("Pose de cloisons", "Plaques de plâtre", "Remise commerciale", "-100,00 €", "TVA 20 % sur 1 004,99 €", "TVA 10 % sur 500,00 €", "1 755,99 €"):
        assert shown in text, shown


@pytest.mark.parametrize("lines, reason", [
    ([{"description": " ", "unit_price": 10}], "ligne 1"),
    ([{"description": "A", "unit_price": 10}, {"description": "B", "unit_price": 0}], "ligne 2"),
    ([{"description": "A", "unit_price": 10}, {"description": "B", "unit_price": -20}], "positif"),
    ([{"description": "A", "unit_price": 100}, {"description": "B", "unit_price": -5, "tva_rate": 5.5}], "5,5 %"),
    ([{"description": "A", "unit_price": 100, "tva_rate": 0}], "motif"),
    ([{"description": "A", "unit_price": 100, "account_num": "419100"}], "acompte"),
])
def test_a_refused_invoice_says_why_and_leaves_nothing(client, dossier, lines, reason):
    res = _doc(client, dossier, lines, "FACTURE")
    assert res.status_code == 400 and reason in res.json()["detail"], res.text
    with SessionLocal() as db:
        assert [db.query(m).filter_by(company_id=dossier[0]).count() for m in (CommercialDoc, FacturXInvoice, JournalEntry)] == [0, 0, 0]


def test_an_invoice_is_never_dated_before_the_last_one(client, dossier):
    assert _doc(client, dossier, MIXED, "FACTURE", issue_date=f"{THIS_YEAR}-01-10").status_code == 200
    earlier = _doc(client, dossier, MIXED, "FACTURE", issue_date=f"{THIS_YEAR}-01-09")
    assert earlier.status_code == 400 and "antérieure" in earlier.json()["detail"]
    chosen = _doc(client, dossier, MIXED, "FACTURE", issue_date=f"{THIS_YEAR}-01-09", doc_number=f"FAC-{THIS_YEAR}-0002")
    assert chosen.status_code == 400 and "antérieure" in chosen.json()["detail"]
    assert _doc(client, dossier, MIXED, "FACTURE", issue_date=f"{THIS_YEAR}-01-10").json()["doc_number"].endswith("0002")


def test_a_quote_keeps_its_lines_on_the_invoice_and_the_credit_note(client, dossier):
    cid, fy, _p = dossier
    quote = _doc(client, dossier, MIXED).json()
    invoice = _post(client, dossier, quote["id"], "convert").json()
    credit = _post(client, dossier, invoice["invoice_id"], "credit-note").json()
    docs = _documents(client, dossier)
    assert [l["description"] for l in docs[invoice["doc_number"]]["lines"]] == [l["description"] for l in MIXED]
    assert docs[invoice["doc_number"]]["credited"] and docs[invoice["doc_number"]]["quote_number"] == quote["doc_number"]
    note = docs[credit["doc_number"]]
    assert note["amount_ttc"] == -1755.99 and sum(round(l["amount_ht"] * 100) for l in note["lines"]) == -150499
    assert not any(balances(client, cid, fy["id"]).values())


# --- Acomptes ---
def test_deposits_then_final_invoice(client, dossier):
    cid, fy, _p = dossier
    quote = _doc(client, dossier, MIXED).json()["id"]
    first = _post(client, dossier, quote, "deposit", percent=30)
    assert first.status_code == 200, first.text
    second = _post(client, dossier, quote, "deposit", amount_ht=200).json()
    assert (first.json()["amount_ht"], second["amount_ht"]) == (451.5, 200.0)
    invoice, _sheet = _check_file(_xml(first.json()["doc_number"], cid))
    assert invoice.type_code == "386" and len(invoice.taxes) == 2
    soldes = balances(client, cid, fy["id"])
    assert soldes["419100"] == -651.5 and "706000" not in soldes

    final = _post(client, dossier, quote, "convert")
    assert final.status_code == 200, final.text
    xml = _xml(final.json()["doc_number"], cid)
    invoice, sheet = _check_file(xml)
    assert invoice.type_code == "380" and float(invoice.amount_ht) == round(1504.99 - 651.5, 2)
    assert xml.count("<ram:InvoiceReferencedDocument>") == 2 and "<ram:ID>M4</ram:ID>" in xml
    assert any(first.json()["doc_number"] in line[0] and line[4].startswith("-") for line in sheet.lines)
    soldes = balances(client, cid, fy["id"])
    assert (soldes["419100"], soldes["706000"], soldes["704000"], soldes["707000"]) == (0, -899.99, -500.0, -105.0)
    assert abs(soldes["445710"] + 251.0) <= 0.02 and abs(soldes["411000"] - 1755.99) <= 0.02  # arrondi de TVA de chaque facture
    assert _post(client, dossier, quote, "deposit", percent=10).status_code == 400  # devis soldé


def test_a_deposit_never_exceeds_the_quote(client, dossier):
    quote = _doc(client, dossier, MIXED).json()["id"]
    assert _post(client, dossier, quote, "deposit", percent=60).status_code == 200
    refused = _post(client, dossier, quote, "deposit", percent=50)
    assert refused.status_code == 400 and "il ne reste que" in refused.json()["detail"]
    for body in ({}, {"percent": 10, "amount_ht": 10}):
        assert _post(client, dossier, quote, "deposit", **body).status_code == 400
    assert _post(client, dossier, quote, "deposit", percent=30).status_code == 200


def test_a_full_deposit_leaves_a_paid_final_invoice(client, dossier):
    cid, fy, _p = dossier
    quote = _doc(client, dossier, MIXED).json()["id"]
    assert _post(client, dossier, quote, "deposit", percent=100).status_code == 200
    final = _post(client, dossier, quote, "convert").json()
    assert final["amount_ttc"] == 0 and _documents(client, dossier)[final["doc_number"]]["status"] == "PAYE"
    assert balances(client, cid, fy["id"])["411000"] == 1755.99


def test_a_credited_deposit_is_not_deducted(client, dossier):
    quote = _doc(client, dossier, MIXED).json()["id"]
    lost = _post(client, dossier, quote, "deposit", percent=30).json()
    assert _post(client, dossier, lost["invoice_id"], "credit-note").status_code == 200
    kept = _post(client, dossier, quote, "deposit", percent=20).json()
    final = _post(client, dossier, quote, "convert").json()
    assert final["amount_ttc"] == pytest.approx(1755.99 - kept["amount_ttc"], abs=0.02)
    # L'acompte déduit ne s'annule qu'après la facture qui le reprend
    refused = _post(client, dossier, kept["invoice_id"], "credit-note")
    assert refused.status_code == 400 and final["doc_number"] in refused.json()["detail"]
    assert _post(client, dossier, final["invoice_id"], "credit-note").status_code == 200
    assert _post(client, dossier, kept["invoice_id"], "credit-note").status_code == 200
    assert not any(balances(client, dossier[0], dossier[1]["id"]).values())


def _vat(dossier, basis):
    from app.services.tva import compute_vat

    with SessionLocal() as db:
        vat = compute_vat(db, dossier[0], dossier[1]["id"], "ANNUEL", basis)
        return vat["ca_ht"], vat["tva_collectee"], vat["ecart_collectee"]


def test_vat_follows_deposits_on_both_bases(client, dossier):
    cid, fy, _p = dossier
    quote = _doc(client, dossier, [{"description": "Mission", "unit_price": 1000}]).json()["id"]
    deposit = _post(client, dossier, quote, "deposit", percent=30).json()
    assert _vat(dossier, "DEBITS") == (300.0, 60.0, 0.0)
    assert _vat(dossier, "ENCAISSEMENTS") == (0.0, 0.0, 0.0)
    # Le client règle l'acompte : sa TVA devient due
    with SessionLocal() as db:
        entry = db.get(JournalEntry, db.get(CommercialDoc, deposit["invoice_id"]).linked_entry_id)
        line = next(l for l in entry.lines if l.account_num == "411000")
        line_id, aux, day = line.id, line.comp_aux_num, entry.ecriture_date.isoformat()
    paid = post_entry(client, cid, fy["id"], day, [("512000", 360.0), ("411000", -360.0, aux)])
    other = next(l["id"] for l in paid["lines"] if l["account_num"] == "411000")
    assert client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": [line_id, other]}).status_code == 200
    assert _vat(dossier, "ENCAISSEMENTS") == (300.0, 60.0, 0.0)
    _post(client, dossier, quote, "convert")
    assert _vat(dossier, "DEBITS") == (1000.0, 200.0, 0.0)
    assert _vat(dossier, "ENCAISSEMENTS") == (300.0, 60.0, 0.0)


def test_a_refunded_deposit_leaves_the_vat_return_on_receipts(client, dossier):
    cid, fy, _p = dossier

    def customer_line(doc_id):
        with SessionLocal() as db:
            entry = db.get(JournalEntry, db.get(CommercialDoc, doc_id).linked_entry_id)
            line = next(l for l in entry.lines if l.account_num == "411000")
            return line.id, line.comp_aux_num, entry.ecriture_date.isoformat()

    def settle(doc_id, amount):
        line_id, aux, day = customer_line(doc_id)
        cash = post_entry(client, cid, fy["id"], day, [("512000", amount), ("411000", -amount, aux)])
        other = next(l["id"] for l in cash["lines"] if l["account_num"] == "411000")
        assert client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": [line_id, other]}).status_code == 200

    quote = _doc(client, dossier, [{"description": "Mission", "unit_price": 1000}]).json()["id"]
    deposit = _post(client, dossier, quote, "deposit", percent=30).json()["invoice_id"]
    settle(deposit, 360.0)
    assert _post(client, dossier, deposit, "credit-note").status_code == 200
    credit = next(d["id"] for d in _documents(client, dossier).values() if d["doc_type"] == "AVOIR")
    assert _vat(dossier, "ENCAISSEMENTS") == (300.0, 60.0, 0.0)  # pas encore remboursé
    settle(credit, -360.0)
    assert _vat(dossier, "ENCAISSEMENTS") == (0.0, 0.0, 0.0)


def test_a_deposit_is_spread_to_the_cent():
    lines = read_lines(InvoiceLineIn(description=str(r), unit_price=p, tva_rate=r) for p, r in ((0.03, 20), (0.03, 10), (0.03, 5.5), (100, 2.1)))
    whole = totals(vat_breakdown(lines))[0]
    already = []
    for cents in (1, 2, 5000, 5006):
        already += deposit_lines(lines, already, cents / 100, "Acompte")
    assert totals(vat_breakdown(already))[0] == whole
    with pytest.raises(InvalidInvoice):
        deposit_lines(lines, already, 0.01, "Acompte")


# --- Abonnements ---
def _subscribe(client, dossier, **over):
    cid, _fy, party = dossier
    body = {
        "third_party_id": party, "label": "Maintenance", "months": 1, "start_date": add_months(date.today(), -2).isoformat(),
        "lines": [{"description": "Maintenance mensuelle", "unit_price": 100}, {"description": "Livre", "unit_price": 10, "tva_rate": 5.5, "account_num": "707000"}], **over,
    }
    return client.post(f"/api/companies/{cid}/subscriptions", json=body)


def _subs(client, dossier):
    return client.get(f"/api/companies/{dossier[0]}/subscriptions").json()


def _issue(client, dossier, **body):
    return client.post(f"/api/companies/{dossier[0]}/subscriptions/issue", json=body).json()


def test_months_are_counted_from_the_start():
    assert [add_months(date(2027, 1, 31), n).isoformat() for n in (1, 2, 12, 13)] == ["2027-02-28", "2027-03-31", "2028-01-31", "2028-02-29"]


def test_each_period_is_billed_once(client, dossier):
    cid, fy, _p = dossier
    assert _subscribe(client, dossier).status_code == 200
    sub = _subs(client, dossier)[0]
    assert len(sub["due"]) == 3 and sub["amount_ttc"] == 130.55 and not sub["invoices"]
    done = _issue(client, dossier)
    assert not done["errors"] and [i["doc_number"][-4:] for i in done["invoices"]] == ["0001", "0002", "0003"]
    assert _issue(client, dossier) == {"invoices": [], "errors": []}
    invoice, sheet = _check_file(_xml(done["invoices"][0]["doc_number"], cid))
    assert sheet.period == tuple(date.fromisoformat(sub["due"][0][k]) for k in ("start", "end")) and invoice.issue_date == date.today()
    assert balances(client, cid, fy["id"])["411000"] == round(3 * 130.55, 2)
    after = _subs(client, dossier)[0]
    assert after["due"] == [] and len(after["invoices"]) == 3 and after["next_date"] == add_months(date.fromisoformat(sub["start_date"]), 3).isoformat()


def test_an_incomplete_customer_does_not_block_the_others(client, dossier):
    cid, fy, _p = dossier
    lost = _party(client, cid, code_aux="C2", name="Sans adresse", address="", postal_code="", city="")
    assert _subscribe(client, dossier, third_party_id=lost, label="A").status_code == 200
    assert _subscribe(client, dossier, label="B").status_code == 200
    done = _issue(client, dossier)
    assert len(done["invoices"]) == 3 and [e["label"] for e in done["errors"]] == ["A"] and "adresse" in done["errors"][0]["detail"]
    assert [i["doc_number"][-4:] for i in done["invoices"]] == ["0001", "0002", "0003"]  # aucun trou


def test_an_ended_subscription_stops(client, dossier):
    start = add_months(date.today(), -5)
    assert _subscribe(client, dossier, start_date=start.isoformat(), end_date=add_months(start, 1).isoformat()).status_code == 200
    assert len(_issue(client, dossier)["invoices"]) == 2
    assert _subs(client, dossier)[0]["status"] == "TERMINE"


def test_a_suspension_skips_its_periods_only(client, dossier):
    cid = dossier[0]
    start = add_months(date.today(), -3)
    sub = _subscribe(client, dossier, start_date=start.isoformat()).json()["id"]
    with SessionLocal() as db:
        set_suspended(db, cid, sub, True, add_months(start, 1) + timedelta(days=1))
        assert list_subscriptions(db, cid)[0]["due"] == []
        set_suspended(db, cid, sub, False, add_months(start, 3) - timedelta(days=1))
        # Les deux premières, d'avant la suspension, puis la dernière ; une seule est tombée pendant
        assert [d["start"] for d in list_subscriptions(db, cid)[0]["due"]] == [add_months(start, n).isoformat() for n in (0, 1, 3)]
        # Suspendre puis reprendre le jour même ne fait rien perdre
        set_suspended(db, cid, sub, True, add_months(start, 3))
        set_suspended(db, cid, sub, False, add_months(start, 3))
        assert len(list_subscriptions(db, cid)[0]["due"]) == 3
    assert len(_issue(client, dossier)["invoices"]) == 3


def test_changes_apply_to_the_next_periods(client, dossier):
    cid, _fy, party = dossier
    sub = _subscribe(client, dossier).json()["id"]
    first = _issue(client, dossier)["invoices"][0]
    url = f"/api/companies/{cid}/subscriptions/{sub}"
    body = {"third_party_id": party, "label": "Maintenance", "months": 1, "start_date": _subs(client, dossier)[0]["start_date"], "lines": [{"description": "M", "unit_price": 500}]}
    assert client.put(url, json=body).status_code == 200
    assert _subs(client, dossier)[0]["amount_ht"] == 500 and _documents(client, dossier)[first["doc_number"]]["amount_ht"] == 110
    assert client.put(url, json={**body, "months": 3}).status_code == 400
    assert client.delete(url).status_code == 400
    assert client.delete(f"/api/companies/{cid}/v3/crm/third-parties/{party}").status_code == 400
    fresh = _subscribe(client, dossier).json()["id"]
    assert client.delete(f"/api/companies/{cid}/subscriptions/{fresh}").status_code == 200


def test_two_clicks_together_bill_each_period_once(client, dossier):
    from concurrent.futures import ThreadPoolExecutor

    _subscribe(client, dossier)
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda _n: _issue(client, dossier), range(2)))
    assert sum(len(a["invoices"]) for a in answers) == 3 and not any(a["errors"] for a in answers)


def test_everything_survives_backup_and_restore(client, dossier, tmp_path):
    from app.services.dossier_backup import build_dossiers_backup_zip, restore_dossiers_backup_zip

    _subscribe(client, dossier)
    quote = _doc(client, dossier, MIXED).json()["id"]
    _post(client, dossier, quote, "deposit", percent=30)
    _issue(client, dossier)

    def picture():
        docs = [(n, d["kind"], d["quote_number"], d["remaining_ht"], d["lines"]) for n, d in sorted(_documents(client, dossier).items())]
        return docs, [(s["label"], s["due"], [i["doc_number"] for i in s["invoices"]]) for s in _subs(client, dossier)]

    before = picture()
    with SessionLocal() as db:
        build_dossiers_backup_zip(db, [dossier[0]], tmp_path / "dossier.zip")
        restore_dossiers_backup_zip(db, (tmp_path / "dossier.zip").read_bytes())
    assert picture() == before
