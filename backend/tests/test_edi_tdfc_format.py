"""Remplissage automatique et fichier EDI-TDFC : règles des notices DGFiP 2026 et du cahier des charges (volume IV)."""
import re
from datetime import date

import pytest

from app.cerfa_editions import OFFICIAL_EDITIONS
from app.millesime_schemas import build_default_tables_schema
from app.services.edi import tdfc_format as tdfc
from app.services.liasse import LiasseBuilderService

REGIMES = [("REEL_NORMAL", "IS"), ("REEL_SIMPLIFIE", "IS"), ("REEL_NORMAL", "IR"), ("REEL_SIMPLIFIE", "IR"),
           ("BNC", "IR"), ("SCI", "IR"), ("SCI", "IS")]


def _balance(**amounts: float) -> list:
    """Balance équilibrée par la banque ; un montant positif est débiteur."""
    rows = {k[1:]: v for k, v in amounts.items()}
    rows["512000"] = -sum(rows.values())
    return [{"account_num": a, "debit": max(v, 0.0), "credit": max(-v, 0.0)} for a, v in rows.items()]


def _build(regime: str, tax: str, balance: list, year: int = 2025, **kwargs):
    pivot, report = LiasseBuilderService().build_with_report(
        balance, year, regime, tax, period_start=date(year, 1, 1), period_end=date(year, 12, 31), **kwargs)
    values = {f["form_code"]: {z["zone_code"]: z["effective_value"] for z in f["fields"]} for f in report["forms_ui"]}
    return pivot, values


def _codes(pivot) -> dict:
    out = tdfc.declaration(pivot, pivot.metadata["form_edition"])
    return {(e.form, e.code): e.value for e in out.entries}


def _segments(pivot, rof: str) -> list:
    out = tdfc.declaration(pivot, pivot.metadata["form_edition"])
    segments = []
    for e in tdfc.identification(pivot, rof) + out.entries:
        segments.append("IND++" + tdfc.ind_key(e.form, 2026, e.code, e.segment, e.data_index))
        segments += [s.strip("'") for s in re.split(r"'\n", e.value)]
    return segments


SALES = _balance(_101000=-1000, _218300=5000, _281830=-1500, _706000=-40000, _641000=9000, _606100=2000, _661000=300)
LOSS = _balance(_101000=-1000, _706000=-4000, _641000=9000)


@pytest.mark.parametrize("regime, tax", REGIMES)
@pytest.mark.parametrize("balance", [SALES, LOSS, _balance(_101000=-1000)], ids=["benefice", "perte", "sans activite"])
def test_every_regime_passes_the_dgfip_controls(regime, tax, balance):
    pivot, _ = _build(regime, tax, balance)
    rof = tdfc.fiscal_profile(regime, tax)[3] + "1"
    segments = _segments(pivot, rof)
    assert tdfc.check_tdfc_segments(segments) == []
    # Un montant n'a jamais de signe : le statut 65 le porte
    assert not [s for s in segments if s.startswith("MOA") and "-" in s]


def test_every_box_has_an_official_code():
    spec, schema = tdfc.edi_zones(), build_default_tables_schema()
    for form, fields in ((f, s["fields"]) for f, s in schema.items()):
        for field in fields:
            zone = field["zone_code"]
            if field.get("internal") or zone in ("DENOM", "SIREN", "ROF") or field["type"] == "TEXT":
                continue
            known = zone in spec["zones"].get(form, {}) or "*" in spec["not_sent"].get(form, {})
            assert known or (form, zone) in {
                ("2065-SD", "315"), ("2065-SD", "320"), ("2065-bis-SD", "I1"), ("2065-bis-SD", "I2"),
                ("2035-SD", "IMMO_BRUT"), ("2035-SD", "AMORT_CUM"), ("2035-SD", "AMORT_EXO"),
            }, f"{form} {zone}"
    for zones in spec["zones"].values():
        for target in zones.values():
            assert re.fullmatch(r"[A-Z]{2}", target["code"]) and set(target["editions"]) <= set(OFFICIAL_EDITIONS)


def test_amounts_and_keys():
    assert tdfc.moa(1234.5) == "MOA+ZZZ:1235'"
    assert tdfc.moa(-1234.4) == "MOA+ZZZ:1234:::65'"
    assert tdfc.moa(0) == "MOA+ZZZ:0:::62'"
    assert tdfc.ind_key("2033A", 2026, "AK", "MOA") == "2033A     2600000000AKMOA"
    with pytest.raises(ValueError):
        tdfc.ind_key("2033A", 2026, "AKK", "MOA")
    assert tdfc.escape("L'Atelier + Cie") == "L?'Atelier ?+ Cie"


@pytest.mark.parametrize("regime, form, row", [("REEL_SIMPLIFIE", "2033-A-SD", "028"), ("REEL_NORMAL", "2050-SD", "AT")])
def test_file_carries_the_net_column(regime, form, row):
    """Notice 2032 et 2033 : les colonnes 1 et 3 du bilan sont toujours remplies."""
    codes, zones = _codes(_build(regime, "IS", SALES)[0]), tdfc.edi_zones()["zones"][form]
    gross, net = ((zones[z]["form"], zones[z]["code"]) for z in (row, f"{row}_NET"))
    assert (codes[gross], codes[net]) == ("MOA+ZZZ:5000'", "MOA+ZZZ:3500'")


def test_missing_data_is_reported_not_declared_empty():
    pivot, _ = _build("REEL_NORMAL", "IS", SALES)
    out = tdfc.declaration(pivot, 2026)
    assert not [e for e in out.entries if e.form == "2065BIS"]
    assert any(w.startswith("2065-bis-SD") for w in out.warnings)


