"""Relevés bancaires, reprise de FEC, factures et lettrage : aucune valeur devinée, aucun doublon."""
import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import JournalEntry

from helpers import balances, new_company, post_entry

FEC_HEADER = "JournalCode|JournalLib|EcritureNum|EcritureDate|CompteNum|CompteLib|CompAuxNum|CompAuxLib|PieceRef|PieceDate|EcritureLib|Debit|Credit|EcritureLet|DateLet|ValidDate|Montantdevise|Idevise"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def dossier(client):
    company = new_company(client)
    return company["id"], company["fiscal_years"][0]["id"]


def _import_csv(client, cid, content, **params):
    query = "&".join(["format_type=CSV", *(f"{k}={v}" for k, v in params.items())])
    raw = content if isinstance(content, bytes) else content.encode("utf-8")
    return client.post(f"/api/companies/{cid}/banking/import-statement?{query}", files={"file": ("releve.csv", raw, "text/csv")})


def _transactions(client, cid, fy_id):
    state = client.get(f"/api/companies/{cid}/banking/state?fiscal_year_id={fy_id}").json()
    return state, sorted(state["transactions"], key=lambda t: (t["booking_date"], t["id"]))


def _fec(*rows):
    lines = [FEC_HEADER]
    for journal, num, day, account, amount, piece, *valid in rows:
        debit, credit = (f"{amount:.2f}".replace(".", ","), "0,00") if amount > 0 else ("0,00", f"{-amount:.2f}".replace(".", ","))
        lines.append("|".join([journal, journal, num, day, account, account, "", "", piece, day, "Lib", debit, credit, "", "", valid[0] if valid else "", "", ""]))
    return "\r\n".join(lines).encode("utf-8")


def _import_fec(client, cid, fy_id, raw, **data):
    return client.post(
        f"/api/companies/{cid}/v3/import-fec?fiscal_year_id={fy_id}", files={"file": ("fec.txt", raw, "text/plain")}, data=data
    )


def _entries(client, cid, fy_id):
    return client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}").json()


# --- Relevés bancaires ---
def test_french_statement_keeps_dates_accents_and_amounts(client, dossier):
    cid, fy_id = dossier
    csv = (
        "Compte courant n° 123;;;\n"
        "Date opération;Libellé;Débit;Crédit\n"
        "15/11/2025;Virement reçu Société Élan;;1\u00a0234,56\n"
        "16/11/2025;Péage;12,50;\n"
        "16/11/2025;Péage;12,50;\n"
        "Solde au 30/11/2025;;;1 209,56\n"
    ).encode("cp1252")
    res = _import_csv(client, cid, csv)
    assert res.status_code == 200, res.text
    assert res.json()["inserted"] == 3
    assert _import_csv(client, cid, csv).json()["skipped_duplicates"] == 3  # le même relevé ne double rien
    _state, txs = _transactions(client, cid, fy_id)
    assert [(t["booking_date"], t["label"], t["amount_eur"]) for t in txs] == [
        ("2025-11-15", "Virement reçu Société Élan", 1234.56),
        ("2025-11-16", "Péage", -12.5),
        ("2025-11-16", "Péage", -12.5),
    ]


@pytest.mark.parametrize(
    "raw, cents",
    [("1 234,56", 123456), ("1.234,56", 123456), ("1,234.56", 123456), ("-12,5 €", -1250), ("(12,50)", -1250), ("\u2212 3,00", -300),
     ("12,50-", -1250), ("1 000", 100000), ("1.234.567", 123456700), ("1.234.567,89", 123456789), ("0,29", 29), ("abc", None), ("", None)],
)
def test_statement_amounts(raw, cents):
    from app.services.banking import parse_statement_cents

    assert parse_statement_cents(raw) == cents


