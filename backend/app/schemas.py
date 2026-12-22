from datetime import date
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator


class CompanyCreate(BaseModel):
    name: str
    siren: str = Field(..., min_length=9, max_length=9)
    siret: str = Field(..., min_length=14, max_length=14)
    tva_intracom: Optional[str] = None
    ape_code: str = "6201Z"
    legal_form: str = "SAS"
    tax_regime: str = "REEL_NORMAL"
    tax_system: str = "IS"
    tva_regime: str = "CA3_MENSUEL"
    address: str = ""
    city: str = "Paris"
    postal_code: str = "75008"
    capital_social: float = 50000.0
    iban: str = "FR7630006000011234567890189"
    bic: str = "AGRIFRPPXXX"
    rof_is: str = "IS1"
    rof_tva: str = "TVA1"
    rof_cvae: str = "CVAE1"
    rcs_city: str = "Paris"
    creation_date: Optional[date] = None
    activity_description: str = ""
    director_name: str = ""
    director_email: str = ""
    director_phone: str = ""
    sie_name: str = "SIE Paris 8e Europe-Haussmann"
    mission_type: str = "PRESENTATION"
    mission_fee_annual: float = 3600.0
    kyc_status: str = "VALIDE"
    internal_notes: str = ""
    initial_millesime: int = 2025
    template_company_id: Optional[int] = None
    copy_accounts: bool = True
    copy_journals: bool = True
    copy_bank_rules: bool = True
    copy_ocr_rules: bool = True
    copy_revision_settings: bool = True
    copy_third_parties: bool = False


class CompanyUpdate(BaseModel):
    name: Optional[str] = None
    siren: Optional[str] = None
    siret: Optional[str] = None
    tva_intracom: Optional[str] = None
    ape_code: Optional[str] = None
    legal_form: Optional[str] = None
    tax_regime: Optional[str] = None
    tax_system: Optional[str] = None
    tva_regime: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    postal_code: Optional[str] = None
    capital_social: Optional[float] = None
    iban: Optional[str] = None
    bic: Optional[str] = None
    rof_is: Optional[str] = None
    rof_tva: Optional[str] = None
    rof_cvae: Optional[str] = None
    rcs_city: Optional[str] = None
    creation_date: Optional[date] = None
    activity_description: Optional[str] = None
    director_name: Optional[str] = None
    director_email: Optional[str] = None
    director_phone: Optional[str] = None
    associates: Optional[List[dict]] = None
    sie_name: Optional[str] = None
    mission_type: Optional[str] = None
    mission_fee_annual: Optional[float] = None
    kyc_status: Optional[str] = None
    internal_notes: Optional[str] = None


class FiscalYearOut(BaseModel):
    id: int
    company_id: int
    label: str
    millesime: int
    start_date: date
    end_date: date
    is_closed: bool
    pcg_version: str

    class Config:
        from_attributes = True


class CompanyOut(BaseModel):
    id: int
    name: str
    siren: str
    siret: str
    tva_intracom: Optional[str]
    ape_code: str
    legal_form: str
    tax_regime: str
    tax_system: str
    tva_regime: str
    address: str
    city: str
    postal_code: str
    capital_social: float
    iban: str
    bic: str
    rof_is: str = "IS1"
    rof_tva: str = "TVA1"
    rof_cvae: str = "CVAE1"
    rcs_city: str = "Paris"
    creation_date: Optional[date] = None
    activity_description: str = ""
    director_name: str = ""
    director_email: str = ""
    director_phone: str = ""
    associates_json: str = "[]"
    sie_name: str = ""
    mission_type: str = "PRESENTATION"
    mission_fee_annual: float = 0.0
    kyc_status: str = "VALIDE"
    internal_notes: str = ""
    fiscal_years: List[FiscalYearOut] = []

    class Config:
        from_attributes = True


class FiscalYearCreate(BaseModel):
    label: str
    millesime: int
    start_date: date
    end_date: date


class AccountOut(BaseModel):
    id: int
    number: str
    label: str
    account_class: int
    category: str
    is_auxiliary: bool
    pcg_2025_status: str
    ifrs_code: Optional[str]
    ifrs_label: Optional[str]
    co2_factor_kg_per_eur: float
    tva_default_rate: Optional[float]

    class Config:
        from_attributes = True


class AccountCreate(BaseModel):
    number: str
    label: str
    category: str = "CHARGES_EXPLOIT"
    ifrs_code: Optional[str] = None
    ifrs_label: Optional[str] = None
    co2_factor_kg_per_eur: float = 0.0
    tva_default_rate: Optional[float] = None


class JournalCreate(BaseModel):
    code: str
    label: str
    journal_type: str = "OD"


