"""Scans et photos : lus avec les outils livrés, et jamais déclarés lus quand ils ne le sont pas."""
import io
import shutil
import socket
import subprocess
import sys
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.pdfgen import canvas

from app.database import SessionLocal
from app.main import app
from app.models import CrmProspect
from app.services import mailer, ocr_engine, pdf_pages

from helpers import new_company
from test_web_portal import Mailbox

YEAR = 2025


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def company(client):
    return new_company(client, name="Menuiserie Lafarge", initial_millesime=YEAR)


@pytest.fixture()
def bare_machine(monkeypatch):
    """Un poste sans aucun outil de lecture ni de rendu installé, comme un PC Windows neuf."""
    monkeypatch.setattr(pdf_pages.shutil, "which", lambda *_a, **_k: None)
    monkeypatch.setattr(ocr_engine, "_find_vision_ocr_binary", lambda: None)
    monkeypatch.setattr("app.services.ged_ocr._find_vision_ocr_binary", lambda: None)
    monkeypatch.setattr(ocr_engine, "_has_rapidocr", lambda: False)
    monkeypatch.delenv("ZLCOMPTA_BUNDLED_DATA_DIR", raising=False)


def _year(company):
    return next(y for y in company["fiscal_years"] if y["millesime"] == YEAR)["id"]


def _photo():
    out = io.BytesIO()
    Image.new("RGB", (400, 300), "white").save(out, "PNG")
    return out.getvalue()


def _pdf(pages=2):
    out = io.BytesIO()
    c = canvas.Canvas(out)
    for n in range(pages):
        c.drawString(100, 700, f"Facture N° F-2041, Scierie du Nord, page {n + 1}, total TTC 2 208,00 EUR")
        c.showPage()
    c.save()
    return out.getvalue()


def _drop(client, company, name, content, mime):
    res = client.post(f"/api/companies/{company['id']}/v3/ged/upload", files={"file": (name, content, mime)},
                      data={"fiscal_year_id": _year(company), "folder": "ANNUEL", "category": "ACHATS"})
    assert res.status_code == 200, res.text
    return res.json()


def test_an_unread_piece_invents_nothing(client, company, bare_machine):
    doc = _drop(client, company, "scan-0001.png", _photo(), "image/png")
    read = doc["ocr_data"]
    assert (read["supplier_name"], read["invoice_number"], read["issue_date"], read["amount_ttc"]) == ("", "", "", 0)
    assert "non lue" in read["ocr_warning"] and doc["status"] == "A_TRAITER"


def test_a_read_piece_without_number_gets_none():
    read = ocr_engine.parse_french_invoice_fields("Scierie du Nord\nTotal TTC 2 208,00 EUR", "piece.pdf", "pypdf_text", 0.9)
    assert read["invoice_number"] == ""


def test_a_pdf_is_shown_without_any_installed_tool(client, company, bare_machine):
    doc = _drop(client, company, "facture.pdf", _pdf(), "application/pdf")
    pages = client.get(f"/api/companies/{company['id']}/v3/ged/{doc['id']}/preview-info").json()
    assert pages["page_count"] == 2, pages


def test_a_broken_pdf_gives_no_page(tmp_path, bare_machine):
    (tmp_path / "x.pdf").write_bytes(b"%PDF-1.4 abime")
    assert pdf_pages.render_pdf_pages(tmp_path / "x.pdf", tmp_path, 5, 150) == []


