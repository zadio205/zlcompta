"""
Moteur d'Éditions PDF Officielles (ReportLab) & Factur-X Hybride PDF/A-3 (factur-x + pikepdf).
Génère des PDF haute fidélité aux couleurs Vert Pistache / Forêt ZLCompta pour :
- Bilan, Compte de Résultat, Balance Générale, Grand Livre
- Liasse Fiscale & Tous les Formulaires Fiscaux (2571, 2572-SD, 2573-SD, 2069-RCI/A/M, 1329, 2502, 2067, 2054-2059)
- Les 5 États d'Immobilisations (Dotations, Rapprochement Immo/Compta, Inventaire, Plan pluriannuel, Cessions)
- État de Rapprochement Bancaire
- Facture Factur-X Hybride PDF/A-3 embarquant réellement `factur-x.xml` (EN 16931)
"""
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import List, Optional, Tuple
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .cii import parse_cii, read_sheet
from .logo import printed_logo

try:
    from facturx import generate_from_binary, get_facturx_xml_from_pdf
except Exception:
    generate_from_binary = None
    get_facturx_xml_from_pdf = None

FOREST = colors.HexColor("#14291A")
PISTACHE = colors.HexColor("#65A30D")
PISTACHE_LIGHT = colors.HexColor("#ECFCCB")
ROW_ALT = colors.HexColor("#F8FAF5")
BORDER = colors.HexColor("#DCE6D2")


def _eur(val: float) -> str:
    return f"{val:,.2f} €".replace(",", " ").replace(".", ",")


def build_table_pdf(
    title: str,
    subtitle: str,
    company_header: str,
    headers: List[str],
    rows: List[List[str]],
    col_widths: List[float] | None = None,
    landscape_mode: bool = False,
    footer_note: str = "Édité par ZLCompta — Normes Françaises PCG 2025 (ANC 2022-06)",
) -> bytes:
    buf = io.BytesIO()
    page_size = landscape(A4) if landscape_mode else A4
    doc = SimpleDocTemplate(
        buf,
        pagesize=page_size,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=title,
        author="ZLCompta",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("ZTitle", parent=styles["Heading1"], fontSize=14, textColor=FOREST, spaceAfter=2)
    sub_style = ParagraphStyle("ZSub", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#4B6351"), spaceAfter=6)
    meta_style = ParagraphStyle("ZMeta", parent=styles["Normal"], fontSize=8, textColor=PISTACHE, spaceAfter=2)

    story = [
        Paragraph(company_header, meta_style),
        Paragraph(title, title_style),
        Paragraph(f"{subtitle} • Généré le {datetime.utcnow().strftime('%d/%m/%Y à %H:%M UTC')}", sub_style),
        Spacer(1, 3 * mm),
    ]

    data = [headers] + (rows if rows else [["Aucune donnée pour cette période"] + [""] * (len(headers) - 1)])
    tbl = Table(data, colWidths=col_widths, repeatRows=1)
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), FOREST),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 8),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), 7.8),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
        ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    # Right-align numeric-looking columns (heuristic: columns after index 1 or containing €)
    if rows:
        for col_idx in range(len(headers)):
            if any("€" in str(r[col_idx]) or "%" in str(r[col_idx]) for r in rows[:5] if col_idx < len(r)):
                style_cmds.append(("ALIGN", (col_idx, 0), (col_idx, -1), "RIGHT"))
    tbl.setStyle(TableStyle(style_cmds))
    story.append(tbl)
    story.append(Spacer(1, 5 * mm))
    story.append(Paragraph(footer_note, ParagraphStyle("ZFoot", parent=styles["Normal"], fontSize=7, textColor=colors.grey)))
    doc.build(story)
    return buf.getvalue()


_FONTS = ("Vera", "VeraBd")


def _embed_fonts() -> tuple[str, str]:
    """Polices livrées avec ReportLab et incorporées au PDF : la facture se lit de la même façon partout."""
    for name in _FONTS:
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, f"{name}.ttf"))
    return _FONTS


def _printed_number(raw, decimals: int = 2) -> str:
    """« 1 234,50 » ; les décimales au-delà du centime ne s'affichent que si elles existent."""
    if raw in (None, ""):
        return ""
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        return str(raw)
    text = f"{value:,.{max(decimals, 4)}f}"
    whole, fraction = text.split(".")
    fraction = fraction.rstrip("0").ljust(decimals, "0")
    return whole.replace(",", "\u00a0") + (f",{fraction}" if fraction else "")


def _day(value) -> str:
    return value.strftime("%d/%m/%Y") if value else ""


