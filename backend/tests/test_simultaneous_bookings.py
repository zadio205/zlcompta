"""Deux demandes simultanées (double-clic) ne passent pas deux fois la même écriture calculée par le logiciel."""
import json
import threading

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AiWorkflowProposal, FiscalYear, FixedAsset, JournalEntry
from app.services import assets, continuous, imports_mass, loans_analytics, nfe_fx_conso_lab, revision, revision_pro

from helpers import add_accounts, new_company, post_entry
from test_review_findings_0_0_3 import _together


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def dossier(client):
    c = new_company(client)
    return c["id"], c["fiscal_years"][0]["id"]


def _created(client, url, body):
    res = client.post(url, json=body)
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _asset(client, cid):
    # Comptes créés d'avance : leur création prendrait le verrou d'écriture et cacherait le défaut
    add_accounts(client, cid, "281830", "681120", "657000", "757000", "462000")
    return _created(client, f"/api/companies/{cid}/continuous/assets", {
        "name": "Serveur", "asset_account": "218300", "depreciation_account": "281830", "acquisition_date": "2024-01-01",
        "acquisition_value": 12000.0, "useful_life_years": 5})


def _loan(client, cid):
    add_accounts(client, cid, "164000", "661100", "168840", "616000")
    return _created(client, f"/api/companies/{cid}/v3/loans", {
        "name": "Prêt", "lender": "Banque", "principal": 12000, "annual_rate": 12, "duration_months": 12, "start_date": "2025-08-16"})


def _disposal(client, cid, fy):
    asset = _asset(client, cid)
    return f"/api/companies/{cid}/assets/{asset}/dispose", {"fiscal_year_id": fy, "disposal_date": "2025-06-30", "disposal_price": 9000.0}


def _depreciation(client, cid, fy):
    _asset(client, cid)
    return f"/api/companies/{cid}/assets/book-depreciations?fiscal_year_id={fy}", None


def _icne(client, cid, fy):
    return f"/api/companies/{cid}/v3/loans/{_loan(client, cid)}/book-icne?fiscal_year_id={fy}", None


def _installment(client, cid, fy):
    return f"/api/companies/{cid}/v3/loans/{_loan(client, cid)}/book-installment?fiscal_year_id={fy}&installment_num=1", None


def _rent(client, cid, fy):
    add_accounts(client, cid, "612200", "445660")
    contract = _created(client, f"/api/companies/{cid}/v3/leasings", {
        "name": "Fourgon", "start_date": "2025-01-01", "duration_months": 36, "monthly_rent_ht": 500.0})
    return f"/api/companies/{cid}/v3/leasings/{contract}/book-rent?fiscal_year_id={fy}&installment_num=1", None


def _fx(client, cid, fy):
    add_accounts(client, cid, "476000", "477000", "686500", "151500")
    for reference, closing_rate in (("PERTE", 1.20), ("GAIN", 1.00)):
        res = client.post(f"/api/companies/{cid}/v3/fx", json={
            "fiscal_year_id": fy, "reference": reference, "counterparty": "US", "amount_fx": 10000, "booking_rate": 1.10, "closing_rate": closing_rate})
        assert res.status_code == 200, res.text
    return f"/api/companies/{cid}/v3/fx/book-conversion?fiscal_year_id={fy}", None


def _vat(client, cid, fy):
    add_accounts(client, cid, "445510", "445800")
    post_entry(client, cid, fy, "2025-03-10", [("411000", 1200), ("706000", -1000), ("445710", -200)])
    return f"/api/companies/{cid}/v3/revision/tva/generate-od", {"fiscal_year_id": fy, "mode": "CA3"}


def _vat_gap(client, cid, fy):
    add_accounts(client, cid, "445510", "445800")
    post_entry(client, cid, fy, "2025-03-10", [("411000", 1150), ("706000", -1000), ("445710", -150)])
    return f"/api/companies/{cid}/v3/revision/tva/generate-od", {"fiscal_year_id": fy, "mode": "REGULARISATION"}


