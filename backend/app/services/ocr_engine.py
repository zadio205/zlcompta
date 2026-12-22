"""
Moteur OCR Gratuit Hybride Multi-Niveaux pour Factures & Pièces Comptables Françaises :
  - Niveau 0 : Extraction XML Factur-X / ZUGFeRD (pikepdf) — précision 100 % mathématique
  - Niveau 1 : Couche texte native PDF (pypdf) — instantané sur PDF numériques
  - Niveau 2 : OCR réel sur scans & images (PNG/JPG/WEBP/HEIC/PDF scannés) :
      2a. Apple Vision Framework (VNRecognizeTextRequest fr-FR, Neural Engine, 100 % gratuit & hors-ligne)
      2b. RapidOCR (PaddleOCR PP-OCRv4 ONNX — Apache 2.0, multi-plateforme, si installé)
      2c. Tesseract OCR (fra+eng — Apache 2.0, si installé sur le système)
  - Niveau 3 : Analyseur fiscal français avancé (SIREN/SIRET/TVA intracom, HT/TVA/TTC, dates FR,
               compte PCG 2025) + raffinement structuré optionnel via le fournisseur IA connecté (Cloud ou Local).
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import sys
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import unicodedata
from datetime import date
from pathlib import Path
from typing import Optional

from pypdf import PdfReader

_FRENCH_MONTHS = {
    "janvier": "01",
    "janv": "01",
    "février": "02",
    "fevrier": "02",
    "févr": "02",
    "fevr": "02",
    "mars": "03",
    "avril": "04",
    "avr": "04",
    "mai": "05",
    "juin": "06",
    "juillet": "07",
    "juil": "07",
    "août": "08",
    "aout": "08",
    "septembre": "09",
    "sept": "09",
    "octobre": "10",
    "oct": "10",
    "novembre": "11",
    "nov": "11",
    "décembre": "12",
    "decembre": "12",
    "déc": "12",
    "dec": "12",
}


def _find_vision_ocr_binary() -> Optional[Path]:
    if sys.platform != "darwin":
        return None  # le binaire du dépôt ne s'exécute que sur macOS
    bundled_data = os.environ.get("ZLCOMPTA_BUNDLED_DATA_DIR", "").strip()
    candidates = [
        Path(__file__).resolve().parents[2] / "bin" / "zlcompta-vision-ocr",
        Path(os.environ.get("ZLCOMPTA_VISION_OCR_BIN", "")),
        Path(__file__).resolve().parents[3] / "bin" / "zlcompta-vision-ocr",
    ]
    if bundled_data:
        candidates.insert(0, Path(bundled_data).resolve().parent / "bin" / "zlcompta-vision-ocr")
    for p in candidates:
        if str(p) and p.is_file() and os.access(p, os.X_OK):
            return p
    return None


def _has_rapidocr() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def get_ocr_engine_status() -> dict:
    """Retourne les moteurs OCR gratuits disponibles sur la machine."""
    vision_bin = _find_vision_ocr_binary()
    has_rapid = _has_rapidocr()
    has_tess = bool(shutil.which("tesseract"))
    has_pdftoppm = bool(shutil.which("pdftoppm"))

    active_scan_engine = (
        "apple_vision_macos"
        if vision_bin
        else ("rapidocr_onnx" if has_rapid else ("tesseract_fra" if has_tess else "pypdf_only"))
    )
    return {
        "active_scan_engine": active_scan_engine,
        "recommended_label": (
            "Apple Vision Neural Engine (fr-FR, gratuit & hors-ligne)"
            if vision_bin
            else (
                "RapidOCR / PaddleOCR ONNX (Apache 2.0, gratuit)"
                if has_rapid
                else ("Tesseract OCR (fra, gratuit)" if has_tess else "PyPDF + Factur-X XML")
            )
        ),
        "engines": {
            "facturx_xml": True,
            "pypdf_text": True,
            "apple_vision_macos": bool(vision_bin),
            "rapidocr_onnx": has_rapid,
            "tesseract": has_tess,
            "pdftoppm": has_pdftoppm,
        },
    }


def _parse_facturx_xml_bytes(xml_bytes: bytes) -> Optional[dict]:
    """Parse un flux XML Factur-X / ZUGFeRD (CII) en dictionnaire structuré."""
    try:
        root = ET.fromstring(xml_bytes)

        def _find_text(tags: tuple[str, ...]) -> str:
            for el in root.iter():
                local = el.tag.split("}")[-1]
                if local in tags and el.text and el.text.strip():
                    return el.text.strip()
            return ""

        inv_num = _find_text(("ID",))
        type_code = _find_text(("TypeCode",))
        is_credit_note = type_code == "381"
        ht_str = _find_text(("TaxBasisTotalAmount", "LineTotalAmount"))
        tva_str = _find_text(("TaxTotalAmount",))
        ttc_str = _find_text(("GrandTotalAmount", "DuePayableAmount"))
        supplier = ""
        siren = ""
        buyer_name = ""
        buyer_siren = ""
        for el in root.iter():
            local = el.tag.split("}")[-1]
            if local == "SellerTradeParty":
                for sub in el.iter():
                    sl = sub.tag.split("}")[-1]
                    if sl == "Name" and sub.text and not supplier:
                        supplier = sub.text.strip()
                    elif sl == "ID" and sub.text:
                        digits = re.sub(r"\D", "", sub.text)
                        if len(digits) in (9, 14) and not siren:
                            siren = digits[:9]
            elif local == "BuyerTradeParty":
                for sub in el.iter():
                    sl = sub.tag.split("}")[-1]
                    if sl == "Name" and sub.text and not buyer_name:
                        buyer_name = sub.text.strip()
                    elif sl == "ID" and sub.text:
                        digits = re.sub(r"\D", "", sub.text)
                        if len(digits) in (9, 14) and not buyer_siren:
                            buyer_siren = digits[:9]
        if not (ttc_str or ht_str):
            return None
        ht = abs(round(float(ht_str.replace(",", ".")), 2)) if ht_str else 0.0
        tva = abs(round(float(tva_str.replace(",", ".")), 2)) if tva_str else 0.0
        ttc = abs(round(float(ttc_str.replace(",", ".")), 2)) if ttc_str else round(ht + tva, 2)
        rate = round((tva / ht) * 100.0, 2) if ht > 0 and tva >= 0 else 20.0
        raw_dt = _find_text(("DateTimeString",))
        issue_date = (
            f"{raw_dt[0:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
            if len(raw_dt) == 8 and raw_dt.isdigit()
            else str(date.today())
        )
        return {
            "ocr_engine": "facturx_xml",
            "ocr_confidence": 1.0,
            "invoice_number": inv_num or f"FX-{date.today().strftime('%Y%m%d')}",
            "siren": siren,
            "issuer_name": supplier or "Fournisseur Factur-X",
            "issuer_siren": siren,
            "buyer_name": buyer_name,
            "buyer_siren": buyer_siren,
            "supplier_name": supplier or "Fournisseur Factur-X",
            "issue_date": issue_date,
            "amount_ht": ht,
            "amount_tva": tva,
            "amount_ttc": ttc,
            "tva_rate": rate,
            "is_credit_note": is_credit_note,
            "raw_excerpt": f"[Factur-X XML] {supplier} — {'Avoir' if is_credit_note else 'Facture'} {inv_num} — TTC {ttc:.2f} €",
        }
    except Exception:
        return None


def _extract_facturx_xml_from_pdf(file_bytes: bytes) -> Optional[dict]:
    """Tente d'extraire les données exactes d'un PDF/A-3 hybride Factur-X / ZUGFeRD."""
    try:
        import pikepdf

        with pikepdf.open(io.BytesIO(file_bytes)) as pdf:
            names = getattr(pdf.Root, "Names", None)
            ef = getattr(names, "EmbeddedFiles", None) if names else None
            if not ef or not hasattr(ef, "Names"):
                return None
            raw_list = list(ef.Names)
            xml_bytes = None
            for i in range(0, len(raw_list) - 1, 2):
                fname = str(raw_list[i]).lower()
                if any(k in fname for k in ("factur-x", "zugferd", "xrechnung", ".xml")):
                    fspec = raw_list[i + 1]
                    if "/EF" in fspec and "/F" in fspec["/EF"]:
                        xml_bytes = bytes(fspec["/EF"]["/F"].read_bytes())
                        break
            if not xml_bytes:
                return None
            return _parse_facturx_xml_bytes(xml_bytes)
    except Exception:
        return None


def _run_apple_vision_ocr(file_bytes: bytes, filename: str) -> Optional[tuple[str, float, str]]:
    vision_bin = _find_vision_ocr_binary()
    if not vision_bin:
        return None
    suffix = Path(filename or "doc.pdf").suffix.lower() or ".pdf"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
        tf.write(file_bytes)
        tmp_path = tf.name
    try:
        proc = subprocess.run(
            [str(vision_bin), tmp_path, "5"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            txt = str(data.get("text") or "").strip()
            conf = float(data.get("confidence") or 0.0)
            if txt:
                return txt, conf, "apple_vision_macos"
    except Exception:
        pass
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    return None


def _run_rapidocr(file_bytes: bytes, filename: str) -> Optional[tuple[str, float, str]]:
    if not _has_rapidocr():
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR

        ocr = RapidOCR()
        suffix = Path(filename or "doc.png").suffix.lower()
        images: list[bytes] = []
        if suffix == ".pdf":
            if not shutil.which("pdftoppm"):
                return None
            with tempfile.TemporaryDirectory() as td:
                pdf_p = Path(td) / "in.pdf"
                pdf_p.write_bytes(file_bytes)
                subprocess.run(
                    ["pdftoppm", "-png", "-r", "200", "-l", "5", str(pdf_p), str(Path(td) / "page")],
                    capture_output=True,
                    timeout=20,
                )
                for p in sorted(Path(td).glob("page-*.png")):
                    images.append(p.read_bytes())
        else:
            images = [file_bytes]

        texts, confs = [], []
        for img_b in images:
            res, _ = ocr(img_b)
            if res:
                for item in res:
                    if len(item) >= 3:
                        texts.append(str(item[1]))
                        confs.append(float(item[2]))
        if texts:
            avg_c = round(sum(confs) / len(confs), 3) if confs else 0.85
            return "\n".join(texts), avg_c, "rapidocr_onnx"
    except Exception:
        pass
    return None


def _run_tesseract_ocr(file_bytes: bytes, filename: str) -> Optional[tuple[str, float, str]]:
    if not shutil.which("tesseract"):
        return None
    suffix = Path(filename or "doc.png").suffix.lower()
    with tempfile.TemporaryDirectory() as td:
        img_paths: list[Path] = []
        if suffix == ".pdf":
            if not shutil.which("pdftoppm"):
                return None
            pdf_p = Path(td) / "in.pdf"
            pdf_p.write_bytes(file_bytes)
            subprocess.run(
                ["pdftoppm", "-png", "-r", "200", "-l", "5", str(pdf_p), str(Path(td) / "page")],
                capture_output=True,
                timeout=20,
            )
            img_paths = sorted(Path(td).glob("page-*.png"))
        else:
            p = Path(td) / f"in{suffix or '.png'}"
            p.write_bytes(file_bytes)
            img_paths = [p]

        out_texts = []
        for ip in img_paths:
            proc = subprocess.run(
                ["tesseract", str(ip), "stdout", "-l", "fra+eng", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                out_texts.append(proc.stdout.strip())
        if out_texts:
            return "\n\n".join(out_texts), 0.82, "tesseract_fra"
    return None


def extract_raw_text_hybrid(file_bytes: bytes, filename: str) -> tuple[str, float, str]:
    """Extrait le texte brut d'un PDF, scan ou image via la cascade gratuite optimale."""
    low = (filename or "").lower()
    is_pdf = low.endswith(".pdf") or file_bytes[:5] == b"%PDF-"
    is_image = low.endswith((".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif", ".bmp", ".heic"))

    # 1. PDF numérique (couche texte native)
    if is_pdf:
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            txt = "\n".join((p.extract_text() or "") for p in reader.pages).strip()
            if len(txt) >= 35:
                return txt, 0.96, "pypdf_text"
        except Exception:
            pass

    # 2. Scan PDF ou Image → Apple Vision (macOS) → RapidOCR → Tesseract
    if is_pdf or is_image:
        for runner in (_run_apple_vision_ocr, _run_rapidocr, _run_tesseract_ocr):
            res = runner(file_bytes, filename)
            if res and res[0].strip():
                return res

    # 3. Fichier texte brut / fallback
    if not is_image:
        decoded = file_bytes.decode("utf-8", errors="ignore").strip()
        if decoded and not decoded.startswith("%PDF-"):
            return decoded, 0.90, "plain_text"

    return "", 0.0, "none"


