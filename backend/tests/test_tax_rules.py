"""Règles fiscales, vérifiées sur les valeurs et les exemples de l'administration (sources dans tax_rules.py)."""
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.tax_rules import corporate_tax, cvae, social_contribution, sponsorship_reduction, year_share

from helpers import new_company, post_entry

YEAR = {"turnover": 1_000_000, "share": 1.0, "small_owner": True}


def test_length_of_a_financial_year():
    assert year_share(date(2025, 1, 1), date(2025, 12, 31)) == 1
    assert year_share(date(2025, 1, 1), date(2025, 7, 15)) == pytest.approx(6.5 / 12)
    assert year_share(date(2025, 7, 1), date(2026, 12, 31)) == 1.5


def test_reduced_rate_of_corporate_tax():
    assert corporate_tax(100_000, 2025, **YEAR)["total_is"] == 20_750
    assert corporate_tax(100_000, 2025, **{**YEAR, "small_owner": False})["total_is"] == 25_000
    assert corporate_tax(100_000, 2025, **{**YEAR, "turnover": 10_000_000})["reduced_rate_applies"]
    assert corporate_tax(100_000, 2025, **{**YEAR, "turnover": 10_000_001})["total_is"] == 25_000
    # Exemple du BOFiP : du 1er janvier au 15 septembre, plafond de 30 104 €
    short = year_share(date(2025, 1, 1), date(2025, 9, 15))
    assert int(corporate_tax(100_000, 2025, turnover=500_000, share=short, small_owner=True)["tranche_reduite_15"]) == 30_104
    # 6 M€ en six mois valent 12 M€ par an
    assert not corporate_tax(100_000, 2025, turnover=6_000_000, share=0.5, small_owner=True)["reduced_rate_applies"]


def test_social_contribution():
    assert social_contribution(1_000_000, turnover=5_000_000, share=1, small_owner=True) == 0
    assert social_contribution(1_000_000, turnover=5_000_000, share=1, small_owner=False) == round(0.033 * 237_000, 2)
    assert social_contribution(1_000_000, turnover=4_000_000, share=0.5, small_owner=True) == round(0.033 * (1_000_000 - 381_500), 2)


@pytest.mark.parametrize("millesime, turnover, rate", [
    (2025, 499_999, 0), (2025, 3_000_000, 0.06), (2025, 10_000_000, 0.18), (2025, 60_000_000, 0.19), (2026, 3_000_000, 0.09), (2026, 60_000_000, 0.28),
    (2027, 60_000_000, 0.28), (2028, 60_000_000, 0.19), (2029, 60_000_000, 0.09), (2030, 60_000_000, 0),
])
def test_rate_of_cvae(millesime, turnover, rate):
    assert cvae(100_000, millesime, turnover=turnover, share=1)["rate"] == rate


def test_cvae_due():
    # 2026 : 0,094 % × 1 000 000 / 2 500 000 = 0,04 % ; 1 000 000 × 0,04 % = 400 €, moins 188 €
    assert cvae(1_000_000, 2026, turnover=1_500_000, share=1)["net"] == 212
    assert cvae(600_000, 2026, turnover=1_500_000, share=1)["net"] == 0  # 240 - 188 = 52 €, sous le seuil de 63 €
    assert cvae(1_000_000, 2025, turnover=2_500_000, share=1)["total"] == round(500 * 1.474, 2)
    # 400 000 € sur huit mois valent 600 000 € par an : l'entreprise n'est plus sous le seuil
    assert cvae(10_000_000, 2026, turnover=5_000_000, share=0.5)["gross"] == round(4_250_000 * 0.0026, 2)


def test_sponsorship():
    assert sponsorship_reduction(30_000, 1_000_000) == 12_000
    assert sponsorship_reduction(3_000_000, 1_000_000_000) == 1_600_000


def test_the_capital_condition_changes_every_screen():
    with TestClient(app) as client:
        company = new_company(client)
        cid, fy = company["id"], company["fiscal_years"][0]["id"]
        post_entry(client, cid, fy, "2025-06-30", [("411000", 100_000.0, "C1"), ("706000", -100_000.0)])
        for allowed, due in ((True, 20_750), (False, 25_000)):
            assert client.put(f"/api/companies/{cid}", json={"reduced_rate_capital": allowed}).status_code == 200
            forms = client.get(f"/api/companies/{cid}/tax-forms?fiscal_year_id={fy}").json()
            assert forms["is_calc"]["total_is"] == due


def test_the_known_pillow_flaw_stays_out_of_reach():
    """GHSA-rr9w-vmjp-9cg9 n'a pas de correctif publié : elle n'est atteinte que par ImageMath, que rien n'utilise ici."""
    root = Path(__file__).resolve().parents[1]
    assert not [p.name for p in (root / "app").rglob("*.py") if "ImageMath" in p.read_text(encoding="utf-8")]
