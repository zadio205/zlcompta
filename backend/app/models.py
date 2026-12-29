import hashlib
import json
import secrets
from datetime import datetime
from typing import Iterable, Mapping

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import relationship
from .database import Base, EncryptedText, FiniteFloat, LineAmount


class LocalUser(Base):
    __tablename__ = "local_users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(60), unique=True, nullable=False)
    full_name = Column(String(120), nullable=False)
    role = Column(String(30), nullable=False)  # EXPERT_COMPTABLE, COLLABORATEUR, DIRIGEANT
    email = Column(String(150), nullable=False)
    avatar_url = Column(Text, default="")
    is_active = Column(Boolean, default=True)


class UserCredential(Base):
    """Mot de passe d'un utilisateur, employé uniquement en mode serveur."""

    __tablename__ = "user_credentials"

    user_id = Column(Integer, ForeignKey("local_users.id"), primary_key=True)
    password_hash = Column(String(200), nullable=False)
    must_change_password = Column(Boolean, default=False, nullable=False)
    last_login_at = Column(DateTime, nullable=True)
    # Faux : le collaborateur ne voit que les dossiers de `dossier_access`. Sans effet pour un expert-comptable.
    all_dossiers = Column(Boolean, default=False, nullable=False)
    # Valider des écritures et verrouiller la TVA. Un expert-comptable en a toujours le droit
    can_validate = Column(Boolean, default=False, nullable=False, server_default="0")
    # États comptables ouverts à un client, séparés par des virgules (auth/context.py, CLIENT_VIEWS)
    shared_views = Column(String(200), default="", nullable=False, server_default="")


class DossierAccess(Base):
    """Dossier attribué à un collaborateur (mode serveur)."""

    __tablename__ = "dossier_access"

    user_id = Column(Integer, ForeignKey("local_users.id"), primary_key=True)
    company_id = Column(Integer, ForeignKey("companies.id"), primary_key=True)


class WebSession(Base):
    """Session de navigateur (mode serveur). Seule l'empreinte SHA-256 du jeton est stockée."""

    __tablename__ = "web_sessions"

    id = Column(Integer, primary_key=True)
    token_hash = Column(String(64), unique=True, nullable=False)
    user_id = Column(Integer, ForeignKey("local_users.id"), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False)
    last_seen_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    ip = Column(String(64), default="")
    user_agent = Column(String(200), default="")


class WebInvitation(Base):
    """Lien d'invitation à usage unique. Seule l'empreinte SHA-256 du lien est stockée."""

    __tablename__ = "web_invitations"

    id = Column(Integer, primary_key=True)
    token_hash = Column(String(64), unique=True, nullable=False)
    user_id = Column(Integer, ForeignKey("local_users.id"), nullable=False, index=True)
    invited_by = Column(String(120), default="", nullable=False)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    # Code d'activation : envoyé par e-mail à l'ouverture du lien, ou remis par la personne qui invite (sans échéance propre)
    code_hash = Column(String(64), default="", nullable=False)
    code_expires_at = Column(DateTime, nullable=True)
    code_tries = Column(Integer, default=0, nullable=False)
    codes_sent = Column(Integer, default=0, nullable=False)


class WebDevice(Base):
    """Navigateur reconnu, activé par un lien d'invitation. L'effacer retire l'accès."""

    __tablename__ = "web_devices"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("local_users.id"), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False)
    session_hash = Column(String(64), default="", nullable=False)  # session ouverte depuis cet appareil
    label = Column(String(80), default="", nullable=False)
    created_at = Column(DateTime, nullable=False)
    last_seen_at = Column(DateTime, nullable=False)
    pin_hash = Column(String(200), nullable=False)  # code personnel, propre à cet appareil
    pin_tries = Column(Integer, default=0, nullable=False)
    # Clé d'accès (empreinte, visage ou code de l'appareil), facultative
    credential_id = Column(String(1400), default="", nullable=False)
    public_key = Column(Text, default="", nullable=False)
    sign_count = Column(Integer, default=0, nullable=False)


class WebRecoveryCode(Base):
    """Code de secours d'un expert-comptable qui a perdu tous ses appareils."""

    __tablename__ = "web_recovery_codes"

    user_id = Column(Integer, ForeignKey("local_users.id"), primary_key=True)
    code_hash = Column(String(64), unique=True, nullable=False)
    created_at = Column(DateTime, nullable=False)


class Company(Base):
    __tablename__ = "companies"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    siren = Column(String(9), nullable=False, unique=True)
    siret = Column(String(14), nullable=False)
    tva_intracom = Column(String(20), nullable=True)
    ape_code = Column(String(10), default="6201Z")
    legal_form = Column(String(40), default="SAS")
    tax_regime = Column(String(30), default="REEL_NORMAL")  # REEL_NORMAL, REEL_SIMPLIFIE
    tax_system = Column(String(15), default="IS")  # IS, IR_BIC
    tva_regime = Column(String(20), default="CA3_MENSUEL")  # CA3_MENSUEL, CA3_TRIMESTRIEL, CA12, CA12_MENSUEL, FRANCHISE ; par exercice : services/tva.vat_regime
    address = Column(String(300), default="")
    city = Column(String(100), default="")
    postal_code = Column(String(10), default="")
    capital_social = Column(FiniteFloat, default=0.0)
    # Capital libéré et détenu à 75 % au moins par des personnes physiques : condition du taux réduit d'IS
    reduced_rate_capital = Column(Boolean, default=True, nullable=False, server_default="1")
    iban = Column(String(34), default="")
    bic = Column(String(11), default="")
    rof_is = Column(String(15), default="IS1")
    rof_tva = Column(String(15), default="TVA1")
    rof_cvae = Column(String(15), default="CVAE1")
    rcs_city = Column(String(120), default="")
    creation_date = Column(Date, nullable=True)
    activity_description = Column(String(250), default="")
    director_name = Column(String(150), default="")
    director_email = Column(String(150), default="")
    director_phone = Column(String(40), default="")
    associates_json = Column(Text, default="[]")
    sie_name = Column(String(160), default="")
    sie_id = Column(String(10), default="", nullable=False, server_default="")  # service dans `cerfa_forms/sie.json`, stable quand son code change
    tax_file_number = Column(String(15), default="", nullable=False, server_default="")  # numéro de dossier au SIE, et sa clé
    tax_file_key = Column(String(3), default="", nullable=False, server_default="")
    mission_type = Column(String(60), default="PRESENTATION")  # PRESENTATION, EXAMEN_LIMITE, AUDIT, SOCIAL_JURIDIQUE
    mission_fee_annual = Column(FiniteFloat, default=0.0)
    kyc_status = Column(String(30), default="A_COMPLETER")  # A_COMPLETER, EN_COURS, VALIDE
    internal_notes = Column(Text, default="")
    archived_at = Column(DateTime, nullable=True)  # lecture seule, masqué des listes
    created_at = Column(DateTime, default=datetime.utcnow)

    fiscal_years = relationship("FiscalYear", back_populates="company", cascade="all, delete-orphan")
    accounts = relationship("Account", back_populates="company", cascade="all, delete-orphan")
    journals = relationship("Journal", back_populates="company", cascade="all, delete-orphan")
    fixed_assets = relationship("FixedAsset", back_populates="company", cascade="all, delete-orphan")
    facturx_invoices = relationship("FacturXInvoice", back_populates="company", cascade="all, delete-orphan")
    edi_transmissions = relationship("EdiTransmission", back_populates="company", cascade="all, delete-orphan")
    audit_blocks = relationship("AuditChainBlock", back_populates="company", cascade="all, delete-orphan")
    care_items = relationship("CareCapitalItem", back_populates="company", cascade="all, delete-orphan")
    bank_connections = relationship("BankConnection", back_populates="company", cascade="all, delete-orphan")
    bank_transactions = relationship("BankTransaction", back_populates="company", cascade="all, delete-orphan")
    bank_rules = relationship("BankRule", back_populates="company", cascade="all, delete-orphan")


class DossierDeletion(Base):
    """Registre des dossiers supprimés : la preuve de la suppression, sans les données supprimées."""
    __tablename__ = "dossier_deletions"

    id = Column(Integer, primary_key=True)
    company_id = Column("former_company_id", Integer, nullable=False)
    siren = Column(String(9), nullable=False)
    deleted_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    deleted_by = Column(String(150), default="")
    last_audit_hash = Column(String(64), default="")
    archive_name = Column(String(200), default="")