def _parse_amount_fr(raw: str) -> Optional[float]:
    s = re.sub(r"[\s\u00a0\u202f]", "", raw or "").replace(",", ".")
    try:
        val = float(s)
        return round(abs(val), 2) if math.isfinite(val) else None
    except ValueError:
        return None


def _parse_french_date_from_text(text: str) -> str:
    # DD/MM/YYYY ou DD-MM-YYYY
    for m1 in re.finditer(r"\b(\d{2})[/\-\.](\d{2})[/\-\.](20\d{2})\b", text):
        dd, mm, yy = int(m1.group(1)), int(m1.group(2)), int(m1.group(3))
        try:
            return date(yy, mm, dd).isoformat()
        except ValueError:
            continue
    # YYYY-MM-DD
    for m2 in re.finditer(r"\b(20\d{2})-(\d{2})-(\d{2})\b", text):
        try:
            return date.fromisoformat(m2.group(0)).isoformat()
        except ValueError:
            continue
    # 15 juin 2025
    for m3 in re.finditer(
        r"\b(\d{1,2})\s+(" + "|".join(_FRENCH_MONTHS.keys()) + r")\.?\s+(20\d{2})\b",
        text,
        re.IGNORECASE,
    ):
        dd = int(m3.group(1))
        mm = int(_FRENCH_MONTHS.get(m3.group(2).lower(), "01"))
        yy = int(m3.group(3))
        try:
            return date(yy, mm, dd).isoformat()
        except ValueError:
            continue
    return str(date.today())


