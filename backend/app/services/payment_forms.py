"""
Cases des imprimés de TVA (3310-CA3-SD, 3517-S-SD) et du relevé de solde d'IS (2572-SD).

Chaque ligne est arrondie à l'euro, puis les totaux sont calculés sur les lignes arrondies, comme l'imprimé le demande :
le total écrit est toujours la somme des lignes écrites. L'écran et le PDF lisent les mêmes cases.
"""
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional

from .tva import vat_is_annual

CA3, CA12, IS_BALANCE = "3310-CA3-SD", "3517-S-SD", "2572-SD"

# Ligne de la CA12 par ligne de la CA3 ; les taux particuliers (DOM, Corse, presse) y sont regroupés ligne 09
_CA12_LINES = {"08": "5A", "09": "06", "9B": "6C", "10": "07", "11": "08", "13": "10"}
_CA12_LABELS = {
    "5A": "Taux normal 20 %", "06": "Taux réduit 5,5 %", "6C": "Taux réduit 10 %", "07": "DOM, taux normal 8,5 %",
    "08": "DOM, taux réduit 2,1 %", "09": "Opérations imposables à un taux particulier", "10": "Anciens taux",
    "AC": "Achats auprès d'un assujetti non établi en France", "11": "Cessions d'immobilisations",
}


def euros(value: float) -> int:
    """Euro le plus proche ; 0,50 compte pour 1."""
    amount = Decimal(str(round(abs(value or 0.0), 2))).quantize(Decimal(1), ROUND_HALF_UP)
    return int(amount) if (value or 0.0) >= 0 else -int(amount)


# Codes EDI des cases : cahier des charges EDI-TVA 2027, volume 3, dictionnaires 3310CA3 (V4) et 3517SCA12 (V6 du 21/12/2026),
# les mêmes que dans les versions 2026. Toutes ces données sont des montants (MOA).
CA3_EDI = {
    "A1": "CA", "B2": "CC", "E2": "DB", "08:B": "FP", "08:T": "GP", "09:B": "FB", "09:T": "GB", "9B:B": "FR", "9B:T": "GR",
    "10:B": "FM", "10:T": "GM", "11:B": "FN", "11:T": "GN", "T1:B": "BQ", "T1:T": "CQ", "T2:B": "BP", "T2:T": "CP", "TC:B": "NN",
    "TC:T": "NP", "T4:B": "BF", "T4:T": "MC", "T5:B": "BE", "T5:T": "MA", "T6:B": "MF", "T6:T": "ME", "13:B": "FC", "13:T": "GC",
    "16": "GH", "17": "GJ", "19": "HA", "20": "HB", "22": "HD", "23": "HG", "25": "JA", "27": "JC", "TD": "KA", "28": "ND", "32": "KE",
}
CA12_EDI = {
    "03": "EC", "5A:B": "EW", "5A:T": "FW", "06:B": "EF", "06:T": "FF", "6C:B": "GF", "6C:T": "GH", "07:B": "EU", "07:T": "FU",
    "08:B": "EV", "08:T": "FV", "09:B": "EJ", "09:T": "FJ", "10:B": "EG", "10:T": "FG", "AC:B": "EH", "AC:T": "EZ", "11:B": "EL",
    "11:T": "FL", "16": "FR", "19": "GC", "20": "HA", "22": "HC", "23": "JA", "24": "KA", "26": "KD", "28": "LA", "29": "LB",
    "ACOMPTE1": "MD", "ACOMPTE2": "MF", "TOT1": "MM", "30": "MA", "33": "NA", "34": "NB", "35": "NC", "49": "RA", "51": "RC",
    "54": "SA", "56": "SC", "57": "VA",
}


def _line(code: str, label: str, amount: int, base: Optional[int] = None) -> dict:
    return {"code": code, "label": label, "amount": amount, **({} if base is None else {"base": base})}