def test_tax_reference_follows_the_regime():
    pivot, _ = _build("REEL_SIMPLIFIE", "IR", SALES)
    assert tdfc.choose_rof(pivot, ["IS1", "BIC2"]) == ("BIC2", None)
    rof, warning = tdfc.choose_rof(pivot, ["IS1"])
    assert rof == "BIC1" and "IS1" in warning


def test_sales_in_france_are_the_total_less_exports():
    _, values = _build("REEL_NORMAL", "IS", SALES, zone_overrides={"2052-SD": {"FH": 10000}})
    v = values["2052-SD"]
    assert (v["FG"], v["FH"], v["FI"]) == (30000, 10000, 40000)
    assert v["FJ"] + v["FK"] == v["FL"] == 40000


def test_owner_pay_is_added_back_for_income_tax_only():
    """Notice 2032, lignes FY et WB : la rémunération de l'exploitant passée en charge est réintégrée."""
    balance = _balance(_706000=-40000, _644000=12000, _606100=8000)
    _, rs = _build("REEL_SIMPLIFIE", "IR", balance)
    assert rs["2033-B-SD"]["316"] == 12000 and rs["2033-B-SD"]["370"] == rs["2031-SD"]["310"] == 32000
    _, rn = _build("REEL_NORMAL", "IR", balance)
    assert rn["2058-A-SD"]["WB"] == 12000 and rn["2058-A-SD"]["XN"] == rn["2031-SD"]["310"] == 32000
    _, corporate = _build("REEL_NORMAL", "IS", balance)
    assert corporate["2058-A-SD"]["WB"] == 0


def test_loss_carry_forward_tables_are_for_corporate_tax():
    assert _build("REEL_SIMPLIFIE", "IR", LOSS)[1]["2033-D-SD"]["860"] == 0
    assert _build("REEL_SIMPLIFIE", "IS", LOSS)[1]["2033-D-SD"]["860"] == 5000
    assert _build("REEL_NORMAL", "IR", LOSS)[1]["2058-B-SD"]["YJ"] == 0
    assert _build("REEL_NORMAL", "IS", LOSS)[1]["2058-B-SD"]["YJ"] == 5000


def test_salaries_of_the_2065_bis_are_for_the_simplified_regime():
    assert _build("REEL_SIMPLIFIE", "IS", SALES)[1]["2065-bis-SD"]["H2"] == 9000
    assert _build("REEL_NORMAL", "IS", SALES)[1]["2065-bis-SD"]["H2"] == 0


@pytest.mark.parametrize("regime, form, z", [
    ("REEL_SIMPLIFIE", "2033-E-SD", dict(rents="310", other="148", gains="115", losses="150", services="125")),
    ("REEL_NORMAL", "2059-E-SD", dict(rents="OS", other="OW", gains="OH", losses="OY", services="OR")),
])
def test_added_value_follows_the_notice(regime, form, z):
    base = dict(_706000=-90000, _613200=12000, _651000=700, _654000=300, _616000=500)
    v = _build(regime, "IS", _balance(**base, _757000=-4000, _657000=1000))[1][form]
    # Un loyer de plus de six mois n'est pas déductible ; les comptes 651 à 658 vont aux autres charges, sauf 655
    assert (v[z["rents"]], v[z["other"]], v[z["services"]]) == (0, 1000, 500)
    assert (v[z["gains"]], v[z["losses"]]) == (3000, 0)
    v = _build(regime, "IS", _balance(**base, _757000=-1000, _657000=4000))[1][form]
    assert (v[z["gains"]], v[z["losses"]]) == (0, 3000)


def test_rebilled_costs_exist_until_the_2025_edition():
    balance = _balance(_706000=-90000)
    override = {"2059-E-SD": {"OT": 1500, "OI": 500}}
    v = _build("REEL_NORMAL", "IS", balance, year=2024, zone_overrides=override)[1]["2059-E-SD"]
    assert (v["OX"], v["OM"], v["OG"]) == (91500, 500, 92000)


def test_professional_expenses_go_to_their_line():
    """Notice 2035 : fournitures de bureau et réceptions aux frais divers, aucune provision déduite, aucun débours supposé."""
    v = _build("BNC", "IR", _balance(
        _706000=-50000, _606100=400, _606400=150, _625100=300, _625700=200, _681100=1000, _681700=5000, _781700=-700, _467000=900))[1]
    a, b = v["2035-A-SD"], v["2035-B-SD"]
    assert (a["BH"], a["BJ"], a["BM"]) == (400, 300, 350)
    assert (a["AB"], a["AF"], b["CH"], v["2035-SD"]["AMORT_EXO"]) == (0, 0, 1000, 1000)
    assert b["CP"] == 50000 - 400 - 150 - 300 - 200 - 1000


def test_property_company_expenses_go_to_their_line():
    """Notice 2072-S : téléphone et banque sont dans le forfait de 20 €, la copropriété a sa ligne."""
    v = _build("SCI", "IR", _balance(
        _706000=-20000, _614000=1200, _622000=900, _626000=80, _627000=60, _627200=250, _661000=3000, _616000=400, _635120=1500,
    ), adjustments={"forfait_gestion_sci": 20.0})[1]["2072-S-A1-SD"]
    assert (v["AR6"], v["AR7"], v["AR10"], v["AR13"], v["AR17"]) == (900, 20, 0, 1200, 3250)
    assert v["AR23"] == 20000 - 900 - 20 - 400 - 1500 - 1200 - 3250
