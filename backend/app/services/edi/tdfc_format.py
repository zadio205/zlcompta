"""
Données d'une déclaration EDI-TDFC, au format du cahier des charges DGFiP (volume IV 2026, dictionnaires 2024 à 2026).

La correspondance entre les cases de ZLCompta et les codes EDI vient de `app/cerfa_forms/edi-zones.json`, préparé par
`scripts/build_edi_zones.py`. Une case sans code officiel n'est jamais transmise : elle est signalée.
"""
import json
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .schemas import EdiDeclarationPivot

ZONES_PATH = Path(__file__).resolve().parents[2] / "cerfa_forms" / "edi-zones.json"

# (régime, impôt) → catégorie fiscale (table TCF), régime fiscal (TRF), imposition (TBS), racine de l'obligation fiscale
PROFILES: Dict[Tuple[str, str], Tuple[str, str, Optional[str], str]] = {
    ("REEL_NORMAL", "IS"): ("BI", "RN", "IS", "IS"),
    ("REEL_SIMPLIFIE", "IS"): ("BI", "RS", "IS", "IS"),
    ("SCI", "IS"): ("BI", "RS", "IS", "IS"),
    ("REEL_NORMAL", "IR"): ("BI", "RN", "IR", "BIC"),
    ("REEL_SIMPLIFIE", "IR"): ("BI", "RS", "IR", "BIC"),
    ("BNC", "IR"): ("BC", "DC", None, "BNC"),
    ("SCI", "IR"): ("RF", "72", None, "RF"),
}
# Contrôle 012 : la déclaration porte au moins une donnée de résultat, au besoin à zéro
RESULT_CODES: Dict[str, Tuple[str, ...]] = {
    "2031": ("CA", "CB", "CJ", "CK", "CL", "CM", "CN", "CP", "CQ", "CR", "CV", "CW", "CX"),
    "2065": ("HA", "AT", "LC", "AU", "LN", "AL", "LW", "BB"),
    "2035": ("FG", "FH", "AS", "FJ"),
    "2072S": ("AK", "AM", "AN"),
}


@dataclass
class TdfcEntry:
    """Une donnée transmise : son code et son segment de valeur."""
    form: str
    code: str
    segment: str
    value: str
    data_index: int = 0


@dataclass
class TdfcDeclaration:
    entries: List[TdfcEntry] = field(default_factory=list)
    forms: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def edi_zones() -> dict:
    return json.loads(ZONES_PATH.read_text(encoding="utf-8"))


def escape(value: Any, max_len: int = 35) -> str:
    """Texte en Latin-9, coupé à la longueur de la donnée ; les caractères suspensifs ne comptent pas dans la longueur."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = text.translate(str.maketrans({"\u2019": "'", "\u2018": "'", "\u2014": "-", "\u2013": "-", "\u2022": "-"}))
    text = text.encode("iso-8859-15", errors="replace").decode("iso-8859-15")[:max_len].strip()
    return re.sub(r"([?+:'])", r"?\1", text)


def ind_key(form: str, edition: int, code: str, segment: str, data_index: int = 0, form_index: int = 0) -> str:
    """Code d'une donnée sur 25 caractères : formulaire (10), édition (2), indices (4 + 4), code (2), segment (3)."""
    key = f"{form:<10}{edition % 100:02d}{form_index:04d}{data_index:04d}{code}{segment}"
    if len(key) != 25:
        raise ValueError(f"Code de donnée EDI-TDFC invalide : {key!r}")
    return key


def whole_euros(value: float) -> int:
    return int(abs(float(value)) + 0.5) * (-1 if value < 0 else 1)


def moa(value: float) -> str:
    """Montant entier sans signe : le statut 65 porte le signe moins, le statut 62 un zéro significatif."""
    amount = whole_euros(value)
    return f"MOA+ZZZ:{abs(amount)}{':::65' if amount < 0 else ':::62' if amount == 0 else ''}'"


def qty(value: float) -> str:
    return f"QTY+ZZZ:{f'{float(value):.2f}'.rstrip('0').rstrip('.').replace('.', ',')}'"


def cci(table: str, value: str) -> List[str]:
    return [f"CCI+++{table}:LIS:211'", f"CAV+{value}:{table}:211'"]


def street(address: Optional[str]) -> str:
    """Rue sur 35 caractères : numéro (4), B, T, Q ou blanc (1), type et nom de la voie (30)."""
    text = re.sub(r"\s+", " ", str(address or "")).strip()
    found = re.match(r"(\d{1,4})\s*(bis|ter|quater|[btq])?\b[\s,]*(.*)", text, re.IGNORECASE)
    number, suffix, name = found.groups() if found else ("0", None, text)
    return escape(f"{int(number):04d}{(suffix or ' ')[0].upper()}{name[:30]}")


def rof_matches(rof: str, root: str) -> bool:
    return bool(re.fullmatch(rf"{root}\d{{1,5}}", rof or ""))


