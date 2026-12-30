import React, { useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Download,
  ExternalLink,
  Landmark,
  Link2,
  Plus,
  RefreshCw,
  Search,
  Settings,
  Sparkles,
  Trash2,
  Undo2,
  Upload,
  X,
  Zap,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { FileImportPanel } from '../components/imports/FileImportPanel'
import { Company, FileImportOptions, FileImportPreview, FiscalYear } from '../types'
import { FRENCH_TVA_RATES, formatTvaRate, parseTvaRate } from '../utils/tvaRates'

interface Props {
  company: Company
  fy: FiscalYear
}

export const BanquePage: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<'TXS' | 'RULES' | 'GATEWAYS'>('TXS')
  const [state, setState] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const [msgType, setMsgType] = useState<'ok' | 'err'>('ok')
  const [bankAccount, setBankAccount] = useState('512000')
  const [fmtType, setFmtType] = useState('AUTO')
  const [importConnId, setImportConnId] = useState<string>('')
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [accountOverrides, setAccountOverrides] = useState<Record<number, string>>({})
  const [filterMode, setFilterMode] = useState<'ALL' | 'PENDING' | 'COMING' | 'RECONCILED'>('ALL')
  const [searchQuery, setSearchQuery] = useState('')
  const [includeAllYears, setIncludeAllYears] = useState(false)
  const [downloadingPdf, setDownloadingPdf] = useState(false)

  // Nouvelle règle d'affectation bancaire
  const [ruleKw, setRuleKw] = useState('')
  const [ruleAcc, setRuleAcc] = useState('626000')
  const [ruleTva, setRuleTva] = useState('20')
  const [ruleLabel, setRuleLabel] = useState('')

  // Gestion des connexions Powens / EBICS
  const [showConnModal, setShowConnModal] = useState(false)
  const [editingConn, setEditingConn] = useState<any | null>(null)
  const [connProvider, setConnProvider] = useState<'POWENS' | 'EBICS_JEDECLARE'>('POWENS')
  const [connMode, setConnMode] = useState<'SIMULATOR' | 'LIVE'>('SIMULATOR')
  const [connBankName, setConnBankName] = useState('')
  const [connIban, setConnIban] = useState(company.iban || '')
  const [connBic, setConnBic] = useState('')
  const [connAccountNum, setConnAccountNum] = useState('512000')
  const [connDomain, setConnDomain] = useState('')
  const [connClientId, setConnClientId] = useState('')
  const [connClientSecret, setConnClientSecret] = useState('')
  const [connRedirectUri, setConnRedirectUri] = useState('')
  const [connAccessToken, setConnAccessToken] = useState('')
  const [connPowensAccountId, setConnPowensAccountId] = useState('')
  const [connWebhookSecret, setConnWebhookSecret] = useState('')
  const [oauthCodes, setOauthCodes] = useState<Record<number, string>>({})
  const [importFile, setImportFile] = useState<{ file: File; key: number } | null>(null)
  const [lastImportReport, setLastImportReport] = useState<any | null>(null)

  const notify = (text: string, type: 'ok' | 'err' = 'ok') => {
    setMsgType(type)
    setMsg(text)
  }

  const load = (allYrs = includeAllYears) => {
    api.getBankingState(company.id, fy.id, allYrs).then((res) => {
      setState(res)
      setSelectedIds([])
    }).catch((err: any) => notify(err.message || 'Erreur chargement banque.', 'err'))
  }

  useEffect(() => {
    load(includeAllYears)
  }, [company.id, fy.id, includeAllYears])

  const handleDownloadPdf = async () => {
    setDownloadingPdf(true)
    try {
      await api.downloadBankReconciliationPdf(company.id, fy.id)
      notify('État de rapprochement bancaire PDF téléchargé.')
    } catch (err: any) {
      notify(err.message || 'Erreur téléchargement PDF.', 'err')
    } finally {
      setDownloadingPdf(false)
    }
  }

  const handleSync = async (connId: number) => {
    setMsg('')
    try {
      const res = await api.syncBankConnection(company.id, connId)
      notify(
        (res.simulation ? 'Simulation : aucun lien avec une vraie banque. ' : '') +
        (res.provider === 'POWENS'
          ? `Powens Open Banking (${res.mode}) synchronisé : ${res.inserted} mouvement(s) importé(s), ${res.skipped_duplicates} doublon(s) ignoré(s).`
          : `EBICS jedeclare.com (${res.statement_report.format}) synchronisé : ${res.inserted} mouvement(s), contrôle soldes : ${res.statement_report.balance_check_ok ? 'OK ✓' : 'ÉCART'}.`)
      )
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const handleOpenWebview = async (connId: number) => {
    try {
      const res = await api.getPowensWebviewUrl(company.id, connId)
      window.open(res.webview_url, '_blank', 'noopener,noreferrer')
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const handleExchangeOAuth = async (connId: number) => {
    const code = (oauthCodes[connId] || '').trim()
    if (!code) return
    try {
      await api.exchangePowensCode(company.id, connId, code)
      setOauthCodes((prev) => ({ ...prev, [connId]: '' }))
      notify('Code OAuth Powens échangé : access_token enregistré et mode LIVE activé ✓')
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const handleBook = async (tx: any, overrideAcc?: string, matchedDocId?: number, matchedGedId?: number) => {
    setMsg('')
    try {
      const acc = overrideAcc || accountOverrides[tx.id] || tx.suggested_account
      const res = await api.bookBankBatch(company.id, {
        fiscal_year_id: fy.id,
        items: [{ tx_id: tx.id, target_account: acc, matched_doc_id: matchedDocId, matched_ged_id: matchedGedId }],
      })
      if (res.booked_count > 0) {
        const b = res.booked[0]
        const letTxt = b.letter_code ? ` • lettré ${b.letter_code}` : ''
        const tvaTxt = b.tva_rate > 0 ? ` • TVA ${formatTvaRate(b.tva_rate)}` : ''
        notify(
          matchedDocId || matchedGedId
            ? `Opération rapprochée avec la facture et comptabilisée (${b.ecriture_num} sur ${b.bank_account}${letTxt}) ✓`
            : `Opération comptabilisée en journal BQ (${b.ecriture_num} sur ${b.bank_account}${tvaTxt}) ✓`
        )
      } else if (res.errors?.length) {
        notify(res.errors[0].detail, 'err')
      }
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const handleUnreconcile = async (tx: any) => {
    setMsg('')
    try {
      const res = await api.unreconcileBankTx(company.id, tx.id)
      notify(`Rapprochement annulé${res.deleted_entry ? ` (brouillard ${res.deleted_entry} supprimé)` : ''} ✓`)
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const handleBookBatch = async () => {
    if (!selectedIds.length || !state) return
    setMsg('')
    const txsById = new Map<number, any>(state.transactions.map((t: any) => [t.id, t]))
    const items = selectedIds
      .map((id) => txsById.get(id))
      .filter((t) => t && !t.reconciled && !t.is_pending)
      .map((t) => ({
        tx_id: t.id,
        target_account: accountOverrides[t.id] || t.invoice_match?.suggested_account || t.suggested_account,
        matched_doc_id: t.invoice_match?.doc_id,
        matched_ged_id: t.invoice_match?.ged_id,
      }))
    if (!items.length) return
    try {
      const res = await api.bookBankBatch(company.id, { fiscal_year_id: fy.id, items })
      const errTxt = res.errors?.length ? ` (${res.errors.length} erreur(s) : ${res.errors[0].detail})` : ''
      notify(`${res.booked_count} opération(s) rapprochée(s) et comptabilisée(s) en lot${errTxt}`, res.errors?.length && !res.booked_count ? 'err' : 'ok')
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const account = bankAccount.trim() || '512000'
  const connection = importConnId ? parseInt(importConnId, 10) : undefined

  const importStatement = async (f: File, options?: FileImportOptions) => {
    const res = await api.bankStatement<any>('import', company.id, fmtType, f, account, connection, options)
    setLastImportReport({ ...res.report, inserted: res.inserted, skipped_duplicates: res.skipped_duplicates, filename: f.name })
    notify(`Import ${res.report.format} : ${res.inserted} ligne(s) ajoutée(s), ${res.skipped_duplicates} doublon(s) ignoré(s).`)
    load()
  }

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = '' // permet de choisir à nouveau le même fichier corrigé
    if (!f) return
    setMsg('')
    try {
      const { preview } = await api.bankStatement<{ preview: FileImportPreview | null }>('preview', company.id, fmtType, f, account, connection)
      if (preview) setImportFile({ file: f, key: Date.now() }) // TXT ou CSV : colonnes à contrôler avant l'import
      else await importStatement(f)
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const handleAddRule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ruleKw.trim() || !ruleAcc.trim()) return
    try {
      await api.createBankRule(company.id, {
        keyword: ruleKw.trim(),
        target_account: ruleAcc.trim(),
        tva_rate: parseTvaRate(ruleTva, 0),
        label_override: ruleLabel.trim(),
      })
      const kw = ruleKw
      setRuleKw('')
      setRuleLabel('')
      notify(`Règle bancaire « ${kw} » → ${ruleAcc} créée et appliquée aux suspens ✓`)
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const handleApplyRules = async () => {
    try {
      const res = await api.applyBankRules(company.id)
      notify(`Règles appliquées : ${res.updated} suggestion(s) mise(s) à jour sur ${res.checked} suspens ✓`)
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const openNewConn = () => {
    setEditingConn(null)
    setConnProvider('POWENS')
    setConnMode('SIMULATOR')
    setConnBankName('')
    setConnIban(company.iban || '')
    setConnBic('')
    setConnAccountNum('512000')
    setConnDomain('')
    setConnClientId('')
    setConnClientSecret('')
    setConnRedirectUri('http://127.0.0.1:5173/')
    setConnAccessToken('')
    setConnPowensAccountId('')
    setConnWebhookSecret('')
    setShowConnModal(true)
  }

  const openEditConn = (c: any) => {
    setEditingConn(c)
    setConnProvider(c.provider)
    setConnMode(c.mode)
    setConnBankName(c.bank_name)
    setConnIban(c.iban)
    setConnBic(c.bic || '')
    setConnAccountNum(c.account_num || '512000')
    setConnDomain(c.config_domain || '')
    setConnClientId(c.config_client_id || '')
    setConnClientSecret('')
    setConnRedirectUri(c.redirect_uri || '')
    setConnAccessToken('')
    setConnPowensAccountId(c.powens_account_id || '')
    setConnWebhookSecret(c.webhook_secret || '')
    setShowConnModal(true)
  }

  const handleSaveConn = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      if (editingConn) {
        await api.updateBankConnection(company.id, editingConn.id, {
          mode: connMode,
          bank_name: connBankName,
          iban: connIban,
          bic: connBic,
          account_num: connAccountNum,
          config_domain: connDomain,
          config_client_id: connClientId,
          config_client_secret: connClientSecret || undefined,
          access_token: connAccessToken || undefined,
          powens_account_id: connPowensAccountId,
          redirect_uri: connRedirectUri,
          webhook_secret: connWebhookSecret,
        })
        notify(`Connexion « ${connBankName} » mise à jour ✓`)
      } else {
        await api.createBankConnection(company.id, {
          provider: connProvider,
          mode: connMode,
          bank_name: connBankName,
          iban: connIban,
          bic: connBic,
          account_num: connAccountNum,
          config_domain: connDomain,
          config_client_id: connClientId,
          config_client_secret: connClientSecret,
          access_token: connAccessToken,
          powens_account_id: connPowensAccountId,
          redirect_uri: connRedirectUri,
          webhook_secret: connWebhookSecret,
        })
        notify(`Connexion « ${connBankName} » créée ✓`)
      }
      setShowConnModal(false)
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  const handleDeleteConn = async (c: any) => {
    try {
      await api.deleteBankConnection(company.id, c.id)
      notify(`Connexion « ${c.bank_name} » supprimée (historique des opérations conservé) ✓`)
      load()
    } catch (err: any) {
      notify(err.message, 'err')
    }
  }

  if (!state) return <div className="p-6 text-sm text-[#5c7361]">Chargement de la passerelle bancaire...</div>

  const q = searchQuery.trim().toLowerCase()
  const filteredTxs = (state.transactions || []).filter((t: any) => {
    if (filterMode === 'PENDING' && (t.reconciled || t.is_pending)) return false
    if (filterMode === 'COMING' && !t.is_pending) return false
    if (filterMode === 'RECONCILED' && !t.reconciled) return false
    if (q) {
      const hay = `${t.label} ${t.source_channel} ${t.suggested_account} ${t.booking_date} ${t.external_id}`.toLowerCase()
      if (!hay.includes(q)) return false
    }
    return true
  })

  const bookableVisible = filteredTxs.filter((t: any) => !t.reconciled && !t.is_pending)
  const toggleSelect = (id: number) =>
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))

  const acct512Label = (state.accounts_512_detail || []).length
    ? state.accounts_512_detail.map((a: any) => a.account_num).join(', ')
    : '512000'

  const webhookPath = `/api/companies/${company.id}/banking/webhooks/powens`

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Banque, Règles d'Affectation &amp; Rapprochement Automatique
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Powens Open Banking (Live &amp; Sandbox), EBICS jedeclare (CFONB 120 / CAMT.053 / MT940 / OFX / CSV / Excel), TVA auto sur règles &amp; auto-lettrage
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
            {([
              ['TXS', `Opérations (${state.mouvements_en_suspens_count} en suspens)`],
              ['RULES', `Règles (${state.rules?.length || 0})`],
              ['GATEWAYS', `Passerelles & Imports (${state.connections?.length || 0})`],
            ] as const).map(([k, l]) => (
              <button
                key={k}
                type="button"
                onClick={() => setTab(k)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                  tab === k ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
                }`}
              >
                {l}
              </button>
            ))}
          </div>
          <button
            type="button"
            disabled={downloadingPdf}
            onClick={handleDownloadPdf}
            className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white shadow-xs cursor-pointer disabled:opacity-50"
          >
            <Download className="w-3.5 h-3.5" />
            {downloadingPdf ? 'PDF...' : 'Rapprochement PDF'}
          </button>
        </div>
      </div>

      {msg && (
        <div
          className={`p-3.5 rounded-xl border text-xs font-semibold ${
            msgType === 'err'
              ? 'bg-red-50 dark:bg-red-900/20 border-red-300 text-red-800 dark:text-red-200'
              : 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-300 text-pistache-900 dark:text-pistache-200'
          }`}
        >
          {msg}
        </div>
      )}

      {state.out_of_fy_count > 0 && !includeAllYears && (
        <div className="p-3 rounded-xl bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-700 text-xs flex items-center justify-between gap-3 text-amber-900 dark:text-amber-200">
          <span className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            {state.out_of_fy_count} mouvement(s) bancaire(s) hors exercice {fy.millesime} masqué(s).
          </span>
          <button
            type="button"
            onClick={() => setIncludeAllYears(true)}
            className="px-2.5 py-1 rounded-lg bg-amber-100 dark:bg-amber-800/40 font-semibold cursor-pointer"
          >
            Afficher tout
          </button>
        </div>
      )}

      {/* KPIs */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Solde Comptable ({acct512Label})</div>
          <div className="num text-xl font-bold mt-1">{fmtEur(state.solde_comptable_512)}</div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Solde Relevé Bancaire</div>
          <div className="num text-xl font-bold text-pistache-700 dark:text-pistache-400 mt-1">
            {fmtEur(state.solde_releve_bancaire)}
          </div>
          {state.connections?.length > 1 && (
            <div className="text-[10px] text-[#7a8f7e] mt-0.5">Dédupliqué par IBAN</div>
          )}
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Opérations en Suspens</div>
          <div className="num text-xl font-bold mt-1">
            {state.mouvements_en_suspens_count} ({fmtEur(state.montant_suspens)})
          </div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Écart de Rapprochement</div>
          <div className={`num text-xl font-bold mt-1 ${Math.abs(state.ecart_rapprochement) < 0.05 ? 'text-pistache-700' : 'text-amber-600'}`}>
            {fmtEur(state.ecart_rapprochement)}
          </div>
        </div>
      </div>

      {tab === 'TXS' && (
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
          <div className="px-5 py-3 border-b border-[#e6ece0] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {(['ALL', 'PENDING', 'COMING', 'RECONCILED'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setFilterMode(m)}
                  className={`px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                    filterMode === m ? 'bg-[#14291a] text-white' : 'bg-[#f4f7f0] dark:bg-forest-800 text-[#5c7361]'
                  }`}
                >
                  {m === 'ALL' ? 'Toutes' : m === 'PENDING' ? 'À rapprocher' : m === 'COMING' ? 'En cours' : 'Rapprochées'}
                </button>
              ))}
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-[#7a8f7e] absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Rechercher libellé, canal..."
                  className="pl-7 pr-2.5 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs w-48"
                />
              </div>
              {bookableVisible.length > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    setSelectedIds(
                      selectedIds.length === bookableVisible.length ? [] : bookableVisible.map((t: any) => t.id)
                    )
                  }
                  className="px-2.5 py-1 rounded-lg text-xs font-semibold border border-[#dfe8d5] cursor-pointer"
                >
                  {selectedIds.length === bookableVisible.length ? 'Tout désélectionner' : 'Sélectionner tout'}
                </button>
              )}
              {includeAllYears && (
                <button
                  type="button"
                  onClick={() => setIncludeAllYears(false)}
                  className="px-2.5 py-1 rounded-lg text-xs font-semibold bg-amber-100 text-amber-900 cursor-pointer"
                >
                  Exercice {fy.millesime} uniquement
                </button>
              )}
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleApplyRules}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold border border-[#dfe8d5] hover:bg-[#f4f7f0] cursor-pointer"
              >
                <Zap className="w-3.5 h-3.5 text-pistache-600" /> Appliquer les règles
              </button>
              {selectedIds.length > 0 && (
                <button
                  type="button"
                  onClick={handleBookBatch}
                  className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 cursor-pointer"
                >
                  <CheckCircle2 className="w-3.5 h-3.5" /> Comptabiliser la sélection ({selectedIds.length})
                </button>
              )}
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800/80 text-[11px] uppercase tracking-wider text-[#5c7361]">
                <tr>
                  <th className="w-8 px-3 py-2.5" />
                  <th className="text-left px-3 py-2.5">Date</th>
                  <th className="text-left px-3 py-2.5">Libellé &amp; Matching Facture</th>
                  <th className="text-right px-3 py-2.5">Montant</th>
                  <th className="text-left px-3 py-2.5">Compte cible</th>
                  <th className="text-right px-4 py-2.5">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {filteredTxs.map((t: any) => {
                  const canSelect = !t.reconciled && !t.is_pending
                  const currentAcc = accountOverrides[t.id] ?? t.suggested_account ?? '471000'
                  const showTvaBadge = t.matched_rule && t.matched_rule.tva_rate > 0 && (currentAcc.startsWith('6') || currentAcc.startsWith('7'))
                  return (
                    <tr key={t.id} className="hover:bg-[#fafcf8] dark:hover:bg-forest-800/40">
                      <td className="px-3 py-2.5 text-center">
                        {canSelect && (
                          <input
                            type="checkbox"
                            checked={selectedIds.includes(t.id)}
                            onChange={() => toggleSelect(t.id)}
                          />
                        )}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-[#5c7361] whitespace-nowrap">{t.booking_date}</td>
                      <td className="px-3 py-2.5">
                        <div className="font-semibold text-[#14291a] dark:text-white">{t.label}</div>
                        <div className="flex flex-wrap items-center gap-1.5 mt-0.5">
                          <span className="text-[10px] text-[#7a8f7e]">
                            {t.source_channel}
                            {((t.bank_account_num || t.bank_account) && (state.bank_accounts || []).length > 1) ? ` • ${t.bank_account_num || t.bank_account}` : (t.bank_account_num ? ` • ${t.bank_account_num}` : '')}
                          </span>
                          {showTvaBadge && (
                            <span className="px-1.5 py-0.5 rounded bg-emerald-50 dark:bg-emerald-900/30 text-emerald-700 dark:text-emerald-300 text-[10px] font-semibold">
                              TVA {formatTvaRate(t.matched_rule.tva_rate)}
                            </span>
                          )}
                          {t.entry_num && (
                            <span className="px-1.5 py-0.5 rounded bg-[#f4f7f0] dark:bg-forest-800 text-[#5c7361] text-[10px] font-mono">
                              {t.entry_num} ({t.entry_status})
                            </span>
                          )}
                          {t.invoice_match && !t.reconciled && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-900 text-[10px] font-semibold">
                              <Link2 className="w-3 h-3" /> Correspondance : {t.invoice_match.label}
                            </span>
                          )}
                        </div>
                      </td>
                      <td
                        className={`px-3 py-2.5 font-mono text-right font-bold whitespace-nowrap ${
                          t.amount_eur >= 0 ? 'text-pistache-700' : 'text-red-600'
                        }`}
                      >
                        {t.amount_eur >= 0 ? '+' : ''}
                        {fmtEur(t.amount_eur)}
                      </td>
                      <td className="px-3 py-2.5">
                        {t.reconciled ? (
                          <span className="font-mono font-semibold text-[#5c7361]">{t.suggested_account}</span>
                        ) : (
                          <input
                            value={currentAcc}
                            onChange={(e) => setAccountOverrides({ ...accountOverrides, [t.id]: e.target.value })}
                            className="w-24 px-2 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 font-mono text-xs"
                          />
                        )}
                      </td>
                      <td className="px-4 py-2.5 text-right whitespace-nowrap">
                        {t.reconciled ? (
                          <div className="inline-flex items-center gap-1.5">
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-800 font-semibold text-[11px]">
                              <CheckCircle2 className="w-3 h-3" /> Rapproché
                            </span>
                            {t.entry_status === 'BROUILLON' && (
                              <button
                                type="button"
                                onClick={() => handleUnreconcile(t)}
                                title="Dé-rapprocher (supprime le brouillard BQ)"
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg border border-[#dfe8d5] text-[#5c7361] hover:bg-red-50 hover:text-red-700 text-[10px] font-semibold cursor-pointer"
                              >
                                <Undo2 className="w-3 h-3" /> Dé-rapprocher
                              </button>
                            )}
                          </div>
                        ) : t.is_pending ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 text-[11px]">
                            <Clock className="w-3 h-3" /> En cours
                          </span>
                        ) : t.invoice_match ? (
                          <button
                            type="button"
                            onClick={() =>
                              handleBook(t, t.invoice_match.suggested_account, t.invoice_match.doc_id, t.invoice_match.ged_id)
                            }
                            className="inline-flex items-center gap-1 px-3 py-1 rounded-lg bg-pistache-600 text-white font-semibold hover:bg-pistache-700 cursor-pointer"
                          >
                            <Sparkles className="w-3 h-3" /> Rapprocher facture
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => handleBook(t)}
                            className="px-3 py-1 rounded-lg bg-[#14291a] text-white font-semibold hover:opacity-90 cursor-pointer"
                          >
                            Comptabiliser
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
                {filteredTxs.length === 0 && (
                  <tr>
                    <td colSpan={6} className="px-4 py-8 text-center text-[#7a8f7e]">
                      Aucun mouvement bancaire ne correspond aux filtres sélectionnés.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'RULES' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          <div className="lg:col-span-2 rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold flex items-center gap-1.5">
                <Zap className="w-4 h-4 text-pistache-600" /> Règles d'affectation bancaire ({state.rules?.length || 0})
              </h3>
              <button
                type="button"
                onClick={handleApplyRules}
                className="px-3 py-1 rounded-lg text-xs font-semibold bg-pistache-100 text-pistache-800 cursor-pointer"
              >
                Réappliquer aux suspens
              </button>
            </div>
            {!state.rules?.length ? (
              <div className="text-xs text-[#5c7361] py-4">Aucune règle configurée. Créez votre première règle à droite.</div>
            ) : (
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b border-[#e6ece0] text-[#5c7361]">
                    <th className="text-left py-2">Mot-clé dans le libellé</th>
                    <th className="text-left py-2">Compte PCG</th>
                    <th className="text-right py-2">TVA %</th>
                    <th className="text-left py-2 pl-3">Libellé personnalisé</th>
                    <th />
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef3e8]">
                  {state.rules.map((r: any) => (
                    <tr key={r.id}>
                      <td className="py-2 font-mono font-bold text-[#14291a] dark:text-white">{r.keyword}</td>
                      <td className="py-2 font-mono text-pistache-700 font-semibold">{r.target_account}</td>
                      <td className="py-2 text-right">{formatTvaRate(r.tva_rate)}</td>
                      <td className="py-2 pl-3 text-[#5c7361]">{r.label_override || '—'}</td>
                      <td className="py-2 text-right">
                        <button
                          type="button"
                          onClick={async () => {
                            await api.deleteBankRule(company.id, r.id)
                            notify(`Règle « ${r.keyword} » supprimée ✓`)
                            load()
                          }}
                          className="p-1 text-red-600 hover:bg-red-50 rounded cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          <form onSubmit={handleAddRule} className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3 text-xs h-fit">
            <h3 className="text-sm font-bold">Nouvelle règle automatique</h3>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Si le libellé bancaire contient *</label>
              <input
                required
                value={ruleKw}
                onChange={(e) => setRuleKw(e.target.value)}
                placeholder="Ex. OVH, URSSAF, ORANGE, AMAZON..."
                className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block font-semibold text-[#5c7361] mb-1">Compte PCG *</label>
                <input
                  required
                  value={ruleAcc}
                  onChange={(e) => setRuleAcc(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] font-mono"
                />
              </div>
              <div>
                <label className="block font-semibold text-[#5c7361] mb-1">TVA %</label>
                <select
                  value={ruleTva}
                  onChange={(e) => setRuleTva(e.target.value)}
                  className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
                >
                  {FRENCH_TVA_RATES.map((r) => (
                    <option key={r.value} value={String(r.value)}>
                      {r.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Libellé comptable (optionnel)</label>
              <input
                value={ruleLabel}
                onChange={(e) => setRuleLabel(e.target.value)}
                placeholder="Ex. Abonnement Cloud OVH"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
              />
            </div>
            <button
              type="submit"
              className="w-full py-2 rounded-xl bg-[#14291a] text-white font-semibold flex items-center justify-center gap-1.5 cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" /> Créer &amp; appliquer
            </button>
          </form>
        </div>
      )}

      {tab === 'GATEWAYS' && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
              Connexions bancaires configurées ({state.connections?.length || 0})
            </h3>
            <button
              type="button"
              onClick={openNewConn}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-semibold cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" /> Ajouter une passerelle (Powens / EBICS)
            </button>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {state.connections.length === 0 && (
              <div className="lg:col-span-2 p-4 rounded-2xl border border-[#e6ece0] dark:border-forest-800 bg-white dark:bg-forest-900 text-xs text-[#5c7361]">
                La connexion directe à la banque n'est pas encore disponible. Importez le relevé ci-dessous.
              </div>
            )}
            {state.connections.map((c: any) => (
              <div
                key={c.id}
                className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3 shadow-xs"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <Landmark className="w-4 h-4 text-pistache-600 shrink-0" />
                      <span className="font-bold text-sm truncate">{c.bank_name}</span>
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-800">
                        {c.provider === 'POWENS' ? 'Powens API v2' : 'EBICS jedeclare'}
                      </span>
                      {c.simulation && (
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-100 text-amber-900">Simulation</span>
                      )}
                      <span
                        className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
                          c.mode === 'LIVE' ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-700'
                        }`}
                      >
                        {c.mode}
                      </span>
                      {c.status === 'SCA_REQUIRED' && (
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-100 text-amber-800">
                          SCA requise
                        </span>
                      )}
                    </div>
                    <div className="num text-xs text-[#5c7361] mt-1">
                      IBAN : {c.iban} • Compte : <strong>{c.account_num || '512000'}</strong> • Solde : <strong>{fmtEur(c.bank_balance)}</strong>
                    </div>
                    <div className="text-[11px] text-[#7a8f7e] mt-0.5">
                      Flux : {c.config_domain || 'Local'} • Dernière synchro :{' '}
                      {c.last_sync_at ? c.last_sync_at.slice(0, 19).replace('T', ' ') : 'Jamais'}
                      {c.provider === 'POWENS' && (
                        <> • Token : {c.has_access_token ? 'Configuré ✓' : 'Non connecté'}</>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <button
                      type="button"
                      onClick={() => openEditConn(c)}
                      title="Configurer / Modifier"
                      className="p-2 rounded-xl border border-[#dce6d2] hover:bg-[#f4f7f0] cursor-pointer"
                    >
                      <Settings className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDeleteConn(c)}
                      title="Supprimer cette connexion"
                      className="p-2 rounded-xl border border-red-200 text-red-600 hover:bg-red-50 cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => handleSync(c.id)}
                      className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-[#14291a] text-white text-xs font-semibold hover:opacity-90 cursor-pointer"
                    >
                      <RefreshCw className="w-3.5 h-3.5" />
                      Synchroniser
                    </button>
                  </div>
                </div>
                {c.provider === 'POWENS' && (
                  <div className="pt-3 border-t border-[#eef3e8] dark:border-forest-800 space-y-2 text-[11px]">
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => handleOpenWebview(c.id)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-pistache-50 border border-pistache-200 text-pistache-800 font-semibold cursor-pointer"
                      >
                        <ExternalLink className="w-3 h-3" /> Ouvrir Powens Connect Webview
                      </button>
                      <div className="flex items-center gap-1 flex-1 min-w-[200px]">
                        <input
                          value={oauthCodes[c.id] || ''}
                          onChange={(e) => setOauthCodes((prev) => ({ ...prev, [c.id]: e.target.value }))}
                          placeholder="Code OAuth retour Powens..."
                          className="flex-1 px-2 py-1 rounded-lg border border-[#dce6d2] bg-[#fafbf8] text-[11px]"
                        />
                        <button
                          type="button"
                          onClick={() => handleExchangeOAuth(c.id)}
                          className="px-2.5 py-1 rounded-lg bg-[#14291a] text-white font-semibold cursor-pointer"
                        >
                          Échanger
                        </button>
                      </div>
                    </div>
                    <div className="text-[10px] text-[#7a8f7e] font-mono break-all">
                      Webhook HMAC : POST {webhookPath} (BI-Signature / secret : {c.webhook_secret || '—'})
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>

          {/* Barre d'import de fichiers */}
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2 text-xs font-semibold">
                <Upload className="w-4 h-4 text-pistache-600" />
                Import de relevé bancaire (Détection auto, CFONB 120, CAMT.053, MT940, OFX/QFX, TXT ou CSV de toute banque, Excel .xlsx) :
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-1.5 text-xs">
                  Compte
                  <input
                    list="comptes-banque"
                    value={bankAccount}
                    onChange={(e) => setBankAccount(e.target.value)}
                    title="Compte 512 de la banque de ce relevé"
                    className="w-24 num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs font-semibold"
                  />
                  <datalist id="comptes-banque">
                    {(state.bank_accounts || []).map((b: any) => (
                      <option key={b.account_num} value={b.account_num}>{b.account_label}</option>
                    ))}
                  </datalist>
                </label>
                {state.connections?.length > 0 && (
                  <select
                    value={importConnId}
                    onChange={(e) => setImportConnId(e.target.value)}
                    className="px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-[#fafbf8] text-xs"
                  >
                    <option value="">Connexion cible (auto)</option>
                    {state.connections.map((c: any) => (
                      <option key={c.id} value={String(c.id)}>
                        {c.bank_name} ({c.account_num || '512000'})
                      </option>
                    ))}
                  </select>
                )}
                <select
                  value={fmtType}
                  onChange={(e) => setFmtType(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-[#fafbf8] text-xs font-semibold"
                >
                  <option value="AUTO">AUTO (Détection automatique)</option>
                  <option value="CFONB120">CFONB 120 (jedeclare)</option>
                  <option value="CAMT053">CAMT.053 (ISO 20022 XML)</option>
                  <option value="MT940">MT940 (SWIFT)</option>
                  <option value="OFX">OFX / QFX</option>
                  <option value="CSV">TXT ou CSV bancaire</option>
                  <option value="XLSX">Excel (.xlsx)</option>
                </select>
                <label className="px-3.5 py-1.5 rounded-xl bg-[#14291a] text-white text-xs font-semibold cursor-pointer">
                  Choisir un fichier
                  <input
                    type="file"
                    accept=".txt,.xml,.sta,.mt940,.ofx,.qfx,.csv,.xlsx,.xlsm,.cfonb"
                    onChange={handleUpload}
                    className="hidden"
                  />
                </label>
              </div>
            </div>

            {importFile && (
              <FileImportPanel
                key={`${importFile.key}-${account}-${importConnId}`} // un autre compte change les doublons
                title="Import du relevé"
                file={importFile.file}
                memory="zl-banque-colonnes"
                noun={['opération', 'opérations']}
                onPreview={async (options) => {
                  const res = await api.bankStatement<{ preview: FileImportPreview }>('preview', company.id, 'CSV', importFile.file, account, connection, options)
                  return res.preview
                }}
                onImport={(options) => importStatement(importFile.file, options)}
                onClose={() => setImportFile(null)}
              />
            )}

            {lastImportReport && (
              <div className="p-3 rounded-xl bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] text-xs flex flex-wrap items-center gap-4">
                <span><strong>Fichier :</strong> {lastImportReport.filename}</span>
                <span><strong>Format détecté :</strong> {lastImportReport.format}</span>
                <span><strong>Ajoutées :</strong> {lastImportReport.inserted}</span>
                <span><strong>Doublons ignorés :</strong> {lastImportReport.skipped_duplicates}</span>
                {lastImportReport.old_balance_eur != null && (
                  <span><strong>Ouverture :</strong> {fmtEur(lastImportReport.old_balance_eur)}</span>
                )}
                {lastImportReport.new_balance_eur != null && (
                  <span><strong>Clôture :</strong> {fmtEur(lastImportReport.new_balance_eur)}</span>
                )}
                <span className={`font-bold ${lastImportReport.balance_check_ok ? 'text-pistache-700' : 'text-red-600'}`}>
                  Contrôle soldes : {lastImportReport.balance_check_ok ? 'OK ✓' : 'ÉCART'}
                </span>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Modal Ajouter / Configurer Connexion Bancaire */}
      {showConnModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4"
          onClick={() => setShowConnModal(false)}
        >
          <form
            onSubmit={handleSaveConn}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] shadow-2xl overflow-hidden text-xs"
          >
            <div className="px-5 py-4 bg-[#f5f8f1] dark:bg-forest-800 border-b border-[#e6ece0] flex items-center justify-between">
              <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                {editingConn ? `Configurer ${editingConn.bank_name}` : 'Nouvelle passerelle bancaire'}
              </h3>
              <button type="button" onClick={() => setShowConnModal(false)} className="p-1 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 max-h-[70vh] overflow-y-auto">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Fournisseur</label>
                  <select
                    disabled={Boolean(editingConn)}
                    value={connProvider}
                    onChange={(e) => setConnProvider(e.target.value as any)}
                    className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]"
                  >
                    <option value="POWENS">Powens Open Banking (API v2)</option>
                    <option value="EBICS_JEDECLARE">EBICS jedeclare.com</option>
                  </select>
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Mode</label>
                  <select
                    value={connMode}
                    onChange={(e) => setConnMode(e.target.value as any)}
                    className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]"
                  >
                    <option value="SIMULATOR">SIMULATOR (Hors-ligne)</option>
                    <option value="LIVE">LIVE (API réelle)</option>
                  </select>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Nom de la banque *</label>
                  <input required value={connBankName} onChange={(e) => setConnBankName(e.target.value)} placeholder="BNP Paribas Pro" className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Compte PCG (512*) *</label>
                  <input required value={connAccountNum} onChange={(e) => setConnAccountNum(e.target.value)} placeholder="512000" className="w-full num px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
              </div>
              <div className="grid grid-cols-3 gap-3">
                <div className="col-span-2">
                  <label className="block font-semibold text-[#5c7361] mb-1">IBAN *</label>
                  <input required value={connIban} onChange={(e) => setConnIban(e.target.value)} className="w-full num px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">BIC</label>
                  <input value={connBic} onChange={(e) => setConnBic(e.target.value)} className="w-full num px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
              </div>
              <div>
                <label className="block font-semibold text-[#5c7361] mb-1">
                  {connProvider === 'POWENS' ? 'Domaine Powens (ex. moncabinet.biapi.pro)' : 'Compte de flux jedeclare.com'}
                </label>
                <input value={connDomain} onChange={(e) => setConnDomain(e.target.value)} className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
              </div>

              {connProvider === 'POWENS' && (
                <>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block font-semibold text-[#5c7361] mb-1">Client ID</label>
                      <input value={connClientId} onChange={(e) => setConnClientId(e.target.value)} className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                    </div>
                    <div>
                      <label className="block font-semibold text-[#5c7361] mb-1">
                        Client Secret {editingConn?.has_client_secret ? '(configuré)' : ''}
                      </label>
                      <input type="password" value={connClientSecret} onChange={(e) => setConnClientSecret(e.target.value)} placeholder="Laisser vide pour conserver" className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block font-semibold text-[#5c7361] mb-1">Redirect URI</label>
                      <input value={connRedirectUri} onChange={(e) => setConnRedirectUri(e.target.value)} className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                    </div>
                    <div>
                      <label className="block font-semibold text-[#5c7361] mb-1">Powens Account ID (opt.)</label>
                      <input value={connPowensAccountId} onChange={(e) => setConnPowensAccountId(e.target.value)} className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                    </div>
                  </div>
                  <div>
                    <label className="block font-semibold text-[#5c7361] mb-1">
                      Access Token Powens {editingConn?.has_access_token ? '(enregistré ✓)' : '(optionnel si OAuth)'}
                    </label>
                    <input type="password" value={connAccessToken} onChange={(e) => setConnAccessToken(e.target.value)} placeholder="Laisser vide pour conserver" className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                  </div>
                  <div>
                    <label className="block font-semibold text-[#5c7361] mb-1">Secret HMAC Webhook (BI-Signature)</label>
                    <input value={connWebhookSecret} placeholder="Laissez vide : créé automatiquement" onChange={(e) => setConnWebhookSecret(e.target.value)} className="w-full font-mono px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                  </div>
                </>
              )}
            </div>
            <div className="px-5 py-3.5 bg-[#fafcf8] border-t border-[#eef3e8] flex justify-end gap-2">
              <button type="button" onClick={() => setShowConnModal(false)} className="px-3.5 py-2 rounded-xl border border-[#dce6d2] font-semibold cursor-pointer">
                Annuler
              </button>
              <button type="submit" className="px-4 py-2 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer">
                Enregistrer
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