class FiscalYear(Base):
    __tablename__ = "fiscal_years"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    label = Column(String(50), nullable=False)
    millesime = Column(Integer, nullable=False, default=2025)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    is_closed = Column(Boolean, default=False)
    closed_at = Column(DateTime, nullable=True)
    pcg_version = Column(String(30), default="PCG_2025_ANC_2022_06")

    company = relationship("Company", back_populates="fiscal_years")
    entries = relationship("JournalEntry", back_populates="fiscal_year", cascade="all, delete-orphan")


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (Index("uq_accounts_number", "company_id", "number", unique=True),)

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    number = Column(String(20), nullable=False, index=True)
    label = Column(String(250), nullable=False)
    account_class = Column(Integer, nullable=False)
    category = Column(String(60), nullable=False)
    is_auxiliary = Column(Boolean, default=False)
    pcg_2025_status = Column(String(30), default="ACTIVE")
    ifrs_code = Column(String(40), nullable=True)
    ifrs_label = Column(String(200), nullable=True)
    co2_factor_kg_per_eur = Column(FiniteFloat, default=0.0)
    tva_default_rate = Column(FiniteFloat, nullable=True)

    company = relationship("Company", back_populates="accounts")


class Journal(Base):
    __tablename__ = "journals"
    __table_args__ = (Index("uq_journals_code", "company_id", "code", unique=True),)

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    code = Column(String(10), nullable=False)
    label = Column(String(120), nullable=False)
    journal_type = Column(String(20), nullable=False)

    company = relationship("Company", back_populates="journals")


def _values(row) -> dict:
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


def entry_version(entry: Mapping, lines: Iterable[Mapping]) -> str:
    """
    Empreinte de ce que l'éditeur d'écriture affiche : l'écran la renvoie en enregistrant, et une autre empreinte dit qu'un
    collègue a modifié l'écriture entre-temps. Le lettrage et le pointage n'en font pas partie : une modification les garde.
    Vide pour une écriture validée, qui ne change plus.
    """
    if entry["status"] == "VALIDE":
        return ""
    content = [
        [str(entry[k] or "") for k in ("journal_code", "ecriture_date", "piece_ref", "piece_date", "label")],
        *(
            [
                *(l[k] or "" for k in ("account_num", "comp_aux_num", "comp_aux_lib", "line_label", "idevise")),
                *(f"{l[k] or 0:.2f}" for k in ("debit", "credit")),
                *(None if l[k] is None else float(l[k]) for k in ("montant_devise", "tva_rate")),
            ]
            for l in lines
        ),
    ]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()[:16]


class JournalEntry(Base):
    __tablename__ = "journal_entries"
    __table_args__ = (
        # Dernier rempart : deux écritures validées ne peuvent pas porter le même numéro
        Index(
            "uq_journal_entries_num_valide",
            "fiscal_year_id",
            "journal_code",
            "ecriture_num",
            unique=True,
            sqlite_where=text("status = 'VALIDE'"),
        ),
        Index("uq_journal_entries_reversal", "reversal_of_id", unique=True, sqlite_where=text("reversal_of_id IS NOT NULL")),
    )

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    journal_code = Column(String(10), nullable=False, index=True)
    journal_label = Column(String(120), nullable=False)
    ecriture_num = Column(String(40), nullable=False, index=True)
    ecriture_date = Column(Date, nullable=False, index=True)
    piece_ref = Column(String(80), nullable=False)
    piece_date = Column(Date, nullable=False)
    label = Column(String(250), nullable=False)
    # OUVERTE = modifiable directement sans badge brouillon ; VALIDE = figée + ValidDate + PAF SHA-256
    status = Column(String(20), default="OUVERTE")
    valid_date = Column(Date, nullable=True)
    source = Column(String(30), default="MANUEL")
    # Reprise d'un FEC : numéro et date de validation donnés par l'ancien logiciel
    origin_num = Column(String(60), default="")
    origin_valid_date = Column(Date, nullable=True)
    # Écriture que celle-ci contre-passe : une écriture ne s'extourne qu'une fois
    reversal_of_id = Column(Integer, nullable=True)
    paf_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    fiscal_year = relationship("FiscalYear", back_populates="entries")
    # "selectin" : les lignes de toutes les écritures lues arrivent par lots, au lieu d'une requête par écriture.
    lines = relationship("EntryLine", back_populates="entry", cascade="all, delete-orphan", lazy="selectin")

    @property
    def version(self) -> str:
        return entry_version(_values(self), [_values(l) for l in sorted(self.lines, key=lambda l: l.id)])


class EntryLine(Base):
    __tablename__ = "entry_lines"

    id = Column(Integer, primary_key=True, index=True)
    entry_id = Column(Integer, ForeignKey("journal_entries.id"), nullable=False, index=True)
    account_num = Column(String(20), nullable=False, index=True)
    account_label = Column(String(250), nullable=False)
    comp_aux_num = Column(String(30), default="")
    comp_aux_lib = Column(String(150), default="")
    line_label = Column(String(250), nullable=False)
    debit = Column(LineAmount, default=0.0)
    credit = Column(LineAmount, default=0.0)
    ecriture_let = Column(String(15), default="")
    date_let = Column(Date, nullable=True)
    is_pointed = Column(Boolean, default=False)
    montant_devise = Column(FiniteFloat, nullable=True)
    idevise = Column(String(5), default="")
    tva_rate = Column(FiniteFloat, nullable=True)

    entry = relationship("JournalEntry", back_populates="lines")


class FixedAsset(Base):
    __tablename__ = "fixed_assets"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    serial_number = Column(String(80), default="")
    location = Column(String(120), default="Siège social")
    asset_account = Column(String(20), nullable=False)
    depreciation_account = Column(String(20), nullable=False)
    expense_account = Column(String(20), default="681120")
    acquisition_date = Column(Date, nullable=False)
    acquisition_value = Column(FiniteFloat, nullable=False)
    residual_value = Column(FiniteFloat, default=0.0)
    useful_life_years = Column(Integer, nullable=False, default=5)
    method = Column(String(20), default="LINEAIRE")  # LINEAIRE, DEGRESSIF, DEROGATOIRE
    is_active = Column(Boolean, default=True)
    disposal_date = Column(Date, nullable=True)
    disposal_price = Column(FiniteFloat, nullable=True)
    disposal_type = Column(String(20), nullable=True)  # CESSION, REBUT

    company = relationship("Company", back_populates="fixed_assets")


class BankConnection(Base):
    __tablename__ = "bank_connections"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    provider = Column(String(30), nullable=False)  # POWENS, EBICS_JEDECLARE
    mode = Column(String(20), default="SIMULATOR")  # LIVE, SIMULATOR
    bank_name = Column(String(120), nullable=False)
    iban = Column(String(34), nullable=False)
    bic = Column(String(11), default="")
    account_num = Column(String(20), default="512000")
    config_domain = Column(String(150), default="")  # Powens domain or jedeclare login@jedeclare.com
    config_client_id = Column(String(150), default="")
    config_client_secret = Column(EncryptedText, default="")
    access_token = Column(EncryptedText, default="")
    powens_account_id = Column(String(80), default="")
    redirect_uri = Column(String(300), default="")
    webhook_secret = Column(EncryptedText, default=lambda: secrets.token_urlsafe(32))
    status = Column(String(30), default="DISCONNECTED")  # CONNECTED, SCA_REQUIRED, DISCONNECTED
    last_sync_at = Column(DateTime, nullable=True)
    bank_balance = Column(FiniteFloat, default=0.0)

    company = relationship("Company", back_populates="bank_connections")


class BankTransaction(Base):
    __tablename__ = "bank_transactions"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    connection_id = Column(Integer, ForeignKey("bank_connections.id"), nullable=True)
    source_channel = Column(String(30), nullable=False)  # POWENS, CFONB120, CAMT053, MT940, CSV, OFX
    external_id = Column(String(120), nullable=False, index=True)
    dedup_hash = Column(String(64), nullable=False, index=True)
    booking_date = Column(Date, nullable=False, index=True)
    value_date = Column(Date, nullable=True)
    label = Column(String(300), nullable=False)
    amount_cents = Column(Integer, nullable=False)  # Signed integer cents (+ credit, - debit)
    currency = Column(String(5), default="EUR")
    bank_account = Column(String(20), default="512000")  # compte 512 de la banque du relevé
    is_pending = Column(Boolean, default=False)  # Powens coming=true
    reconciled = Column(Boolean, default=False)
    suggested_account = Column(String(20), default="")
    linked_entry_id = Column(Integer, nullable=True)

    company = relationship("Company", back_populates="bank_transactions")


