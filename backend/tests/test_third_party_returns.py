"""DAS2 et IFU : sommes versées dans l'année, contrôles, corrections et fichiers de la DGFiP."""
import gzip
import json

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Company, ReturnBeneficiary, ReturnLine, ThirdParty
from app.services.third_party_returns.files import Record, fit_street
from app.services.third_party_returns.identity import parse_address, siret_problem
from helpers import new_company, post_entry, random_siren

CONTACT = {"name": "Zoé Martin", "phone": "+33 1 02 03 04 05", "email": "zoe@cabinet.fr", "siren": "552100554"}


def siret_of(siren: str) -> str:
    from app.services.edi.validator import is_valid_luhn

    return next(f"{siren}0001{k}" for k in range(10) if is_valid_luhn(f"{siren}0001{k}"))


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def dossier(client):
    siren = random_siren()
    company = new_company(client, siren=siren, siret=siret_of(siren), ape_code="6920Z")
    return company["id"], company["fiscal_years"][0]["id"]


def url(cid, kind="DAS2", year=2025, tail=""):
    return f"/api/companies/{cid}/returns/{kind}/{year}{tail}"


def bill(client, dossier, aux, amount, day="2025-03-10", account="622600", **fields):
    vat = round(amount * 0.2, 2)
    return post_entry(client, *dossier, day, [(account, amount), ("445660", vat), ("401000", -amount - vat, aux)], label=f"Facture {aux}", **fields)


def pay(client, dossier, aux, amount, day="2025-04-10", account="401000"):
    return post_entry(client, *dossier, day, [(account, amount, aux), ("512000", -amount)], label=f"Virement {aux}")


def rows(client, dossier, kind="DAS2", year=2025):
    r = client.get(url(dossier[0], kind, year))
    assert r.status_code == 200, r.text
    return {row["key"]: row for row in r.json()["rows"]}


def save(client, dossier, row, kind="DAS2", year=2025, **changes):
    identity = {**row["identity"], **changes.pop("identity", {})}
    payload = {"key": row["key"], "identity": identity, "amounts": row["manual"], "options": row["options"], "excluded": False, "note": "", **changes}
    return client.put(url(dossier[0], kind, year, "/rows"), json=payload)


