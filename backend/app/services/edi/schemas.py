"""
Format Pivot Interne EDI-TDFC (Pydantic v2).
Découple totalement le moteur comptable ZLCompta du format de transport partenaire (EDIFACT, JSON REST Teledec, etc.).
"""
from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional, Union
from pydantic import Field

from ...schemas import ApiModel


EdiTransmissionStatus = Literal["DRAFT", "VALIDATED", "SUBMITTED", "ACCEPTED", "REJECTED"]
ZoneValue = Union[float, int, str]


class EdiDeclarant(ApiModel):
    siren: str = Field(..., description="Numéro SIREN à 9 chiffres")
    siret: Optional[str] = Field(default=None, description="Numéro SIRET à 14 chiffres")
    name: str = Field(..., description="Dénomination sociale ou nom du déclarant")
    legal_form: Optional[str] = Field(default=None, description="Forme juridique (SAS, EURL, SCI, EI...)")
    ape_code: Optional[str] = Field(default=None, description="Code NAF/APE")
    rof: str = Field(default="IS1", description="Référence d'Obligation Fiscale DGFiP (ex. IS1, BIC1, BNC1, RF1)")
    address: Optional[str] = None
    postal_code: Optional[str] = None
    city: Optional[str] = None
    country: str = "FR"


class EdiFormPayload(ApiModel):
    form_code: str = Field(..., description="Code officiel DGFiP (ex. 2033-A-SD, 2050-SD, 2065-SD, 2035-A-SD, 2072-S-A1-SD)")
    cerfa_ref: Optional[str] = Field(default=None, description="Numéro CERFA millésimé (ex. 15948*08)")
    edifact_code: Optional[str] = Field(default=None, description="Code tableau EDIFACT sur 10 caractères")
    zones: Dict[str, ZoneValue] = Field(default_factory=dict, description="Zones TDFC {code_zone: valeur}")


class EdiDeclarationPivot(ApiModel):
    """
    Format Pivot Interne envoyé aux adapters EDI (`MockEdiAdapter`, `PartnerApiAdapter`).
    Contient le millésime, le déclarant (SIREN/SIRET/ROF), les dates d'exercice et le dictionnaire
    `forms: {code_formulaire: {code_zone: valeur}}`.
    """
    millesime: int = Field(..., ge=2020, le=2100)
    procedure: str = Field(default="EDI-TDFC")
    form_type: str = Field(..., description="Famille de liasse principale (ex. 2033, 2050, 2065, 2035, 2072)")
    regime: str = Field(..., description="Régime fiscal : REEL_SIMPLIFIE | REEL_NORMAL | BNC | SCI")
    tax_system: str = Field(default="IS", description="Système d'imposition : IS | IR")
    period_start: date
    period_end: date
    declarant: EdiDeclarant
    forms: Dict[str, Dict[str, ZoneValue]] = Field(
        default_factory=dict,
        description="Dictionnaire pivot {code_formulaire: {code_zone: valeur}}",
    )
    forms_detail: List[EdiFormPayload] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class EdiSubmissionResult(ApiModel):
    provider: str
    external_tracking_id: str
    status: EdiTransmissionStatus = "SUBMITTED"
    submitted_at: datetime
    message: str = ""
    raw_response: Dict[str, Any] = Field(default_factory=dict)


class EdiStatusResponse(ApiModel):
    provider: str
    external_tracking_id: str
    status: EdiTransmissionStatus
    updated_at: datetime
    rejection_reasons: List[Dict[str, Any]] = Field(default_factory=list)
    dgfip_ack_ref: Optional[str] = None
    receipt_available: bool = False
    raw_response: Dict[str, Any] = Field(default_factory=dict)


class EdiWebhookPayload(ApiModel):
    external_tracking_id: str
    status: Literal["SUBMITTED", "ACCEPTED", "REJECTED"]
    dgfip_ack_ref: Optional[str] = None
    rejection_reasons: List[Dict[str, Any]] = Field(default_factory=list)
    event_timestamp: Optional[datetime] = None