def test_the_bundled_reader_is_found(tmp_path, bare_machine, monkeypatch):
    assert pdf_pages.find_tesseract() is None
    (tmp_path / "tesseract").mkdir()
    (tmp_path / "tesseract" / "tesseract.exe").touch()
    monkeypatch.setenv("ZLCOMPTA_BUNDLED_DATA_DIR", str(tmp_path / "bundled_data"))
    assert pdf_pages.find_tesseract()[1:] == ["--tessdata-dir", str(tmp_path.resolve() / "tesseract" / "tessdata")]


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract absent")
def test_a_scanned_pdf_is_read_without_pdftoppm(monkeypatch):
    found = shutil.which("tesseract")
    monkeypatch.setattr(pdf_pages.shutil, "which", lambda name, **_k: found if name == "tesseract" else None)
    monkeypatch.setattr(ocr_engine, "_find_vision_ocr_binary", lambda: None)
    source = io.BytesIO()
    import pypdfium2

    page = pypdfium2.PdfDocument(_pdf(1))[0].render(scale=200 / 72).to_pil()
    page.save(source, "PDF", resolution=200)
    text, _, engine = ocr_engine.extract_raw_text_hybrid(source.getvalue(), "scan.pdf")
    assert engine == "tesseract_fra" and "2041" in text


def test_a_reader_that_hangs_does_not_lose_the_piece(client, company, bare_machine, monkeypatch):
    def hang(cmd, **_k):
        raise subprocess.TimeoutExpired(cmd, 60)

    monkeypatch.setattr(ocr_engine, "find_tesseract", lambda: ["tesseract"])
    monkeypatch.setattr(ocr_engine.subprocess, "run", hang)
    assert _drop(client, company, "scan-0002.png", _photo(), "image/png")["status"] == "A_TRAITER"


def test_the_crm_dashboard_follows_the_chosen_year(client, company):
    with SessionLocal() as db:
        for name, day in (("Ancien", datetime(YEAR, 3, 1)), ("Récent", datetime(YEAR + 1, 3, 1))):
            db.add(CrmProspect(company_id=company["id"], raison_sociale=name, created_at=day))
        db.commit()
    seen = client.get(f"/api/companies/{company['id']}/crm/dashboard?fiscal_year_id={_year(company)}").json()
    assert seen["periode"] == {"du": f"{YEAR}-01-01", "au": f"{YEAR}-12-31"}
    assert seen["indicateurs"]["nouveaux_prospects"] == 1


def test_weekend_alerts_are_in_french(client, company):
    year = _year(company)
    lines = [{"account_num": "606000", "line_label": "Essai", "debit": 10, "credit": 0}, {"account_num": "512000", "line_label": "Essai", "debit": 0, "credit": 10}]
    for day in (date(YEAR, 1, 18), date(YEAR, 1, 19)):
        res = client.post(f"/api/companies/{company['id']}/entries", json={
            "fiscal_year_id": year, "journal_code": "OD", "ecriture_date": day.isoformat(), "piece_ref": "P1", "label": "Essai", "lines": lines})
        assert res.status_code == 200, res.text
    said = " ".join(a["message"] for a in client.get(f"/api/companies/{company['id']}/forensic?fiscal_year_id={year}").json()["anomalies"])
    assert "samedi 18/01/2025" in said and "dimanche 19/01/2025" in said


def test_mail_never_waits_for_the_name_of_the_machine(monkeypatch):
    box = Mailbox()
    monkeypatch.setenv("ZLCOMPTA_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("ZLCOMPTA_SMTP_PORT", str(box.port))
    monkeypatch.setenv("ZLCOMPTA_MAIL_FROM", "acces@exemple.fr")

    def slow(*_a):
        raise AssertionError("le nom de la machine a été cherché")

    monkeypatch.setattr(socket, "getfqdn", slow)
    mailer.send("ec@exemple.fr", "Essai", "Bonjour")
    assert box.messages[-1]["To"] == "ec@exemple.fr"


@pytest.mark.skipif(sys.platform == "win32", reason="le portail utilise des sockets Unix")
def test_the_installed_app_starts_its_own_engine(monkeypatch):
    import importlib

    from app.portal import spaces

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert importlib.reload(spaces).ENGINE == [sys.executable]
    monkeypatch.undo()
    assert importlib.reload(spaces).ENGINE == [sys.executable, "server_entry.py"]
