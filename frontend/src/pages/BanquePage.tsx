import React, { useEffect, useState } from 'react'
import {
  CheckCircle2,
  Clock,
  Download,
  Landmark,
  Link2,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  Upload,
  Zap,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'
import { FRENCH_TVA_RATES, formatTvaRate, parseTvaRate } from '../utils/tvaRates'

interface Props {
  company: Company
  fy: FiscalYear
}

export const BanquePage: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<'TXS' | 'RULES' | 'GATEWAYS'>('TXS')
  const [state, setState] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const [bankAccount, setBankAccount] = useState('512000')
  const [fmtType, setFmtType] = useState('CFONB120')
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [accountOverrides, setAccountOverrides] = useState<Record<number, string>>({})
  const [filterMode, setFilterMode] = useState<'ALL' | 'PENDING' | 'RECONCILED'>('ALL')

  // Nouvelle règle d'affectation bancaire
  const [ruleKw, setRuleKw] = useState('')
  const [ruleAcc, setRuleAcc] = useState('626000')
  const [ruleTva, setRuleTva] = useState('20')
  const [ruleLabel, setRuleLabel] = useState('')

  const load = () => {
    api.getBankingState(company.id, fy.id).then((res) => {
      setState(res)
      setSelectedIds([])
    })
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const handleSync = async (connId: number) => {
    setMsg('')
    try {
      const res = await api.syncBankConnection(company.id, connId)
      setMsg(
        `Simulation : aucun lien avec une vraie banque. ` +
        (res.provider === 'POWENS'
          ? `Powens Open Banking synchronisé : ${res.inserted} mouvement(s) importé(s), ${res.skipped_duplicates} doublon(s) ignoré(s).`
          : `EBICS jedeclare.com (${res.statement_report.format}) synchronisé : ${res.inserted} mouvement(s), contrôle soldes : ${res.statement_report.balance_check_ok ? 'OK ✓' : 'ÉCART'}.`)
      )
      load()
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const handleBook = async (tx: any, overrideAcc?: string, matchedDocId?: number) => {
    setMsg('')
    try {
      const acc = overrideAcc || accountOverrides[tx.id] || tx.suggested_account
      const res = await api.bookBankBatch(company.id, {
        fiscal_year_id: fy.id,
        items: [{ tx_id: tx.id, target_account: acc, matched_doc_id: matchedDocId }],
      })
      if (res.booked_count > 0) {
        setMsg(
          matchedDocId
            ? `Opération rapprochée avec la facture et comptabilisée (${res.booked[0].ecriture_num}) ✓`
            : `Opération comptabilisée en journal BQ (${res.booked[0].ecriture_num}) ✓`
        )
      } else if (res.errors?.length) {
        setMsg(res.errors[0].detail)
      }
      load()
    } catch (err: any) {
      setMsg(err.message)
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
      }))
    if (!items.length) return
    try {
      const res = await api.bookBankBatch(company.id, { fiscal_year_id: fy.id, items })
      setMsg(`${res.booked_count} opération(s) rapprochée(s) et comptabilisée(s) en lot ✓`)
      load()
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = '' // permet de choisir à nouveau le même fichier corrigé
    if (!f) return
    setMsg('')
    try {
      const res = await api.importBankStatement(company.id, fmtType, f, bankAccount.trim() || '512000')
      setMsg(`Import ${res.report.format} : ${res.inserted} ligne(s) ajoutée(s), ${res.skipped_duplicates} doublon(s) ignoré(s).`)
      load()
    } catch (err: any) {
      setMsg(err.message)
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
      setRuleKw('')
      setRuleLabel('')
      setMsg(`Règle bancaire « ${ruleKw} » → ${ruleAcc} créée et appliquée aux suspens ✓`)
      load()
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const handleApplyRules = async () => {
    try {
      const res = await api.applyBankRules(company.id)
      setMsg(`Règles appliquées : ${res.updated} suggestion(s) mise(s) à jour sur ${res.checked} suspens ✓`)
      load()
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  if (!state) return <div className="p-6 text-sm text-[#5c7361]">Chargement de la passerelle bancaire...</div>

  const filteredTxs = (state.transactions || []).filter((t: any) => {
    if (filterMode === 'PENDING') return !t.reconciled
    if (filterMode === 'RECONCILED') return t.reconciled
    return true
  })

  const bookableVisible = filteredTxs.filter((t: any) => !t.reconciled && !t.is_pending)
  const toggleSelect = (id: number) =>
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Banque, Règles d'Affectation &amp; Rapprochement Automatique
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Powens Open Banking + EBICS jedeclare (CFONB 120 / CAMT.053 / MT940), règles d'imputation automatique, matching factures et validation en lot
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
            {([
              ['TXS', `Opérations (${state.mouvements_en_suspens_count} en suspens)`],
              ['RULES', `Règles (${state.rules?.length || 0})`],
              ['GATEWAYS', 'Passerelles & Imports'],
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
          <a
            href={api.getBankReconciliationPdfUrl(company.id, fy.id)}
            download
            className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white shadow-xs"
          >
            <Download className="w-3.5 h-3.5" />
            Rapprochement PDF
          </a>
        </div>
      </div>

      {msg && (
        <div className="p-3.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200">
          {msg}
        </div>
      )}

      {/* KPIs */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Solde Comptable (512000)</div>
          <div className="num text-xl font-bold mt-1">{fmtEur(state.solde_comptable_512)}</div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Solde Relevé Bancaire</div>
          <div className="num text-xl font-bold text-pistache-700 dark:text-pistache-400 mt-1">
            {fmtEur(state.solde_releve_bancaire)}
          </div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Opérations en Suspens</div>
          <div className="num text-xl font-bold mt-1">
            {state.mouvements_en_suspens_count} ({fmtEur(state.montant_suspens)})
          </div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Écart de Rapprochement</div>
          <div className="num text-xl font-bold mt-1">{fmtEur(state.ecart_rapprochement)}</div>
        </div>
      </div>

      {tab === 'TXS' && (
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
          <div className="px-5 py-3 border-b border-[#e6ece0] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              {(['ALL', 'PENDING', 'RECONCILED'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setFilterMode(m)}
                  className={`px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                    filterMode === m ? 'bg-[#14291a] text-white' : 'bg-[#f4f7f0] text-[#5c7361]'
                  }`}
                >
                  {m === 'ALL' ? 'Toutes' : m === 'PENDING' ? 'À rapprocher' : 'Rapprochées'}
                </button>
              ))}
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
                            {(state.bank_accounts || []).length > 1 && ` • ${t.bank_account}`}
                          </span>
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
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-800 font-semibold text-[11px]">
                            <CheckCircle2 className="w-3 h-3" /> Rapproché
                          </span>
                        ) : t.is_pending ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 text-[11px]">
                            <Clock className="w-3 h-3" /> En cours
                          </span>
                        ) : t.invoice_match ? (
                          <button
                            type="button"
                            onClick={() =>
                              handleBook(t, t.invoice_match.suggested_account, t.invoice_match.doc_id)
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
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'RULES' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          <div className="lg:col-span-2 rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] p-4 space-y-3">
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
                            setMsg(`Règle « ${r.keyword} » supprimée ✓`)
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

          <form onSubmit={handleAddRule} className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] p-4 space-y-3 text-xs h-fit">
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
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {state.connections.length === 0 && (
              <div className="lg:col-span-2 p-4 rounded-2xl border border-[#e6ece0] dark:border-forest-800 bg-white dark:bg-forest-900 text-xs text-[#5c7361]">
                La connexion directe à la banque n'est pas encore disponible. Importez le relevé ci-dessous.
              </div>
            )}
            {state.connections.map((c: any) => (
              <div
                key={c.id}
                className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 flex items-center justify-between gap-4 shadow-xs"
              >
                <div>
                  <div className="flex items-center gap-2">
                    <Landmark className="w-4 h-4 text-pistache-600" />
                    <span className="font-bold text-sm">{c.bank_name}</span>
                    <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-800">
                      {c.provider === 'POWENS' ? 'Powens API v2' : 'EBICS jedeclare'}
                    </span>
                    {c.simulation && (
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-100 text-amber-900">Simulation</span>
                    )}
                  </div>
                  <div className="num text-xs text-[#5c7361] mt-1">
                    IBAN : {c.iban} • Flux : {c.config_domain || 'Local'}
                  </div>
                  <div className="text-[11px] text-[#7a8f7e] mt-0.5">
                    Dernière synchro : {c.last_sync_at ? c.last_sync_at.slice(0, 19).replace('T', ' ') : 'Jamais'}
                  </div>
                </div>
                <button
                  onClick={() => handleSync(c.id)}
                  className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] text-white text-xs font-semibold hover:opacity-90 cursor-pointer shrink-0"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  {c.simulation ? 'Simuler' : 'Synchroniser'}
                </button>
              </div>
            ))}
          </div>

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-xs font-semibold">
              <Upload className="w-4 h-4 text-pistache-600" />
              Import manuel de relevé bancaire (CFONB 120, CAMT.053 XML, MT940, CSV) :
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
              <select
                value={fmtType}
                onChange={(e) => setFmtType(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-[#fafbf8] text-xs font-semibold"
              >
                <option value="CFONB120">CFONB 120 (jedeclare)</option>
                <option value="CAMT053">CAMT.053 (ISO 20022 XML)</option>
                <option value="MT940">MT940 (SWIFT)</option>
                <option value="CSV">CSV bancaire</option>
              </select>
              <label className="px-3.5 py-1.5 rounded-xl bg-[#14291a] text-white text-xs font-semibold cursor-pointer">
                Choisir un fichier
                <input type="file" onChange={handleUpload} className="hidden" />
              </label>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
