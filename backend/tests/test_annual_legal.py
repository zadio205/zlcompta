"""Juridique annuel : échéances, vote, procès-verbal, affectation et dossier de dépôt."""
import io
import zipfile
from datetime import date

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.main import app
from app.services.annual_legal import add_months, company_size, lasting_size
from helpers import balances, new_company, post_entry

TWO = [
    {"name": "Alice Martin", "role": "Associée", "shares_pct": 60, "shares_count": 600, "capital_amount": 6000},
    {"name": "Bruno Petit", "role": "Associé", "shares_pct": 40, "shares_count": 400, "capital_amount": 4000},
]
ONE = [{"name": "MARTIN Alice", "role": "Associée", "shares_pct": 100, "shares_count": 1000, "capital_amount": 10000}]
READY = {
    "meeting_date": "2026-05-20", "convocation_date": "2026-05-02", "agreements_status": "NEANT", "non_deductible_expenses": 0,
    "prior_dividends": {"2024": 0, "2023": 0, "2022": 0}, "debates": "Aucune observation.", "headcount": 3,
}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def society(client, form="SARL", associates=TWO, result=20000.0, closed=True, **fields):
    company = new_company(client, legal_form=form, capital_social=10000, **fields)
    cid, fy = company["id"], company["fiscal_years"][0]["id"]
    res = client.put(f"/api/companies/{cid}", json={"director_name": "Alice Martin", "rcs_city": "Paris", "capital_social": 10000, "associates": associates})
    assert res.status_code == 200, res.text
    post_entry(client, cid, fy, "2025-01-05", [("512000", 10000.0), ("101300", -10000.0)])
    if result:
        post_entry(client, cid, fy, "2025-06-30", [("512000", result), ("706000", -result)])
    if closed:
        assert client.post(f"/api/companies/{cid}/fiscal-years/{fy}/close").status_code == 200
    return cid, fy


def url(cid, fy, path=""):
    return f"/api/companies/{cid}/annual-legal{path}?fiscal_year_id={fy}"


def save(client, cid, fy, **values):
    res = client.put(url(cid, fy), json=values)
    assert res.status_code == 200, res.text
    return res.json()


def blocking(state):
    return [c["text"] for c in state["checks"] if c["level"] == "BLOQUANT"]


def text_of(client, cid, fy, code):
    res = client.get(url(cid, fy, f"/documents/{code}"))
    assert res.status_code == 200, res.text
    return " ".join("\n".join(p.extract_text() for p in PdfReader(io.BytesIO(res.content)).pages).replace("\u00a0", " ").split())


def step(state, code):
    return next((d for d in state["deadlines"] if d["code"] == code), None)


def test_legal_months_never_run_late():
    assert add_months(date(2025, 12, 31), 6) == date(2026, 6, 30)
    assert add_months(date(2025, 8, 31), 6) == date(2026, 2, 28)
    assert add_months(date(2025, 6, 30), 6) == date(2025, 12, 30)


def test_size_follows_two_criteria_out_of_three():
    day = date(2025, 1, 1)
    assert company_size(450_000, 900_000, 999, day) == "MICRO"
    assert company_size(450_001, 900_000, 10, day) == "MICRO"
    assert company_size(450_001, 900_000, 11, day) == "PETITE"
    assert company_size(450_001, 900_000, None, day) is None  # l'effectif tranche
    assert company_size(400_000, 800_000, None, day) == "MICRO"
    assert company_size(400_000, 800_000, 11, date(2023, 1, 1)) == "PETITE"  # anciens seuils
    assert company_size(30_000_000, 60_000_000, 10, day) == "GRANDE"


def test_a_new_size_counts_after_two_years():
    assert lasting_size(["PETITE", "MICRO"]) == "PETITE"
    assert lasting_size(["PETITE", "MICRO", "MICRO"]) == "MICRO"
    assert lasting_size(["MICRO", "PETITE"]) == "MICRO"
    assert lasting_size(["PETITE", "MICRO", "PETITE", "MICRO"]) == "PETITE"
    assert lasting_size(["MICRO", "GRANDE", "PETITE"]) == "PETITE"  # deux ans au-dessus du seuil des micro-entreprises
    assert lasting_size(["MICRO"]) == "MICRO"
    assert lasting_size([None, "MICRO"]) is None


