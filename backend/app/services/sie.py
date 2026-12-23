"""
Annuaire des services des impôts des entreprises (SIE), préparé par `scripts/build_sie_directory.py`.

Un service garde le même identifiant quand la DGFiP change son code, son nom ou son adresse : chaque situation a ses dates.
"""
import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

DIRECTORY = Path(__file__).resolve().parent.parent / "cerfa_forms" / "sie.json"


@lru_cache(maxsize=1)
def _directory() -> dict:
    return json.loads(DIRECTORY.read_text(encoding="utf-8"))


def tax_office(sie_id: Optional[str], on: Optional[date] = None) -> Optional[dict]:
    """Code, nom et adresse du service à une date (aujourd'hui par défaut) ; rien s'il est inconnu ou fermé."""
    periods = _directory()["offices"].get(sie_id or "", [])
    day = (on or date.today()).isoformat()
    current = next((p for p in periods if not p["to"] or day <= p["to"]), None)
    if not current:
        return None
    return {"id": sie_id, **{k: current[k] for k in ("code", "name", "address", "email", "phone")}, "closes_on": periods[-1]["to"]}


def list_tax_offices(postal_code: str = "", on: Optional[date] = None) -> dict:
    """Tous les services ouverts, et ceux qui sont compétents pour le code postal du dossier."""
    directory = _directory()
    offices: Dict[str, dict] = {sie_id: o for sie_id in directory["offices"] if (o := tax_office(sie_id, on))}
    suggested: List[str] = [i for i in directory["postcodes"].get((postal_code or "").strip(), []) if i in offices]
    # Un service qui ferme passe après celui qui reprend ses communes
    suggested.sort(key=lambda i: bool(offices[i]["closes_on"]))
    return {"updated": directory["updated"], "suggested": suggested, "offices": sorted(offices.values(), key=lambda o: o["code"])}
