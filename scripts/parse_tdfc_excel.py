#!/usr/bin/env python3
"""
Parseur officiel du Dictionnaire des Données EDI-TDFC (DGFiP / EDIFICAS).

Fonctionnalités :
- Lit un fichier Excel (.xlsx) du dictionnaire TDFC (mono-feuille avec colonne Formulaire
  ou multi-feuilles nommées par imprimé : 2033-A, 2033-B, 2050, 2051, etc.).
- Extrait les codes zones officiels, libellés, colonnes (BRUT/AMORT_PROV/NET/MONTANT/TEXT),
  types (NUMERIC/COMPUTED/TEXT) et formules éventuelles.
- Calcule un diff automatique par rapport au pack existant `{base_year}.json` :
    * `added_zones` : nouvelles zones (marquées `needs_mapping: true`)
    * `removed_zones` : zones supprimées dans le nouveau millésime
    * `modified_labels` : libellés officiels modifiés (tout en conservant les `pcg_rules` et `formula` hérités)
- Génère un nouveau pack `{year}.json` directement chargeable via `import_millesime_json()`
  ou `POST /api/millesimes/import`.

Usage :
    python scripts/parse_tdfc_excel.py \
        --excel dictionnaire_tdfc_2027.xlsx \
        --year 2027 \
        --base-year 2026 \
        --out backend/data/millesimes/2027.json \
        --report diff_2027.json
"""
import argparse
import copy
import json
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import openpyxl
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "Erreur : le paquet 'openpyxl' est requis. Installez-le avec : pip install openpyxl"
    ) from exc


sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.millesime_schemas import build_default_tables_schema, refresh_outdated_forms  # noqa: E402

DEFAULT_MILLESIMES_DIR = Path(__file__).resolve().parent.parent / "backend" / "data" / "millesimes"


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _norm_header(value: Any) -> str:
    if value is None:
        return ""
    s = _strip_accents(str(value)).strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def normalize_form_code(raw: str) -> str:
    """
    Normalise un code imprimé TDFC vers la convention ZLCompta `XXXX-SD` :
    - '2033A', '2033 A', '2033-A', '2033-A-SD' -> '2033-A-SD'
    - '2050', '2050-SD' -> '2050-SD'
    - '2058A', '2058-A' -> '2058-A-SD'
    - '2065bis' -> '2065-bis-SD'
    """
    s = _strip_accents(str(raw or "")).strip().upper()
    s = re.sub(r"\s+", "", s)
    if not s:
        return ""

    # Déjà complet
    if s.endswith("-SD"):
        base = s[:-3]
    else:
        base = s

    # Patterns courants DGFiP (ex: 2033A -> 2033-A, 2058A -> 2058-A, 2065BIS -> 2065-bis)
    m_bis = re.fullmatch(r"(\d{4})-?(BIS|TER)", base)
    if m_bis:
        return f"{m_bis.group(1)}-{m_bis.group(2).lower()}-SD"

    m_letter = re.fullmatch(r"(\d{4})-?([A-Z])", base)
    if m_letter:
        return f"{m_letter.group(1)}-{m_letter.group(2)}-SD"

    m_num = re.fullmatch(r"(\d{4})", base)
    if m_num:
        return f"{m_num.group(1)}-SD"

    return s if s.endswith("-SD") else f"{s}-SD"


def _normalize_column(raw: Any, default_col: str = "MONTANT") -> str:
    s = _norm_header(raw)
    if not s:
        return default_col
    if "brut" in s:
        return "BRUT"
    if "amort" in s or "prov" in s or "deprec" in s:
        return "AMORT_PROV"
    if "net" in s:
        return "NET"
    if "text" in s or "alpha" in s or "chaine" in s:
        return "TEXT"
    return "MONTANT"


def _normalize_field_type(raw: Any, formula: str, column: str) -> str:
    if formula:
        return "COMPUTED"
    s = _norm_header(raw)
    if any(k in s for k in ("comput", "calcul", "formul", "total", "somme")):
        return "COMPUTED"
    if any(k in s for k in ("text", "alpha", "char", "str", "an", "date")) or column == "TEXT":
        return "TEXT"
    return "NUMERIC"


