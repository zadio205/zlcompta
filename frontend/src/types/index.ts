/** Les écritures affichées, et les totaux de tout l'exercice */
export interface EntriesPage {
  entries: JournalEntry[]
  total: number
  open_ids: number[]
  months: string[]
  by_journal: Record<string, number>
  year_total: number
  year_open: number
}

/** Par code tiers, les derniers comptes utilisés, du plus récent au plus ancien */
export type UsualAccounts = Record<string, { account_num: string; tva_rate: number | null; piece_ref: string }[]>

export interface FiscalYear {
  id: number
  company_id: number
  label: string
  millesime: number
  start_date: string
  end_date: string
  is_closed: boolean
  pcg_version: string
}

export interface CompanyAssociate {
  name: string
  role: string
  shares_pct: number
  shares_count: number
  capital_amount: number
}

export interface Company {
  id: number
  name: string
  siren: string
  siret: string
  tva_intracom?: string
  ape_code: string
  legal_form: string
  tax_regime: string
  tax_system: string
  tva_regime: string
  address: string
  city: string
  postal_code: string
  capital_social: number
  reduced_rate_capital?: boolean
  iban: string
  bic: string
  rof_is?: string
  rof_tva?: string
  rof_cvae?: string
  rcs_city?: string
  creation_date?: string | null
  activity_description?: string
  director_name?: string
  director_email?: string
  director_phone?: string
  associates_json?: string
  associates?: CompanyAssociate[]
  sie_name?: string
  sie_id?: string
  tax_file_number?: string
  tax_file_key?: string
  mission_type?: string
  mission_fee_annual?: number
  kyc_status?: string
  internal_notes?: string
  archived_at?: string | null
  fiscal_years: FiscalYear[]
}

export interface TaxOffice {
  id: string
  code: string
  name: string
  address: string[]
  email: string
  phone: string
  closes_on: string
}

export interface TaxOfficeDirectory {
  updated: string
  suggested: string[]
  offices: TaxOffice[]
}

export interface Account {
  id: number
  number: string
  label: string
  account_class: number
  category: string
  is_auxiliary: boolean
  pcg_2025_status: string
  ifrs_code?: string
  ifrs_label?: string
  co2_factor_kg_per_eur: number
  tva_default_rate?: number
}

export interface Journal {
  id: number
  code: string
  label: string
  journal_type: string
}

export interface EntryLine {
  id: number
  account_num: string
  account_label: string
  comp_aux_num: string
  comp_aux_lib: string
  line_label: string
  debit: number
  credit: number
  ecriture_let: string
  date_let?: string
  tva_rate?: number
}

export interface JournalEntry {
  id: number
  company_id: number
  fiscal_year_id: number
  journal_code: string
  journal_label: string
  ecriture_num: string
  ecriture_date: string
  piece_ref: string
  piece_date: string
  label: string
  status: string
  valid_date?: string
  source: string
  paf_hash?: string
  /** Empreinte du contenu affiché, à renvoyer pour ne pas écraser la modification d'un collègue. */
  version: string
  lines: EntryLine[]
}

export interface TrialBalanceRow {
  account_num: string
  account_label: string
  account_class: number
  category: string
  ifrs_code?: string
  ifrs_label?: string
  debit: number
  credit: number
  solde_debiteur: number
  solde_crediteur: number
  solde_net: number
  solde_n1?: number
  variation_eur?: number
  variation_pct?: number | null
  anomaly?: string | null
}

/** Ce que la ligne prouve : fichier resté sur le poste, simulateur local, ou vrai dépôt chez un partenaire. */
export type EdiTransmissionKind = 'NON_TRANSMIS' | 'SIMULATION' | 'TEST' | 'REEL'

export interface EdiTransmission {
  id: number
  company_id?: number
  fiscal_year_id?: number | null
  millesime: number
  procedure: string
  form_type?: string | null
  form_code: string
  period_label?: string
  status: string
  transmission_kind?: EdiTransmissionKind
  status_label?: string
  provider_name?: string
  external_tracking_id?: string | null
  dgfip_ack_ref?: string | null
  rejection_reasons?: { code?: string; message?: string; field?: string }[]
  pivot_json?: any
  interchange_ref?: string
  has_file?: boolean
  edifact_payload?: string
  contrl_ack?: string
  autack_signature?: string
  amount_due?: number
  submitted_at?: string | null
  created_at: string
  updated_at?: string | null
}

