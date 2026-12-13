import React from 'react'
import { ArrowRight, RefreshCw, Users, AlertTriangle } from 'lucide-react'

export type ThirdPartyFecMode = 'COLLECTIVE_ONLY' | 'AUTO_NORMALIZE' | 'KEEP_RAW'

export interface FecThirdPartyOptions {
  thirdPartyMode: ThirdPartyFecMode
  supplierRoots: string
  clientRoots: string
  targetSupplierPrefix: string
  targetClientPrefix: string
}

export const DEFAULT_FEC_THIRD_PARTY_OPTIONS: FecThirdPartyOptions = {
  thirdPartyMode: 'COLLECTIVE_ONLY',
  supplierRoots: '09,08,F,FRN,FOU',
  clientRoots: '01,C,CLI,CLT',
  targetSupplierPrefix: '',
  targetClientPrefix: '',
}

interface Props {
  analysis: any
  postImportHints?: {
    asset_lines_count?: number
    loan_accounts_164?: string[]
    leasing_accounts_612?: string[]
  } | null
  options: FecThirdPartyOptions
  loading?: boolean
  onChange: (next: FecThirdPartyOptions, refreshNow?: boolean) => void
  onRefreshPreview: () => void
}

export const FecThirdPartyRootsPanel: React.FC<Props> = ({
  analysis,
  postImportHints = null,
  options,
  loading = false,
  onChange,
  onRefreshPreview,
}) => {
  if (!analysis) return null

  const samples: any[] = analysis.mapping_samples || []
  const unclassified: string[] = analysis.unclassified_non_pcg_accounts || []

  return (
    <div className="mt-2.5 pt-2.5 border-t border-[#e3ecd9] dark:border-forest-700 space-y-2.5 text-[11px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 font-bold text-[#14291a] dark:text-white">
            <Users className="w-3.5 h-3.5 text-pistache-700" />
            Racines Clients / Fournisseurs :
          </span>
          <span className="px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-900 dark:bg-pistache-500/20 dark:text-pistache-200 text-[10px] font-bold">
            {analysis.detected_software_hint || 'Format détecté'}
          </span>
        </div>
        <button
          type="button"
          disabled={loading}
          onClick={onRefreshPreview}
          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#f3f7ee] dark:bg-forest-800 hover:bg-pistache-100 border border-[#dce6d2] dark:border-forest-700 text-[10px] font-semibold cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3 h-3 ${loading ? 'animate-spin' : ''}`} />
          Actualiser l'aperçu
        </button>
      </div>

      {/* Compteurs */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 text-[10px] text-[#445949] dark:text-slate-300 num">
        <div className="px-2 py-1 rounded-lg bg-[#f8fbf5] dark:bg-forest-950/60 border border-[#e7efe0] dark:border-forest-800">
          Fournisseurs : <strong>{analysis.suppliers_detected_count ?? 0}</strong>
          {analysis.supplier_aux_prefixes_detected?.length > 0 && (
            <span className="ml-1 text-[#5c7361]">({analysis.supplier_aux_prefixes_detected.join(', ')})</span>
          )}
        </div>
        <div className="px-2 py-1 rounded-lg bg-[#f8fbf5] dark:bg-forest-950/60 border border-[#e7efe0] dark:border-forest-800">
          Clients : <strong>{analysis.clients_detected_count ?? 0}</strong>
          {analysis.client_aux_prefixes_detected?.length > 0 && (
            <span className="ml-1 text-[#5c7361]">({analysis.client_aux_prefixes_detected.join(', ')})</span>
          )}
        </div>
        <div className="px-2 py-1 rounded-lg bg-[#f8fbf5] dark:bg-forest-950/60 border border-[#e7efe0] dark:border-forest-800">
          Sans CompAuxNum : <strong>{analysis.subaccounts_without_aux_count ?? 0}</strong>
        </div>
        <div className="px-2 py-1 rounded-lg bg-[#f8fbf5] dark:bg-forest-950/60 border border-[#e7efe0] dark:border-forest-800">
          Racines hors-PCG : <strong>{analysis.non_pcg_root_accounts_count ?? 0}</strong>
        </div>
      </div>

      {/* Mode & Racines */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
        <div>
          <label className="block text-[10px] font-semibold text-[#5c7361] mb-0.5">Traitement à l'import</label>
          <select
            value={options.thirdPartyMode}
            onChange={(e) => {
              const nextMode = e.target.value as ThirdPartyFecMode
              onChange({ ...options, thirdPartyMode: nextMode }, true)
            }}
            className="w-full px-2 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-[11px] font-medium"
          >
            <option value="COLLECTIVE_ONLY">Collectif 401/411 + Auxiliaire (Recommandé)</option>
            <option value="AUTO_NORMALIZE">Normaliser & retirer les préfixes (09/08/01/F/C)</option>
            <option value="KEEP_RAW">Conserver les comptes bruts du FEC</option>
          </select>
        </div>
        <div>
          <label className="block text-[10px] font-semibold text-[#5c7361] mb-0.5">
            Racines Fournisseurs (CSV)
          </label>
          <input
            value={options.supplierRoots}
            onChange={(e) => onChange({ ...options, supplierRoots: e.target.value })}
            placeholder="09,08,F,FRN,FOU"
            className="w-full num px-2 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-[11px]"
          />
        </div>
        <div>
          <label className="block text-[10px] font-semibold text-[#5c7361] mb-0.5">Racines Clients (CSV)</label>
          <input
            value={options.clientRoots}
            onChange={(e) => onChange({ ...options, clientRoots: e.target.value })}
            placeholder="01,C,CLI,CLT"
            className="w-full num px-2 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-[11px]"
          />
        </div>
      </div>

      {options.thirdPartyMode === 'AUTO_NORMALIZE' && (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          <div>
            <label className="block text-[10px] font-semibold text-[#5c7361] mb-0.5">
              Nouveau préfixe Fournisseur (vide = sans préfixe)
            </label>
            <input
              value={options.targetSupplierPrefix}
              onChange={(e) => onChange({ ...options, targetSupplierPrefix: e.target.value })}
              placeholder="Ex: F- ou laisser vide"
              className="w-full num px-2 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-[11px]"
            />
          </div>
          <div>
            <label className="block text-[10px] font-semibold text-[#5c7361] mb-0.5">
              Nouveau préfixe Client (vide = sans préfixe)
            </label>
            <input
              value={options.targetClientPrefix}
              onChange={(e) => onChange({ ...options, targetClientPrefix: e.target.value })}
              placeholder="Ex: C- ou laisser vide"
              className="w-full num px-2 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-[11px]"
            />
          </div>
        </div>
      )}

      {unclassified.length > 0 && (
        <div className="px-2.5 py-1.5 rounded-lg bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-amber-900 dark:text-amber-200 text-[10px] flex items-center gap-1.5">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
          <span>
            Comptes hors-PCG non reconnus : <strong className="num">{unclassified.join(', ')}</strong> — ajoutez leur
            préfixe dans Racines Fournisseurs ou Clients puis cliquez sur Actualiser l'aperçu.
          </span>
        </div>
      )}

      {samples.length > 0 && (
        <div className="max-h-28 overflow-y-auto rounded-lg border border-[#e3ecd9] dark:border-forest-700 divide-y divide-[#eef3e8] dark:divide-forest-800 bg-[#fafcf8] dark:bg-forest-950/40 text-[10px]">
          {samples.slice(0, 8).map((s, idx) => (
            <div key={idx} className="px-2 py-1 flex items-center justify-between gap-2">
              <span className="num flex items-center gap-1 truncate">
                <span className="text-[#5c7361]">
                  {s.from_account}
                  {s.from_aux ? ` / ${s.from_aux}` : ''}
                </span>
                <ArrowRight className="w-2.5 h-2.5 text-pistache-700 shrink-0" />
                <strong className="text-[#14291a] dark:text-white">
                  {s.to_account} / {s.to_aux}
                </strong>
              </span>
              <span className="shrink-0 flex items-center gap-1.5">
                <span
                  className={`px-1.5 py-0.5 rounded font-bold ${
                    s.party_type === 'FOURNISSEUR'
                      ? 'bg-amber-100 text-amber-900'
                      : 'bg-sky-100 text-sky-900'
                  }`}
                >
                  {s.party_type === 'FOURNISSEUR' ? 'FRN' : 'CLI'}
                </span>
                <span className="text-[#5c7361] truncate max-w-[130px]">{s.label}</span>
              </span>
            </div>
          ))}
        </div>
      )}

      {postImportHints &&
        ((postImportHints.asset_lines_count || 0) > 0 ||
          (postImportHints.loan_accounts_164?.length || 0) > 0 ||
          (postImportHints.leasing_accounts_612?.length || 0) > 0) && (
          <div className="px-2.5 py-1.5 rounded-lg bg-pistache-50/70 dark:bg-pistache-500/10 border border-pistache-200 dark:border-pistache-800 text-[10px] text-[#35523b] dark:text-pistache-200">
            <strong>Reprise 1-clic post-import détectée :</strong>{' '}
            {[
              (postImportHints.asset_lines_count || 0) > 0
                ? `${postImportHints.asset_lines_count} immo. (20/21/23)`
                : null,
              postImportHints.loan_accounts_164?.length
                ? `Emprunts (${postImportHints.loan_accounts_164.join(', ')})`
                : null,
              postImportHints.leasing_accounts_612?.length
                ? `Crédit-bail (${postImportHints.leasing_accounts_612.join(', ')})`
                : null,
            ]
              .filter(Boolean)
              .join(' • ')}{' '}
            — pré-créables en 1 clic dans Immobilisations &amp; Emprunts / Crédit-Bail.
          </div>
        )}
    </div>
  )
}
