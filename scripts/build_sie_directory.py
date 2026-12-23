"""
Prépare l'annuaire des services des impôts des entreprises (SIE), à relancer avant chaque version de ZLCompta.

Données ouvertes de la DGFiP (data.economie.gouv.fr, Licence Ouverte 2.0) : fichier des structures (code, adresse, courriel,
dates de validité) et fichier des compétences territoriales (SIE de chaque commune). Codes postaux : geo.api.gouv.fr.
Sortie : `backend/app/cerfa_forms/sie.json`.

    python scripts/build_sie_directory.py
"""
import json
import re
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "backend" / "app" / "cerfa_forms" / "sie.json"
DGFIP = "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets"
COMMUNES = "https://geo.api.gouv.fr/communes?fields=code,codesPostaux&type=commune-actuelle,arrondissement-municipal"
NO_END = "99999999"


def fetch(url: str, **params: str) -> list:
    with urllib.request.urlopen(f"{url}?{urllib.parse.urlencode(params)}" if params else url, timeout=300) as response:
        return json.load(response)


def iso(day: str) -> str:
    return "" if day == NO_END else f"{day[:4]}-{day[4:6]}-{day[6:]}"


def address_lines(raw: str) -> list:
    """Cinq lignes de 38 caractères ; la quatrième (commune) est déjà dans la dernière (code postal et bureau distributeur)."""
    lines = [re.sub(r"\s+", " ", raw[i:i + 38]).strip() for i in range(0, 190, 38)]
    return [line for n, line in enumerate(lines) if line and n != 3]


def build() -> None:
    today = date.today().strftime("%Y%m%d")
    structures = fetch(f"{DGFIP}/fichier-des-structures-de-la-dgfip/exports/json", where='code_type_structure="SIE" and etat="C"')
    areas = fetch(f"{DGFIP}/fichier-des-competences-territoriales-des-services-dgfip/exports/json",
                  where='code_types_de_structure="SIE" and code_mission="ACCUEACGUI" and type_de_topo in (13, 14)',
                  select="code_topographique,date_limite_de_validite,identifiant_ua")

    offices = defaultdict(list)
    for s in structures:
        if s["date_limite_validite1"] >= today and "IMPOTS DES ENTREPRISES" in s["libelle_long_1"]:
            offices[s["numero_ua"]].append({
                "from": iso(s["date_effet"]), "to": iso(s["date_limite_validite1"]), "code": s["code_ua"],
                "name": f"SIE {s['libelle_long_2']}", "address": address_lines(s["adresse_complete"]),
                "email": (s["messagerie_electronique"] or "").lower(), "phone": s["telephone_1"] or "",
            })

    # Pays (5 chiffres), région (2), puis code INSEE de la commune ; une grande ville est découpée rue par rue
    by_commune = defaultdict(Counter)
    for a in areas:
        if a["date_limite_de_validite"] >= today and a["identifiant_ua"] in offices:
            by_commune[a["code_topographique"][7:12]][a["identifiant_ua"]] += 1
    by_postcode = defaultdict(Counter)
    for commune in fetch(COMMUNES):
        for postcode in commune["codesPostaux"]:
            by_postcode[postcode].update(by_commune.get(commune["code"], {}))

    served = {ua for found in by_commune.values() for ua in found}
    print(len(offices), "SIE,", len(by_commune), "communes,", len(by_postcode), "codes postaux")
    # Sans commune : gardé s'il est joignable (entreprises étrangères), sinon c'est une fiche en double
    offices = {ua: periods for ua, periods in offices.items() if ua in served or periods[-1]["email"]}
    print("codes postaux sans SIE :", sorted(p for p, found in by_postcode.items() if not found and p < "975"))
    OUT.write_text(json.dumps({
        "updated": date.today().isoformat(),
        "offices": {ua: sorted(periods, key=lambda p: p["from"]) for ua, periods in sorted(offices.items())},
        "postcodes": {p: [ua for ua, _ in found.most_common()] for p, found in sorted(by_postcode.items()) if found},
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    build()