def test_unreadable_statement_imports_nothing(client, dossier):
    cid, fy_id = dossier
    bad = _import_csv(client, cid, "Date;Libellé;Montant\n15/11/2025;OK;10,00\n31/02/2025;KO;10,00\n16/11/2025;KO;dix\n")
    assert bad.status_code == 400
    assert "ligne 3 (date illisible)" in bad.json()["detail"] and "ligne 4 (montant illisible)" in bad.json()["detail"]
    assert _import_csv(client, cid, "Bonjour;tout\nle;monde\n").status_code == 400
    assert _transactions(client, cid, fy_id)[1] == []


def test_second_bank_is_booked_on_its_own_account(client, dossier):
    cid, fy_id = dossier
    csv = "Date;Libellé;Montant\n15/11/2025;Achat;-40,00\n"
    assert _import_csv(client, cid, csv).json()["inserted"] == 1
    assert _import_csv(client, cid, csv, bank_account="512100").json()["inserted"] == 1
    assert _import_csv(client, cid, csv, bank_account="606000").status_code == 422
    state, txs = _transactions(client, cid, fy_id)
    second = next(t for t in txs if t["bank_account"] == "512100")
    res = client.post(f"/api/companies/{cid}/banking/transactions/{second['id']}/book?fiscal_year_id={fy_id}&target_account=606000")
    assert res.status_code == 200, res.text
    assert balances(client, cid, fy_id) == {"512100": -40.0, "606000": 40.0}
    accounts = {a["account_num"]: a for a in _transactions(client, cid, fy_id)[0]["bank_accounts"]}
    assert accounts["512100"]["solde_comptable"] == -40.0 and accounts["512000"]["mouvements_en_suspens_count"] == 1


# --- FEC ---
def test_same_fec_twice_does_not_double_the_accounts(client, dossier):
    cid, fy_id = dossier
    first = _fec(("AC", "12", "20250310", "606000", 100.0, "F1"), ("AC", "12", "20250310", "512000", -100.0, "F1"))
    assert _import_fec(client, cid, fy_id, first).json()["imported_entries"] == 1
    again = _import_fec(client, cid, fy_id, first)
    assert again.status_code == 409 and "déjà importé" in again.json()["detail"]
    # Un FEC plus complet n'ajoute que ce qui manque, même si un numéro différent porte les mêmes montants
    longer = _fec(
        ("AC", "12", "20250310", "606000", 100.0, "F1"), ("AC", "12", "20250310", "512000", -100.0, "F1"),
        ("AC", "13", "20250310", "606000", 100.0, "F1"), ("AC", "13", "20250310", "512000", -100.0, "F1"),
    )
    res = _import_fec(client, cid, fy_id, longer).json()
    assert (res["imported_entries"], res["already_present"]) == (1, 1)
    assert balances(client, cid, fy_id)["606000"] == 200.0


def test_old_import_is_recognised_by_its_accounts(client, dossier):
    """Une reprise faite avant la conservation du numéro d'origine est reconnue par son contenu, comptes compris."""
    cid, fy_id = dossier
    assert _import_fec(client, cid, fy_id, _fec(
        ("AC", "1", "20250310", "606000", 100.0, "F1"), ("AC", "1", "20250310", "512000", -100.0, "F1"),
    )).status_code == 200
    with SessionLocal() as db:
        db.query(JournalEntry).filter(JournalEntry.fiscal_year_id == fy_id).update({"origin_num": ""})
        db.commit()
    res = _import_fec(client, cid, fy_id, _fec(
        ("AC", "1", "20250310", "606000", 100.0, "F1"), ("AC", "1", "20250310", "512000", -100.0, "F1"),
        ("AC", "2", "20250310", "613000", 100.0, "F1"), ("AC", "2", "20250310", "512000", -100.0, "F1"),
    )).json()
    assert (res["imported_entries"], res["already_present"]) == (1, 1)
    assert balances(client, cid, fy_id)["613000"] == 100.0


