import React from 'react'
import {
  AlertOctagon,
  AlertTriangle,
  Bot,
  Building2,
  Calendar,
  CheckCircle2,
  Database,
  Menu,
  Moon,
  Plug,
  Plus,
  Sun,
  ShieldCheck,
} from 'lucide-react'
import { AnomaliesReport, Company, FiscalYear } from '../types'

interface TopBarProps {
  companies: Company[]
  selectedCompany: Company | null
  selectedFy: FiscalYear | null
  anomalies: AnomaliesReport | null
  /** Ouvre le menu sur petit écran, où la barre latérale est masquée. */
  onOpenMenu: () => void
  /** Absents en version entreprise : le contrôle comptable, l'agent et la création de dossiers sont des outils de cabinet. */
  onOpenAnomalies?: () => void
  onSelectCompany: (company: Company) => void
  onSelectFy: (fy: FiscalYear) => void
  onOpenNewCompany?: () => void
  onOpenBackups?: () => void
  onOpenAiAgent?: () => void
  onOpenMcp?: () => void
  darkMode: boolean
  onToggleDarkMode: () => void
}

export const TopBar: React.FC<TopBarProps> = ({
  companies,
  selectedCompany,
  selectedFy,
  anomalies,
  onOpenMenu,
  onOpenAnomalies,
  onSelectCompany,
  onSelectFy,
  onOpenNewCompany,
  onOpenBackups,
  onOpenAiAgent,
  onOpenMcp,
  darkMode,
  onToggleDarkMode,
}) => {
  return (
    <header className="h-12 px-3 md:px-5 border-b border-[#e6ece0] dark:border-forest-800 bg-white/90 dark:bg-forest-900/90 backdrop-blur-md sticky top-0 z-30 flex items-center justify-between gap-2 overflow-x-auto">
      <div className="flex items-center gap-2 min-w-0 shrink-0">
        <button
          type="button"
          onClick={onOpenMenu}
          aria-label="Ouvrir le menu"
          className="md:hidden p-2 -ml-1 rounded-lg text-[#14291a] dark:text-pistache-300 hover:bg-pistache-100 dark:hover:bg-forest-700 cursor-pointer"
        >
          <Menu className="w-5 h-5" />
        </button>

        {/* Company selector */}
        {selectedCompany && !onOpenNewCompany ? (
          <span className="text-xs font-bold truncate max-w-[140px] md:max-w-[320px]">{selectedCompany.name}</span>
        ) : companies.length > 0 ? (
          <div className="flex items-center gap-1.5 bg-[#f5f8f1] dark:bg-forest-800 border border-[#dfe8d5] dark:border-forest-700 rounded-lg px-2.5 py-1">
            <Building2 className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
            <select
              value={selectedCompany?.id ?? ''}
              onChange={(e) => {
                const found = companies.find((c) => c.id === Number(e.target.value))
                if (found) onSelectCompany(found)
              }}
              className="bg-transparent text-xs font-semibold text-[#14291a] dark:text-white focus:outline-none cursor-pointer max-w-[118px] md:max-w-[190px] truncate"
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

        {/* Fiscal Year / Millésime selector */}
        {selectedCompany && (
          <div className="flex items-center gap-1.5 bg-[#f5f8f1] dark:bg-forest-800 border border-[#dfe8d5] dark:border-forest-700 rounded-lg px-2.5 py-1">
            <Calendar className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
            <span className="hidden md:inline text-xs font-medium">Exercice</span>
            <select
              aria-label="Exercice"
              value={selectedFy?.id ?? ''}
              onChange={(e) => {
                const fy = selectedCompany.fiscal_years.find((f) => f.id === Number(e.target.value))
                if (fy) onSelectFy(fy)
              }}
              className="bg-transparent text-xs font-medium text-[#14291a] dark:text-white focus:outline-none cursor-pointer max-w-[180px] truncate"
            >
              {selectedCompany.fiscal_years.map((fy) => (
                <option key={fy.id} value={fy.id} className="text-black">
                  {fy.millesime} {fy.is_closed ? '🔒' : ''}
                </option>
              ))}
            </select>
          </div>
        )}

        {/* Live Blocking Anomalies & Warnings Center Pill */}
        {selectedCompany && selectedFy && onOpenAnomalies && (() => {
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
        {selectedFy && onOpenAnomalies && (
          <div className="hidden 2xl:flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/15 text-[11px] font-semibold text-pistache-800 dark:text-pistache-300 shrink-0">
            <ShieldCheck className="w-3 h-3" />
            {selectedFy.millesime >= 2025 ? 'PCG 2025' : 'PCG 2014'}
          </div>
        )}
      </div>

      <div className="flex items-center gap-2 shrink-0">
        {onOpenAiAgent && (
        <button
          type="button"
          onClick={onOpenAiAgent}
          title="Ouvrir l'Agent IA multi-modules (Cloud & Local)"
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-gradient-to-r from-[#14291a] to-[#234a2e] dark:from-pistache-500 dark:to-pistache-400 text-pistache-200 dark:text-forest-950 text-xs font-bold hover:opacity-95 transition cursor-pointer whitespace-nowrap shadow-2xs"
        >
          <Bot className="w-3.5 h-3.5 text-pistache-400 dark:text-forest-950" />
          Agent IA
        </button>
        )}

        {onOpenMcp && (
        <button
          type="button"
          onClick={onOpenMcp}
          title="Connecter Claude, ChatGPT, Mistral, Gemini, GLM… (serveur MCP)"
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#f5f8f1] dark:bg-forest-800 text-xs font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-100 dark:hover:bg-forest-700 transition cursor-pointer whitespace-nowrap"
        >
          <Plug className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400" />
          Connecteur IA
        </button>
        )}

        {onOpenBackups && (
        <button
          type="button"
          onClick={onOpenBackups}
          title="Sauvegarde, restauration et gestion de la base de données"
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#f5f8f1] dark:bg-forest-800 text-xs font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-100 dark:hover:bg-forest-700 transition cursor-pointer whitespace-nowrap"
        >
          <Database className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400" />
          Sauvegarde
        </button>
        )}

        {onOpenNewCompany && (
        <button
          onClick={onOpenNewCompany}
          className="flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 transition cursor-pointer whitespace-nowrap"
        >
          <Plus className="w-3.5 h-3.5" />
          Nouveau dossier
        </button>
        )}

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
