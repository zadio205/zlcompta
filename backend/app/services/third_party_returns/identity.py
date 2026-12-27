"""Identité d'un bénéficiaire : préremplissage depuis les fiches du dossier, puis contrôles de la DGFiP."""
import re
import unicodedata
from datetime import date
from typing import Dict, List, Optional

from ..edi.validator import is_valid_luhn

# Tous les champs, avec leur longueur dans le fichier de la DGFiP
FIELDS: Dict[str, int] = {
    "last_name": 30, "first_names": 20, "company_name": 50, "siret": 14, "profession": 30,
    "address_extra": 32, "street_number": 4, "street_index": 1, "street": 26,
    "insee_code": 5, "postal_code": 5, "city": 26, "country_code": 5, "country_name": 26,
    "sex": 1, "birth_date": 10, "birth_insee_code": 5, "birth_place": 26,
}
COMPANY_WORDS = {
    "SA", "SAS", "SASU", "SARL", "EURL", "SCI", "SNC", "SELARL", "SELAS", "SCP", "SCM", "SCOP", "GIE", "GMBH", "LTD", "BV", "SOCIETE",
    "HOLDING", "CABINET", "ASSOCIATION", "GROUPE", "PARTICIPATIONS",
}
LA_POSTE = "356000000"
UNKNOWN_COUNTRY = "99999"
EU_COUNTRIES = {  # code officiel géographique de l'INSEE
    "99109", "99110", "99131", "99111", "99254", "99119", "99101", "99134", "99106", "99105", "99126", "99112", "99136", "99127",
    "99107", "99108", "99137", "99144", "99135", "99122", "99139", "99114", "99116", "99117", "99145", "99104",
}


def plain(value) -> str:
    """Majuscules sans accents, seuls caractères admis dans les fichiers de la DGFiP."""
    text = str(value or "").replace("œ", "oe").replace("Œ", "OE").replace("æ", "ae").replace("Æ", "AE").replace("’", "'")
    text = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^\x20-\x7e]", " ", text)).strip().upper()


def looks_like_company(name: str) -> bool:
    return bool(COMPANY_WORDS & set(re.split(r"[^A-Z]+", plain(name).replace(".", ""))))


def siret_problem(siret: str) -> str:
    if not siret:
        return ""
    if not (siret.isdigit() and len(siret) == 14):
        return "Le SIRET doit contenir 14 chiffres."
    # Les établissements de La Poste suivent une autre clé : la somme des chiffres est un multiple de 5
    if siret.startswith(LA_POSTE) and sum(map(int, siret)) % 5 == 0:
        return ""
    if not is_valid_luhn(siret[:9]) or not is_valid_luhn(siret):
        return f"Le SIRET {siret} n'existe pas : sa clé de contrôle est fausse."
    return ""


def parse_address(raw: str) -> Dict[str, str]:
    """« 12 bis rue du Port, 69002 Lyon » : numéro, indice, voie, code postal et ville."""
    text = re.sub(r"\s+", " ", raw or "").strip(" ,")
    out: Dict[str, str] = {}
    tail = re.search(r"[, ]+(\d{5}) ([^\d,]+)$", text)
    if tail:
        out.update(postal_code=tail[1], city=tail[2].strip())
        text = text[: tail.start()]
    head = re.match(r"(\d{1,4})(?: ?(bis|ter|quater|[a-z])(?=[ ,]))?[ ,]+(.+)$", text, re.IGNORECASE)
    if head:
        out.update(street_number=head[1], street_index=(head[2] or "")[:1].upper(), street=head[3])
    elif text:
        out["street"] = text
    return out


def empty_identity() -> Dict[str, object]:
    return {"is_person": False, **{name: "" for name in FIELDS}}


def from_third_party(party, label: str) -> Dict[str, object]:
    identity = empty_identity()
    identity["company_name"] = party.name if party else label
    if party:
        identity.update(parse_address(party.address or ""))
        siret = re.sub(r"\D", "", party.siret or "")
        identity["siret"] = siret
        for field, value in (("postal_code", party.postal_code), ("city", party.city)):
            if (value or "").strip():
                identity[field] = value.strip()
    return identity


def from_associate(name: str) -> Dict[str, object]:
    identity = empty_identity()
    if looks_like_company(name):
        identity["company_name"] = name
        return identity
    first, _, last = name.strip().partition(" ")
    identity.update(is_person=True, first_names=first if last else "", last_name=last or first)
    return identity


def clean(raw: Dict[str, object]) -> Dict[str, object]:
    """Champs reçus de l'écran : espaces retirés, chiffres seuls dans les numéros."""
    out = {"is_person": bool(raw.get("is_person"))}
    for name in FIELDS:
        out[name] = re.sub(r"\s+", " ", str(raw.get(name) or "")).strip()[:120]
    out["siret"] = re.sub(r"\D", "", out["siret"])
    out["street_number"] = re.sub(r"\D", "", out["street_number"])
    out["street_index"] = out["street_index"][:1].upper()
    for name in ("insee_code", "birth_insee_code", "postal_code"):
        out[name] = out[name].replace(" ", "").upper()
    return out


def display_name(identity: Dict[str, object]) -> str:
    if identity["is_person"]:
        return f"{identity['first_names']} {str(identity['last_name']).upper()}".strip()
    return str(identity["company_name"])


def birth_date(identity: Dict[str, object]) -> Optional[date]:
    try:
        return date.fromisoformat(str(identity["birth_date"]))
    except ValueError:
        return None


def common_errors(identity: Dict[str, object]) -> List[str]:
    """Ce qui empêche le dépôt, pour la DAS2 comme pour l'IFU."""
    errors = []
    if identity["is_person"]:
        if not identity["last_name"] or not identity["first_names"]:
            errors.append("Nom et prénoms à compléter.")
    elif not identity["company_name"]:
        errors.append("Raison sociale à compléter.")
    if problem := siret_problem(str(identity["siret"])):
        errors.append(problem)
    if len(str(identity["street_number"])) > 4:
        errors.append("Le numéro dans la voie a quatre chiffres au plus.")
    if identity["country_code"]:
        if not re.fullmatch(r"99\d{3}", str(identity["country_code"])) or not identity["country_name"]:
            errors.append("Pays à préciser : son nom et son code INSEE (99999 si le code est inconnu).")
    else:
        if not re.fullmatch(r"\d{5}", str(identity["postal_code"])) or not identity["city"]:
            errors.append("Code postal et ville à compléter.")
    if identity["insee_code"] and not re.fullmatch(r"\d[\dAB]\d{3}", str(identity["insee_code"])):
        errors.append("Le code INSEE de la commune a cinq caractères.")
    if identity["birth_date"]:
        born = birth_date(identity)
        if born is None or not 1900 <= born.year <= date.today().year:
            errors.append("Date de naissance illisible.")
    return errors


def birth_errors(identity: Dict[str, object]) -> List[str]:
    """État civil exigé par l'IFU pour une personne physique."""
    errors = []
    if identity["sex"] not in ("1", "2"):
        errors.append("Sexe à renseigner (tel qu'à l'état civil).")
    if not identity["birth_date"]:
        errors.append("Date de naissance à compléter.")
    if not re.fullmatch(r"\d[\dAB]\d{3}", str(identity["birth_insee_code"])) or not identity["birth_place"]:
        errors.append("Lieu de naissance à compléter : commune et code INSEE (pays et code 99… pour une naissance à l'étranger).")
    return errors