def test_fec_keeps_original_number_and_validation(client, dossier):
    cid, fy_id = dossier
    raw = _fec(
        ("AC", "A-77", "20250310", "606000", 100.0, "F1", "20250331"), ("AC", "A-77", "20250310", "512000", -100.0, "F1", "20250331"),
        ("AC", "A-78", "20250311", "606000", 50.0, "F2"), ("AC", "A-78", "20250311", "512000", -50.0, "F2"),
    )
    res = _import_fec(client, cid, fy_id, raw, keep_validated="true").json()
    assert (res["imported_entries"], res["validated_entries"]) == (2, 1)
    by_num = {e["origin_num"]: e for e in _entries(client, cid, fy_id)}
    assert (by_num["A-77"]["status"], by_num["A-77"]["origin_valid_date"]) == ("VALIDE", "2025-03-31")
    assert (by_num["A-78"]["status"], by_num["A-78"]["origin_valid_date"]) == ("OUVERTE", None)


def test_79_accounts_are_kept_before_2025(client):
    company = new_company(client, initial_millesime=2024)
    cid, fy_2024 = company["id"], company["fiscal_years"][0]["id"]
    fy_2025 = client.post(
        f"/api/companies/{cid}/fiscal-years",
        json={"label": "Exercice 2025", "millesime": 2025, "start_date": "2025-01-01", "end_date": "2025-12-31"},
    ).json()["id"]
    old = _import_fec(client, cid, fy_2024, _fec(("OD", "1", "20240310", "791000", -80.0, "T"), ("OD", "1", "20240310", "512000", 80.0, "T")))
    assert old.status_code == 200, old.text
    assert balances(client, cid, fy_2024) == {"791000": -80.0, "512000": 80.0}
    new = _import_fec(client, cid, fy_2025, _fec(("OD", "1", "20250310", "791000", -80.0, "T"), ("OD", "1", "20250310", "512000", 80.0, "T"))).json()
    assert new["accounts_79_remapped"] == 1 and new["skipped_entries"] == 0
    assert balances(client, cid, fy_2025)["708000"] == -80.0


def test_fec_problems_are_explained(client, dossier):
    cid, fy_id = dossier
    bad_date = _import_fec(client, cid, fy_id, _fec(("OD", "1", "20251340", "606000", 80.0, "T"), ("OD", "1", "20250310", "512000", -80.0, "T")))
    assert bad_date.status_code == 400 and "ligne 2" in bad_date.json()["detail"]
    unbalanced = _import_fec(client, cid, fy_id, _fec(("OD", "5", "20250310", "606000", 80.0, "T"), ("OD", "5", "20250310", "512000", -70.0, "T"))).json()
    assert unbalanced["skipped_entries"] == 1 and "déséquilibrée" in unbalanced["skipped_details"][0]["reason"]