def test_first_year_below_the_thresholds_opens_no_confidentiality(client):
    cid, fy = society(client)
    past = []
    for year in (2024, 2023):
        res = client.post(f"/api/companies/{cid}/fiscal-years", json={
            "label": f"Exercice {year}", "millesime": year, "start_date": f"{year}-01-01", "end_date": f"{year}-12-31",
        })
        assert res.status_code == 200, res.text
        past.append(res.json()["id"])
    post_entry(client, cid, past[0], "2024-06-30", [("512000", 2_000_000.0), ("706000", -2_000_000.0)])
    state = save(client, cid, fy, **READY, publication="CONFIDENTIEL")
    assert state["size"] == "PETITE" and {p["code"] for p in state["publications"]} == {"PUBLIC", "RESULTAT"}
    assert any("deux exercices de suite" in c["text"] for c in state["checks"])
    assert any("n'est pas ouvert" in c["text"] for c in state["filing_checks"])
    # 2023 déjà sous les seuils : 2024 n'était qu'un dépassement d'un an
    post_entry(client, cid, past[1], "2023-06-30", [("512000", 1000.0), ("706000", -1000.0)])
    assert client.get(url(cid, fy)).json()["size"] == "MICRO"


def test_nothing_is_assumed_before_the_answers(client):
    cid, fy = society(client)
    state = client.get(url(cid, fy)).json()
    text = " ".join(blocking(state))
    for missing in ("date de la décision", "conventions", "39-4", "dividendes distribués", "débats"):
        assert missing in text, missing
    assert client.post(url(cid, fy, "/approval"), json={"approved": True}).status_code == 400
    pv = text_of(client, cid, fy, "pv")
    assert "PROJET" in pv and "[à compléter]" in pv and "aucune dépense" not in pv


def test_full_year_from_minutes_to_filing(client):
    cid, fy = society(client)
    state = save(client, cid, fy, **READY, dividends=5000, other_reserves=1000, publication="CONFIDENTIEL", votes={"AFFECTATION": {"against": 400}})
    assert blocking(state) == [] and state["size"] == "MICRO" and state["report_required"] is False
    assert state["plan"]["reserve_legale"] == 1000 and state["plan"]["amounts"]["110000"] == 13000
    assert client.get(url(cid, fy, "/filing-package")).status_code == 400
    assert client.post(url(cid, fy, "/allocation")).status_code == 400

    state = client.post(url(cid, fy, "/approval"), json={"approved": True}).json()
    assert state["approved"] and step(state, "APPROBATION")["done"] == "2026-05-20"
    assert step(state, "DEPOT")["due"] == "2026-07-20" and step(state, "DIVIDENDES")["due"] == "2026-09-30"

    pv = text_of(client, cid, fy, "pv")
    assert "PROJET" not in pv and "[à compléter]" not in pv
    for expected in ("un bénéfice de 20 000,00 €", "600 voix pour, 400 contre", "Distribution de dividendes 5 000,00 €", "soit 5,00 € par part", "Bruno Petit"):
        assert expected in pv, expected

    state = client.post(url(cid, fy, "/allocation")).json()
    assert state["booked"]["matches"] is True
    next_fy = next(f["id"] for f in client.get(f"/api/companies/{cid}").json()["fiscal_years"] if f["id"] != fy)
    after = balances(client, cid, next_fy)
    assert [after[a] for a in ("106100", "106800", "457000", "110000")] == [-1000, -1000, -5000, -13000]
    assert client.post(url(cid, fy, "/allocation")).status_code == 400
    assert client.post(url(cid, fy, "/approval"), json={"approved": False}).status_code == 400

    res = client.get(url(cid, fy, "/filing-package"))
    assert res.status_code == 200, res.text
    package = zipfile.ZipFile(io.BytesIO(res.content))
    assert package.namelist() == ["1-comptes-annuels.pdf", "2-affectation-du-resultat.pdf", "3-declaration.pdf"]
    declaration = " ".join(PdfReader(io.BytesIO(package.read("3-declaration.pdf"))).pages[0].extract_text().split())
    assert "L. 123-16-1" in declaration and "441-1" in declaration
    assert "déclare que les comptes annuels" in declaration and "L. 524-6-6 du code rural" in declaration  # modèle de l'annexe 1-5
    assert "dispensée d'établir une annexe" in " ".join(PdfReader(io.BytesIO(package.read("1-comptes-annuels.pdf"))).pages[0].extract_text().split())

    state = save(client, cid, fy, filed_on="2026-07-25", dividends_paid_on="2026-12-10")
    assert step(state, "DEPOT")["late"] is True and step(state, "2777")["due"] == "2027-01-15"


def test_minutes_do_not_change_after_the_approval(client):
    cid, fy = society(client)
    save(client, cid, fy, **READY)
    client.post(url(cid, fy, "/approval"), json={"approved": True})
    assert client.put(url(cid, fy), json={"dividends": 10}).status_code == 409
    before = text_of(client, cid, fy, "pv")
    client.put(f"/api/companies/{cid}", json={"name": "Nouveau nom", "associates": ONE, "director_name": "Quelqu'un d'autre", "creation_date": "2024-06-01"})
    assert client.get(url(cid, fy)).json()["dividend_years"] == ["2024", "2023", "2022"]
    assert text_of(client, cid, fy, "pv") == before
    state = client.post(url(cid, fy, "/approval"), json={"approved": False}).json()
    assert state["approved"] is False and len(state["associates"]) == 1


