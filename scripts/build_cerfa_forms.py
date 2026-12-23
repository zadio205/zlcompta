"""
Prépare les formulaires officiels de la liasse pour ZLCompta (outil de développement, à relancer à chaque campagne).

Entrée : un dossier avec les PDF téléchargés sur impots.gouv.fr, nommés `{édition}_{formulaire}_{identifiant}.pdf`.
Sortie : `backend/app/cerfa_forms/liasse-{édition}.pdf` (pages officielles, non modifiées) et `positions-{édition}.json`
(emplacement de chaque case, relevé dans le tracé du PDF).

    pip install pdfplumber
    python scripts/build_cerfa_forms.py --source <dossier> --edition 2026
"""
import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional

import pdfplumber
from pypdf import PdfReader, PdfWriter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.millesime_schemas import build_default_tables_schema  # noqa: E402

OUT = ROOT / "backend" / "app" / "cerfa_forms"

# Identifiant du PDF sur impots.gouv.fr, par édition et par famille de formulaires
SOURCES: Dict[int, Dict[str, str]] = {
    2024: {"RN": "2050-liasse_4594", "RS": "2033-sd_4596", "IS": "2065-sd_4551", "BIC": "2031-sd_4571",
           "BNC": "2035-sd_4548", "BNC_SUITE": "2035-sd_4549",
           "SCI_S": "2072-s-sd_4615", "SCI_S1": "2072-s-sd_4616", "SCI_S2": "2072-s-sd_4617",
           "SCI_C": "2072-c-sd_4619", "SCI_C1": "2072-c-sd_4620", "SCI_C2": "2072-c-sd_4621"},
    2025: {"RN": "2050-liasse_5013", "RS": "2033-sd_5015", "IS": "2065-sd_4994", "BIC": "2031-sd_5028",
           "BNC": "2035-sd_4981", "BNC_SUITE": "2035-sd_4983",
           "SCI_S": "2072-s-sd_4953", "SCI_S1": "2072-s-sd_4954", "SCI_S2": "2072-s-sd_4955",
           "SCI_C": "2072-c-sd_4957", "SCI_C1": "2072-c-sd_4958", "SCI_C2": "2072-c-sd_4959"},
    2026: {"RN": "2050-liasse_5320", "RS": "2033-sd_5394", "IS": "2065-sd_5381", "BIC": "2031-sd_5396",
           "BNC": "2035-sd_5382", "BNC_SUITE": "2035-sd_5384",
           "SCI_S": "2072-s-sd_5351", "SCI_S1": "2072-s-sd_5352", "SCI_S2": "2072-s-sd_5353",
           "SCI_C": "2072-c-sd_5355", "SCI_C1": "2072-c-sd_5356", "SCI_C2": "2072-c-sd_5357"},
}
RN_FORMS = ["2050", "2051", "2052", "2053", "2054", "2054-bis", "2055", "2056", "2057", "2058-A", "2058-B", "2058-C",
            "2059-A", "2059-B", "2059-C", "2059-D", "2059-E", "2059-F", "2059-G"]
FORM_PAGES: Dict[str, List[tuple]] = {
    **{f"{f}-SD": [("RN", i)] for i, f in enumerate(RN_FORMS)},
    **{f"2033-{x}-SD": [("RS", i)] for i, x in enumerate("ABCDEFG")},
    "2065-SD": [("IS", 0)],
    "2065-bis-SD": [("IS", 1)],
    "2031-SD": [("BIC", 0), ("BIC", 1)],  # trois pages avant 2026, voir `form_pages`
    "2035-SD": [("BNC", i) for i in range(4)],
    "2035-A-SD": [("BNC_SUITE", 0)],
    "2035-B-SD": [("BNC_SUITE", 1)],
    "2035-E-SD": [("BNC_SUITE", 2)],
    "2072-S-SD": [("SCI_S", i) for i in range(4)],
    "2072-S-A1-SD": [("SCI_S1", 0), ("SCI_S1", 1)],
    "2072-S-A2-SD": [("SCI_S2", 0), ("SCI_S2", 1)],
    "2072-C-SD": [("SCI_C", i) for i in range(4)] + [("SCI_C1", i) for i in range(4)] + [("SCI_C2", i) for i in range(3)],
}
# Lignes du 2072-C-A1 → lignes du 2072-S-A1 (le 2072-C numérote sans ligne 10 et ajoute 18 et 19)
C_A1_ROWS = {**{n: n for n in range(1, 10)}, **{n: n - 1 for n in range(11, 18)},
             **{20: 17, 21: 18, 22: 19, 23: 20, 24: 21, 25: 22, 26: 23}}


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower().replace("’", "'").replace("œ", "oe"))
    return re.sub(r"[^a-z0-9%()+-]", "", text)


