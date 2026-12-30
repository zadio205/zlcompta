"""Prépare le moteur de lecture des scans livré avec l'application Windows.

    python bundle_tesseract.py <dossier de sortie>

Télécharge Tesseract (Apache 2.0) et les données de langue française et anglaise, contrôle leurs empreintes,
puis ne garde que tesseract.exe, les bibliothèques qu'il charge vraiment et les licences.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import pefile

SETUP = (
    "https://github.com/tesseract-ocr/tesseract/releases/download/5.5.0/tesseract-ocr-w64-setup-5.5.0.20241111.exe",
    "f3fc4236425b690c8be756f35793f77394ee004be0a6460a440c754d892f68bc",
)
DATA = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/"
LANGUAGES = {
    "fra.traineddata": "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca",
    "eng.traineddata": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}


def fetch(url: str, sha256: str, target: Path) -> Path:
    if not target.is_file():
        with urllib.request.urlopen(url, timeout=120) as answer:
            target.write_bytes(answer.read())
    found = hashlib.sha256(target.read_bytes()).hexdigest()
    if found != sha256:
        target.unlink()
        sys.exit(f"Empreinte inattendue pour {url} : {found}")
    return target


def needed_files(folder: Path) -> list[Path]:
    """tesseract.exe et ses bibliothèques, de proche en proche. Celles de Windows ne sont pas dans le dossier."""
    here = {p.name.lower(): p for p in folder.iterdir() if p.suffix.lower() in (".dll", ".exe")}
    todo, kept = ["tesseract.exe"], {}
    while todo:
        name = todo.pop()
        if name in kept or name not in here:
            continue
        kept[name] = here[name]
        with pefile.PE(str(here[name]), fast_load=True) as pe:
            pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
            todo += [entry.dll.decode().lower() for entry in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])]
    return list(kept.values())


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    work = out.parent / "tesseract-telechargement"
    work.mkdir(parents=True, exist_ok=True)
    seven_zip = shutil.which("7z") or r"C:\Program Files\7-Zip\7z.exe"
    if not Path(seven_zip).is_file():
        sys.exit("7-Zip introuvable : winget install 7zip.7zip")

    setup = fetch(*SETUP, work / "tesseract-setup.exe")
    unpacked = work / "contenu"
    shutil.rmtree(unpacked, ignore_errors=True)
    subprocess.run([seven_zip, "x", "-y", f"-o{unpacked}", str(setup)], check=True, stdout=subprocess.DEVNULL)

    shutil.rmtree(out, ignore_errors=True)
    (out / "tessdata").mkdir(parents=True)
    for source in needed_files(unpacked):
        shutil.copy2(source, out / source.name)
    for licence in (unpacked / "doc").glob("*"):
        if licence.name.upper().startswith(("LICENSE", "AUTHORS")):
            shutil.copy2(licence, out / licence.name)
    for name, sha256 in LANGUAGES.items():
        shutil.copy2(fetch(DATA + name, sha256, work / name), out / "tessdata" / name)

    said = subprocess.run([str(out / "tesseract.exe"), "--tessdata-dir", str(out / "tessdata"), "--list-langs"], capture_output=True, text=True)
    if said.returncode or "fra" not in said.stdout.split():
        sys.exit(f"Tesseract ne démarre pas : code {said.returncode} {said.stdout}{said.stderr}")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"Lecture des scans prête : {len(list(out.iterdir()))} éléments, {size / 1e6:.0f} Mo")


if __name__ == "__main__":
    main()