def _detect_columns(header_row: Tuple[Any, ...]) -> Dict[str, int]:
    """Détecte automatiquement les indices de colonnes d'un onglet du dictionnaire TDFC."""
    mapping: Dict[str, int] = {}
    for idx, cell in enumerate(header_row):
        h = _norm_header(cell)
        if not h:
            continue
        if "form" not in mapping and any(k in h for k in ("formulaire", "imprime", "tableau", "annexe")):
            mapping["form"] = idx
        elif "zone" not in mapping and (
            h in ("zone", "code", "case", "code zone", "code case", "id zone", "identifiant", "ref zone")
            or ("zone" in h and "libelle" not in h and "type" not in h)
        ):
            mapping["zone"] = idx
        elif "label" not in mapping and any(k in h for k in ("libelle", "intitule", "designation", "description", "rubrique", "label")):
            mapping["label"] = idx
        elif "column" not in mapping and h in ("colonne", "column", "col", "rubrique colonne"):
            mapping["column"] = idx
        elif "type" not in mapping and h in ("type", "format", "nature", "type zone", "type donnee"):
            mapping["type"] = idx
        elif "formula" not in mapping and any(k in h for k in ("formule", "formula", "regle calcul", "calcul")):
            mapping["formula"] = idx
        elif "row_key" not in mapping and h in ("row key", "cle ligne", "ligne", "groupe"):
            mapping["row_key"] = idx
    return mapping


def parse_tdfc_workbook(excel_path: Path) -> Dict[str, List[dict]]:
    """
    Lit un classeur Excel (.xlsx) du dictionnaire des données TDFC et retourne :
        { "2033-A-SD": [ { "zone_code": "010", "label": "...", "column": "...", "type": "...", "formula": "..." }, ... ], ... }
    """
    wb = openpyxl.load_workbook(excel_path, data_only=True, read_only=True)
    extracted: Dict[str, List[dict]] = {}
    seen_per_form: Dict[str, set] = {}

    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_iter = ws.iter_rows(values_only=True)

            col_map: Dict[str, int] = {}
            header_found = False
            # Cherche la ligne d'en-tête dans les 15 premières lignes
            for _ in range(15):
                try:
                    row = next(rows_iter)
                except StopIteration:
                    break
                detected = _detect_columns(row)
                if "zone" in detected and "label" in detected:
                    col_map = detected
                    header_found = True
                    break

            if not header_found:
                continue

            sheet_default_form = normalize_form_code(sheet_name) if re.search(r"\d{4}", sheet_name) else ""

            for row in rows_iter:
                if not row or all(v is None or str(v).strip() == "" for v in row):
                    continue

                raw_form = row[col_map["form"]] if "form" in col_map and col_map["form"] < len(row) else sheet_default_form
                form_code = normalize_form_code(str(raw_form or sheet_default_form))
                if not form_code:
                    continue

                raw_zone = row[col_map["zone"]] if col_map["zone"] < len(row) else None
                if raw_zone is None:
                    continue
                # Conserve les zéros en tête (ex: "010" même si Excel l'a stocké en texte ou int sur 2033)
                zone_code = str(raw_zone).strip().upper()
                if not zone_code:
                    continue

                raw_label = row[col_map["label"]] if col_map["label"] < len(row) else ""
                label = re.sub(r"\s+", " ", str(raw_label or "")).strip()
                if not label:
                    continue

                raw_col = row[col_map["column"]] if "column" in col_map and col_map["column"] < len(row) else None
                raw_type = row[col_map["type"]] if "type" in col_map and col_map["type"] < len(row) else None
                raw_formula = row[col_map["formula"]] if "formula" in col_map and col_map["formula"] < len(row) else None
                raw_rk = row[col_map["row_key"]] if "row_key" in col_map and col_map["row_key"] < len(row) else None

                formula = str(raw_formula or "").strip()
                column = _normalize_column(raw_col)
                ftype = _normalize_field_type(raw_type, formula, column)

                if form_code not in extracted:
                    extracted[form_code] = []
                    seen_per_form[form_code] = set()

                if zone_code in seen_per_form[form_code]:
                    continue
                seen_per_form[form_code].add(zone_code)

                entry: dict = {
                    "zone_code": zone_code,
                    "column": column,
                    "label": label,
                    "type": ftype,
                }
                if raw_rk is not None and str(raw_rk).strip():
                    entry["row_key"] = str(raw_rk).strip()
                if formula:
                    entry["formula"] = formula
                extracted[form_code].append(entry)
    finally:
        wb.close()

    return extracted


def _bump_cerfa_revisions(revs: Dict[str, str], delta: int) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for base, full in revs.items():
        if "*" in full:
            left, right = full.split("*", 1)
            try:
                out[base] = f"{left}*{int(right) + delta:02d}"
                continue
            except ValueError:
                pass
        out[base] = full
    return out