_LEGAL_FORM_TOKENS = {
    "sas", "sasu", "sarl", "eurl", "sa", "sci", "snc", "selarl", "ei", "eirl", "societe", "ste", "ets",
}


def normalize_company_core_name(name: Optional[str]) -> str:
    """Normalise une raison sociale pour comparer émetteur/client au dossier actif."""
    raw = unicodedata.normalize("NFD", str(name or "").lower())
    raw = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    tokens = re.findall(r"[a-z0-9]+", raw)
    core = [t for t in tokens if t not in _LEGAL_FORM_TOKENS]
    return " ".join(core).strip()


def matches_active_company(
    party_name: Optional[str],
    party_siren: Optional[str],
    company_name: Optional[str],
    company_siren: Optional[str],
) -> bool:
    """Retourne True si le tiers identifié (SIREN ou nom) correspond à la société du dossier actif."""
    p_siren = re.sub(r"\D", "", str(party_siren or ""))[:9]
    c_siren = re.sub(r"\D", "", str(company_siren or ""))[:9]
    if len(p_siren) == 9 and len(c_siren) == 9 and p_siren == c_siren:
        return True
    p_core = normalize_company_core_name(party_name)
    c_core = normalize_company_core_name(company_name)
    if len(p_core) < 4 or len(c_core) < 4:
        return False
    if p_core == c_core:
        return True
    if len(p_core) >= 6 and len(c_core) >= 6:
        if re.search(rf"(?:^|\s){re.escape(c_core)}(?:\s|$)", p_core) or re.search(
            rf"(?:^|\s){re.escape(p_core)}(?:\s|$)", c_core
        ):
            return True
    return False