def second_year(client, cid):
    r = client.post(f"/api/companies/{cid}/fiscal-years", json={"label": "2026", "millesime": 2026, "start_date": "2026-01-01", "end_date": "2026-12-31"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


# --- Honoraires --------------------------------------------------------------------


def test_only_what_was_paid_counts_with_vat(client, dossier):
    bill(client, dossier, "ROUX", 5000)
    pay(client, dossier, "ROUX", 4000)
    row = rows(client, dossier)["AUX:ROUX"]
    assert (row["amounts"]["H"], row["unpaid"], row["state"]) == (4000, 2000.0, "A_COMPLETER")


def test_threshold_is_strict(client, dossier):
    for aux, amount in (("JUSTE", 2000), ("DESSUS", 2000.5)):
        bill(client, dossier, aux, amount)
        pay(client, dossier, aux, round(amount * 1.2, 2))
    found = rows(client, dossier)
    assert found["AUX:JUSTE"]["total"] == 2400 and found["AUX:JUSTE"]["state"] == "SOUS_SEUIL"
    assert found["AUX:DESSUS"]["state"] == "A_COMPLETER"


def test_payment_date_decides_the_year(client, dossier):
    cid, _ = dossier
    fy26 = second_year(client, cid)
    bill(client, dossier, "ROUX", 5000, day="2025-12-20")
    pay(client, (cid, fy26), "ROUX", 6000, day="2026-01-15")
    # À-nouveaux de l'exercice suivant : la facture n'est pas comptée deux fois
    post_entry(client, cid, fy26, "2026-01-01", [("401000", -6000, "ROUX"), ("512000", 6000)], journal_code="AN")
    assert "H" not in rows(client, dossier)["AUX:ROUX"]["computed"]
    assert rows(client, dossier, year=2026)["AUX:ROUX"]["amounts"]["H"] == 6000


def test_mixed_supplier_and_exact_amount(client, dossier):
    bill(client, dossier, "MIXTE", 1000, account="606400")
    bill(client, dossier, "MIXTE", 3000, day="2025-03-11")
    pay(client, dossier, "MIXTE", 3600)
    assert rows(client, dossier)["AUX:MIXTE"]["amounts"]["H"] == 3600


def test_only_the_fee_part_of_an_invoice(client, dossier):
    post_entry(client, *dossier, "2025-03-10", [("622600", 3000), ("606400", 1000), ("445660", 800), ("401000", -4800, "MIXTE")])
    pay(client, dossier, "MIXTE", 4800)
    assert rows(client, dossier)["AUX:MIXTE"]["amounts"]["H"] == 3600


def test_reverse_charge_has_no_vat(client, dossier):
    post_entry(client, *dossier, "2025-03-10", [("622600", 3000), ("445660", 600), ("445200", -600), ("401000", -3000, "BERLIN")])
    pay(client, dossier, "BERLIN", 3000)
    assert rows(client, dossier)["AUX:BERLIN"]["amounts"]["H"] == 3000


def test_credit_note_refund_and_returned_payment(client, dossier):
    bill(client, dossier, "AVOIR", 5000)
    post_entry(client, *dossier, "2025-03-20", [("622600", -1000), ("445660", -200), ("401000", 1200, "AVOIR")])
    pay(client, dossier, "AVOIR", 4800)
    bill(client, dossier, "REMB", 5000)
    pay(client, dossier, "REMB", 6000)
    post_entry(client, *dossier, "2025-05-20", [("622600", -1000), ("445660", -200), ("401000", 1200, "REMB")])
    pay(client, dossier, "REMB", -1200, day="2025-06-01")
    bill(client, dossier, "REJET", 5000)
    pay(client, dossier, "REJET", 6000)
    pay(client, dossier, "REJET", -6000, day="2025-04-12")
    found = rows(client, dossier)
    assert found["AUX:AVOIR"]["amounts"]["H"] == 4800
    assert found["AUX:REMB"]["amounts"]["H"] == 4800
    assert (found["AUX:REJET"]["amounts"]["H"], found["AUX:REJET"]["unpaid"]) == (0, 6000.0)


def test_cash_purchase_advance_and_bill_of_exchange(client, dossier):
    post_entry(client, *dossier, "2025-03-10", [("622600", 3000), ("445660", 600), ("512000", -3600)], label="Honoraires Me Roux 03/2025")
    post_entry(client, *dossier, "2025-03-10", [("622600", 3000), ("445660", 600), ("401000", -3600, "UNE"), ("401000", 3600, "UNE"), ("512000", -3600)])
    post_entry(client, *dossier, "2025-03-10", [("622600", 3000), ("445660", 600), ("401000", -2400, "PART"), ("512000", -1200)])
    pay(client, dossier, "ACOMPTE", 3600, day="2025-02-01", account="409100")
    bill(client, dossier, "ACOMPTE", 3000)
    post_entry(client, *dossier, "2025-03-11", [("401000", 3600, "ACOMPTE"), ("409100", -3600, "ACOMPTE")])
    bill(client, dossier, "EFFET", 3000)
    post_entry(client, *dossier, "2025-04-01", [("401000", 3600, "EFFET"), ("403000", -3600, "EFFET")])
    found = rows(client, dossier)
    assert found["LIB:HONORAIRES ME ROUX"]["amounts"]["H"] == 3600
    assert found["AUX:UNE"]["amounts"]["H"] == 3600
    assert (found["AUX:PART"]["amounts"]["H"], found["AUX:PART"]["unpaid"]) == (1200, 2400.0)
    assert found["AUX:ACOMPTE"]["amounts"]["H"] == 3600
    assert found["AUX:EFFET"]["amounts"]["H"] == 0
    pay(client, dossier, "EFFET", 3600, day="2025-06-01", account="403000")
    assert rows(client, dossier)["AUX:EFFET"]["amounts"]["H"] == 3600


def test_accrual_is_not_a_payment(client, dossier):
    post_entry(client, *dossier, "2025-12-31", [("622600", 5000), ("408100", -5000)], label="FNP honoraires")
    post_entry(client, *dossier, "2025-01-01", [("622600", -4000), ("408100", 4000)], label="Extourne FNP honoraires")
    assert rows(client, dossier) == {}


def test_supplier_without_auxiliary_account(client, dossier):
    post_entry(client, *dossier, "2025-03-10", [("622600", 3000), ("401000", -3000)], label="Me Roux 12")
    post_entry(client, *dossier, "2025-04-10", [("622600", 4000), ("401000", -4000)], label="Me Blanc 7")
    post_entry(client, *dossier, "2025-05-10", [("401000", 3000), ("512000", -3000)], label="Virement")
    found = rows(client, dossier)
    assert found["LIB:ME ROUX"]["amounts"]["H"] == 3000 and not any("introuvable" in w for w in found["LIB:ME ROUX"]["warnings"])
    assert found["LIB:ME BLANC"]["amounts"]["H"] == 4000 and any("introuvable" in w for w in found["LIB:ME BLANC"]["warnings"])


def test_natures_and_excluded_accounts(client, dossier):
    for aux, account in (("COM", "622200"), ("TRANSIT", "622400"), ("DROITS", "651600")):
        bill(client, dossier, aux, 3000, account=account)
        pay(client, dossier, aux, 3600)
    found = rows(client, dossier)
    assert found["AUX:COM"]["amounts"]["C"] == 3600 and found["AUX:DROITS"]["amounts"]["DA"] == 3600
    assert "AUX:TRANSIT" not in found


# --- Bénéficiaires et corrections ----------------------------------------------------


def test_identity_comes_from_the_supplier_card(client, dossier):
    siret = siret_of("552100554")
    with SessionLocal() as db:
        db.add(ThirdParty(company_id=dossier[0], party_type="FOURNISSEUR", code_aux="roux", name="Cabinet Roux", siret=siret, address="12 bis rue du Port, 69002 Lyon"))
        db.commit()
    bill(client, dossier, "ROUX", 5000)
    pay(client, dossier, "ROUX", 6000)
    row = rows(client, dossier)["AUX:ROUX"]
    who = row["identity"]
    assert (who["company_name"], who["siret"], who["street_number"], who["street_index"], who["street"]) == ("Cabinet Roux", siret, "12", "B", "rue du Port")
    assert (who["postal_code"], who["city"], row["state"]) == ("69002", "Lyon", "PRET")


def test_corrections_exclusion_and_reset(client, dossier):
    bill(client, dossier, "ROUX", 5000)
    pay(client, dossier, "ROUX", 6000)
    row = rows(client, dossier)["AUX:ROUX"]
    r = save(client, dossier, row, amounts={"H": 5500.4, "I": 100}, identity={"company_name": "Roux", "postal_code": "75002", "city": "Paris"})
    saved = r.json()["rows"][0]
    assert (saved["amounts"]["H"], saved["amounts"]["I"], saved["computed"]["H"]) == (5500, 100, 6000)
    assert any("remboursement" in e for e in saved["errors"])
    assert save(client, dossier, saved, options=["IR"]).json()["rows"][0]["state"] == "PRET"
    assert save(client, dossier, saved, excluded=True).json()["rows"][0]["state"] == "ECARTE"
    assert save(client, dossier, saved, amounts={"H": -1}).status_code == 400
    assert save(client, dossier, saved, amounts={"ZZ": 1}).status_code == 400
    back = client.delete(url(dossier[0], tail="/rows"), params={"key": "AUX:ROUX"}).json()["rows"][0]
    assert (back["amounts"]["H"], back["id"]) == (6000, None)


def test_merge_adds_up_and_survives_next_year(client, dossier):
    for aux in ("ROUX", "ROUX2"):
        bill(client, dossier, aux, 1500)
        pay(client, dossier, aux, 1800)
    r = client.post(url(dossier[0], tail="/merge"), json={"key": "AUX:ROUX2", "into": "AUX:ROUX"})
    assert [(x["key"], x["total"], x["state"]) for x in r.json()["rows"]] == [("AUX:ROUX", 3600.0, "A_COMPLETER")]
    assert client.post(url(dossier[0], tail="/merge"), json={"key": "AUX:ROUX2", "into": "AUX:ROUX"}).status_code == 400
    assert client.post(url(dossier[0], tail="/merge"), json={"key": "AUX:ROUX", "into": "AUX:ROUX"}).status_code == 400


def test_beneficiary_added_by_hand(client, dossier):
    row = {"key": "", "identity": {"company_name": "Ajout"}, "manual": {"H": 3000}, "options": []}
    assert save(client, dossier, row).json()["rows"][0]["total"] == 3000
    assert save(client, dossier, row).status_code == 409
    second_year(client, dossier[0])
    later = next(iter(rows(client, dossier, year=2026).values()))  # l'identité se reprend l'année suivante
    assert (later["name"], later["total"], later["state"]) == ("Ajout", 0, "SOUS_SEUIL")
    assert save(client, dossier, later, year=2026, amounts={"H": 2500}).json()["rows"][0]["total"] == 2500


def test_amounts_out_of_range_are_refused(client, dossier):
    body = '{"key": "", "identity": {"company_name": "Trop"}, "amounts": {"H": %s}}'
    for amount, status in (("1e309", 422), ("NaN", 422), ("10000000000", 400)):
        r = client.put(url(dossier[0], tail="/rows"), content=body % amount, headers={"Content-Type": "application/json"})
        assert r.status_code == status, r.text
    assert rows(client, dossier) == {}


def test_author_vat_is_asked_for(client, dossier):
    row = {"key": "", "identity": {"company_name": "Auteur"}, "manual": {"DA": 3000}, "options": []}
    asked = save(client, dossier, row).json()["rows"][0]
    assert any("TVA nette" in w for w in asked["warnings"])
    answered = save(client, dossier, asked, amounts={"DA": 3000, "TVA": 0}).json()["rows"][0]
    assert not any("TVA nette" in w for w in answered["warnings"])


def test_siret_and_address_rules():
    assert siret_problem("") == ""
    assert siret_problem("55210055400013") == "" or "clé" in siret_problem("55210055400013")
    assert "14 chiffres" in siret_problem("123")
    assert "clé" in siret_problem("12345678900011")
    assert siret_problem("35600000000048") == ""  # siège de La Poste
    assert parse_address("Zone artisanale") == {"street": "Zone artisanale"}
    assert parse_address("4 avenue Foch") == {"street_number": "4", "street_index": "", "street": "avenue Foch"}
    assert fit_street("rue du Général de la Résistance Intérieure") == "LA RESISTANCE INTERIEURE"
    with pytest.raises(ValueError):
        Record(10).text(1, 5, "A").text(5, 2, "B")


# --- Fichiers -----------------------------------------------------------------------


def _file(client, dossier, kind="DAS2", year=2025, **fields):
    return client.post(url(dossier[0], kind, year, "/file"), json={"contact": CONTACT, "format": "txt", **fields})


def test_das2_file(client, dossier):
    bill(client, dossier, "ROUX", 5000)
    pay(client, dossier, "ROUX", 6000)
    bill(client, dossier, "PETIT", 100)
    pay(client, dossier, "PETIT", 120)
    assert _file(client, dossier).status_code == 400  # adresse à compléter
    siret = siret_of("552100554")
    row = rows(client, dossier)["AUX:ROUX"]
    r = save(client, dossier, row, amounts={"I": 250.5}, options=["IR"], identity={
        "is_person": True, "last_name": "Roux-Noël", "first_names": "Élodie", "siret": siret, "profession": "Avocate", "street_number": "12",
        "street_index": "b", "street": "rue du Port", "postal_code": "69002", "city": "Lyon", "birth_date": "1980-02-01",
    })
    assert r.status_code == 200, r.text
    r = _file(client, dossier)
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].startswith('attachment; filename="DSAL_2025_')
    text = r.content.decode("ascii")
    lines = text.split("\n")
    assert lines.pop() == "" and {len(l) for l in lines} == {672}
    at = lambda line, start, length: line[start - 1:start - 1 + length]  # noqa: E731
    head, office, fee, end, total = lines
    assert [at(l, 22, 3) for l in lines] == ["010", "020", "210", "300", "310"]
    assert (at(head, 10, 12), at(head, 235, 1), at(head, 39, 5), at(head, 195, 5), at(head, 201, 26).strip()) == ("0" * 12, "X", "6920Z", "75002", "PARIS")
    assert at(office, 15, 7) == "0120251" and at(office, 1, 21) == at(fee, 1, 21) == at(end, 1, 21)
    assert (at(office, 246, 5), at(office, 371, 1), at(office, 375, 1)) == ("75002", "N", "N")
    assert (at(fee, 25, 14), at(fee, 39, 30).strip(), at(fee, 69, 20).strip(), at(fee, 89, 50).strip()) == (siret, "ROUX-NOEL", "ELODIE", "")
    assert (at(fee, 139, 30).strip(), at(fee, 202, 5), at(fee, 208, 26).strip()) == ("AVOCATE", "0012B", "RUE DU PORT")
    assert (at(fee, 234, 5), at(fee, 266, 5), at(fee, 272, 26).strip()) == ("00000", "69002", "LYON")
    assert (at(fee, 298, 10), at(fee, 378, 10), at(fee, 408, 10), at(fee, 428, 8)) == ("0000006000", "0000000251", "      R   ", "01021980")
    assert (at(end, 169, 12), at(end, 265, 12), at(end, 477, 50).strip()) == ("000000006000", "000000000251", "ZOE MARTIN")
    assert (at(end, 527, 10), at(end, 537, 60).strip(), at(end, 597, 9)) == ("0102030405", "ZOE@CABINET.FR", "552100554")
    assert (at(total, 10, 12), at(total, 25, 5), at(total, 36, 6), at(total, 186, 12)) == ("9" * 12, "00001", "000001", "000000006000")
    zipped = _file(client, dossier, format="gz")
    assert zipped.headers["content-disposition"].endswith('.txt.gz"')
    assert gzip.decompress(zipped.content).decode("ascii") == text
    chain = client.get(f"/api/companies/{dossier[0]}/returns/DAS2/2025/summary.csv").content.decode("utf-8-sig")
    assert "Élodie ROUX-NOËL" in chain and "Sous le seuil" in chain


def test_foreign_beneficiary(client, dossier):
    bill(client, dossier, "BERLIN", 5000)
    pay(client, dossier, "BERLIN", 6000)
    row = rows(client, dossier)["AUX:BERLIN"]
    save(client, dossier, row, identity={"company_name": "Berlin GmbH", "country_code": "99109", "country_name": "Allemagne", "postal_code": "10115", "city": "Berlin", "street": "Torstr.", "street_number": "9"})
    fee = _file(client, dossier).content.decode("ascii").split("\n")[2]
    assert (fee[201:205], fee[207:233].strip(), fee[239:265].strip(), fee[265:270], fee[271:297].strip()) == ("0000", "9 TORSTR.", "10115 BERLIN", "99109", "ALLEMAGNE")


def _shareholders(cid, *people):
    with SessionLocal() as db:
        db.get(Company, cid).associates_json = json.dumps([{"name": n, "shares_pct": pct} for n, pct in people])
        db.commit()


PERSON = {
    "sex": "2", "birth_date": "1975-06-30", "birth_insee_code": "2A004", "birth_place": "Ajaccio", "postal_code": "20000", "city": "Ajaccio",
    "street": "cours Napoléon", "street_number": "3",
}


def test_dividends_shared_and_withheld(client, dossier):
    cid, fy = dossier
    _shareholders(cid, ("Anna Leca", 60), ("Holding Leca SAS", 40))
    post_entry(client, cid, fy, "2025-06-01", [("120000", 10000), ("457000", -10000)], label="Affectation")
    assert rows(client, dossier, "IFU") == {}  # décidé, pas encore versé
    post_entry(client, cid, fy, "2025-06-30", [("457000", 10000), ("442500", -1800), ("512000", -8200)], label="Paiement")
    data = client.get(url(cid, "IFU")).json()
    anna, holding = data["rows"]
    assert (anna["identity"]["first_names"], anna["identity"]["last_name"], anna["identity"]["is_person"]) == ("Anna", "Leca", True)
    assert {z: anna["amounts"][z] for z in ("AY", "AD", "DQ", "AR")} == {"AY": 6000, "AD": 768, "DQ": 6000, "AR": 0}
    assert {z: holding["amounts"][z] for z in ("AY", "AD", "DQ")} == {"AY": 4000, "AD": 0, "DQ": 0}
    assert not any("Retenues" in w for w in data["warnings"])  # 768 + 17,2 % de 6 000 = 1 800
    exempt = save(client, dossier, anna, "IFU", options=["DISPENSE_DIVIDENDES"]).json()
    assert exempt["rows"][0]["amounts"]["AD"] == 0 and any("Retenues" in w for w in exempt["warnings"])


def test_interest_and_2026_rate(client, dossier):
    cid, _ = dossier
    fy26 = second_year(client, cid)
    _shareholders(cid, ("Anna Leca", 100))
    post_entry(client, cid, fy26, "2026-06-30", [("661500", 1000), ("442500", -314), ("455000", -686, "LECA")], label="Intérêts")
    data = client.get(url(cid, "IFU", 2026)).json()
    row = data["rows"][0]
    assert (row["amounts"]["AR"], row["amounts"]["AD"], row["amounts"]["DQ"]) == (1000, 128, 1000)
    assert data["warnings"] == [] and data["deadline"] == "2027-02-15"
    part = save(client, dossier, row, "IFU", 2026, amounts={"BS": 400}).json()["rows"][0]
    assert (part["amounts"]["DQ"], part["amounts"]["BS"]) == (600, 400)


def test_ifu_file(client, dossier):
    cid, fy = dossier
    _shareholders(cid, ("Anna Leca", 60), ("Holding Leca SAS", 40))
    post_entry(client, cid, fy, "2025-06-30", [("457000", 10000), ("442500", -1800), ("512000", -8200)])
    refused = _file(client, dossier, "IFU")
    assert refused.status_code == 400 and "naissance" in refused.json()["detail"]
    anna, holding = client.get(url(cid, "IFU")).json()["rows"]
    save(client, dossier, anna, "IFU", identity=PERSON)
    r = save(client, dossier, holding, "IFU", identity={"siret": siret_of("552100554"), "postal_code": "75008", "city": "Paris"})
    assert r.json()["ready"], r.text
    text = _file(client, dossier, "IFU").content.decode("ascii")
    lines = text.split("\n")
    assert lines.pop() == "" and {len(l) for l in lines} == {800}
    at = lambda line, start, length: line[start - 1:start - 1 + length]  # noqa: E731
    assert [at(l, 50, 2) for l in lines] == ["D0", "R1", "R2", "R1", "R2", "T0"]
    head, one, two, firm, firm_amounts, end = lines
    assert (at(head, 1, 4), at(head, 19, 1), at(head, 20, 30), at(head, 202, 5), at(head, 208, 26).strip()) == ("2025", "1", "0" * 30, "75002", "PARIS")
    assert at(one, 1, 49) == at(two, 1, 49) != at(firm, 1, 49)
    assert (at(one, 52, 3), at(one, 69, 50).strip(), at(one, 119, 30).strip(), at(one, 149, 20).strip()) == ("36B", "", "LECA", "ANNA")
    assert (at(one, 219, 9), at(one, 228, 5), at(one, 233, 26).strip()) == ("219750630", "2A004", "AJACCIO")
    assert (at(one, 322, 4), at(one, 328, 26).strip(), at(one, 386, 5), at(one, 392, 26).strip()) == ("0003", "COURS NAPOLEON", "20000", "AJACCIO")
    assert (at(two, 72, 10), at(two, 142, 10), at(two, 232, 10), at(two, 252, 10)) == ("0000000768", "0000006000", "0000006000", "0" * 10)
    assert (at(firm, 69, 50).strip(), at(firm, 119, 30).strip(), at(firm, 219, 9)) == ("HOLDING LECA SAS", "", "0" * 9)
    assert at(firm_amounts, 142, 10) == "0000004000"
    assert (at(end, 20, 30), at(end, 52, 32), at(end, 204, 9)) == ("9" * 30, "00000002" * 2 + "0" * 16, "552100554")
    corrected = _file(client, dossier, "IFU", corrective=True, only=[anna["key"]]).content.decode("ascii").split("\n")
    assert [l[49:51] for l in corrected[:-1]] == ["D0", "R1", "R2", "T0"] and {l[18] for l in corrected[:-1]} == {"2"}
    assert corrected[1][19:49] == lines[1][19:49]  # même numéro d'une déclaration à l'autre


def test_ifu_stops_on_a_non_resident(client, dossier):
    cid, fy = dossier
    _shareholders(cid, ("Anna Berg", 100))
    post_entry(client, cid, fy, "2025-06-30", [("457000", 1000), ("512000", -1000)])
    row = next(iter(rows(client, dossier, "IFU").values()))
    abroad = {**PERSON, "country_code": "99109", "country_name": "Allemagne", "postal_code": "10115", "city": "Berlin"}
    saved = save(client, dossier, row, "IFU", identity=abroad).json()["rows"][0]
    assert any("BN et BP" in e for e in saved["errors"])
    assert saved["amounts"]["AD"] == saved["amounts"]["DQ"] == 0
    assert _file(client, dossier, "IFU").status_code == 400


def test_unknown_declaration_and_backup(client, dossier):
    assert client.get(url(dossier[0], "DSN")).status_code == 404
    assert client.get(url(dossier[0], year=2099)).status_code == 400
    from app.services.dossier_backup import DOSSIER_TABLES_SPEC

    assert {ReturnBeneficiary.__tablename__, ReturnLine.__tablename__} <= {s.name for s in DOSSIER_TABLES_SPEC}
    assert json.loads(client.get(url(dossier[0])).text)["ready"] is False