def fiscal_profile(regime: str, tax_system: str) -> Tuple[str, str, Optional[str], str]:
    tax = "IS" if (tax_system or "IS").strip().upper() == "IS" else "IR"
    return PROFILES.get((regime, tax)) or PROFILES[(regime, "IR")]


def choose_rof(pivot: EdiDeclarationPivot, candidates: List[Optional[str]]) -> Tuple[str, Optional[str]]:
    """Référence d'obligation fiscale : la première saisie qui correspond au régime, sinon la n° 1 du régime, signalée."""
    root = fiscal_profile(pivot.regime, pivot.tax_system)[3]
    given = [c.strip().upper() for c in candidates if c and c.strip()]
    for rof in given:
        if rof_matches(rof, root):
            return rof, None
    default = f"{root}1"
    return default, (
        f"Référence d'obligation fiscale {default} utilisée : {given[0] if given else 'aucune valeur'} ne correspond pas au "
        f"régime déclaré ({root}). Vérifiez-la dans l'espace professionnel du client."
    )


def months(start: date, end: date) -> int:
    return max(1, round(((end - start).days + 1) / 30.4375))


def identification(
    pivot: EdiDeclarationPivot, rof: str, previous: Optional[Tuple[date, date]] = None
) -> List[TdfcEntry]:
    """Formulaire F-IDENTIF : déclarant, régime, période, monnaie et obligation fiscale."""
    category, regime, taxation, _ = fiscal_profile(pivot.regime, pivot.tax_system)
    dec = pivot.declarant
    name = re.sub(r"\s+", " ", dec.name or "").strip()
    nad = (
        f"NAD+ZZZ+{re.sub(r'[^0-9]', '', dec.siren or '')}:100:ZZZ++{escape(name)}:{escape(name[35:])}:{escape(dec.legal_form)}"
        f"+{street(dec.address)}+{escape(dec.city)}++{escape(dec.postal_code, 17)}'"
    )

    def day(d: date) -> str:
        return f"DTM+ZZZ:{d:%Y%m%d}:102'"

    rows: List[Tuple[str, str, str]] = [("AA", "NAD", nad)]
    ape = re.sub(r"[^0-9A-Z]", "", (dec.ape_code or "").upper())
    if re.fullmatch(r"\d{4}[A-Z]", ape):
        rows.append(("AB", "RFF", f"RFF+ZZZ:{ape}'"))
    rows += [("BA", "CCI", "\n".join(cci("TCF", category))), ("BB", "CCI", "\n".join(cci("TRF", regime)))]
    if taxation:
        rows.append(("BC", "CCI", "\n".join(cci("TBS", taxation))))
    rows += [
        ("BF", "CCI", "\n".join(cci("TDP", "NOR"))),
        ("CA", "DTM", day(pivot.period_start)),
        ("CB", "DTM", day(pivot.period_end)),
        ("CC", "DTM", f"DTM+ZZZ:{months(pivot.period_start, pivot.period_end):02d}:802'"),
    ]
    if previous:
        rows += [("CD", "DTM", day(previous[1])), ("CE", "DTM", f"DTM+ZZZ:{months(*previous):02d}:802'")]
    rows += [("DA", "CUX", "CUX+3:EUR'"), ("KD", "RFF", f"RFF+ZZZ:{escape(rof)}'")]
    return [TdfcEntry("F-IDENTIF", code, segment, value) for code, segment, value in rows]


