"""Règles de sécurité de la page web, communes au serveur du cabinet et au portail."""

# La page ne charge que ses propres scripts : un nom de tiers ou une pièce piégée ne peut rien exécuter.
# Autres adresses : polices, et annuaires publics des entreprises utilisés pour préremplir un dossier.
PAGE_POLICY = "; ".join((
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "img-src 'self' data: blob:",
    "connect-src 'self' blob: https://recherche-entreprises.api.gouv.fr https://data.economie.gouv.fr",
    "frame-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'self'",
))

# Formats qu'un navigateur peut exécuter quand il les ouvre directement
_ACTIVE_CONTENT = {"text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/xml"}


def isolate_active_content(headers) -> None:
    """Une pièce HTML, SVG ou XML s'affiche sans scripts et sans accès à l'API."""
    if (headers.get("content-type") or "").split(";")[0].strip().lower() in _ACTIVE_CONTENT:
        headers["Content-Security-Policy"] = "sandbox"