def build_invoice_pdf(xml_payload: str, logo: Optional[bytes] = None) -> bytes:
    """Facture lisible, tirée du XML enregistré : les deux versions disent exactement la même chose."""
    inv, sheet = parse_cii(xml_payload), read_sheet(xml_payload)
    regular, bold = _embed_fonts()
    text = ParagraphStyle("inv", fontName=regular, fontSize=8.5, leading=12, textColor=FOREST)
    right = ParagraphStyle("inv-r", parent=text, alignment=2)
    strong = ParagraphStyle("inv-b", parent=text, fontName=bold)
    strong_right = ParagraphStyle("inv-br", parent=strong, alignment=2)
    title = ParagraphStyle("inv-t", parent=strong, fontSize=17, leading=22)
    small = ParagraphStyle("inv-s", parent=text, fontSize=7.5, leading=10.5, textColor=colors.HexColor("#4B5E50"))

    def p(value, style=text):
        return Paragraph(escape(str(value)), style)

    def money(value) -> str:
        return f"{_printed_number(value)}\u00a0{'€' if inv.currency in ('', 'EUR') else inv.currency}"

    def party(label: str, name: str, rows: list) -> list:
        return [p(label, small), p(name, strong), *(p(r) for r in rows)]

    kind = "Avoir" if inv.is_credit_note else "Facture d'acompte" if inv.is_prepayment else "Facture"
    period = " au ".join(filter(None, map(_day, sheet.period)))
    dates = [("Date de facture", _day(inv.issue_date)), ("Période", period), ("Livraison ou fin de la prestation", _day(sheet.delivery_date)), ("Échéance", _day(inv.due_date))]
    head = Table(
        [[p(f"{kind} {inv.number}", title), [p(f"{label} : {day}", right) for label, day in dates if day]]],
        colWidths=[95 * mm, 79 * mm],
    )
    parties = Table([[party("Vendeur", inv.seller.name, sheet.seller), party("Client", inv.buyer.name, sheet.buyer)]], colWidths=[87 * mm, 87 * mm])
    font = ("FONTNAME", (0, 0), (-1, -1), regular)  # même les cellules sans texte propre : aucune police non incorporée
    for table in (head, parties):
        table.setStyle(TableStyle([font, ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))

    rows = [[p("Désignation", strong), *(p(h, strong_right) for h in ("Quantité", "Prix unitaire HT", "TVA", "Total HT"))]]
    for name, quantity, price, rate, total in sheet.lines:
        rows.append([p(name), p(_printed_number(quantity, 0), right), p(money(price) if price else "", right), p(f"{_printed_number(rate, 0)}\u00a0%" if rate else "", right), p(money(total) if total else "", right)])
    lines = Table(rows, colWidths=[78 * mm, 20 * mm, 30 * mm, 16 * mm, 30 * mm], repeatRows=1)
    lines.setStyle(TableStyle([
        font,
        ("BACKGROUND", (0, 0), (-1, 0), PISTACHE_LIGHT), ("LINEBELOW", (0, 0), (-1, -1), 0.4, BORDER), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))

    totals = [["Total HT", money(inv.amount_ht)]]
    for tax in inv.taxes:
        rate = f" {_printed_number(tax.rate, 0)}\u00a0%" if tax.rate is not None else ""
        totals.append([f"TVA{rate} sur {money(tax.basis)}", money(tax.amount)])
    if not inv.taxes:
        totals.append(["TVA", money(inv.amount_tva or 0)])
    totals = [[p(a, right), p(b, right)] for a, b in totals] + [[p("Total TTC", strong_right), p(money(inv.amount_ttc), strong_right)]]
    total_table = Table(totals, colWidths=[60 * mm, 34 * mm], hAlign="RIGHT")
    total_table.setStyle(TableStyle([font, ("LINEABOVE", (0, -1), (-1, -1), 1, PISTACHE), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))

    story = [*printed_logo(logo), head, Spacer(1, 6 * mm), parties, Spacer(1, 8 * mm), lines, Spacer(1, 4 * mm), total_table, Spacer(1, 8 * mm)]
    story += [p(note, small) for note in (*sheet.exemptions, *sheet.notes)]
    buf = io.BytesIO()
    margins = {"leftMargin": 18 * mm, "rightMargin": 18 * mm, "topMargin": 18 * mm, "bottomMargin": 16 * mm}
    SimpleDocTemplate(buf, pagesize=A4, initialFontName=regular, **margins).build(story)
    return buf.getvalue()


def build_facturx_hybrid_pdf(xml_payload: str, logo: Optional[bytes] = None) -> bytes:
    """Facture lisible, avec le fichier `factur-x.xml` d'origine joint à l'intérieur."""
    visual_pdf = build_invoice_pdf(xml_payload, logo)
    inv = parse_cii(xml_payload)
    if generate_from_binary is None:
        return visual_pdf

    xml_bytes = xml_payload.encode("utf-8")
    hybrid_pdf = generate_from_binary(
        visual_pdf,
        xml_bytes,
        flavor="factur-x",
        level="en16931",
        check_xsd=False,  # déjà contrôlé à la création ; un fichier reçu est rejoint tel quel
        pdf_metadata={
            "author": inv.seller.name,
            "title": f"Facture Factur-X {inv.number}",
            "subject": f"Facture électronique EN 16931 {inv.number}",
            "keywords": "Factur-X, EN 16931, ZLCompta",
        },
    )
    return hybrid_pdf


def extract_facturx_from_pdf(pdf_bytes: bytes) -> Tuple[str, str]:
    if get_facturx_xml_from_pdf is None:
        raise RuntimeError("La bibliothèque factur-x n'est pas disponible.")
    filename, xml_bytes = get_facturx_xml_from_pdf(io.BytesIO(pdf_bytes), check_xsd=False)
    if not xml_bytes:
        raise ValueError("Aucun fichier XML Factur-X embarqué trouvé dans ce PDF.")
    return filename or "factur-x.xml", xml_bytes.decode("utf-8")