# (préparation, module qui passe l'écriture, écritures attendues, une seconde demande est-elle refusée ?)
ONCE = {
    "sortie d'immobilisation": (_disposal, assets, 2, True),
    "dotations": (_depreciation, continuous, 1, False),
    "intérêts courus": (_icne, loans_analytics, 1, True),
    "échéance d'emprunt": (_installment, loans_analytics, 1, True),
    "loyer de crédit-bail": (_rent, loans_analytics, 1, True),
    "écarts de conversion": (_fx, nfe_fx_conso_lab, 3, True),
    "TVA CA3": (_vat, revision, 1, True),
    "régularisation de TVA": (_vat_gap, revision, 1, True),
}


def _meet_before_booking(monkeypatch, module):
    """
    Les demandes s'attendent juste avant de passer l'écriture : sans verrou, toutes ont déjà franchi leur contrôle.
    Avec le verrou, la seconde ne peut pas arriver jusque-là ; la première repart seule après l'attente.
    """
    real, meeting = module.create_journal_entry, threading.Barrier(2)

    def slow(*args, **kwargs):
        try:
            meeting.wait(timeout=0.7)
        except threading.BrokenBarrierError:
            pass
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "create_journal_entry", slow)


def _entries(cid):
    with SessionLocal() as db:
        return db.query(JournalEntry).filter_by(company_id=cid).count()


@pytest.mark.parametrize("name", ONCE)
def test_a_double_click_books_once(client, dossier, monkeypatch, name):
    prepare, module, expected, refused = ONCE[name]
    cid, fy = dossier
    url, body = prepare(client, cid, fy)
    before = _entries(cid)
    _meet_before_booking(monkeypatch, module)
    answers = _together(*[lambda: client.post(url, json=body)] * 2)
    assert _entries(cid) - before == expected, [r.text[:200] for r in answers]
    assert sorted(r.status_code for r in answers) == ([200, 400] if refused else [200, 200]), [r.text[:200] for r in answers]
    if not refused:
        assert sorted(r.json()["created"] for r in answers) == [False, True]


@pytest.mark.parametrize("name", ["sortie d'immobilisation", "dotations", "écarts de conversion", "TVA CA3", "régularisation de TVA"])
def test_a_failure_leaves_nothing_half_booked(client, dossier, monkeypatch, name):
    prepare, module, *_ = ONCE[name]
    cid, fy = dossier
    url, body = prepare(client, cid, fy)
    before = _entries(cid)

    def broken(*_a, **_k):
        raise HTTPException(status_code=500, detail="panne")

    with monkeypatch.context() as patch:
        patch.setattr(module, "append_audit_block", broken)
        assert client.post(url, json=body).status_code == 500
    assert _entries(cid) == before
    with SessionLocal() as db:
        assert all(a.is_active for a in db.query(FixedAsset).filter_by(company_id=cid))
    assert client.post(url, json=body).status_code == 200


# Saisies répétables : rien ne dit qu'une seconde demande identique est une erreur, elle passe donc comme la première
REPEATABLE = {
    "provision": (revision, "v3/revision/od", 1, {"od_type": "PROVISION", "account_num": "491000", "counterpart_account": "681740", "label": "Client", "amount_ht": 100.0}),
    "charge constatée d'avance de révision": (revision_pro, "v3/revision/od", 2, {"od_type": "CCA", "account_num": "616000", "label": "Assurance", "amount_ht": 100.0}),
    "régularisation avec extourne": (revision_pro, "v3/revision/cutoff-prorata", 2, {"cutoff_type": "FNP", "base_account": "616000", "label": "Assurance", "total_amount_ht": 100.0, "tva_rate": 20.0}),
    "créance douteuse": (revision_pro, "v3/revision/doubtful-receivable", 2, {"client_name": "Durand", "amount_ttc": 1200.0}),
    "stock": (revision_pro, "v3/revision/stock-variation", 2, {"stock_account": "370000", "initial_stock": 100.0, "final_stock": 200.0, "final_depreciation": 10.0}),
    "régularisation simple": (continuous, "continuous/cutoff", 1, {"cutoff_type": "FNP", "cutoff_date": "2025-12-31", "base_account": "616000", "label": "Assurance", "amount_ht": 100.0}),
    "paie": (imports_mass, "v3/import-payroll", 1, {"period_label": "Mars 2025", "od_date": "2025-03-31", "salaires_bruts": 3000.0, "charges_patronales": 1200.0, "charges_salariales": 600.0}),
}


