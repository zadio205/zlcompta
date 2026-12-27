"""DAS2 et IFU d'un dossier : montants tirés de la comptabilité, corrections du cabinet, contrôles et fichier à déposer."""
import csv
import hashlib
import io
import json
from datetime import date
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...database import take_write_lock
from ...models import Company, EdiConfiguration, FiscalYear, ReturnBeneficiary, ReturnLine, ThirdParty
from ..edi.tdfc_format import whole_euros
from ..paf import append_audit_block
from . import files
from .capital_income import INCOME_TAX_RATE, compute_income, social_rate
from .fees import compute_fees, eur, label_key
from .identity import (
    EU_COUNTRIES, birth_errors, clean, common_errors, display_name, empty_identity, from_associate, from_third_party, parse_address, plain, siret_problem,
)

DAS2, IFU = "DAS2", "IFU"
THRESHOLD = 2400  # BOI-BIC-DECLA-30-70-20, § 140 : seules les sommes supérieures à 2 400 € par an et par bénéficiaire
ONLINE_LIMIT = 50  # saisie en ligne de la DAS2

ZONES: Dict[str, List[dict]] = {
    DAS2: [
        {"code": "H", "label": "Honoraires et vacations"},
        {"code": "C", "label": "Commissions"},
        {"code": "CO", "label": "Courtages"},
        {"code": "R", "label": "Ristournes"},
        {"code": "JP", "label": "Jetons de présence"},
        {"code": "DA", "label": "Droits d'auteur"},
        {"code": "DI", "label": "Droits d'inventeur"},
        {"code": "AR", "label": "Autres rémunérations"},
        {"code": "I", "label": "Indemnités et remboursements"},
        {"code": "V", "label": "Avantages en nature"},
        {"code": "RAS", "label": "Retenue à la source (non-résident)"},
        {"code": "TVA", "label": "TVA nette sur droits d'auteur"},
    ],
    IFU: [
        {"code": "AY", "label": "Dividendes éligibles à l'abattement de 40 %"},
        {"code": "AZ", "label": "Distributions sans abattement"},
        {"code": "AR", "label": "Intérêts de comptes courants"},
        {"code": "AD", "label": "Prélèvement de 12,8 % versé"},
        {"code": "DQ", "label": "Déjà soumis aux prélèvements sociaux"},
        {"code": "BS", "label": "Soumis aux cotisations des indépendants (plus de 10 % du capital)"},
    ],
}
MANUAL = "MANUEL:"  # repère d'un bénéficiaire sans écriture
MAX_AMOUNT = 9_999_999_999  # dix chiffres dans les fichiers
PAID_ZONES = tuple(z["code"] for z in ZONES[DAS2] if z["code"] not in ("RAS", "TVA"))
OPTIONS = {
    DAS2: {
        "VN": "Nourriture", "VL": "Logement", "VV": "Voiture", "VA": "Autres avantages", "VT": "Outils informatiques",
        "IF": "Allocation forfaitaire", "IR": "Remboursement de frais", "IP": "Prise en charge directe",
        "TR": "Retenue à taux réduit", "TD": "Dispense de retenue",
    },
    IFU: {"DISPENSE_DIVIDENDES": "Dispense du 12,8 % sur les dividendes", "DISPENSE_INTERETS": "Dispense du 12,8 % sur les intérêts"},
}
# Dates fixées par les cahiers des charges de la campagne 2027
DEADLINES = {(DAS2, 2026): "2027-05-18", (IFU, 2026): "2027-02-15"}


def _company(db: Session, company_id: int) -> Company:
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")
    return company


def _check(kind: str, year: int) -> None:
    if kind not in ZONES:
        raise HTTPException(status_code=404, detail="Déclaration inconnue : DAS2 ou IFU.")
    if not 2000 <= year <= date.today().year:
        raise HTTPException(status_code=400, detail="Année de versement hors limites.")


