from datetime import date, datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ApiModel(BaseModel):
    """Base des données reçues : « NaN » et l'infini, que Python lit comme des nombres, sont refusés."""

    model_config = ConfigDict(allow_inf_nan=False)


class CompanyCreate(ApiModel):
    name: str
    siren: str = Field(..., min_length=9, max_length=9)
    siret: str = Field(default="", pattern=r"^(\d{14})?$")  # vide si inconnu, jamais reconstitué
    tva_intracom: Optional[str] = None
    ape_code: str = "6201Z"
    legal_form: str = "SAS"
    tax_regime: str = "REEL_NORMAL"
    tax_system: str = "IS"
    tva_regime: str = "CA3_MENSUEL"
    address: str = ""
    city: str = ""
    postal_code: str = ""
    capital_social: float = 0.0
    iban: str = ""
    bic: str = ""
    rof_is: str = "IS1"
    rof_tva: str = "TVA1"
    rof_cvae: str = "CVAE1"
    rcs_city: str = ""
    creation_date: Optional[date] = None
    activity_description: str = ""
    director_name: str = ""
    director_email: str = ""
    director_phone: str = ""
    sie_name: str = ""
    mission_type: str = "PRESENTATION"
    mission_fee_annual: float = 0.0
    kyc_status: str = "A_COMPLETER"
    internal_notes: str = ""
    initial_millesime: int = Field(default_factory=lambda: date.today().year)
    template_company_id: Optional[int] = None
    copy_accounts: bool = True
    copy_journals: bool = True
    copy_bank_rules: bool = True
    copy_ocr_rules: bool = True
    copy_revision_settings: bool = True
    copy_third_parties: bool = False


class CompanyUpdate(ApiModel):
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
    reduced_rate_capital: Optional[bool] = None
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
    sie_id: Optional[str] = None
    tax_file_number: Optional[str] = Field(default=None, max_length=15)
    tax_file_key: Optional[str] = Field(default=None, max_length=3)
    mission_type: Optional[str] = None
    mission_fee_annual: Optional[float] = None
    kyc_status: Optional[str] = None
    internal_notes: Optional[str] = None


class FiscalYearOut(ApiModel):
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


class CompanyOut(ApiModel):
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
    reduced_rate_capital: bool = True
    iban: str
    bic: str
    rof_is: str = "IS1"
    rof_tva: str = "TVA1"
    rof_cvae: str = "CVAE1"
    rcs_city: str = ""
    creation_date: Optional[date] = None
    activity_description: str = ""
    director_name: str = ""
    director_email: str = ""
    director_phone: str = ""
    associates_json: str = "[]"
    sie_name: str = ""
    sie_id: str = ""
    tax_file_number: str = ""
    tax_file_key: str = ""
    mission_type: str = "PRESENTATION"
    mission_fee_annual: float = 0.0
    kyc_status: str = "A_COMPLETER"
    internal_notes: str = ""
    archived_at: Optional[datetime] = None
    fiscal_years: List[FiscalYearOut] = []

    class Config:
        from_attributes = True


class FiscalYearCreate(ApiModel):
    label: str
    millesime: int
    start_date: date
    end_date: date


class AccountOut(ApiModel):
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


class AccountCreate(ApiModel):
    number: str
    label: str
    category: Optional[str] = None  # déduite du numéro si absente
    ifrs_code: Optional[str] = None
    ifrs_label: Optional[str] = None
    co2_factor_kg_per_eur: float = 0.0
    tva_default_rate: Optional[float] = None


class JournalCreate(ApiModel):
    code: str
    label: str
    journal_type: str = "OD"


class JournalOut(ApiModel):
    id: int
    code: str
    label: str
    journal_type: str

    class Config:
        from_attributes = True


class EntryLineCreate(ApiModel):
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


class JournalEntryCreate(ApiModel):
    fiscal_year_id: int
    journal_code: str
    ecriture_date: date
    piece_ref: str
    piece_date: Optional[date] = None
    label: str
    validate_immediately: bool = False
    source: str = "MANUEL"
    lines: List[EntryLineCreate]


class JournalEntryUpdate(JournalEntryCreate):
    # `version` lue à l'ouverture de l'écriture. Sans elle (script), la modification passe sans ce contrôle
    expected_version: Optional[str] = None


class GuidedInvoiceCreate(ApiModel):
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


