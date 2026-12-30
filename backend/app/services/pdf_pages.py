"""Pages d'un PDF en images, et moteur Tesseract : les outils du poste s'ils y sont, sinon ceux livrés avec l'application."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Optional

# Sous Windows, un outil en ligne de commande ouvrirait une fenêtre noire à chaque pièce lue
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PDFIUM = threading.Lock()


def render_pdf_pages(pdf_path: Path, out_dir: Path, max_pages: int, dpi: int) -> list[Path]:
    """Écrit page_1.png, page_2.png… dans out_dir. Liste vide si le PDF est illisible."""
    pdftoppm = shutil.which("pdftoppm") or shutil.which("pdftoppm", path="/opt/homebrew/bin")
    if pdftoppm:
        try:
            subprocess.run(
                [pdftoppm, "-png", "-r", str(dpi), "-f", "1", "-l", str(max_pages), str(pdf_path), str(out_dir / "pdftoppm")],
                capture_output=True, timeout=25, check=False, creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        pages = []
        for number, made in enumerate(sorted(out_dir.glob("pdftoppm-*.png")), start=1):
            pages.append(made.replace(out_dir / f"page_{number}.png"))
        if pages:
            return pages
    return _render_with_pdfium(pdf_path, out_dir, max_pages, dpi)


def _render_with_pdfium(pdf_path: Path, out_dir: Path, max_pages: int, dpi: int) -> list[Path]:
    import pypdfium2

    # PDFium ne supporte pas deux appels simultanés dans le même processus
    with _PDFIUM:
        try:
            pdf = pypdfium2.PdfDocument(pdf_path)
        except pypdfium2.PdfiumError:
            return []
        pages = []
        try:
            for index in range(min(len(pdf), max_pages)):
                page = pdf[index]
                # Un plan ou une affiche ne doit pas remplir la mémoire
                scale = min(dpi / 72, 5000 / max(page.get_size()))
                target = out_dir / f"page_{index + 1}.png"
                page.render(scale=scale).to_pil().save(target)
                pages.append(target)
        except pypdfium2.PdfiumError:
            pass
        finally:
            pdf.close()
        return pages


def find_tesseract() -> Optional[list[str]]:
    """Début de la commande Tesseract, ou None. L'application Windows le livre à côté de ses données."""
    found = shutil.which("tesseract")
    if found:
        return [found]
    bundled = os.environ.get("ZLCOMPTA_BUNDLED_DATA_DIR", "").strip()
    if bundled:
        folder = Path(bundled).resolve().parent / "tesseract"
        if (folder / "tesseract.exe").is_file():
            return [str(folder / "tesseract.exe"), "--tessdata-dir", str(folder / "tessdata")]
    return None