def _computed(db: Session, company: Company, kind: str, year: int) -> tuple[Dict[str, dict], dict]:
    """Bénéficiaires trouvés en comptabilité, par repère, et ce qui concerne toute la déclaration."""
    if kind == DAS2:
        return {
            key: {
                "label": p.label, "amounts": p.amounts, "aux": p.aux, "unpaid": p.unpaid, "payments": p.payments, "warnings": p.warnings,
            }
            for key, p in compute_fees(db, company.id, year).items()
        }, {"warnings": [], "withheld": 0.0}
    income = compute_income(db, company, year)
    return {
        key: {
            "label": h.label, "amounts": {"AY": h.dividends, "AR": h.interest}, "aux": "", "unpaid": 0.0, "payments": h.payments, "warnings": h.warnings,
        }
        for key, h in income.holders.items()
    }, {"warnings": income.warnings, "withheld": income.withheld}


def _merge(parts: List[dict]) -> dict:
    out = {"label": "", "amounts": {}, "aux": "", "unpaid": 0.0, "payments": [], "warnings": []}
    for part in parts:
        out["label"] = out["label"] or part["label"]
        out["aux"] = out["aux"] or part["aux"]
        out["unpaid"] = round(out["unpaid"] + part["unpaid"], 2)
        out["payments"] += part["payments"]
        out["warnings"] += part["warnings"]
        for zone, amount in part["amounts"].items():
            out["amounts"][zone] = round(out["amounts"].get(zone, 0.0) + amount, 2)
    out["payments"].sort(key=lambda p: p["date"])
    return out


def _complete_income(amounts: Dict[str, float], manual: Dict[str, float], options: List[str], person: bool) -> Dict[str, float]:
    """Prélèvement et assiette sociale d'un associé, à partir des montants bruts, corrigés ou non."""
    gross = {**amounts, **manual}
    value = lambda zone: gross.get(zone, 0.0)  # noqa: E731
    taxed = 0
    if person:
        distributed = value("AY") + value("AZ")
        taxed += 0 if "DISPENSE_DIVIDENDES" in options else whole_euros(distributed * INCOME_TAX_RATE)
        taxed += 0 if "DISPENSE_INTERETS" in options else whole_euros(value("AR") * INCOME_TAX_RATE)
    social = value("AY") + value("AZ") + value("AR") - value("BS") if person else 0.0
    return {**amounts, "AD": float(taxed), "DQ": round(social, 2)}


def _errors(kind: str, identity: dict, amounts: Dict[str, int], options: List[str]) -> List[str]:
    errors = common_errors(identity)
    if any(amount < 0 for amount in amounts.values()):
        errors.append("Un montant négatif ne se déclare pas.")
    if any(amount > MAX_AMOUNT for amount in amounts.values()):
        errors.append("Montant trop grand pour le fichier de la DGFiP.")
    if kind == IFU:
        if identity["country_code"]:
            errors.append(
                "Bénéficiaire résidant à l'étranger : ses revenus et la retenue à la source vont en zones BN et BP, que ZLCompta ne remplit pas. "
                "Écartez-le ici et déclarez-le en ligne."
            )
        if identity["is_person"]:
            errors += birth_errors(identity)
        elif not identity["siret"] and not identity["country_code"]:
            errors.append("SIRET à compléter : il est attendu pour une société française.")
        return errors
    if amounts.get("V") and not any(o.startswith("V") for o in options):
        errors.append("Nature de l'avantage à cocher.")
    if amounts.get("I") and not any(o.startswith("I") for o in options):
        errors.append("Nature de l'indemnité ou du remboursement à cocher.")
    creator = amounts.get("DA") or amounts.get("DI")
    if creator and identity["is_person"] and identity["country_code"] in EU_COUNTRIES and not identity["birth_date"]:
        errors.append("Date de naissance à compléter : elle est obligatoire pour un auteur ou un inventeur résidant dans l'Union européenne.")
    return errors


def _row_warnings(kind: str, identity: dict, amounts: Dict[str, int], manual: Dict[str, float]) -> List[str]:
    warnings = []
    if kind == DAS2:
        if not identity["siret"] and not identity["country_code"]:
            warnings.append("SIRET absent : à indiquer s'il est connu.")
        if not identity["profession"]:
            warnings.append("Profession absente.")
        if amounts.get("DA") and "TVA" not in manual:
            warnings.append("TVA nette sur droits d'auteur à saisir si vous la retenez pour l'auteur (0 sinon) : ZLCompta ne la calcule pas.")
    elif amounts.get("DQ", 0) + amounts.get("BS", 0) > amounts.get("AY", 0) + amounts.get("AZ", 0) + amounts.get("AR", 0):
        warnings.append("L'assiette sociale dépasse les revenus déclarés.")
    return warnings