class EntryLineOut(ApiModel):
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


class JournalEntryOut(ApiModel):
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
    origin_num: Optional[str] = ""
    origin_valid_date: Optional[date] = None
    source: str
    reversal_of_id: Optional[int] = None
    paf_hash: Optional[str]
    version: str = ""
    lines: List[EntryLineOut] = []

    class Config:
        from_attributes = True


class LettrageRequest(ApiModel):
    line_ids: List[int]
    letter_code: Optional[str] = None


class FixedAssetCreate(ApiModel):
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


class FixedAssetUpdate(ApiModel):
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


class CutoffCreateRequest(ApiModel):
    fiscal_year_id: int
    cutoff_type: str  # CCA, PCA, FNP, FAE
    cutoff_date: date
    base_account: str
    label: str
    amount_ht: float
    tva_rate: float = 20.0


class InvoiceLineIn(ApiModel):
    """Ligne d'un devis ou d'une facture. Une remise se saisit avec un prix négatif."""

    description: str = Field(max_length=500)
    quantity: float = Field(default=1.0, gt=-1e9, lt=1e9)
    unit_price: float = Field(gt=-1e9, lt=1e9)
    tva_rate: float = Field(default=20.0, ge=0, lt=100)
    # Compte de vente ; vide : 706000. Le 4191 est celui des acomptes
    account_num: str = Field(default="", pattern=r"^(70\d{1,8}|4191\d{0,6})?$")


class PreviousInvoice(ApiModel):
    number: str
    issue_date: date


class FacturXCreateRequest(ApiModel):
    fiscal_year_id: int
    direction: str = "SORTANTE"  # SORTANTE, ENTRANTE
    invoice_number: str
    issue_date: date
    due_date: date
    counterparty_name: str
    counterparty_siren: str = ""
    # Adresse du tiers : obligatoire sur une vente
    counterparty_address: str = ""
    counterparty_postal_code: str = ""
    counterparty_city: str = ""
    counterparty_country: str = Field(default="FR", pattern=r"^[A-Z]{2}$")
    operation_category: str = "SERVICES"
    description: str = ""  # nature précise du bien ou du service ; obligatoire sur une vente
    quantity: float = Field(default=1.0, gt=0)
    delivery_date: Optional[date] = None  # vente ou fin de la prestation, si différente de la date de facture
    late_payment_terms: str = ""  # vide : taux légal par défaut
    discount_terms: str = ""  # vide : pas d'escompte
    tva_on_debits: bool = False
    # Une seule prestation : montant et taux ci-dessous. Plusieurs : `lines`, qui les remplace avec la quantité
    amount_ht: float = 0.0
    tva_rate: float = 20.0
    lines: List[InvoiceLineIn] = Field(default_factory=list, max_length=500)
    kind: Literal["FACTURE", "ACOMPTE", "SOLDE", "AVOIR", "AVOIR_ACOMPTE"] = "FACTURE"
    previous_invoices: List[PreviousInvoice] = Field(default_factory=list)  # acomptes déduits d'un solde, ou facture qu'annule un avoir
    period_start: Optional[date] = None  # période couverte par une facture d'abonnement
    period_end: Optional[date] = None
    tva_exemption_reason: str = ""  # obligatoire sans TVA : article du CGI ou motif
    profile: str = "EN16931"
    e_reporting_required: bool = False
    auto_book: bool = True


class FacturXImportXMLRequest(ApiModel):
    fiscal_year_id: int
    xml_content: str
    direction: str = "ENTRANTE"
    auto_book: bool = True


class EdiGenerateRequest(ApiModel):
    fiscal_year_id: int
    procedure: str  # EDI-TDFC, EDI-TVA, EDI-PAIEMENT
    period_label: str = "Exercice complet"
    tax_type: Optional[str] = "IS"  # For EDI-PAIEMENT: IS, TVA, CVAE, TS
    amount_override: Optional[float] = None
    period_code: Optional[str] = None  # ANNUEL, M01..M12, T1..T4 ; vide : dernière période terminée
    exigibilite: str = "DEBITS"


class CareItemCreate(ApiModel):
    fiscal_year_id: int
    capital_type: str  # NATUREL, HUMAIN
    label: str
    preservation_cost: float
    actual_spent: float = 0.0
    unit_indicator: str = ""
