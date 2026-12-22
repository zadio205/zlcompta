import React, { useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Briefcase,
  Building2,
  FileSpreadsheet,
  Landmark,
  Plus,
  ScanLine,
  Search,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { ArchivedDossiers } from '../components/ArchivedDossiers'
import { Company, PageId } from '../types'

interface Props {
  companies: Company[]
  activeCompanyId: number | null
  onOpenDossier: (company: Company, targetPage?: PageId) => void
  onOpenNewCompany: () => void
  onOpenRepriseFec?: () => void
  canAdminister: boolean
  onReloadCompanies: () => void
}

export const PortefeuillePage: React.FC<Props> = ({
  companies,
  activeCompanyId,
  onOpenDossier,
  onOpenNewCompany,
  onOpenRepriseFec,
  canAdminister,
  onReloadCompanies,
}) => {
  const [data, setData] = useState<any>(null)
  const [search, setSearch] = useState('')
  const [regimeFilter, setRegimeFilter] = useState('')

  useEffect(() => {
    api.getCabinetPortfolio().then(setData).catch(() => {})
  }, [companies])

  const archive = async (companyId: number, name: string) => {
    if (!window.confirm(`Archiver « ${name} » ? Le dossier passe en lecture seule et quitte les listes. Vous pourrez le désarchiver.`)) return
    try {
      await api.setCompanyArchived(companyId, true)
      onReloadCompanies()
    } catch (e: any) {
      window.alert(e.message)
    }
  }

  if (!data) {
    return <div className="p-6 text-sm text-[#5c7361]">Chargement du portefeuille cabinet...</div>
  }

  const dossiers = (data.dossiers || []).filter((d: any) => {
    if (regimeFilter && d.tax_regime !== regimeFilter) return false
    if (search.trim()) {
      const q = search.toLowerCase()
      if (!`${d.name} ${d.siren} ${d.legal_form}`.toLowerCase().includes(q)) return false
    }
    return true
  })

  const openById = (companyId: number, page: PageId = 'dashboard') => {
    const found = companies.find((c) => c.id === companyId)
    if (found) onOpenDossier(found, page)
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/15 text-[11px] font-semibold text-pistache-800 dark:text-pistache-300 mb-1.5">
            <Briefcase className="w-3 h-3" />
            Pilotage Cabinet Multi-Dossiers
          </div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Portefeuille Dossiers Clients
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-0.5">
            Supervision temps réel : avancement des cycles de révision, pièces GED à traiter, suspens bancaires, brouillards et statut EDI
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {onOpenRepriseFec && (
            <button
              type="button"
              onClick={onOpenRepriseFec}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 border border-pistache-300 dark:border-pistache-600 hover:bg-pistache-200 cursor-pointer"
            >
              <FileSpreadsheet className="w-4 h-4" />
              Reprise dossier (FEC)
            </button>
          )}
          <button
            type="button"
            onClick={onOpenNewCompany}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer"
          >
            <Plus className="w-4 h-4" />
            Nouveau dossier client
          </button>
        </div>
      </div>

      {/* KPIs globaux Cabinet */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-[11px] text-[#5c7361]">Dossiers actifs</div>
          <div className="text-xl font-bold text-[#14291a] dark:text-white mt-1">{data.totals.companies_count}</div>
        </div>
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-[11px] text-[#5c7361] flex items-center gap-1">
            <ScanLine className="w-3 h-3 text-pistache-600" /> Pièces GED à traiter
          </div>
          <div className="text-xl font-bold text-[#14291a] dark:text-white mt-1">{data.totals.ged_pending}</div>
        </div>
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-[11px] text-[#5c7361] flex items-center gap-1">
            <Landmark className="w-3 h-3 text-pistache-600" /> Suspens bancaires
          </div>
          <div className="text-xl font-bold text-[#14291a] dark:text-white mt-1">{data.totals.bank_pending}</div>
        </div>
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-[11px] text-[#5c7361] flex items-center gap-1">
            <FileSpreadsheet className="w-3 h-3 text-amber-600" /> Écritures brouillard
          </div>
          <div className="text-xl font-bold text-amber-700 dark:text-amber-400 mt-1">{data.totals.draft_entries}</div>
        </div>
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-[11px] text-[#5c7361] flex items-center gap-1">
            <AlertTriangle className="w-3 h-3 text-red-600" /> Factures échues
          </div>
          <div className="text-xl font-bold text-red-700 dark:text-red-400 mt-1">{data.totals.overdue_invoices}</div>
        </div>
      </div>

      {/* Filtres */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-3.5 flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-3.5 h-3.5 text-[#7a8f7e] absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Rechercher un dossier par raison sociale, SIREN ou forme juridique..."
            className="w-full pl-8 pr-3 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
          />
        </div>
        <select
          value={regimeFilter}
          onChange={(e) => setRegimeFilter(e.target.value)}
          className="px-3 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
        >
          <option value="">Tous les régimes fiscaux</option>
          <option value="REEL_NORMAL">Réel Normal (2050-2059)</option>
          <option value="REEL_SIMPLIFIE">Réel Simplifié (2033)</option>
          <option value="BNC">BNC (2035)</option>
          <option value="SCI">SCI (2072)</option>
        </select>
      </div>

      {/* Tableau portefeuille */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-[#f6f9f2] dark:bg-forest-800/70 border-b border-[#e6ece0] dark:border-forest-800 text-[#5c7361]">
                <th className="text-left px-4 py-3">Dossier / SIREN</th>
                <th className="hidden md:table-cell text-left px-3 py-3">Régime &amp; TVA</th>
                <th className="text-right px-3 py-3">CA HT / Résultat</th>
                <th className="hidden md:table-cell text-left px-3 py-3 w-44">Révision (A→J)</th>
                <th className="text-center px-3 py-3">Production en attente</th>
                <th className="hidden md:table-cell text-left px-3 py-3">Dernier EDI</th>
                <th className="hidden md:table-cell text-right px-4 py-3">Accès rapide</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {dossiers.map((d: any) => {
                const isActive = d.company_id === activeCompanyId
                return (
                  <tr
                    key={d.company_id}
                    className={`hover:bg-[#f9fbf6] dark:hover:bg-forest-800/40 ${
                      isActive ? 'bg-pistache-50/40 dark:bg-pistache-500/5' : ''
                    }`}
                  >
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        <Building2 className="w-4 h-4 text-pistache-600 shrink-0" />
                        <div>
                          <button
                            type="button"
                            onClick={() => openById(d.company_id, 'dashboard')}
                            className="font-bold text-[#14291a] dark:text-white hover:underline cursor-pointer text-left"
                          >
                            {d.name}
                          </button>
                          <div className="text-[11px] text-[#5c7361] font-mono">
                            {d.legal_form} • {d.siren} • Ex. {d.active_millesime || '—'}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="hidden md:table-cell px-3 py-3">
                      <div className="font-semibold">{d.tax_regime} ({d.tax_system})</div>
                      <div className="text-[11px] text-[#5c7361]">{d.tva_regime}</div>
                    </td>
                    <td className="px-3 py-3 text-right font-mono">
                      <div className="font-bold">{fmtEur(d.ca_ht)}</div>
                      <div className={`text-[11px] ${d.resultat_net >= 0 ? 'text-pistache-700' : 'text-red-600'}`}>
                        RN : {fmtEur(d.resultat_net)}
                      </div>
                    </td>
                    <td className="hidden md:table-cell px-3 py-3">
                      <div className="flex items-center justify-between text-[11px] mb-1">
                        <span className="font-semibold">{d.revision_pct}%</span>
                        <span className="text-[#5c7361]">{d.revision_validated}/{d.revision_total} cycles</span>
                      </div>
                      <div className="h-2 rounded-full bg-[#e6ece0] dark:bg-forest-800 overflow-hidden">
                        <div
                          className="h-full bg-pistache-600 rounded-full transition-all"
                          style={{ width: `${Math.min(100, d.revision_pct)}%` }}
                        />
                      </div>
                    </td>
                    <td className="px-3 py-3">
                      <div className="flex flex-wrap items-center justify-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => openById(d.company_id, 'ged_ocr')}
                          className={`px-2 py-0.5 rounded-full text-[10px] font-semibold cursor-pointer ${
                            d.ged_pending > 0 ? 'bg-amber-100 text-amber-800' : 'bg-[#eef3e8] text-[#5c7361]'
                          }`}
                        >
                          GED : {d.ged_pending}
                        </button>
                        <button
                          type="button"
                          onClick={() => openById(d.company_id, 'banque')}
                          className={`px-2 py-0.5 rounded-full text-[10px] font-semibold cursor-pointer ${
                            d.bank_pending > 0 ? 'bg-sky-100 text-sky-800' : 'bg-[#eef3e8] text-[#5c7361]'
                          }`}
                        >
                          Banque : {d.bank_pending}
                        </button>
                        <button
                          type="button"
                          onClick={() => openById(d.company_id, 'saisie')}
                          className={`px-2 py-0.5 rounded-full text-[10px] font-semibold cursor-pointer ${
                            d.draft_entries > 0 ? 'bg-orange-100 text-orange-800' : 'bg-[#eef3e8] text-[#5c7361]'
                          }`}
                        >
                          Brouillards : {d.draft_entries}
                        </button>
                      </div>
                    </td>
                    <td className="hidden md:table-cell px-3 py-3">
                      {d.last_edi_status ? (
                        <span
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                            d.last_edi_kind === 'REEL' ? 'bg-pistache-100 text-pistache-800' : 'bg-[#eef3e8] text-[#5c7361]'
                          }`}
                        >
                          {d.last_edi_label || d.last_edi_status}
                        </span>
                      ) : (
                        <span className="text-[11px] text-[#7a8f7e]">Non télétransmis</span>
                      )}
                    </td>
                    <td className="hidden md:table-cell px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => openById(d.company_id, 'revision')}
                          className="px-2.5 py-1 rounded-lg border border-[#dfe8d5] text-[11px] font-semibold hover:bg-[#f4f7f0] cursor-pointer"
                        >
                          Réviser
                        </button>
                        {canAdminister && (
                          <button
                            type="button"
                            onClick={() => archive(d.company_id, d.name)}
                            className="px-2.5 py-1 rounded-lg border border-[#dfe8d5] text-[11px] font-semibold hover:bg-[#f4f7f0] cursor-pointer"
                          >
                            Archiver
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => openById(d.company_id, 'dashboard')}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#14291a] text-white text-[11px] font-semibold hover:opacity-90 cursor-pointer"
                        >
                          Ouvrir <ArrowRight className="w-3 h-3" />
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      <ArchivedDossiers
        companies={companies.filter((c) => c.archived_at)}
        canAdminister={canAdminister}
        onOpen={(c) => onOpenDossier(c, 'dashboard')}
        onChanged={onReloadCompanies}
      />
    </div>
  )
}