class BankRule(Base):
    __tablename__ = "bank_rules"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    keyword = Column(String(100), nullable=False)
    target_account = Column(String(20), nullable=False)
    tva_rate = Column(FiniteFloat, default=20.0)
    label_override = Column(String(150), default="")

    company = relationship("Company", back_populates="bank_rules")


class TaxFormAdjustment(Base):
    __tablename__ = "tax_form_adjustments"
    __table_args__ = (Index("uq_tax_form_adjustments_exercice", "company_id", "fiscal_year_id", unique=True),)

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    # 2058-A & 2572-SD & 2069 inputs
    reintegrations_fiscales = Column(FiniteFloat, default=0.0)
    deductions_fiscales = Column(FiniteFloat, default=0.0)
    deficits_anterieurs = Column(FiniteFloat, default=0.0)
    acomptes_is_verses = Column(FiniteFloat, default=0.0)
    depenses_cir_personnel = Column(FiniteFloat, default=0.0)
    depenses_cir_amort = Column(FiniteFloat, default=0.0)
    depenses_cii_pme = Column(FiniteFloat, default=0.0)
    dons_mecenat = Column(FiniteFloat, default=0.0)
    carry_back_rad = Column(FiniteFloat, default=0.0)
    effectif_moyen = Column(Integer, default=0)
    frais_reception = Column(FiniteFloat, default=0.0)
    cadeaux_clients = Column(FiniteFloat, default=0.0)


class FacturXInvoice(Base):
    __tablename__ = "facturx_invoices"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=True)
    direction = Column(String(15), nullable=False)
    invoice_number = Column(String(60), nullable=False)
    issue_date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=False)
    counterparty_name = Column(String(200), nullable=False)
    counterparty_siren = Column(String(14), default="")
    operation_category = Column(String(20), default="SERVICES")
    tva_on_debits = Column(Boolean, default=False)
    amount_ht = Column(FiniteFloat, nullable=False)
    tva_rate = Column(FiniteFloat, default=20.0)
    amount_tva = Column(FiniteFloat, nullable=False)
    amount_ttc = Column(FiniteFloat, nullable=False)
    profile = Column(String(30), default="EN16931")
    lifecycle_status = Column(String(30), default="EMISE")
    e_reporting_required = Column(Boolean, default=False)
    xml_payload = Column(Text, nullable=False)
    linked_entry_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    company = relationship("Company", back_populates="facturx_invoices")


class EdiTransmission(Base):
    __tablename__ = "edi_transmissions"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=True)
    millesime = Column(Integer, nullable=False)
    procedure = Column(String(20), nullable=False, default="EDI-TDFC")
    flow_type = Column(String(20), nullable=True, default="TDFC")  # TDFC | TVA
    partner = Column(String(30), nullable=True)  # JEDECLARE | NET_DECLARATION
    form_type = Column(String(40), nullable=True)  # ex. "2033", "2050", "2065", "2035", "2072", "3310-CA3"
    form_code = Column(String(60), nullable=False, default="")
    period_label = Column(String(60), nullable=False, default="")
    status = Column(String(30), default="BROUILLON")  # BROUILLON | ENVOYE_ADS | ACCEPTE_ACS | REJETE_ARS (ou statuts gateway)
    provider_name = Column(String(40), default="edifact_local")  # mock, partner, jedeclare, net_declaration, edifact_local
    external_tracking_id = Column(String(120), nullable=True, index=True)
    pivot_json = Column(Text, nullable=True)  # Snapshot figé du JSON EdiDeclarationPivot envoyé
    rejection_reasons = Column(Text, default="[]")  # Liste JSON des motifs de rejet DGFiP / partenaire
    interchange_ref = Column(String(60), nullable=False, default="")
    edifact_payload = Column(Text, nullable=False, default="")
    edi_filename = Column(String(180), nullable=True)
    edi_content = Column(Text, nullable=True)
    edi_sha256 = Column(String(64), nullable=True)
    dgfip_message = Column(Text, default="")
    ack_history_json = Column(Text, default="[]")  # Liste JSON horodatée des CR ADS / ACS / ARS
    validation_report_json = Column(Text, nullable=True)
    contrl_ack = Column(Text, nullable=True)
    autack_signature = Column(Text, nullable=True)
    amount_due = Column(FiniteFloat, default=0.0)
    submitted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    company = relationship("Company", back_populates="edi_transmissions")


class AuditChainBlock(Base):
    __tablename__ = "audit_chain_blocks"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    block_index = Column(Integer, nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False)
    actor_name = Column(String(120), default="Système ZLCompta")
    actor_role = Column(String(30), default="EXPERT_COMPTABLE")
    event_type = Column(String(40), nullable=False)
    reference = Column(String(100), nullable=False)
    payload_summary = Column(Text, nullable=False)
    previous_hash = Column(String(64), nullable=False)
    block_hash = Column(String(64), nullable=False)

    company = relationship("Company", back_populates="audit_blocks")


class AuditChainHead(Base):
    """Repère signé de la fin de chaque piste d'audit : retirer ou réécrire des blocs ne passe plus inaperçu."""

    __tablename__ = "audit_chain_heads"

    company_id = Column(Integer, ForeignKey("companies.id"), primary_key=True)
    blocks_count = Column(Integer, nullable=False)
    last_hash = Column(String(64), nullable=False)
    # Rupture constatée en ajoutant un bloc : elle reste signalée pour toujours
    incident = Column(Text, default="", nullable=False)
    key_id = Column(String(16), nullable=False)
    signature = Column(String(64), nullable=False)


class CareCapitalItem(Base):
    __tablename__ = "care_capital_items"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False)
    capital_type = Column(String(20), nullable=False)
    label = Column(String(200), nullable=False)
    preservation_cost = Column(FiniteFloat, nullable=False)
    actual_spent = Column(FiniteFloat, default=0.0)
    ecological_debt = Column(FiniteFloat, default=0.0)
    unit_indicator = Column(String(80), default="")

    company = relationship("Company", back_populates="care_items")


# === ZLCompta v3 Models ===

class RevisionCycle(Base):
    __tablename__ = "revision_cycles"
    __table_args__ = (Index("uq_revision_cycles_code", "company_id", "fiscal_year_id", "cycle_code", unique=True),)

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    cycle_code = Column(String(10), nullable=False)  # A..G
    label = Column(String(150), nullable=False)
    account_prefixes = Column(String(120), nullable=False)  # e.g. "51,53"
    status = Column(String(20), default="A_REVISER")  # A_REVISER, REVISE, VALIDE_EC
    reviewer_comment = Column(Text, default="")
    client_question = Column(Text, default="")
    client_answer = Column(Text, default="")
    guide_json = Column(Text, default="[]")
    updated_at = Column(DateTime, default=datetime.utcnow)


class GedDocument(Base):
    __tablename__ = "ged_documents"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=True)
    folder = Column(String(20), default="ANNUEL")  # PERMANENT, ANNUEL
    category = Column(String(40), default="FACTURE")  # FACTURE, KBIS, STATUTS, BAIL, EMPRUNT, PV_AG
    filename = Column(String(250), nullable=False)
    mime_type = Column(String(100), default="application/pdf")
    file_path = Column(String(400), nullable=False)
    ocr_summary = Column(Text, default="{}")
    linked_entry_id = Column(Integer, nullable=True)
    status = Column(String(20), default="A_TRAITER")  # A_TRAITER, COMPTABILISE
    uploaded_at = Column(DateTime, default=datetime.utcnow)


class Loan(Base):
    __tablename__ = "loans"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    lender = Column(String(150), nullable=False)
    principal = Column(FiniteFloat, nullable=False)
    annual_rate = Column(FiniteFloat, nullable=False)  # e.g. 3.8 (%)
    duration_months = Column(Integer, nullable=False, default=60)
    start_date = Column(Date, nullable=False)
    monthly_insurance = Column(FiniteFloat, default=0.0)
    account_loan = Column(String(20), default="164000")
    account_interest = Column(String(20), default="661100")
    account_insurance = Column(String(20), default="616000")
    account_bank = Column(String(20), default="512000")
    account_icne = Column(String(20), default="168840")
    journal_code = Column(String(10), default="BQ")
    icne_journal_code = Column(String(10), default="OD")
    custom_schedule_json = Column(Text, default="")


