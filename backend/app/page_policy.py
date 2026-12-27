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
