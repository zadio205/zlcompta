import { InvoiceLine } from '../types'
import { request } from './client'

/** Version de l'installation : un cabinet, ou une TPE/PME qui gère seule ses ventes. */
export type Usage = 'CABINET' | 'ENTREPRISE'

export interface Client {
  id: number
  code_aux: string
  name: string
  siren: string
  tva_intracom: string
  address: string
  postal_code: string
  city: string
  country: string
  email: string
  phone: string
  payment_terms_days: number
  status: 'ACTIF' | 'BLOQUE' | 'ARCHIVE'
  notes: string
  /** Particulier : ni SIREN, ni adresse de facturation électronique. */
  consumer: boolean
  /** Adresse de facturation électronique ; vide, elle vaut le SIREN. */
  electronic_address: string
}

export interface Contact {
  id: number
  name: string
  role: string
  email: string
  phone: string
  main: boolean
}

export interface CatalogItem {
  id: number
  reference: string
  designation: string
  unit: string
  price_ht: number
  tva_rate: number
  account_num: string
  active: boolean
}

export interface Quote {
  id: number
  doc_number: string
  status: string
  issue_date: string
  valid_until: string
  amount_ht: number
  amount_ttc: number
}

export interface Deal {
  id: number
  title: string
  customer: string
  client_id: number | null
  stage_id: number
  amount_ht: number
  weighted_ht: number
  probability: number
  expected_on: string | null
  quotes: Quote[]
  lost_reason: string
}

export interface Stage {
  id: number
  nom: string
  ordre: number
  probabilite: number
  nature: 'en_cours' | 'gagnee' | 'perdue'
  active: boolean
}

export interface DealTotals {
  open_count: number
  open_ht: number
  weighted_ht: number
  won_count: number
  lost_count: number
  success_rate: number | null
}

export interface DealBoard {
  stages: Stage[]
  columns: { stage: Stage; amount_ht: number; weighted_ht: number; deals: Deal[] }[]
  totals: DealTotals
}

export interface ClientFile extends Client {
  contacts: Contact[]
  deals: Deal[]
  documents: { id: number; doc_type: string; doc_number: string; issue_date: string; due_date: string; status: string; description: string; amount_ht: number; amount_ttc: number }[]
  totals: { billed_ht: number; unpaid_ttc: number; late_ttc: number }
  tasks: { id: number; title: string; due: string | null; done: boolean }[]
  claims: { id: number; subject: string; status: string; severity: string }[]
  exchanges: { id: number; kind: string; subject: string; content: string; at: string; by: string }[]
}

export interface Reminder {
  id: number
  doc_number: string
  client_id: number
  customer: string
  email: string
  phone: string
  amount_ttc: number
  due_date: string
  days_late: number
  reminder_count: number
  last_reminder_on: string | null
  level: number
  subject: string
  message: string
}

export interface AgendaEvent {
  date: string
  time: string
  kind: 'TACHE' | 'RENDEZ_VOUS' | 'DEVIS' | 'FACTURE' | 'ACHAT'
  id: number
  title: string
  customer: string
}

export interface SalesDashboard {
  sales: { month_ht: number; year_ht: number }
  months: { month: string; ht: number }[]
  quotes: { pending_count: number; pending_ht: number; expired_count: number }
  unpaid: { count: number; ttc: number; late_count: number; late_ttc: number }
  purchases: { count: number; ttc: number; late_count: number; late_ttc: number }
  deals: DealTotals
  forecast: { month: string | null; weighted_ht: number }[]
  tasks: { late: number; today: number }
  claims_open: number
  best_clients: { id: number; name: string; ht: number }[]
  /** Envoi au comptable : factures refusées ou non parties, et accès retiré par le cabinet. */
  accountant: { to_fix: number; stopped: boolean }
  /** Facture électronique : ventes refusées ou non parties, achats reçus à traiter, identifiants refusés. */
  e_invoicing: { to_fix: number; to_handle: number; stopped: boolean }
}

export type EInvoiceStatus =
  | 'ENVOI' | 'ERREUR' | 'DEPOSEE' | 'RECUE' | 'REJETEE' | 'PRISE_EN_CHARGE' | 'APPROUVEE' | 'APPROUVEE_EN_PARTIE' | 'LITIGE' | 'SUSPENDUE' | 'COMPLETEE' | 'REFUSEE' | 'PAIEMENT_ANNONCE' | 'ENCAISSEE'