class LeasingContract(Base):
    __tablename__ = "leasing_contracts"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    lessor = Column(String(150), default="Crédit-Bailleur")
    contract_type = Column(String(20), default="MOBILIER")  # MOBILIER | IMMOBILIER
    account_num = Column(String(20), default="612200")
    account_tva = Column(String(20), default="445660")
    account_counterparty = Column(String(20), default="401000")
    account_deposit = Column(String(20), default="275000")
    account_option_asset = Column(String(20), default="218200")
    tva_rate = Column(FiniteFloat, default=20.0)
    journal_code = Column(String(10), default="AC")
    asset_original_value = Column(FiniteFloat, default=0.0)
    start_date = Column(Date, nullable=False)
    duration_months = Column(Integer, default=48)
    monthly_rent_ht = Column(FiniteFloat, default=0.0)
    residual_purchase_option = Column(FiniteFloat, default=0.0)
    deposit_amount = Column(FiniteFloat, default=0.0)
    is_active = Column(Boolean, default=True)
    custom_schedule_json = Column(Text, default="")


class AnalyticAllocation(Base):
    __tablename__ = "analytic_allocations"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    entry_line_id = Column(Integer, ForeignKey("entry_lines.id"), nullable=True)
    axis_name = Column(String(60), nullable=False)  # PROJET, DEPARTEMENT, AGENCE
    tag_code = Column(String(60), nullable=False)
    account_num = Column(String(20), nullable=False)
    amount = Column(FiniteFloat, nullable=False)  # + produit, - charge


class BudgetLine(Base):
    __tablename__ = "budget_lines"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    account_num = Column(String(20), nullable=False)
    label = Column(String(200), nullable=False)
    analytic_tag = Column(String(60), default="GLOBAL")
    annual_budget = Column(FiniteFloat, nullable=False)


class ThirdParty(Base):
    __tablename__ = "third_parties"
    __table_args__ = (Index("uq_third_parties_code", "company_id", "party_type", "code_aux", unique=True),)

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    party_type = Column(String(20), nullable=False)  # CLIENT, FOURNISSEUR
    code_aux = Column(String(30), nullable=False)
    name = Column(String(200), nullable=False)
    siren = Column(String(9), default="")
    siret = Column(String(14), default="")
    tva_intracom = Column(String(20), default="")
    address = Column(String(250), default="")
    postal_code = Column(String(15), default="")
    city = Column(String(100), default="")
    country = Column(String(60), default="France")
    contact_name = Column(String(150), default="")
    email = Column(String(150), default="")
    phone = Column(String(40), default="")
    payment_terms_days = Column(Integer, default=30)
    payment_method = Column(String(40), default="VIREMENT")  # VIREMENT, PRELEVEMENT, CB, CHEQUE, LCR
    credit_limit = Column(FiniteFloat, default=0.0)
    iban = Column(String(34), default="")
    bic = Column(String(11), default="")
    status = Column(String(20), default="ACTIF")  # ACTIF, BLOQUE, ARCHIVE
    notes = Column(Text, default="")
    kyc_risk_level = Column(String(20), default="FAIBLE")  # FAIBLE, MODERE, RENFORCE

    e_billing = relationship("ElectronicAddress", uselist=False, cascade="all, delete-orphan")

    @property
    def consumer(self) -> bool:
        """Particulier : sa facture est déclarée à l'administration, sans passer par une plateforme."""
        return bool(self.e_billing and self.e_billing.consumer)

    @consumer.setter
    def consumer(self, value: bool) -> None:
        self._e_billing(value, consumer=bool(value))

    @property
    def electronic_address(self) -> str:
        """Adresse de facturation électronique, quand elle n'est pas simplement le SIREN."""
        return self.e_billing.address if self.e_billing else ""

    @electronic_address.setter
    def electronic_address(self, value: str) -> None:
        self._e_billing(value, address=value or "")

    def _e_billing(self, needed, **values) -> None:
        if self.e_billing is None and needed:
            self.e_billing = ElectronicAddress(company_id=self.company_id, consumer=False, address="")
        for key, value in values.items() if self.e_billing else ():
            setattr(self.e_billing, key, value)


class ElectronicAddress(Base):
    """Comment facturer un client par voie électronique. Sans ligne : une entreprise, joignable à son SIREN."""

    __tablename__ = "electronic_addresses"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=False, unique=True)
    consumer = Column(Boolean, nullable=False, default=False)
    address = Column(String(120), nullable=False, default="")


class CommercialDoc(Base):
    __tablename__ = "commercial_docs"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=False)
    doc_type = Column(String(20), nullable=False)  # DEVIS, FACTURE, AVOIR
    doc_number = Column(String(50), nullable=False)
    issue_date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=False)
    status = Column(String(20), default="EMIS")  # EMIS, ACCEPTE, REFUSE, CONVERTI, PAYE, EN_RETARD
    description = Column(String(250), default="")
    amount_ht = Column(FiniteFloat, nullable=False)
    tva_rate = Column(FiniteFloat, default=20.0)
    amount_tva = Column(FiniteFloat, nullable=False)
    amount_ttc = Column(FiniteFloat, nullable=False)
    reminder_count = Column(Integer, default=0)
    linked_entry_id = Column(Integer, nullable=True)


class CommercialDocLine(Base):
    """Ligne d'un devis, d'une facture ou d'un avoir. Les documents d'avant n'en ont pas : leur montant vaut une ligne."""

    __tablename__ = "commercial_doc_lines"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    doc_id = Column(Integer, ForeignKey("commercial_docs.id"), nullable=False, index=True)
    position = Column(Integer, nullable=False)
    description = Column(String(500), nullable=False)
    quantity = Column(FiniteFloat, nullable=False)
    unit_price = Column(FiniteFloat, nullable=False)
    tva_rate = Column(FiniteFloat, nullable=False)
    amount_ht = Column(FiniteFloat, nullable=False)
    account_num = Column(String(20), nullable=False, default="")