def _infer_pcg_account(text: str) -> str:
    raw = unicodedata.normalize("NFD", (text or "").lower())
    low = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    mapping = [
        (["ovh", "ovhcloud", "cloud", "aws", "azure", "orange", "bouygues", "sfr", "free", "telecom", "fibre", "internet"], "626000"),
        (["saas", "adobe", "microsoft", "google workspace", "licence", "logiciel", "abonnement"], "651600"),
        (["edf", "engie", "totalenergies", "electricite", "energie", "gaz", "eau"], "606100"),
        (["loyer", "bail", "location immobiliere", "sci", "quittance"], "613200"),
        (["assurance", "axa", "allianz", "maaf", "generali", "rc pro"], "616000"),
        (["honoraire", "avocat", "notaire", "expert-comptable", "conseil", "audit", "juridique"], "622600"),
        (["sncf", "air france", "uber", "taxi", "hotel", "voyage", "train", "peage", "carburant"], "625100"),
        (["restaurant", "traiteur", "repas", "boulangerie", "dejeuner"], "625700"),
        (["publicite", "google ads", "meta ads", "linkedin", "marketing", "imprimerie"], "623100"),
        (["maintenance", "reparation", "entretien"], "615500"),
        (["fourniture", "bureau", "papeterie", "amazon", "fnac", "ldlc"], "606400"),
    ]
    for keywords, acc in mapping:
        for k in keywords:
            if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?:s)?(?![a-z0-9])", low):
                return acc
    return "607000"


def _infer_sale_pcg_account(body_text: str) -> str:
    raw = unicodedata.normalize("NFD", (body_text or "").lower())
    low = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    if any(
        re.search(rf"(?<![a-z0-9]){pat}", low)
        for pat in ("marchandise", "vente de produit", "revente", "fourniture materiel")
    ):
        return "707000"
    return "706000"


def _extract_siren_and_tva_from_zone(zone: str) -> tuple[str, str]:
    siret_m = re.search(r"SIRET\s*[:#n°.\s]*(\d[\d\s]{12,18}\d)", zone or "", re.IGNORECASE)
    siren_m = re.search(r"SIREN\s*[:#n°.\s]*(\d[\d\s]{7,12}\d)", zone or "", re.IGNORECASE)
    tva_intra_m = re.search(r"\b(FR\s?[0-9A-Z]{2}\s?\d{3}\s?\d{3}\s?\d{3})\b", zone or "", re.IGNORECASE)
    siren_clean = ""
    if siren_m:
        siren_clean = re.sub(r"\D", "", siren_m.group(1))[:9]
    elif siret_m:
        siren_clean = re.sub(r"\D", "", siret_m.group(1))[:9]
    elif tva_intra_m:
        siren_clean = re.sub(r"\D", "", tva_intra_m.group(1))[-9:]
    if len(siren_clean) != 9:
        siren_clean = ""
    tva_clean = re.sub(r"\s+", "", tva_intra_m.group(1).upper()) if tva_intra_m else ""
    return siren_clean, tva_clean


