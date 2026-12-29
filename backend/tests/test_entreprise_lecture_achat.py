"""Facture d'achat ajoutée au formulaire : ce qui y est lu, et ce qui reste vide faute d'être écrit."""
import io
from datetime import date, timedelta
from pathlib import Path

import pytest
import reportlab
from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.main import app
from app.services.ocr_engine import get_ocr_engine_status, parse_french_invoice_fields

from helpers import new_company, random_siren

SCIERIE = "552100554"  # SIREN dont la clé est juste


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def shop(client):
    company = new_company(client, name="Menuiserie Lafarge", initial_millesime=date.today().year)
    return f"/api/companies/{company['id']}/entreprise", company


def _pdf(*lines):
    """PDF d'une page ; une ligne en deux morceaux place le second dans la colonne de droite."""
    out = io.BytesIO()
    page, y = canvas.Canvas(out, pagesize=A4), 800
    for line in lines:
        for text, x in zip(line if isinstance(line, tuple) else (line,), (50, 330)):
            page.drawString(x, y, text)
        y -= 18
    page.save()
    return out.getvalue()


def _send(client, shop, content, filename="facture.pdf"):
    return client.post(f"{shop[0]}/achats/lecture", files={"file": (filename, content, "application/octet-stream")})


def _read(client, shop, *lines):
    res = _send(client, shop, _pdf(*lines))
    assert res.status_code == 200, res.text
    return res.json()


INVOICE = (
    "Scierie du Nord", "12 rue des Pins", "59000 Lille", "SIREN 552 100 554", "Facture N° F-2041",
    "Date de facture : 03/03/2026", "Date d'échéance : 02/04/2026", "Client", "Menuiserie Lafarge", "1 rue de la Paix", "75002 Paris",
    "Désignation Quantité Prix Total HT", "Planches de chêne 10 184,00 1 840,00", "Total HT 1 840,00 €", "TVA 20 % 368,00 €", "Total TTC 2 208,00 €",
)


def test_the_invoice_fills_the_whole_form(client, shop):
    read = _read(client, shop, *INVOICE)
    assert read["supplier"] == {"name": "Scierie du Nord", "siren": SCIERIE}
    assert (read["supplier_id"], read["number"], read["issue_date"], read["due_date"]) == (None, "F-2041", "2026-03-03", "2026-04-02")
    assert (read["amount_ht"], read["tva_rate"], read["amount_tva"]) == (1840.0, 20.0, 368.0)
    assert read["warnings"] == []


def test_reading_records_nothing(client, shop):
    _read(client, shop, *INVOICE)
    assert client.get(f"{shop[0]}/achats").json()["items"] == []
    assert client.get(f"{shop[0]}/fournisseurs").json() == []
    assert client.get(f"/api/companies/{shop[1]['id']}/v3/ged").json() == []


def test_what_is_not_written_stays_empty(client, shop):
    read = _read(client, shop, "Scierie du Nord", "Merci de votre confiance et à bientôt dans nos locaux")
    assert {k: read[k] for k in ("number", "issue_date", "due_date", "amount_ht", "tva_rate", "amount_tva", "nature")} == dict.fromkeys(
        ("number", "issue_date", "due_date", "amount_ht", "tva_rate", "amount_tva", "nature"))