class CommercialDocLink(Base):
    """Facture tirée d'un devis : facture entière, acompte, ou solde après acomptes."""

    __tablename__ = "commercial_doc_links"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    doc_id = Column(Integer, ForeignKey("commercial_docs.id"), nullable=False, unique=True)
    quote_id = Column(Integer, ForeignKey("commercial_docs.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)  # FACTURE, ACOMPTE, SOLDE


class BillingSubscription(Base):
    """Abonnement : le modèle d'une facture émise à chaque période."""

    __tablename__ = "billing_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=False)
    label = Column(String(200), nullable=False)
    months = Column(Integer, nullable=False, default=1)  # durée d'une période : 1, 3, 6 ou 12 mois
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=True)  # aucune période ne commence après cette date
    status = Column(String(20), nullable=False, default="ACTIF")  # ACTIF, SUSPENDU
    suspended_on = Column(Date, nullable=True)
    lines_json = Column(Text, nullable=False)
    tva_exemption_reason = Column(String(250), nullable=False, default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class BillingSubscriptionPeriod(Base):
    """Période déjà facturée, ou passée sans facture pendant une suspension. L'unicité interdit de facturer deux fois."""

    __tablename__ = "billing_subscription_periods"
    __table_args__ = (Index("uq_subscription_period", "subscription_id", "position", unique=True),)

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    subscription_id = Column(Integer, ForeignKey("billing_subscriptions.id"), nullable=False)
    position = Column(Integer, nullable=False)  # 0 pour la première période
    doc_id = Column(Integer, ForeignKey("commercial_docs.id"), nullable=True)


class PaymentBatch(Base):
    """Fichier de virements SEPA remis à la banque. Le fichier est gardé tel quel : on retélécharge exactement le même."""

    __tablename__ = "payment_batches"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    message_id = Column(String(35), nullable=False)
    file_format = Column(String(20), nullable=False)  # pain.001.001.09 ou pain.001.001.03
    execution_date = Column(Date, nullable=False)
    debtor_name = Column(String(70), nullable=False)
    debtor_iban = Column(String(34), nullable=False)
    debtor_bic = Column(String(11), nullable=False, default="")
    xml_payload = Column(Text, nullable=False)
    created_by = Column(String(120), nullable=False, default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class PaymentOrder(Base):
    """Un virement d'un fichier. Tant qu'il n'est pas annulé, son montant n'est plus proposé au paiement."""

    __tablename__ = "payment_orders"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("payment_batches.id"), nullable=False, index=True)
    # La facture est désignée par écriture, compte et tiers : modifier une écriture recrée ses lignes. Vide : écriture supprimée
    linked_entry_id = Column(Integer, nullable=True, index=True)
    account_num = Column(String(20), nullable=False)
    supplier_code = Column(String(30), nullable=False)
    supplier_name = Column(String(200), nullable=False)
    piece_ref = Column(String(80), nullable=False, default="")
    iban = Column(String(34), nullable=False)
    bic = Column(String(11), nullable=False, default="")
    amount_cents = Column(Integer, nullable=False)
    end_to_end_id = Column(String(35), nullable=False)
    remittance = Column(String(140), nullable=False)
    cancelled_at = Column(DateTime, nullable=True)


class ExpenseReport(Base):
    __tablename__ = "expense_reports"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    employee_name = Column(String(120), nullable=False)
    report_date = Column(Date, nullable=False)
    expense_type = Column(String(20), nullable=False)  # IK, REPAS, HOTEL, PEAGE, TRANSPORT
    description = Column(String(250), nullable=False)
    km_distance = Column(FiniteFloat, default=0.0)
    vehicle_cv = Column(Integer, default=5)
    amount_ttc = Column(FiniteFloat, nullable=False)
    tva_recoverable = Column(FiniteFloat, default=0.0)
    status = Column(String(20), default="SOUMIS")  # SOUMIS, COMPTABILISE
    linked_entry_id = Column(Integer, nullable=True)


class FxOperation(Base):
    __tablename__ = "fx_operations"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    op_type = Column(String(20), nullable=False)  # CREANCE_CLIENT, DETTE_FOURNISSEUR
    reference = Column(String(80), nullable=False)
    counterparty = Column(String(150), nullable=False)
    currency = Column(String(5), nullable=False)  # USD, GBP, CHF
    amount_fx = Column(FiniteFloat, nullable=False)
    booking_rate = Column(FiniteFloat, nullable=False)  # 1 EUR = X currency
    closing_rate = Column(FiniteFloat, nullable=False)
    is_settled = Column(Boolean, default=False)
    settlement_rate = Column(FiniteFloat, nullable=True)


class LabAssessment(Base):
    __tablename__ = "lab_assessments"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, unique=True)
    beneficial_owner = Column(String(200), default="")
    rbe_verified = Column(Boolean, default=False)
    pep_exposed = Column(Boolean, default=False)
    high_risk_country = Column(Boolean, default=False)
    cash_intensive = Column(Boolean, default=False)
    vigilance_level = Column(String(20), default="A_EVALUER")  # A_EVALUER, SIMPLIFIEE, NORMALE, RENFORCEE
    risk_score = Column(Integer, default=0)
    notes = Column(Text, default="")
    updated_at = Column(DateTime, default=datetime.utcnow)


class AccountRevisionState(Base):
    """État de révision compte par compte (Dossier de Travail / Console de Révision)."""
    __tablename__ = "account_revision_states"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    account_num = Column(String(60), nullable=False, index=True)
    status = Column(String(20), default="A_REVISER")  # A_REVISER, EN_COURS, REVISE, VALIDE_EC, A_JUSTIFIER
    note = Column(Text, default="")
    client_question = Column(Text, default="")
    client_answer = Column(Text, default="")
    reviewed_by = Column(String(120), default="")
    updated_at = Column(DateTime, default=datetime.utcnow)


# Devant le code d'une case corrigée à la main avant les formulaires officiels, et qui désigne maintenant autre chose
OLD_ZONE_PREFIX = "ANCIEN:"


class LiasseZoneOverride(Base):
    """Surcharge manuelle auditée d'une case de Liasse Fiscale (avec motif obligatoire & piste PAF)."""
    __tablename__ = "liasse_zone_overrides"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    millesime = Column(Integer, nullable=False, index=True)
    form_code = Column(String(40), nullable=False, index=True)
    zone_code = Column(String(30), nullable=False, index=True)
    override_value = Column(String(250), nullable=False)
    reason = Column(Text, default="")
    updated_by = Column(String(120), default="Expert-Comptable")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SupplierOcrRule(Base):
    """Mémoire fournisseur OCR par SIREN : compte PCG, journal et taux de TVA par défaut."""
    __tablename__ = "supplier_ocr_rules"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    siren = Column(String(14), nullable=False, index=True)
    supplier_name = Column(String(200), default="")
    default_account_num = Column(String(20), nullable=False, default="607000")
    default_journal_code = Column(String(10), nullable=False, default="AC")
    default_tva_rate = Column(FiniteFloat, default=20.0)
    usage_count = Column(Integer, default=1)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class EdiConfiguration(Base):
    """Configuration EDI Cabinet (company_id=None) ou spécifique à un dossier pour jedeclare.com / Net-Déclaration."""
    __tablename__ = "edi_configurations"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=True, index=True)
    partner = Column(String(30), nullable=False, default="JEDECLARE")  # JEDECLARE | NET_DECLARATION
    environment = Column(String(20), nullable=False, default="SANDBOX")  # SANDBOX | PRODUCTION
    endpoint_url = Column(String(300), default="")
    login = Column(String(150), default="")
    encrypted_password = Column(Text, default="")
    sender_siret = Column(String(14), default="")
    partner_number = Column(String(60), default="")
    default_rof_tdfc = Column(String(20), default="IS1")
    default_rof_tva = Column(String(20), default="TVA1")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class EdiSoftwareProfile(Base):
    """Identification éditeur/logiciel & numéros d'attestation EDIFICAS (segments RFF+AUM / RFF+AUN / RFF+AUO)."""
    __tablename__ = "edi_software_profiles"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=True, index=True)
    editor_name = Column(String(100), nullable=False, default="ZLCOMPTA SAS")
    software_name = Column(String(100), nullable=False, default="ZLCompta")
    software_version = Column(String(20), nullable=False, default="300")
    software_revision = Column(String(20), nullable=False, default="01")
    attestation_tdfc = Column(String(60), nullable=False, default="EN-COURS-TDFC-2027")
    attestation_tva = Column(String(60), nullable=False, default="EN-COURS-TVA-2027")
    test_indicator = Column(Boolean, default=True)  # UNB 0035 = 1 (campagne de tests EDIFICAS)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# === MODULE CRM CABINET (PORTAGE MZC-EXPERT) ===

class CrmPipelineStage(Base):
    __tablename__ = "crm_pipeline_stages"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    nom = Column(String(100), nullable=False)
    ordre = Column(Integer, nullable=False, default=10)
    probabilite = Column(Integer, nullable=False, default=25)  # 0..100
    nature = Column(String(20), nullable=False, default="en_cours")  # en_cours | gagnee | perdue
    active = Column(Boolean, default=True)


