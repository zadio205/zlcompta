import React, { useState } from 'react'
import {
  LayoutDashboard,
  PenLine,
  ScanLine,
  Landmark,
  Boxes,
  BookOpen,
  ClipboardCheck,
  PieChart,
  Users,
  FileSpreadsheet,
  FileCheck2,
  Globe2,
  ShieldAlert,
  RefreshCw,
  Leaf,
  FileCode2,
  Sparkles,
  Building2,
  Briefcase,
  Receipt,
  PanelLeftClose,
  PanelLeftOpen,
} from 'lucide-react'
import { PageId } from '../types'

interface SidebarProps {
  activePage: PageId
  onNavigate: (page: PageId) => void
}

const SECTIONS: { title: string; items: { id: PageId; label: string; icon: React.ReactNode }[] }[] = [
  {
    title: 'Cabinet & Relation Client',
    items: [
      { id: 'portefeuille', label: 'Portefeuille Cabinet', icon: <Briefcase className="w-4 h-4 shrink-0" /> },
      { id: 'dashboard', label: 'Cockpit Financier', icon: <LayoutDashboard className="w-4 h-4 shrink-0" /> },
      { id: 'fiche_client', label: 'Fiche Client (Dossier)', icon: <Building2 className="w-4 h-4 shrink-0" /> },
      { id: 'crm', label: 'CRM Cabinet & Pipeline', icon: <Users className="w-4 h-4 shrink-0" /> },
    ],
  },
  {
    title: 'Production Comptable',
    items: [
      { id: 'saisie', label: 'Saisie & Journaux', icon: <PenLine className="w-4 h-4 shrink-0" /> },
      { id: 'ged_ocr', label: 'OCR Factures & GED', icon: <ScanLine className="w-4 h-4 shrink-0" /> },
      { id: 'banque', label: 'Banque & Règles', icon: <Landmark className="w-4 h-4 shrink-0" /> },
      { id: 'tiers_facturation', label: 'Tiers, Factures & Âgée', icon: <Receipt className="w-4 h-4 shrink-0" /> },
      { id: 'comptes', label: 'Balance N/N-1 & Grand Livre', icon: <BookOpen className="w-4 h-4 shrink-0" /> },
      { id: 'immobilisations', label: 'Immobilisations & 5 PDF', icon: <Boxes className="w-4 h-4 shrink-0" /> },
      { id: 'emprunts_ana', label: 'Emprunts, Analytique & Budget', icon: <PieChart className="w-4 h-4 shrink-0" /> },
    ],
  },
  {
    title: 'Révision, TVA & Fiscalité',
    items: [
      { id: 'revision', label: 'Révision, TVA & Cut-Off', icon: <ClipboardCheck className="w-4 h-4 shrink-0" /> },
      { id: 'etats', label: 'Bilan, CR, Clôture & FEC', icon: <FileSpreadsheet className="w-4 h-4 shrink-0" /> },
      { id: 'fiscal_hub', label: 'Liasse, Plaquette & EDI', icon: <FileCheck2 className="w-4 h-4 shrink-0" /> },
      { id: 'facturx', label: 'Factur-X PDF/A-3 (2026)', icon: <FileCode2 className="w-4 h-4 shrink-0" /> },
    ],
  },
  {
    title: 'Groupe, Gouvernance & IA',
    items: [
      { id: 'gouvernance', label: 'NDF/IK, Devises, Conso & LAB', icon: <Globe2 className="w-4 h-4 shrink-0" /> },
      { id: 'audit', label: 'Benford & Chaîne PAF', icon: <ShieldAlert className="w-4 h-4 shrink-0" /> },
      { id: 'continuous', label: 'Clôture Continue & Cash', icon: <RefreshCw className="w-4 h-4 shrink-0" /> },
      { id: 'carbon', label: 'Carbone & Bilan CARE', icon: <Leaf className="w-4 h-4 shrink-0" /> },
    ],
  },
]

const STORAGE_KEY = 'zl_sidebar_collapsed'

