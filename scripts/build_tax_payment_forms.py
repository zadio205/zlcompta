"""
Prépare les imprimés officiels de TVA (3310-CA3-SD, 3517-S-SD) et du solde d'IS (2572-SD), à relancer à chaque campagne.

Entrée : un dossier avec les PDF téléchargés sur impots.gouv.fr, nommés `{édition}_{formulaire}_{identifiant}.pdf`.
Sortie : `backend/app/cerfa_forms/impots-{édition}.pdf` (pages officielles, non modifiées) et `positions-impots-{édition}.json`.

    pip install pdfplumber
    python scripts/build_tax_payment_forms.py --source <dossier> --edition 2026
"""
import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

import pdfplumber
from pypdf import PdfReader, PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_cerfa_forms import OUT, Page  # noqa: E402

SOURCES: Dict[int, Dict[str, str]] = {
    2024: {"3310-CA3-SD": "3310-ca3-sd_4652", "3517-S-SD": "3517-s-sd_4719", "2572-SD": "2572-sd_4509"},
    2025: {"3310-CA3-SD": "3310-ca3-sd_4931", "3517-S-SD": "3517-s-sd_4911", "2572-SD": "2572-sd_4905"},
    2026: {"3310-CA3-SD": "3310-ca3-sd_5377", "3517-S-SD": "3517-s-sd_5291", "2572-SD": "2572-sd_5285"},
}
# Case de ZLCompta → code à quatre chiffres imprimé à gauche du montant. « :B » base hors taxe, « :T » taxe due.
CA3_TAXED = {"08": "0207", "09": "0105", "9B": "0151", "10": "0201", "11": "0100", "T1": "1120", "T2": "1110", "TC": "1090",
             "T4": "1050", "T5": "1040", "T6": "1010", "13": "0900"}
CA3_AMOUNTS = {"A1": "0979", "B2": "0031", "E2": "0033", "17": "0035", "19": "0703", "20": "0702", "22": "8001", "25": "0705",
               "TD": "8900", "27": "8003", "28": "8901", "32": "9992"}
CA12_TAXED = {"5A": "0207", "06": "0105", "6C": "0151", "07": "0201", "08": "0100", "09": "0950", "10": "0900", "AC": "0044",
              "11": "0970"}
CA12_AMOUNTS = {"03": "0033", "20": "0702", "23": "0703", "24": "0058", "28": "8900", "29": "0705", "30": "0018", "35": "0020",
                "51": "8003", "54": "8901", "56": "9992"}
CA12_LABELS = {"16": "TOTAL DE LA TAXE DUE", "19": "TOTAL DE LA TVA BRUTE DUE", "22": "TOTAL (lignes 20 + 21)",
               "26": "TOTAL DE LA TVA DÉDUCTIBLE", "33": "SOLDE DÛ si ligne 28", "34": "EXCÉDENT DE VERSEMENT : si ligne 30",
               "49": "Solde excédentaire (report", "57": "TVA [ligne 16"}
# Milieu de la colonne où s'écrit chaque total sans code
TOTAL_X = {"16": 545, "19": 545, "22": 525, "23": 550, "26": 525, "33": 525, "34": 525, "49": 270, "57": 525}
# Lignes du 2572 dont le numéro change d'une édition à l'autre
IS_ROWS: Dict[int, Dict[str, str]] = {
    2024: {"APRES_A": "II-A07", "APRES_C": "II-C24"},
    2025: {"APRES_A": "II-A07", "APRES_C": "II-C26"},
    2026: {"APRES_A": "II-A06", "APRES_C": "II-C25"},
}
IS_SAME = ["I-A01", "I-A02", "I-A05", "II-B01", "II-B12", "II-B14", "II-B22", "II-B23", "II-D01", "III-A01", "III-A03"]
IS_LARGE = ["V-A01", "V-A02", "V-A03", "V-A04", "V-A06"]  # contribution des grandes entreprises, depuis 2026
RECIPIENT_X, RIGHT_EDGE = 425, 587
AMOUNT_X, BASE_X, CSB_BASE_X, DUE_X, EXCESS_X = 466, 315, 336, 354, 450


def underscores(page: Page, phrase: str, count: int) -> Optional[dict]:
    """Cases imprimées comme des caractères « |__| » : deux tirets bas par chiffre."""
    w = page.find(phrase)
    if not w:
        return None
    marks = sorted((c for c in page.chars if c["text"] == "_" and abs(c["bottom"] - w["bottom"]) < 4 and c["x0"] > w["x1"]), key=lambda c: c["x0"])
    if len(marks) < 2 * count:
        return None
    marks = marks[:2 * count]
    return {"y": [w["top"], w["bottom"]], "x": [round((marks[i]["x0"] + marks[i + 1]["x1"]) / 2, 1) for i in range(0, len(marks), 2)]}