def _extract_party_name_from_zone(zone: str) -> str:
    skip_prefixes = (
        "facture", "avoir", "devis", "siren", "siret", "tva", "n° tva", "date", "total", "montant",
        "ht", "ttc", "n°", "no ", "ref", "réf", "client", "adresse", "page ", "net à payer",
        "facturer", "facturé", "destinataire", "acheteur", "bill to", "doit", "coordonn",
        "titulaire", "banque", "iban", "bic", "mode de paiement", "tél", "tel", "email", "mail",
        "rcs", "sas au capital", "sarl au capital", "eurl au capital", "capital ", "échéance",
        "echeance", "conditions", "description", "désignation", "designation", "prestation",
    )
    for line in (zone or "").splitlines():
        clean = line.strip()
        if len(clean) < 3 or len(clean) > 100:
            continue
        if clean.replace(" ", "").isdigit():
            continue
        low = clean.lower()
        if low.startswith(skip_prefixes):
            continue
        if re.match(r"^\d{5}\b", clean):
            continue
        if re.match(r"^\d{1,4}\s+(?:rue|avenue|av\.?|boulevard|bd|chemin|impasse|place|all[ée]e)\b", low):
            continue
        return clean[:120]
    return ""


def _infer_supplier_name(text: str, filename: str) -> str:
    name = _extract_party_name_from_zone(text)
    if name:
        return name
    stem = Path(filename or "Fournisseur").stem
    return re.sub(r"[_\-]+", " ", stem).strip()[:120] or "Tiers OCR"


def _extract_issuer_and_buyer(text: str, filename: str) -> tuple[dict, dict, str]:
    """Sépare une facture française en zone Émetteur, zone Destinataire/Client et zone Prestations."""
    raw_text = text or ""
    buyer_hdr_pat = re.compile(
        r"(?im)^\s*(?:FACTUR[ÉE]R?\s*[ÀA](?:\s*\(\s*CLIENT\s*\))?|ADRESSE\s+DE\s+FACTURATION|DESTINATAIRE|ACHETEUR|BILL\s+TO|CLIENT|DOIT)\s*[:#-]?\s*(.*)$"
    )
    table_hdr_pat = re.compile(
        r"(?im)^\s*(?:(?:DESCRIPTION(?:\s+DE\s+LA\s+PRESTATION)?|D[ÉE]SIGNATION|LIBELL[ÉE]|ARTICLE|PRODUIT)\b.*\b(?:QT[ÉE]|PRIX|TVA|TOTAL|HT|MONTANT)\b|(?:TOTAL|SOUS[- ]TOTAL|BASE)\s*HT\b|(?:TOTAL|NET\s*[ÀA]\s*PAYER)\s*TTC\b).*$"
    )

    m_buyer = buyer_hdr_pat.search(raw_text)
    if m_buyer:
        issuer_zone = raw_text[: m_buyer.start()].strip()
        after_buyer_hdr = raw_text[m_buyer.end() :]
        inline_buyer = (m_buyer.group(1) or "").strip()
        if inline_buyer.startswith("(") and inline_buyer.endswith(")"):
            inline_buyer = ""
        m_tbl = table_hdr_pat.search(after_buyer_hdr)
        if m_tbl:
            buyer_zone = (inline_buyer + "\n" if inline_buyer else "") + after_buyer_hdr[: m_tbl.start()]
            body_zone = after_buyer_hdr[m_tbl.start() :].strip()
        else:
            buyer_zone = (inline_buyer + "\n" if inline_buyer else "") + after_buyer_hdr
            body_zone = ""
    else:
        m_tbl = table_hdr_pat.search(raw_text)
        if m_tbl:
            issuer_zone = raw_text[: m_tbl.start()].strip()
            body_zone = raw_text[m_tbl.start() :].strip()
        else:
            issuer_zone = raw_text
            body_zone = raw_text
        buyer_zone = ""

    issuer_siren, issuer_tva = _extract_siren_and_tva_from_zone(issuer_zone)
    if not issuer_siren and not buyer_zone:
        issuer_siren, issuer_tva = _extract_siren_and_tva_from_zone(raw_text)
    issuer_name = _extract_party_name_from_zone(issuer_zone)
    if not issuer_name:
        tit_m = re.search(r"Titulaire\s*:\s*([^\n]+)", issuer_zone, re.IGNORECASE)
        if tit_m:
            issuer_name = tit_m.group(1).strip()[:120]
    if not issuer_name:
        issuer_name = _infer_supplier_name(raw_text, filename)

    buyer_siren, buyer_tva = _extract_siren_and_tva_from_zone(buyer_zone) if buyer_zone else ("", "")
    buyer_name = _extract_party_name_from_zone(buyer_zone) if buyer_zone else ""

    issuer = {"name": issuer_name, "siren": issuer_siren, "tva_intracom": issuer_tva}
    buyer = {"name": buyer_name, "siren": buyer_siren, "tva_intracom": buyer_tva}
    return issuer, buyer, body_zone


