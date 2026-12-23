"""
Prépare la correspondance entre les cases de ZLCompta et les codes EDI-TDFC de la DGFiP (outil de développement, à
relancer à chaque campagne).

Sources, sur https://www.impots.gouv.fr/cahier-des-charges-edi-tdfc-0 :
  * les dictionnaires des données EDI-TDFC « éditeurs » (.xls), une feuille par édition ;
  * le volume III, partie formulaires (.odt) : grilles où chaque numéro imprimé est suivi de son code EDI.
Sortie : `backend/app/cerfa_forms/edi-zones.json`.

    pip install xlrd olefile
    python scripts/build_edi_zones.py --formulaires volume_iii_formulaires.odt --dictionnaires dico1.xls dico2.xls
"""
import argparse
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

import olefile
import xlrd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.cerfa_editions import OFFICIAL_EDITIONS  # noqa: E402
from app.millesime_schemas import build_default_tables_schema  # noqa: E402

OUT = ROOT / "backend" / "app" / "cerfa_forms" / "edi-zones.json"

# Formulaire de ZLCompta → nom d'imprimé EDI
FORMS: Dict[str, str] = {
    **{f: re.sub(r"-SD$|-", "", f) for f in build_default_tables_schema()},
    "2065-bis-SD": "2065BIS", "2072-S-A1-SD": "2072SA1", "2072-S-A2-SD": "2072SA2",
    "2072-C-SD": "2072S",  # une seule déclaration 2072S en EDI, qu'elle soit simplifiée ou complète
}
# Cases sans numéro imprimé, ou dont la grille ne se lit pas seule (tableur ayant pris « 4F » pour un nombre, etc.)
MANUAL: Dict[str, Dict[str, str]] = {
    "2033-G-SD": {"NB_FIL": "GT"},
    "2050-SD": {
        **{f"{z}_NET": c for z, c in zip(
            "CX AF AH AJ AL AN AP AR AT AV AX CS CU BB BD BF BH BJ BL BN BP BR BT BV BX BZ CB CD CF CH CJ CO".split(),
            "GX DK DL DM DN DP DQ DR DS DT DU DV DW DX DY DZ EA EB EC ED EE EF EG EH EJ EK EL EM EN EP EQ GJ".split())},
        "AB_NET": "DH",
    },
    "2051-SD": {"DA": "DA"},
    "2054-SD": {"IØ": "QU", "2F": "RE"},
    "2056-SD": {"4F": "WF", "5F": "VQ", "6F": "WS"},
    "2057-SD": {"VZ": "VZ"},
    "2058-C-SD": {"ØB": "BC"},
    "2031-SD": {"310": "CA", "312": "CB", "L2A": "CC", "L2B": "CD", "L2C": "CE", "L2D": "CF", "L2T": "CH", "L3B": "CJ",
                "L3D": "CK", "L4B": "CL", "L4D": "CM", "F1": "2031BIS/BF", "F2": "2031BIS/BG", "H1": "2031BIS/HA"},
    "2065-SD": {"300": "HA", "302": "LC", "304": "AT", "308": "AL", "312": "AU"},
    "2065-bis-SD": {"H1": "AA", "H2": "CX"},
    "2035-A-SD": {"JY": "BE"},
    "2072-S-SD": {"R1": "AD", "R2": "AE", "R3": "AF", "R4": "AJ", "R5": "AK", "R6": "BG", "R7": "BH", "R8": "MW"},
    "2072-C-SD": {"C1": "AD", "C6": "AE", "C2": "AF", "C3": "AJ", "C5": "AK", **{f"RE{n:02d}": c for n, c in zip(
        range(1, 36), "GA GB GC GD GE GF GG GH GJ GK GL GM GN GP GQ GR GS GT GU GV GW GX GY GZ HA HB HC HD HE HF HG HH "
                      "HJ HK HR".split())}},
    "2072-S-A1-SD": {f"AR{n}": c for n, c in enumerate(
        "BB BC BD BE BF BG BH BJ BK BL BM BN BP BQ BS BR BT BU BV BW CE CJ CK".split(), start=1)},
}
# Cases de ZLCompta sans équivalent transmissible, avec ce qu'il reste à faire à la main
NOT_SENT: Dict[str, Dict[str, str]] = {
    "2033-F-SD": {"*": "composition du capital : la DGFiP exige pour chaque associé son état civil ou son SIREN, le "
                       "nombre de parts et l'adresse, que ZLCompta n'a pas"},
    "2033-G-SD": {"FIL_TXT": "liste des filiales : SIREN, adresse et pourcentage de chaque filiale à compléter"},
    "2072-S-A2-SD": {"*": "associés : la DGFiP exige l'état civil complet de chacun, que ZLCompta n'a pas"},
    "2065-SD": {"315": "", "320": ""},  # impôt et crédits d'impôt : relevé de solde 2572, pas la liasse
    # Frais de réception et cadeaux : détaillés sur le 2067
    "2065-bis-SD": {"I1": "", "I2": "", "J1": "distributions (cadre G) et rémunérations des associés (cadre H) à compléter"},
    "2035-SD": {"IMMO_BRUT": "tableau des immobilisations de la 2035 suite à compléter", "AMORT_CUM": "", "AMORT_EXO": ""},
}
IDENTITY = {"DENOM", "SIREN", "ROF"}  # envoyés dans F-IDENTIF
RES_BNC = {"form": "2035", "code": "FG", "code_negative": "FH", "segment": "MOA"}