class CrmProspect(Base):
    __tablename__ = "crm_prospects"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    raison_sociale = Column(String(200), nullable=False)
    siren = Column(String(9), default="")
    siret = Column(String(14), default="")
    forme_juridique = Column(String(40), default="")
    naf = Column(String(15), default="")
    adresse = Column(String(250), default="")
    code_postal = Column(String(15), default="")
    ville = Column(String(100), default="")
    territoire = Column(String(10), default="FRM")  # FRM, REU, GLP, MTQ, GUF, MYT
    email = Column(String(150), default="")
    telephone = Column(String(40), default="")
    contact_nom = Column(String(150), default="")
    contact_fonction = Column(String(100), default="")
    contact_email = Column(String(150), default="")
    origine = Column(String(40), default="autre")  # recommandation | site_web | reseau | salon | prospection | partenaire | autre
    qualification = Column(String(20), default="froid")  # froid | tiede | chaud
    statut = Column(String(20), default="actif")  # actif | converti | abandonne
    responsable_id = Column(Integer, ForeignKey("local_users.id"), nullable=True)
    converted_third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=True)
    notes = Column(Text, default="")
    anonymise_le = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class CrmOpportunity(Base):
    __tablename__ = "crm_opportunities"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    prospect_id = Column(Integer, ForeignKey("crm_prospects.id"), nullable=False, index=True)
    stage_id = Column(Integer, ForeignKey("crm_pipeline_stages.id"), nullable=False, index=True)
    titre = Column(String(200), nullable=False)
    montant_ht = Column(FiniteFloat, nullable=False, default=0.0)
    probabilite = Column(Integer, nullable=False, default=25)
    date_prevue = Column(Date, nullable=True)
    responsable_id = Column(Integer, ForeignKey("local_users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class CrmOpportunityHistory(Base):
    __tablename__ = "crm_opportunity_history"

    id = Column(Integer, primary_key=True, index=True)
    opportunity_id = Column(Integer, ForeignKey("crm_opportunities.id"), nullable=False, index=True)
    stage_before_id = Column(Integer, nullable=True)
    stage_after_id = Column(Integer, nullable=False)
    actor_name = Column(String(150), default="Cabinet")
    changed_at = Column(DateTime, default=datetime.utcnow)


class CrmProposition(Base):
    __tablename__ = "crm_propositions"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    prospect_id = Column(Integer, ForeignKey("crm_prospects.id"), nullable=True, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=True, index=True)
    opportunity_id = Column(Integer, ForeignKey("crm_opportunities.id"), nullable=True)
    titre = Column(String(200), nullable=False)
    date_proposition = Column(Date, nullable=False)
    validite = Column(Date, nullable=True)
    lignes_json = Column(Text, default="[]")  # [{type, libelle, honoraires}]
    total_ht = Column(FiniteFloat, nullable=False, default=0.0)
    periodicite = Column(String(20), default="mensuelle")  # mensuelle | trimestrielle | annuelle | ponctuelle
    taux_horaire = Column(FiniteFloat, nullable=True)
    statut = Column(String(20), default="brouillon")  # brouillon | envoyee | acceptee | refusee
    motif_refus = Column(Text, default="")
    responsable_id = Column(Integer, ForeignKey("local_users.id"), nullable=True)
    notes = Column(Text, default="")
    envoyee_le = Column(DateTime, nullable=True)
    decidee_le = Column(DateTime, nullable=True)
    linked_doc_id = Column(Integer, ForeignKey("commercial_docs.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class CrmActivity(Base):
    __tablename__ = "crm_activities"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    prospect_id = Column(Integer, ForeignKey("crm_prospects.id"), nullable=True, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=True, index=True)
    type_activite = Column(String(30), nullable=False, default="appel")  # appel | email | rendez_vous | compte_rendu | note
    sens = Column(String(20), default="sortant")  # sortant | entrant | ""
    objet = Column(String(200), nullable=False)
    contenu = Column(Text, default="")
    debut = Column(DateTime, nullable=False, default=datetime.utcnow)
    fin = Column(DateTime, nullable=True)
    lieu = Column(String(200), default="")
    participants_json = Column(Text, default="[]")
    visibilite = Column(String(20), default="interne")  # interne | partagee
    created_by_id = Column(Integer, ForeignKey("local_users.id"), nullable=True)
    created_by_name = Column(String(150), default="Cabinet")
    created_at = Column(DateTime, default=datetime.utcnow)


class CrmTask(Base):
    __tablename__ = "crm_tasks"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    prospect_id = Column(Integer, ForeignKey("crm_prospects.id"), nullable=True, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=True, index=True)
    titre = Column(String(200), nullable=False)
    description = Column(Text, default="")
    echeance = Column(Date, nullable=True)
    rappel_le = Column(Date, nullable=True)
    priorite = Column(String(20), default="normale")  # basse | normale | haute
    statut = Column(String(20), default="a_faire")  # a_faire | en_cours | terminee
    fait = Column(Boolean, default=False)
    assigne_id = Column(Integer, ForeignKey("local_users.id"), nullable=True)
    termine_le = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class TimeEntry(Base):
    """Temps passé, saisi par un membre du cabinet. Sans dossier : temps interne (formation, administratif…)."""

    __tablename__ = "time_entries"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("local_users.id"), nullable=True, index=True)
    user_name = Column(String(120), nullable=False, default="")  # reste lisible après restauration sur un autre poste
    work_date = Column(Date, nullable=False, index=True)
    minutes = Column(Integer, nullable=False)
    mission = Column(String(30), nullable=False)
    comment = Column(String(500), nullable=False, default="")
    billable = Column(Boolean, nullable=False, default=True)
    hourly_rate = Column(FiniteFloat, nullable=False)  # taux du jour de la saisie : un nouveau taux ne réécrit pas le passé
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class TimeSettings(Base):
    """Réglages des temps, communs au cabinet (une seule ligne)."""

    __tablename__ = "time_settings"

    id = Column(Integer, primary_key=True)
    default_rate = Column(FiniteFloat, nullable=False)
    # Dossier où le cabinet facture ses clients. Pas de clé étrangère : ce dossier peut être supprimé
    cabinet_dossier_id = Column(Integer, nullable=True)


class InstallationSettings(Base):
    """À qui sert cette installation (une seule ligne) : CABINET, ou ENTREPRISE pour une TPE ou PME sans cabinet."""

    __tablename__ = "installation_settings"

    id = Column(Integer, primary_key=True)
    usage = Column(String(20), nullable=False, default="CABINET")


class TimeUserRate(Base):
    """Taux horaire d'un membre du cabinet, à la place du taux par défaut."""

    __tablename__ = "time_user_rates"

    user_id = Column(Integer, ForeignKey("local_users.id"), primary_key=True)
    hourly_rate = Column(FiniteFloat, nullable=False)


class CrmContact(Base):
    """Interlocuteur chez un client. Un seul est le contact principal."""

    __tablename__ = "crm_contacts"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=False, index=True)
    name = Column(String(150), nullable=False)
    role = Column(String(100), nullable=False, default="")
    email = Column(String(150), nullable=False, default="")
    phone = Column(String(40), nullable=False, default="")
    main = Column(Boolean, nullable=False, default=False)


class CrmCatalogItem(Base):
    """Produit ou prestation vendu, repris dans les lignes d'un devis ou d'une facture. La ligne garde sa propre copie."""

    __tablename__ = "crm_catalog_items"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    reference = Column(String(40), nullable=False, default="")
    designation = Column(String(200), nullable=False)
    unit = Column(String(30), nullable=False, default="")
    price_ht = Column(FiniteFloat, nullable=False)
    tva_rate = Column(FiniteFloat, nullable=False, default=20.0)
    account_num = Column(String(20), nullable=False, default="")  # vide : 706000
    active = Column(Boolean, nullable=False, default=True)


class CrmOpportunityQuote(Base):
    """Devis remis pour une opportunité. Il peut y en avoir plusieurs : variantes, ou nouvelle offre après un refus."""

    __tablename__ = "crm_opportunity_quotes"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    opportunity_id = Column(Integer, ForeignKey("crm_opportunities.id"), nullable=False, index=True)
    doc_id = Column(Integer, ForeignKey("commercial_docs.id"), nullable=False, unique=True)
    refusal_reason = Column(String(250), nullable=False, default="")


class PurchaseInvoice(Base):
    """Facture reçue d'un fournisseur et suivie jusqu'à son paiement. `paid_on` vide : elle reste à payer."""

    __tablename__ = "purchase_invoices"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=False, index=True)
    number = Column(String(60), nullable=False)
    issue_date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=False)
    amount_ht = Column(FiniteFloat, nullable=False)
    tva_rate = Column(FiniteFloat, nullable=False, default=20.0)
    amount_tva = Column(FiniteFloat, nullable=False)
    amount_ttc = Column(FiniteFloat, nullable=False)
    nature = Column(String(30), nullable=False)  # voir `services/achats.NATURES`
    description = Column(String(250), nullable=False, default="")
    paid_on = Column(Date, nullable=True)
    payment_method = Column(String(20), nullable=False, default="")
    linked_entry_id = Column(Integer, nullable=True, index=True)  # vide : écriture supprimée en comptabilité
    ged_document_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class CabinetSending(Base):
    """Facture envoyée au cabinet par la version entreprise. Pièce supprimée ou remplacée : le lien se vide, la trace reste."""

    __tablename__ = "cabinet_sendings"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    destination = Column(String(300), nullable=False)  # cabinet et dossier : un autre cabinet reçoit tout de nouveau
    kind = Column(String(10), nullable=False)  # ACHAT, VENTE
    ged_document_id = Column(Integer, nullable=True, index=True)  # facture d'achat
    facturx_invoice_id = Column(Integer, nullable=True, index=True)  # facture de vente
    label = Column(String(300), nullable=False)
    issue_date = Column(Date, nullable=False)
    amount_ttc = Column(FiniteFloat, nullable=False)
    status = Column(String(20), nullable=False)  # RECUE, ACCEPTEE, REFUSEE : réponse du cabinet ; ERREUR : pas partie
    reason = Column(Text, default="", nullable=False)
    remote_id = Column(Integer, nullable=True)  # numéro de l'envoi chez le cabinet
    sent_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ElectronicInvoice(Base):
    """
    Facture passée par la plateforme agréée, envoyée ou reçue. Ce qui la désigne est recopié : la trace reste si la facture disparaît.

    Une facture renvoyée après un rejet a une nouvelle ligne ; l'ancienne porte `replaced`.
    """

    __tablename__ = "electronic_invoices"
    __table_args__ = (Index("uq_electronic_invoices_remote", "company_id", "account", "remote_id", unique=True),)

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    account = Column(String(40), nullable=False)  # environnement et compte : un essai au bac à sable ne vaut pas un envoi
    direction = Column(String(10), nullable=False)  # VENTE, ACHAT
    remote_id = Column(Integer, nullable=True)  # vide tant que la plateforme n'a pas répondu
    external_id = Column(String(64), nullable=False, default="")  # repère que nous lui donnons
    listed = Column(Boolean, nullable=False, default=False)  # vue dans la liste de la plateforme : la lecture reprend après elle
    facturx_invoice_id = Column(Integer, nullable=True, index=True)  # vente
    purchase_invoice_id = Column(Integer, nullable=True, index=True)  # achat enregistré
    ged_document_id = Column(Integer, nullable=True, index=True)  # fichier reçu
    number = Column(String(60), nullable=False, default="")
    party = Column(String(200), nullable=False, default="")
    issue_date = Column(Date, nullable=True)
    amount_ttc = Column(FiniteFloat, nullable=True)  # négatif pour un avoir
    status = Column(String(20), nullable=False)  # voir `services/e_invoicing.py`
    reason = Column(Text, nullable=False, default="")
    declared = Column(String(20), nullable=False, default="")  # dernier statut que ZLCompta a déclaré de lui-même
    handled = Column(Boolean, nullable=False, default=False)  # plus rien à faire dessus
    replaced = Column(Boolean, nullable=False, default=False)
    sent_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ElectronicInvoiceEvent(Base):
    """Statut du cycle de vie, tel que la plateforme l'a donné."""

    __tablename__ = "electronic_invoice_events"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    electronic_invoice_id = Column(Integer, ForeignKey("electronic_invoices.id"), nullable=False, index=True)
    remote_id = Column(Integer, nullable=False)
    code = Column(String(40), nullable=False)
    reason = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False)


