"""
Remplissage des formulaires officiels : liasse, déclarations de TVA et relevé de solde d'IS.

Les pages viennent des PDF publiés sur impots.gouv.fr, sans modification ; ZLCompta écrit par-dessus les montants calculés.
Pages et emplacements des cases sont préparés dans `app/cerfa_forms` par `scripts/build_cerfa_forms.py` (liasse) et
`scripts/build_tax_payment_forms.py` (TVA et solde d'IS).
"""
import io
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pypdf import PdfReader, PdfWriter
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from ..cerfa_editions import FILING_DELAY
from .sie import tax_office

FORMS_DIR = Path(__file__).resolve().parent.parent / "cerfa_forms"
FONT, SIZE, MIN_SIZE = "Helvetica", 8.0, 4.5
INK = (0.05, 0.1, 0.45)  # bleu : ce que ZLCompta a écrit se distingue de l'imprimé
SOFTWARE = "ZLCompta"

LEGAL_FORMS = re.compile(
    r"\b(SAS|SASU|SARL|EURL|SA|SCI|SNC|SCA|SCS|SCP|SELARL|SELAS|SPFPL|GIE|HOLDING|SOCIETE|SOCIÉTÉ|ASSOCIATION|FONDATION)\b"
)


@lru_cache(maxsize=4)
def _positions(edition: int) -> Dict[str, dict]:
    forms = {}
    for pdf, positions in (("liasse", "positions"), ("impots", "positions-impots")):
        raw = json.loads((FORMS_DIR / f"{positions}-{edition}.json").read_text(encoding="utf-8"))
        forms.update({code: {**spec, "pdf": pdf} for code, spec in raw["forms"].items()})
    return forms


@lru_cache(maxsize=8)
def _pages(edition: int, pdf: str) -> bytes:
    return (FORMS_DIR / f"{pdf}-{edition}.pdf").read_bytes()


def has_official_form(form_code: str, edition: int) -> bool:
    return form_code in _positions(edition)


def _amount(value: float) -> str:
    euros = int(abs(value) + 0.5)
    text = f"{euros:,}".replace(",", " ")
    return f"-{text}" if value < 0 and euros else text


def _printable(value: Any) -> str:
    """Texte d'une case : rien pour zéro, euros entiers pour un montant."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return _amount(float(value)) if abs(value) >= 0.5 else ""
    return str(value).strip().encode("cp1252", "replace").decode("cp1252")


def _percent(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " %" if value else ""


def _vat_number(company: Any, siren: str) -> str:
    """Numéro de TVA intracommunautaire de la fiche, sinon calculé sur le SIREN. L'outre-mer n'en a pas."""
    if (company.postal_code or "").startswith("97"):
        return ""
    known = re.sub(r"[^A-Z0-9]", "", (company.tva_intracom or "").upper())
    return known or (f"FR{(12 + 3 * (int(siren) % 97)) % 97:02d}{siren}" if len(siren) == 9 else "")


def _is_legal_person(name: str) -> bool:
    return bool(LEGAL_FORMS.search(name.upper()))


def _common_fields(company: Any, fy: Any) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Identité de l'entreprise et dates : textes, puis chiffres à répartir case par case."""
    start, end = fy.start_date, fy.end_date
    months = (end.year - start.year) * 12 + end.month - start.month + 1
    city = " ".join(p for p in (company.postal_code or "", company.city or "") if p)
    address = ", ".join(p for p in ((company.address or "").strip(), city) if p)
    siren = re.sub(r"\D", "", company.siren or "")
    siret = re.sub(r"\D", "", company.siret or "")
    simplified = company.tax_regime == "REEL_SIMPLIFIE"
    texts = {
        "@NAME": company.name, "@ADDRESS": address, "@STREET": company.address, "@CITY": company.city,
        "@START": start.strftime("%d/%m/%Y"), "@END": end.strftime("%d/%m/%Y"), "@YEAR2": f"{end.year % 100:02d}",
        "@RS": "X" if simplified else "", "@RN": "" if simplified else "X",
        "@IR": "" if (company.tax_system or "IS").upper() == "IS" else "X",
        "@SIRET_TEXT": siret, "@SIREN_TEXT": siren,
        "@SOFTWARE_YES": "X", "@SOFTWARE": SOFTWARE,
        "@NAME2": company.name, "@NAME3": company.name, "@ADDRESS2": address,
        "@TAX_FILE": company.tax_file_number, "@TAX_FILE_KEY": company.tax_file_key,
    }
    office = tax_office(company.sie_id)  # celui d'aujourd'hui : la déclaration part maintenant, quel que soit l'exercice
    if office:
        texts.update({"@SIE_CODE": office["code"], "@SIE_ADDRESS": "\n".join([office["name"], *office["address"]])})
    digits = {
        "@SIRET": siret, "@SIRET2": siret, "@SIRET3": siret, "@SIREN": siren,
        "@CP": re.sub(r"\D", "", company.postal_code or ""), "@END": end.strftime("%d%m%Y"), "@MONTHS": f"{months:02d}",
        "@VAT_NUMBER": _vat_number(company, siren),
    }
    return texts, digits