def _prefill(kind: str, company: Company, parties: Dict[str, ThirdParty], found: dict) -> dict:
    if kind == IFU:
        return from_associate(found["label"])
    party = parties.get(f"AUX:{found['aux'].strip().upper()}") or parties.get(f"NOM:{plain(found['label'])}")
    return from_third_party(party, found["label"])


def _parties(db: Session, company_id: int) -> Dict[str, ThirdParty]:
    out: Dict[str, ThirdParty] = {}
    for party in db.query(ThirdParty).filter(ThirdParty.company_id == company_id, ThirdParty.party_type == "FOURNISSEUR"):
        out[f"AUX:{party.code_aux.strip().upper()}"] = party
        out.setdefault(f"NOM:{plain(party.name)}", party)
    return out


def _declarant(company: Company) -> dict:
    address = parse_address(company.address or "")
    return {
        **empty_identity(), **address, "company_name": company.name, "siret": "".join(c for c in company.siret or "" if c.isdigit()),
        "postal_code": (company.postal_code or address.get("postal_code") or "").strip(), "city": company.city or address.get("city") or "",
        "ape_code": (company.ape_code or "").replace(".", ""), "activity": company.activity_description or "", "legal_form": company.legal_form or "",
    }


def _declarant_errors(declarant: dict) -> List[str]:
    errors = []
    if not declarant["siret"]:
        errors.append("SIRET du dossier à compléter dans la fiche client.")
    elif problem := siret_problem(declarant["siret"]):
        errors.append(f"Fiche client : {problem[0].lower()}{problem[1:]}")
    if not (declarant["postal_code"].isdigit() and len(declarant["postal_code"]) == 5 and declarant["city"]):
        errors.append("Adresse du dossier à compléter dans la fiche client (code postal et ville).")
    if len(declarant["ape_code"]) != 5:
        errors.append("Code APE du dossier à compléter dans la fiche client.")
    return errors


def _default_contact(db: Session, company: Company) -> dict:
    """Personne à contacter et remettant : le cabinet s'il a renseigné son SIRET pour l'EDI, sinon le dossier lui-même."""
    config = (
        db.query(EdiConfiguration)
        .filter(EdiConfiguration.company_id.is_(None) | (EdiConfiguration.company_id == company.id), EdiConfiguration.sender_siret != "")
        .order_by(EdiConfiguration.company_id.is_(None))
        .first()
    )
    sender = "".join(c for c in (config.sender_siret if config else "") or "" if c.isdigit())
    return {
        "name": company.director_name or "", "phone": company.director_phone or "", "email": company.director_email or "",
        "siren": sender[:9] if len(sender) == 14 else company.siren,
    }


