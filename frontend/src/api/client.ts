import type { AcdComparison, AcdConnection, AcdDossier, AcdKind, AcdMapping, AcdSendResult, AcdState, AnnualLegalInput, AnnualLegalState, AuthStatus, CabinetClientSpace, ClientSpaceView, CollectOverviewRow, DataCheckupReport, DirectoryCompany, EntriesPage, FileImportOptions, JournalEntry, LegalOverviewRow, MissingInvoice, PaymentsOverview, PayrollFileOptions, ReturnContact, ReturnKind, ReturnRow, ServerAccount, SharedStatement, Subscription, TaxOfficeDirectory, ThirdPartyReturn, TimeEntry, TimeEntryInput, TimeOptions, TimeReport, TimeSettings, UsualAccounts } from '../types'
import type { ActivationStep, CabinetLink, ClientAccess, ClientCode, Invitation, InvitationPreview, MySpace, PortalCabinet } from '../types'

const API_BASE =
  (import.meta as any).env?.VITE_API_URL ||
  ((import.meta as any).env?.PROD ? '/api' : 'http://127.0.0.1:8000/api')

const PORTAL_BASE = '/portail/api'

/** Émis quand le serveur du cabinet demande de se reconnecter. */
export const AUTH_REQUIRED_EVENT = 'zl-auth-required'

let currentActor = { name: '', role: '' }

export function setApiActor(name: string, role: string) {
  // Un en-tête HTTP n'accepte que le latin-1 : les autres caractères sont remplacés
  currentActor = { name: name.replace(/[^\x20-\xff]/g, '?'), role }
}

/** Nombre d'enregistrements faits depuis l'ouverture : les écrans calculés s'en servent pour savoir s'ils sont à jour. */
let writes = 0
export const writesCount = () => writes

async function request<T>(path: string, options?: RequestInit, base = API_BASE): Promise<T> {
  const isFormData = options?.body instanceof FormData
  const headers: Record<string, string> = {
    'X-ZL-Actor': currentActor.name,
    'X-ZL-Role': currentActor.role,
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...((options?.headers as Record<string, string>) || {}),
  }
  const res = await fetch(`${base}${path}`, { ...options, headers })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    if (err.code === 'auth_required' || err.code === 'password_change_required') {
      window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT))
    }
    throw Object.assign(new Error(err.detail || `Erreur HTTP ${res.status}`), { status: res.status })
  }
  if (options?.method && options.method !== 'GET') writes += 1
  return res.json()
}

export async function downloadBlobFromUrl(url: string, fallbackFilename: string, body?: unknown): Promise<void> {
  const res = await fetch(url, {
    ...(body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) }),
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      'X-ZL-Actor': currentActor.name,
      'X-ZL-Role': currentActor.role,
    },
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    throw new Error(err.detail || `Erreur téléchargement (${res.status})`)
  }
  let filename = fallbackFilename
  const disp = res.headers.get('content-disposition') || ''
  const utf8Match = disp.match(/filename\*=UTF-8''([^;]+)/i)
  const plainMatch = disp.match(/filename="?([^";]+)"?/i)
  if (utf8Match?.[1]) {
    try {
      filename = decodeURIComponent(utf8Match[1])
    } catch {
      filename = utf8Match[1]
    }
  } else if (plainMatch?.[1]) {
    filename = plainMatch[1]
  }
  const blob = await res.blob()
  const blobUrl = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = blobUrl
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
}

const fileWithOptions = (file: File, options: object) => {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('options', JSON.stringify(options))
  return fd
}

