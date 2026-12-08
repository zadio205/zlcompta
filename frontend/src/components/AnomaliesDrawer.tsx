import React, { useMemo, useState } from 'react'
import {
  AlertOctagon,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  RefreshCw,
  Search,
  ShieldCheck,
  X,
} from 'lucide-react'
import { fmtEur } from '../api/client'
import { AnomaliesReport, AnomalyItem } from '../types'

interface Props {
  open: boolean
  report: AnomaliesReport | null
  loading: boolean
  companyName: string
  millesime: number
  onClose: () => void
  onRefresh: () => void
  onNavigateToAnomaly: (item: AnomalyItem) => void
}

const CATEGORY_LABELS: Record<string, string> = {
  ALL: 'Toutes',
  COMPTABILITE: 'Comptabilité',
  TVA: 'TVA',
  FISCAL_EDI: 'Fiscal & EDI',
  REVISION: 'Révision',
  PRODUCTION: 'Production',
}

export const AnomaliesDrawer: React.FC<Props> = ({
  open,
  report,
  loading,
  companyName,
  millesime,
  onClose,
  onRefresh,
  onNavigateToAnomaly,
}) => {
  const [severityFilter, setSeverityFilter] = useState<'ALL' | 'BLOCKING' | 'WARNING'>('ALL')
  const [categoryFilter, setCategoryFilter] = useState<string>('ALL')
  const [search, setSearch] = useState('')

  const filteredItems = useMemo(() => {
    const items = report?.items || []
    return items.filter((it) => {
      if (severityFilter !== 'ALL' && it.severity !== severityFilter) return false
      if (categoryFilter !== 'ALL' && it.category !== categoryFilter) return false
      if (search.trim()) {
        const q = search.toLowerCase()
        if (!`${it.code} ${it.title} ${it.detail} ${it.category}`.toLowerCase().includes(q)) {
          return false
        }
      }
      return true
    })
  }, [report, severityFilter, categoryFilter, search])

  if (!open) return null

  const blockingCount = report?.blocking_count ?? 0
  const warningCount = report?.warning_count ?? 0
  const totalCount = report?.total_count ?? 0

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xl h-full bg-white dark:bg-forest-900 border-l border-[#dce6d2] dark:border-forest-800 shadow-2xl flex flex-col"
      >
        {/* Header */}
        <div className="px-5 py-4 border-b border-[#e6ece0] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-950/60 flex items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              {blockingCount > 0 ? (
                <AlertOctagon className="w-5 h-5 text-red-600 shrink-0" />
              ) : warningCount > 0 ? (
                <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0" />
              ) : (
                <ShieldCheck className="w-5 h-5 text-pistache-600 shrink-0" />
              )}
              <h2 className="text-base font-bold text-[#14291a] dark:text-white">
                Centre d’Anomalies &amp; Contrôles
              </h2>
            </div>
            <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-0.5">
              {companyName} • Exercice {millesime} — cliquez sur une ligne pour ouvrir directement le compte ou l’écran à corriger.
            </p>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={onRefresh}
              title="Relancer les contrôles"
              className="p-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 hover:bg-[#eef3e8] dark:hover:bg-forest-800 text-[#445949] dark:text-slate-200 cursor-pointer"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-2 rounded-xl hover:bg-black/5 dark:hover:bg-white/10 text-[#5c7361] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Summary Counters + Filters */}
        <div className="px-5 py-3.5 border-b border-[#eef3e8] dark:border-forest-800 space-y-3 bg-white dark:bg-forest-900">
          <div className="grid grid-cols-3 gap-2 text-xs">
            <button
              type="button"
              onClick={() => setSeverityFilter('BLOCKING')}
              className={`p-2.5 rounded-xl border text-left cursor-pointer transition ${
                severityFilter === 'BLOCKING'
                  ? 'bg-red-50 dark:bg-red-950/40 border-red-400 ring-1 ring-red-400'
                  : 'bg-[#fafbf8] dark:bg-forest-800 border-[#eef3e8] dark:border-forest-700 hover:border-red-300'
              }`}
            >
              <div className="text-[10px] font-bold uppercase text-red-700 dark:text-red-300">Bloquantes</div>
              <div className="num text-lg font-extrabold text-red-700 dark:text-red-300 mt-0.5">
                {blockingCount}
              </div>
            </button>

            <button
              type="button"
              onClick={() => setSeverityFilter('WARNING')}
              className={`p-2.5 rounded-xl border text-left cursor-pointer transition ${
                severityFilter === 'WARNING'
                  ? 'bg-amber-50 dark:bg-amber-950/40 border-amber-400 ring-1 ring-amber-400'
                  : 'bg-[#fafbf8] dark:bg-forest-800 border-[#eef3e8] dark:border-forest-700 hover:border-amber-300'
              }`}
            >
              <div className="text-[10px] font-bold uppercase text-amber-800 dark:text-amber-300">Alertes</div>
              <div className="num text-lg font-extrabold text-amber-800 dark:text-amber-300 mt-0.5">
                {warningCount}
              </div>
            </button>

            <button
              type="button"
              onClick={() => {
                setSeverityFilter('ALL')
                setCategoryFilter('ALL')
              }}
              className={`p-2.5 rounded-xl border text-left cursor-pointer transition ${
                severityFilter === 'ALL'
                  ? 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-400 ring-1 ring-pistache-400'
                  : 'bg-[#fafbf8] dark:bg-forest-800 border-[#eef3e8] dark:border-forest-700 hover:border-pistache-300'
              }`}
            >
              <div className="text-[10px] font-bold uppercase text-[#5c7361]">Total contrôles</div>
              <div className="num text-lg font-extrabold text-[#14291a] dark:text-white mt-0.5">
                {totalCount}
              </div>
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {(['ALL', 'COMPTABILITE', 'TVA', 'FISCAL_EDI', 'REVISION', 'PRODUCTION'] as const).map((cat) => {
              const count = cat === 'ALL' ? totalCount : (report?.categories?.[cat] ?? 0)
              return (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setCategoryFilter(cat)}
                  className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold cursor-pointer border transition ${
                    categoryFilter === cat
                      ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 border-[#14291a]'
                      : 'bg-[#f5f8f1] dark:bg-forest-800 text-[#445949] dark:text-slate-300 border-[#dce6d2] dark:border-forest-700 hover:border-pistache-400'
                  }`}
                >
                  {CATEGORY_LABELS[cat]}
                  {count > 0 && <span className="num ml-1 opacity-80">({count})</span>}
                </button>
              )
            })}
          </div>

          <div className="relative">
            <Search className="w-3.5 h-3.5 absolute left-3 top-2.5 text-[#7a8f7e]" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Rechercher un compte (ex: 471, 512), un code EDI ou un libellé..."
              className="w-full pl-8 pr-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500"
            />
          </div>
        </div>

        {/* Anomaly List */}
        <div className="flex-1 overflow-y-auto p-4 space-y-2.5">
          {loading && !report ? (
            <div className="py-16 text-center text-xs text-[#5c7361]">Analyse des anomalies en cours...</div>
          ) : filteredItems.length === 0 ? (
            <div className="py-16 px-6 text-center space-y-2">
              <div className="w-12 h-12 mx-auto rounded-2xl bg-pistache-100 dark:bg-pistache-500/20 text-pistache-700 dark:text-pistache-300 flex items-center justify-center">
                <CheckCircle2 className="w-6 h-6" />
              </div>
              <div className="text-sm font-bold text-[#14291a] dark:text-white">
                {totalCount === 0
                  ? 'Aucune anomalie détectée sur ce dossier ✓'
                  : 'Aucune anomalie ne correspond à ce filtre'}
              </div>
              <p className="text-xs text-[#5c7361]">
                {totalCount === 0
                  ? 'La balance, la TVA, les contrôles DGFiP/EDI et la révision sont propres.'
                  : 'Essayez de réinitialiser les filtres de gravité ou de catégorie.'}
              </p>
            </div>
          ) : (
            filteredItems.map((item) => {
              const isBlocking = item.severity === 'BLOCKING'
              return (
                <div
                  key={item.id}
                  className={`p-3.5 rounded-2xl border transition ${
                    isBlocking
                      ? 'bg-red-50/55 dark:bg-red-950/20 border-red-200 dark:border-red-900/60'
                      : 'bg-amber-50/45 dark:bg-amber-950/15 border-amber-200 dark:border-amber-900/50'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <span
                        className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-extrabold ${
                          isBlocking
                            ? 'bg-red-600 text-white'
                            : 'bg-amber-200 dark:bg-amber-700 text-amber-950 dark:text-amber-50'
                        }`}
                      >
                        {isBlocking ? (
                          <AlertOctagon className="w-3 h-3" />
                        ) : (
                          <AlertTriangle className="w-3 h-3" />
                        )}
                        {isBlocking ? 'BLOQUANT' : 'ALERTE'}
                      </span>
                      <span className="px-2 py-0.5 rounded-md bg-white/80 dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 text-[10px] font-bold text-[#445949] dark:text-slate-300">
                        {CATEGORY_LABELS[item.category] || item.category}
                      </span>
                      <span className="num text-[11px] font-bold text-[#14291a] dark:text-pistache-300">
                        {item.code}
                      </span>
                    </div>
                    {item.amount !== null && (
                      <span className="num text-xs font-extrabold text-[#14291a] dark:text-white shrink-0">
                        {fmtEur(item.amount)}
                      </span>
                    )}
                  </div>

                  <div className="text-xs font-bold text-[#14291a] dark:text-white mt-2">
                    {item.title}
                  </div>
                  {item.detail && (
                    <p className="text-[11px] text-[#5c7361] dark:text-slate-300 mt-0.5 leading-relaxed">
                      {item.detail}
                    </p>
                  )}

                  <div className="mt-2.5 flex justify-end">
                    <button
                      type="button"
                      onClick={() => onNavigateToAnomaly(item)}
                      className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-[11px] font-bold cursor-pointer transition ${
                        isBlocking
                          ? 'bg-red-600 hover:bg-red-700 text-white'
                          : 'bg-[#14291a] dark:bg-pistache-500 hover:opacity-90 text-white dark:text-forest-950'
                      }`}
                    >
                      {item.action_label}
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              )
            })
          )}
        </div>
      </div>
    </div>
  )
}