def _period_cells(vat: dict, short_year: bool) -> Dict[str, str]:
    cells = {}
    for n, day in ((1, vat["start_date"]), (2, vat["end_date"])):
        cells.update({f"@DAY{n}": f"{day.day:02d}", f"@MONTH{n}": f"{day.month:02d}", f"@YEAR{n}": str(day.year)[2 if short_year else 0:]})
    return cells


def ca3_form(vat: dict) -> dict:
    taxable = [r for r in vat["by_rate"] if r["rate"] > 0]
    cells: Dict[str, Any] = {
        "A1": euros(sum(r["base_ht"] for r in taxable) - vat["intra_base"]),
        "B2": euros(vat["intra_base"]),
        "E2": euros(sum(r["base_ht"] for r in vat["by_rate"] if r["rate"] == 0)),
        "17": euros(vat["intra_tva"]),
        "19": euros(vat["tva_deductible_immo"]), "20": euros(vat["tva_deductible_abs"]), "22": euros(vat["credit_reporte"]),
    }
    taxed: Dict[str, dict] = {}
    for r in taxable:
        slot = taxed.setdefault(r["ca3_line"], {"label": r["ca3_label"], "base": 0.0, "tax": 0.0})
        slot["base"] += r["base_ht"]
        slot["tax"] += r["tva_comptabilisee"]
    for code, slot in taxed.items():
        cells[f"{code}:B"], cells[f"{code}:T"] = euros(slot["base"]), euros(slot["tax"])
    cells["16"] = sum(cells[f"{code}:T"] for code in taxed)
    cells["23"] = cells["19"] + cells["20"] + cells["22"]
    net = cells["16"] - cells["23"]
    cells["TD"] = cells["28"] = cells["32"] = max(0, net)
    cells["25"] = cells["27"] = max(0, -net)

    lines = [_line("A1", "Ventes, prestations de services (base hors taxe)", cells["A1"])]
    if cells["B2"]:
        lines.append(_line("B2", "Acquisitions intracommunautaires (base hors taxe)", cells["B2"]))
    if cells["E2"]:
        lines.append(_line("E2", "Autres opérations non imposables (base hors taxe)", cells["E2"]))
    lines += [_line(code, slot["label"], cells[f"{code}:T"], cells[f"{code}:B"]) for code, slot in taxed.items()]
    lines.append(_line("16", "Total de la TVA brute due", cells["16"]))
    if cells["17"]:
        lines.append(_line("17", "Dont TVA sur acquisitions intracommunautaires", cells["17"]))
    lines += [
        _line("19", "TVA déductible : biens constituant des immobilisations", cells["19"]),
        _line("20", "TVA déductible : autres biens et services", cells["20"]),
        _line("22", "Report du crédit de la précédente déclaration", cells["22"]),
        _line("23", "Total TVA déductible", cells["23"]),
        _line("25", "Crédit de TVA (ligne 23 – ligne 16)", cells["25"]),
        _line("TD", "TVA due (ligne 16 – ligne 23)", cells["TD"]),
        _line("27", "Crédit de TVA à reporter", cells["27"]),
        _line("28", "TVA nette due", cells["28"]),
        _line("32", "Total à payer", cells["32"]),
    ]
    empty = not any(v for v in cells.values())
    return {"code": CA3, "lines": lines, "cells": {**cells, **_period_cells(vat, False), "@NEANT": "X" if empty else ""},
            "to_pay": cells["32"], "credit": cells["27"]}


