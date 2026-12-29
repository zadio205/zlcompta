"""Apple Vision échoue parfois dans son mode précis : la page est relue en mode rapide, et l'utilisateur en est averti."""
import io
import json
import subprocess
from datetime import date
from pathlib import Path

import pytest
import reportlab
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from app.main import app
from app.services import ocr_engine
from app.services.contract_import import parse_leasing_document, parse_loan_document
from app.services.ocr_engine import FAST_VISION, _find_vision_ocr_binary, extract_invoice_with_free_ocr

from helpers import new_company

INVOICE = (
    "Scierie du Nord", "12 rue des Pins", "59000 Lille", "SIREN 552 100 554", "Facture N° F-2041", "Date de facture : 03/03/2026",
    "Client", "Menuiserie Lafarge", "75002 Paris", "Total HT 1 840,00 €", "TVA 20 % 368,00 €", "Total TTC 2 208,00 €",
)
# Ce que le mode rapide rend réellement pour cette page (macOS 27.0) : barres des dates et signe € perdus
FAST_TEXT = "\n".join((
    "Scierie du Nord", "12 rue des Pins", "59000 Lille", "SIREN 552 100 554", "Facture N° F-2041", "Date de facture 0310312026",
    "Client", "Menuiserie Lafarge", "75002 Paris", "Total HT 1 840,00", "TVA 20 % 368,00", "Total ThC 2 208,00",
))
on_a_mac = pytest.mark.skipif(_find_vision_ocr_binary() is None, reason="Apple Vision absent")


def _picture(kind="PNG", pages=1):
    picture = Image.new("RGB", (1240, 1100), "white")
    pen, font = ImageDraw.Draw(picture), ImageFont.truetype(str(Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"), 34)
    for row, line in enumerate(INVOICE):
        pen.text((80, 60 + row * 80), line, font=font, fill="black")
    out = io.BytesIO()
    picture.save(out, kind, **({"save_all": True, "append_images": [picture] * (pages - 1)} if kind == "PDF" else {}))
    return out.getvalue()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def company(client):
    return new_company(client, name="Menuiserie Lafarge", initial_millesime=date.today().year)


@pytest.fixture()
def precise_mode_down(monkeypatch):
    monkeypatch.setenv("ZLCOMPTA_VISION_SIMULER_PANNE", "1")


@pytest.fixture()
def vision_answers(monkeypatch, tmp_path):
    """Remplace l'outil Swift par une réponse connue : ces tests valent aussi hors d'un Mac."""
    def answer(engine, text):
        (tmp_path / "answer.json").write_text(json.dumps({"engine": engine, "pages": 1, "confidence": 0.5, "text": text}))
        tool = tmp_path / "vision"
        tool.write_text(f'#!/bin/sh\ncat "{tmp_path}/answer.json"\n')
        tool.chmod(0o755)
        monkeypatch.setattr(ocr_engine, "_find_vision_ocr_binary", lambda: tool)
    return answer


def _read_purchase(client, company, content, name="photo.png"):
    res = client.post(f"/api/companies/{company['id']}/entreprise/achats/lecture", files={"file": (name, content, "application/octet-stream")})
    assert res.status_code == 200, res.text
    return res.json()


def _less_sure(warnings):
    return [w for w in warnings if "moins sûre" in w]


# --- L'outil Swift ---
@on_a_mac
@pytest.mark.parametrize("kind, pages", [("PNG", 1), ("PDF", 2)])
def test_the_tool_reads_again_in_fast_mode_and_says_so(precise_mode_down, tmp_path, kind, pages):
    page = tmp_path / f"facture.{kind.lower()}"
    page.write_bytes(_picture(kind, pages))
    run = subprocess.run([str(_find_vision_ocr_binary()), str(page)], capture_output=True, text=True, timeout=60)
    read = json.loads(run.stdout)
    assert (run.returncode, read["engine"], read["pages"]) == (0, FAST_VISION, pages)
    assert read["text"].count("Scierie du Nord") == read["text"].count("Facture N° F-2041") == pages
    assert run.stderr.count("VISION_ERR") == 1  # le mode précis n'est pas retenté à chaque page : chaque échec prend 30 s


@on_a_mac
def test_the_precise_mode_is_kept_when_it_works(tmp_path):
    page = tmp_path / "facture.png"
    page.write_bytes(_picture())
    run = subprocess.run([str(_find_vision_ocr_binary()), str(page)], capture_output=True, text=True, timeout=90)
    if "VISION_ERR" in run.stderr:
        pytest.skip("le mode précis de macOS est en panne en ce moment")
    read = json.loads(run.stdout)
    assert read["engine"] == "apple_vision_macos"
    assert "Total TTC 2 208,00 €" in read["text"]


@on_a_mac
def test_a_photo_fills_the_purchase_even_then(client, company, precise_mode_down):
    read = _read_purchase(client, company, _picture())
    assert read["supplier"] == {"name": "Scierie du Nord", "siren": "552100554"}
    assert (read["number"], read["amount_ht"], read["tva_rate"], read["amount_tva"]) == ("F-2041", 1840.0, 20.0, 368.0)
    assert len(_less_sure(read["warnings"])) == 1


# --- L'avertissement, partout où une page est lue ---
def test_a_purchase_warns_only_after_a_fast_reading(client, company, vision_answers):
    vision_answers(FAST_VISION, FAST_TEXT)
    read = _read_purchase(client, company, _picture())
    assert (read["number"], read["amount_ht"], read["amount_tva"]) == ("F-2041", 1840.0, 368.0)
    assert len(_less_sure(read["warnings"])) == 1
    vision_answers("apple_vision_macos", "\n".join(INVOICE))
    assert _read_purchase(client, company, _picture())["warnings"] == []


def test_the_ged_keeps_the_warning_with_the_document(client, company, vision_answers):
    vision_answers(FAST_VISION, FAST_TEXT)
    root = f"/api/companies/{company['id']}/v3/ged"
    res = client.post(f"{root}/upload", files={"file": ("photo.png", _picture(), "image/png")},
                      data={"fiscal_year_id": company["fiscal_years"][0]["id"], "folder": "ANNUEL", "category": "ACHATS"})
    assert res.status_code == 200, res.text
    read = client.get(root).json()[0]["ocr_data"]
    assert (read["ocr_engine"], read["invoice_number"], read["amount_ht"], read["amount_ttc"]) == (FAST_VISION, "F-2041", 1840.0, 2208.0)
    assert "moins sûre" in read["ocr_warning"]


def test_a_sure_reading_carries_no_warning(vision_answers):
    vision_answers("apple_vision_macos", "\n".join(INVOICE))
    assert "ocr_warning" not in extract_invoice_with_free_ocr(_picture(), "photo.png")


@pytest.mark.parametrize("parse", [parse_loan_document, parse_leasing_document])
def test_a_scanned_contract_warns_too(vision_answers, parse):
    vision_answers(FAST_VISION, "Contrat de prêt\nMontant 10 000,00\nTaux 3,00 %")
    assert len(_less_sure(parse(_picture("PDF"), "contrat.pdf", date.today().year)["warnings"])) == 1
    vision_answers("apple_vision_macos", "Contrat de prêt\nMontant 10 000,00 €\nTaux 3,00 %")
    assert _less_sure(parse(_picture("PDF"), "contrat.pdf", date.today().year)["warnings"]) == []