def test_an_unreadable_file_leaves_the_form_empty(client, shop):
    res = _send(client, shop, b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF")
    assert res.status_code == 200, res.text
    read = res.json()
    assert read["supplier"] is None and read["supplier_id"] is None and read["number"] is None and read["amount_ht"] is None


@pytest.mark.parametrize("written, expected", [
    (("Total HT 1200,00", "TVA 20,00 % 240,00", "Total TTC 1440,00"), (1200.0, 20.0, 240.0)),
    (("Total H.T. : 1 200,00 €", "T.V.A. 20 % : 240,00 €", "Total T.T.C. : 1 440,00 €"), (1200.0, 20.0, 240.0)),
    (("Total HT 1.200,00 EUR", "Total TVA 240,00 EUR", "Net à payer 1.440,00 EUR"), (1200.0, 20.0, 240.0)),
    (("Montant total HT (EUR) 100,00", "Montant TVA 5,50", "Montant total TTC (EUR) 105,50"), (100.0, 5.5, 5.5)),
    (("Total hors taxes € 100.00", "Total toutes taxes comprises € 110.00"), (100.0, 10.0, 10.0)),
    # Deux taux : la TVA écrite l'emporte sur le calcul
    (("Total HT 300,00", "TVA 20 % 20,00", "TVA 10 % 20,00", "Total TVA 40,00", "Total TTC 340,00"), (300.0, 13.33, 40.0)),
    # Un acompte déjà versé ne réduit pas la dépense
    (("Total HT 1 000,00", "TVA 20 % 200,00", "Total TTC 1 200,00", "Acompte versé 500,00", "Net à payer 700,00"), (1000.0, 20.0, 200.0)),
    (("Total HT 450,00", "TVA non applicable, art. 293 B du CGI", "Net à payer 450,00"), (450.0, 0.0, 0.0)),
    # Libellés d'un côté, montants de l'autre : ils ne se rejoignent que par le calcul
    (("Total HT", "TVA 20 %", "Total TTC", "1 200,00", "240,00", "1 440,00"), (1200.0, 20.0, 240.0)),
])
def test_amounts_as_french_invoices_write_them(client, shop, written, expected):
    read = _read(client, shop, "Scierie du Nord", "Facture N° F-1 du 03/03/2026", *written)
    assert (read["amount_ht"], read["tva_rate"], read["amount_tva"]) == expected
    assert read["warnings"] == []


def test_a_lone_total_is_split_at_20_percent_and_says_so(client, shop):
    read = _read(client, shop, "Station du Port", "Ticket du 03/03/2026", "Total TTC 60,00 €")
    assert (read["amount_ht"], read["tva_rate"], read["amount_tva"]) == (50.0, 20.0, 10.0)
    assert any("20 %" in w for w in read["warnings"])


@pytest.mark.parametrize("written, issued, due", [
    (("Date d'émission : 3 mars 2026", "À payer avant le 15 avril 2026"), "2026-03-03", "2026-04-15"),
    (("Échéance 02/04/2026", "Date 03/03/2026"), "2026-03-03", "2026-04-02"),
    (("Date de facture Date d'échéance", "03/03/2026 02/04/2026"), "2026-03-03", "2026-04-02"),
    (("Facture du 3/3/26", "Règlement à 45 jours"), "2026-03-03", "2026-04-17"),
    (("Émise le 1er mars 2026", "Conditions de paiement : 30 jours fin de mois"), "2026-03-01", "2026-03-31"),
    (("Date : 03/03/2026", "Paiement à réception de facture"), "2026-03-03", "2026-03-03"),
    (("Facture du 05/03/2026", "Prélèvement le 20 mars 2026"), "2026-03-05", "2026-03-20"),
    (("Commande du 10/02/2026", "Date de facture : 03/03/2026"), "2026-03-03", None),
])
def test_dates_as_french_invoices_write_them(client, shop, written, issued, due):
    read = _read(client, shop, "Scierie du Nord", "Facture N° F-1", *written, "Total TTC 120,00")
    assert (read["issue_date"], read["due_date"]) == (issued, due)


@pytest.mark.parametrize("lines, name, siren, number", [
    ((("Orange", "Facture n° 0123456789"), "Orange SA au capital de 10 640 226 396 € - 380 129 866 RCS Nanterre"), "Orange", "380129866", "0123456789"),
    (("FACTURE", ("QUINCAILLERIE MARTIN", "N° Q-771"), "SIRET : 552 100 554 00013"), "QUINCAILLERIE MARTIN", SCIERIE, "Q-771"),
    (("Adobe Systems", "Invoice Number: IEE2026001234"), "Adobe Systems", "", "IEE2026001234"),
    (("Énergie Plus", "Facture EP-1107 du 01/12/2025"), "Énergie Plus", "", "EP-1107"),
])
def test_who_and_which_invoice_in_other_layouts(client, shop, lines, name, siren, number):
    read = _read(client, shop, *lines, "Total TTC 120,00")
    assert (read["supplier"], read["number"]) == ({"name": name, "siren": siren}, number)


def _known_supplier(client, shop, name, siren, nature="MATIERES"):
    res = client.post(f"{shop[0]}/achats", json={
        "supplier": {"name": name, "siren": siren}, "number": "F-1", "issue_date": str(date.today()), "amount_ht": 10, "nature": nature})
    assert res.status_code == 200, res.text
    return res.json()["supplier_id"]


def test_a_known_supplier_is_chosen_with_its_usual_nature(client, shop):
    known = _known_supplier(client, shop, "Scierie Nord et Fils", SCIERIE)
    read = _read(client, shop, *INVOICE)
    assert (read["supplier_id"], read["nature"]) == (known, "MATIERES")


def test_a_known_supplier_is_found_by_its_name_alone(client, shop):
    known = _known_supplier(client, shop, "Scierie du Nord", "", "SOUS_TRAITANCE")
    read = _read(client, shop, "Tél. 03 20 00 00 00", "SCIERIE DU NORD", "Facture N° F-9", "Total TTC 120,00")
    assert (read["supplier_id"], read["nature"]) == (known, "SOUS_TRAITANCE")


@pytest.mark.parametrize("name, nature", [("Orange Business", "TELECOM"), ("EDF Entreprises", "ENERGIE"), ("Allianz Assurance", "ASSURANCE")])
def test_the_nature_of_a_new_supplier_comes_from_the_invoice(client, shop, name, nature):
    assert _read(client, shop, name, "Facture N° F-1", "Total TTC 120,00")["nature"] == nature


def test_our_own_siren_is_never_taken_for_the_supplier(client, shop):
    read = _read(client, shop, "Scierie du Nord", f"SIREN client {shop[1]['siren']}", f"SIREN {shop[1]['siren']}", "RCS Lille 552 100 554", "Facture N° F-1", "Total TTC 120,00")
    assert read["supplier"]["siren"] == SCIERIE


def test_a_sale_is_not_filled_as_a_purchase(client, shop):
    read = _read(client, shop, "Menuiserie Lafarge", f"SIREN {shop[1]['siren']}", "Facture N° FAC-1", "Client", "Hôtel du Port", "Total HT 100,00", "Total TTC 120,00")
    assert read["supplier"] is None
    assert any("votre entreprise" in w for w in read["warnings"])


def test_a_credit_note_is_announced_and_not_filled(client, shop):
    read = _read(client, shop, "Scierie du Nord", "Avoir N° AV-12 du 03/03/2026", "Total HT -100,00", "Total TTC -120,00")
    assert read["amount_ht"] is None
    assert any("avoir" in w for w in read["warnings"])


def test_an_invoice_already_recorded_is_announced(client, shop):
    _known_supplier(client, shop, "Scierie du Nord", SCIERIE)
    read = _read(client, shop, "Scierie du Nord", "SIREN 552 100 554", "Facture N° F-1", "Total TTC 120,00")
    assert any("déjà enregistrée" in w for w in read["warnings"])


def test_an_electronic_invoice_is_read_exactly(client, shop):
    """Facture émise par un autre dossier ZLCompta, reçue en Factur-X."""
    seller = new_company(client, name="Scierie Électronique", initial_millesime=date.today().year)
    root, fy = f"/api/companies/{seller['id']}", seller["fiscal_years"][0]
    client.put(f"{root}/profile", json={"address": "1 rue du Bois", "postal_code": "59000", "city": "Lille"})
    buyer = client.post(f"{root}/entreprise/clients", json={"name": "Menuiserie Lafarge", "siren": shop[1]["siren"], "address": "1 rue de la Paix", "postal_code": "75002", "city": "Paris"}).json()
    today = date.today()
    doc = client.post(f"{root}/v3/crm/documents", json={
        "fiscal_year_id": fy["id"], "third_party_id": buyer["id"], "doc_type": "FACTURE", "issue_date": str(today), "due_date": str(today + timedelta(days=30)),
        "description": "Bois", "lines": [{"description": "Bois", "quantity": 1, "unit_price": 1234.5, "tva_rate": 10}]})
    assert doc.status_code == 200, doc.text
    invoices = client.get(f"{root}/facturx").json()
    pdf = client.get(f"{root}/facturx/{invoices[0]['id']}/pdf")
    assert pdf.content.startswith(b"%PDF-"), pdf.text[:300]
    res = _send(client, shop, pdf.content)
    assert res.status_code == 200, res.text
    read = res.json()
    assert read["supplier"] == {"name": "Scierie Électronique", "siren": seller["siren"]}
    assert (read["number"], read["issue_date"], read["due_date"]) == (doc.json()["doc_number"], str(today), str(today + timedelta(days=30)))
    assert (read["amount_ht"], read["tva_rate"], read["amount_tva"]) == (1234.5, 10.0, 123.45)


@pytest.mark.skipif(not {"apple_vision_macos", "rapidocr_onnx", "tesseract"} & {k for k, v in get_ocr_engine_status()["engines"].items() if v}, reason="aucune lecture d'image ici")
@pytest.mark.parametrize("kind, name", [("JPEG", "IMG_2041"), ("PNG", "photo.png")])
def test_a_photo_is_read_whatever_its_name(client, shop, kind, name):
    from PIL import Image, ImageDraw, ImageFont

    font_file = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"

    picture = Image.new("RGB", (1240, 1500), "white")
    pen, font = ImageDraw.Draw(picture), ImageFont.truetype(str(font_file), 34)
    for row, line in enumerate(INVOICE):
        pen.text((80, 60 + row * 80), line, font=font, fill="black")
    out = io.BytesIO()
    picture.save(out, kind)
    res = _send(client, shop, out.getvalue(), name)
    assert res.status_code == 200, res.text
    read = res.json()
    assert (read["number"], read["amount_ht"], read["amount_tva"]) == ("F-2041", 1840.0, 368.0)
    # Si le mode précis de macOS est en panne, la date peut manquer, jamais être fausse, et l'utilisateur est averti
    less_sure = any("moins sûre" in w for w in read["warnings"])
    assert read["issue_date"] == "2026-03-03" or (less_sure and read["issue_date"] is None)


@pytest.mark.parametrize("content", [b"PK\x03\x04 un classeur", b""])
def test_other_files_are_refused(client, shop, content):
    assert _send(client, shop, content).status_code == 400


def test_the_cabinet_reads_unspaced_amounts_too():
    """« 1200,00 » était lu 200,00, et « 1.200,00 » 1,20."""
    for ht, ttc in (("1000,00", "1200,00"), ("1.000,00", "1.200,00"), ("1 000,00", "1 200,00")):
        read = parse_french_invoice_fields(f"Scierie du Nord\nFacture N° F-12\nTotal HT {ht} €\nTVA 20,00 % 200,00 €\nTotal TTC {ttc} €", "x.pdf", "essai", 1.0)
        assert (read["amount_ht"], read["amount_tva"], read["amount_ttc"]) == (1000.0, 200.0, 1200.0)