def ca12_form(vat: dict) -> dict:
    taxed: Dict[str, List[float]] = {}

    def add(code: str, base: float, tax: float) -> None:
        slot = taxed.setdefault(code, [0.0, 0.0])
        slot[0] += base
        slot[1] += tax

    # Achats autoliquidés et cessions d'immobilisations ont leur propre ligne, hors des lignes par taux
    for r in vat["by_rate"]:
        if r["rate"] > 0:
            sold_tax = round(r["disposals_base"] * r["rate"] / 100, 2)
            add(_CA12_LINES.get(r["ca3_line"], "09"), r["base_ht"] - r["intra_base"] - r["disposals_base"],
                r["tva_comptabilisee"] - r["intra_tva"] - sold_tax)
            add("AC", r["intra_base"], r["intra_tva"])
            add("11", r["disposals_base"], sold_tax)
    cells: Dict[str, Any] = {
        "03": euros(sum(r["base_ht"] for r in vat["by_rate"] if r["rate"] == 0)),
        "20": euros(vat["tva_deductible_abs"]), "23": euros(vat["tva_deductible_immo"]), "24": euros(vat["credit_reporte"]),
    }
    # Deux acomptes, en juillet et en décembre. Un solde négatif (acompte remboursé) se retranche de l'autre.
    july, december = euros(vat["acompte_juillet"]["amount"]), euros(vat["acompte_decembre"]["amount"])
    if min(july, december) < 0:
        july, december = (max(0, july + december), 0) if july > december else (0, max(0, july + december))
    cells["ACOMPTE1"], cells["ACOMPTE2"] = july, december
    cells["30"] = cells["TOT1"] = july + december
    shown = [code for code in _CA12_LABELS if any(euros(v) for v in taxed.get(code, ()))]
    for code in shown:
        cells[f"{code}:B"], cells[f"{code}:T"] = euros(taxed[code][0]), euros(taxed[code][1])
    cells["16"] = cells["19"] = sum(cells[f"{code}:T"] for code in shown)
    cells["22"] = cells["20"]
    cells["26"] = cells["22"] + cells["23"] + cells["24"]
    net = cells["19"] - cells["26"]
    cells["28"], cells["29"] = max(0, net), max(0, -net)
    cells["33"] = cells["54"] = cells["56"] = max(0, cells["28"] - cells["30"])
    cells["34"] = max(0, cells["30"] - cells["28"])
    cells["35"] = cells["49"] = cells["51"] = cells["29"] + cells["34"]
    cells["57"] = max(0, cells["16"] - cells.get("11:T", 0) - cells["22"])

    lines = [_line("03", "Autres opérations non imposables (base hors taxe)", cells["03"])] if cells["03"] else []
    lines += [_line(code, _CA12_LABELS[code], cells[f"{code}:T"], cells[f"{code}:B"]) for code in shown]
    lines += [
        _line("16", "Total de la taxe due", cells["16"]),
        _line("20", "TVA déductible sur autres biens et services", cells["20"]),
        _line("23", "TVA déductible sur immobilisations", cells["23"]),
        _line("24", "Crédit antérieur non imputé et non remboursé", cells["24"]),
        _line("26", "Total de la TVA déductible", cells["26"]),
        _line("28", "TVA due (ligne 19 – ligne 26)", cells["28"]),
        _line("29", "Crédit (ligne 26 – ligne 19)", cells["29"]),
        _line("30", "Acomptes payés (compte 44581)", cells["30"]),
        _line("33", "Solde dû", cells["33"]),
        _line("35", "Solde excédentaire", cells["35"]),
        _line("56", "Total à payer", cells["56"]),
        _line("57", "Base de calcul des acomptes de l'exercice suivant", cells["57"]),
    ]
    empty = not any(v for v in cells.values())
    years = {"@JULY": str(vat["acompte_juillet"]["year"]) if july else "", "@DECEMBER": str(vat["acompte_decembre"]["year"]) if december else ""}
    return {"code": CA12, "lines": lines, "cells": {**cells, **years, **_period_cells(vat, True), "@NEANT": "X" if empty else ""},
            "to_pay": cells["56"], "credit": cells["51"]}


def vat_form(vat: dict) -> dict:
    """Cases et lignes de la déclaration du dossier, à partir du résultat de `compute_vat`."""
    return (ca12_form if vat_is_annual(vat["company"], vat["fiscal_year"]) else ca3_form)(vat)