def resolve_invoice_direction(
    parsed: dict,
    company_name: str = "",
    company_siren: str = "",
    upload_category: str = "",
    body_text: str = "",
    issuer_text: str = "",
) -> dict:
    """Détermine si la pièce est une VENTE ou un ACHAT en comparant émetteur/client à la société du dossier."""
    issuer_name = str(parsed.get("issuer_name") or parsed.get("supplier_name") or "").strip()
    issuer_siren = str(parsed.get("issuer_siren") or parsed.get("siren") or "").strip()
    issuer_tva = str(parsed.get("issuer_tva") or parsed.get("tva_intracom") or "").strip()
    buyer_name = str(parsed.get("buyer_name") or "").strip()
    buyer_siren = str(parsed.get("buyer_siren") or "").strip()
    buyer_tva = str(parsed.get("buyer_tva") or "").strip()

    issuer_is_company = bool(
        (company_name or company_siren)
        and matches_active_company(issuer_name, issuer_siren, company_name, company_siren)
    )
    buyer_is_company = bool(
        (company_name or company_siren)
        and (buyer_name or buyer_siren)
        and matches_active_company(buyer_name, buyer_siren, company_name, company_siren)
    )

    cat_u = (upload_category or "").strip().upper()
    if issuer_is_company and not buyer_is_company:
        direction = "VENTE"
        confidence = "COMPANY_MATCH"
        reason = f"Émetteur identifié comme la société du dossier ({issuer_name or company_name})"
        counterparty_name = buyer_name or "Client à préciser"
        counterparty_siren = buyer_siren
        counterparty_tva = buyer_tva
        suggested_journal = "VE"
        suggested_category = "VENTES"
        suggested_account = _infer_sale_pcg_account(body_text or parsed.get("raw_excerpt", ""))
    elif buyer_is_company and not issuer_is_company:
        direction = "ACHAT"
        confidence = "COMPANY_MATCH"
        reason = f"Destinataire identifié comme la société du dossier ({buyer_name or company_name})"
        counterparty_name = issuer_name or "Fournisseur à préciser"
        counterparty_siren = issuer_siren
        counterparty_tva = issuer_tva
        suggested_journal = "AC"
        suggested_category = "ACHATS"
        suggested_account = _infer_pcg_account(f"{issuer_text}\n{issuer_name}\n{body_text}")
    else:
        is_sale_folder = cat_u == "VENTES" or str(parsed.get("suggested_journal") or "").upper() == "VE"
        direction = "VENTE" if is_sale_folder else "ACHAT"
        confidence = "UPLOAD_FOLDER"
        reason = "Classement selon la catégorie de dépôt"
        if direction == "VENTE":
            counterparty_name = buyer_name or issuer_name or "Client"
            counterparty_siren = buyer_siren or issuer_siren
            counterparty_tva = buyer_tva or issuer_tva
            suggested_journal = "VE"
            suggested_category = "VENTES"
            suggested_account = _infer_sale_pcg_account(body_text or parsed.get("raw_excerpt", ""))
        else:
            counterparty_name = issuer_name or "Fournisseur"
            counterparty_siren = issuer_siren
            counterparty_tva = issuer_tva
            suggested_journal = "AC"
            suggested_category = "ACHATS"
            suggested_account = _infer_pcg_account(f"{issuer_text}\n{issuer_name}\n{body_text}")

    out = dict(parsed)
    out.update({
        "issuer_name": issuer_name,
        "issuer_siren": issuer_siren,
        "buyer_name": buyer_name,
        "buyer_siren": buyer_siren,
        "supplier_name": counterparty_name,
        "counterparty_name": counterparty_name,
        "siren": counterparty_siren,
        "tva_intracom": counterparty_tva,
        "detected_direction": direction,
        "direction_confidence": confidence,
        "direction_reason": reason,
        "suggested_category": suggested_category,
        "suggested_journal": suggested_journal,
        "suggested_account": suggested_account,
    })
    return out


_FALSE_INVOICE_WORDS = {"FACTURE", "INVOICE", "CLIENT", "DATE", "TOTAL", "DUPLICATA", "ORIGINAL", "AVOIR", "DEVIS"}