class CompanyLogo(Base):
    """Logo imprimé sur les devis et les factures de vente. Gardé dans la base : il suit la sauvegarde du dossier."""

    __tablename__ = "company_logos"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, unique=True)
    png_base64 = Column(Text, nullable=False)


class CrmReclamation(Base):
    __tablename__ = "crm_reclamations"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    third_party_id = Column(Integer, ForeignKey("third_parties.id"), nullable=False, index=True)
    objet = Column(String(200), nullable=False)
    description = Column(Text, default="")
    gravite = Column(String(20), default="moyenne")  # faible | moyenne | haute
    statut = Column(String(20), default="ouverte")  # ouverte | en_cours | resolue | close
    responsable_id = Column(Integer, ForeignKey("local_users.id"), nullable=True)
    resolution = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    resolue_le = Column(DateTime, nullable=True)


class CrmAutomationRule(Base):
    __tablename__ = "crm_automation_rules"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    nom = Column(String(150), nullable=False)
    declencheur = Column(String(60), nullable=False)  # prospect_cree | opportunite_gagnee | proposition_envoyee | proposition_acceptee | facture_en_retard | reclamation_ouverte
    conditions_json = Column(Text, default="[]")  # [{champ, op, valeur}]
    action = Column(String(30), nullable=False, default="notifier")  # notifier | tache | email | relance
    destinataire = Column(String(30), default="responsable")  # responsable | auteur | membre | client
    membre_id = Column(Integer, ForeignKey("local_users.id"), nullable=True)
    parametres_json = Column(Text, default="{}")  # {titre, objet, texte, echeance_jours}
    delai_minutes = Column(Integer, default=0)
    actif = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class CrmAutomationExecution(Base):
    __tablename__ = "crm_automation_executions"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    rule_id = Column(Integer, ForeignKey("crm_automation_rules.id"), nullable=True, index=True)
    rule_name = Column(String(150), default="")
    event_type = Column(String(60), default="")
    statut = Column(String(20), default="executee")  # a_valider | executee | refusee | erreur
    resultat_json = Column(Text, default="{}")  # {objet, texte, destinataire, numero, client_id}
    erreur = Column(Text, default="")
    prevue_le = Column(DateTime, default=datetime.utcnow)
    executee_le = Column(DateTime, nullable=True)


# === CONFORMITÉ PENNYLANE / MYUNISOFT : VERROUILLAGE TVA & SEUILS DE RÉVISION ===

class TvaPeriodLock(Base):
    """Verrouillage d'une période de TVA déclarée (CA3 mensuelle/trimestrielle ou CA12) empêchant toute modification rétroactive."""
    __tablename__ = "tva_period_locks"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    period_code = Column(String(20), nullable=False)  # M01..M12, T1..T4, AAAA-T1, ANNUEL
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    exigibilite = Column(String(20), default="DEBITS")  # DEBITS | ENCAISSEMENTS
    tva_collectee = Column(FiniteFloat, default=0.0)
    tva_deductible = Column(FiniteFloat, default=0.0)
    tva_nette = Column(FiniteFloat, default=0.0)
    locked_by = Column(String(150), default="Cabinet")
    locked_at = Column(DateTime, default=datetime.utcnow)


class CompanyRevisionSetting(Base):
    """Paramètres de révision par dossier : seuil de signification (€ / % CA) pour filtrer les cycles."""
    __tablename__ = "company_revision_settings"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, unique=True, index=True)
    materiality_amount = Column(FiniteFloat, default=500.0)
    materiality_pct_ca = Column(FiniteFloat, default=1.0)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AiProviderConfig(Base):
    """Configuration chiffrée du fournisseur IA (Cloud ou Local) pour l'Agent IA multi-modules & OCR."""
    __tablename__ = "ai_provider_configs"

    id = Column(Integer, primary_key=True, index=True)
    provider_type = Column(String(40), nullable=False, default="ollama")
    base_url = Column(String(300), default="http://127.0.0.1:11434")
    api_key_encrypted = Column(Text, default="")
    model_name = Column(String(150), default="llama3.2")
    temperature = Column(FiniteFloat, default=0.2)
    use_ai_for_ocr = Column(Boolean, default=False)
    # Service en ligne auquel l'utilisateur a accepté d'envoyer des données ; en changer redemande l'accord
    consent_host = Column(String(200), default="")
    consent_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


# === Serveur MCP (connexion des assistants IA : Claude, ChatGPT, Mistral, Gemini, GLM…) ===

class McpAccessToken(Base):
    """Jeton d'accès MCP.

    - kind=PAT : clé personnelle créée par le cabinet (Bearer direct ou validation OAuth).
    - kind=OAUTH_ACCESS / OAUTH_REFRESH : jetons émis par le serveur OAuth intégré ; ils
      héritent des dossiers autorisés et de l'auteur de la clé PAT utilisée au consentement
      (parent_id) et sont révoqués avec elle.
    Seule l'empreinte SHA-256 du secret est stockée.
    """
    __tablename__ = "mcp_access_tokens"

    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String(20), nullable=False, default="PAT")
    name = Column(String(120), nullable=False)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    token_prefix = Column(String(20), default="")
    scopes = Column(String(200), nullable=False, default="zlcompta:lecture")
    company_ids = Column(String(400), default="")  # "" = tous les dossiers, sinon "1,2,3"
    actor_name = Column(String(120), default="Assistant IA (MCP)")
    client_id = Column(String(120), default="")
    parent_id = Column(Integer, ForeignKey("mcp_access_tokens.id"), nullable=True)
    resource = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)