def build_return(db: Session, company_id: int, kind: str, year: int) -> dict:
    _check(kind, year)
    company = _company(db, company_id)
    found, overall = _computed(db, company, kind, year)
    parties = _parties(db, company_id) if kind == DAS2 else {}
    known = db.query(ReturnBeneficiary).filter_by(company_id=company_id, kind=kind).order_by(ReturnBeneficiary.id).all()
    saved = {l.beneficiary_id: l for l in db.query(ReturnLine).filter_by(company_id=company_id, year=year)}

    groups = []
    taken = set()
    for b in known:
        keys = [b.source_key, *json.loads(b.merged_keys_json)]
        taken.update(keys)
        parts = [found[k] for k in keys if k in found]
        # Ajouté à la main : aucune écriture ne le ramènerait l'année suivante
        if parts or b.id in saved or b.source_key.startswith(MANUAL):
            groups.append((b, b.source_key, _merge(parts)))
    groups += [(None, key, _merge([part])) for key, part in found.items() if key not in taken]

    rows = []
    for b, key, data in groups:
        line = saved.get(b.id) if b else None
        identity = {**empty_identity(), **json.loads(b.identity_json)} if b else _prefill(kind, company, parties, data)
        manual = json.loads(line.amounts_json) if line else {}
        options = json.loads(line.options_json).get("options", []) if line else []
        computed = data["amounts"]
        if kind == IFU:
            computed = _complete_income(computed, manual, options, bool(identity["is_person"]) and not identity["country_code"])
        exact = {z["code"]: manual.get(z["code"], computed.get(z["code"], 0.0)) for z in ZONES[kind]}
        amounts = {zone: whole_euros(value) for zone, value in exact.items()}
        excluded = bool(line and line.excluded)
        if kind == DAS2:
            total = round(sum(exact[z] for z in PAID_ZONES), 2)
            due = total > THRESHOLD
        else:
            total = round(exact["AY"] + exact["AZ"] + exact["AR"], 2)
            due = total > 0
        errors = _errors(kind, identity, amounts, options)
        state = "ECARTE" if excluded else "SOUS_SEUIL" if not due else "A_COMPLETER" if errors else "PRET"
        rows.append({
            "key": key, "id": b.id if b else None, "name": display_name(identity) or data["label"], "source_label": data["label"], "identity": identity,
            "merged_keys": json.loads(b.merged_keys_json) if b else [], "computed": {z: round(v, 2) for z, v in computed.items()}, "manual": manual,
            "amounts": amounts, "options": options, "note": line.note if line else "", "total": total, "unpaid": data["unpaid"], "payments": data["payments"],
            "state": state, "errors": errors if due and not excluded else [],
            "warnings": list(dict.fromkeys(data["warnings"])) + (_row_warnings(kind, identity, amounts, manual) if due and not excluded else []),
        })
    rows.sort(key=lambda r: (-r["total"], r["name"]))

    declared = [r for r in rows if r["state"] in ("PRET", "A_COMPLETER")]
    warnings = list(overall["warnings"])
    if kind == IFU and declared:
        social = sum(whole_euros(r["amounts"]["DQ"] * social_rate(year)) for r in declared)
        expected = sum(r["amounts"]["AD"] for r in declared) + social
        if abs(expected - overall["withheld"]) > 2 + len(declared):
            warnings.append(
                f"Retenues attendues sur ces versements : {eur(expected)} (12,8 % sauf dispense, et {social_rate(year) * 100:.1f} % de prélèvements sociaux). "
                f"La comptabilité en a passé {eur(overall['withheld'])} : vérifiez la 2777 et les dispenses."
                .replace("17.2", "17,2").replace("18.6", "18,6")
            )
    same_siret: Dict[str, List[str]] = {}
    for r in declared:
        if r["identity"]["siret"]:
            same_siret.setdefault(str(r["identity"]["siret"]), []).append(r["name"])
    warnings += [f"Même SIRET {siret} pour {' et '.join(names)} : à regrouper." for siret, names in same_siret.items() if len(names) > 1]
    years = {y for fy in db.query(FiscalYear).filter_by(company_id=company_id) for y in range(fy.start_date.year, fy.end_date.year + 1)}
    declarant_errors = _declarant_errors(_declarant(company))
    return {
        "kind": kind, "year": year, "years": sorted((y for y in years | {year} if y <= date.today().year), reverse=True), "zones": ZONES[kind],
        "options": [{"code": c, "label": label} for c, label in OPTIONS[kind].items()], "threshold": THRESHOLD if kind == DAS2 else 0,
        "deadline": DEADLINES.get((kind, year)), "online_limit": ONLINE_LIMIT if kind == DAS2 else None, "rows": rows,
        "totals": {z["code"]: sum(r["amounts"][z["code"]] for r in declared) for z in ZONES[kind]}, "declared_count": len(declared),
        "blocking_count": sum(1 for r in declared if r["errors"]), "declarant_errors": declarant_errors, "warnings": warnings,
        "contact": _default_contact(db, company), "ready": bool(declared) and not declarant_errors and not any(r["errors"] for r in declared),
    }


def _beneficiary(db: Session, company_id: int, kind: str, key: str) -> Optional[ReturnBeneficiary]:
    for b in db.query(ReturnBeneficiary).filter_by(company_id=company_id, kind=kind).populate_existing():
        if key == b.source_key or key in json.loads(b.merged_keys_json):
            return b
    return None


