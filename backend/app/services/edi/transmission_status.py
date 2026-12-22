"""
Ce qu'une ligne du journal EDI prouve réellement.

- NON_TRANSMIS : un fichier a été généré sur ce poste, rien n'est parti ;
- SIMULATION   : le flux est passé par un simulateur local, rien n'est parti non plus ;
- TEST         : un partenaire a reçu un fichier marqué « test » : il ne vaut pas déclaration ;
- REEL         : un partenaire EDI a reçu le dépôt.

Les anciennes versions enregistraient « ACCEPTE_CONTRL » et « ACCEPTE_DGFIP » sans aucun envoi :
ces lignes sont relues comme non transmises.
"""
from ...models import EdiTransmission

STATUS_GENERATED = "GENERE_NON_TRANSMIS"
STATUS_UNCONFIRMED = "DEPOT_A_VERIFIER"  # envoi tenté, sans numéro de dépôt du partenaire
LEGACY_FAKE_STATUSES = ("ACCEPTE_CONTRL", "ACCEPTE_DGFIP")

KIND_NOT_SENT = "NON_TRANSMIS"
KIND_SIMULATION = "SIMULATION"
KIND_TEST = "TEST"
KIND_REAL = "REEL"

_REAL_LABELS = {
    "SUBMITTED": "Déposé, en attente de la DGFiP",
    "ENVOYE_ADS": "Déposé, en attente de la DGFiP",
    "ACCEPTED": "Accepté par la DGFiP",
    "ACCEPTE_ACS": "Accepté par la DGFiP",
    "REJECTED": "Rejeté par la DGFiP",
    "REJETE_ARS": "Rejeté par la DGFiP",
}


def is_test_file(edi_content: str) -> bool:
    """Donnée 0035 de l'en-tête UNB à 1 : l'administration traite le fichier comme un essai."""
    unb = next((s.strip() for s in (edi_content or "").split("'") if s.strip().startswith("UNB+")), "")
    parts = unb.split("+")
    return len(parts) > 11 and parts[11] == "1"


def has_provisional_attestation(edi_content: str) -> bool:
    return any(s.strip().startswith("RFF+AUO:EN-COURS") for s in (edi_content or "").split("'"))


def transmission_kind(tx: EdiTransmission) -> str:
    status = (tx.status or "").upper()
    if status in (STATUS_GENERATED, STATUS_UNCONFIRMED, "BROUILLON", "DRAFT", "VALIDATED", *LEGACY_FAKE_STATUSES):
        return KIND_NOT_SENT
    provider = (tx.provider_name or "").lower()
    if provider == "mock" or "SANDBOX" in (tx.dgfip_message or "") or "SANDBOX" in (tx.ack_history_json or ""):
        return KIND_SIMULATION
    if provider in ("", "edifact_local"):
        return KIND_NOT_SENT
    return KIND_TEST if is_test_file(tx.edi_content) else KIND_REAL


def transmission_label(tx: EdiTransmission) -> str:
    kind = transmission_kind(tx)
    if tx.status == STATUS_UNCONFIRMED:
        return "Dépôt non confirmé, à vérifier chez le partenaire"
    if kind == KIND_SIMULATION:
        return "Simulation, rien n'a été envoyé"
    if kind == KIND_TEST:
        return "Fichier de test, ne vaut pas déclaration"
    if kind == KIND_NOT_SENT:
        return "Brouillon, non transmis" if (tx.status or "").upper() in ("BROUILLON", "DRAFT") else "Fichier généré, non transmis"
    return _REAL_LABELS.get((tx.status or "").upper(), tx.status or "")


def transmission_flags(tx: EdiTransmission) -> dict:
    """Champs ajoutés à toutes les réponses de l'API qui décrivent une télétransmission."""
    return {"transmission_kind": transmission_kind(tx), "status_label": transmission_label(tx)}