/** Vente à envoyer. `blocker` dit ce qui l'en empêche ; vide, elle peut partir. */
export interface WaitingInvoice {
  invoice_id: number
  number: string
  party: string
  client_id: number | null
  issue_date: string
  amount_ttc: number
  blocker: string
}
export interface ReceivedInvoice {
  id: number
  number: string
  party: string
  issue_date: string | null
  /** Négatif pour un avoir. `null` tant que la plateforme n'a pas lu la facture. */
  amount_ttc: number | null
  credit_note: boolean
  status: EInvoiceStatus
  reason: string
  at: string
  to_handle: boolean
  document_id: number | null
  purchase_id: number | null
}
export interface SentEInvoice extends ReceivedInvoice {
  can_resend: boolean
  facturx_id: number | null
}
export interface EInvoicing {
  linked: boolean
  access_removed: boolean
  env: '' | 'sandbox' | 'production'
  account_name: string
  address: string
  reception_open: boolean
  vat_regime_missing: boolean
  auto: boolean
  since: string
  last_success_at: string | null
  problem: string
  waiting: WaitingInvoice[]
  sent: SentEInvoice[]
  received: ReceivedInvoice[]
  refusal_reasons: Record<string, string>
  dispute_reasons: Record<string, string>
}

/** Réponse du cabinet à une facture reçue ; `ERREUR` : elle n'est pas partie. */
export type SendingStatus = 'RECUE' | 'ACCEPTEE' | 'REFUSEE' | 'ERREUR'
export interface AccountantCode {
  full_name: string
  invited_by: string
  by_mail: boolean
  email: string
}
export interface AccountantSettings {
  /** Dossier de l'entreprise chez le cabinet. */
  dossier_id: number | null
  since: string
  purchases: boolean
  sales: boolean
  active: boolean
}
interface SentInvoice {
  kind: 'ACHAT' | 'VENTE'
  label: string
  issue_date: string
  amount_ttc: number
}
export interface AccountantLink extends AccountantSettings {
  linked: boolean
  access_removed: boolean
  dossiers: { id: number; name: string }[]
  dossier_name: string
  last_success_at: string | null
  problem: string
  waiting: SentInvoice[]
  waiting_count: number
  without_file: number
  credit_notes: number
  sent: (SentInvoice & { id: number; status: SendingStatus; reason: string; sent_at: string; can_resend: boolean })[]
  to_fix: number
}

export interface Supplier {
  id: number
  name: string
  siren: string
  payment_terms_days: number
  to_pay_ttc: number
}

export type PurchaseStatus = 'A_PAYER' | 'EN_RETARD' | 'PAYEE'
export interface Purchase {
  id: number
  supplier_id: number
  supplier: string
  number: string
  issue_date: string
  due_date: string
  amount_ht: number
  tva_rate: number
  amount_tva: number
  amount_ttc: number
  nature: string
  nature_label: string
  description: string
  status: PurchaseStatus
  days_late: number
  paid_on: string | null
  payment_method: string
  /** Écriture en brouillard, validée par le comptable, ou supprimée en comptabilité. */
  entry_status: string | null
  document: { id: number; filename: string } | null
}
export interface PurchaseBook {
  items: Purchase[]
  totals: Record<'to_pay' | 'late' | 'paid_this_year', { count: number; ttc: number }>
  natures: { code: string; label: string }[]
}
export interface PurchaseInput {
  supplier_id?: number
  supplier?: { name: string; siren: string }
  number: string
  issue_date: string
  due_date: string | null
  amount_ht: number
  tva_rate: number
  amount_tva: number
  nature: string
  description: string
}

/** Lu sur la facture jointe. `null` : non trouvé, à saisir. */
export interface PurchaseReading {
  supplier_id: number | null
  supplier: { name: string; siren: string } | null
  number: string | null
  issue_date: string | null
  due_date: string | null
  amount_ht: number | null
  tva_rate: number | null
  amount_tva: number | null
  nature: string | null
  warnings: string[]
}

export type ClientInput = Omit<Client, 'id' | 'code_aux'>
export type ContactInput = Omit<Contact, 'id'>
export type ItemInput = Omit<CatalogItem, 'id'>
export interface DealInput {
  title: string
  amount_ht: number
  expected_on: string | null
  client_id?: number
  prospect?: { name: string; contact: string; email: string; phone: string }
}