export interface EdiFieldUi {
  zone_code: string
  column: string
  row_key?: string | null
  label: string
  type: 'NUMERIC' | 'TEXT' | 'COMPUTED'
  formula?: string | null
  is_total: boolean
  internal: boolean
  base_value: number | string
  effective_value: number | string
  is_overridden: boolean
  override_reason?: string | null
  override_updated_by?: string | null
  override_updated_at?: string | null
}

export interface EdiValidationItem {
  form?: string
  code: string
  label?: string
  message?: string
  detail?: string
  field?: string
  expression?: string
  blocking?: boolean
  severity?: 'ERROR' | 'WARNING'
  ok?: boolean
}

export interface EdiFormUi {
  form_code: string
  title: string
  cerfa_ref?: string | null
  edifact_code?: string
  layout: string
  summary_value: string
  fields: EdiFieldUi[]
  validation_results: EdiValidationItem[]
}

export interface EdiWorkspacePreview {
  provider: string
  millesime: number
  regime: string
  tax_system: string
  form_type: string
  packs_loaded: string[]
  is_valid: boolean
  overrides_count?: number
  validation_results: EdiValidationItem[]
  blocking_errors: EdiValidationItem[]
  forms_ui: EdiFormUi[]
  pivot: any
}

export interface LiasseZoneBreakdown {
  form_code: string
  zone_code: string
  column: string
  label: string
  type: 'NUMERIC' | 'TEXT' | 'COMPUTED'
  formula?: string | null
  source?: string | null
  is_total: boolean
  anc_2022_06_active: boolean
  millesime: number
  base_value: number | string
  effective_value: number | string
  is_overridden: boolean
  override?: {
    id: number
    override_value: string
    reason: string
    updated_by: string
    updated_at?: string | null
  } | null
  pcg_breakdown: {
    total: number
    rules: Array<{
      prefixes: string[]
      exclude_prefixes: string[]
      side: string
      clamp_positive: boolean
      multiplier: number
      raw_sum: number
      effective_sum: number
      clamped_to_zero: boolean
    }>
    accounts: Array<{
      account_num: string
      account_label: string
      debit: number
      credit: number
      solde_net: number
      raw_contribution: number
      contribution: number
      side: string
      prefixes: string[]
      multiplier: number
      clamped_out: boolean
    }>
  }
  source_zones: Array<{
    form_code: string
    zone_code: string
    label: string
    base_value: number
    effective_value: number
    is_overridden: boolean
  }>
  recent_movements: Array<{
    entry_id: number
    ecriture_num: string
    ecriture_date: string
    journal_code: string
    account_num: string
    account_label: string
    piece_ref: string
    label: string
    debit: number
    credit: number
  }>
}

export interface SupplierOcrRule {
  id: number
  company_id: number
  siren: string
  supplier_name: string
  default_account_num: string
  default_journal_code: string
  default_tva_rate: number
  usage_count: number
  updated_at?: string | null
}

export interface EdiConfigDto {
  id: number | null
  scope: 'DOSSIER' | 'CABINET' | 'DEFAULT'
  company_id: number | null
  partner: 'JEDECLARE' | 'NET_DECLARATION'
  environment: 'SANDBOX' | 'PRODUCTION'
  endpoint_url: string
  login: string
  has_password: boolean
  sender_siret: string
  partner_number: string
  default_rof_tdfc: string
  default_rof_tva: string
  editor_name?: string
  software_name?: string
  software_version?: string
  software_revision?: string
  attestation_tdfc?: string
  attestation_tva?: string
  test_indicator?: boolean
  updated_at?: string | null
}

export interface EdificasCheckItem {
  code: string
  form: string
  zone: string
  label: string
  blocking: boolean
  severity: 'ERROR' | 'WARNING'
  ok: boolean
  detail: string
}

export interface EdificasValidationReport {
  flow_type: 'TDFC' | 'TVA'
  is_valid: boolean
  blocking_errors: Array<{
    code: string
    severity: 'ERROR'
    form: string
    zone: string
    label: string
    message: string
  }>
  warnings: Array<{
    code: string
    severity: 'WARNING'
    form: string
    zone: string
    label: string
    message: string
  }>
  checks: EdificasCheckItem[]
  summary: {
    total_checks: number
    passed_checks: number
    errors_count: number
    warnings_count: number
    millesime?: number
    regime?: string
    tax_system?: string
    forms_count?: number
    forms_included?: string[]
    period_label?: string
    tva_collectee?: number
    tva_deductible?: number
    tva_nette?: number
  }
  config?: EdiConfigDto
}

