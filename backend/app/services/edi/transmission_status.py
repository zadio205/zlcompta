"""
Ce qu'une ligne du journal EDI prouve réellement.

- NON_TRANSMIS : un fichier a été généré sur ce poste, rien n'est parti ;
- SIMULATION   : le flux est passé par un simulateur local, rien n'est parti non plus ;
- REEL         : un partenaire EDI a reçu le dépôt.

Les anciennes versions enregistraient « ACCEPTE_CONTRL » et « ACCEPTE_DGFIP » sans aucun envoi :
ces lignes sont relues comme non transmises.
"""
from ...models import EdiTransmission

STATUS_GENERATED = "GENERE_NON_TRANSMIS"
LEGACY_FAKE_STATUSES = ("ACCEPTE_CONTRL", "ACCEPTE_DGFIP")

KIND_NOT_SENT = "NON_TRANSMIS"
KIND_SIMULATION = "SIMULATION"
KIND_REAL = "REEL"

_REAL_LABELS = {
    "SUBMITTED": "Déposé, en attente de la DGFiP",
    "ENVOYE_ADS": "Déposé, en attente de la DGFiP",
    "ACCEPTED": "Accepté par la DGFiP",
    "ACCEPTE_ACS": "Accepté par la DGFiP",
    "REJECTED": "Rejeté par la DGFiP",
    "REJETE_ARS": "Rejeté par la DGFiP",
}


def transmission_kind(tx: EdiTransmission) -> str:
    status = (tx.status or "").upper()
    if status in (STATUS_GENERATED, "BROUILLON", "DRAFT", "VALIDATED", *LEGACY_FAKE_STATUSES):
        return KIND_NOT_SENT
    provider = (tx.provider_name or "").lower()
    if provider == "mock" or "SANDBOX" in (tx.dgfip_message or "") or "SANDBOX" in (tx.ack_history_json or ""):
        return KIND_SIMULATION
    if provider in ("", "edifact_local"):
        return KIND_NOT_SENT
    return KIND_REAL


def transmission_label(tx: EdiTransmission) -> str:
    kind = transmission_kind(tx)
    if kind == KIND_SIMULATION:
        return "Simulation, rien n'a été envoyé"
    if kind == KIND_NOT_SENT:
        return "Brouillon, non transmis" if (tx.status or "").upper() in ("BROUILLON", "DRAFT") else "Fichier généré, non transmis"
    return _REAL_LABELS.get((tx.status or "").upper(), tx.status or "")


def transmission_flags(tx: EdiTransmission) -> dict:
    """Champs ajoutés à toutes les réponses de l'API qui décrivent une télétransmission."""
    return {"transmission_kind": transmission_kind(tx), "status_label": transmission_label(tx)}
