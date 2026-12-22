"""
Catalogue des sources officielles de la veille réglementaire.

Chaque source est vérifiée accessible sans contournement : un site qui refuse les robots
(BOSS, URSSAF, Légifrance derrière Cloudflare) n'est pas « forcé » ; ses actualités arrivent
alors par Service-public Pro / travail-emploi.gouv.fr, ou par la recherche web en direct.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Dict, List, Optional

DOMAINES: List[str] = ["fiscal", "social", "juridique", "comptable", "gestion", "analytique"]

# kind = "rss"        : flux RSS 2.0 ou Atom
# kind = "html_links" : page d'actualités ; `link_pattern` (regex sur href) repère les articles
SOURCES: List[dict] = [
    {
        "id": "bofip",
        "name": "BOFiP-Impôts — Actualités",
        "kind": "html_links",
        "url": "https://bofip.impots.gouv.fr/",
        "link_pattern": r"^/bofip/\d+-PGP\.html/ACTU-\d{4}-\d+$",
        "domaines": ["fiscal"],
        "enabled": True,
        "fetch_content": True,
    },
    {
        "id": "service_public_pro",
        "name": "Service-public.fr — Actualités professionnels",
        "kind": "rss",
        "url": "https://www.service-public.fr/abonnements/rss/actu-actu-pro.rss",
        "domaines": [],  # source généraliste : domaines déduits des mots-clés
        "enabled": True,
        "fetch_content": True,
    },
    {
        "id": "anc",
        "name": "Autorité des normes comptables (ANC)",
        "kind": "rss",
        "url": "https://www.anc.gouv.fr/rss.xml",
        "domaines": ["comptable"],
        "enabled": True,
        "fetch_content": True,
    },
    {
        "id": "travail_emploi",
        "name": "Ministère du Travail — Actualités",
        "kind": "rss",
        "url": "https://travail-emploi.gouv.fr/rss.xml",
        "domaines": ["social"],
        "enabled": True,
        "fetch_content": False,
    },
    {
        "id": "oec",
        "name": "Ordre des experts-comptables",
        "kind": "rss",
        "url": "https://www.experts-comptables.fr/rss.xml",
        "domaines": ["gestion"],
        "enabled": True,
        "fetch_content": False,
    },
    {
        "id": "cnil",
        "name": "CNIL — Actualités",
        "kind": "rss",
        "url": "https://www.cnil.fr/fr/rss.xml",
        "domaines": ["juridique"],
        "enabled": True,
        "fetch_content": False,
    },
    {
        "id": "douane",
        "name": "Douane — Actualités",
        "kind": "rss",
        "url": "https://www.douane.gouv.fr/rss.xml",
        "domaines": ["fiscal"],
        "enabled": True,
        "fetch_content": False,
    },
    {
        "id": "amf",
        "name": "AMF — Actualités",
        "kind": "rss",
        "url": "https://www.amf-france.org/fr/flux-rss/display/21",
        "domaines": ["juridique"],
        "enabled": False,  # volumineux, utile surtout aux sociétés cotées
        "fetch_content": False,
    },
]

_SOURCES_BY_ID: Dict[str, dict] = {s["id"]: s for s in SOURCES}

# Domaines institutionnels autorisés pour la recherche web et la lecture de pages.
OFFICIAL_DOMAINS: List[str] = [
    "gouv.fr",  # impots.gouv.fr, bofip, economie, travail-emploi, boss, anc, douane, service-public...
    "service-public.fr",
    "legifrance.gouv.fr",
    "urssaf.fr",
    "net-entreprises.fr",
    "experts-comptables.fr",
    "cncc.fr",
    "cnil.fr",
    "amf-france.org",
    "europa.eu",
    "bpifrance.fr",
    "infogreffe.fr",
    "inpi.fr",
    "insee.fr",
    "assemblee-nationale.fr",
    "senat.fr",
    "conseil-etat.fr",
    "courdecassation.fr",
    "ifrs.org",
]

_KEYWORDS: Dict[str, List[str]] = {
    "fiscal": [
        "tva", "impot", "fiscal", "fiscale", "fiscaux", "fiscalite", "taxe", "cfe", "cvae", "bic", "bnc", "liasse",
        "credit d'impot", "credit d impot", "douane", "droits d'enregistrement", "facturation electronique",
        "facture electronique", "e-invoicing", "plus-value", "dgfip", "is", "impots.gouv", "bofip",
        "deficit", "amortissement fiscal", "prelevement a la source",
    ],
    "social": [
        "paie", "salaire", "salarie", "cotisation", "urssaf", "smic", "dsn", "emploi", "apprenti",
        "retraite", "conge", "travail", "prud'hom", "chomage", "mutuelle", "prevoyance", "embauche",
        "licenciement", "rupture conventionnelle", "teletravail", "boss", "securite sociale", "avantage en nature",
        "indemnite", "heures supplementaires", "convention collective",
    ],
    "juridique": [
        "societe", "statuts", "rgpd", "cnil", "contrat", "juridique", "tribunal", "assemblee generale",
        "greffe", "rne", "beneficiaires effectifs", "droit", "bail", "sanction", "procedure collective",
        "liquidation", "redressement", "cession", "dissolution", "commissaire aux comptes", "conformite",
        "donnees personnelles", "loi", "decret", "ordonnance",
    ],
    "comptable": [
        "anc", "pcg", "plan comptable", "norme comptable", "normes comptables", "reglement anc",
        "comptes annuels", "consolidation", "ifrs", "comptable", "comptabilite", "fec", "durabilite",
        "csrd", "bilan", "annexe", "provision", "depreciation", "avis n",
    ],
    "gestion": [
        "tresorerie", "financement", "aide", "pret", "bpi", "gestion", "investissement", "subvention",
        "export", "creation d'entreprise", "createur", "auto-entrepreneur", "micro-entrepreneur",
        "delais de paiement", "impayes", "affacturage", "prevention des difficultes", "rentabilite",
    ],
    "analytique": [
        "analytique", "cout de revient", "couts complets", "centre de cout", "centres de couts",
        "tableau de bord", "budget", "marge", "seuil de rentabilite", "controle de gestion",
        "prix de revient", "imputation rationnelle", "methode abc", "previsionnel",
    ],
}

# Mots entiers (pluriel en « s »/« x » toléré) : « anc » ne doit pas trouver « france ».
_KEYWORD_PATTERNS: Dict[str, "re.Pattern[str]"] = {
    dom: re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(k) for k in kws) + r")[sx]?(?![a-z0-9])")
    for dom, kws in _KEYWORDS.items()
}


def normalize(text: str) -> str:
    """Minuscules sans accents, espaces normalisés (pour la recherche et la classification)."""
    t = str(text or "").replace("’", "'").replace("\u00a0", " ")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"\s+", " ", t).strip()


def classify_domaines(text: str, defaults: Optional[List[str]] = None) -> List[str]:
    """Domaines de veille d'une actualité : ceux de sa source + ceux repérés par mots-clés."""
    low = normalize(text)
    found = list(defaults or [])
    for dom, pattern in _KEYWORD_PATTERNS.items():
        if dom not in found and pattern.search(low):
            found.append(dom)
    if not found:
        found = ["gestion"]
    return [d for d in DOMAINES if d in found]


def get_source(source_id: str) -> Optional[dict]:
    return _SOURCES_BY_ID.get(source_id)


def is_official_url(url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in OFFICIAL_DOMAINS)