@pytest.mark.parametrize("name", REPEATABLE)
def test_a_repeatable_booking_is_never_blocked(client, dossier, monkeypatch, name):
    module, path, per_request, body = REPEATABLE[name]
    cid, fy = dossier
    ask = lambda: client.post(f"/api/companies/{cid}/{path}", json={"fiscal_year_id": fy, **body})
    for done in (1, 2):
        res = ask()
        assert res.status_code == 200, res.text
        assert _entries(cid) == done * per_request
    _meet_before_booking(monkeypatch, module)
    answers = _together(ask, ask)
    assert [r.status_code for r in answers] == [200, 200], [r.text[:200] for r in answers]
    assert _entries(cid) == 4 * per_request
    with SessionLocal() as db:
        years = [y.millesime for y in db.query(FiscalYear).filter_by(company_id=cid)]
        assert len(years) == len(set(years))


def test_a_double_click_applies_an_ai_proposal_once(client, dossier, monkeypatch):
    cid, fy = dossier
    with SessionLocal() as db:
        cutoff = [{"cutoff_type": "FNP", "base_account": "616000", "label": label, "cutoff_ht": 100.0} for label in ("Assurance", "Loyer")]
        prop = AiWorkflowProposal(company_id=cid, fiscal_year_id=fy, workflow_type="REVISION_PREP", title="Révision", items_json=json.dumps({"cutoff": cutoff}))
        db.add(prop)
        db.commit()
        url = f"/api/ai/workflows/proposals/{prop.id}"
    _meet_before_booking(monkeypatch, revision_pro)
    answers = _together(*[lambda: client.post(f"{url}/apply", json={})] * 2)
    assert sorted(r.status_code for r in answers) == [200, 400], [r.text[:200] for r in answers]
    assert _entries(cid) == 4  # deux charges à payer et leurs extournes
    assert client.post(f"{url}/reject").status_code == 400


CUTOFF = {"cutoff_type": "FNP", "base_account": "616000", "label": "Assurance", "total_amount_ht": 100.0}


def test_a_refused_reversal_leaves_no_cutoff_entry(client, dossier):
    cid, fy = dossier
    with SessionLocal() as db:
        year = db.get(FiscalYear, fy)
        following = FiscalYear(
            company_id=cid, label="Suivant", millesime=year.millesime + 1, is_closed=True, pcg_version=year.pcg_version,
            start_date=year.start_date.replace(year=year.start_date.year + 1), end_date=year.end_date.replace(year=year.end_date.year + 1))
        db.add(following)
        db.commit()
    res = client.post(f"/api/companies/{cid}/v3/revision/cutoff-prorata", json={"fiscal_year_id": fy, **CUTOFF})
    assert res.status_code == 400 and "clôturé" in res.json()["detail"]
    assert _entries(cid) == 0


@pytest.mark.parametrize("name", ["régularisation avec extourne", "créance douteuse", "stock"])
def test_two_linked_entries_are_booked_together_or_not_at_all(client, dossier, monkeypatch, name):
    module, path, per_request, body = REPEATABLE[name]
    cid, fy = dossier
    real, calls = module.create_journal_entry, []

    def second_refused(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise HTTPException(status_code=400, detail="refus")
        return real(*args, **kwargs)

    ask = lambda: client.post(f"/api/companies/{cid}/{path}", json={"fiscal_year_id": fy, **body})
    with monkeypatch.context() as patch:
        patch.setattr(module, "create_journal_entry", second_refused)
        assert ask().status_code == 400
    assert _entries(cid) == 0
    assert ask().status_code == 200
    assert _entries(cid) == per_request