def diff_and_build_millesime(
    extracted_forms: Dict[str, List[dict]],
    base_pack: dict,
    target_year: int,
) -> Tuple[dict, dict]:
    """
    Compare les zones extraites de l'Excel TDFC au pack JSON `base_pack` ({year-1}.json),
    produit un rapport de diff détaillé et assemble le nouveau pack `{target_year}.json`
    prêt à être chargé via `import_millesime_json()`.
    """
    base_year = int(base_pack.get("millesime", target_year - 1))
    delta = target_year - base_year

    new_pack = copy.deepcopy(base_pack)
    new_pack["millesime"] = target_year
    new_pack["label"] = f"Millésime {target_year} — Campagne DGFiP / EDIFICAS {target_year}"
    new_pack["campaign_open_tva"] = f"{target_year}-02-09"
    new_pack["campaign_open_tdfc"] = f"{target_year}-04-01"
    new_pack["campaign_open_paiement"] = f"{target_year}-04-01"
    new_pack["dgfip_acceptance_deadline"] = f"{target_year + 1}-03-31"
    new_pack["edifact_version"] = f"D00B / EDF{str(target_year)[-2:]}1"
    new_pack["cerfa_revisions"] = _bump_cerfa_revisions(base_pack.get("cerfa_revisions", {}), delta)

    base_schemas: Dict[str, dict] = copy.deepcopy(base_pack.get("tables_schema", {}))
    new_schemas: Dict[str, dict] = copy.deepcopy(base_schemas)

    diff_report: Dict[str, Any] = {
        "base_year": base_year,
        "target_year": target_year,
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "forms_processed": sorted(extracted_forms.keys()),
        "summary": {
            "forms_updated": 0,
            "forms_created": 0,
            "total_added_zones": 0,
            "total_removed_zones": 0,
            "total_modified_labels": 0,
        },
        "forms": {},
    }

    for form_code, excel_fields in sorted(extracted_forms.items()):
        excel_by_zone = {f["zone_code"]: f for f in excel_fields}
        excel_zone_order = [f["zone_code"] for f in excel_fields]

        if form_code in base_schemas:
            diff_report["summary"]["forms_updated"] += 1
            old_schema = base_schemas[form_code]
            old_fields = old_schema.get("fields", [])
            old_by_zone = {str(f["zone_code"]): f for f in old_fields}

            # Zones internes techniques (ex: AB_NET, CO_BRUT) conservées si leur zone BRUT parente existe toujours
            helper_zones = {
                z for z in old_by_zone.keys() if z.endswith("_NET") or z.endswith("_BRUT")
            }

            added_zones: List[dict] = []
            removed_zones: List[dict] = []
            modified_labels: List[dict] = []
            merged_fields: List[dict] = []

            for zcode in excel_zone_order:
                ef = excel_by_zone[zcode]
                if zcode in old_by_zone:
                    merged = copy.deepcopy(old_by_zone[zcode])
                    old_label = str(merged.get("label", ""))
                    if ef["label"] != old_label:
                        modified_labels.append({
                            "zone_code": zcode,
                            "old_label": old_label,
                            "new_label": ef["label"],
                        })
                        merged["label"] = ef["label"]
                    if ef.get("formula") and not merged.get("formula"):
                        merged["formula"] = ef["formula"]
                        merged["type"] = "COMPUTED"
                    merged_fields.append(merged)
                else:
                    new_field: dict = {
                        "zone_code": zcode,
                        "column": ef["column"],
                        "label": ef["label"],
                        "type": ef["type"],
                        "needs_mapping": True,
                    }
                    if ef.get("row_key"):
                        new_field["row_key"] = ef["row_key"]
                    if ef["type"] == "COMPUTED":
                        new_field["formula"] = ef.get("formula", "")
                    elif ef["type"] == "NUMERIC":
                        new_field["pcg_rules"] = []
                    merged_fields.append(new_field)
                    added_zones.append({"zone_code": zcode, "label": ef["label"], "type": ef["type"]})

            # Conserver les zones helpers internes encore valides & lister les zones supprimées
            for old_f in old_fields:
                oz = str(old_f["zone_code"])
                if oz in excel_by_zone:
                    continue
                if oz in helper_zones:
                    parent_z = oz.rsplit("_", 1)[0]
                    if parent_z in excel_by_zone or oz == "CO_BRUT" and "CO" in excel_by_zone:
                        merged_fields.append(copy.deepcopy(old_f))
                        continue
                removed_zones.append({"zone_code": oz, "label": str(old_f.get("label", ""))})

            updated_schema = copy.deepcopy(old_schema)
            updated_schema["fields"] = merged_fields
            new_schemas[form_code] = updated_schema
        else:
            diff_report["summary"]["forms_created"] += 1
            added_zones = []
            removed_zones = []
            modified_labels = []
            created_fields = []
            for ef in excel_fields:
                nf: dict = {
                    "zone_code": ef["zone_code"],
                    "column": ef["column"],
                    "label": ef["label"],
                    "type": ef["type"],
                    "needs_mapping": True,
                }
                if ef.get("row_key"):
                    nf["row_key"] = ef["row_key"]
                if ef["type"] == "COMPUTED":
                    nf["formula"] = ef.get("formula", "")
                elif ef["type"] == "NUMERIC":
                    nf["pcg_rules"] = []
                created_fields.append(nf)
                added_zones.append({"zone_code": ef["zone_code"], "label": ef["label"], "type": ef["type"]})

            new_schemas[form_code] = {
                "layout": "STANDARD",
                "columns": sorted({ef["column"] for ef in excel_fields}) or ["MONTANT"],
                "fields": created_fields,
                "validation_rules": [],
            }

        diff_report["forms"][form_code] = {
            "added_zones": added_zones,
            "removed_zones": removed_zones,
            "modified_labels": modified_labels,
        }
        diff_report["summary"]["total_added_zones"] += len(added_zones)
        diff_report["summary"]["total_removed_zones"] += len(removed_zones)
        diff_report["summary"]["total_modified_labels"] += len(modified_labels)

    new_pack["tables_schema"] = new_schemas
    new_pack["tdfc_import_diff"] = diff_report["summary"]
    notes = list(new_pack.get("notes", []))
    notes.append(
        f"Import dictionnaire TDFC {target_year} (base {base_year}) : "
        f"+{diff_report['summary']['total_added_zones']} zone(s), "
        f"-{diff_report['summary']['total_removed_zones']} zone(s), "
        f"~{diff_report['summary']['total_modified_labels']} libellé(s) modifié(s)."
    )
    new_pack["notes"] = notes
    return new_pack, diff_report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Importe un dictionnaire Excel EDI-TDFC (DGFiP / EDIFICAS) et génère un pack JSON millésime ZLCompta."
    )
    parser.add_argument("--excel", required=True, type=Path, help="Chemin du fichier Excel (.xlsx) du dictionnaire TDFC.")
    parser.add_argument("--year", required=True, type=int, help="Millésime cible (ex: 2027).")
    parser.add_argument("--base-year", type=int, default=None, help="Millésime de référence pour le diff (défaut: year - 1).")
    parser.add_argument(
        "--millesimes-dir",
        type=Path,
        default=DEFAULT_MILLESIMES_DIR,
        help="Dossier contenant les packs JSON existants (défaut: backend/data/millesimes).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Chemin de sortie du pack JSON généré (défaut: <millesimes-dir>/<year>.json).",
    )
    parser.add_argument("--report", type=Path, default=None, help="Chemin optionnel pour sauvegarder le rapport de diff JSON.")
    args = parser.parse_args(argv)

    if not args.excel.exists():
        print(f"Erreur : fichier Excel introuvable : {args.excel}", file=sys.stderr)
        return 1

    base_year = args.base_year if args.base_year is not None else args.year - 1
    base_path = args.millesimes_dir / f"{base_year}.json"
    if not base_path.exists():
        print(f"Erreur : pack de référence introuvable : {base_path}", file=sys.stderr)
        return 1

    base_pack = json.loads(base_path.read_text(encoding="utf-8"))
    # Les tableaux officiels sont dans le programme : un pack n'en contient que s'il a été importé ou modifié
    tables = {**build_default_tables_schema(), **(base_pack.get("tables_schema") or {})}
    base_pack["tables_schema"] = refresh_outdated_forms(tables)
    extracted = parse_tdfc_workbook(args.excel)
    if not extracted:
        print("Erreur : aucune zone TDFC détectée dans le classeur Excel (vérifiez les en-têtes Formulaire / Zone / Libellé).", file=sys.stderr)
        return 1

    new_pack, diff_report = diff_and_build_millesime(extracted, base_pack, args.year)

    out_path = args.out if args.out is not None else (args.millesimes_dir / f"{args.year}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(new_pack, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(diff_report, ensure_ascii=False, indent=2), encoding="utf-8")

    s = diff_report["summary"]
    print(f"Pack millésime {args.year} généré avec succès : {out_path}")
    print(
        f"Diff vs {base_year}.json — "
        f"Formulaires mis à jour: {s['forms_updated']}, créés: {s['forms_created']} | "
        f"+{s['total_added_zones']} ajoutée(s), "
        f"-{s['total_removed_zones']} supprimée(s), "
        f"~{s['total_modified_labels']} libellé(s) modifié(s)."
    )
    for fc, fdiff in diff_report["forms"].items():
        if fdiff["added_zones"] or fdiff["removed_zones"] or fdiff["modified_labels"]:
            print(
                f"  • {fc}: +{len(fdiff['added_zones'])} / -{len(fdiff['removed_zones'])} / ~{len(fdiff['modified_labels'])}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