const send = <T>(path: string, method: string, body?: unknown) => request<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) })
const API = (import.meta as any).env?.VITE_API_URL || ((import.meta as any).env?.PROD ? '/api' : 'http://127.0.0.1:8000/api')
const upload = <T>(path: string, file: File, method = 'PUT') => {
  const body = new FormData()
  body.append('file', file)
  return request<T>(path, { method, body })
}
const at = (companyId: number, path: string) => `/companies/${companyId}/entreprise/${path}`

export const crm = {
  getUsage: () => request<{ usage: Usage }>('/usage').then((r) => r.usage),
  setUsage: (usage: Usage) => send<{ usage: Usage }>('/usage', 'PUT', { usage }),

  dashboard: (id: number) => request<SalesDashboard>(at(id, 'tableau-de-bord')),
  agenda: (id: number, start: string, end: string) => request<AgendaEvent[]>(at(id, `agenda?start=${start}&end=${end}`)),

  deleteTask: (id: number, taskId: number) => send(`/companies/${id}/crm/tasks/${taskId}`, 'DELETE'),

  clients: (id: number, search = '') => request<Client[]>(at(id, `clients?search=${encodeURIComponent(search)}`)),
  client: (id: number, clientId: number) => request<ClientFile>(at(id, `clients/${clientId}`)),
  saveClient: (id: number, data: ClientInput, clientId?: number) => (clientId ? send<Client>(at(id, `clients/${clientId}`), 'PUT', data) : send<Client>(at(id, 'clients'), 'POST', data)),
  deleteClient: (id: number, clientId: number) => send(at(id, `clients/${clientId}`), 'DELETE'),
  saveContact: (id: number, clientId: number, data: ContactInput, contactId?: number) =>
    contactId ? send<Contact>(at(id, `clients/${clientId}/contacts/${contactId}`), 'PUT', data) : send<Contact>(at(id, `clients/${clientId}/contacts`), 'POST', data),
  deleteContact: (id: number, clientId: number, contactId: number) => send(at(id, `clients/${clientId}/contacts/${contactId}`), 'DELETE'),

  catalogue: (id: number, activeOnly = false) => request<CatalogItem[]>(at(id, `catalogue${activeOnly ? '?active_only=true' : ''}`)),
  saveItem: (id: number, data: ItemInput, itemId?: number) => (itemId ? send<CatalogItem>(at(id, `catalogue/${itemId}`), 'PUT', data) : send<CatalogItem>(at(id, 'catalogue'), 'POST', data)),
  deleteItem: (id: number, itemId: number) => send(at(id, `catalogue/${itemId}`), 'DELETE'),

  deals: (id: number) => request<DealBoard>(at(id, 'affaires')),
  createDeal: (id: number, data: DealInput) => send<{ id: number }>(at(id, 'affaires'), 'POST', data),
  updateDeal: (id: number, dealId: number, data: Pick<DealInput, 'title' | 'amount_ht' | 'expected_on'>) => send(at(id, `affaires/${dealId}`), 'PUT', data),
  deleteDeal: (id: number, dealId: number) => send(at(id, `affaires/${dealId}`), 'DELETE'),
  moveDeal: (id: number, dealId: number, stageId: number) => send(at(id, `affaires/${dealId}/etape`), 'POST', { stage_id: stageId }),
  quoteDeal: (id: number, dealId: number, data: { lines: InvoiceLine[]; validity_days: number; subject: string }) => send<Quote>(at(id, `affaires/${dealId}/devis`), 'POST', data),
  decideQuote: (id: number, quoteId: number, accepted: boolean, reason = '') => send<Quote>(at(id, `devis/${quoteId}/decision`), 'POST', { accepted, reason }),
  quotePdfUrl: (id: number, quoteId: number) => `${API}${at(id, `devis/${quoteId}/pdf`)}`,

  /** Image du logo, ou `null` tant qu'aucun n'a été choisi. */
  logo: async (id: number): Promise<Blob | null> => {
    const res = await fetch(`${API}${at(id, 'logo')}`)
    if (!res.ok) throw new Error('Le logo n’a pas pu être lu.')
    return res.status === 204 ? null : res.blob()
  },
  saveLogo: (id: number, file: File) => upload(at(id, 'logo'), file),
  deleteLogo: (id: number) => send(at(id, 'logo'), 'DELETE'),

  suppliers: (id: number) => request<Supplier[]>(at(id, 'fournisseurs')),
  purchases: (id: number) => request<PurchaseBook>(at(id, 'achats')),
  savePurchase: (id: number, data: PurchaseInput, purchaseId?: number) => (purchaseId ? send<Purchase>(at(id, `achats/${purchaseId}`), 'PUT', data) : send<Purchase>(at(id, 'achats'), 'POST', data)),
  deletePurchase: (id: number, purchaseId: number) => send(at(id, `achats/${purchaseId}`), 'DELETE'),
  payPurchase: (id: number, purchaseId: number, paid_on: string, method: string) => send<Purchase>(at(id, `achats/${purchaseId}/paiement`), 'POST', { paid_on, method }),
  undoPurchasePayment: (id: number, purchaseId: number) => send<Purchase>(at(id, `achats/${purchaseId}/paiement`), 'DELETE'),
  readPurchaseFile: (id: number, file: File) => upload<PurchaseReading>(at(id, 'achats/lecture'), file, 'POST'),
  attachPurchaseFile: (id: number, purchaseId: number, file: File) => upload<Purchase>(at(id, `achats/${purchaseId}/piece`), file),
  purchaseFileUrl: (id: number, documentId: number) => `${API}/companies/${id}/v3/ged/${documentId}/file`,

  accountant: (id: number) => request<AccountantLink>(at(id, 'comptable')),
  checkAccountantCode: (id: number, code: string) => send<AccountantCode>(at(id, 'comptable/code'), 'POST', { code }),
  connectAccountant: (id: number, code: string, activation_code: string) => send<AccountantLink>(at(id, 'comptable/connexion'), 'POST', { code, activation_code }),
  saveAccountant: (id: number, data: AccountantSettings) => send<AccountantLink>(at(id, 'comptable'), 'PUT', data),
  disconnectAccountant: (id: number) => send<AccountantLink>(at(id, 'comptable'), 'DELETE'),
  sendToAccountant: (id: number) => send<AccountantLink>(at(id, 'comptable/envoi'), 'POST'),
  resendToAccountant: (id: number, sendingId: number) => send<AccountantLink>(at(id, `comptable/documents/${sendingId}/renvoi`), 'POST'),

  eInvoicing: (id: number) => request<EInvoicing>(at(id, 'facture-electronique')),
  connectEInvoicing: (id: number, client_id: string, client_secret: string) => send<EInvoicing>(at(id, 'facture-electronique/connexion'), 'POST', { client_id, client_secret }),
  saveEInvoicing: (id: number, data: { auto: boolean; since: string }) => send<EInvoicing>(at(id, 'facture-electronique'), 'PUT', data),
  disconnectEInvoicing: (id: number) => send<EInvoicing>(at(id, 'facture-electronique'), 'DELETE'),
  refreshEInvoicing: (id: number) => send<EInvoicing>(at(id, 'facture-electronique/actualisation'), 'POST'),
  sendEInvoices: (id: number, invoice_ids: number[]) => send<EInvoicing>(at(id, 'facture-electronique/envoi'), 'POST', { invoice_ids }),
  resendEInvoice: (id: number, rowId: number) => send<EInvoicing>(at(id, `facture-electronique/factures/${rowId}/renvoi`), 'POST'),
  fileEInvoice: (id: number, rowId: number) => send<EInvoicing>(at(id, `facture-electronique/factures/${rowId}/classement`), 'POST'),
  answerEInvoice: (id: number, rowId: number, answer: 'refus' | 'litige', reason: string, comment: string) =>
    send<EInvoicing>(at(id, `facture-electronique/factures/${rowId}/${answer}`), 'POST', { reason, comment }),
  readReceived: (id: number, rowId: number) => request<PurchaseReading>(at(id, `facture-electronique/factures/${rowId}/lecture`)),
  bookReceived: (id: number, rowId: number, data: PurchaseInput) => send<Purchase>(at(id, `facture-electronique/factures/${rowId}/achat`), 'POST', data),
  facturxPdfUrl: (id: number, facturxId: number) => `${API}/companies/${id}/facturx/${facturxId}/pdf`,

  reminders: (id: number) => request<Reminder[]>(at(id, 'relances')),
  noteReminder: (id: number, docId: number, message: string) => send(at(id, `relances/${docId}`), 'POST', { message }),
}
