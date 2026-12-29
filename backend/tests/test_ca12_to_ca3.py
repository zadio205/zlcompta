"""Passage automatique de la CA12 à la CA3 : c'est la date d'ouverture de l'exercice qui décide (LF 2025, art. 38 ; service-public A19171)."""
from datetime import date

import pytest

from app.database import SessionLocal
from app.models import Account, Company, EntryLine, FiscalYear, JournalEntry
from app.services.edi import compute_tva_declaration
from app.services.tax_calendar import tax_deadlines
from app.services.tva import default_period_code, quarter_codes, vat_regime
from app.services.vat_due import vat_due

C26, C27 = (date(2026, 1, 1), date(2026, 12, 31)), (date(2027, 1, 1), date(2027, 12, 31))


@pytest.fixture
def make():
    db = SessionLocal()

    def build(*years, regime="CA12"):
        company = Company(name="CA12 TEST", siren="732829320", siret="73282932000074", tva_intracom="FR44732829320", legal_form="SARL", postal_code="75001", tva_regime=regime)
        db.add(company)
        db.flush()
        for number in ("411000", "445710", "445660", "401000", "607000", "707000"):
            db.add(Account(company_id=company.id, number=number, label=number, account_class=int(number[0]), category="TIERS"))
        out = [FiscalYear(company_id=company.id, label=f"Exercice {b.year}", millesime=b.year, start_date=a, end_date=b) for a, b in years]
        db.add_all(out)
        db.flush()
        return db, company, out

    yield build
    db.rollback()
    db.close()


def sale(db, company, fy, day, ht, buy=False):
    vat = round(ht * 0.2, 2)
    n = db.query(JournalEntry).count() + 1
    entry = JournalEntry(company_id=company.id, fiscal_year_id=fy.id, journal_code="HA" if buy else "VE", journal_label="Journal", ecriture_num=f"X{n}", ecriture_date=day,
                         piece_ref=f"F{n}", piece_date=day, label="Facture", status="VALIDE")
    rows = [("607000", ht, 0), ("445660", vat, 0), ("401000", 0, ht + vat)] if buy else [("411000", ht + vat, 0), ("707000", 0, ht), ("445710", 0, vat)]
    entry.lines = [EntryLine(account_num=a, account_label=a, line_label="Facture", debit=d, credit=c) for a, d, c in rows]
    db.add(entry)
    db.flush()


def codes(result):
    return {p["code"]: p for p in result["points_a_regler"]}


def test_the_opening_date_decides(make):
    shifted = (date(2026, 10, 1), date(2027, 9, 30))
    _db, company, years = make(C26, C27, shifted, (date(2027, 10, 1), date(2028, 9, 30)), (date(2026, 12, 31), date(2027, 12, 30)))
    assert [vat_regime(company, y) for y in years] == ["CA12", "CA3_TRIMESTRIEL", "CA12", "CA3_TRIMESTRIEL", "CA12"]
    company.tva_regime = "CA12_MENSUEL"
    assert [vat_regime(company, y) for y in years[:2]] == ["CA12", "CA3_MENSUEL"]
    for other in ("CA3_MENSUEL", "CA3_TRIMESTRIEL", "FRANCHISE"):
        company.tva_regime = other
        assert {vat_regime(company, y) for y in years} == {other}


def test_late_year_stays_on_ca12_and_new_year_files_quarterly(make):
    db, company, (old, new) = make(C26, C27)
    sale(db, company, old, date(2026, 3, 10), 1000)
    sale(db, company, new, date(2027, 2, 10), 2000)
    today = date(2027, 6, 1)  # la CA12 de 2026 est déposée en retard
    late, quarter = vat_due(db, company.id, old.id, today=today), vat_due(db, company.id, new.id, today=today)
    assert (late["regime_tva"], late["formulaire"], late["a_payer"]) == ("CA12", "CA12 (3517-S-SD)", 200)
    assert (quarter["regime_tva"], quarter["formulaire"], quarter["au"], quarter["a_payer"]) == ("CA3_TRIMESTRIEL", "CA3 (3310-CA3-SD)", "2027-03-31", 400)
    assert default_period_code(company, new, today) == "T1"
    assert compute_tva_declaration(db, company.id, new.id, "T1")["form_code"] == "3310-CA3-SD"