def read_dictionaries(paths: List[Path]) -> Dict[int, Dict[Tuple[str, str], dict]]:
    out: Dict[int, Dict[Tuple[str, str], dict]] = {}
    for path in paths:
        for sheet in xlrd.open_workbook(str(path)).sheets():
            if not sheet.name.isdigit() or int(sheet.name) not in OFFICIAL_EDITIONS:
                continue
            head = [str(h).strip() for h in sheet.row_values(0)]
            rows = [dict(zip(head, sheet.row_values(r))) for r in range(1, sheet.nrows)]
            entries: Dict[Tuple[str, str], dict] = {}
            for r in rows:
                form = str(int(r["Imprimé"]) if isinstance(r["Imprimé"], float) else r["Imprimé"]).replace(" ", "")
                index = r["Indice donnée"]
                entries.setdefault((form, str(r["Code EDI"]).strip()), {
                    "segment": str(r["Type segment"]).strip(), "label": str(r["Libellé"]).strip(),
                    "repeated": str(int(index) if isinstance(index, float) else index).strip().strip("0") != "",
                })
            out[int(sheet.name)] = entries
    return out


def read_grids(odt: Path) -> Dict[str, bytes]:
    """Classeurs des grilles, rangés dans des archives elles-mêmes incorporées au document."""
    grids: Dict[str, bytes] = {}
    with zipfile.ZipFile(odt) as doc:
        for name in doc.namelist():
            raw = doc.read(name) if re.fullmatch(r"Object \d+", name) else b""
            if not raw.startswith(olefile.MAGIC):
                continue
            ole = olefile.OleFileIO(io.BytesIO(raw))
            for stream in ole.listdir():
                if not stream[-1].endswith("Ole10Native"):
                    continue
                data = ole.openstream(stream).read()
                start = data.find(b"PK\x03\x04")
                if start < 0:
                    continue
                with zipfile.ZipFile(io.BytesIO(data[start:])) as inner:
                    for item in inner.namelist():
                        if item.lower().endswith(".xls"):
                            grids[item.rsplit("/", 1)[-1]] = inner.read(item)
    return grids


def grid_rows(raw: bytes) -> Iterator[List[Tuple[int, str]]]:
    for sheet in xlrd.open_workbook(file_contents=raw).sheets():
        for r in range(sheet.nrows):
            cells = [(c, str(int(v)) if isinstance(v, float) and v == int(v) else str(v).strip())
                     for c, v in enumerate(sheet.row_values(r))]
            yield [(c, v) for c, v in cells if v]


