"""Identité du cabinet et des associés : uniquement ce qui a été saisi, jamais de valeur supposée."""
import json
from typing import List, Optional

from sqlalchemy.orm import Session

from ..models import Company, LocalUser

# Profil créé au premier lancement, en attente du vrai nom de la personne qui utilise l'application
PLACEHOLDER_USERNAME = "utilisateur.principal"
PLACEHOLDER_FULL_NAME = "Utilisateur à renseigner"


# Expert-comptable fictif des dossiers de démonstration : il ne signe jamais un vrai dossier
DEMO_ACCOUNTANT_USERNAME = "claire.ec"
DEMO_ACCOUNTANT_FULL_NAME = "Claire Moreau (Expert-Comptable)"

# SIREN fictifs des dossiers de démonstration : seuls ces dossiers peuvent contenir des données simulées
DEMO_SIRENS = frozenset({"892451203", "914782310"})


def is_demo_company(company: Company) -> bool:
    return bool(company) and company.siren in DEMO_SIRENS


def accountant_user(db: Session, company: Company) -> Optional[LocalUser]:
    """Expert-comptable actif du cabinet, s'il a été renseigné."""
    ignored = {PLACEHOLDER_FULL_NAME} | (set() if is_demo_company(company) else {DEMO_ACCOUNTANT_FULL_NAME})
    return (
        db.query(LocalUser)
        .filter(
            LocalUser.role == "EXPERT_COMPTABLE",
            LocalUser.is_active == True,  # noqa: E712
            LocalUser.full_name.notin_(ignored),
        )
        .order_by(LocalUser.id.asc())
        .first()
    )


def accountant_display_name(db: Session, company: Company) -> str:
    user = accountant_user(db, company)
    return (user.full_name or "").strip() if user else ""


def company_associates(company: Company) -> List[dict]:
    """Associés saisis dans la fiche client (liste vide si rien n'est renseigné)."""
    try:
        parsed = json.loads(getattr(company, "associates_json", "") or "[]")
    except (TypeError, ValueError):
        return []
    return [a for a in parsed if isinstance(a, dict)] if isinstance(parsed, list) else []


def main_owner(company: Company) -> tuple[str, float]:
    """Détenteur principal du capital et son pourcentage, tels que saisis (nom vide si inconnu)."""
    best_name, best_pct = "", 0.0
    for a in company_associates(company):
        name = str(a.get("name") or "").strip()
        try:
            pct = float(a.get("shares_pct") or 0.0)
        except (TypeError, ValueError):
            pct = 0.0
        if name and (not best_name or pct > best_pct):
            best_name, best_pct = name, pct
    return best_name, best_pct


def tax_regime_flags(regime: Optional[str], tax_system: Optional[str]) -> dict:
    """Indicateurs 0 ou 1 lus par les cases de la liasse réservées à un régime."""
    return {
        "regime_ir": float((tax_system or "IS").strip().upper() != "IS"),
        "regime_normal": float((regime or "").strip().upper() == "REEL_NORMAL"),
    }


def company_legal_context(db: Session, company: Company) -> dict:
    """Mentions d'identité reprises dans la liasse. Une donnée absente est signalée, pas inventée."""
    name, pct = main_owner(company)
    return {
        "owner_summary": name or "À renseigner",
        "owner_pct": pct,
        "capital_social": float(company.capital_social or 0.0),
        "subsidiaries_note": "Aucune filiale renseignée dans le dossier",
        "accountant_name": accountant_display_name(db, company) or "À renseigner",
        **tax_regime_flags(company.tax_regime, company.tax_system),
    }
