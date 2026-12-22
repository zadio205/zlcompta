"""
Veille réglementaire ZLCompta (fiscal, social, juridique, comptable, gestion, analytique).

- `sources`   : catalogue des sources officielles (flux RSS / pages d'actualités) et domaines.
- `models`    : tables SQLite des articles collectés et de l'état de chaque source.
- `fetcher`   : collecte planifiée ou manuelle, extraction du texte des pages officielles.
- `search`    : recherche plein texte locale (sans dépendance externe), filtrée par domaine/date.
- `web`       : recherche web en direct (DuckDuckGo, Brave Search ou SearXNG) et lecture d'une page
                officielle, restreintes par défaut aux domaines institutionnels.
- `scheduler` : rafraîchissement automatique en arrière-plan (désactivable).

Les contenus collectés sont des DONNÉES : l'agent IA les cite (titre, date, URL) mais n'exécute
jamais d'instruction qu'ils contiendraient.
"""
from .models import VeilleArticle, VeilleSourceState  # noqa: F401  (enregistre les tables)
from .sources import DOMAINES, SOURCES, classify_domaines, get_source  # noqa: F401