class JournalOut(BaseModel):
    id: int
    code: str
    label: str
    journal_type: str

    class Config:
        from_attributes = True


class EntryLineCreate(BaseModel):
    account_num: str
    account_label: Optional[str] = None
    comp_aux_num: str = ""
    comp_aux_lib: str = ""
    line_label: str
    debit: float = 0.0
    credit: float = 0.0
    montant_devise: Optional[float] = None
    idevise: str = ""
    tva_rate: Optional[float] = None


class JournalEntryCreate(BaseModel):
    fiscal_year_id: int
    journal_code: str
    ecriture_date: date
    piece_ref: str
    piece_date: Optional[date] = None
    label: str
    validate_immediately: bool = False
    source: str = "MANUEL"
    lines: List[EntryLineCreate]


class GuidedInvoiceCreate(BaseModel):
    fiscal_year_id: int
    operation_type: str  # ACHAT, VENTE, BANQUE
    ecriture_date: date
    piece_ref: str
    counterparty_name: str
    counterparty_aux: str = ""
    description: str
    base_account: str  # e.g. 607000 or 706000
    amount_ht: float
    tva_rate: float = 20.0
    validate_immediately: bool = False


class EntryLineOut(BaseModel):
    id: int
    account_num: str
    account_label: str
    comp_aux_num: str
    comp_aux_lib: str
    line_label: str
    debit: float
    credit: float
    ecriture_let: str
    date_let: Optional[date]
    montant_devise: Optional[float]
    idevise: str
    tva_rate: Optional[float]

    @field_validator("ecriture_let", "comp_aux_num", "comp_aux_lib", "idevise", mode="before")
    @classmethod
    def _coerce_null_str(cls, v):
        return "" if v is None else v

    class Config:
        from_attributes = True


class JournalEntryOut(BaseModel):
    id: int
    company_id: int
    fiscal_year_id: int
    journal_code: str
    journal_label: str
    ecriture_num: str
    ecriture_date: date
    piece_ref: str
    piece_date: date
    label: str
    status: str
    valid_date: Optional[date]
    source: str
    paf_hash: Optional[str]
    lines: List[EntryLineOut] = []

    class Config:
        from_attributes = True


class LettrageRequest(BaseModel):
    line_ids: List[int]
    letter_code: Optional[str] = None


class FixedAssetCreate(BaseModel):
    name: str
    serial_number: str = ""
    location: str = "Siège social"
    asset_account: str = "218300"
    depreciation_account: str = ""
    expense_account: str = "681120"
    acquisition_date: date
    acquisition_value: float
    residual_value: float = 0.0
    useful_life_years: int = 5
    method: str = "LINEAIRE"


class FixedAssetUpdate(BaseModel):
    name: Optional[str] = None
    serial_number: Optional[str] = None
    location: Optional[str] = None
    asset_account: Optional[str] = None
    depreciation_account: Optional[str] = None
    expense_account: Optional[str] = None
    acquisition_date: Optional[date] = None
    acquisition_value: Optional[float] = None
    residual_value: Optional[float] = None
    useful_life_years: Optional[int] = None
    method: Optional[str] = None


class CutoffCreateRequest(BaseModel):
    fiscal_year_id: int
    cutoff_type: str  # CCA, PCA, FNP, FAE
    cutoff_date: date
    base_account: str
    label: str
    amount_ht: float
    tva_rate: float = 20.0


class FacturXCreateRequest(BaseModel):
    fiscal_year_id: int
    direction: str = "SORTANTE"  # SORTANTE, ENTRANTE
    invoice_number: str
    issue_date: date
    due_date: date
    counterparty_name: str
    counterparty_siren: str = "552100554"
    operation_category: str = "SERVICES"
    tva_on_debits: bool = False
    amount_ht: float
    tva_rate: float = 20.0
    profile: str = "EN16931"
    e_reporting_required: bool = False
    auto_book: bool = True


class FacturXImportXMLRequest(BaseModel):
    fiscal_year_id: int
    xml_content: str
    direction: str = "ENTRANTE"
    auto_book: bool = True


class EdiGenerateRequest(BaseModel):
    fiscal_year_id: int
    procedure: str  # EDI-TDFC, EDI-TVA, EDI-PAIEMENT
    period_label: str = "Exercice complet"
    tax_type: Optional[str] = "IS"  # For EDI-PAIEMENT: IS, TVA, CVAE, TS
    amount_override: Optional[float] = None


class CareItemCreate(BaseModel):
    fiscal_year_id: int
    capital_type: str  # NATUREL, HUMAIN
    label: str
    preservation_cost: float
    actual_spent: float = 0.0
    unit_indicator: str = ""