export interface EdificasAckItem {
  type: 'ADS' | 'ACS' | 'ARS'
  status: 'ENVOYE_ADS' | 'ACCEPTE_ACS' | 'REJETE_ARS'
  code: string
  message: string
  timestamp: string
  dgfip_ref?: string | null
  rejection_reasons?: string[]
}

export interface EdificasTransmission {
  id: number
  company_id: number
  fiscal_year_id?: number | null
  millesime: number
  procedure: string
  flow_type: 'TDFC' | 'TVA'
  partner: 'JEDECLARE' | 'NET_DECLARATION' | string
  transmission_kind?: EdiTransmissionKind
  status_label?: string
  form_type?: string | null
  form_code: string
  period_label: string
  status: 'BROUILLON' | 'ENVOYE_ADS' | 'ACCEPTE_ACS' | 'REJETE_ARS' | string
  external_tracking_id?: string | null
  interchange_ref: string
  edi_filename: string
  edi_sha256?: string | null
  edi_size_bytes: number
  edi_content?: string
  dgfip_message: string
  dgfip_ack_ref?: string | null
  ack_history: EdificasAckItem[]
  rejection_reasons: string[]
  amount_due: number
  submitted_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface FacturXInvoice {
  id: number
  direction: string
  invoice_number: string
  issue_date: string
  due_date: string
  counterparty_name: string
  counterparty_siren: string
  operation_category: string
  tva_on_debits: boolean
  amount_ht: number
  tva_rate: number
  amount_tva: number
  amount_ttc: number
  profile: string
  lifecycle_status: string
  e_reporting_required: boolean
  xml_payload: string
  linked_entry_id?: number
}

export interface LocalUser {
  id: number
  username: string
  full_name: string
  role: 'EXPERT_COMPTABLE' | 'COLLABORATEUR' | 'DIRIGEANT'
  email: string
  avatar_url?: string
  can_validate?: boolean
}

/** État de connexion : server_mode est faux dans l'application de bureau. */
export interface AuthStatus {
  server_mode: boolean
  setup_required: boolean
  min_password_length?: number
  must_change_password?: boolean
  /** Accès par lien d'invitation et appareil reconnu, sans mot de passe. */
  by_invitation?: boolean
  /** Espace servi par le portail web. */
  hosted?: boolean
  suspended?: boolean
  /** Le serveur envoie lui-même les liens et les codes d'activation. */
  sends_mail?: boolean
  device_protected?: boolean
  manages_cabinets?: boolean
  /** Application installée, reliée à l'espace d'un cabinet par un code d'accès. */
  through_app?: boolean
  /** Le cabinet ne répond pas : message à afficher. */
  unreachable?: string
  user: LocalUser | null
}

/** Accès des clients par code, ouvert depuis l'application de bureau du cabinet. */
export interface ClientAccess {
  enabled: boolean
  open: boolean
  error: string
  address: string
  port: number
  site: string
  network_addresses: string[]
  clients: (Pick<ServerAccount, 'id' | 'full_name' | 'company_ids' | 'shared_views' | 'invitation_expires_at' | 'devices'>)[]
}

export interface ClientCode {
  full_name: string
  code: string
  activation_code: string
  expires_at: string
}

/** Cabinet auquel cette application est reliée. */
export interface CabinetLink {
  linked: boolean
  active: boolean
  site: string
  token?: string
}

export interface Invitation {
  token: string
  full_name: string
  email: string
  expires_at: string
  /** Lien envoyé par e-mail. */
  sent: boolean
  /** À remettre à la personne quand le serveur n'envoie pas d'e-mails. */
  activation_code: string | null
  /** Même invitation, à coller dans l'application installée. */
  app_code?: string
}

export interface ActivationStep {
  by_mail: boolean
  email?: string
  invited_by: string
}

export interface InvitationPreview {
  full_name: string
  role: string
  invited_by: string
}

export interface MySpace {
  space: string
  name: string
  current: boolean
}

/** Cabinet vu par le propriétaire du logiciel. */
export interface PortalCabinet {
  slug: string
  name: string
  contact_name: string
  email: string
  hosting: 'PORTAIL' | 'CABINET'
  suspended_at: string | null
  reported_at: string | null
  available: boolean
  users: { full_name: string; role: string; is_active: boolean; last_seen_at: string | null }[]
}

export interface ServerAccount extends LocalUser {
  is_active: boolean
  has_password: boolean
  must_change_password: boolean
  last_login_at: string | null
  /** Vrai aussi pour un expert-comptable, qui voit toujours tous les dossiers. */
  all_dossiers: boolean
  company_ids: number[]
  /** États comptables ouverts à un client. */
  shared_views: string[]
  /** Accès par invitation seulement. */
  invitation_expires_at?: string | null
  devices?: { id: number; label: string; protected: boolean; created_at: string; last_seen_at: string }[]
}

export type CollectState = 'A_FOURNIR' | 'A_VERIFIER' | 'A_RENVOYER' | 'ACCEPTEE' | 'ANNULEE'

/** Pièce demandée au client. */
export interface DocumentRequest {
  id: number
  title: string
  detail: string
  category: string
  due_on: string | null
  state: CollectState
  late: boolean
}

/** Envoi du client : un fichier, ou une réponse écrite. */
export interface ClientDeposit {
  id: number
  request_id: number | null
  filename: string
  comment: string
  status: 'RECUE' | 'ACCEPTEE' | 'REFUSEE'
  refusal_reason: string
  deposited_at: string
  deposited_by: string
  has_file: boolean
}

export interface SharedDocument {
  id: number
  label: string
  filename: string
  shared_at: string
}

/** Collecte des pièces d'un dossier, vue du cabinet. */
export interface CabinetClientSpace {
  company_id: number
  requests: (DocumentRequest & { linked_entry_id: number | null; available_on: string | null; upcoming: boolean; created_by: string })[]
  deposits: (ClientDeposit & { ged_document_id: number | null })[]
  shared: (SharedDocument & { ged_document_id: number })[]
  clients: string[]
  reminder: string
}

/** Ce que reçoit le client. */
export interface ClientSpaceView {
  company_id: number
  name: string
  requests: DocumentRequest[]
  deposits: ClientDeposit[]
  shared: SharedDocument[]
  max_file_mb: number
  accepted_types: string[]
  read_only: boolean
  /** États comptables que le cabinet laisse consulter. */
  statements: { id: string; label: string }[]
  fiscal_years: { id: number; label: string }[]
}

export interface StatementGroup {
  title: string
  rows: { cells: (string | number)[]; strong: boolean }[]
  /** Grand livre seulement. */
  account?: string
  balance?: number
  hidden_rows?: number
}

export interface SharedStatement {
  id: string
  label: string
  period: string
  provisional: boolean
  columns: { label: string; amount: boolean }[]
  groups: StatementGroup[]
}

export interface MissingInvoice {
  entry_id: number
  date: string
  party: string
  piece_ref: string
  amount: number
  vat: number
}

export interface CollectOverviewRow {
  company_id: number
  name: string
  waiting: number
  late: number
  to_check: number
}

export type AcdKind = 'JOURNAL' | 'GENERAL' | 'FOURNISSEUR' | 'CLIENT'

export interface AcdConnection {
  connected: boolean
  api_url?: string
  auth_mode?: 'LOGIN' | 'API_KEY'
  login?: string
  /** Faux : le mot de passe enregistré ne se déchiffre plus sur ce poste. */
  readable?: boolean
}

export interface AcdDossier {
  code: string
  name: string
  siren: string
}

export interface AcdMapping {
  kind: AcdKind
  zl_code: string
  acd_code: string
}

export interface AcdState {
  connected: boolean
  link: { code: string; name: string; linked_by: string; linked_at: string } | null
  chosen: AcdMapping[]
}

export type AcdOutgoingStatus = 'A_ENVOYER' | 'A_RELIER' | 'BLOQUEE' | 'PRESENTE' | 'FAITE' | 'ECART' | 'INCERTAINE'

export interface AcdOutgoing {
  entry_id: number
  journal: string
  num: string
  date: string
  piece: string
  label: string
  amount: number
  validated: boolean
  documents: number
  status: AcdOutgoingStatus
  message: string
}

export interface AcdIncoming {
  key: string
  journal: string
  num: string
  date: string
  piece: string
  label: string
  amount: number
  blocked: string
}

export interface AcdComparison extends AcdState {
  outgoing: AcdOutgoing[]
  incoming: AcdIncoming[]
  missing: { kind: AcdKind; zl_code: string; label: string; count: number; suggested_code: string }[]
  choices: Record<AcdKind, { code: string; label: string }[]>
}

export interface AcdSendResult {
  results: { entry_id: number; sent: boolean; message: string }[]
  /** Vrai : ACD ne répond plus, la suite n'a pas été tentée. */
  stopped: boolean
}

export type PageId =
  | 'portefeuille'
  | 'dashboard'
  | 'fiche_client'
  | 'espace_client'
  | 'tiers_facturation'
  | 'saisie'
  | 'ged_ocr'
  | 'banque'
  | 'immobilisations'
  | 'comptes'
  | 'revision'
  | 'emprunts_ana'
  | 'acd'
  | 'crm'
  | 'temps'
  | 'etats'
  | 'juridique'
  | 'fiscal_hub'
  | 'plaquette'
  | 'edi'
  | 'gouvernance'
  | 'audit'
  | 'continuous'
  | 'carbon'
  | 'veille'
  | 'facturx'

export interface TimeEntry {
  id: number
  company_id: number | null
  company_name: string
  user_id: number | null
  user_name: string
  work_date: string
  minutes: number
  mission: string
  mission_label: string
  comment: string
  billable: boolean
  /** Réservé à l'expert-comptable. */
  value: number | null
}

export interface TimeEntryInput {
  company_id: number | null
  user_id: number | null
  work_date: string
  minutes: number
  mission: string
  comment: string
  billable: boolean
}

export interface TimeOptions {
  can_manage: boolean
  users: { id: number; full_name: string }[]
  client_missions: { code: string; label: string }[]
  internal_missions: { code: string; label: string }[]
}

export interface TimeTotals {
  minutes: number
  client_minutes: number
  billable_minutes: number
  value: number
}

export interface TimeReport {
  cabinet_dossier_id: number | null
  total: TimeTotals & { fees: number }
  internal: TimeTotals
  by_dossier: (TimeTotals & { company_id: number; company_name: string; fees: number; margin_pct: number | null })[]
  by_user: (TimeTotals & { key: number | string; label: string })[]
  by_mission: (TimeTotals & { key: string; label: string })[]
}

export interface TimeSettings {
  default_rate: number
  cabinet_dossier_id: number | null
  users: { id: number; full_name: string; hourly_rate: number | null }[]
}

export interface AnomalyItem {
  id: string
  severity: 'BLOCKING' | 'WARNING'
  category: 'COMPTABILITE' | 'TVA' | 'FISCAL_EDI' | 'REVISION' | 'PRODUCTION'
  code: string
  title: string
  detail: string
  amount: number | null
  action_label: string
  target_page: PageId
  target_tab: string | null
  target_account: string | null
  target_aux: string | null
}

export interface AnomaliesReport {
  company_id: number
  fiscal_year_id: number
  blocking_count: number
  warning_count: number
  total_count: number
  status: 'BLOQUANT' | 'ATTENTION' | 'CONFORME'
  categories: Record<string, number>
  items: AnomalyItem[]
}

export interface RevisionDeepLink {
  tab?: 'CONSOLE' | 'INVENTAIRE' | 'TVA' | 'IMPORTS'
  account?: string | null
  aux?: string | null
  nonce: number
}

export interface DataCheckupReport {
  to_fix_count: number
  to_review_count: number
  dossiers: {
    company_id: number
    company_name: string
    items: { code: string; label: string; count: number; action: 'CORRIGER' | 'VERIFIER' }[]
  }[]
}

export type ReturnKind = 'DAS2' | 'IFU'

/** Champs de texte de l'identité d'un bénéficiaire (services/third_party_returns/identity.py). */
export type ReturnIdentity = { is_person: boolean } & Record<
  | 'last_name' | 'first_names' | 'company_name' | 'siret' | 'profession' | 'address_extra' | 'street_number' | 'street_index' | 'street'
  | 'insee_code' | 'postal_code' | 'city' | 'country_code' | 'country_name' | 'sex' | 'birth_date' | 'birth_insee_code' | 'birth_place',
  string
>

export interface ReturnRow {
  key: string
  id: number | null
  name: string
  source_label: string
  identity: ReturnIdentity
  merged_keys: string[]
  computed: Record<string, number>
  manual: Record<string, number>
  amounts: Record<string, number>
  options: string[]
  note: string
  total: number
  unpaid: number
  payments: { date: string; entry_id: number; piece_ref: string; label: string; amount: number }[]
  state: 'PRET' | 'A_COMPLETER' | 'SOUS_SEUIL' | 'ECARTE'
  errors: string[]
  warnings: string[]
}

export interface ReturnContact {
  name: string
  phone: string
  email: string
  siren: string
}

export interface ThirdPartyReturn {
  kind: ReturnKind
  year: number
  years: number[]
  zones: { code: string; label: string }[]
  options: { code: string; label: string }[]
  threshold: number
  deadline: string | null
  online_limit: number | null
  rows: ReturnRow[]
  totals: Record<string, number>
  declared_count: number
  blocking_count: number
  declarant_errors: string[]
  warnings: string[]
  contact: ReturnContact
  ready: boolean
}

export interface DirectoryCompany {
  name: string
  siret: string
  closed: boolean
  address: Partial<ReturnIdentity>
}

/** Ligne d'un devis, d'une facture ou d'un abonnement. */
export interface InvoiceLine {
  description: string
  quantity: number
  unit_price: number
  tva_rate: number
  account_num: string
  amount_ht?: number
}

export interface CommercialDocument {
  id: number
  third_party_id: number
  doc_type: 'DEVIS' | 'FACTURE' | 'AVOIR'
  kind: string // type du document, ou ACOMPTE / SOLDE pour une facture tirée d'un devis
  doc_number: string
  party_name: string
  issue_date: string
  due_date: string
  status: string
  description: string
  amount_ht: number
  amount_ttc: number
  lines: InvoiceLine[]
  quote_number: string
  credited: boolean
  facturx_id: number | null
  deposits: { doc_number: string; amount_ht: number; amount_ttc: number }[]
  remaining_ht: number
}

export interface Subscription {
  id: number
  third_party_id: number
  party_name: string
  label: string
  months: number
  start_date: string
  end_date: string | null
  status: 'ACTIF' | 'SUSPENDU' | 'TERMINE'
  tva_exemption_reason: string
  lines: InvoiceLine[]
  amount_ht: number
  amount_ttc: number
  next_date: string
  due: { start: string; end: string }[]
  invoices: { doc_id: number; doc_number: string; start: string }[]
}

/** Juridique annuel : ce que le cabinet saisit pour l'approbation des comptes d'un exercice. */
export interface AnnualLegalInput {
  convocation_date: string | null
  meeting_date: string | null
  meeting_time: string
  meeting_place: string
  chair_name: string
  second_consultation: boolean
  dividends: number
  other_reserves: number
  agreements_status: '' | 'NEANT' | 'EXISTE'
  agreements_text: string
  non_deductible_expenses: number | null
  non_deductible_tax: number | null
  prior_dividends: Record<string, number>
  headcount: number | null
  relief_excluded: boolean
  in_group: boolean
  auditor_name: string
  report_activity: string
  report_events: string
  report_outlook: string
  report_research: string
  debates: string
  attendance: Record<string, { status: string; proxy: string }>
  votes: Record<string, { against: number; abstain: number; excluded: number }>
  dividends_paid_on: string | null
  filing_required: boolean | null
  publication: string
  filed_on: string | null
  filing_reference: string
}

export interface LegalCheck {
  level: 'BLOQUANT' | 'ATTENTION' | 'INFO'
  text: string
}

export interface LegalDeadline {
  code: string
  label: string
  due: string
  done: string | null
  late: boolean
  state: 'FAIT' | 'SUIVI' | 'RETARD' | 'PROCHE' | 'A_VENIR'
  basis: string
}

export interface AnnualLegalState {
  file: AnnualLegalInput & { approved_at: string | null; approved_by: string }
  legal_form: string
  sole: boolean
  is_tax: boolean
  has_agreements: boolean
  is_closed: boolean
  approved: boolean
  director: string
  seat: string
  associates: { name: string; shares: number; shares_pct: number; status: string; proxy: string }[]
  resolutions: { code: string; title: string; in_favour?: number; adopted?: boolean }[]
  figures: { resultat_net: number; capitaux_propres: number; total_bilan: number; chiffre_affaires: number }
  plan: {
    reserve_legale: number
    autres_reserves: number
    dividendes: number
    pertes_imputees: number
    report_a_nouveau: number
    distribuable: number
    amounts: Record<string, number>
  } | null
  size: string | null
  size_label: string
  report_required: boolean | null
  files_accounts: boolean | null
  publications: { code: string; label: string }[]
  dividend_years: string[]
  booked: { ecriture_num: string; date: string; matches: boolean } | null
  deadlines: LegalDeadline[]
  checks: LegalCheck[]
  filing_checks: LegalCheck[]
  documents: { code: string; label: string; note: string }[]
}

export interface LegalOverviewRow {
  company_id: number
  name: string
  legal_form: string
  fiscal_year_id: number
  fiscal_year_label: string
  end_date: string
  next: LegalDeadline | null
}

/** Colonne absente du fichier, ou cellules vides : la valeur mise à la place. */
export interface AddedValue {
  role: string
  name: string
  absent: boolean
  lines: number
  value: string
  kind: 'date' | 'text' | 'number' | 'choice' | 'journal' | 'info'
  note?: string
  required?: boolean
  choices?: string[]
}

/** Colonne du fichier dont ZLCompta n'a pas besoin. */
export interface RemovedColumn {
  index: number
  name: string
  example: string
}

export interface FileImportOptions {
  sheet?: number
  header_row?: number
  columns?: Record<string, number>
  cuts?: number[]
  cents?: boolean
  defaults?: Record<string, string>
}

export interface FileImportPreview {
  sheets: string[]
  sheet: number
  header_row: number
  fields: { role: string; name: string }[]
  columns: Record<string, number>
  recognised: boolean
  guessed: boolean
  cuts: number[]
  raw_lines: string[]
  sample: string[][]
  defaults: AddedValue[]
  removed: RemovedColumn[]
  table: { role: string; name: string }[]
  rows: { line: number; added: string[]; duplicate: boolean; values: Record<string, string | number> }[]
  count: number
  duplicates: number
  total: number
  warnings: string[]
  problems: string[]
  problems_count: number
}

export type PayrollColumn = 'account' | 'account_label' | 'date' | 'journal' | 'piece' | 'entry_num' | 'label' | 'debit' | 'credit' | 'amount' | 'sense' | 'aux' | 'aux_label' | 'analytic'

export interface PayrollFileOptions {
  sheet?: number
  header_row?: number
  columns?: Partial<Record<PayrollColumn, number>>
  cuts?: number[]
  cents?: boolean
  journal_code?: string
  entry_date?: string
  accounts?: Record<string, string>
  create_accounts?: boolean
  one_line_per_account?: boolean
  label?: string
  piece_ref?: string
}

export interface PayrollFilePreview {
  sheets: string[]
  sheet: number
  header_row: number
  columns: Partial<Record<PayrollColumn, number>>
  recognised: boolean
  guessed: boolean
  layout: string
  cuts: number[]
  raw_lines: string[]
  sample: string[][]
  journals: { code: string; label: string }[]
  journal_code: string
  needs_date: boolean
  defaults: AddedValue[]
  removed: RemovedColumn[]
  accounts: { source: string; target: string; file_label: string; label: string; exists: boolean; note: string; debit: number; credit: number }[]
  entries: {
    date: string
    label: string
    piece_ref: string
    lines_count: number
    total: number
    lines: { account_num: string; label: string; debit: number; credit: number }[]
  }[]
  totals: { label: string; amount: number }[]
  warnings: string[]
  problems: string[]
  problems_count: number
}

export interface PayrollFileResult {
  entries: { id: number; ecriture_num: string; date: string; lines_count: number }[]
  accounts_created: string[]
  journal_code: string
  warnings: string[]
}

export interface Payable {
  entry_id: number
  account_num: string
  supplier_code: string
  supplier_name: string
  iban: string
  bic: string
  iban_missing: boolean
  iban_check: '' | 'NOUVEAU' | 'CHANGE'
  piece_ref: string
  label: string
  invoice_date: string
  due_date: string
  amount: number
  in_transfer: number
  remaining: number
  remittance: string
  blocked: string
  warnings: string[]
}

export interface PaymentOrder {
  id: number
  supplier_name: string
  piece_ref: string
  iban: string
  amount: number
  state: 'EN_COURS' | 'REGLE' | 'ANNULE' | 'SANS_ECRITURE'
}

export interface PaymentBatch {
  id: number
  message_id: string
  execution_date: string
  debtor_iban: string
  created_at: string
  created_by: string
  orders: PaymentOrder[]
  total: number
  cancelled: boolean
}

export interface PaymentsOverview {
  accounts: { iban: string; bic: string; label: string }[]
  unusable_accounts: string[]
  execution_date: string
  payables: Payable[]
  batches: PaymentBatch[]
}