# --- Factures ---
def _quote(client, cid, fy_id, number, party):
    res = client.post(
        f"/api/companies/{cid}/v3/crm/documents",
        json={"fiscal_year_id": fy_id, "third_party_id": party, "doc_type": "DEVIS", "doc_number": number, "issue_date": "2025-03-01",
              "due_date": "2025-04-01", "description": "Mission", "amount_ht": 1000.0},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def test_invoices_form_a_gapless_series_and_credit_notes_are_booked(client, dossier):
    cid, fy_id = dossier
    party = client.post(f"/api/companies/{cid}/v3/crm/third-parties", json={"code_aux": "C1", "name": "Dupont", "address": "2 rue du Port", "postal_code": "69002", "city": "Lyon"}).json()["id"]
    quotes = [_quote(client, cid, fy_id, n, party) for n in ("DEV-2025-040", "DEV-2025-007")]
    base = f"/api/companies/{cid}/v3/crm/documents"
    invoices = [client.post(f"{base}/{q}/convert").json() for q in quotes]
    assert [i["doc_number"][-4:] for i in invoices] == ["0001", "0002"]
    assert client.post(f"{base}/{quotes[0]}/convert").status_code == 400  # un devis, une facture

    credit = client.post(f"{base}/{invoices[0]['invoice_id']}/credit-note")
    assert credit.status_code == 200, credit.text
    assert credit.json()["doc_number"].startswith("AV-") and credit.json()["doc_number"].endswith("0001")
    assert client.post(f"{base}/{invoices[0]['invoice_id']}/credit-note").status_code == 400
    soldes = balances(client, cid, fy_id)
    assert (soldes["411000"], soldes["706000"], soldes["445710"]) == (1200.0, -1000.0, -200.0)  # il reste la seconde facture
    letters = {e["piece_ref"]: next(l["ecriture_let"] for l in e["lines"] if l["account_num"] == "411000") for e in _entries(client, cid, fy_id)}
    assert letters[invoices[0]["doc_number"]] == letters[credit.json()["doc_number"]] != ""
    assert letters[invoices[1]["doc_number"]] == ""


# --- Lettrage ---
def _pair(client, cid, fy_id, amount, party, day="2025-03-10"):
    sale = post_entry(client, cid, fy_id, day, [("411000", amount, party), ("706000", -amount)])
    cash = post_entry(client, cid, fy_id, day, [("512000", amount), ("411000", -amount, party)])
    return [next(l["id"] for l in e["lines"] if l["account_num"] == "411000") for e in (sale, cash)]


def _letters(client, cid, fy_id):
    return {l["id"]: l["ecriture_let"] for e in _entries(client, cid, fy_id) for l in e["lines"] if l["account_num"] == "411000"}


def test_unlettering_one_group_leaves_the_others(client, dossier):
    cid, fy_id = dossier
    auto = f"/api/companies/{cid}/v3/auto-lettrage?fiscal_year_id={fy_id}"
    first = _pair(client, cid, fy_id, 100.0, "A")
    assert client.post(auto).json()["matched_pairs"] == 1
    second = _pair(client, cid, fy_id, 200.0, "B")
    assert client.post(auto).json()["matched_pairs"] == 1
    letters = _letters(client, cid, fy_id)
    assert letters[first[0]] == letters[first[1]] != letters[second[0]] == letters[second[1]]
    assert client.post(f"/api/companies/{cid}/unlettrage", json={"line_ids": [first[0]]}).json()["unmatched_lines"] == 2
    letters = _letters(client, cid, fy_id)
    assert letters[first[0]] == letters[first[1]] == "" and letters[second[0]] != ""


def test_old_shared_codes_are_undone_one_group_at_a_time(client, dossier):
    from app.database import SessionLocal
    from app.models import EntryLine

    cid, fy_id = dossier
    first, second = _pair(client, cid, fy_id, 100.0, "A"), _pair(client, cid, fy_id, 200.0, "B")
    with SessionLocal() as db:  # état laissé par l'ancien lettrage automatique
        db.query(EntryLine).filter(EntryLine.id.in_(first + second)).update({"ecriture_let": "A001"})
        db.commit()
    url = f"/api/companies/{cid}/unlettrage"
    assert client.post(url, json={"letter_code": "A001"}).status_code == 400
    assert client.post(url, json={"line_ids": [second[1]]}).json()["unmatched_lines"] == 2
    letters = _letters(client, cid, fy_id)
    assert letters[first[0]] == "A001" and letters[second[0]] == ""


def test_lettering_rules(client, dossier):
    cid, fy_id = dossier
    a, b = _pair(client, cid, fy_id, 100.0, "A"), _pair(client, cid, fy_id, 100.0, "B")
    url = f"/api/companies/{cid}/lettrage"
    assert client.post(url, json={"line_ids": [a[0], b[1]]}).status_code == 400  # deux clients différents
    assert client.post(url, json={"line_ids": a}).status_code == 200
    assert client.post(url, json={"line_ids": a}).status_code == 400  # déjà lettrées
    assert client.post(f"/api/companies/{cid}/fiscal-years/{fy_id}/close").status_code == 200
    assert client.post(url, json={"line_ids": b}).status_code == 400
    assert client.post(f"/api/companies/{cid}/unlettrage", json={"line_ids": [a[0]]}).status_code == 400
    assert client.post(f"/api/companies/{cid}/v3/auto-lettrage?fiscal_year_id={fy_id}").status_code == 400