def grid_codes(form: str, raw: bytes) -> Dict[str, str]:
    """Numéro imprimé → code EDI, quand les deux se suivent sur la grille."""
    codes: Dict[str, str] = {}
    for row in grid_rows(raw):
        i = 0
        while i < len(row) - 1:
            (col, printed), (next_col, edi) = row[i], row[i + 1]
            if next_col - col != 1 or not re.fullmatch(r"[0-9A-ZØ]{1,3}", printed) or not re.fullmatch(r"[A-Z]{2}(/[A-Z]{3})?", edi):
                i += 1
                continue
            codes.setdefault(printed.zfill(3) if printed.isdigit() else printed, edi[:2])
            i += 2
        # 2033-A : la colonne « Net » suit la colonne « Amortissements », sans numéro imprimé
        values = [v for _, v in row]
        if form == "2033-A-SD" and len(values) >= 5 and re.fullmatch(r"C[A-Z]", values[-1]):
            printed = next(v for v in values if v.isdigit())
            codes[f"{printed.zfill(3)}_NET"] = values[-1]
    return codes


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--formulaires", type=Path, required=True)
    ap.add_argument("--dictionnaires", type=Path, nargs="+", required=True)
    args = ap.parse_args()

    dictionaries = read_dictionaries(args.dictionnaires)
    missing = set(OFFICIAL_EDITIONS) - set(dictionaries)
    if missing:
        sys.exit(f"Dictionnaires absents pour les éditions {sorted(missing)}.")
    grids = read_grids(args.formulaires)

    zones: Dict[str, Dict[str, dict]] = {}
    problems: List[str] = []
    for form, schema in build_default_tables_schema().items():
        edi_form = FORMS[form]
        # « 2050 N MOD.xls », ou « 2033B.… N MOD.xls » quand le formulaire a aussi une grille d'extension
        raw = next((data for name, data in grids.items() if re.match(rf"{edi_form}(\.[^0-9A-Za-z]+)? N\b", name)), None)
        codes = {**(grid_codes(form, raw) if raw else {}), **MANUAL.get(form, {})}
        skipped = NOT_SENT.get(form, {})
        zones[form] = {}
        for field in schema["fields"]:
            zone = field["zone_code"]
            if form == "2035-SD" and zone == "RES_BNC":
                zones[form][zone] = {**RES_BNC, "editions": list(OFFICIAL_EDITIONS)}
                continue
            if field.get("internal") or zone in IDENTITY or zone in skipped or "*" in skipped:
                continue
            target, _, code = codes.get(zone, "").rpartition("/")
            key = (target or edi_form, code)
            editions = [y for y in OFFICIAL_EDITIONS if key in dictionaries[y]]
            wanted = [y for y in OFFICIAL_EDITIONS
                      if (field.get("edition_min") or y) <= y <= (field.get("edition_max") or y)]
            if not set(wanted) <= set(editions):
                problems.append(f"{form} {zone} → {key} : éditions {editions}, attendues {wanted}")
                continue
            entry = dictionaries[wanted[-1]][key]
            zones[form][zone] = {
                "form": key[0], "code": code, "segment": entry["segment"], "editions": wanted, "label": entry["label"],
                **({"repeated": True} if entry["repeated"] else {}),
            }
    if problems:
        sys.exit("Cases sans code EDI :\n" + "\n".join(problems))

    empty = {}
    for (form, code), entry in dictionaries[OFFICIAL_EDITIONS[-1]].items():
        if entry["segment"] == "CCI" and "néant" in entry["label"].lower():
            empty[form] = code
    used = set(FORMS.values()) | {"2031BIS"}
    OUT.write_text(json.dumps({
        "source": "DGFiP, cahier des charges EDI-TDFC 2026 : volume III et dictionnaires des données 2024, 2025 et 2026",
        "zones": zones,
        "empty_form": {form: code for form, code in sorted(empty.items()) if form in used},
        "not_sent": {f: {z: why for z, why in d.items() if why} for f, d in NOT_SENT.items() if any(d.values())},
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{sum(map(len, zones.values()))} cases → {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
