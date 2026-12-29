"""Logo de l'entreprise : déposé une fois, imprimé sur les devis et les factures de vente."""
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader

from app.main import app

from helpers import SALE, new_company

LINES = [{"description": "Pose", "quantity": 4, "unit_price": 50, "tva_rate": 20}]
BUYER = {"name": "Hôtel du Port", "address": "2 rue du Port", "postal_code": "69002", "city": "Lyon"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def shop(client):
    company = new_company(client, name="Menuiserie Lafarge", initial_millesime=2025)
    return f"/api/companies/{company['id']}", company


def _image(kind="PNG", size=(400, 200), color=(200, 30, 30), mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, kind)
    return out.getvalue()


def _put(client, shop, content, name="logo.png", mime="image/png"):
    return client.put(f"{shop[0]}/entreprise/logo", files={"file": (name, content, mime)})


def _shown(client, shop):
    res = client.get(f"{shop[0]}/entreprise/logo")
    assert res.status_code == 200 and res.headers["content-type"] == "image/png", res.text
    return Image.open(io.BytesIO(res.content))


def _pictures(pdf):
    return [i for page in PdfReader(io.BytesIO(pdf)).pages for i in page.images]


def _quote_pdf(client, shop):
    buyer = client.post(f"{shop[0]}/entreprise/clients", json=BUYER).json()
    deal = client.post(f"{shop[0]}/entreprise/affaires", json={"title": "Pose", "client_id": buyer["id"]}).json()
    quote = client.post(f"{shop[0]}/entreprise/affaires/{deal['id']}/devis", json={"lines": LINES, "issue_date": "2025-06-02"}).json()
    return client.get(f"{shop[0]}/entreprise/devis/{quote['id']}/pdf").content


def _facturx_pdf(client, shop, direction):
    body = {
        "fiscal_year_id": shop[1]["fiscal_years"][0]["id"], "direction": direction, "invoice_number": "F-1", "issue_date": "2025-06-02", "due_date": "2025-07-02",
        "counterparty_name": "Hôtel du Port", "amount_ht": 200, "tva_rate": 20, **SALE,
    }
    res = client.post(f"{shop[0]}/facturx", json=body)
    assert res.status_code == 200, res.text
    return client.get(f"{shop[0]}/facturx/{res.json()['id']}/pdf").content


def test_a_company_starts_without_a_logo(client, shop):
    assert client.get(f"{shop[0]}/entreprise/logo").status_code == 204
    assert _pictures(_quote_pdf(client, shop)) == []


@pytest.mark.parametrize("kind,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_the_logo_is_kept_and_shown_again(client, shop, kind, mime):
    assert _put(client, shop, _image(kind), f"logo.{kind.lower()}", mime).status_code == 200
    assert _shown(client, shop).size == (400, 200)


def test_the_logo_is_printed_on_quotes_and_sales_invoices(client, shop):
    _put(client, shop, _image())
    for pdf in (_quote_pdf(client, shop), _facturx_pdf(client, shop, "SORTANTE")):
        [picture] = _pictures(pdf)
        red, green, blue = picture.image.convert("RGB").getpixel((10, 10))
        assert red > 190 and green < 45 and blue < 45


def test_the_logo_is_not_printed_on_the_invoice_of_a_supplier(client, shop):
    _put(client, shop, _image())
    assert _pictures(_facturx_pdf(client, shop, "ENTRANTE")) == []


def test_a_transparent_logo_is_laid_on_white(client, shop):
    """Un PDF/A-3 accepte mal la transparence, et un fond noir gâcherait la facture."""
    _put(client, shop, _image(mode="RGBA", color=(0, 0, 0, 0)))
    shown = _shown(client, shop)
    assert shown.mode == "RGB" and shown.getpixel((5, 5)) == (255, 255, 255)


def test_a_large_logo_is_reduced_without_being_distorted(client, shop):
    _put(client, shop, _image(size=(4000, 1000)))
    assert _shown(client, shop).size == (1200, 300)


@pytest.mark.parametrize("content,name,mime,reason", [
    (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "logo.svg", "image/svg+xml", "PNG ou JPEG"),
    (b"pas une image", "logo.png", "image/png", "PNG ou JPEG"),
    (_image("GIF", mode="P", color=1), "logo.png", "image/png", "PNG ou JPEG"),
    (_image()[:120], "logo.png", "image/png", "PNG ou JPEG"),
    (b"0" * (5 * 1024 * 1024 + 1), "logo.png", "image/png", "5 Mo"),
])
def test_a_file_that_is_not_a_usable_logo_is_refused_and_the_former_kept(client, shop, content, name, mime, reason):
    _put(client, shop, _image())
    res = _put(client, shop, content, name, mime)
    assert res.status_code == 400 and reason in res.json()["detail"]
    assert _shown(client, shop).size == (400, 200)


def test_an_image_of_gigantic_dimensions_is_refused(client, shop):
    res = _put(client, shop, _image(mode="1", size=(12000, 12000), color=1))
    assert res.status_code == 400 and "trop grande" in res.json()["detail"]


def test_a_new_logo_replaces_the_former_and_can_be_removed(client, shop):
    _put(client, shop, _image())
    _put(client, shop, _image(size=(100, 100)))
    assert _shown(client, shop).size == (100, 100)
    assert client.delete(f"{shop[0]}/entreprise/logo").status_code == 200
    assert client.get(f"{shop[0]}/entreprise/logo").status_code == 204


def test_the_logo_survives_a_backup_and_a_restore(client, shop):
    _put(client, shop, _image())
    archive = client.get(f"/api/system/backup/dossiers/download?company_ids={shop[1]['id']}").content
    client.delete(f"{shop[0]}/entreprise/logo")
    res = client.post("/api/system/backup/dossiers/restore", files={"file": ("dossier.zip", archive, "application/zip")})
    assert res.status_code == 200, res.text
    company = next(c for c in client.get("/api/companies").json() if c["siren"] == shop[1]["siren"])
    assert _shown(client, (f"/api/companies/{company['id']}", company)).size == (400, 200)