def period(page: Page, phrase: str, year_prefix: bool) -> Dict[str, list]:
    """« Du JJ / MM / AAAA au JJ / MM / AAAA » : une zone par nombre, de part et d'autre des barres."""
    w = page.find(phrase)
    bars = sorted((c for c in page.chars if c["text"] == "/" and w and abs(c["bottom"] - w["bottom"]) < 4 and c["x0"] > w["x1"]), key=lambda c: c["x0"])
    if len(bars) != 4:
        return {}
    out = {}
    for n, (first, second) in enumerate((bars[:2], bars[2:]), 1):
        top, bottom, width = first["top"], first["bottom"], second["x0"] - first["x1"]
        after = second["x1"] - 2
        if year_prefix:  # « 20 » est déjà imprimé
            zero = [c for c in page.chars if c["text"] == "0" and abs(c["bottom"] - w["bottom"]) < 4 and 0 < c["x0"] - second["x1"] < 20]
            after = zero[0]["x1"]
        out[f"@DAY{n}"] = [first["x0"] - min(width, 18), top, first["x0"], bottom]
        out[f"@MONTH{n}"] = [first["x1"], top, second["x0"], bottom]
        out[f"@YEAR{n}"] = [after, top, after + (16 if year_prefix else 21), bottom]
    return out


def on_line(cell: List[float], w: dict) -> List[float]:
    """Les colonnes de TVA n'ont pas de filet entre les lignes : la case suit la ligne du libellé, posée sur les pointillés."""
    y = (w["top"] + w["bottom"]) / 2 - 2
    return [cell[0], max(cell[1], y - 6), min(cell[2], RIGHT_EDGE), min(cell[3], y + 6)]


def vat_zones(form: str, pages: List[Page]) -> tuple:
    zones: Dict[str, Optional[list]] = {}
    combs: Dict[str, Optional[dict]] = {}

    def coded(key: str, code: str, hops: int = 1) -> None:
        for n, p in enumerate(pages):
            cell = p.value(code, hops=hops)
            if cell:
                w = next(w for w in p.codes(code) if cell[1] - 1 <= w["top"] <= cell[3] and w["x1"] <= cell[0] + 40)
                zones[key] = [n, *on_line(cell, w)]
                return
        zones[key] = None

    p, annual = pages[0], form == "3517-S-SD"
    dates = period(p, "PÉRIODE DU" if annual else "PÉRIODE DE DÉCLARATION Du", annual)
    zones.update({k: [0, *v] for k, v in dates.items()} or {"@DAY1": None})
    for key, phrase, nth in (("@NAME", "Nom ou dénomination", 0), ("@ADDRESS", "Adresse", 0 if annual else 1)):
        w = p.find(phrase, nth)
        zones[key] = [0, *p.cell(RECIPIENT_X, (w["top"] + w["bottom"]) / 2)] if w else None
    office = p.tax_office_row("SIE Numéro de dossier")
    zones.update({key: [0, *office[key]] if key in office else None for key in ("@SIE_CODE", "@TAX_FILE", "@TAX_FILE_KEY")})
    if not annual:  # la CA12 n'a pas de cadre pour l'adresse du service
        w = p.find("Adresse du service")
        zones["@SIE_ADDRESS"] = [0, *p.cell(RECIPIENT_X, (w["top"] + w["bottom"]) / 2)] if w else None
    coded("@NEANT", "0010")
    for key, phrase, count in (("@SIRET", "(SIRET)", 14), ("@VAT_NUMBER", "N° de TVA intracommunautaire", 13)):
        comb = underscores(p, phrase, count)
        combs[key] = {"page": 0, **comb} if comb else None
    for key, code in (CA12_TAXED if annual else CA3_TAXED).items():
        coded(f"{key}:B", code)
        coded(f"{key}:T", code, 2)
    for key, code in (CA12_AMOUNTS if annual else CA3_AMOUNTS).items():
        coded(key, code)
    labels = CA12_LABELS if annual else {"16": "Total de la TVA brute due", "23": "Total TVA déductible"}
    for key, phrase in labels.items():
        n, w = next(((n, w) for n, q in enumerate(pages) if (w := q.find(phrase))), (0, None))
        if w:
            left, *rest = on_line(pages[n].cell(TOTAL_X[key], (w["top"] + w["bottom"]) / 2), w)
            zones[key] = [n, max(left, TOTAL_X[key] - 58), *rest]
        else:
            zones[key] = None
    if annual:
        total = pages[2].find("Tot. 1", 1)
        for key, w in (("ACOMPTE1", pages[2].find("Acompte 1")), ("ACOMPTE2", pages[2].find("Acompte 2")), ("TOT1", total)):
            zones[key] = [2, total["x0"] + 18, w["top"] - 3, total["x0"] + 72, w["bottom"]] if w and total else None
        for key, month in (("@JULY", "Juillet"), ("@DECEMBER", "Décembre")):
            n, comb = next(((n, c) for n, q in enumerate(pages) if (c := underscores(q, month, 4))), (0, None))
            combs[key] = {"page": n, **comb} if comb else None
    return zones, combs