def extract_invoice_number_from_text(text: str, filename: str = "") -> str:
    """Extrait un numéro de facture réel (contenant au moins un chiffre) depuis le texte OCR ou le nom de fichier."""
    for pat in (
        r"(?:N°\s*(?:DE\s+)?(?:FACTURE|INVOICE|AVOIR|PI[ÈE]CE)|(?:FACTURE|INVOICE|AVOIR|PI[ÈE]CE)[ \t]+(?:N°|NO|NUM[ÉE]RO|#))[ \t]*[:#\-]?[ \t]*([A-Z0-9][A-Z0-9\-/_]{1,28})",
        r"(?:FACTURE|INVOICE|AVOIR|PI[ÈE]CE)[ \t]*[:#][ \t]*([A-Z0-9][A-Z0-9\-/_]{1,28})",
        r"\b((?:FA|FC|FX|INV|FAC|AV)[-_/]?\d{2,4}[-_/]?[A-Z0-9]{2,10})\b",
    ):
        for m in re.finditer(pat, text or "", re.IGNORECASE):
            cand = m.group(1).strip(" .,:;")
            if cand.upper() not in _FALSE_INVOICE_WORDS and any(ch.isdigit() for ch in cand):
                return cand
    if filename:
        fn_m = re.search(
            r"\b((?:FA|FC|FX|INV|FAC|AV)[-_/]?\d{2,4}(?:[-_/][A-Z0-9]{2,10})?|20\d{2}[-_/]\d{2,6})\b",
            filename,
            re.IGNORECASE,
        )
        if fn_m:
            return fn_m.group(1).strip(" .,:;")
    return ""


def parse_french_invoice_fields(
    text: str,
    filename: str,
    engine: str,
    confidence: float,
    company_name: str = "",
    company_siren: str = "",
    upload_category: str = "",
) -> dict:
    """Parseur expert de factures françaises (émetteur, destinataire, sens Achat/Vente, montants)."""
    issuer, buyer, body_zone = _extract_issuer_and_buyer(text, filename)
    is_credit_note = bool(re.search(r"(?im)\b(?:AVOIR|FACTURE\s+D['’]AVOIR|NOTE\s+DE\s+CR[ÉE]DIT|CREDIT\s+NOTE)\b", text or ""))

    # Numéro de facture (recherche sur la même ligne uniquement, avec chiffre obligatoire)
    invoice_number = extract_invoice_number_from_text(text, filename)

    # Montants étiquetés (HT / TVA / TTC — accepte aussi un signe négatif pour les avoirs)
    amt_pat = r"(-?\d{1,3}(?:[\s\u00a0\u202f]\d{3})*[.,]\d{2})\s*(?:€|EUR)?"
    ttc_m = re.search(r"(?:NET\s*[ÀA]\s*PAYER|TOTAL\s*TTC|MONTANT\s*TTC|TTC)\s*[:=]?\s*" + amt_pat, text, re.IGNORECASE)
    ht_m = re.search(r"(?:TOTAL\s*HT|MONTANT\s*HT|SOUS[- ]TOTAL\s*HT|BASE\s*HT)\s*[:=]?\s*" + amt_pat, text, re.IGNORECASE)
    tva_m = re.search(
        r"(?:TOTAL\s*TVA|MONTANT\s*TVA|TVA\s*(?:20|13|10|8[.,]5|5[.,]5|2[.,]1|1[.,]75|1[.,]05|0[.,]9)?\s*%?)\s*[:=]?\s*" + amt_pat,
        text,
        re.IGNORECASE,
    )

    if ttc_m and ttc_m.group(1).strip().startswith("-"):
        is_credit_note = True

    all_amounts = sorted(
        set(a for m in re.findall(amt_pat, text) if (a := _parse_amount_fr(m)) is not None and a > 0)
    )

    ttc = _parse_amount_fr(ttc_m.group(1)) if ttc_m else None
    ht = _parse_amount_fr(ht_m.group(1)) if ht_m else None
    tva = _parse_amount_fr(tva_m.group(1)) if tva_m else None

    has_zero_tva_mention = bool(
        re.search(
            r"(?:tva\s+non\s+applicable|art\.?\s*293\s*b|exon[ée]r[ée]|autoliquidation|franchise\s+en\s+base|\btva\s*[:=]?\s*0(?:[.,]0+)?\s*%)",
            text or "",
            re.IGNORECASE,
        )
    )

    if ttc is None and ht is not None and tva is not None:
        ttc = round(ht + tva, 2)
    elif ttc is None:
        # Ne JAMAIS inventer un montant fantôme 1200 € si le document n'a aucun montant lisible
        ttc = all_amounts[-1] if all_amounts else 0.0

    if ttc <= 0:
        ht = 0.0
        tva = 0.0
        tva_rate = 0.0 if has_zero_tva_mention else 20.0
    else:
        if ht is None:
            if tva is not None and ttc >= tva:
                ht = round(ttc - tva, 2)
            elif has_zero_tva_mention:
                ht = ttc
                tva = 0.0
            else:
                found_ht = None
                for rate in (0.20, 0.13, 0.10, 0.085, 0.055, 0.021, 0.0175, 0.0105, 0.009):
                    for cand in all_amounts:
                        if abs(cand * (1.0 + rate) - ttc) <= 0.15:
                            found_ht = cand
                            break
                    if found_ht is not None:
                        break
                ht = found_ht if found_ht is not None else round(ttc / 1.20, 2)

        if tva is None:
            tva = round(max(0.0, ttc - ht), 2)

        tva_rate = round((tva / ht) * 100.0, 2) if ht > 0 else (0.0 if has_zero_tva_mention else 20.0)
        legal_rates = (20.0, 13.0, 10.0, 8.5, 5.5, 2.1, 1.75, 1.05, 0.9, 0.0)
        if tva_rate not in legal_rates:
            for legal in legal_rates:
                tol = 0.12 if legal <= 2.5 else 0.35
                if abs(tva_rate - legal) <= tol:
                    tva_rate = legal
                    break

    base_parsed = {
        "ocr_engine": engine,
        "ocr_confidence": round(float(confidence), 3),
        "invoice_number": invoice_number or f"OCR-{date.today().strftime('%Y%m%d')}",
        "issuer_name": issuer["name"],
        "issuer_siren": issuer["siren"],
        "issuer_tva": issuer["tva_intracom"],
        "buyer_name": buyer["name"],
        "buyer_siren": buyer["siren"],
        "buyer_tva": buyer["tva_intracom"],
        "siren": issuer["siren"],
        "tva_intracom": issuer["tva_intracom"],
        "supplier_name": issuer["name"],
        "issue_date": _parse_french_date_from_text(text),
        "amount_ht": round(ht, 2),
        "amount_tva": round(tva, 2),
        "amount_ttc": round(ttc, 2),
        "tva_rate": tva_rate,
        "is_credit_note": is_credit_note,
        "rule_matched": False,
        "raw_excerpt": text[:450].strip(),
    }
    return resolve_invoice_direction(
        base_parsed,
        company_name=company_name,
        company_siren=company_siren,
        upload_category=upload_category,
        body_text=body_zone or text,
        issuer_text=issuer["name"],
    )


