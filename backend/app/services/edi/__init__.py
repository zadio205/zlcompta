"""
Package EDI ZLCompta :
- Architecture découplée Pattern Adapter (`EdiProvider`, `MockEdiAdapter`, `PartnerApiAdapter`, `get_edi_provider`)
- Format Pivot Interne Pydantic v2 (`EdiDeclarationPivot`, `EdiDeclarant`, `EdiFormPayload`, `EdiSubmissionResult`, `EdiStatusResponse`)
- Ré-export rétrocompatible du moteur EDIFACT local (`compute_liasse_fiscale`, `compute_tva_declaration`, `generate_edi_transmission`)
"""
from .adapters import (
    EdiAckRecord,
    EdiAdapterTransportError,
    EdiDepositUnconfirmed,
    EdiProviderAdapter,
    EdiSendResponse,
    JeDeclareAdapter,
    NetDeclarationAdapter,
    resolve_edi_adapter,
)
from .base import EdiProvider
from .crypto import decrypt_secret, encrypt_secret
from .edificas_builder import EdificasBuilderService
from .factory import get_edi_provider, load_backend_env
from .validator import EdiValidatorService
from .legacy_edifact import (
    build_tva_pdf,
    compute_liasse_fiscale,
    compute_tva_declaration,
    generate_edi_transmission,
)
from .mock_adapter import MockEdiAdapter
from .partner_adapter import PartnerApiAdapter, PartnerApiConfigError
from .schemas import (
    EdiDeclarant,
    EdiDeclarationPivot,
    EdiFormPayload,
    EdiStatusResponse,
    EdiSubmissionResult,
    EdiTransmissionStatus,
    EdiWebhookPayload,
)

__all__ = [
    "EdiProvider",
    "MockEdiAdapter",
    "PartnerApiAdapter",
    "PartnerApiConfigError",
    "get_edi_provider",
    "load_backend_env",
    "EdiDeclarant",
    "EdiFormPayload",
    "EdiDeclarationPivot",
    "EdiSubmissionResult",
    "EdiStatusResponse",
    "EdiTransmissionStatus",
    "EdiWebhookPayload",
    "compute_liasse_fiscale",
    "build_tva_pdf",
    "compute_tva_declaration",
    "generate_edi_transmission",
]