def declaration(pivot: EdiDeclarationPivot, edition: int) -> TdfcDeclaration:
    """Traduit les cases du pivot en données EDI officielles, et liste ce que le fichier ne porte pas."""
    spec = edi_zones()
    out = TdfcDeclaration()
    sent: Dict[Tuple[str, str], TdfcEntry] = {}

    def add(form: str, code: str, segment: str, value: str, data_index: int = 0) -> None:
        entry = TdfcEntry(form, code, segment, value, data_index)
        known = sent.get((form, code))
        if known is None:
            sent[(form, code)] = entry
            out.entries.append(entry)
        elif known.value != value:
            out.warnings.append(f"{form} {code} : deux montants différents pour la même donnée, le premier est transmis.")

    net_values = pivot.metadata.get("net_values") or {}
    for form_code, printed in pivot.forms.items():
        zones = {**(net_values.get(form_code) or {}), **printed}
        mapping = spec["zones"].get(form_code)
        if mapping is None:
            out.warnings.append(f"{form_code} : formulaire non transmis, ZLCompta n'a pas ses codes EDI officiels.")
            continue
        main_form = next((m["form"] for m in mapping.values() if m["form"] != "2031BIS"), None)
        before = len(out.entries)
        building = False
        for zone, target in mapping.items():
            raw = zones.get(zone)
            if edition not in target["editions"] or not isinstance(raw, (int, float)):
                continue
            if target["segment"] == "QTY":
                if round(float(raw), 2) > 0:
                    add(target["form"], target["code"], "QTY", qty(raw))
                continue
            amount = whole_euros(raw)
            if amount == 0:
                continue
            code = target["code"]
            if "code_negative" in target and amount < 0:
                code, amount = target["code_negative"], -amount
            repeated = bool(target.get("repeated"))
            if repeated and not building:
                building = True  # toutes les données d'un immeuble partagent l'indice de son numéro
                add(target["form"], "AA", "RFF", "RFF+ZZZ:1'", 1)
            add(target["form"], code, target["segment"], moa(amount), 1 if repeated else 0)
        if building:
            out.warnings.append(
                "2072-S-A1 : les loyers et charges partent sur un seul immeuble. Si la société en a plusieurs, répartissez-les "
                "sur le portail du partenaire EDI."
            )
        out.warnings += [f"{form_code} non transmis en entier — {why}." for why in spec["not_sent"].get(form_code, {}).values()]
        if form_code == "2072-S-SD" or form_code == "2072-C-SD":
            out.warnings.append(f"{form_code} : la liste des immeubles et les renseignements sur la société restent à compléter.")
        empty = spec["empty_form"].get(main_form or "")
        if len(out.entries) == before and empty and form_code not in spec["not_sent"]:
            add(main_form, empty, "CCI", "\n".join(cci("TBX", "X")))  # formulaire déposé « néant »
        if len(out.entries) == before and main_form in RESULT_CODES:
            before -= 1  # une déclaration sans montant reste à déposer, voir plus bas
        if len(out.entries) > before:
            out.forms.append(form_code)

    if any(e.form == "2031BIS" and e.code in ("BF", "BG") for e in out.entries):
        add("2031BIS", "BE", "DTM", f"DTM+ZZZ:{pivot.period_end:%Y}:602'")
    for form in {(spec["zones"].get(f) or {}).get(z, {}).get("form") for f, zs in pivot.forms.items() for z in zs} & set(RESULT_CODES):
        if not any((form, code) in sent for code in RESULT_CODES[form]):
            add(form, RESULT_CODES[form][0], "MOA", moa(0))
    return out


def prepare(
    pivot: EdiDeclarationPivot, form_edition: dict, company: Any, config: Any = None, selected_forms: Optional[List[str]] = None
) -> Tuple[TdfcDeclaration, str]:
    """Déclaration à transmettre et référence d'obligation fiscale, avec tout ce que l'utilisateur doit savoir avant l'envoi."""
    out = declaration(pivot, form_edition["edition"])
    out.warnings += [
        f"{code} : formulaire non transmis, ZLCompta n'a pas ses codes EDI officiels."
        for code in selected_forms or [] if code not in pivot.forms
    ]
    if form_edition["status"] != "OFFICIELLE":
        out.warnings.append(f"{form_edition['label']}.")
    if not any(e.form in RESULT_CODES for e in out.entries):
        out.warnings.append("Aucune déclaration de résultat (2031, 2035, 2065 ou 2072) : la DGFiP refuse une liasse seule.")
    rof, rof_warning = choose_rof(pivot, [getattr(company, "rof_is", None), getattr(config, "default_rof_tdfc", None)])
    if rof_warning:
        out.warnings.append(rof_warning)
    return out, rof


def check_tdfc_segments(segments: List[str]) -> List[str]:
    """Contrôles DGFiP qui font rejeter un formulaire ou le message : codes, signes et identification obligatoire."""
    errors: List[str] = []
    codes: List[str] = []
    for seg in segments:
        if seg.startswith("IND+"):
            key = seg[len("IND++"):]
            codes.append(key)
            if not re.fullmatch(r"[0-9A-Z -]{10}\d{10}[A-Z]{2}[A-Z]{3}", key) or key[10:12] == "00":
                errors.append(f"Code de donnée EDI-TDFC non conforme : « {key} ».")
        elif re.match(r"MOA\+ZZZ:(?!\d+(:|$))", seg):
            errors.append(f"Montant non conforme (entier sans signe attendu) : {seg}.")
    if len(codes) != len(set(codes)):
        errors.append("Donnée EDI-TDFC transmise deux fois.")
    ident = {k[20:22] for k in codes if k.startswith("F-IDENTIF ")}
    missing = [c for c in ("AA", "BA", "BB", "BF", "CA", "CB", "DA", "KD") if c not in ident]
    if missing:
        errors.append(f"F-IDENTIF incomplet : {', '.join(missing)}.")
    unknown = ident - {"AA", "AB", "AC", "BA", "BB", "BC", "BD", "BF", "CA", "CB", "CC", "CD", "CE", "CF", "DA", "KD"}
    if unknown:
        errors.append(f"F-IDENTIF : codes inconnus {', '.join(sorted(unknown))}.")
    results = {k[:10].strip(): set() for k in codes}
    for k in codes:
        results[k[:10].strip()].add(k[20:22])
    if not any(results.get(form, set()) & set(wanted) for form, wanted in RESULT_CODES.items()):
        errors.append("Aucune donnée de résultat dans la déclaration (contrôle DGFiP 012).")
    return errors