def _shareholders(associates: List[dict], capital: float) -> List[dict]:
    rows = []
    for a in associates:
        name = str(a.get("name") or "").strip()
        if not name:
            continue
        pct = float(a.get("shares_pct") or 0.0)
        rows.append({
            "name": name,
            "pct": pct,
            "shares": int(float(a.get("shares_count") or 0)),
            "capital": float(a.get("capital_amount") or 0.0) or round(capital * pct / 100, 2),
            "legal": _is_legal_person(name),
            "manager": "gérant" in str(a.get("role") or "").lower(),
        })
    return rows


def _capital_pages(rows: List[dict]) -> List[Dict[str, Any]]:
    """2059-F / 2033-F : quatre personnes morales et deux personnes physiques par feuille, autant de feuilles que nécessaire."""
    legal, natural = [r for r in rows if r["legal"]], [r for r in rows if not r["legal"]]
    sheets = max(1, -(-len(legal) // 4), -(-len(natural) // 2))
    totals = {
        "@M_COUNT": len(legal), "@P_COUNT": len(natural), "@COUNT": len(rows),
        "@M_SHARES": sum(r["shares"] for r in legal), "@P_SHARES": sum(r["shares"] for r in natural),
        "@SHARES": sum(r["shares"] for r in rows),
    }
    pages = []
    for n in range(sheets):
        page: Dict[str, Any] = dict(totals)
        for kind, group in (("M", legal[n * 4:n * 4 + 4]), ("P", natural[n * 2:n * 2 + 2])):
            for i, r in enumerate(group):
                page.update({f"@{kind}{i}_NAME": r["name"], f"@{kind}{i}_PCT": _percent(r["pct"]), f"@{kind}{i}_SHARES": r["shares"]})
        pages.append(page)
    return pages


def _sci_associate_pages(rows: List[dict], values: Dict[str, dict]) -> List[Dict[str, Any]]:
    """Annexe 2 du 2072 : quatre associés par feuille, avec leur quote-part du résultat."""
    result = values.get("2072-S-SD", {})
    pages = []
    for start in range(0, max(len(rows), 1), 4):
        page: Dict[str, Any] = {}
        for i, r in enumerate(rows[start:start + 4]):
            gross, charges, interest = (round(float(result.get(c) or 0.0) * r["pct"] / 100, 2) for c in ("R1", "R3", "R4"))
            page.update({
                f"@A{i}_NAME": r["name"], f"@A{i}_SHARES": r["shares"], f"@A{i}_CAPITAL": r["capital"],
                f"@A{i}_BRUT": gross, f"@A{i}_CHARGES": charges, f"@A{i}_INTERETS": interest,
                f"@A{i}_NET": gross - charges - interest,
            })
        pages.append(page)
    return pages


def _income_tax_pages(rows: List[dict], own: Dict[str, Any], sole_trader: bool) -> List[Dict[str, Any]]:
    """2031 : cadre E pour les sociétés de personnes (cinq associés par feuille), cadre F pour les entreprises individuelles."""
    if sole_trader:
        # À remplir au-delà de 3 000 € de cadeaux ou de 6 100 € de frais de réception (seuils imprimés au cadre F)
        return [{"F1": own.get("F1") if float(own.get("F1") or 0.0) > 3000 else None, "F2": own.get("F2") if float(own.get("F2") or 0.0) > 6100 else None}]
    result = float(own.get("L4B") or 0.0) - float(own.get("L4D") or 0.0)
    pages = []
    for start in range(0, max(len(rows), 1), 5):
        page: Dict[str, Any] = {"F1": None, "F2": None}
        for i, r in enumerate(rows[start:start + 5]):
            part = round(result * r["pct"] / 100, 2)
            page.update({
                f"@A{i}_NAME": r["name"], f"@A{i}_GERANT": "X" if r["manager"] else "",
                f"@A{i}_BENEFICE": max(0.0, part), f"@A{i}_DEFICIT": max(0.0, -part),
            })
        pages.append(page if not start else {**page, "@ONLY_PAGES": [-1]})  # feuilles suivantes : la 2031 bis seule
    return pages


def _form_sheets(form: str, values: Dict[str, dict], company: Any, associates: List[dict], accountant: str) -> List[Dict[str, Any]]:
    """Contenu propre à chaque formulaire ; plusieurs feuilles quand un cadre ne suffit pas."""
    own = values.get(form, {})
    if form in FILING_DELAY:
        return [own]
    rows = _shareholders(associates, float(company.capital_social or 0.0))
    extra: Dict[str, Any] = {"@ACCOUNTANT": accountant, "@ACTIVITY": company.activity_description or ""}
    if form in ("2033-F-SD", "2059-F-SD"):
        return [{**extra, **p} for p in _capital_pages(rows)]
    if form == "2072-S-A2-SD":
        return [{**extra, **p} for p in _sci_associate_pages(rows, values)]
    if form == "2031-SD":
        sole_trader = (company.legal_form or "").strip().upper() in ("EI", "EIRL", "MICRO", "AUTO-ENTREPRENEUR")
        return [{**extra, **p} for p in _income_tax_pages(rows, own, sole_trader)]
    if form == "2035-SD":
        result, year = float(own.get("RES_BNC") or 0.0), float(own.get("AMORT_EXO") or 0.0)
        extra.update({
            "@BENEFICE": max(0.0, result), "@DEFICIT": max(0.0, -result), "@AMORT_TOTAL": year, "@AMORT_NET": year,
            "@AMORT_ANTERIEUR": max(0.0, float(own.get("AMORT_CUM") or 0.0) - year),
        })
    if form == "2065-bis-SD":
        extra["@H1_TOTAL"] = own.get("H1")
        if company.tax_regime != "REEL_SIMPLIFIE":  # cadre réservé au régime simplifié
            extra["H2"] = None
    if form in ("2072-S-SD", "2072-C-SD"):
        extra.update({"@A1_COUNT": 1, "@A2_COUNT": max(1, -(-len(rows) // 4)), "@ASSOC_COUNT": len(rows)})
    if form == "2072-C-SD":
        sheets = _sci_associate_pages(rows, values)
        extra.update(sheets[0])
        # Les associés suivants reprennent les deux pages de l'annexe 2
        return [extra] + [{"@ONLY_PAGES": [8, 9], **extra, **{k: None for k in sheets[0]}, **s} for s in sheets[1:]]
    return [extra]


def _draw_cell(c: canvas.Canvas, height: float, box: List[float], value: Any, size: float = SIZE) -> None:
    text = _printable(value)
    if not text:
        return
    left, top, right, bottom = box
    if "\n" in text:
        lines = text.split("\n")
        step = min(SIZE + 2, (bottom - top) / len(lines))
        start = (top + bottom - step * len(lines)) / 2
        for n, line in enumerate(lines):
            _draw_cell(c, height, [left, start + n * step, right, start + (n + 1) * step], line, min(SIZE, step - 1.2))
        return
    while size > MIN_SIZE and stringWidth(text, FONT, size) > right - left - 4:
        size -= 0.25
    if not isinstance(value, (int, float)):
        while len(text) > 1 and stringWidth(text, FONT, size) > right - left - 2:
            text = text[:-1]
    c.setFont(FONT, size)
    baseline = height - (top + bottom) / 2 - size * 0.35
    if isinstance(value, (int, float)):
        c.drawRightString(right - 2.5, baseline, text)
    elif len(text) <= 2:
        c.drawCentredString((left + right) / 2, baseline, text)
    else:
        c.drawString(left + 2.5, baseline, text)


def _draw_digits(c: canvas.Canvas, height: float, comb: dict, digits: str) -> None:
    if len(digits) != len(comb["x"]):  # numéro absent ou incomplet : la case reste vide
        return
    top, bottom = comb["y"]
    size = min(SIZE, bottom - top + 1)
    c.setFont(FONT, size)
    for x, digit in zip(comb["x"], digits):
        c.drawCentredString(x, height - (top + bottom) / 2 - size * 0.35, digit)


def _lookup(key: str, form: str, sheet: Dict[str, Any], texts: Dict[str, Any], values: Dict[str, dict]) -> Any:
    if key in sheet:
        return sheet[key]
    if key.startswith("@"):
        return texts.get(key)
    if key.startswith("="):  # report d'une case d'un autre cadre
        source, _, zone = key[1:].rpartition(":")
        return values.get(source or form, {}).get(zone)
    own = values.get(form, {})
    if key.endswith("_NET") and key not in own:  # ligne sans amortissement : le net est le brut
        return own.get(key[:-4])
    return own.get(key)


def render_official_forms(
    form_codes: List[str],
    edition: dict,
    values: Dict[str, Dict[str, Any]],
    company: Any,
    fy: Any,
    associates: Optional[List[dict]] = None,
    accountant: str = "",
) -> bytes:
    """PDF des formulaires demandés, sur les pages officielles de l'édition."""
    year = int(edition["edition"])
    positions = _positions(year)
    writer = PdfWriter()
    readers: Dict[str, PdfReader] = {}
    texts, digits = _common_fields(company, fy)
    warning = "" if edition.get("status") == "OFFICIELLE" else edition.get("label", "")
    for form in form_codes:
        spec = positions[form]
        first_reader = readers.setdefault(spec["pdf"], PdfReader(io.BytesIO(_pages(year, spec["pdf"]))))
        start = len(writer.pages)
        for number, sheet in enumerate(_form_sheets(form, values, company, associates or [], accountant)):
            # Une page lue deux fois dans le même lecteur serait partagée : la feuille suivante écrirait sur la première
            source = PdfReader(io.BytesIO(_pages(year, spec["pdf"]))) if number else first_reader
            only = sheet.get("@ONLY_PAGES")
            for n, index in enumerate(spec["pages"]):
                if only and n not in only and n - len(spec["pages"]) not in only:
                    continue
                page = writer.add_page(source.pages[index])
                width, height = float(page.mediabox.width), float(page.mediabox.height)
                layer = io.BytesIO()
                c = canvas.Canvas(layer, pagesize=(width, height))
                c.setFillColorRGB(*INK)
                for key, (on_page, *box) in spec["zones"].items():
                    if on_page == n:
                        _draw_cell(c, height, box, _lookup(key, form, sheet, texts, values))
                for key, comb in spec["combs"].items():
                    if comb["page"] == n:
                        _draw_digits(c, height, comb, digits.get(key) or sheet.get(key, ""))
                if warning:
                    c.setFillColorRGB(0.75, 0.1, 0.1)
                    c.setFont("Helvetica-Bold", 7.5)
                    c.drawCentredString(width / 2, 10 if spec["pdf"] == "liasse" else 4, warning.encode("cp1252", "replace").decode("cp1252"))
                c.save()
                page.merge_page(PdfReader(io.BytesIO(layer.getvalue())).pages[0])
        writer.add_outline_item(form, start)
    out = io.BytesIO()
    writer.compress_identical_objects()
    writer.write(out)
    return out.getvalue()
