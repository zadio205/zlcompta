"""Devis à remettre au client : mêmes polices et même présentation que la facture, avec la validité et l'accord à signer."""
import io
from typing import List, Optional
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..models import CommercialDoc, Company, ThirdParty
from .facturx import _seller_identity
from .invoice_lines import InvoiceLine, vat_breakdown
from .logo import printed_logo
from .pdf_engine import BORDER, FOREST, PISTACHE, PISTACHE_LIGHT, _day, _embed_fonts, _printed_number


def _money(value: float) -> str:
    return f"{_printed_number(value)}\u00a0€"


def build_quote_pdf(company: Company, client: ThirdParty, quote: CommercialDoc, lines: List[InvoiceLine], logo: Optional[bytes] = None) -> bytes:
    regular, bold = _embed_fonts()
    text = ParagraphStyle("quote", fontName=regular, fontSize=8.5, leading=12, textColor=FOREST)
    right = ParagraphStyle("quote-r", parent=text, alignment=2)
    strong = ParagraphStyle("quote-b", parent=text, fontName=bold)
    strong_right = ParagraphStyle("quote-br", parent=strong, alignment=2)
    title = ParagraphStyle("quote-t", parent=strong, fontSize=17, leading=22)
    small = ParagraphStyle("quote-s", parent=text, fontSize=7.5, leading=10.5, textColor=colors.HexColor("#4B5E50"))

    def p(value, style=text):
        return Paragraph(escape(str(value)), style)

    def party(label: str, who, *extra: str) -> list:
        place = " ".join(filter(None, [who.postal_code, who.city]))
        siren = f"SIREN {who.siren}" if who.siren else ""
        vat = f"TVA {who.tva_intracom}" if who.tva_intracom else ""
        return [p(label, small), p(who.name, strong), *(p(row) for row in (who.address, place, siren, vat, *extra) if row)]

    font = ("FONTNAME", (0, 0), (-1, -1), regular)
    bare = TableStyle([font, ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)])
    head = Table(
        [[p(f"Devis {quote.doc_number}", title), [p(f"Date : {_day(quote.issue_date)}", right), p(f"Valable jusqu'au : {_day(quote.due_date)}", right)]]],
        colWidths=[95 * mm, 79 * mm], style=bare,
    )
    parties = Table([[party("Vendeur", company, _seller_identity(company)), party("Client", client)]], colWidths=[87 * mm, 87 * mm], style=bare)

    rows = [[p("Désignation", strong), *(p(h, strong_right) for h in ("Quantité", "Prix unitaire HT", "TVA", "Total HT"))]]
    for l in lines:
        rows.append([p(l.description), p(_printed_number(l.quantity, 0), right), p(_money(l.unit_price), right), p(f"{_printed_number(l.tva_rate, 0)}\u00a0%", right), p(_money(l.amount_ht), right)])
    table = Table(rows, colWidths=[78 * mm, 20 * mm, 30 * mm, 16 * mm, 30 * mm], repeatRows=1, style=TableStyle([
        font, ("BACKGROUND", (0, 0), (-1, 0), PISTACHE_LIGHT), ("LINEBELOW", (0, 0), (-1, -1), 0.4, BORDER), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))

    breakdown = vat_breakdown(lines)
    sums = [["Total HT", quote.amount_ht]] + [[f"TVA {_printed_number(t.rate, 0)}\u00a0% sur {_money(t.base)}", t.tva] for t in breakdown if t.rate]
    totals = Table(
        [[p(label, right), p(_money(value), right)] for label, value in sums] + [[p("Total TTC", strong_right), p(_money(quote.amount_ttc), strong_right)]],
        colWidths=[60 * mm, 34 * mm], hAlign="RIGHT", style=TableStyle([font, ("LINEABOVE", (0, -1), (-1, -1), 1, PISTACHE), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]),
    )
    terms = 30 if client.payment_terms_days is None else client.payment_terms_days
    notes = [f"Règlement : {f'{terms} jours après la date de facture' if terms else 'à réception de la facture'}."]
    if (company.tva_regime or "").upper().startswith("FRANCHISE"):
        notes.append("TVA non applicable, art. 293 B du CGI")
    agreement = Table(
        [[[p("Bon pour accord", strong), p("Date, nom et signature du client, précédés de la mention « Bon pour accord » :", small)]]],
        colWidths=[94 * mm], rowHeights=[34 * mm], hAlign="RIGHT", style=TableStyle([font, ("BOX", (0, 0), (-1, -1), 0.6, BORDER), ("VALIGN", (0, 0), (-1, -1), "TOP")]),
    )
    story = [*printed_logo(logo), head, Spacer(1, 6 * mm), parties, Spacer(1, 6 * mm), p(quote.description or "", strong), Spacer(1, 3 * mm), table, Spacer(1, 4 * mm), totals, Spacer(1, 6 * mm)]
    story += [p(note, small) for note in notes] + [Spacer(1, 6 * mm), KeepTogether([agreement])]
    out = io.BytesIO()
    SimpleDocTemplate(
        out, pagesize=A4, initialFontName=regular, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=16 * mm,
        title=f"Devis {quote.doc_number}", author=company.name,
    ).build(story)
    return out.getvalue()