class Page:
    """Tracé d'une page : textes, et cases délimitées par les filets."""

    def __init__(self, page):
        self.width, self.height = float(page.width), float(page.height)
        self.vert, self.horiz = [], []
        self.outlines = [(o["x0"], o["top"], o["x1"], o["bottom"]) for o in page.curves if len(o.get("pts", [])) == 6]
        for o in page.lines + page.rects + page.curves:
            x0, x1, top, bottom = o["x0"], o["x1"], o["top"], o["bottom"]
            if x1 - x0 < 2.2 and bottom - top > 3:
                self.vert.append(((x0 + x1) / 2, top, bottom))
            elif bottom - top < 2.2 and x1 - x0 > 3:
                self.horiz.append(((top + bottom) / 2, x0, x1))
            elif x1 - x0 > 6 and bottom - top > 5 and (o["object_type"] == "rect" or len(o.get("pts", [])) in (4, 5)):
                self.vert += [(x0, top, bottom), (x1, top, bottom)]
                self.horiz += [(top, x0, x1), (bottom, x0, x1)]
        upright = page.filter(lambda o: o["object_type"] != "char" or o["upright"])
        self.words, self.chars = upright.extract_words(x_tolerance=1.5), upright.chars
        lines: List[list] = []
        for w in sorted(self.words, key=lambda w: (w["bottom"], w["x0"])):
            if lines and abs(lines[-1][0]["bottom"] - w["bottom"]) < 2.5:
                lines[-1].append(w)
            else:
                lines.append([w])
        self.lines = []
        for line in lines:
            line.sort(key=lambda w: w["x0"])
            chars = [(c, w) for w in line for c in norm(w["text"])]
            self.lines.append(("".join(c for c, _ in chars), [w for _, w in chars]))

    def cell(self, x: float, y: float) -> List[float]:
        left = max([v[0] for v in self.vert if v[1] - .8 <= y <= v[2] + .8 and v[0] < x], default=0)
        right = min([v[0] for v in self.vert if v[1] - .8 <= y <= v[2] + .8 and v[0] > x], default=self.width)
        top = max([h[0] for h in self.horiz if h[1] - .8 <= x <= h[2] + .8 and h[0] < y], default=0)
        bottom = min([h[0] for h in self.horiz if h[1] - .8 <= x <= h[2] + .8 and h[0] > y], default=self.height)
        return [left, top, right, bottom]

    def next(self, cell: List[float], times: int = 1, y: Optional[float] = None) -> List[float]:
        y = (cell[1] + cell[3]) / 2 if y is None else y
        while times and cell[2] < self.width - 5:
            cell = self.cell(cell[2] + 3, y)
            times -= cell[2] - cell[0] >= 7.5  # un double filet n'est pas une case
        return cell

    def find(self, phrase: str, nth: int = 0) -> Optional[dict]:
        """N-ième endroit où la phrase est écrite, sur une seule ligne."""
        wanted, seen = norm(phrase), 0
        for text, words in self.lines:
            start = text.find(wanted)
            while start >= 0:
                if seen == nth:
                    a, b = words[start], words[start + len(wanted) - 1]
                    return {"x0": a["x0"], "x1": b["x1"], "top": a["top"], "bottom": a["bottom"]}
                seen += 1
                start = text.find(wanted, start + 1)
        return None

    def right(self, phrase: str, nth: int = 0, hops: int = 1) -> Optional[List[float]]:
        w = self.find(phrase, nth)
        if not w:
            return None
        for shift in (0, 4, -4, 8):
            y = (w["top"] + w["bottom"]) / 2 + shift
            c = self.next(self.cell(w["x1"] - 1, y), hops, y)
            if c[3] - c[1] <= 75 and c[2] < self.width - 5:
                return c
        return None

    def inline(self, phrase: str, nth: int = 0, x: Optional[float] = None, width: float = 260) -> Optional[List[float]]:
        """Zone libre à la suite du texte, sur la même ligne."""
        w = self.find(phrase, nth)
        if not w:
            return None
        start = x or w["x1"] + 5
        return [start, w["top"] - 3, start + width, w["bottom"] + 2]

    def below(self, phrase: str) -> Optional[List[float]]:
        w = self.find(phrase)
        if not w:
            return None
        c = self.cell((w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2)
        return self.cell((c[0] + c[2]) / 2, c[3] + 4)

    def after(self, phrase: str) -> Optional[List[float]]:
        """Case à droite du libellé, ou suite de la ligne quand rien ne les sépare."""
        w = self.find(phrase)
        if not w:
            return None
        c = self.cell(w["x1"] - 1, (w["top"] + w["bottom"]) / 2)
        if c[2] - w["x1"] < 60:
            return self.next(c)
        return [w["x1"] + 6, max(c[1], w["top"] - 4), min(c[2], w["x1"] + 260), min(c[3], w["bottom"] + 4)]

    def comb(self, phrase: str, count: int, max_width: float = 26) -> Optional[dict]:
        """Suite de petites cases à un caractère, à droite du libellé."""
        w = self.find(phrase)
        for shift in (0, 3, 6, -4) if w else ():
            y = (w["top"] + w["bottom"]) / 2 + shift
            xs = sorted({round(v[0], 1) for v in self.vert if v[1] - .5 <= y <= v[2] + .5 and v[0] > w["x1"]})
            boxes: List[tuple] = []
            for a, b in zip(xs, xs[1:]):
                if b - a <= 2.5:
                    continue
                if 5 <= b - a <= max_width:
                    boxes.append((a, b))
                elif len(boxes) < count:
                    boxes = []
                if len(boxes) == count:
                    c = self.cell(sum(boxes[0]) / 2, y)
                    return {"y": [c[1], c[3]], "x": [round((a + b) / 2, 1) for a, b in boxes]}
        return None

    def tax_office_row(self, phrase: str) -> Dict[str, list]:
        """« SIE, numéro de dossier, clé » : la valeur s'écrit sous chaque titre, dans sa case ou dans celle du dessous."""
        w = self.find(phrase)
        titles = [q for q in self.words if w and abs(q["bottom"] - w["bottom"]) < 2.5 and q["x0"] >= w["x0"] - 1]
        out = {}
        for key, title in (("@SIE_CODE", "SIE"), ("@TAX_FILE", "dossier"), ("@TAX_FILE_KEY", "Clé")):
            q = next((q for q in titles if q["text"] == title), None)
            if q:
                x, y = (q["x0"] + q["x1"]) / 2, (q["top"] + q["bottom"]) / 2
                own = next((o for o in self.outlines if o[0] < x < o[2] and o[1] < y < o[3]), None)
                out[key] = [own[0], q["bottom"], own[2], own[3]] if own else self.cell(x, self.cell(x, y)[3] + 4)
        return out

    def date_boxes(self, phrase: str) -> Optional[dict]:
        """Huit carrés de date imprimés comme des caractères sous le libellé."""
        w = self.find(phrase)
        squares = [c for c in self.chars if c["text"] == "\uf063" and w and 0 < c["top"] - w["top"] < 20]
        if len(squares) != 8:
            return None
        squares.sort(key=lambda c: c["x0"])
        return {"y": [squares[0]["top"], squares[0]["bottom"]], "x": [round((c["x0"] + c["x1"]) / 2, 1) for c in squares]}

    def codes(self, code: str) -> List[dict]:
        found = [w for w in self.words if w["text"] == code]
        if found:
            return found
        for i in range(len(self.chars) - len(code) + 1):  # code collé au libellé
            g = self.chars[i:i + len(code)]
            if "".join(c["text"] for c in g) == code and abs(g[0]["top"] - g[-1]["top"]) < 1:
                c = self.cell(g[0]["x0"] + 1, (g[0]["top"] + g[0]["bottom"]) / 2)
                if c[2] - c[0] < 40:
                    found.append({"x0": g[0]["x0"], "x1": g[-1]["x1"], "top": g[0]["top"], "bottom": g[0]["bottom"]})
        return found

    def value(self, code: str, hops: int = 1, max_x: Optional[float] = None) -> Optional[List[float]]:
        """Case du montant qui suit un code officiel. Un code cité dans un libellé est dans une case plus large."""
        options = []
        for w in self.codes(code):
            y = (w["top"] + w["bottom"]) / 2
            c = self.cell((w["x0"] + w["x1"]) / 2, y)
            if max_x is None or w["x1"] < max_x:
                options.append((c[2] - c[0], w["top"], w["x1"], c, y))
        if not options:
            return None
        narrow = max(min(o[0] for o in options) * 1.3, 34)
        _, _, x1, c, y = min((o for o in options if o[0] <= narrow), key=lambda o: o[1])
        if hops == 1 and c[2] - x1 >= 9 and c[2] - c[0] >= 30:
            return [x1 + 1.5, c[1], c[2], c[3]]
        return self.next(c, hops, y)


def coded_zones(form: str, fields: List[dict], pages: List[Page], edition: int) -> Dict[str, list]:
    out, amort = {}, {f.get("row_key"): f["zone_code"] for f in fields if f["column"] == "AMORT_PROV"}
    for f in fields:
        code = f["zone_code"]
        if f.get("internal") or f["column"] == "TEXT" or not f.get("edition_min", 0) <= edition <= f.get("edition_max", 9999):
            continue
        for n, page in enumerate(pages):
            if code.endswith("_NET"):
                row = f.get("row_key") or code[:-4]
                cell = page.value(amort.get(row) or row)
                cell = page.next(cell) if cell else None
            else:
                row = form.startswith("2072") and re.fullmatch(r"RE?\d+", code)  # code, libellé, montant
                cell = page.value(code, hops=2 if row else 1, max_x=70 if code.startswith("RE") else None)
            if cell:
                out[code] = [n, *cell]
                break
    if form == "2050-SD":  # lignes sans amortissement : le net est le brut
        column = out["AB_NET"]
        for code in ("AA", "CW", "CM", "CN"):
            out[f"{code}_NET"] = [0, column[1], out[code][2], column[3], out[code][4]]
    return out


def uncoded_zones(form: str, pages: List[Page], edition: int) -> tuple:
    """Cases sans code officiel : elles sont repérées par leur libellé."""
    z: Dict[str, Optional[list]] = {}
    combs: Dict[str, Optional[dict]] = {}
    p = pages[0]

    def put(key: str, cell, page: int = 0) -> None:
        if key not in z or z[key] is None:
            z[key] = [page, *cell] if cell else None

    def comb(key: str, value: Optional[dict], page: int = 0) -> None:
        combs[key] = {"page": page, **value} if value else None

    if form[:4] in ("2033", "2050", "2051", "2052", "2053", "2054", "2055", "2056", "2057", "2058", "2059"):
        if form in ("2033-F-SD", "2033-G-SD", "2059-F-SD", "2059-G-SD"):
            put("@NAME", p.inline("Dénomination de l'entreprise", x=p.find("Dénomination de l'entreprise")["x1"] + 50))
            put("@STREET", p.inline("Adresse (voie)", x=p.find("Adresse (voie)")["x1"] + 50))
            put("@CITY", p.inline("Ville", x=p.find("Ville")["x1"] + 25, width=110))
            comb("@CP", p.comb("Code postal", 5))
            comb("@END", p.comb("Exercice clos le", 8))
            if form.startswith("2033"):
                comb("@SIREN", p.comb("SIREN", 9))
            else:
                comb("@SIRET", p.comb("N° SIRET", 14))
        else:
            put("@NAME", p.after("Désignation de l'entreprise"))
        if form in ("2050-SD", "2033-A-SD"):
            put("@ADDRESS", p.after("Adresse de l'entreprise"))
            comb("@SIRET", p.comb("SIRET", 14))
            comb("@MONTHS", p.comb("Durée de l'exercice en nombre de mois", 2))
            comb("@END", p.date_boxes("Exercice N clos le"))
        if form == "2033-B-SD":
            comb("@END", p.date_boxes("Exercice N clos le"))
        if form in ("2033-B-SD", "2058-A-SD"):
            put("@IR", p.right("déposé au titre de l'IR", hops=2))  # libellé, code, case à cocher
        if form in ("2033-F-SD", "2059-F-SD"):
            codes = ("901", "903", "905", "902", "904", "906") if form.startswith("2033") else ("P1", "P2", "P5", "P3", "P4", "P6")
            for key, code in zip(("@M_COUNT", "@P_COUNT", "@COUNT", "@M_SHARES", "@P_SHARES", "@SHARES"), codes):
                put(key, p.value(code))
            for i in range(4):
                put(f"@M{i}_NAME", p.right("Dénomination", i + 1) or p.inline("Dénomination", i + 1, width=250))
            for i in range(2):
                put(f"@P{i}_NAME", p.right("Nom de famille", i) or p.right("Nom patronymique", i))
            for i in range(6):
                slot = f"@M{i}" if i < 4 else f"@P{i - 4}"
                put(f"{slot}_PCT", p.right("% de détention", i))
                put(f"{slot}_SHARES", p.right("Nb de parts ou actions", i))
    elif form == "2065-SD":
        put("@START", p.right("Exercice ouvert le"))
        put("@END", p.right("et clos le"))
        put("@RS", p.right("Régime simplifié d'imposition"))
        put("@RN", p.right("Régime réel normal"))
        put("@NAME", p.below("Désignation de la société"))
        name, address = p.below("Désignation de la société"), p.below("Adresse du siège social")
        put("@ADDRESS", [address[0], name[1], address[2], name[3]])  # la case contient aussi « Mél : » plus bas
        comb("@SIRET", p.comb("SIRET", 14))
        put("@ACTIVITY", p.right("Activités exercées"))
        put("300", p.right("Bénéfice imposable au taux normal"))
        put("302", p.right("Bénéfice imposable à 15 %"))
        put("304", p.right("Déficit"))
        put("308", p.right("Résultat net de cession"))
        put("312", p.right("PV à long terme imposables à 15 %"))
        put("@SOFTWARE_YES", p.right("OUI"))
        put("@SOFTWARE", p.right("indication du logiciel utilisé"))
        put("@ACCOUNTANT", p.below("Nom et adresse du professionnel de l'expertise comptable"))
    elif form == "2065-bis-SD":
        put("H1", p.value("a"))
        put("@H1_TOTAL", p.right("Total (a à h)"))
        put("H2", p.right("Montant brut des salaires, abstraction faite"))
    elif form == "2031-SD":
        put("@START", p.right("Exercice ouvert le"))
        put("@END", p.right("et clos le"))
        put("@RS", p.right("simplifié d'imposition"))
        put("@RN", p.right("réel normal"))
        put("@NAME", p.inline("Dénomination de l'entreprise", width=160))
        put("@ADDRESS", p.inline("Adresse de l'entreprise", width=175))
        comb("@SIREN", p.comb("SIREN", 9))
        put("310", p.right("1. Résultat fiscal"))
        put("312", p.right("1. Résultat fiscal", hops=2))
        for code, label in (("L2A", "Revenus exonérés de l'impôt sur le revenu"), ("L2B", "quote-part des frais et charges correspondants"),
                            ("L2C", "revenus nets exonérés"), ("L2D", "Revenus soumis à l'impôt sur le revenu")):
            put(code, p.right(label, hops=2))
        put("L2T", p.right("Total c + d"))
        for line, label in (("L3", "3. Total"), ("L4", "4. Bénéfice imposable")):
            put(f"{line}B", p.right(label))
            put(f"{line}D", p.right(label, hops=2))
        bis = len(pages) - 1  # 2031 bis
        q = pages[bis]
        put("F1", q.right("Cadeaux de toute nature"), bis)
        put("F2", q.right("Frais de réception, y compris"), bis)
        put("H1", q.right("Montant brut des salaires, abstraction faite"), bis)
        w = q.find("Nom, prénoms, adresse")
        row = q.cell(w["x0"] + 20, w["top"] + 4)
        for i in range(5):
            row = q.cell(row[0] + 20, row[3] + 5)
            put(f"@A{i}_NAME", row, bis)
            for hops, key in enumerate(("GERANT", None, "BENEFICE", "DEFICIT"), 1):
                if key:
                    put(f"@A{i}_{key}", q.next(row, hops), bis)
        put("@SOFTWARE_YES", p.right("OUI"))
        put("@SOFTWARE", p.right("indication du logiciel utilisé"))
    elif form == "2035-SD":
        put("@NAME", p.inline("Nom et Prénom", x=130))
        put("@ADDRESS", p.inline("Adresse du déclarant", x=130))
        put("@SIRET_TEXT", p.right("N° SIRET"))
        put("@ACTIVITY", p.right("Nature de l'activité"))
        put("@BENEFICE", p.right("Bénéfice :"))
        put("@DEFICIT", p.right("Déficit :"))
        put("@SOFTWARE_YES", pages[1].right("Oui"), 1)
        put("@SOFTWARE", pages[1].right("nom du logiciel utilisé"), 1)
        put("@ACCOUNTANT", pages[1].inline("ou du viseur conventionné :"), 1)
        for n in (2, 3):
            put(f"@NAME{n}", pages[n].inline("NOM ET PRÉNOMS ou DÉNOMINATION :"), n)
            comb(f"@SIRET{n}", pages[n].comb("N° SIRET", 14, max_width=45), n)
        put("IMMO_BRUT", pages[2].right("Total du tableau (B)", hops=4), 2)
        put("@AMORT_ANTERIEUR", pages[2].right("Total du tableau (B)", hops=6), 2)
        put("AMORT_EXO", pages[2].right("Total du tableau (B)", hops=7), 2)
        put("@AMORT_TOTAL", pages[2].value("A"), 2)
        put("@AMORT_NET", pages[2].right("Dotation nette de l'année"), 2)
    elif form in ("2035-A-SD", "2035-B-SD"):
        put("@NAME", p.right("NOM ET PRENOMS OU DÉNOMINATION"))
        comb("@SIRET", p.comb("SIRET", 14, max_width=45))
        if form == "2035-A-SD":
            comb("@MONTHS", p.comb("pour AJ", 2))
    elif form == "2035-E-SD":
        put("@NAME", p.inline("Nom et prénom du déclarant ou dénomination :"))
        put("@ADDRESS", p.inline("Adresse professionnelle :", width=330))
        comb("@SIRET", p.comb("SIRET", 14))
        put("@YEAR2", p.inline("RENSEIGNEMENTS RELATIFS À L'ANNÉE 20", width=20, x=p.find("RENSEIGNEMENTS RELATIFS À L'ANNÉE 20")["x1"] + 1))
    elif form in ("2072-S-SD", "2072-C-SD"):
        kind = form[5]
        w = p.find("Identification du destinataire")
        x = w["x1"] + (35 if kind == "S" else 50)
        put("@NAME", [x, w["top"] - 6, x + 270, w["bottom"] - 4])
        put("@ADDRESS", [x, w["bottom"] - 2, x + 270, w["bottom"] + 10])
        put("@SIREN_TEXT", p.inline("N° SIREN", width=90))
        if kind == "S":  # le 2072-C n'a pas de cadre pour le service
            w = p.find("Adresse du service où il")
            put("@SIE_ADDRESS", [x, w["top"] - 6, x + 270, w["top"] + 46])
            office = p.tax_office_row("SIE N° de dossier")
            for key in ("@SIE_CODE", "@TAX_FILE", "@TAX_FILE_KEY"):
                put(key, office.get(key))
        for key, label in (("@A1_COUNT", f"2072-{kind}-A1 :"), ("@A2_COUNT", f"2072-{kind}-A2 :")):
            put(key, p.inline(label, width=22))
        q = pages[1]
        put("@NAME2", q.right("Dénomination de la société"), 1)
        put("@ADDRESS2", q.right("Adresse de la société"), 1)
        put("@END", q.right("Date de clôture de l'exercice"), 1)
        put("@ASSOC_COUNT", q.right("Nombre d'associés"), 1)
        if kind == "C":
            put("C1", p.right("Revenus bruts"))
            put("C6", p.right("Paiements sur travaux"))
            put("C2", p.right("Frais et charges autres"))
            put("C3", p.right("Intérêts d'emprunts", 1))
            put("C5", p.right("Revenu net(+)"))
            for code, label in (("RE03", "Total des produits d'exploitation"), ("RE10", "Résultat d'exploitation"),
                                ("RE17", "Résultat financier"), ("RE24", "Résultat exceptionnel"), ("RE35", "Résultat fiscal")):
                put(f"={code}", p.right(label))
            for code in ("R6", "R7", "R8"):
                put(f"=2072-S-SD:{code}", q.value(code, hops=2), 1)
            for n, source in C_A1_ROWS.items():
                page = 4 if n <= 13 else 5
                put(f"=2072-S-A1-SD:AR{source}", pages[page].value(str(n), hops=2, max_x=80), page)
    if form == "2072-S-A1-SD":
        for n in range(1, 24):
            put(f"AR{n}", p.value(str(n), hops=2, max_x=60))
    first = {"2072-S-A2-SD": 0, "2072-C-SD": 8}.get(form)
    if first is not None:
        a, b = pages[first], pages[first + 1]
        rows = {"A": "BRUT", "B": "CHARGES", "D": "INTERETS", ("E" if form == "2072-S-A2-SD" else "F"): "NET"}
        for i in range(4):
            put(f"@A{i}_NAME", a.value("1", hops=2 + i, max_x=60), first)
            put(f"@A{i}_SHARES", a.value("12", hops=2 + i, max_x=60), first)
            put(f"@A{i}_CAPITAL", a.value("13", hops=2 + i, max_x=60), first)
            for letter, key in rows.items():
                put(f"@A{i}_{key}", b.value(letter, hops=2 + i, max_x=60), first + 1)
    return z, combs


def form_pages(form: str, edition: int) -> list:
    """Pages d'un formulaire dans les PDF officiels ; la 2031 tenait sur deux pages, suivies de la 2031 bis, avant 2026."""
    return FORM_PAGES[form] + ([("BIC", 2)] if form == "2031-SD" and edition < 2026 else [])


def build(source: Path, edition: int, debug: Optional[Path]) -> int:
    schema, writer, page_index, positions, problems = build_default_tables_schema(), PdfWriter(), {}, {}, 0
    docs = {k: pdfplumber.open(source / f"{edition}_{name}.pdf") for k, name in SOURCES[edition].items()}
    readers = {k: PdfReader(source / f"{edition}_{name}.pdf") for k, name in SOURCES[edition].items()}
    for form in FORM_PAGES:
        refs = form_pages(form, edition)
        for ref in refs:
            writer.add_page(readers[ref[0]].pages[ref[1]])
            page_index[(form, ref)] = len(writer.pages) - 1
        plumbed = [docs[k].pages[i] for k, i in refs]
        pages = [Page(q) for q in plumbed]
        zones = coded_zones(form, schema.get(form, {}).get("fields", []), pages, edition)
        extra, combs = uncoded_zones(form, pages, edition)
        zones.update({k: v for k, v in extra.items() if v})
        missing = [k for k, v in {**extra, **combs}.items() if not v]
        odd = [k for k, v in zones.items() if v[3] - v[1] < 9 or v[4] - v[2] < 6 or v[3] - v[1] > 480]
        expected = [f["zone_code"] for f in schema.get(form, {}).get("fields", [])
                    if not f.get("internal") and f.get("edition_min", 0) <= edition <= f.get("edition_max", 9999)]
        unplaced = [c for c in expected if c not in zones]
        problems += len(missing) + len(odd)
        print(form, len(zones), "cases", f"| introuvables {missing}" if missing else "", f"| douteuses {odd}" if odd else "",
              f"| sans emplacement {unplaced}" if unplaced else "")
        positions[form] = {
            "pages": [page_index[(form, r)] for r in refs],
            "zones": {k: [v[0], *[round(c, 1) for c in v[1:]]] for k, v in zones.items()},
            "combs": {k: {**v, "y": [round(c, 1) for c in v["y"]]} for k, v in combs.items() if v},
        }
        if debug:
            for n, q in enumerate(plumbed):
                image = q.to_image(resolution=80)
                image.draw_rects([tuple(v[1:]) for v in zones.values() if v[0] == n], stroke="red", fill=(255, 0, 0, 40))
                for c in combs.values():
                    if c and c["page"] == n:
                        image.draw_circles([(x, sum(c["y"]) / 2) for x in c["x"]], radius=2)
                image.save(debug / f"{edition}_{form}_{n}.png")
    OUT.mkdir(exist_ok=True)
    writer.compress_identical_objects()
    writer.add_metadata({"/Title": f"Formulaires DGFiP de la liasse, édition {edition} (impots.gouv.fr)"})
    writer.write(OUT / f"liasse-{edition}.pdf")
    (OUT / f"positions-{edition}.json").write_text(
        json.dumps({"edition": edition, "sources": SOURCES[edition], "forms": positions}, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8")
    return problems


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prépare les formulaires officiels de la liasse et l'emplacement de leurs cases.")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--edition", type=int, required=True, choices=sorted(SOURCES))
    parser.add_argument("--debug", type=Path, help="Dossier où dessiner les cases repérées")
    args = parser.parse_args()
    raise SystemExit(1 if build(args.source, args.edition, args.debug) else 0)