class McpOAuthClient(Base):
    """Client OAuth enregistré dynamiquement (RFC 7591) par un assistant IA."""
    __tablename__ = "mcp_oauth_clients"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(String(120), nullable=False, unique=True, index=True)
    client_name = Column(String(200), default="")
    client_info_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class McpOAuthCode(Base):
    """Code d'autorisation OAuth (usage unique, 5 minutes)."""
    __tablename__ = "mcp_oauth_codes"

    id = Column(Integer, primary_key=True, index=True)
    code_hash = Column(String(64), nullable=False, unique=True, index=True)
    client_id = Column(String(120), nullable=False)
    pat_id = Column(Integer, ForeignKey("mcp_access_tokens.id"), nullable=False)
    data_json = Column(Text, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used = Column(Boolean, default=False)


class McpCallLog(Base):
    """Journal de toutes les invocations d'outils MCP (lecture comme écriture)."""
    __tablename__ = "mcp_call_logs"

    id = Column(Integer, primary_key=True, index=True)
    token_id = Column(Integer, nullable=True, index=True)
    actor_name = Column(String(160), default="")
    client_id = Column(String(120), default="")
    tool_name = Column(String(80), nullable=False, index=True)
    company_id = Column(Integer, nullable=True, index=True)
    arguments_json = Column(Text, default="{}")
    status = Column(String(10), default="OK")  # OK, ERREUR, REFUSE
    error_message = Column(Text, default="")
    duration_ms = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class AiWorkflowProposal(Base):
    """Proposition persistée de workflow autonome Palier 2 (simulation → validation 1 clic)."""
    __tablename__ = "ai_workflow_proposals"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False, index=True)
    workflow_type = Column(String(40), nullable=False, index=True)  # GED_BATCH | REVISION_PREP | MISSION_… (services/missions)
    status = Column(String(20), default="PENDING", index=True)  # PENDING | APPLIED | REJECTED
    title = Column(String(250), nullable=False, default="")
    summary_json = Column(Text, default="{}")
    items_json = Column(Text, default="[]")
    result_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    decided_at = Column(DateTime, nullable=True)


class DocumentRequest(Base):
    """Pièce demandée au client. Son état affiché se déduit des dépôts (services/client_space.py)."""
    __tablename__ = "document_requests"

    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=True)
    title = Column(String(200), nullable=False)
    detail = Column(Text, default="", nullable=False)
    category = Column(String(40), default="ACHATS", nullable=False)  # catégorie de la GED
    linked_entry_id = Column(Integer, nullable=True, index=True)  # écriture passée sans facture
    available_on = Column(Date, nullable=True)  # le client ne la voit pas avant (demandes mensuelles)
    due_on = Column(Date, nullable=True)
    closed_as = Column(String(20), default="", nullable=False)  # vide, ACCEPTEE, ANNULEE
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    created_by = Column(String(150), default="", nullable=False)


class ClientDeposit(Base):
    """Envoi du client : une pièce rangée dans la GED, ou une réponse écrite sans pièce."""
    __tablename__ = "client_deposits"

    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    request_id = Column(Integer, ForeignKey("document_requests.id"), nullable=True, index=True)
    ged_document_id = Column(Integer, nullable=True, index=True)
    filename = Column(String(250), default="", nullable=False)
    comment = Column(Text, default="", nullable=False)
    status = Column(String(20), default="RECUE", nullable=False)  # RECUE, ACCEPTEE, REFUSEE
    refusal_reason = Column(Text, default="", nullable=False)
    deposited_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    deposited_by = Column(String(150), default="", nullable=False)


class SharedDocument(Base):
    """Pièce de la GED que le cabinet met à la disposition du client."""
    __tablename__ = "shared_documents"
    __table_args__ = (Index("uq_shared_documents", "company_id", "ged_document_id", unique=True),)

    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    ged_document_id = Column(Integer, nullable=False)
    label = Column(String(200), default="", nullable=False)
    shared_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    shared_by = Column(String(150), default="", nullable=False)


class ReturnBeneficiary(Base):
    """Identité d'un bénéficiaire de la DAS2 ou de l'IFU, gardée d'une année sur l'autre."""
    __tablename__ = "return_beneficiaries"
    __table_args__ = (Index("uq_return_beneficiaries", "company_id", "kind", "source_key", unique=True),)

    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)  # DAS2, IFU
    source_key = Column(String(160), nullable=False)  # repère en comptabilité : compte auxiliaire, compte ou libellé
    merged_keys_json = Column(Text, default="[]", nullable=False)  # autres repères du même bénéficiaire
    identity_json = Column(Text, default="{}", nullable=False)  # champs de services/third_party_returns/identity.py
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ReturnLine(Base):
    """Ce que le cabinet a décidé pour un bénéficiaire et une année ; les montants calculés ne sont pas stockés."""
    __tablename__ = "return_lines"
    __table_args__ = (Index("uq_return_lines", "beneficiary_id", "year", unique=True),)

    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    beneficiary_id = Column(Integer, ForeignKey("return_beneficiaries.id"), nullable=False)
    year = Column(Integer, nullable=False)
    excluded = Column(Boolean, default=False, nullable=False)
    options_json = Column(Text, default="{}", nullable=False)
    amounts_json = Column(Text, default="{}", nullable=False)  # montants saisis à la place du calcul
    note = Column(Text, default="", nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AnnualLegalFile(Base):
    """Approbation annuelle des comptes d'un exercice : décision, vote et dépôt au greffe (services/annual_legal.py)."""
    __tablename__ = "annual_legal_files"
    __table_args__ = (Index("uq_annual_legal_files", "company_id", "fiscal_year_id", unique=True),)

    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    fiscal_year_id = Column(Integer, ForeignKey("fiscal_years.id"), nullable=False)
    convocation_date = Column(Date, nullable=True)
    meeting_date = Column(Date, nullable=True)
    meeting_time = Column(String(10), default="", nullable=False)
    meeting_place = Column(String(300), default="", nullable=False)  # vide : siège social
    chair_name = Column(String(150), default="", nullable=False)  # vide : le dirigeant de la fiche client
    second_consultation = Column(Boolean, default=False, nullable=False)
    dividends = Column(FiniteFloat, default=0.0, nullable=False)
    other_reserves = Column(FiniteFloat, default=0.0, nullable=False)
    # Trois réponses à donner, jamais supposées : vides tant que personne n'a répondu
    agreements_status = Column(String(10), default="", nullable=False)  # NEANT, EXISTE
    non_deductible_expenses = Column(FiniteFloat, nullable=True)  # art. 39-4 du CGI
    prior_dividends_json = Column(Text, default="{}", nullable=False)  # {"2024": 1000.0}
    non_deductible_tax = Column(FiniteFloat, nullable=True)
    agreements_text = Column(Text, default="", nullable=False)
    headcount = Column(Integer, nullable=True)
    relief_excluded = Column(Boolean, default=False, nullable=False)  # holding, société cotée, banque, assurance
    in_group = Column(Boolean, default=False, nullable=False)
    auditor_name = Column(String(150), default="", nullable=False)
    report_activity = Column(Text, default="", nullable=False)
    report_events = Column(Text, default="", nullable=False)
    report_outlook = Column(Text, default="", nullable=False)
    report_research = Column(Text, default="", nullable=False)
    attendance_json = Column(Text, default="{}", nullable=False)  # {"Nom": {"status": "PRESENT", "proxy": ""}}
    debates = Column(Text, default="", nullable=False)  # résumé des débats
    votes_json = Column(Text, default="{}", nullable=False)  # {"COMPTES": {"against": 0, "abstain": 0, "excluded": 0}}
    approved_at = Column(DateTime, nullable=True)
    approved_by = Column(String(150), default="", nullable=False)
    # Identité de la société le jour de l'approbation : une fiche client modifiée ensuite ne change pas le procès-verbal
    snapshot_json = Column(Text, default="", nullable=False)
    dividends_paid_on = Column(Date, nullable=True)
    filing_required = Column(Boolean, nullable=True)  # SNC seulement : dépend de ses associés
    publication = Column(String(15), default="PUBLIC", nullable=False)  # PUBLIC, CONFIDENTIEL, RESULTAT, SIMPLIFIEE
    filed_on = Column(Date, nullable=True)
    filing_reference = Column(String(80), default="", nullable=False)