def extract_invoice_with_free_ocr(
    file_bytes: bytes,
    filename: str,
    db=None,
    company_name: str = "",
    company_siren: str = "",
    upload_category: str = "",
) -> dict:
    """
    Pipeline complet OCR gratuit :
    Factur-X XML -> PyPDF -> Apple Vision (fr-FR) / RapidOCR / Tesseract -> Parseur fiscal FR
    -> Séparation émetteur/client & détection auto Achat/Vente
    -> Raffinement optionnel par l'Agent IA connecté (si activé).
    """
    low = (filename or "").lower()
    if low.endswith(".xml") or file_bytes.lstrip()[:5] == b"<?xml":
        fx = _parse_facturx_xml_bytes(file_bytes)
        if fx:
            fx.setdefault("rule_matched", False)
            return resolve_invoice_direction(
                fx,
                company_name=company_name,
                company_siren=company_siren,
                upload_category=upload_category,
                body_text=fx.get("raw_excerpt", ""),
                issuer_text=fx.get("issuer_name", ""),
            )
    if low.endswith(".pdf") or file_bytes[:5] == b"%PDF-":
        fx = _extract_facturx_xml_from_pdf(file_bytes)
        if fx:
            fx.setdefault("rule_matched", False)
            return resolve_invoice_direction(
                fx,
                company_name=company_name,
                company_siren=company_siren,
                upload_category=upload_category,
                body_text=fx.get("raw_excerpt", ""),
                issuer_text=fx.get("issuer_name", ""),
            )

    text, conf, engine = extract_raw_text_hybrid(file_bytes, filename)
    parsed = parse_french_invoice_fields(
        text,
        filename,
        engine=engine,
        confidence=conf,
        company_name=company_name,
        company_siren=company_siren,
        upload_category=upload_category,
    )

    # Raffinement IA optionnel si un fournisseur IA (Cloud ou Local) est configuré avec use_ai_for_ocr=True
    if db is not None and text and len(text) >= 20:
        try:
            from .ai_agent import refine_invoice_ocr_with_ai

            ai_refined = refine_invoice_ocr_with_ai(db, text, parsed)
            if ai_refined:
                parsed.update(ai_refined)
                parsed["ocr_engine"] = f"{engine}+ai_llm"
                parsed = resolve_invoice_direction(
                    parsed,
                    company_name=company_name,
                    company_siren=company_siren,
                    upload_category=upload_category,
                    body_text=text,
                    issuer_text=parsed.get("issuer_name", ""),
                )
        except Exception:
            pass

    return parsed