def _get_or_create(db: Session, company_id: int, kind: str, year: int, key: str) -> ReturnBeneficiary:
    b = _beneficiary(db, company_id, kind, key)
    if b is None:
        row = next((r for r in build_return(db, company_id, kind, year)["rows"] if r["key"] == key), None)
        if row is None:
            raise HTTPException(status_code=404, detail="Bénéficiaire introuvable : actualisez la page.")
        b = ReturnBeneficiary(company_id=company_id, kind=kind, source_key=key, identity_json=json.dumps(row["identity"], ensure_ascii=False))
        db.add(b)
        db.flush()
    return b


def _line(db: Session, b: ReturnBeneficiary, year: int) -> ReturnLine:
    line = db.query(ReturnLine).filter_by(beneficiary_id=b.id, year=year).first()
    if line is None:
        line = ReturnLine(company_id=b.company_id, beneficiary_id=b.id, year=year, options_json="{}", amounts_json="{}", note="", excluded=False)
        db.add(line)
    return line


def save_row(db: Session, company_id: int, kind: str, year: int, data: dict) -> dict:
    """Enregistre l'identité et les corrections d'un bénéficiaire. Sans repère : bénéficiaire ajouté à la main."""
    _check(kind, year)
    _company(db, company_id)
    take_write_lock(db, company_id)
    identity = clean(data["identity"])
    zones = {z["code"] for z in ZONES[kind]}
    if set(data["amounts"]) - zones or set(data["options"]) - set(OPTIONS[kind]):
        raise HTTPException(status_code=400, detail="Zone ou option inconnue de cette déclaration.")
    if any(amount < 0 for amount in data["amounts"].values()):
        raise HTTPException(status_code=400, detail="Un montant négatif ne se déclare pas.")
    if any(amount > MAX_AMOUNT for amount in data["amounts"].values()):
        raise HTTPException(status_code=400, detail="Montant trop grand pour le fichier de la DGFiP.")
    if data["key"]:
        b = _get_or_create(db, company_id, kind, year, data["key"])
    else:
        name = display_name(identity)
        if not name:
            raise HTTPException(status_code=400, detail="Indiquez le nom du bénéficiaire.")
        key = f"{MANUAL}{label_key(name)}"
        if _beneficiary(db, company_id, kind, key):
            raise HTTPException(status_code=409, detail=f"{name} a déjà été ajouté à la main : ouvrez sa fiche, au besoin parmi les bénéficiaires non déclarés.")
        b = ReturnBeneficiary(company_id=company_id, kind=kind, source_key=key)
        db.add(b)
        db.flush()
    b.identity_json = json.dumps(identity, ensure_ascii=False)
    line = _line(db, b, year)
    line.excluded = data["excluded"]
    line.note = data["note"].strip()
    line.amounts_json = json.dumps({z: round(v, 2) for z, v in data["amounts"].items()})
    line.options_json = json.dumps({"options": data["options"]})
    db.commit()
    return build_return(db, company_id, kind, year)


def merge_rows(db: Session, company_id: int, kind: str, year: int, key: str, into: str) -> dict:
    """Deux repères comptables pour un même bénéficiaire : leurs sommes se cumulent, sur toutes les années."""
    _check(kind, year)
    take_write_lock(db, company_id)
    if key == into:
        raise HTTPException(status_code=400, detail="Choisissez un autre bénéficiaire.")
    target = _get_or_create(db, company_id, kind, year, into)
    source = _beneficiary(db, company_id, kind, key)
    if source is target:
        raise HTTPException(status_code=400, detail="Ces deux lignes sont déjà regroupées.")
    keys = [source.source_key, *json.loads(source.merged_keys_json)] if source else [key]
    if source:
        if db.query(ReturnLine).filter(ReturnLine.beneficiary_id == source.id, ReturnLine.amounts_json != "{}").first():
            raise HTTPException(status_code=400, detail="Cette ligne a des montants saisis à la main : retirez-les avant de la regrouper.")
        db.query(ReturnLine).filter_by(beneficiary_id=source.id).delete()
        db.delete(source)
    target.merged_keys_json = json.dumps([*json.loads(target.merged_keys_json), *keys], ensure_ascii=False)
    db.commit()
    return build_return(db, company_id, kind, year)