export const api = {
  // Document généré par l'assistant IA (url renvoyée par l'outil generer_document : /api/ai/documents/<jeton>)
  downloadAiDocument: (url: string, filename: string) =>
    downloadBlobFromUrl(`${API_BASE}${url.replace(/^\/api(?=\/)/, '')}`, filename),
  listAiWorkflowProposals: (companyId: number, fiscalYearId?: number | null) =>
    request<any[]>(
      `/ai/workflows/proposals?company_id=${companyId}${fiscalYearId ? `&fiscal_year_id=${fiscalYearId}` : ''}`
    ),
  applyAiWorkflowProposal: (proposalId: number, selectedActions?: string[]) =>
    request<any>(`/ai/workflows/proposals/${proposalId}/apply`, {
      method: 'POST',
      body: JSON.stringify(selectedActions ? { selected_actions: selectedActions } : {}),
    }),
  rejectAiWorkflowProposal: (proposalId: number) =>
    request<any>(`/ai/workflows/proposals/${proposalId}/reject`, { method: 'POST' }),

  // Mode serveur cabinet : connexion et comptes
  getAuthStatus: () => request<AuthStatus>('/auth/status'),
  setupServer: (data: { code: string; username: string; full_name: string; email: string; password: string }) =>
    request<any>('/auth/setup', { method: 'POST', body: JSON.stringify(data) }),
  login: (username: string, password: string) =>
    request<any>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  logout: () => request<any>('/auth/logout', { method: 'POST' }),
  changePassword: (current_password: string, new_password: string) =>
    request<any>('/auth/password', { method: 'POST', body: JSON.stringify({ current_password, new_password }) }),
  listAccountsServer: () => request<ServerAccount[]>('/auth/users'),
  createAccountServer: (data: { username: string; full_name: string; email: string; role: string; all_dossiers: boolean; company_ids: number[]; can_validate: boolean; shared_views: string[] }) =>
    request<any>('/auth/users', { method: 'POST', body: JSON.stringify(data) }),
  updateAccountServer: (userId: number, data: { role?: string; is_active?: boolean; all_dossiers?: boolean; company_ids?: number[]; can_validate?: boolean; shared_views?: string[] }) =>
    request<any>(`/auth/users/${userId}`, { method: 'PATCH', body: JSON.stringify(data) }),
  resetAccountPasswordServer: (userId: number) =>
    request<any>(`/auth/users/${userId}/reset-password`, { method: 'POST' }),

  // Accès par lien d'invitation
  previewInvitation: (token: string) => request<InvitationPreview>('/auth/invitation/apercu', { method: 'POST', body: JSON.stringify({ token }) }),
  sendActivationCode: (token: string) =>
    request<ActivationStep>('/auth/invitation/code', { method: 'POST', body: JSON.stringify({ token }) }),
  acceptInvitation: (token: string, pin: string, code: string) => request<{ recovery_code: string | null }>('/auth/invitation/activer', { method: 'POST', body: JSON.stringify({ token, pin, code }) }),
  useRecoveryCode: (code: string, pin: string) => request<{ recovery_code: string | null }>('/auth/secours', { method: 'POST', body: JSON.stringify({ code, pin }) }),
  openDevice: () => request<{ full_name: string; passkey: any }>('/auth/appareil/ouvrir', { method: 'POST' }),
  unlockDevice: (proof: { pin: string } | { credential: any }) => request<any>('/auth/appareil/deverrouiller', { method: 'POST', body: JSON.stringify(proof) }),
  passkeyOptions: () => request<any>('/auth/appareil/cle/options', { method: 'POST' }),
  savePasskey: (credential: any) => request<any>('/auth/appareil/cle', { method: 'POST', body: JSON.stringify({ credential }) }),
  renewRecoveryCode: () => request<{ recovery_code: string }>('/auth/code-de-secours', { method: 'POST' }),
  inviteAgain: (userId: number, email = '') =>
    request<{ invitation: Invitation }>(`/auth/users/${userId}/invitation`, { method: 'POST', body: JSON.stringify({ email }) }),
  removeDevice: (userId: number, deviceId: number) => request<any>(`/auth/users/${userId}/appareils/${deviceId}`, { method: 'DELETE' }),

  // Accès des clients par code : côté cabinet
  getClientAccess: () => request<ClientAccess>('/acces-clients'),
  setClientAccess: (data: { enabled: boolean; address: string; port: number }) => request<ClientAccess>('/acces-clients', { method: 'PUT', body: JSON.stringify(data) }),
  addClientAccess: (full_name: string, company_ids: number[], shared_views: string[]) =>
    request<ClientCode>('/acces-clients/clients', { method: 'POST', body: JSON.stringify({ full_name, company_ids, shared_views }) }),
  renewClientCode: (id: number) => request<ClientCode>(`/acces-clients/clients/${id}/code`, { method: 'POST' }),
  setClientRights: (id: number, company_ids: number[], shared_views: string[]) =>
    request<ClientAccess>(`/acces-clients/clients/${id}/droits`, { method: 'PUT', body: JSON.stringify({ company_ids, shared_views }) }),
  removeClientAccess: (id: number) => request<ClientAccess>(`/acces-clients/clients/${id}`, { method: 'DELETE' }),

  // Accès des clients par code : côté client
  getCabinetLink: () => request<CabinetLink>('/acces-cabinet'),
  joinCabinet: (code: string) => request<CabinetLink>('/acces-cabinet', { method: 'POST', body: JSON.stringify({ code }) }),
  switchCabinet: (active: boolean) => request<CabinetLink>('/acces-cabinet', { method: 'PUT', body: JSON.stringify({ active }) }),
  leaveCabinet: () => request<CabinetLink>('/acces-cabinet', { method: 'DELETE' }),

  // Portail web
  enterSpace: (space: string) => request<any>('/entrer', { method: 'POST', body: JSON.stringify({ space }) }, PORTAL_BASE),
  listMySpaces: () => request<MySpace[]>('/espaces', undefined, PORTAL_BASE),
  listCabinets: () => request<PortalCabinet[]>('/cabinets', undefined, PORTAL_BASE),
  addCabinet: (data: { name: string; contact_name: string; email: string; hosting: string }) =>
    request<{ invitation?: Invitation; attach_key?: string }>('/cabinets', { method: 'POST', body: JSON.stringify(data) }, PORTAL_BASE),
  renewCabinetLink: (slug: string, data: { contact_name: string; email: string }) =>
    request<{ invitation: Invitation }>(`/cabinets/${slug}/invitation`, { method: 'POST', body: JSON.stringify(data) }, PORTAL_BASE),
  renewCabinetKey: (slug: string) => request<{ attach_key: string }>(`/cabinets/${slug}/cle`, { method: 'POST' }, PORTAL_BASE),
  suspendCabinet: (slug: string, suspended: boolean) =>
    request<any>(`/cabinets/${slug}/${suspended ? 'suspendre' : 'retablir'}`, { method: 'POST' }, PORTAL_BASE),

  // Collecte des pièces, côté cabinet
  getCollectOverview: () => request<CollectOverviewRow[]>('/companies/cabinet/client-space'),
  getCabinetClientSpace: (companyId: number) => request<CabinetClientSpace>(`/companies/${companyId}/client-space`),
  addDocumentRequest: (companyId: number, data: { title: string; detail: string; category: string; fiscal_year_id: number; due_on: string | null }) =>
    request<any>(`/companies/${companyId}/client-space/requests`, { method: 'POST', body: JSON.stringify(data) }),
  addMonthlyDocumentRequests: (companyId: number, data: { title: string; detail: string; category: string; first_month: string; last_month: string; due_day: number }) =>
    request<{ created: number }>(`/companies/${companyId}/client-space/requests/monthly`, { method: 'POST', body: JSON.stringify(data) }),
  listMissingInvoices: (companyId: number, fyId: number) =>
    request<MissingInvoice[]>(`/companies/${companyId}/client-space/missing-invoices?fiscal_year_id=${fyId}`),
  askMissingInvoices: (companyId: number, data: { fiscal_year_id: number; entry_ids: number[]; due_on: string | null }) =>
    request<{ created: number }>(`/companies/${companyId}/client-space/requests/missing-invoices`, { method: 'POST', body: JSON.stringify(data) }),
  closeDocumentRequest: (companyId: number, requestId: number, closedAs: '' | 'ACCEPTEE' | 'ANNULEE') =>
    request<any>(`/companies/${companyId}/client-space/requests/${requestId}/close`, { method: 'POST', body: JSON.stringify({ closed_as: closedAs }) }),
  acceptDeposit: (companyId: number, depositId: number) =>
    request<{ attached: boolean }>(`/companies/${companyId}/client-space/deposits/${depositId}/accept`, { method: 'POST' }),
  refuseDeposit: (companyId: number, depositId: number, reason: string) =>
    request<any>(`/companies/${companyId}/client-space/deposits/${depositId}/refuse`, { method: 'POST', body: JSON.stringify({ reason }) }),
  shareGedDocument: (companyId: number, gedDocumentId: number, label: string) =>
    request<any>(`/companies/${companyId}/client-space/shared`, { method: 'POST', body: JSON.stringify({ ged_document_id: gedDocumentId, label }) }),
  unshareDocument: (companyId: number, sharedId: number) =>
    request<any>(`/companies/${companyId}/client-space/shared/${sharedId}`, { method: 'DELETE' }),

  // Juridique annuel
  getLegalOverview: () => request<LegalOverviewRow[]>('/companies/cabinet/annual-legal'),
  getAnnualLegal: (companyId: number, fyId: number) =>
    request<AnnualLegalState>(`/companies/${companyId}/annual-legal?fiscal_year_id=${fyId}`),
  saveAnnualLegal: (companyId: number, fyId: number, data: Partial<AnnualLegalInput>) =>
    request<AnnualLegalState>(`/companies/${companyId}/annual-legal?fiscal_year_id=${fyId}`, { method: 'PUT', body: JSON.stringify(data) }),
  approveAnnualAccounts: (companyId: number, fyId: number, approved: boolean) =>
    request<AnnualLegalState>(`/companies/${companyId}/annual-legal/approval?fiscal_year_id=${fyId}`, { method: 'POST', body: JSON.stringify({ approved }) }),
  bookLegalAllocation: (companyId: number, fyId: number) =>
    request<AnnualLegalState>(`/companies/${companyId}/annual-legal/allocation?fiscal_year_id=${fyId}`, { method: 'POST' }),
  downloadLegalDocument: (companyId: number, fyId: number, code: string, format: 'pdf' | 'docx') =>
    downloadBlobFromUrl(`${API_BASE}/companies/${companyId}/annual-legal/documents/${code}?fiscal_year_id=${fyId}&file_format=${format}`, `${code}.${format}`),
  downloadFilingPackage: (companyId: number, fyId: number) =>
    downloadBlobFromUrl(`${API_BASE}/companies/${companyId}/annual-legal/filing-package?fiscal_year_id=${fyId}`, 'depot-comptes.zip'),

  // Espace client, côté client
  listMyCompanies: () => request<{ id: number; name: string }[]>('/espace-client/dossiers'),
  getMyClientSpace: (companyId: number) => request<ClientSpaceView>(`/espace-client/dossiers/${companyId}`),
  getMyStatement: (companyId: number, view: string, fyId: number, options: { account?: string; search?: string } = {}) =>
    request<SharedStatement>(`/espace-client/dossiers/${companyId}/etats/${view}?${new URLSearchParams({ fiscal_year_id: String(fyId), ...options })}`),
  downloadMyStatement: (companyId: number, view: string, fyId: number) =>
    downloadBlobFromUrl(`${API_BASE}/espace-client/dossiers/${companyId}/etats/${view}/pdf?fiscal_year_id=${fyId}`, `${view.toLowerCase()}.pdf`),
  sendClientDeposit: (companyId: number, data: { requestId?: number; category?: string; comment?: string; file?: File }) => {
    const fd = new FormData()
    if (data.requestId) fd.append('request_id', String(data.requestId))
    if (data.category) fd.append('category', data.category)
    if (data.comment) fd.append('comment', data.comment)
    if (data.file) fd.append('file', data.file)
    return request<any>(`/espace-client/dossiers/${companyId}/envois`, { method: 'POST', body: fd })
  },
  downloadMyFile: (companyId: number, kind: 'envois' | 'documents', id: number, filename: string) =>
    downloadBlobFromUrl(`${API_BASE}/espace-client/dossiers/${companyId}/${kind}/${id}/fichier`, filename),

  // Serveur MCP (connecteur assistants IA)
  getMcpInfo: () => request<any>('/mcp/info'),
  listMcpTokens: () => request<any[]>('/mcp/tokens'),
  createMcpToken: (data: { name: string; scopes: string[]; company_ids?: number[] | null; expires_in_days?: number | null }) =>
    request<any>('/mcp/tokens', { method: 'POST', body: JSON.stringify(data) }),
  revokeMcpToken: (tokenId: number) => request<any>(`/mcp/tokens/${tokenId}`, { method: 'DELETE' }),
  deleteMcpToken: (tokenId: number) => request<any>(`/mcp/tokens/${tokenId}?permanent=true`, { method: 'DELETE' }),
  getMcpDesktopClients: () => request<{ clients: any[]; dmg_binary_exists: boolean }>('/mcp/desktop-clients'),
  installMcpDesktopClient: (
    clientId: string,
    data: {
      install_mode: 'dmg' | 'local'
      token?: string | null
      scopes?: string[] | null
      company_ids?: number[] | null
      expires_in_days?: number | null
    }
  ) => request<any>(`/mcp/desktop-clients/${clientId}/install`, { method: 'POST', body: JSON.stringify(data) }),
  uninstallMcpDesktopClient: (clientId: string) =>
    request<any>(`/mcp/desktop-clients/${clientId}/install`, { method: 'DELETE' }),
  listMcpLogs: (limit = 50) => request<any[]>(`/mcp/logs?limit=${limit}`),

  // Users / Roles
  listUsers: () => request<any[]>('/users'),
  updateUser: (
    userId: number,
    data: { full_name?: string; role?: string; email?: string; avatar_url?: string }
  ) => request<any>(`/users/${userId}`, { method: 'PUT', body: JSON.stringify(data) }),
  createUser: (data: { full_name: string; role: string; email?: string; avatar_url?: string }) =>
    request<any>('/users', { method: 'POST', body: JSON.stringify(data) }),

  // Companies & Millesimes
  listCompanies: () => request<any[]>('/companies'),
  getCompanyDefaultsSummary: () => request<any>('/companies/defaults/summary'),
  getCompanyTemplateSummary: (companyId: number) => request<any>(`/companies/${companyId}/template-summary`),
  getCompanyProfile: (companyId: number) => request<any>(`/companies/${companyId}`),
  updateCompanyProfile: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}`, { method: 'PUT', body: JSON.stringify(data) }),
  createFiscalYear: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/fiscal-years`, { method: 'POST', body: JSON.stringify(data) }),
  setCompanyArchived: (companyId: number, archived: boolean) =>
    request<any>(`/companies/${companyId}/${archived ? 'archive' : 'unarchive'}`, { method: 'POST' }),
  deleteCompany: (companyId: number, confirmSiren: string, acceptRetention: boolean) =>
    request<any>(`/companies/${companyId}`, {
      method: 'DELETE',
      body: JSON.stringify({ confirm_siren: confirmSiren, accept_retention: acceptRetention }),
    }),
  createCompany: (data: any) => request<any>('/companies', { method: 'POST', body: JSON.stringify(data) }),

  // Accounting
  listAccounts: (companyId: number) => request<any[]>(`/companies/${companyId}/accounts`),
  createAccount: (companyId: number, data: { number: string; label: string; category?: string; tva_default_rate?: number }) =>
    request<any>(`/companies/${companyId}/accounts`, { method: 'POST', body: JSON.stringify(data) }),
  listJournals: (companyId: number) => request<any[]>(`/companies/${companyId}/journals`),
  createJournal: (companyId: number, data: { code: string; label: string; journal_type: string }) =>
    request<any>(`/companies/${companyId}/journals`, { method: 'POST', body: JSON.stringify(data) }),
  updateJournal: (companyId: number, code: string, data: { code: string; label: string; journal_type: string }) =>
    request<any>(`/companies/${companyId}/journals/${encodeURIComponent(code)}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteJournal: (companyId: number, code: string) =>
    request<any>(`/companies/${companyId}/journals/${encodeURIComponent(code)}`, { method: 'DELETE' }),
  getEntriesPage: (
    companyId: number,
    fyId: number,
    filters: { journal_code?: string; month?: string; status?: string; search?: string; limit?: number }
  ) => {
    const query = new URLSearchParams({ fiscal_year_id: String(fyId) })
    for (const [key, value] of Object.entries(filters)) if (value) query.set(key, String(value))
    return request<EntriesPage>(`/companies/${companyId}/entries/page?${query}`)
  },
  getUsualAccounts: (companyId: number, fyId: number) =>
    request<UsualAccounts>(`/companies/${companyId}/entries/usual-accounts?fiscal_year_id=${fyId}`),
  createEntry: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/entries`, { method: 'POST', body: JSON.stringify(data) }),
  getEntry: (companyId: number, entryId: number) => request<JournalEntry>(`/companies/${companyId}/entries/${entryId}`),
  updateEntry: (companyId: number, entryId: number, data: any) =>
    request<any>(`/companies/${companyId}/entries/${entryId}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteEntry: (companyId: number, entryId: number, version = '') =>
    request<any>(`/companies/${companyId}/entries/${entryId}?expected_version=${version}`, { method: 'DELETE' }),
  validateEntry: (companyId: number, entryId: number, version = '') =>
    request<any>(`/companies/${companyId}/entries/${entryId}/validate?expected_version=${version}`, { method: 'POST' }),
  extourneEntry: (companyId: number, entryId: number, extourneDate: string, validateImmediately = false) =>
    request<any>(`/companies/${companyId}/entries/${entryId}/extourne`, {
      method: 'POST',
      body: JSON.stringify({ extourne_date: extourneDate, validate_immediately: validateImmediately }),
    }),
  validateEntriesBatch: (companyId: number, entryIds: number[], versions: Record<number, string>) =>
    request<any>(`/companies/${companyId}/entries/validate-batch`, {
      method: 'POST',
      body: JSON.stringify({ entry_ids: entryIds, versions }),
    }),
  applyLettrage: (companyId: number, lineIds: number[], letterCode?: string) =>
    request<any>(`/companies/${companyId}/lettrage`, {
      method: 'POST',
      body: JSON.stringify({ line_ids: lineIds, letter_code: letterCode }),
    }),
  getTrialBalance: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/trial-balance?fiscal_year_id=${fyId}`),
  getGeneralLedger: (
    companyId: number,
    fyId: number,
    options: { account_prefix?: string; search?: string; unmatched_only?: boolean; rows_per_account?: number } = {}
  ) => {
    const query = new URLSearchParams({ fiscal_year_id: String(fyId) })
    for (const [key, value] of Object.entries(options)) if (value) query.set(key, String(value))
    return request<any[]>(`/companies/${companyId}/general-ledger?${query}`)
  },

  // Financial Statements, PDFs, FEC & Closing
  getStatements: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/financial-statements?fiscal_year_id=${fyId}`),
  downloadStatementPdf: (companyId: number, fyId: number, docType: string, filename?: string) =>
    downloadBlobFromUrl(
      `${API_BASE}/companies/${companyId}/statements/pdf/${docType}?fiscal_year_id=${fyId}`,
      filename || `${docType}-${companyId}-${fyId}.pdf`
    ),
  downloadFecFile: (
    companyId: number,
    fyId: number,
    includeDocuments = false,
    naming: 'piece_ref' | 'original' = 'piece_ref'
  ) =>
    downloadBlobFromUrl(
      `${API_BASE}/companies/${companyId}/fec/download?fiscal_year_id=${fyId}${
        includeDocuments ? `&include_documents=true&naming=${naming}` : ''
      }`,
      includeDocuments ? `FEC_documents_${companyId}_${fyId}.zip` : `FEC_${companyId}_${fyId}.txt`
    ),
  validateFec: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/fec/validate?fiscal_year_id=${fyId}`),
  getPreClose: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/fiscal-years/${fyId}/pre-close`),
  closeFiscalYear: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/fiscal-years/${fyId}/close`, { method: 'POST' }),
  allocateResult: (companyId: number, fyId: number, data: { assembly_date: string; dividendes_amount: number }) =>
    request<any>(`/companies/${companyId}/fiscal-years/${fyId}/allocate-result`, { method: 'POST', body: JSON.stringify(data) }),

  // Assets & 5 PDFs
  getAssetsFull: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/assets/full?fiscal_year_id=${fyId}`),
  createAsset: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/continuous/assets`, { method: 'POST', body: JSON.stringify(data) }),
  updateAsset: (companyId: number, assetId: number, data: any) =>
    request<any>(`/companies/${companyId}/assets/${assetId}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteAsset: (companyId: number, assetId: number, fyId?: number) =>
    request<any>(`/companies/${companyId}/assets/${assetId}${fyId ? `?fiscal_year_id=${fyId}` : ''}`, { method: 'DELETE' }),
  bookAssetDepreciations: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/assets/book-depreciations?fiscal_year_id=${fyId}`, { method: 'POST' }),
  disposeAsset: (companyId: number, assetId: number, data: any) =>
    request<any>(`/companies/${companyId}/assets/${assetId}/dispose`, { method: 'POST', body: JSON.stringify(data) }),
  downloadAssetPdf: async (companyId: number, fyId: number, reportType: string, filename?: string) => {
    const res = await fetch(`${API_BASE}/companies/${companyId}/assets/pdf/${reportType}?fiscal_year_id=${fyId}`, {
      headers: { 'X-ZL-Actor': currentActor.name, 'X-ZL-Role': currentActor.role },
    })
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(err.detail || `Erreur téléchargement PDF (${res.status})`)
    }
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename || `immo-${reportType}-${companyId}.pdf`
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  },
  downloadAssetImportTemplate: async (companyId: number) => {
    const res = await fetch(`${API_BASE}/companies/${companyId}/assets/import-template`)
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(err.detail || `Erreur téléchargement modèle CSV (${res.status})`)
    }
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = 'modele_immobilisations_zlcompta.csv'
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  },
  assetsFile: <T>(action: 'preview' | 'import', companyId: number, file: File, options: FileImportOptions) =>
    request<T>(`/companies/${companyId}/assets/${action}-file`, { method: 'POST', body: fileWithOptions(file, options) }),

  // Banking (Powens & EBICS jedeclare)
  getBankingState: (companyId: number, fyId: number, includeAllYears = false) =>
    request<any>(`/companies/${companyId}/banking/state?fiscal_year_id=${fyId}${includeAllYears ? '&include_all_years=true' : ''}`),
  createBankConnection: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/banking/connections`, { method: 'POST', body: JSON.stringify(data) }),
  updateBankConnection: (companyId: number, connId: number, data: any) =>
    request<any>(`/companies/${companyId}/banking/connections/${connId}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteBankConnection: (companyId: number, connId: number) =>
    request<any>(`/companies/${companyId}/banking/connections/${connId}`, { method: 'DELETE' }),
  getPowensWebviewUrl: (companyId: number, connId: number) =>
    request<{ webview_url: string; mode: string }>(`/companies/${companyId}/banking/connections/${connId}/powens-webview-url`),
  exchangePowensCode: (companyId: number, connId: number, code: string) =>
    request<any>(`/companies/${companyId}/banking/connections/${connId}/powens-exchange-code`, {
      method: 'POST',
      body: JSON.stringify({ code }),
    }),
  syncBankConnection: (companyId: number, connId: number) =>
    request<any>(`/companies/${companyId}/banking/connections/${connId}/sync`, { method: 'POST' }),
  unreconcileBankTx: (companyId: number, txId: number) =>
    request<any>(`/companies/${companyId}/banking/transactions/${txId}/unreconcile`, { method: 'POST' }),
  bankStatement: <T>(
    action: 'preview' | 'import', companyId: number, formatType: string, file: File, bankAccount = '512000', connectionId?: number, options: FileImportOptions = {}
  ) => {
    const connQ = connectionId ? `&connection_id=${connectionId}` : ''
    return request<T>(`/companies/${companyId}/banking/${action}-statement?format_type=${formatType}&bank_account=${encodeURIComponent(bankAccount)}${connQ}`, {
      method: 'POST',
      body: fileWithOptions(file, options),
    })
  },
  downloadBankReconciliationPdf: async (companyId: number, fyId: number) => {
    const res = await fetch(`${API_BASE}/companies/${companyId}/banking/reconciliation/pdf?fiscal_year_id=${fyId}`, {
      headers: { 'X-ZL-Actor': currentActor.name, 'X-ZL-Role': currentActor.role },
    })
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(err.detail || `Erreur téléchargement PDF (${res.status})`)
    }
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = `etat-rapprochement-bancaire-${companyId}.pdf`
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  },

  // EDI & Full Tax Forms
  getTva: (companyId: number, fyId: number, periodCode = '', exigibilite = 'DEBITS') =>
    request<any>(
      `/companies/${companyId}/edi/tva?fiscal_year_id=${fyId}&exigibilite=${exigibilite}` +
        (periodCode ? `&period_code=${encodeURIComponent(periodCode)}` : '')
    ),
  getTvaPdfUrl: (companyId: number, fyId: number, periodCode: string, exigibilite: string) =>
    `${API_BASE}/companies/${companyId}/edi/tva/pdf?${new URLSearchParams({ fiscal_year_id: String(fyId), period_code: periodCode, exigibilite })}`,
  getTaxForms: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/tax-forms?fiscal_year_id=${fyId}`),
  updateTaxAdjustments: (companyId: number, fyId: number, data: any) =>
    request<any>(`/companies/${companyId}/tax-forms/adjustments?fiscal_year_id=${fyId}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    }),
  generateEdi: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/edi/generate`, { method: 'POST', body: JSON.stringify(data) }),

  // Passerelle EDI-TDFC découplée (/api/edi/*)
  previewEdiLiasse: (data: {
    company_id: number
    fiscal_year_id: number
    millesime?: number
    regime?: string
    tax_system?: string
    sci_complete?: boolean
    zone_overrides?: Record<string, Record<string, number | string>>
  }) => request<any>('/edi/preview', { method: 'POST', body: JSON.stringify(data) }),
  validateEdiGateway: (data: {
    company_id?: number
    fiscal_year_id?: number
    millesime?: number
    regime?: string
    tax_system?: string
    sci_complete?: boolean
    zone_overrides?: Record<string, Record<string, number | string>>
    pivot?: any
    provider_mode?: string
  }) => request<any>('/edi/validate', { method: 'POST', body: JSON.stringify(data) }),
  submitEdiGateway: (data: {
    company_id: number
    fiscal_year_id?: number
    millesime?: number
    regime?: string
    tax_system?: string
    sci_complete?: boolean
    zone_overrides?: Record<string, Record<string, number | string>>
    pivot?: any
    provider_mode?: string
    simulate_outcome?: 'ACCEPTED' | 'REJECTED' | 'SUBMITTED'
  }) => request<any>('/edi/submit', { method: 'POST', body: JSON.stringify(data) }),
  listEdiGatewayTransmissions: (companyId: number) =>
    request<any[]>(`/edi/transmissions?company_id=${companyId}`),
  refreshEdiTransmissionStatus: (transmissionId: number) =>
    request<any>(`/edi/transmissions/${transmissionId}/status`),
  getEdiReceiptUrl: (transmissionId: number) =>
    `${API_BASE}/edi/transmissions/${transmissionId}/receipt`,

  // Module EDIFICAS (jedeclare.com / Net-Déclaration — EDI-TDFC & EDI-TVA)
  saveEdificasConfig: (data: any) =>
    request<any>('/edi-edificas/config', { method: 'PUT', body: JSON.stringify(data) }),
  validateEdificas: (data: {
    company_id: number
    fiscal_year_id: number
    flow_type: 'TDFC' | 'TVA'
    millesime?: number
    selected_forms?: string[]
    period_label?: string
  }) => request<any>('/edi-edificas/validate', { method: 'POST', body: JSON.stringify(data) }),
  buildEdificas: (data: {
    company_id: number
    fiscal_year_id: number
    flow_type: 'TDFC' | 'TVA'
    millesime?: number
    selected_forms?: string[]
    period_label?: string
    partner_override?: string
  }) => request<any>('/edi-edificas/build', { method: 'POST', body: JSON.stringify(data) }),
  sendEdificas: (data: {
    company_id: number
    fiscal_year_id: number
    flow_type: 'TDFC' | 'TVA'
    millesime?: number
    selected_forms?: string[]
    period_label?: string
    partner_override?: string
    transmission_id?: number
  }) => request<any>('/edi-edificas/send', { method: 'POST', body: JSON.stringify(data) }),
  listEdificasTransmissions: (companyId: number, flowType?: 'TDFC' | 'TVA') =>
    request<any[]>(
      `/edi-edificas/transmissions?company_id=${companyId}${flowType ? `&flow_type=${flowType}` : ''}`
    ),
  getEdificasDownloadUrl: (txId: number) => `${API_BASE}/edi-edificas/transmissions/${txId}/download`,
  syncEdificasAck: (txId: number, simulateOutcome?: 'ACS' | 'ARS') =>
    request<any>(`/edi-edificas/transmissions/${txId}/sync-ack`, {
      method: 'POST',
      body: JSON.stringify(simulateOutcome ? { simulate_outcome: simulateOutcome } : {}),
    }),
  verifyEdificasReturn: (file: File, transmissionId?: number) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<any>(
      `/edi-edificas/verify-return${transmissionId ? `?transmission_id=${transmissionId}` : ''}`,
      { method: 'POST', body: fd }
    )
  },
  getEdiZoneBreakdown: (params: {
    company_id: number
    fiscal_year_id: number
    form_code: string
    zone_code: string
    millesime?: number
    regime?: string
    tax_system?: string
  }) => {
    const qs = new URLSearchParams({
      company_id: String(params.company_id),
      fiscal_year_id: String(params.fiscal_year_id),
      form_code: params.form_code,
      zone_code: params.zone_code,
    })
    if (params.millesime) qs.set('millesime', String(params.millesime))
    if (params.regime) qs.set('regime', params.regime)
    if (params.tax_system) qs.set('tax_system', params.tax_system)
    return request<any>(`/edi/zone-breakdown?${qs.toString()}`)
  },
  saveEdiOverride: (data: {
    company_id: number
    fiscal_year_id: number
    millesime?: number
    form_code: string
    zone_code: string
    override_value: number | string
    reason: string
    regime?: string
    tax_system?: string
    sci_complete?: boolean
  }) => request<any>('/edi/overrides', { method: 'PUT', body: JSON.stringify(data) }),
  deleteEdiOverride: (params: {
    company_id: number
    fiscal_year_id: number
    form_code: string
    zone_code: string
    millesime?: number
    regime?: string
    tax_system?: string
    sci_complete?: boolean
  }) => {
    const qs = new URLSearchParams({
      company_id: String(params.company_id),
      fiscal_year_id: String(params.fiscal_year_id),
      form_code: params.form_code,
      zone_code: params.zone_code,
    })
    if (params.millesime) qs.set('millesime', String(params.millesime))
    if (params.regime) qs.set('regime', params.regime)
    if (params.tax_system) qs.set('tax_system', params.tax_system)
    if (params.sci_complete) qs.set('sci_complete', 'true')
    return request<any>(`/edi/overrides?${qs.toString()}`, { method: 'DELETE' })
  },

  // Plaquette & Formulaires CERFA + Mise à jour Millésimes
  getPlaquetteCatalog: (companyId: number, fyId: number, millesime?: number) =>
    request<any>(
      `/companies/${companyId}/plaquette/catalog?fiscal_year_id=${fyId}${millesime ? `&millesime=${millesime}` : ''}`
    ),
  getPlaquettePdfUrl: (
    companyId: number,
    fyId: number,
    codes: string[],
    disposition: 'inline' | 'attachment' = 'inline',
    millesime?: number
  ) =>
    `${API_BASE}/companies/${companyId}/plaquette/pdf?fiscal_year_id=${fyId}&codes=${encodeURIComponent(codes.join(','))}&disposition=${disposition}${millesime ? `&millesime=${millesime}` : ''}`,
  sendPlaquetteEdiTdfc: (companyId: number, fyId: number, selectedCodes: string[]) =>
    request<any>(`/companies/${companyId}/plaquette/send-edi-tdfc`, {
      method: 'POST',
      body: JSON.stringify({ fiscal_year_id: fyId, selected_codes: selectedCodes }),
    }),
  listMillesimesV2: () => request<any[]>('/millesimes'),
  cloneMillesime: (data: any) => request<any>('/millesimes/clone', { method: 'POST', body: JSON.stringify(data) }),
  updateMillesime: (year: number, data: any) =>
    request<any>(`/millesimes/${year}`, { method: 'PUT', body: JSON.stringify(data) }),
  importMillesimeFile: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<any>('/millesimes/import', { method: 'POST', body: fd })
  },
  getMillesimeExportUrl: (year: number) => `${API_BASE}/millesimes/${year}/export`,

  // Innovations
  getForensic: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/forensic?fiscal_year_id=${fyId}`),
  getPafChain: (companyId: number) => request<any>(`/companies/${companyId}/paf-chain`),
  getContinuous: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/continuous?fiscal_year_id=${fyId}`),
  runDepreciation: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/continuous/run-depreciation?fiscal_year_id=${fyId}`, { method: 'POST' }),
  createCutoff: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/continuous/cutoff`, { method: 'POST', body: JSON.stringify(data) }),
  // Veille réglementaire (fiscal, social, juridique, comptable, gestion, analytique)
  getVeilleSources: () => request<any>('/veille/sources'),
  getVeilleStatus: () => request<any>('/veille/status'),
  refreshVeille: (sources?: string[]) =>
    request<any>('/veille/refresh', { method: 'POST', body: JSON.stringify({ sources: sources || null }) }),
  toggleVeilleSource: (sourceId: string, enabled: boolean) =>
    request<any>(`/veille/sources/${sourceId}`, { method: 'PATCH', body: JSON.stringify({ enabled }) }),
  searchVeille: (params: { q?: string; domaine?: string; depuis_jours?: number; limite?: number }) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    return request<any>(`/veille/articles?${qs.toString()}`)
  },
  getCarbonCare: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/carbon-care?fiscal_year_id=${fyId}`),
  addCareItem: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/carbon-care/items`, { method: 'POST', body: JSON.stringify(data) }),
  listFacturX: (companyId: number) => request<any[]>(`/companies/${companyId}/facturx`),
  createFacturX: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/facturx`, { method: 'POST', body: JSON.stringify(data) }),
  importFacturXXml: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/facturx/import-xml`, { method: 'POST', body: JSON.stringify(data) }),
  importFacturXPdf: (companyId: number, fyId: number, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<any>(`/companies/${companyId}/facturx/import-pdf?fiscal_year_id=${fyId}`, {
      method: 'POST',
      body: fd,
    })
  },
  getFacturXPdfUrl: (companyId: number, invoiceId: number) =>
    `${API_BASE}/companies/${companyId}/facturx/${invoiceId}/pdf`,
  updateFacturXStatus: (companyId: number, invoiceId: number, status: string) =>
    request<any>(`/companies/${companyId}/facturx/${invoiceId}/status?status=${status}`, { method: 'PATCH' }),

  // === ZLCompta v3 Suite ===
  getRevision: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/revision?fiscal_year_id=${fyId}`),
  patchRevisionCycle: (companyId: number, cycleId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/revision/cycles/${cycleId}`, { method: 'PATCH', body: JSON.stringify(data) }),
  getAccountWorkpaper: (companyId: number, fyId: number, accountNum: string, compAuxNum?: string | null) =>
    request<any>(
      `/companies/${companyId}/v3/revision/accounts/${accountNum}?fiscal_year_id=${fyId}${compAuxNum ? `&comp_aux_num=${encodeURIComponent(compAuxNum)}` : ''}`
    ),
  patchAccountRevision: (companyId: number, fyId: number, accountNum: string, data: any, compAuxNum?: string | null) =>
    request<any>(
      `/companies/${companyId}/v3/revision/accounts/${accountNum}?fiscal_year_id=${fyId}${compAuxNum ? `&comp_aux_num=${encodeURIComponent(compAuxNum)}` : ''}`,
      {
        method: 'PATCH',
        body: JSON.stringify(data),
      }
    ),
  toggleLinePointage: (companyId: number, lineId: number) =>
    request<any>(`/companies/${companyId}/v3/revision/lines/${lineId}/toggle-point`, { method: 'POST' }),
  pointAllAccountLines: (companyId: number, fyId: number, accountNum: string, pointed = true, compAuxNum?: string | null) =>
    request<any>(
      `/companies/${companyId}/v3/revision/accounts/${accountNum}/point-all?fiscal_year_id=${fyId}&pointed=${pointed}${compAuxNum ? `&comp_aux_num=${encodeURIComponent(compAuxNum)}` : ''}`,
      {
        method: 'POST',
      }
    ),
  reclassifyLine: (companyId: number, lineId: number, newAccountNum: string) =>
    request<any>(`/companies/${companyId}/v3/revision/lines/${lineId}/reclassify`, {
      method: 'POST',
      body: JSON.stringify({ new_account_num: newAccountNum }),
    }),
  postRevisionOd: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/revision/od`, { method: 'POST', body: JSON.stringify(data) }),
  generateTvaOd: (
    companyId: number,
    data: {
      fiscal_year_id: number
      mode: 'CA3' | 'REGULARISATION'
      period_label?: string
      od_date?: string
      period_code?: string
      round_to_euro?: boolean
    }
  ) =>
    request<any>(`/companies/${companyId}/v3/revision/tva/generate-od`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),
  downloadRevisionCyclePdf: async (companyId: number, fyId: number, cycleCode: string, filename?: string): Promise<void> => {
    const res = await fetch(`${API_BASE}/companies/${companyId}/v3/revision/cycles/${cycleCode}/pdf?fiscal_year_id=${fyId}`, {
      headers: {
        'X-ZL-Actor': currentActor.name,
        'X-ZL-Role': currentActor.role,
      },
    })
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(err.detail || `Erreur téléchargement PDF Cycle ${cycleCode} (${res.status})`)
    }
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename || `cycle-${cycleCode}-revision-${companyId}-${fyId}.pdf`
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  },
  bookLoanInstallment: (companyId: number, loanId: number, fyId: number, installmentNum: number) =>
    request<any>(`/companies/${companyId}/v3/loans/${loanId}/book-installment?fiscal_year_id=${fyId}&installment_num=${installmentNum}`, {
      method: 'POST',
    }),
  markDocPaid: (companyId: number, docId: number) =>
    request<any>(`/companies/${companyId}/v3/crm/documents/${docId}/pay`, { method: 'PATCH' }),
  getConsolidation: (millesime: number, intercompanyElim: number) =>
    request<any>(`/v3/consolidation?millesime=${millesime}&intercompany_elim=${intercompanyElim}`),
  payrollFile: <T>(action: 'preview' | 'import', companyId: number, fyId: number, file: File, options: PayrollFileOptions) =>
    request<T>(`/companies/${companyId}/v3/payroll-file/${action}?fiscal_year_id=${fyId}`, { method: 'POST', body: fileWithOptions(file, options) }),
  previewFec: (
    file: File,
    options?: {
      thirdPartyMode?: 'AUTO_NORMALIZE' | 'COLLECTIVE_ONLY' | 'KEEP_RAW'
      supplierRoots?: string
      clientRoots?: string
      targetSupplierPrefix?: string
      targetClientPrefix?: string
    }
  ) => {
    const fd = new FormData()
    fd.append('file', file)
    if (options?.thirdPartyMode) fd.append('third_party_mode', options.thirdPartyMode)
    if (options?.supplierRoots !== undefined) fd.append('supplier_roots', options.supplierRoots)
    if (options?.clientRoots !== undefined) fd.append('client_roots', options.clientRoots)
    if (options?.targetSupplierPrefix !== undefined) fd.append('target_supplier_prefix', options.targetSupplierPrefix)
    if (options?.targetClientPrefix !== undefined) fd.append('target_client_prefix', options.targetClientPrefix)
    return request<any>('/companies/fec-preview', { method: 'POST', body: fd })
  },
  repriseDossierFec: (params: {
    fecFile: File
    documents?: File[]
    attachDocuments?: boolean
    reuseExistingCompany?: boolean
    keepValidated?: boolean
    thirdPartyMode?: 'AUTO_NORMALIZE' | 'COLLECTIVE_ONLY' | 'KEEP_RAW'
    supplierRoots?: string
    clientRoots?: string
    targetSupplierPrefix?: string
    targetClientPrefix?: string
    siren?: string
    name?: string
    legalForm?: string
    taxRegime?: string
    taxSystem?: string
    tvaRegime?: string
    address?: string
    postalCode?: string
    city?: string
    apeCode?: string
    directorName?: string
  }) => {
    const fd = new FormData()
    fd.append('fec_file', params.fecFile)
    fd.append('attach_documents', String(params.attachDocuments ?? true))
    fd.append('reuse_existing_company', String(params.reuseExistingCompany ?? false))
    fd.append('keep_validated', String(params.keepValidated ?? false))
    if (params.thirdPartyMode) fd.append('third_party_mode', params.thirdPartyMode)
    if (params.supplierRoots !== undefined) fd.append('supplier_roots', params.supplierRoots)
    if (params.clientRoots !== undefined) fd.append('client_roots', params.clientRoots)
    if (params.targetSupplierPrefix !== undefined) fd.append('target_supplier_prefix', params.targetSupplierPrefix)
    if (params.targetClientPrefix !== undefined) fd.append('target_client_prefix', params.targetClientPrefix)
    if (params.siren) fd.append('siren', params.siren)
    if (params.name) fd.append('name', params.name)
    if (params.legalForm) fd.append('legal_form', params.legalForm)
    if (params.taxRegime) fd.append('tax_regime', params.taxRegime)
    if (params.taxSystem) fd.append('tax_system', params.taxSystem)
    if (params.tvaRegime) fd.append('tva_regime', params.tvaRegime)
    if (params.address) fd.append('address', params.address)
    if (params.postalCode) fd.append('postal_code', params.postalCode)
    if (params.city) fd.append('city', params.city)
    if (params.apeCode) fd.append('ape_code', params.apeCode)
    if (params.directorName) fd.append('director_name', params.directorName)
    for (const doc of params.documents || []) {
      fd.append('documents', doc)
    }
    return request<any>('/companies/reprise-fec', { method: 'POST', body: fd })
  },
  importFec: (
    companyId: number,
    fyId: number,
    file: File,
    options?: {
      attachDocuments?: boolean
      documents?: File[]
      thirdPartyMode?: 'AUTO_NORMALIZE' | 'COLLECTIVE_ONLY' | 'KEEP_RAW'
      supplierRoots?: string
      clientRoots?: string
      targetSupplierPrefix?: string
      targetClientPrefix?: string
      keepValidated?: boolean
    }
  ) => {
    const fd = new FormData()
    fd.append('file', file)
    const attach = Boolean(options?.attachDocuments && options?.documents && options.documents.length > 0)
    fd.append('attach_documents', String(attach))
    fd.append('keep_validated', String(options?.keepValidated ?? false))
    if (options?.thirdPartyMode) fd.append('third_party_mode', options.thirdPartyMode)
    if (options?.supplierRoots !== undefined) fd.append('supplier_roots', options.supplierRoots)
    if (options?.clientRoots !== undefined) fd.append('client_roots', options.clientRoots)
    if (options?.targetSupplierPrefix !== undefined) fd.append('target_supplier_prefix', options.targetSupplierPrefix)
    if (options?.targetClientPrefix !== undefined) fd.append('target_client_prefix', options.targetClientPrefix)
    if (attach && options?.documents) {
      for (const doc of options.documents) {
        fd.append('documents', doc)
      }
    }
    return request<any>(`/companies/${companyId}/v3/import-fec?fiscal_year_id=${fyId}`, { method: 'POST', body: fd })
  },
  autoLettrage: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/auto-lettrage?fiscal_year_id=${fyId}`, { method: 'POST' }),

  listGed: (companyId: number, folder?: string, fiscalYearId?: number) => {
    const qs = new URLSearchParams()
    if (folder) qs.set('folder', folder)
    if (fiscalYearId) qs.set('fiscal_year_id', String(fiscalYearId))
    const s = qs.toString()
    return request<any[]>(`/companies/${companyId}/v3/ged${s ? `?${s}` : ''}`)
  },
  reOcrGedDocument: (companyId: number, docId: number) =>
    request<any>(`/companies/${companyId}/v3/ged/${docId}/re-ocr`, { method: 'POST' }),
  uploadGed: (companyId: number, fyId: number, folder: string, category: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<any>(`/companies/${companyId}/v3/ged/upload?fiscal_year_id=${fyId}&folder=${folder}&category=${category}`, {
      method: 'POST',
      body: fd,
    })
  },
  uploadGedBatch: (companyId: number, fyId: number, folder: string, category: string, files: File[]) => {
    const fd = new FormData()
    for (const f of files) fd.append('files', f)
    return request<any>(`/companies/${companyId}/v3/ged/upload-batch?fiscal_year_id=${fyId}&folder=${folder}&category=${category}`, {
      method: 'POST',
      body: fd,
    })
  },
  bookGedBatch: (companyId: number, data: { fiscal_year_id: number; items: any[] }) =>
    request<any>(`/companies/${companyId}/v3/ged/book-batch`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),
  listSupplierOcrRules: (companyId: number) =>
    request<any[]>(`/companies/${companyId}/v3/ged/supplier-rules`),
  upsertSupplierOcrRule: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/ged/supplier-rules`, {
      method: 'PUT',
      body: JSON.stringify(data),
    }),
  deleteSupplierOcrRule: (companyId: number, ruleId: number) =>
    request<any>(`/companies/${companyId}/v3/ged/supplier-rules/${ruleId}`, {
      method: 'DELETE',
    }),
  updateGedDoc: (companyId: number, docId: number, data: { category?: string; folder?: string; status?: string; ocr_data?: any }) =>
    request<any>(`/companies/${companyId}/v3/ged/${docId}`, {
      method: 'PATCH',
      body: JSON.stringify(data),
    }),
  attachGedDoc: (companyId: number, docId: number, entryId: number) =>
    request<any>(`/companies/${companyId}/v3/ged/${docId}/attach`, {
      method: 'POST',
      body: JSON.stringify({ entry_id: entryId }),
    }),
  detachGedDoc: (companyId: number, docId: number) =>
    request<any>(`/companies/${companyId}/v3/ged/${docId}/detach`, { method: 'POST' }),
  deleteGedDoc: (companyId: number, docId: number) =>
    request<any>(`/companies/${companyId}/v3/ged/${docId}`, { method: 'DELETE' }),
  autoMatchGed: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/ged/auto-match?fiscal_year_id=${fyId}`, { method: 'POST' }),
  getGedFileUrl: (companyId: number, docId: number) => `${API_BASE}/companies/${companyId}/v3/ged/${docId}/file`,
  getGedPreviewInfo: (companyId: number, docId: number) =>
    request<{ kind: string; page_count: number; pages: string[]; filename: string; mime_type: string }>(
      `/companies/${companyId}/v3/ged/${docId}/preview-info`
    ),
  getGedPreviewPageUrl: (companyId: number, docId: number, pageNum: number) =>
    `${API_BASE}/companies/${companyId}/v3/ged/${docId}/preview-page/${pageNum}`,
  resolveGedDuplicate: (companyId: number, docId: number, decision: 'KEEP' | 'DELETE', detachIfLinked = false) =>
    request<any>(`/companies/${companyId}/v3/ged/${docId}/duplicate-decision`, {
      method: 'POST',
      body: JSON.stringify({ decision, detach_if_linked: detachIfLinked }),
    }),
  auditGedDirections: (companyId: number) =>
    request<any>(`/companies/${companyId}/v3/ged/direction-audit`),
  fixGedDirections: (companyId: number, docIds?: number[]) =>
    request<any>(`/companies/${companyId}/v3/ged/fix-directions`, {
      method: 'POST',
      body: JSON.stringify({ doc_ids: docIds || null }),
    }),

  getLoans: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/loans?fiscal_year_id=${fyId}`),
  createLoan: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/loans`, { method: 'POST', body: JSON.stringify(data) }),
  updateLoan: (companyId: number, loanId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/loans/${loanId}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteLoan: (companyId: number, loanId: number) =>
    request<any>(`/companies/${companyId}/v3/loans/${loanId}`, { method: 'DELETE' }),
  bookLoanIcne: (companyId: number, loanId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/loans/${loanId}/book-icne?fiscal_year_id=${fyId}`, { method: 'POST' }),
  parseLoanFile: (companyId: number, file: File, fyId?: number) => {
    const fd = new FormData()
    fd.append('file', file)
    if (fyId) fd.append('fiscal_year_id', String(fyId))
    return request<any>(`/companies/${companyId}/v3/loans/parse-file`, { method: 'POST', body: fd })
  },
  getLoanImportTemplateUrl: (companyId: number) => `${API_BASE}/companies/${companyId}/v3/loans/import-template`,
  getLeasings: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/leasings?fiscal_year_id=${fyId}`),
  createLeasing: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/leasings`, { method: 'POST', body: JSON.stringify(data) }),
  updateLeasing: (companyId: number, contractId: number, data: any, fyId?: number) =>
    request<any>(
      `/companies/${companyId}/v3/leasings/${contractId}${fyId ? `?fiscal_year_id=${fyId}` : ''}`,
      { method: 'PUT', body: JSON.stringify(data) }
    ),
  deleteLeasing: (companyId: number, contractId: number) =>
    request<any>(`/companies/${companyId}/v3/leasings/${contractId}`, { method: 'DELETE' }),
  bookLeasingRent: (companyId: number, contractId: number, fyId: number, installmentNum: number) =>
    request<any>(
      `/companies/${companyId}/v3/leasings/${contractId}/book-rent?fiscal_year_id=${fyId}&installment_num=${installmentNum}`,
      { method: 'POST' }
    ),
  parseLeasingFile: (companyId: number, file: File, fyId?: number) => {
    const fd = new FormData()
    fd.append('file', file)
    if (fyId) fd.append('fiscal_year_id', String(fyId))
    return request<any>(`/companies/${companyId}/v3/leasings/parse-file`, { method: 'POST', body: fd })
  },
  getLeasingImportTemplateUrl: (companyId: number) => `${API_BASE}/companies/${companyId}/v3/leasings/import-template`,
  getFecPostImportSuggestions: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/fec-post-import-suggestions?fiscal_year_id=${fyId}`),
  applyFecPostImportSuggestions: (companyId: number, data: { assets?: any[]; loans?: any[]; leasings?: any[] }) =>
    request<any>(`/companies/${companyId}/v3/fec-post-import-apply`, { method: 'POST', body: JSON.stringify(data) }),
  getAnalytics: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/analytics?fiscal_year_id=${fyId}`),
  addAnalyticAlloc: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/analytics/allocations`, { method: 'POST', body: JSON.stringify(data) }),
  addBudget: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/analytics/budgets`, { method: 'POST', body: JSON.stringify(data) }),

  getTaxOffices: (companyId: number, postalCode: string) =>
    request<TaxOfficeDirectory>(`/companies/${companyId}/tax-offices?postal_code=${encodeURIComponent(postalCode)}`),

  inseeLookup: async (q: string) => {
    const clean = (q || '').trim()
    const digits = clean.replace(/\D/g, '')
    const siren9 = digits.length >= 9 ? digits.slice(0, 9) : ''
    const queryParam = siren9 || clean
    const computedTva =
      siren9.length === 9
        ? `FR${String((12 + 3 * (Number(siren9) % 97)) % 97).padStart(2, '0')}${siren9}`
        : ''

    const mapLegalForm = (njRaw: string): string => {
      const nj = String(njRaw || '').trim()
      const njMap: Record<string, string> = {
        '5710': 'SAS',
        '5720': 'SASU',
        '5499': 'SARL',
        '5498': 'EURL',
        '5485': 'SELARL',
        '5495': 'SARL',
        '6540': 'SCI',
        '6541': 'SCI',
        '6542': 'SCI',
        '6543': 'SCI',
        '6544': 'SCI',
        '1000': 'EI',
        '5505': 'SA',
        '5510': 'SA',
        '5599': 'SA',
        '5202': 'SNC',
        '9210': 'ASSOCIATION',
        '9220': 'ASSOCIATION',
        '9221': 'ASSOCIATION',
        '9222': 'ASSOCIATION',
        '9230': 'ASSOCIATION',
        '9240': 'ASSOCIATION',
        '9260': 'ASSOCIATION',
      }
      if (njMap[nj]) return njMap[nj]
      if (nj.startsWith('92')) return 'ASSOCIATION'
      if (nj.startsWith('654')) return 'SCI'
      if (nj.startsWith('57')) return 'SAS'
      if (nj.startsWith('54')) return 'SARL'
      if (nj.startsWith('1')) return 'EI'
      return 'SAS'
    }

    const titleCaseFr = (raw: string): string =>
      raw
        ? raw
            .toLowerCase()
            .replace(/(^|[\s-])([a-zà-öø-ÿ])/g, (_, sep, ch) => `${sep}${ch.toUpperCase()}`)
        : ''

    // 1. Appel direct navigateur -> API officielle DINUM/INSEE/RNE (instantané, CORS ouvert, gratuit, sans clé)
    let directGot200Empty = false
    try {
      const gouvRes = await fetch(
        `https://recherche-entreprises.api.gouv.fr/search?q=${encodeURIComponent(queryParam)}&per_page=5`,
        { headers: { Accept: 'application/json' } }
      )
      if (gouvRes.ok) {
        const payload = await gouvRes.json()
        const results: any[] = payload?.results || []
        if (results.length > 0) {
          const ent = (siren9 ? results.find((e) => String(e?.siren || '').trim() === siren9) : null) || results[0]
          const siege = ent?.siege || {}
          const siren = String(ent?.siren || siren9 || '').trim()
          const nom = String(ent?.nom_complet || ent?.nom_raison_sociale || '').trim()
          const legalForm = mapLegalForm(String(ent?.nature_juridique || ''))
          const apeRaw = String(siege.activite_principale || ent.activite_principale || '').trim()
          const apeCode = apeRaw.replace(/\./g, '')
          const postalCode = String(siege.code_postal || '').trim()
          const city = titleCaseFr(String(siege.libelle_commune || '').trim())
          const geoAddr =
            String(siege.geo_adresse || siege.adresse || '').trim() ||
            [siege.numero_voie, siege.type_voie, siege.libelle_voie].filter(Boolean).join(' ').trim()

          let directorName = ''
          const dirs: any[] = Array.isArray(ent?.dirigeants) ? ent.dirigeants : []
          if (dirs.length > 0) {
            const d0 = dirs[0] || {}
            if (d0.type_dirigeant === 'personne morale' && d0.denomination) {
              directorName = String(d0.denomination).trim()
            } else {
              const prenoms = String(d0.prenoms || '').trim()
              const nomDir = String(d0.nom || '').trim().toUpperCase()
              directorName = `${prenoms} ${nomDir}`.trim()
            }
          }

          const tvaKey = siren.length === 9 && /^\d+$/.test(siren) ? (12 + 3 * (Number(siren) % 97)) % 97 : null
          const tvaIntracom = tvaKey !== null ? `FR${String(tvaKey).padStart(2, '0')}${siren}` : ''
          const cat = String(ent?.categorie_entreprise || '').toUpperCase()
          const isSci = legalForm === 'SCI'
          const isEi = legalForm === 'EI'
          const isAsso = legalForm === 'ASSOCIATION'
          const taxRegime = isSci
            ? 'SCI'
            : isEi
              ? 'BNC'
              : cat === 'PME' && (legalForm === 'EURL' || legalForm === 'SARL')
                ? 'REEL_SIMPLIFIE'
                : 'REEL_NORMAL'
          const taxSystem = isSci || isEi ? 'IR' : 'IS'
          const tvaRegime =
            isSci || isAsso ? 'FRANCHISE' : isEi || taxRegime === 'REEL_SIMPLIFIE' ? 'CA12' : 'CA3_MENSUEL'

          return {
            found: true,
            source: 'API_INSEE_GOUV_DIRECT',
            name: nom,
            siren,
            siret: String(siege.siret || '').trim(),
            tva_intracom: tvaIntracom,
            legal_form: legalForm,
            ape_code: apeCode,
            activity_description: apeRaw ? `Code NAF/APE ${apeRaw}` : '',
            address: geoAddr,
            postal_code: postalCode,
            city,
            rcs_city: city,
            director_name: directorName,
            creation_date: String(ent?.date_creation || '').trim() || null,
            etat_administratif: String(ent?.etat_administratif || 'A').toUpperCase(),
            tax_regime: taxRegime,
            tax_system: taxSystem,
            tva_regime: tvaRegime,
          }
        }
        directGot200Empty = true
      }
    } catch {
      // poursuit vers secours data.economie.gouv.fr + backend
    }

    // 2. Secours direct navigateur -> Base Sirene v3 Ministère de l'Économie (CORS ouvert, sans clé)
    if (siren9) {
      try {
        const whereClause = encodeURIComponent(`siren="${siren9}" AND etablissementsiege="true"`)
        const ecoRes = await fetch(
          `https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/base-sirene-v3-ss/records?where=${whereClause}&limit=1`,
          { headers: { Accept: 'application/json' } }
        )
        if (ecoRes.ok) {
          const ecoData = await ecoRes.json()
          const rec = (ecoData?.results || [])[0]
          if (rec) {
            const nom = String(
              rec.denominationunitelegale ||
                `${rec.prenom1unitelegale || ''} ${rec.nomunitelegale || ''}`.trim()
            ).trim()
            const legalForm = mapLegalForm(String(rec.categoriejuridiqueunitelegale || ''))
            const apeRaw = String(rec.activiteprincipaleetablissement || rec.activiteprincipaleunitelegale || '').trim()
            const cp = String(rec.codepostaletablissement || '').trim()
            const city = titleCaseFr(String(rec.libellecommuneetablissement || '').trim())
            const street = [
              rec.numerovoieetablissement,
              rec.typevoieetablissement,
              rec.libellevoieetablissement,
            ]
              .filter(Boolean)
              .join(' ')
              .trim()
            const addr = [street, `${cp} ${city}`.trim()].filter(Boolean).join(', ')
            const isSci = legalForm === 'SCI'
            const isEi = legalForm === 'EI'
            const isAsso = legalForm === 'ASSOCIATION'
            return {
              found: true,
              source: 'API_ECONOMIE_GOUV_DIRECT',
              name: nom,
              siren: siren9,
              siret: String(rec.siret || '').trim(),
              tva_intracom: computedTva,
              legal_form: legalForm,
              ape_code: apeRaw.replace(/\./g, ''),
              activity_description: apeRaw ? `Code NAF/APE ${apeRaw}` : '',
              address: addr,
              postal_code: cp,
              city,
              rcs_city: city,
              director_name: '',
              creation_date: String(rec.datecreationunitelegale || '').trim() || null,
              etat_administratif: String(rec.etatadministratifunitelegale || 'A').toUpperCase(),
              tax_regime: isSci ? 'SCI' : isEi ? 'BNC' : 'REEL_NORMAL',
              tax_system: isSci || isEi ? 'IR' : 'IS',
              tva_regime: isSci || isAsso ? 'FRANCHISE' : isEi ? 'CA12' : 'CA3_MENSUEL',
            }
          }
        }
      } catch {
        // poursuit vers backend
      }
    }

    // 3. Repli backend local ZLCompta (utile si un proxy d'entreprise filtre le navigateur)
    try {
      const backendRes = await request<any>(`/v3/insee/lookup?q=${encodeURIComponent(queryParam)}`)
      if (backendRes?.found) return backendRes
      if (!directGot200Empty && backendRes) return backendRes
    } catch {
      // ignore
    }

    return {
      found: false,
      source: directGot200Empty ? 'NOT_FOUND' : 'OFFLINE',
      siren: siren9,
      tva_intracom: computedTva,
      error: directGot200Empty
        ? `Aucune entreprise officielle trouvée dans la base INSEE / RNE pour « ${queryParam} ».`
        : "Impossible de joindre l'annuaire officiel INSEE / RNE (vérifiez votre connexion internet).",
    }
  },
  getCrm: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/crm?fiscal_year_id=${fyId}`),
  getThirdPartyDetail: (companyId: number, partyId: number, fyId?: number) =>
    request<any>(
      `/companies/${companyId}/v3/crm/third-parties/${partyId}${fyId ? `?fiscal_year_id=${fyId}` : ''}`
    ),
  updateThirdParty: (companyId: number, partyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/crm/third-parties/${partyId}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    }),
  deleteThirdParty: (companyId: number, partyId: number) =>
    request<any>(`/companies/${companyId}/v3/crm/third-parties/${partyId}`, {
      method: 'DELETE',
    }),
  // Liaison avec ACD (i-Suite Expert)
  getAcdConnection: () => request<AcdConnection>('/acd/connection'),
  saveAcdConnection: (data: { api_url: string; auth_mode: string; login: string; secret: string }) =>
    request<AcdConnection>('/acd/connection', { method: 'PUT', body: JSON.stringify(data) }),
  deleteAcdConnection: () => request<AcdConnection>('/acd/connection', { method: 'DELETE' }),
  listAcdDossiers: () => request<AcdDossier[]>('/acd/dossiers'),
  getAcdState: (companyId: number) => request<AcdState>(`/companies/${companyId}/acd`),
  linkAcdDossier: (companyId: number, code: string, confirmed: boolean) =>
    request<AcdState>(`/companies/${companyId}/acd/link`, { method: 'PUT', body: JSON.stringify({ code, confirmed }) }),
  unlinkAcdDossier: (companyId: number) => request<AcdState>(`/companies/${companyId}/acd/link`, { method: 'DELETE' }),
  saveAcdMappings: (companyId: number, items: AcdMapping[]) =>
    request<AcdState>(`/companies/${companyId}/acd/mappings`, { method: 'PUT', body: JSON.stringify(items) }),
  createAcdParty: (companyId: number, data: { kind: AcdKind; zl_code: string; code: string; label: string }) =>
    request<AcdState>(`/companies/${companyId}/acd/parties`, { method: 'POST', body: JSON.stringify(data) }),
  compareAcd: (companyId: number, fyId: number) =>
    request<AcdComparison>(`/companies/${companyId}/acd/compare`, { method: 'POST', body: JSON.stringify({ fiscal_year_id: fyId }) }),
  sendToAcd: (companyId: number, fyId: number, entryIds: number[], withDocuments: boolean) =>
    request<AcdSendResult>(`/companies/${companyId}/acd/send`, {
      method: 'POST',
      body: JSON.stringify({ fiscal_year_id: fyId, entry_ids: entryIds, with_documents: withDocuments }),
    }),
  receiveFromAcd: (companyId: number, fyId: number, keys: string[]) =>
    request<{ received: number; refused: { journal: string; num: string; message: string }[]; accounts_79_remapped: number }>(
      `/companies/${companyId}/acd/receive`,
      { method: 'POST', body: JSON.stringify({ fiscal_year_id: fyId, keys }) }
    ),
  // Virements fournisseurs (fichier SEPA)
  getPayments: (companyId: number) => request<PaymentsOverview>(`/companies/${companyId}/payments`),
  saveSupplierIban: (companyId: number, data: { code: string; name: string; iban: string; bic: string }) =>
    request<PaymentsOverview>(`/companies/${companyId}/payments/suppliers`, { method: 'PUT', body: JSON.stringify(data) }),
  createPaymentBatch: (
    companyId: number,
    data: {
      debtor_iban: string
      execution_date: string
      file_format: string
      confirmed: boolean
      items: { entry_id: number; account_num: string; supplier_code: string; iban: string; amount: number }[]
    }
  ) => request<{ id: number; message_id: string; count: number; total: number }>(`/companies/${companyId}/payments/batches`, { method: 'POST', body: JSON.stringify(data) }),
  downloadPaymentFile: (companyId: number, batchId: number) =>
    downloadBlobFromUrl(`${API_BASE}/companies/${companyId}/payments/batches/${batchId}/file`, 'virements.xml'),
  cancelPayments: (companyId: number, batchId: number, orderId?: number) =>
    request<PaymentsOverview>(`/companies/${companyId}/payments/batches/${batchId}/cancel${orderId ? `?order_id=${orderId}` : ''}`, { method: 'POST' }),
  createThirdParty: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/crm/third-parties`, { method: 'POST', body: JSON.stringify(data) }),
  createCommercialDoc: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/crm/documents`, { method: 'POST', body: JSON.stringify(data) }),
  convertQuote: (companyId: number, docId: number, exemptionReason = '') =>
    request<any>(
      `/companies/${companyId}/v3/crm/documents/${docId}/convert?tva_exemption_reason=${encodeURIComponent(exemptionReason)}`,
      { method: 'POST' },
    ),
  createDepositInvoice: (companyId: number, docId: number, data: { percent?: number; amount_ht?: number; tva_exemption_reason?: string }) =>
    request<any>(`/companies/${companyId}/v3/crm/documents/${docId}/deposit`, { method: 'POST', body: JSON.stringify(data) }),
  listSubscriptions: (companyId: number) => request<Subscription[]>(`/companies/${companyId}/subscriptions`),
  saveSubscription: (companyId: number, data: any, id?: number) =>
    request<any>(`/companies/${companyId}/subscriptions${id ? `/${id}` : ''}`, { method: id ? 'PUT' : 'POST', body: JSON.stringify(data) }),
  issueSubscriptions: (companyId: number, ids?: number[]) =>
    request<{ invoices: { doc_number: string }[]; errors: { label: string; detail: string }[] }>(`/companies/${companyId}/subscriptions/issue`, {
      method: 'POST',
      body: JSON.stringify({ subscription_ids: ids ?? null }),
    }),
  setSubscriptionSuspended: (companyId: number, id: number, suspended: boolean) =>
    request<any>(`/companies/${companyId}/subscriptions/${id}/${suspended ? 'suspend' : 'resume'}`, { method: 'POST' }),
  deleteSubscription: (companyId: number, id: number) => request<any>(`/companies/${companyId}/subscriptions/${id}`, { method: 'DELETE' }),
  createCreditNote: (companyId: number, docId: number) =>
    request<any>(`/companies/${companyId}/v3/crm/documents/${docId}/credit-note`, { method: 'POST' }),
  remindDoc: (companyId: number, docId: number) =>
    request<any>(`/companies/${companyId}/v3/crm/documents/${docId}/remind`, { method: 'POST' }),

  getGovernance: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/governance?fiscal_year_id=${fyId}`),
  addExpense: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/expenses`, { method: 'POST', body: JSON.stringify(data) }),
  deleteExpense: (companyId: number, repId: number) =>
    request<any>(`/companies/${companyId}/v3/expenses/${repId}`, { method: 'DELETE' }),
  bookExpense: (companyId: number, repId: number) =>
    request<any>(`/companies/${companyId}/v3/expenses/${repId}/book`, { method: 'POST' }),
  addFx: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/fx`, { method: 'POST', body: JSON.stringify(data) }),
  deleteFxOp: (companyId: number, opId: number) =>
    request<any>(`/companies/${companyId}/v3/fx/${opId}`, { method: 'DELETE' }),
  bookFxConversion: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/fx/book-conversion?fiscal_year_id=${fyId}`, { method: 'POST' }),
  updateLab: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/lab`, { method: 'PUT', body: JSON.stringify(data) }),
  downloadLabPdf: (companyId: number, filename?: string) =>
    downloadBlobFromUrl(
      `${API_BASE}/companies/${companyId}/v3/lab/pdf`,
      filename || `fiche-lab-kyc-${companyId}.pdf`
    ),

  // Système, Production & Sauvegardes
  getSystemInfo: () => request<any>('/system/info'),
  getDossiersStorage: () => request<any>('/system/dossiers/storage'),
  migrateDossiersStorage: () => request<any>('/system/dossiers/migrate-storage', { method: 'POST' }),
  getDataCheckup: () => request<DataCheckupReport>('/system/data-checkup'),
  cleanDataCheckup: () =>
    request<DataCheckupReport & { safety_backup: string }>('/system/data-checkup/clean', { method: 'POST' }),
  seedDemoCompanies: () => request<any>('/system/seed-demo', { method: 'POST' }),
  createLocalBackup: () => request<any>('/system/backup/create-local', { method: 'POST' }),
  getBackupDownloadUrl: (format: 'zip' | 'db' = 'zip') => `${API_BASE}/system/backup/download?format=${format}`,
  createDossiersLocalBackup: (companyIds: number[]) =>
    request<any>('/system/backup/dossiers/create-local', {
      method: 'POST',
      body: JSON.stringify({ company_ids: companyIds }),
    }),
  getDossiersBackupDownloadUrl: (companyIds: number[]) =>
    `${API_BASE}/system/backup/dossiers/download?company_ids=${encodeURIComponent(companyIds.join(','))}`,
  restoreDossiersBackup: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<any>('/system/backup/dossiers/restore', { method: 'POST', body: fd })
  },
  getLocalBackupDownloadUrl: (relPath: string) =>
    `${API_BASE}/system/backups/${relPath.split('/').map(encodeURIComponent).join('/')}`,
  setExternalBackup: (folder: string, passphrase: string) =>
    request<any>('/system/backup/external', { method: 'PUT', body: JSON.stringify({ folder, passphrase: passphrase || null }) }),
  runExternalBackup: () => request<any>('/system/backup/external/run', { method: 'POST' }),
  disableExternalBackup: () => request<any>('/system/backup/external', { method: 'DELETE' }),
  restoreBackup: (file: File, passphrase = '') => {
    const fd = new FormData()
    fd.append('file', file)
    if (passphrase) fd.append('passphrase', passphrase)
    return request<any>('/system/backup/restore', { method: 'POST', body: fd })
  },
  resetDatabase: () => request<any>('/system/reset', { method: 'POST' }),

  // === Module CRM Cabinet (MZC-Expert) ===
  // Temps passés
  getTimeOptions: () => request<TimeOptions>('/time/options'),
  listTimeEntries: (from: string, to: string, userId?: number | null) =>
    request<TimeEntry[]>(`/time/entries?date_from=${from}&date_to=${to}${userId ? `&user_id=${userId}` : ''}`),
  saveTimeEntry: (data: TimeEntryInput, id?: number | null) =>
    request<TimeEntry>(`/time/entries${id ? `/${id}` : ''}`, { method: id ? 'PUT' : 'POST', body: JSON.stringify(data) }),
  deleteTimeEntry: (id: number) => request<any>(`/time/entries/${id}`, { method: 'DELETE' }),
  getTimeReport: (from: string, to: string) => request<TimeReport>(`/time/report?date_from=${from}&date_to=${to}`),
  getTimeSettings: () => request<TimeSettings>('/time/settings'),
  saveTimeSettings: (data: {
    default_rate: number
    cabinet_dossier_id: number | null
    user_rates: Record<number, number | null>
    apply_from: string | null
  }) => request<TimeSettings>('/time/settings', { method: 'PUT', body: JSON.stringify(data) }),

  getCrmDashboard: (companyId: number, params: { fiscal_year_id?: number; date_from?: string; date_to?: string; responsable_id?: number; inactive_days?: number } = {}) => {
    const qs = new URLSearchParams()
    if (params.fiscal_year_id) qs.set('fiscal_year_id', String(params.fiscal_year_id))
    if (params.date_from) qs.set('date_from', params.date_from)
    if (params.date_to) qs.set('date_to', params.date_to)
    if (params.responsable_id) qs.set('responsable_id', String(params.responsable_id))
    if (params.inactive_days) qs.set('inactive_days', String(params.inactive_days))
    const s = qs.toString()
    return request<any>(`/companies/${companyId}/crm/dashboard${s ? `?${s}` : ''}`)
  },
  listCrmProspects: (companyId: number, params: { search?: string; statut?: string; qualification?: string; responsable_id?: number } = {}) => {
    const qs = new URLSearchParams()
    if (params.search) qs.set('search', params.search)
    if (params.statut) qs.set('statut', params.statut)
    if (params.qualification) qs.set('qualification', params.qualification)
    if (params.responsable_id) qs.set('responsable_id', String(params.responsable_id))
    const s = qs.toString()
    return request<any[]>(`/companies/${companyId}/crm/prospects${s ? `?${s}` : ''}`)
  },
  createCrmProspect: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/prospects`, { method: 'POST', body: JSON.stringify(data) }),
  updateCrmProspect: (companyId: number, prospectId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/prospects/${prospectId}`, { method: 'PUT', body: JSON.stringify(data) }),
  getCrmProspectCandidates: (companyId: number, prospectId: number) =>
    request<any>(`/companies/${companyId}/crm/prospects/${prospectId}/candidates`),
  convertCrmProspect: (companyId: number, prospectId: number, existingThirdPartyId?: number | null) =>
    request<any>(`/companies/${companyId}/crm/prospects/${prospectId}/convert`, {
      method: 'POST',
      body: JSON.stringify({ existing_third_party_id: existingThirdPartyId || null }),
    }),
  anonymizeCrmProspect: (companyId: number, prospectId: number) =>
    request<any>(`/companies/${companyId}/crm/prospects/${prospectId}/anonymize`, { method: 'POST' }),
  importCrmProspects: (companyId: number, file: File, defaultUserId?: number) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<any>(
      `/companies/${companyId}/crm/prospects/import${defaultUserId ? `?default_user_id=${defaultUserId}` : ''}`,
      { method: 'POST', body: fd }
    )
  },

  getCrmPipeline: (companyId: number, responsableId?: number) =>
    request<any>(`/companies/${companyId}/crm/pipeline${responsableId ? `?responsable_id=${responsableId}` : ''}`),
  saveCrmStages: (companyId: number, stages: any[]) =>
    request<any>(`/companies/${companyId}/crm/pipeline/stages`, { method: 'PUT', body: JSON.stringify({ stages }) }),
  deleteCrmStage: (companyId: number, stageId: number) =>
    request<any>(`/companies/${companyId}/crm/pipeline/stages/${stageId}`, { method: 'DELETE' }),
  listCrmOpportunities: (companyId: number, prospectId?: number) =>
    request<any[]>(`/companies/${companyId}/crm/opportunities${prospectId ? `?prospect_id=${prospectId}` : ''}`),
  createCrmOpportunity: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/opportunities`, { method: 'POST', body: JSON.stringify(data) }),
  moveCrmOpportunity: (companyId: number, oppId: number, stageId: number) =>
    request<any>(`/companies/${companyId}/crm/opportunities/${oppId}/move`, {
      method: 'POST',
      body: JSON.stringify({ stage_id: stageId }),
    }),

  listCrmPropositions: (companyId: number, params: { prospect_id?: number; third_party_id?: number } = {}) => {
    const qs = new URLSearchParams()
    if (params.prospect_id) qs.set('prospect_id', String(params.prospect_id))
    if (params.third_party_id) qs.set('third_party_id', String(params.third_party_id))
    const s = qs.toString()
    return request<any[]>(`/companies/${companyId}/crm/propositions${s ? `?${s}` : ''}`)
  },
  createCrmProposition: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/propositions`, { method: 'POST', body: JSON.stringify(data) }),
  updateCrmProposition: (companyId: number, propId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/propositions/${propId}`, { method: 'PUT', body: JSON.stringify(data) }),
  decideCrmProposition: (companyId: number, propId: number, accepted: boolean, motifRefus = '') =>
    request<any>(`/companies/${companyId}/crm/propositions/${propId}/decide`, {
      method: 'POST',
      body: JSON.stringify({ accepted, motif_refus: motifRefus }),
    }),
  getCrmPropositionPdfUrl: (companyId: number, propId: number) =>
    `${API_BASE}/companies/${companyId}/crm/propositions/${propId}/pdf`,
  convertCrmPropositionToDoc: (companyId: number, propId: number, fiscalYearId: number, docType: 'DEVIS' | 'FACTURE' = 'FACTURE') =>
    request<any>(`/companies/${companyId}/crm/propositions/${propId}/to-doc`, {
      method: 'POST',
      body: JSON.stringify({ fiscal_year_id: fiscalYearId, doc_type: docType }),
    }),
  deleteCrmProposition: (companyId: number, propId: number) =>
    request<any>(`/companies/${companyId}/crm/propositions/${propId}`, { method: 'DELETE' }),

  getCrmActivities: (companyId: number, params: { prospect_id?: number; third_party_id?: number; user_id?: number } = {}) => {
    const qs = new URLSearchParams()
    if (params.prospect_id) qs.set('prospect_id', String(params.prospect_id))
    if (params.third_party_id) qs.set('third_party_id', String(params.third_party_id))
    if (params.user_id) qs.set('user_id', String(params.user_id))
    const s = qs.toString()
    return request<any>(`/companies/${companyId}/crm/activities${s ? `?${s}` : ''}`)
  },
  createCrmActivity: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/activities`, { method: 'POST', body: JSON.stringify(data) }),
  deleteCrmActivity: (companyId: number, actId: number) =>
    request<any>(`/companies/${companyId}/crm/activities/${actId}`, { method: 'DELETE' }),
  createCrmTask: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/tasks`, { method: 'POST', body: JSON.stringify(data) }),
  patchCrmTask: (companyId: number, taskId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/tasks/${taskId}`, { method: 'PATCH', body: JSON.stringify(data) }),
  createCrmReclamation: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/reclamations`, { method: 'POST', body: JSON.stringify(data) }),
  patchCrmReclamation: (companyId: number, recId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/reclamations/${recId}`, { method: 'PATCH', body: JSON.stringify(data) }),

  getCrmAutomations: (companyId: number) => request<any>(`/companies/${companyId}/crm/automations`),
  createCrmAutomationRule: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/automations/rules`, { method: 'POST', body: JSON.stringify(data) }),
  updateCrmAutomationRule: (companyId: number, ruleId: number, data: any) =>
    request<any>(`/companies/${companyId}/crm/automations/rules/${ruleId}`, { method: 'PUT', body: JSON.stringify(data) }),
  toggleCrmAutomationRule: (companyId: number, ruleId: number, actif: boolean) =>
    request<any>(`/companies/${companyId}/crm/automations/rules/${ruleId}/toggle`, {
      method: 'PATCH',
      body: JSON.stringify({ actif }),
    }),
  deleteCrmAutomationRule: (companyId: number, ruleId: number) =>
    request<any>(`/companies/${companyId}/crm/automations/rules/${ruleId}`, { method: 'DELETE' }),
  decideCrmAutomationExecution: (companyId: number, execId: number, accepted: boolean, objet = '', texte = '') =>
    request<any>(`/companies/${companyId}/crm/automations/executions/${execId}/decide`, {
      method: 'POST',
      body: JSON.stringify({ accepted, objet, texte }),
    }),

  getCrmAssistantRisks: (companyId: number, fiscalYearId?: number) =>
    request<any>(`/companies/${companyId}/crm/assistant/risks${fiscalYearId ? `?fiscal_year_id=${fiscalYearId}` : ''}`),
  sendCrmAssistantReminder: (companyId: number, data: { doc_id: number; destinataire?: string; objet: string; message: string }) =>
    request<any>(`/companies/${companyId}/crm/assistant/send-reminder`, { method: 'POST', body: JSON.stringify(data) }),

  // === Upgrades Pennylane & MyUnisoft ===
  getCabinetPortfolio: () => request<any>('/companies/cabinet/portfolio'),

  // Banque : Règles CRUD + Batch + Apply
  createBankRule: (companyId: number, data: { keyword: string; target_account: string; tva_rate?: number; label_override?: string }) =>
    request<any>(`/companies/${companyId}/banking/rules`, { method: 'POST', body: JSON.stringify(data) }),
  deleteBankRule: (companyId: number, ruleId: number) =>
    request<any>(`/companies/${companyId}/banking/rules/${ruleId}`, { method: 'DELETE' }),
  applyBankRules: (companyId: number) =>
    request<any>(`/companies/${companyId}/banking/rules/apply`, { method: 'POST' }),
  bookBankBatch: (
    companyId: number,
    data: {
      fiscal_year_id: number
      items: Array<{
        tx_id: number
        target_account?: string
        matched_doc_id?: number
        matched_ged_id?: number
        tva_rate?: number
      }>
    }
  ) =>
    request<any>(`/companies/${companyId}/banking/transactions/book-batch`, { method: 'POST', body: JSON.stringify(data) }),

  // Comptabilité : Délettrage + Balance auxiliaire & âgée
  applyUnlettrage: (companyId: number, data: { line_ids?: number[]; letter_code?: string }) =>
    request<any>(`/companies/${companyId}/unlettrage`, { method: 'POST', body: JSON.stringify(data) }),
  getAuxiliaryBalance: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/auxiliary-balance?fiscal_year_id=${fyId}`),

  // Révision & TVA Pro : Périodique, Verrouillage, Seuils, Cut-off Prorata + Extourne N+1, Créances douteuses, PDF complet
  getRevisionSettings: (companyId: number) => request<any>(`/companies/${companyId}/v3/revision/settings`),
  saveRevisionSettings: (companyId: number, data: { materiality_amount: number; materiality_pct_ca: number }) =>
    request<any>(`/companies/${companyId}/v3/revision/settings`, { method: 'PUT', body: JSON.stringify(data) }),
  getPeriodicTva: (companyId: number, fyId: number, periodCode = 'ANNUEL', exigibilite = 'DEBITS') =>
    request<any>(
      `/companies/${companyId}/v3/revision/tva/periodic?fiscal_year_id=${fyId}&period_code=${encodeURIComponent(periodCode)}&exigibilite=${encodeURIComponent(exigibilite)}`
    ),
  lockTvaPeriod: (companyId: number, data: { fiscal_year_id: number; period_code: string; exigibilite: string }) =>
    request<any>(`/companies/${companyId}/v3/revision/tva/lock-period`, { method: 'POST', body: JSON.stringify(data) }),
  unlockTvaPeriod: (companyId: number, lockId: number) =>
    request<any>(`/companies/${companyId}/v3/revision/tva/lock-period/${lockId}`, { method: 'DELETE' }),
  postCutoffProrata: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/revision/cutoff-prorata`, { method: 'POST', body: JSON.stringify(data) }),
  getCutoffProposals: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/revision/cutoff-proposals?fiscal_year_id=${fyId}`),
  postDoubtfulReceivable: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/revision/doubtful-receivable`, { method: 'POST', body: JSON.stringify(data) }),
  getDoubtfulProposals: (companyId: number, fyId: number, minAgeDays: number = 365) =>
    request<any>(`/companies/${companyId}/v3/revision/doubtful-proposals?fiscal_year_id=${fyId}&min_age_days=${minAgeDays}`),
  postStockVariation: (companyId: number, data: any) =>
    request<any>(`/companies/${companyId}/v3/revision/stock-variation`, { method: 'POST', body: JSON.stringify(data) }),
  getInventoryEntries: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/revision/inventory-entries?fiscal_year_id=${fyId}`),
  downloadFullRevisionDossierPdf: async (companyId: number, fyId: number, filename?: string): Promise<void> => {
    const res = await fetch(`${API_BASE}/companies/${companyId}/v3/revision/dossier-pdf?fiscal_year_id=${fyId}`, {
      headers: {
        'X-ZL-Actor': currentActor.name,
        'X-ZL-Role': currentActor.role,
      },
    })
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(err.detail || `Erreur téléchargement PDF (${res.status})`)
    }
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename || `dossier-revision-${companyId}-${fyId}.pdf`
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  },
  getCompanyAnomalies: (companyId: number, fyId: number) =>
    request<any>(`/companies/${companyId}/v3/anomalies?fiscal_year_id=${fyId}`),

  // === Agent IA Multi-Modules (Cloud & Local) + OCR Gratuit ===
  getAiProviders: () => request<any>('/ai/providers'),
  getAiConfig: () => request<any>('/ai/config'),
  saveAiConfig: (data: {
    provider_type: string
    base_url?: string
    api_key?: string
    clear_api_key?: boolean
    model_name: string
    temperature?: number
    use_ai_for_ocr?: boolean
    accept_external?: boolean
  }) => request<any>('/ai/config', { method: 'PUT', body: JSON.stringify(data) }),
  // Le moteur cherche lui-même les modèles, y compris locaux : le navigateur n'a pas le droit de les joindre
  discoverAiModels: (data: { provider_type?: string; base_url?: string; api_key?: string }) =>
    request<any>('/ai/models/discover', { method: 'POST', body: JSON.stringify(data) }),
  aiChat: (data: {
    company_id?: number | null
    fiscal_year_id?: number | null
    message: string
    history?: Array<{ role: string; content: string }>
    active_page?: string
    model_override?: string
  }) => request<any>('/ai/chat', { method: 'POST', body: JSON.stringify(data) }),
  getOcrStatus: () => request<any>('/ai/ocr-status'),

  // --- DAS2 et IFU -----------------------------------------------------------
  getThirdPartyReturn: (companyId: number, kind: ReturnKind, year: number) =>
    request<ThirdPartyReturn>(`/companies/${companyId}/returns/${kind}/${year}`),
  saveReturnRow: (
    companyId: number,
    kind: ReturnKind,
    year: number,
    row: Pick<ReturnRow, 'key' | 'identity' | 'amounts' | 'options' | 'note'> & { excluded: boolean }
  ) => request<ThirdPartyReturn>(`/companies/${companyId}/returns/${kind}/${year}/rows`, { method: 'PUT', body: JSON.stringify(row) }),
  resetReturnRow: (companyId: number, kind: ReturnKind, year: number, key: string) =>
    request<ThirdPartyReturn>(`/companies/${companyId}/returns/${kind}/${year}/rows?key=${encodeURIComponent(key)}`, { method: 'DELETE' }),
  mergeReturnRows: (companyId: number, kind: ReturnKind, year: number, key: string, into: string) =>
    request<ThirdPartyReturn>(`/companies/${companyId}/returns/${kind}/${year}/merge`, { method: 'POST', body: JSON.stringify({ key, into }) }),
  downloadReturnFile: (
    companyId: number,
    kind: ReturnKind,
    year: number,
    data: { contact: ReturnContact; format: 'txt' | 'gz'; corrective: boolean; only: string[] }
  ) => downloadBlobFromUrl(`${API_BASE}/companies/${companyId}/returns/${kind}/${year}/file`, `${kind}-${year}.txt`, data),
  downloadReturnSummary: (companyId: number, kind: ReturnKind, year: number) =>
    downloadBlobFromUrl(`${API_BASE}/companies/${companyId}/returns/${kind}/${year}/summary.csv`, `${kind}-${year}.csv`),

  /** Annuaire public des entreprises : cinq réponses au plus, avec l'adresse découpée comme dans les fichiers de la DGFiP. */
  searchCompanyDirectory: async (query: string): Promise<DirectoryCompany[]> => {
    const res = await fetch(`https://recherche-entreprises.api.gouv.fr/search?q=${encodeURIComponent(query)}&per_page=5`, {
      headers: { Accept: 'application/json' },
    }).catch(() => null)
    if (!res?.ok) throw new Error("L'annuaire des entreprises ne répond pas. Complétez la fiche à la main ou réessayez plus tard.")
    const found: any[] = (await res.json())?.results || []
    return found.map((e) => {
      const seat = e.siege || {}
      return {
        name: String(e.nom_raison_sociale || e.nom_complet || ''),
        siret: String(seat.siret || ''),
        closed: e.etat_administratif === 'C',
        address: {
          address_extra: String(seat.complement_adresse || ''),
          street_number: String(seat.numero_voie || '').replace(/\D/g, ''),
          street_index: String(seat.indice_repetition || '').slice(0, 1),
          street: [seat.type_voie, seat.libelle_voie].filter(Boolean).join(' '),
          postal_code: String(seat.code_postal || ''),
          city: String(seat.libelle_commune || ''),
          insee_code: String(seat.commune || ''),
          country_code: '',
          country_name: '',
        },
      }
    })
  },
}

const EUR = new Intl.NumberFormat('fr-FR', {
  style: 'currency',
  currency: 'EUR',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

export function fmtEur(val: number | undefined | null): string {
  return EUR.format(val || 0) // -0 s'affiche 0
}
