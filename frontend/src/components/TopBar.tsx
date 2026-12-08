import React from 'react'
import {
  AlertOctagon,
  AlertTriangle,
  Building2,
  Calendar,
  CheckCircle2,
  Database,
  Moon,
  Plus,
  Sun,
  ShieldCheck,
  UserCheck,
  IdCard,
} from 'lucide-react'
import { AnomaliesReport, Company, FiscalYear, LocalUser } from '../types'

interface TopBarProps {
  companies: Company[]
  selectedCompany: Company | null
  selectedFy: FiscalYear | null
  users: LocalUser[]
  selectedUser: LocalUser | null
  anomalies: AnomaliesReport | null
  onOpenAnomalies: () => void
  onSelectUser: (u: LocalUser) => void
  onSelectCompany: (company: Company) => void
  onSelectFy: (fy: FiscalYear) => void
  onOpenNewCompany: () => void
  onOpenFicheClient: () => void
  onOpenBackups: () => void
  darkMode: boolean
  onToggleDarkMode: () => void
}

export const TopBar: React.FC<TopBarProps> = ({
  companies,
  selectedCompany,
  selectedFy,
  users,
  selectedUser,
  anomalies,
  onOpenAnomalies,
  onSelectUser,
  onSelectCompany,
  onSelectFy,
  onOpenNewCompany,
  onOpenFicheClient,
  onOpenBackups,
  darkMode,
  onToggleDarkMode,
}) => {
  return (
    <header className="h-12 px-5 border-b border-[#e6ece0] dark:border-forest-800 bg-white/90 dark:bg-forest-900/90 backdrop-blur-md sticky top-0 z-30 flex items-center justify-between gap-2 overflow-x-auto">
      <div className="flex items-center gap-2 min-w-0 shrink-0">
        {/* Company selector */}
        {companies.length > 0 ? (
          <div className="flex items-center gap-1.5 bg-[#f5f8f1] dark:bg-forest-800 border border-[#dfe8d5] dark:border-forest-700 rounded-lg px-2.5 py-1">
            <Building2 className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
            <select
              value={selectedCompany?.id ?? ''}
              onChange={(e) => {
                const found = companies.find((c) => c.id === Number(e.target.value))
                if (found) onSelectCompany(found)
              }}
              className="bg-transparent text-xs font-semibold text-[#14291a] dark:text-white focus:outline-none cursor-pointer max-w-[190px] truncate"
            >
              {companies.map((c) => (
                <option key={c.id} value={c.id} className="text-black">
                  {c.name} ({c.tax_regime === 'REEL_NORMAL' ? 'RN' : c.tax_regime === 'REEL_SIMPLIFIE' ? 'RS' : c.tax_regime})
                </option>
              ))}
            </select>
          </div>
        ) : (
          <div className="flex items-center gap-1.5 bg-[#f5f8f1] dark:bg-forest-800 border border-[#dfe8d5] dark:border-forest-700 rounded-lg px-2.5 py-1 text-xs font-medium text-[#5c7361] dark:text-slate-400">
            <Building2 className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
            Base vierge — aucun dossier
          </div>
        )}

        {selectedCompany && (
          <button
            onClick={onOpenFicheClient}
            title="Ouvrir la Fiche Client du dossier actif"
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-800 text-xs font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 cursor-pointer shrink-0"
          >
            <IdCard className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400" />
            Fiche
          </button>
        )}

        {/* Fiscal Year / Millésime selector */}
        {selectedCompany && (
          <div className="flex items-center gap-1.5 bg-[#f5f8f1] dark:bg-forest-800 border border-[#dfe8d5] dark:border-forest-700 rounded-lg px-2.5 py-1">
            <Calendar className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
            <select
              value={selectedFy?.id ?? ''}
              onChange={(e) => {
                const fy = selectedCompany.fiscal_years.find((f) => f.id === Number(e.target.value))
                if (fy) onSelectFy(fy)
              }}
              className="bg-transparent text-xs font-medium text-[#14291a] dark:text-white focus:outline-none cursor-pointer max-w-[180px] truncate"
            >
              {selectedCompany.fiscal_years.map((fy) => (
                <option key={fy.id} value={fy.id} className="text-black">
                  Exercice {fy.millesime} {fy.is_closed ? '🔒 Clôturé' : ''}
                </option>
              ))}
            </select>
          </div>
        )}

        {/* Live Blocking Anomalies & Warnings Center Pill */}
        {selectedCompany && selectedFy && (() => {
          const blocking = anomalies?.blocking_count ?? 0
          const warnings = anomalies?.warning_count ?? 0
          const cls =
            blocking > 0
              ? 'bg-red-50 dark:bg-red-950/50 border-red-300 dark:border-red-700 text-red-800 dark:text-red-200 hover:bg-red-100'
              : warnings > 0
                ? 'bg-amber-50 dark:bg-amber-950/40 border-amber-300 dark:border-amber-700 text-amber-900 dark:text-amber-200 hover:bg-amber-100'
                : 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-300 dark:border-pistache-600 text-pistache-900 dark:text-pistache-200 hover:bg-pistache-100'
          return (
            <button
              type="button"
              onClick={onOpenAnomalies}
              title="Ouvrir le Centre d'Anomalies Bloquantes & Alertes du dossier"
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-xs font-bold cursor-pointer transition shrink-0 ${cls}`}
            >
              {blocking > 0 ? (
                <AlertOctagon className="w-3.5 h-3.5 text-red-600 dark:text-red-400 shrink-0" />
              ) : warnings > 0 ? (
                <AlertTriangle className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
              ) : (
                <CheckCircle2 className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
              )}
              <span className="num whitespace-nowrap">
                {blocking > 0
                  ? `${blocking} bloquante${blocking > 1 ? 's' : ''}${warnings > 0 ? ` • ${warnings}` : ''}`
                  : warnings > 0
                    ? `${warnings} alerte${warnings > 1 ? 's' : ''}`
                    : '0 anomalie ✓'}
              </span>
            </button>
          )
        })()}

        {/* Active norm pill */}
        {selectedFy && (
          <div className="hidden 2xl:flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/15 text-[11px] font-semibold text-pistache-800 dark:text-pistache-300 shrink-0">
            <ShieldCheck className="w-3 h-3" />
            {selectedFy.millesime >= 2025 ? 'PCG 2025' : 'PCG 2014'}
          </div>
        )}
      </div>

      <div className="flex items-center gap-2 shrink-0">
        {/* Local Role Switcher (PAF Actor) */}
        {users.length > 0 && (
          <div className="hidden lg:flex items-center gap-1.5 bg-[#f5f8f1] dark:bg-forest-800 border border-[#dfe8d5] dark:border-forest-700 rounded-lg px-2 py-1">
            <UserCheck className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
            <select
              value={selectedUser?.id ?? ''}
              onChange={(e) => {
                const u = users.find((x) => x.id === Number(e.target.value))
                if (u) onSelectUser(u)
              }}
              className="bg-transparent text-xs font-medium text-[#14291a] dark:text-white focus:outline-none cursor-pointer max-w-[175px] truncate"
            >
              {users.map((u) => (
                <option key={u.id} value={u.id} className="text-black">
                  {u.full_name}
                </option>
              ))}
            </select>
          </div>
        )}

        <button
          type="button"
          onClick={onOpenBackups}
          title="Sauvegarde, restauration et gestion de la base de données"
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#f5f8f1] dark:bg-forest-800 text-xs font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-100 dark:hover:bg-forest-700 transition cursor-pointer whitespace-nowrap"
        >
          <Database className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400" />
          Sauvegarde
        </button>

        <button
          onClick={onOpenNewCompany}
          className="flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 transition cursor-pointer whitespace-nowrap"
        >
          <Plus className="w-3.5 h-3.5" />
          Nouveau dossier
        </button>

        <button
          onClick={onToggleDarkMode}
          title={darkMode ? 'Passer en mode clair éditorial' : 'Passer en mode sombre terminal'}
          className="p-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#f5f8f1] dark:bg-forest-800 text-[#14291a] dark:text-pistache-300 hover:bg-pistache-100 dark:hover:bg-forest-700 transition cursor-pointer"
        >
          {darkMode ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
        </button>
      </div>
    </header>
  )
}