def corporate_tax_zones(pages: List[Page], edition: int) -> tuple:
    zones: Dict[str, Optional[list]] = {}
    rows = {**{k: k for k in IS_SAME}, **IS_ROWS[edition], **({k: k for k in IS_LARGE} if edition >= 2026 else {})}

    def at(page: int, x: float, w: dict) -> list:
        y = (w["top"] + w["bottom"]) / 2
        left, top, right, bottom = pages[page].cell(x, y)
        if abs((top + bottom) / 2 - y) > 1.5:  # filet voisin pris pour un bord de la case
            top, bottom = y - 5, y + 5
        return [page, left, top, right, bottom]

    for key, code in rows.items():
        hit = next(((n, w) for n, p in enumerate(pages) for w in p.words if w["text"] == code and w["x0"] < 125), None)
        zones[key] = at(hit[0], AMOUNT_X, hit[1]) if hit else None
        if hit and key in ("I-A01", "I-A02"):
            zones[f"{key}:B"] = at(hit[0], BASE_X, hit[1])
        if hit and key == "III-A01":
            zones[f"{key}:B"] = at(hit[0], CSB_BASE_X, hit[1])
    recap = [("Impôt sur les Sociétés", "01", "06"), ("Contribution Sociale", "03", None), ("Totaux", "05", "10")]
    if edition >= 2026:
        recap.append(("Contribution exceptionnelle sur les bénéfices des grandes entreprises", "A0", None))
    start = pages[1].find("RECAPITULATIF DES ELEMENTS")["bottom"]
    for phrase, due, excess in recap:
        w = next((f for n in range(6) if (f := pages[1].find(phrase, n)) and f["top"] > start), None)
        zones[due] = at(1, DUE_X, w) if w else None
        if excess:
            zones[excess] = at(1, EXCESS_X, w) if w else None
    for key, phrase, x in (("11", "Montant à payer (case", DUE_X), ("12", "ou montant total de l'excédent", EXCESS_X)):
        w = pages[1].find(phrase)
        zones[key] = at(1, x, w) if w else None
    p = pages[0]
    for key, phrase, x in (("@NAME", "Dénomination", 360), ("@ADDRESS", "Adresse", 360), ("@START", "Exercice social du", 325), ("@END", "Exercice social du", 402)):
        w = p.find(phrase)
        zones[key] = [0, *p.cell(x, (w["top"] + w["bottom"]) / 2)] if w else None
    comb = p.comb("SIREN", 9)
    return zones, {"@SIREN": {"page": 0, **comb} if comb else None}


def build(source: Path, edition: int, debug: Optional[Path]) -> int:
    writer, positions, problems = PdfWriter(), {}, 0
    for form, name in SOURCES[edition].items():
        path = source / f"{edition}_{name}.pdf"
        plumbed = pdfplumber.open(path).pages
        first = len(writer.pages)
        for page in PdfReader(path).pages:
            writer.add_page(page)
        pages = [Page(q) for q in plumbed]
        zones, combs = corporate_tax_zones(pages, edition) if form == "2572-SD" else vat_zones(form, pages)
        missing = [k for k, v in {**zones, **combs}.items() if not v]
        zones = {k: v for k, v in zones.items() if v}
        odd = [k for k, v in zones.items() if v[4] - v[2] < 5 or v[4] - v[2] > 45 or v[3] - v[1] < 6 or (k[0] != "@" and v[3] - v[1] > 150)]
        problems += len(missing) + len(odd)
        print(edition, form, len(zones), "cases", f"| introuvables {missing}" if missing else "", f"| douteuses {odd}" if odd else "")
        positions[form] = {
            "pages": list(range(first, len(writer.pages))),
            "zones": {k: [v[0], *[round(c, 1) for c in v[1:]]] for k, v in zones.items()},
            "combs": {k: {**v, "y": [round(c, 1) for c in v["y"]]} for k, v in combs.items() if v},
        }
        if debug:
            for n, q in enumerate(plumbed):
                image = q.to_image(resolution=90)
                image.draw_rects([tuple(v[1:]) for v in zones.values() if v[0] == n], stroke="red", fill=(255, 0, 0, 40))
                for c in combs.values():
                    if c and c["page"] == n:
                        image.draw_circles([(x, sum(c["y"]) / 2) for x in c["x"]], radius=2)
                image.save(debug / f"{edition}_{form}_{n}.png")
    writer.compress_identical_objects()
    writer.add_metadata({"/Title": f"Imprimés DGFiP de TVA et de solde d'IS, édition {edition} (impots.gouv.fr)"})
    writer.write(OUT / f"impots-{edition}.pdf")
    (OUT / f"positions-impots-{edition}.json").write_text(
        json.dumps({"edition": edition, "sources": SOURCES[edition], "forms": positions}, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8")
    return problems


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prépare les imprimés officiels de TVA et de solde d'IS, et l'emplacement de leurs cases.")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--edition", type=int, required=True, choices=sorted(SOURCES))
    parser.add_argument("--debug", type=Path, help="Dossier où dessiner les cases repérées")
    args = parser.parse_args()
    raise SystemExit(1 if build(args.source, args.edition, args.debug) else 0)