export const Sidebar: React.FC<SidebarProps> = ({ activePage, onNavigate }) => {
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) === '1'
    } catch {
      return false
    }
  })

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev
      try {
        localStorage.setItem(STORAGE_KEY, next ? '1' : '0')
      } catch {
        // ignore storage errors
      }
      return next
    })
  }

  return (
    <aside
      className={`${
        collapsed ? 'w-[72px]' : 'w-64'
      } shrink-0 border-r border-[#e6ece0] dark:border-forest-800 bg-white dark:bg-forest-900 flex flex-col justify-between min-h-screen sticky top-0 h-screen transition-all duration-200 ease-in-out`}
    >
      {/* En-tête fixe avec logo + bouton rétracter/déplier */}
      <div
        className={`shrink-0 border-b border-[#eef3e8] dark:border-forest-800/80 ${
          collapsed ? 'px-3 py-3 flex flex-col items-center gap-2.5' : 'px-4 py-3.5 flex items-center justify-between gap-2'
        }`}
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <div
            onClick={collapsed ? toggleCollapsed : undefined}
            title={collapsed ? 'Déplier le menu' : 'ZLCompta'}
            className={`w-9 h-9 rounded-xl bg-gradient-to-br from-pistache-400 via-pistache-500 to-pistache-700 flex items-center justify-center shadow-sm shadow-pistache-500/25 shrink-0 ${
              collapsed ? 'cursor-pointer hover:opacity-95' : ''
            }`}
          >
            <span className="font-bold text-white text-sm tracking-tight">ZL</span>
          </div>
          {!collapsed && (
            <div className="min-w-0">
              <div className="font-bold text-base tracking-tight text-[#14291a] dark:text-white leading-none truncate">
                ZL<span className="text-pistache-600 dark:text-pistache-400">Compta</span>
              </div>
              <div className="text-[10px] font-medium text-[#5c7361] dark:text-pistache-200/60 mt-1 flex items-center gap-1 truncate">
                <Sparkles className="w-3 h-3 text-pistache-500 shrink-0" />
                <span className="truncate">Suite Cabinet & ERP v3</span>
              </div>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={toggleCollapsed}
          aria-expanded={!collapsed}
          aria-label={collapsed ? 'Déplier la barre latérale' : 'Réduire la barre latérale'}
          title={collapsed ? 'Déplier le menu' : 'Réduire le menu'}
          className="p-1.5 rounded-lg text-[#5c7361] dark:text-slate-400 hover:text-[#14291a] dark:hover:text-white hover:bg-[#f4f7f0] dark:hover:bg-forest-800 transition-colors cursor-pointer shrink-0"
        >
          {collapsed ? <PanelLeftOpen className="w-4 h-4" /> : <PanelLeftClose className="w-4 h-4" />}
        </button>
      </div>

      {/* Navigation */}
      <div className={`flex-1 overflow-y-auto ${collapsed ? 'px-2 py-3' : 'p-3.5'}`}>
        <nav className={collapsed ? 'space-y-2' : 'space-y-4'}>
          {SECTIONS.map((sec, idx) => (
            <div key={sec.title}>
              {collapsed ? (
                idx > 0 && <div className="border-t border-[#e6ece0] dark:border-forest-800 mx-2 my-2" />
              ) : (
                <div className="px-2.5 mb-1.5 text-[10px] font-semibold uppercase tracking-widest text-[#7a8f7e] dark:text-pistache-200/45 truncate">
                  {sec.title}
                </div>
              )}
              <div className="space-y-0.5">
                {sec.items.map((item) => {
                  const active = activePage === item.id
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => onNavigate(item.id)}
                      title={collapsed ? item.label : undefined}
                      aria-label={item.label}
                      className={`w-full flex items-center ${
                        collapsed ? 'justify-center px-0 py-2.5' : 'gap-2.5 px-2.5 py-2'
                      } rounded-xl text-xs font-medium transition-all cursor-pointer ${
                        active
                          ? 'bg-pistache-100/90 dark:bg-pistache-500/15 text-[#14291a] dark:text-pistache-300 shadow-[inset_0_0_0_1px_rgba(132,204,22,0.35)]'
                          : 'text-[#445949] dark:text-slate-300 hover:bg-[#f4f7f0] dark:hover:bg-forest-800/70'
                      }`}
                    >
                      <span className={active ? 'text-pistache-700 dark:text-pistache-400' : 'text-[#6c8270] dark:text-slate-400'}>
                        {item.icon}
                      </span>
                      {!collapsed && <span className="truncate">{item.label}</span>}
                    </button>
                  )
                })}
              </div>
            </div>
          ))}
        </nav>
      </div>

      {/* Pied de sidebar */}
      <div className="shrink-0 p-3 border-t border-[#e6ece0] dark:border-forest-800">
        {collapsed ? (
          <div
            title="PCG 2025 • PAF Actif"
            className="rounded-xl bg-[#f6f9f2] dark:bg-forest-800/60 p-2.5 border border-[#e3ecd9] dark:border-forest-700 flex items-center justify-center"
          >
            <span className="w-2.5 h-2.5 rounded-full bg-pistache-500 animate-pulse" />
          </div>
        ) : (
          <div className="rounded-xl bg-[#f6f9f2] dark:bg-forest-800/60 p-2.5 border border-[#e3ecd9] dark:border-forest-700 text-[11px] flex items-center justify-between">
            <span className="font-semibold truncate">PCG 2025 • PAF</span>
            <span className="flex items-center gap-1 text-pistache-700 dark:text-pistache-400 font-semibold shrink-0">
              <span className="w-2 h-2 rounded-full bg-pistache-500 animate-pulse" /> Actif
            </span>
          </div>
        )}
      </div>
    </aside>
  )
}
