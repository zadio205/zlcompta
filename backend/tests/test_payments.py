"""Virements fournisseurs : ce qui est à payer, le fichier remis à la banque, et jamais deux fois la même facture."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from app.database import SessionLocal
from app.main import app
from app.models import BankTransaction
from app.services.paf import verify_audit_chain
from app.services.sepa import iban_error, is_bank_day, next_bank_day, sepa_text
from helpers import new_company, post_entry

OWN, SUPPLIER, OTHER = "FR1420041010050500013M02606", "FR7630006000011234567890189", "DE89370400440532013000"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def dossier(client):
    company = new_company(client, name="Boulangerie & Pâtisserie Müller")
    cid = company["id"]
    assert client.put(f"/api/companies/{cid}", json={"iban": OWN}).status_code == 200
    return cid, company["fiscal_years"][0]["id"]


def _invoice(client, cid, fy, amount=120.0, ref="FA-1", supplier="F-DUPONT", day="2025-03-10", account="401000"):
    return post_entry(client, cid, fy, day, [("606400", amount), (account, -amount, supplier)], piece_ref=ref)


def _view(client, cid) -> dict:
    res = client.get(f"/api/companies/{cid}/payments")
    assert res.status_code == 200, res.text
    return res.json()


def _iban(client, cid, code="F-DUPONT", iban=SUPPLIER, **fields):
    return client.put(f"/api/companies/{cid}/payments/suppliers", json={"code": code, "name": "Dupont & Fils", "iban": iban, **fields})


def _pay(client, cid, payables, confirmed=True, amount=None, **fields):
    items = [{k: p[k] for k in ("entry_id", "account_num", "supplier_code", "iban")} | {"amount": amount or p["remaining"]} for p in payables]
    body = {"debtor_iban": OWN, "execution_date": str(next_bank_day(date.today() + timedelta(days=1))), "confirmed": confirmed, "items": items}
    return client.post(f"/api/companies/{cid}/payments/batches", json={**body, **fields})


def _file(client, cid, batch_id):
    return client.get(f"/api/companies/{cid}/payments/batches/{batch_id}/file")


def _values(xml: bytes, path: str) -> list:
    root = etree.fromstring(xml)
    return [n.text for n in root.iterfind(".//" + "/".join(f"{{{root.nsmap[None]}}}{tag}" for tag in path.split("/")))]


def test_iban_control():
    assert not iban_error(SUPPLIER) and not iban_error(OTHER) and not iban_error(OWN)
    assert "clé" in iban_error(SUPPLIER[:-1] + "8")
    assert "au lieu de 27" in iban_error(SUPPLIER[:-1])
    assert "SEPA" in iban_error("US12345678901234567890")


def test_bank_days_and_text():
    assert not is_bank_day(date(2026, 4, 3)) and not is_bank_day(date(2026, 4, 6))  # Vendredi saint, lundi de Pâques
    assert next_bank_day(date(2026, 12, 25)) == date(2026, 12, 28)
    assert is_bank_day(date(2026, 7, 14))  # férié en France, ouvré pour les paiements en euros
    assert sepa_text("Cœur & Âme_n°5 « été »\n", 70) == "Coeur + Ame-no5 ete"


@pytest.mark.parametrize("file_format", ["pain.001.001.09", "pain.001.001.03"])
def test_the_file_says_who_is_paid_how_much_and_when(client, dossier, file_format):
    cid, fy = dossier
    _invoice(client, cid, fy, 120.10, "FA-1")
    _invoice(client, cid, fy, 0.20, "FA-2")
    assert _iban(client, cid, iban="fr76 3000 6000 0112 3456 7890 189").status_code == 200
    res = _pay(client, cid, _view(client, cid)["payables"], file_format=file_format)
    assert res.status_code == 200, res.text
    assert (res.json()["count"], res.json()["total"]) == (2, 120.30)
    answer = _file(client, cid, res.json()["id"])
    assert "attachment" in answer.headers["content-disposition"]
    xml = answer.content
    assert etree.fromstring(xml).nsmap[None].endswith(file_format)
    assert _values(xml, "GrpHdr/CtrlSum") == _values(xml, "PmtInf/CtrlSum") == ["120.30"]
    assert _values(xml, "GrpHdr/NbOfTxs") == ["2"]
    assert sorted(_values(xml, "InstdAmt")) == ["0.20", "120.10"]
    assert _values(xml, "Cdtr/Nm") == ["Dupont + Fils"] * 2
    assert _values(xml, "CdtrAcct/Id/IBAN") == [SUPPLIER] * 2
    assert _values(xml, "Dbtr/Nm") == ["Boulangerie + Patisserie Muller"]
    assert _values(xml, "DbtrAcct/Id/IBAN") == [OWN]
    assert _values(xml, "DbtrAgt/FinInstnId/Othr/Id") == ["NOTPROVIDED"]
    assert sorted(_values(xml, "RmtInf/Ustrd")) == ["FA-1", "FA-2"]
    assert len(set(_values(xml, "EndToEndId"))) == 2
    day = str(next_bank_day(date.today() + timedelta(days=1)))
    assert _values(xml, "ReqdExctnDt/Dt" if file_format.endswith("09") else "ReqdExctnDt") == [day]
    # Une adresse sans ville ni pays dans leurs balises est refusée depuis novembre 2026
    assert _values(xml, "Dbtr/PstlAdr/TwnNm") == (["Paris"] if file_format.endswith("09") else [])
    assert not _values(xml, "AdrLine")


def test_an_invoice_is_never_paid_twice(client, dossier):
    cid, fy = dossier
    entry = _invoice(client, cid, fy)
    _iban(client, cid)
    before = _view(client, cid)["payables"]
    batch = _pay(client, cid, before).json()["id"]
    assert _pay(client, cid, before).status_code == 409
    assert "Déjà" in _view(client, cid)["payables"][0]["blocked"]
    # Modifier l'écriture recrée ses lignes : le virement reste connu
    lines = [{k: l[k] for k in ("account_num", "line_label", "debit", "credit", "comp_aux_num", "comp_aux_lib")} for l in entry["lines"]]
    lines[1]["line_label"] = "Nouveau libellé"
    body = {"fiscal_year_id": fy, "journal_code": "OD", "ecriture_date": "2025-03-10", "piece_ref": "FA-1", "label": "Corrigée", "lines": lines}
    assert client.put(f"/api/companies/{cid}/entries/{entry['id']}", json=body).status_code == 200
    assert "Déjà" in _view(client, cid)["payables"][0]["blocked"]
    # Supprimée puis ressaisie : elle est proposée, mais signalée
    assert client.delete(f"/api/companies/{cid}/entries/{entry['id']}").status_code == 200
    assert _view(client, cid)["batches"][0]["orders"][0]["state"] == "SANS_ECRITURE"
    _invoice(client, cid, fy)
    again = _view(client, cid)["payables"][0]
    assert not again["blocked"] and "Déjà 120,00 € en virement" in again["warnings"][0]
    assert _pay(client, cid, [again], confirmed=False).status_code == 409
    assert _file(client, cid, batch).status_code == 200


@pytest.mark.parametrize("change", [{"comp_aux_num": "F-AUTRE"}, {"account_num": "404000"}])
def test_a_transfer_stays_known_when_the_supplier_is_corrected(client, dossier, change):
    cid, fy = dossier
    _invoice(client, cid, fy, 5.0, "AUTRE", supplier="F-AUTRE", account="404000")  # crée le compte 404
    entry = _invoice(client, cid, fy)
    _iban(client, cid)
    _iban(client, cid, "F-AUTRE", OTHER)
    batch = _pay(client, cid, [p for p in _view(client, cid)["payables"] if p["piece_ref"] == "FA-1"]).json()["id"]
    lines = [{k: l[k] for k in ("account_num", "line_label", "debit", "credit", "comp_aux_num", "comp_aux_lib")} for l in entry["lines"]]
    lines[1].update(change)
    body = {"fiscal_year_id": fy, "journal_code": "OD", "ecriture_date": "2025-03-10", "piece_ref": "FA-1", "label": "Corrigée", "lines": lines}
    assert client.put(f"/api/companies/{cid}/entries/{entry['id']}", json=body).status_code == 200
    view = _view(client, cid)
    payable = next(p for p in view["payables"] if p["piece_ref"] == "FA-1")
    assert any("Déjà 120,00 €" in w for w in payable["warnings"])
    assert view["batches"][0]["orders"][0]["state"] == "SANS_ECRITURE"
    assert _pay(client, cid, [payable], confirmed=False).status_code == 409
    view = client.post(f"/api/companies/{cid}/payments/batches/{batch}/cancel").json()
    assert not next(p for p in view["payables"] if p["piece_ref"] == "FA-1")["warnings"]


def test_cancelling_makes_the_invoice_payable_again(client, dossier):
    cid, fy = dossier
    _invoice(client, cid, fy, 120.0, "FA-1")
    _invoice(client, cid, fy, 80.0, "FA-2")
    _iban(client, cid)
    batch = _pay(client, cid, _view(client, cid)["payables"]).json()["id"]
    order = _view(client, cid)["batches"][0]["orders"][0]["id"]
    view = client.post(f"/api/companies/{cid}/payments/batches/{batch}/cancel?order_id={order}").json()
    assert [not p["blocked"] for p in view["payables"]].count(True) == 1
    assert _file(client, cid, batch).status_code == 409  # déposé maintenant, il paierait aussi le virement annulé
    view = client.post(f"/api/companies/{cid}/payments/batches/{batch}/cancel").json()
    assert view["batches"][0]["cancelled"] and not any(p["blocked"] for p in view["payables"])
    assert client.post(f"/api/companies/{cid}/payments/batches/{batch}/cancel").status_code == 409
    with SessionLocal() as db:
        assert verify_audit_chain(db, cid)["is_intact"]


def test_a_part_payment_leaves_the_rest_due(client, dossier):
    cid, fy = dossier
    _invoice(client, cid, fy)
    _iban(client, cid)
    payable = _view(client, cid)["payables"]
    assert _pay(client, cid, payable, amount=120.01).status_code == 400
    assert _pay(client, cid, payable, amount=50.0).status_code == 200
    rest = _view(client, cid)["payables"][0]
    assert (rest["remaining"], rest["in_transfer"], rest["blocked"], rest["iban_check"]) == (70.0, 50.0, "", "")


def test_a_new_or_changed_iban_must_be_confirmed(client, dossier):
    cid, fy = dossier
    _invoice(client, cid, fy, 120.0, "FA-1")
    _invoice(client, cid, fy, 80.0, "FA-2")
    assert _view(client, cid)["payables"][0]["blocked"] == "IBAN manquant"
    assert _iban(client, cid, iban=SUPPLIER[:-1] + "8").status_code == 400
    assert _iban(client, cid, bic="XX").status_code == 400
    _iban(client, cid)
    first, second = _view(client, cid)["payables"]
    assert first["iban_check"] == "NOUVEAU"
    assert _pay(client, cid, [first], confirmed=False).status_code == 409
    assert _pay(client, cid, [first]).status_code == 200
    assert _pay(client, cid, [second | {"iban": OTHER}]).status_code == 409  # la fiche a changé depuis l'affichage
    _iban(client, cid, iban=OTHER)
    changed = _view(client, cid)["payables"][1]
    assert changed["iban_check"] == "CHANGE"
    assert _pay(client, cid, [changed], confirmed=False).status_code == 409


def test_what_cannot_or_should_not_be_paid(client, dossier):
    cid, fy = dossier
    _invoice(client, cid, fy, 10.0, "SANS", supplier="")
    _invoice(client, cid, fy, 100.0, "SOLDE", supplier="F-SOLDE")
    post_entry(client, cid, fy, "2025-04-01", [("401000", 100.0, "F-SOLDE"), ("512000", -100.0)])
    _invoice(client, cid, fy, 100.0, "AVOIR", supplier="F-AVOIR")
    post_entry(client, cid, fy, "2025-04-01", [("401000", 30.0, "F-AVOIR"), ("606400", -30.0)])
    _invoice(client, cid, fy, 55.0, "BANQUE", supplier="F-BANQUE", account="404000")
    for code, iban in (("F-SOLDE", SUPPLIER), ("F-AVOIR", OTHER), ("F-BANQUE", "BE68539007547034")):
        assert _iban(client, cid, code, iban).status_code == 200
    with SessionLocal() as db:
        db.add(BankTransaction(company_id=cid, booking_date=date(2025, 4, 2), value_date=date(2025, 4, 2), label="VIR", amount_cents=-5500, source_channel="CSV", external_id=f"t{cid}", dedup_hash=f"t{cid}"))
        db.commit()
    rows = {p["piece_ref"]: p for p in _view(client, cid)["payables"]}
    assert "sans fournisseur" in rows["SANS"]["blocked"]
    assert "soldé ou débiteur" in rows["SOLDE"]["blocked"]
    assert "30,00 € au débit" in rows["AVOIR"]["warnings"][0]
    assert "déjà payée" in rows["BANQUE"]["warnings"][0]
    _iban(client, cid, "F-AVOIR", OWN)
    assert "celui du dossier" in {p["piece_ref"]: p for p in _view(client, cid)["payables"]}["AVOIR"]["blocked"]


def test_the_date_must_be_a_bank_day_to_come(client, dossier):
    cid, fy = dossier
    _invoice(client, cid, fy)
    _iban(client, cid)
    payable = _view(client, cid)["payables"]
    saturday = date.today() + timedelta(days=(5 - date.today().weekday()) % 7 + 7)
    for day in (date.today() - timedelta(days=1), saturday):
        assert _pay(client, cid, payable, execution_date=str(day)).status_code == 400
    assert _pay(client, cid, payable, debtor_iban=OTHER).status_code == 400


def test_a_closed_year_hands_over_what_is_still_due_once(client, dossier):
    cid, fy = dossier
    _invoice(client, cid, fy, 120.0, "FA-1")
    _invoice(client, cid, fy, 80.0, "FA-2")
    _iban(client, cid)
    first = _view(client, cid)["payables"][0]
    assert _pay(client, cid, [first]).status_code == 200
    closed = client.post(f"/api/companies/{cid}/fiscal-years/{fy}/close", json={})
    assert closed.status_code == 200, closed.text
    [opening] = _view(client, cid)["payables"]
    assert opening["amount"] == 200.0 and opening["remittance"] == "Solde FA-1 FA-2"
    assert any("Déjà 120,00 €" in w for w in opening["warnings"])