def test_sarl_needs_more_than_half_of_all_shares(client):
    cid, fy = society(client)
    absent = {"Alice Martin": {"status": "ABSENT"}}
    state = save(client, cid, fy, **READY, attendance=absent)  # 400 parts sur 1 000, toutes pour
    assert any("rejetée" in t for t in blocking(state))
    assert blocking(save(client, cid, fy, second_consultation=True)) == []


def test_sa_quorum_and_unanimity_warnings(client):
    three = [{**TWO[0], "shares_pct": 85, "shares_count": 850}, {**TWO[1], "shares_pct": 15, "shares_count": 150}]
    cid, fy = society(client, "SA", three)
    state = save(client, cid, fy, **READY, attendance={"Alice Martin": {"status": "ABSENT"}})
    assert any("quorum" in t for t in blocking(state))
    cid, fy = society(client, "SCI", tax_system="IR", tax_regime="SCI")
    state = save(client, cid, fy, **{**READY, "votes": {"COMPTES": {"against": 400}}})
    assert state["files_accounts"] is False and step(state, "DEPOT") is None and state["has_agreements"] is False
    assert any("unanimité" in c["text"] for c in state["checks"]) and state["dividend_years"] == []
    assert client.get(url(cid, fy, "/filing-package")).status_code == 400


def test_snc_sends_the_accounts_fifteen_days_before(client):
    cid, fy = society(client, "SNC")
    state = save(client, cid, fy, **{**READY, "convocation_date": None})
    assert step(state, "CONVOCATION")["due"] == "2026-05-05" and step(state, "APPROBATION")["due"] == "2026-06-30"
    state = save(client, cid, fy, convocation_date="2026-05-10")
    assert step(state, "CONVOCATION")["late"] and any("peut être annulée" in c["text"] for c in state["checks"])


def test_sole_shareholder(client):
    cid, fy = society(client, "SASU", ONE, result=-3000.0)
    state = save(client, cid, fy, **{k: v for k, v in READY.items() if k not in ("debates", "convocation_date")})
    assert blocking(state) == [] and state["sole"] and step(state, "CONVOCATION") is None
    assert {d["code"] for d in state["documents"]} == {"rapport", "pv", "extrait"}
    assert "QUITUS" not in {r["code"] for r in state["resolutions"]}
    assert any("vaut approbation" in c["text"] for c in state["checks"])
    pv = text_of(client, cid, fy, "pv")
    assert "associé unique" in pv and "affecter la perte" in pv and "Vote" not in pv


def test_confidentiality_depends_on_size_and_activity(client):
    cid, fy = society(client)
    assert {p["code"] for p in save(client, cid, fy, **READY)["publications"]} == {"PUBLIC", "CONFIDENTIEL", "RESULTAT"}
    state = save(client, cid, fy, relief_excluded=True, publication="CONFIDENTIEL")
    assert [p["code"] for p in state["publications"]] == ["PUBLIC"] and state["report_required"] is True
    assert any("n'est pas ouvert" in c["text"] for c in state["filing_checks"])


def test_open_year_meeting_in_the_future_and_other_forms(client):
    cid, fy = society(client, closed=False)
    state = save(client, cid, fy, **{**READY, "meeting_date": "2999-05-20"})
    assert len(blocking(state)) == 2
    cid, fy = society(client, "EI", closed=False)
    assert client.get(url(cid, fy)).status_code == 422


def test_accountant_only_and_word_documents(client):
    cid, fy = society(client)
    save(client, cid, fy, **READY, report_activity="Bonne année <&>")
    refused = client.post(url(cid, fy, "/approval"), json={"approved": True}, headers={"X-ZL-Role": "COLLABORATEUR"})
    assert refused.status_code == 403
    for code in ("convocation", "presence", "rapport", "pv", "extrait"):
        res = client.get(url(cid, fy, f"/documents/{code}") + "&file_format=docx")
        assert res.status_code == 200 and "word/document.xml" in zipfile.ZipFile(io.BytesIO(res.content)).namelist()
        assert client.get(url(cid, fy, f"/documents/{code}")).content[:4] == b"%PDF"


def test_overview_and_dossier_backup(client):
    cid, fy = society(client)
    save(client, cid, fy, **READY)
    row = next(r for r in client.get("/api/companies/cabinet/annual-legal").json() if r["company_id"] == cid)
    assert row["fiscal_year_id"] == fy and row["next"]["code"] == "APPROBATION"  # la convocation est partie
    from app.services.dossier_backup import DOSSIER_TABLES_SPEC
    assert "annual_legal_files" in {s.name for s in DOSSIER_TABLES_SPEC}