# Lignes du 2572 renumérotées d'une édition à l'autre, mêmes noms que dans `scripts/build_tax_payment_forms.py`
_IS_AFTER_CREDITS = {2024: "II-C24", 2025: "II-C26", 2026: "II-C25"}


def corporate_tax_balance(
    *, edition: int, base_normal: float, tax_normal: float, base_reduced: float, tax_reduced: float,
    sponsorship: float, research: float, carry_back: float, instalments: float,
    social_base: float, social: float, large_company: Optional[dict] = None,
) -> dict:
    """
    Cases du 2572. Les créances de l'exercice y figurent pour leur montant total et ne s'imputent que dans la limite de l'impôt ;
    celle née d'un report en arrière (II-B12) est déclarée sans s'imputer sur l'exercice.
    """
    c: Dict[str, Any] = {
        "I-A01:B": euros(base_normal), "I-A01": euros(tax_normal), "I-A02:B": euros(base_reduced), "I-A02": euros(tax_reduced),
        "II-B01": euros(sponsorship), "II-B12": euros(carry_back), "II-B14": euros(research), "II-D01": euros(instalments),
        "III-A01:B": euros(social_base), "III-A01": euros(social), "III-A03": euros(social),
    }
    c["I-A05"] = c["APRES_A"] = c["I-A01"] + c["I-A02"]
    c["II-B22"] = c["II-B01"] + c["II-B14"]
    c["II-B23"] = c["APRES_C"] = max(0, c["I-A05"] - c["II-B22"])
    c["01"], c["06"] = max(0, c["APRES_C"] - c["II-D01"]), max(0, c["II-D01"] - c["APRES_C"])
    c["03"], c["A0"] = c["III-A03"], 0
    if large_company:
        due = euros(large_company["tax"])
        c.update({"V-A01": euros(large_company["turnover"]), "V-A02": euros(large_company["base"]), "V-A04": due, "V-A06": due, "A0": due,
                  "V-A03": f"{large_company['rate'] * 100:.1f} %".replace(".", ",")})
    c["05"], c["10"] = c["01"] + c["03"] + c["A0"], c["06"]
    c["11"], c["12"] = max(0, c["05"] - c["10"]), max(0, c["10"] - c["05"])

    def row(code: str, label: str, value: int) -> dict:
        return {"code": code, "label": label, "value": value}

    lines = [
        row("I-A01", f"IS au taux normal de 25 % (base {c['I-A01:B']:,} €)".replace(",", " "), c["I-A01"]),
        row("I-A02", f"IS au taux réduit de 15 % (base {c['I-A02:B']:,} €)".replace(",", " "), c["I-A02"]),
        row("I-A05", "Total IS brut", c["I-A05"]),
        row("II-B01", "Réduction d'impôt mécénat au titre de N", c["II-B01"]),
        row("II-B12", "Report en arrière de déficits au titre de N", c["II-B12"]),
        row("II-B14", "Crédit d'impôt recherche et innovation au titre de N", c["II-B14"]),
        row(_IS_AFTER_CREDITS[edition], "IS dû après imputation des créances", c["APRES_C"]),
        row("II-D01", "Acomptes versés, moins remboursements obtenus", c["II-D01"]),
        row("III-A03", "Contribution sociale sur l'IS (3,3 %)", c["III-A03"]),
    ]
    if large_company:
        lines.append(row("V-A06", "Contribution exceptionnelle sur les bénéfices des grandes entreprises", c["V-A06"]))
    lines += [
        row("01", "IS restant à payer", c["01"]), row("06", "Excédent d'IS constaté", c["06"]),
        row("11", "Montant à payer", c["11"]), row("12", "Montant total de l'excédent", c["12"]),
    ]
    totals = {
        "is_normal": c["I-A01"], "is_reduced": c["I-A02"], "is_brut": c["I-A05"], "credits": c["I-A05"] - c["APRES_C"],
        "instalments": c["II-D01"], "balance": c["11"] - c["12"],
    }
    return {"cells": c, "lines": lines, "totals": totals}