def test_calendar_of_a_shifted_year(make):
    """Exercice d'août 2026 à juillet 2027 : CA12 et acompte de juillet jusqu'à la clôture, puis CA3 ; pas d'acompte en décembre 2027."""
    db, company, _ = make((date(2026, 8, 1), date(2027, 7, 31)))
    rows = [(r["code"], r["formulaire"], r["date"]) for r in tax_deadlines(db, company.id, date(2027, 4, 1), 390)["echeances"] if r["code"].startswith("TVA")]
    assert rows == [("TVA_ACOMPTE", "3514-SD", "2027-07-15"), ("TVA", "3310-CA3-SD", "2027-10-15"), ("TVA", "3517-S-SD (CA12)", "2027-10-31"),
                    ("TVA", "3310-CA3-SD", "2028-01-15"), ("TVA", "3310-CA3-SD", "2028-04-15")]


def test_monthly_threshold_is_said(make):
    db, company, (old, new) = make(C26, C27)
    sale(db, company, old, date(2026, 3, 10), 999_999)
    sale(db, company, new, date(2027, 2, 10), 100)
    assert "SEUIL_TRIMESTRIEL_DEPASSE" not in codes(vat_due(db, company.id, new.id, "T1", today=date(2027, 4, 2)))
    sale(db, company, old, date(2026, 3, 11), 1)
    assert "SEUIL_TRIMESTRIEL_DEPASSE" in codes(vat_due(db, company.id, new.id, "T1", today=date(2027, 4, 2)))
    company.tva_regime = "CA12_MENSUEL"
    monthly = vat_due(db, company.id, new.id, "2027-02", today=date(2027, 4, 2))
    assert monthly["regime_tva"] == "CA3_MENSUEL" and "SEUIL_TRIMESTRIEL_DEPASSE" not in codes(monthly)


def test_credit_of_the_last_ca12_is_said(make):
    db, company, (old, new) = make(C26, C27)
    sale(db, company, old, date(2026, 3, 10), 5000, buy=True)
    sale(db, company, new, date(2027, 2, 10), 2000)
    assert codes(vat_due(db, company.id, new.id, "T1", today=date(2027, 4, 2)))["CREDIT_CA12_NON_REPORTE"]["montant"] == 1000


def test_quarter_split_between_two_years(make):
    """Exercice de février à janvier : janvier 2028 est déclaré avec février et mars, tenus dans l'exercice suivant."""
    db, company, (first, second) = make((date(2027, 2, 1), date(2028, 1, 31)), (date(2028, 2, 1), date(2029, 1, 31)))
    assert quarter_codes(first) == ["T1", "T2", "T3", "T4", "2028-T1"]
    sale(db, company, first, date(2028, 1, 10), 1000)
    sale(db, company, second, date(2028, 2, 10), 2000)
    today = date(2028, 4, 2)
    january, rest = vat_due(db, company.id, first.id, "2028-T1", today=today), vat_due(db, company.id, second.id, "T1", today=today)
    assert (january["du"], january["au"], january["a_payer"], rest["a_payer"]) == ("2028-01-01", "2028-01-31", 200, 400)
    assert "01/02/2028 au 31/03/2028" in codes(january)["TRIMESTRE_SUR_DEUX_EXERCICES"]["libelle"]
    assert "01/01/2028 au 31/01/2028" in codes(rest)["TRIMESTRE_SUR_DEUX_EXERCICES"]["libelle"]
    # Premier trimestre après la CA12 : janvier 2027 appartient à la CA12, rien à ajouter
    assert "TRIMESTRE_SUR_DEUX_EXERCICES" not in codes(vat_due(db, company.id, first.id, "T1", today=today))