def reset_row(db: Session, company_id: int, kind: str, year: int, key: str) -> dict:
    """Revient au calcul de l'année. L'identité et les regroupements ne sont oubliés que si aucune autre année ne s'en sert."""
    _check(kind, year)
    take_write_lock(db, company_id)
    b = _beneficiary(db, company_id, kind, key)
    if b is None:
        raise HTTPException(status_code=404, detail="Rien n'a été enregistré pour ce bénéficiaire.")
    other_years = db.query(ReturnLine).filter(ReturnLine.beneficiary_id == b.id, ReturnLine.year != year).count()
    db.query(ReturnLine).filter_by(beneficiary_id=b.id, year=year).delete()
    if not other_years:
        db.delete(b)
    db.commit()
    return build_return(db, company_id, kind, year)


def build_file(db: Session, company_id: int, kind: str, year: int, contact: dict, *, corrective: bool, only: List[str]) -> tuple[str, str]:
    """Fichier texte prêt à compresser et chiffrer. Une rectificative d'IFU ne reprend que les bénéficiaires choisis."""
    data = build_return(db, company_id, kind, year)
    company = _company(db, company_id)
    rows = [r for r in data["rows"] if r["state"] in ("PRET", "A_COMPLETER") and (not only or r["key"] in only)]
    problems = data["declarant_errors"] + [f"{r['name']} : {e}" for r in rows for e in r["errors"]]
    if problems:
        raise HTTPException(status_code=400, detail="Fichier impossible. " + " ".join(problems[:5]))
    if not rows:
        raise HTTPException(status_code=400, detail="Aucun bénéficiaire à déclarer pour cette année : il n'y a rien à déposer.")
    if not contact["name"].strip() or not contact["phone"].strip() or "@" not in contact["email"]:
        raise HTTPException(status_code=400, detail="Indiquez la personne à contacter : nom, téléphone et adresse e-mail.")
    declarant = _declarant(company)
    if kind == DAS2:
        content = files.build_das2(year, declarant, contact, [(r["identity"], r["amounts"], r["options"]) for r in rows])
        name = files.file_name("DSAL", year, company.siren)
    else:
        numbered = []
        take_write_lock(db, company_id)
        for r in rows:
            # Le numéro enregistré reste le même pour une rectificative
            numbered.append((_get_or_create(db, company_id, kind, year, r["key"]).id, r["identity"], r["amounts"]))
        content = files.build_ifu(year, declarant, contact, numbered, corrective=corrective)
        name = files.file_name("DRCM", year, company.siren)
    append_audit_block(
        db, company_id, "DECLARATION_TIERS", f"{kind}-{year}",
        {"fichier": name, "beneficiaires": len(rows), "sha256": hashlib.sha256(content.encode("ascii")).hexdigest()},
    )
    db.commit()
    return name, content


def build_csv(db: Session, company_id: int, kind: str, year: int) -> bytes:
    """Récapitulatif pour la saisie en ligne et le dossier de travail."""
    data = build_return(db, company_id, kind, year)
    states = {"PRET": "À déclarer", "A_COMPLETER": "À compléter", "SOUS_SEUIL": "Sous le seuil", "ECARTE": "Écarté"}
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["Bénéficiaire", "SIRET", "Profession", "Adresse", "Code postal", "Ville", "Pays", *(z["label"] for z in data["zones"]), "État", "Note"])
    # Un tableur exécuterait un texte qui commence comme une formule
    safe = lambda v: f"'{v}" if str(v)[:1] in ("=", "+", "-", "@") else v  # noqa: E731
    for r in data["rows"]:
        who = r["identity"]
        street = " ".join(str(who[f]) for f in ("street_number", "street_index", "street", "address_extra") if who[f])
        texts = [r["name"], who["siret"], who["profession"], street, who["postal_code"], who["city"], who["country_name"] or "France"]
        writer.writerow([*map(safe, texts), *(r["amounts"][z["code"]] for z in data["zones"]), states[r["state"]], safe(r["note"])])
    return ("\ufeff" + out.getvalue()).encode("utf-8")
