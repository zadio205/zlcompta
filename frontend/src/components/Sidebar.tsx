import React, { useEffect, useRef, useState } from 'react'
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
  Newspaper,
  FileCode2,
  Sparkles,
  Building2,
  Briefcase,
  Clock,
  Gavel,
  Receipt,
  ShoppingCart,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  ChevronsUpDown,
  Check,
  LogOut,
  Inbox,
  KeyRound,
  Link2,
  ArrowLeftRight,
  BellRing,
  CalendarDays,
  Handshake,
  LifeBuoy,
  Send,
  Package,
  Zap,
} from 'lucide-react'
import type { Usage } from '../api/entreprise'
import { LocalUser, PageId } from '../types'
import { getCleanDisplayName, getUserInitials } from './ProfileSettingsModal'
import { ZlLogo } from './ZlLogo'

interface SidebarProps {
  activePage: PageId
  onNavigate: (page: PageId) => void
  users: LocalUser[]
  selectedUser: LocalUser | null
  onSelectUser: (u: LocalUser) => void
  onOpenProfileSettings: () => void
  /** Mode serveur uniquement. */
  onLogout?: () => void
  logoutLabel?: string
  onOpenCabinets?: () => void
  onOpenAccounts?: () => void
  /** Application de bureau uniquement. */
  onOpenClientCodes?: () => void
  onJoinCabinet?: () => void
  /** Application reliée à un cabinet uniquement. */
  onLeaveCabinet?: () => void
  /** Petit écran : le menu s'ouvre par-dessus la page. */
  mobileOpen: boolean
  onCloseMobile: () => void
  /** Nul le temps de la lire : le menu attend, plutôt que de montrer celui de l'autre version. */
  usage: Usage | null
  /** Passe à l'autre version ; absent quand l'installation ne peut pas changer. */
  onSwitchUsage?: () => void
}

const ROLE_LABELS: Record<string, string> = {
  EXPERT_COMPTABLE: 'Expert-Comptable',
  COLLABORATEUR: 'Collaborateur',
  DIRIGEANT: 'Dirigeant',
}

interface Section {
  title: string
  items: { id: PageId; label: string; icon: React.ReactNode }[]
}

/** TPE/PME sans cabinet : seulement vendre, facturer et se faire payer. */
const BUSINESS_SECTIONS: Section[] = [
  {
    title: 'Pilotage',
    items: [
      { id: 'e_accueil', label: 'Tableau de bord', icon: <LayoutDashboard className="w-4 h-4 shrink-0" /> },
      { id: 'e_facture_electronique', label: 'Facture électronique', icon: <Zap className="w-4 h-4 shrink-0" /> },
    ],
  },
  {
    title: 'Commercial',
    items: [
      { id: 'e_affaires', label: 'Affaires', icon: <Handshake className="w-4 h-4 shrink-0" /> },
      { id: 'e_clients', label: 'Clients', icon: <Users className="w-4 h-4 shrink-0" /> },
      { id: 'e_agenda', label: 'Agenda et tâches', icon: <CalendarDays className="w-4 h-4 shrink-0" /> },
      { id: 'e_sav', label: 'Service après-vente', icon: <LifeBuoy className="w-4 h-4 shrink-0" /> },
    ],
  },
  {
    title: 'Ventes',
    items: [
      { id: 'e_ventes', label: 'Devis et factures', icon: <Receipt className="w-4 h-4 shrink-0" /> },
      { id: 'e_catalogue', label: 'Catalogue', icon: <Package className="w-4 h-4 shrink-0" /> },
      { id: 'e_relances', label: 'Relances', icon: <BellRing className="w-4 h-4 shrink-0" /> },
    ],
  },
  {
    title: 'Achats',
    items: [{ id: 'e_achats', label: 'Factures d’achat', icon: <ShoppingCart className="w-4 h-4 shrink-0" /> }],
  },
  {
    title: 'Réglages',
    items: [
      { id: 'e_comptable', label: 'Mon comptable', icon: <Send className="w-4 h-4 shrink-0" /> },
      { id: 'e_fiche', label: 'Mon entreprise', icon: <Building2 className="w-4 h-4 shrink-0" /> },
    ],
  },
]

const SECTIONS: Section[] = [
  {
    title: 'Cabinet & Relation Client',
    items: [
      { id: 'portefeuille', label: 'Portefeuille Cabinet', icon: <Briefcase className="w-4 h-4 shrink-0" /> },
      { id: 'dashboard', label: 'Cockpit Financier', icon: <LayoutDashboard className="w-4 h-4 shrink-0" /> },
      { id: 'fiche_client', label: 'Fiche Client (Dossier)', icon: <Building2 className="w-4 h-4 shrink-0" /> },
      { id: 'espace_client', label: 'Espace Client & Pièces', icon: <Inbox className="w-4 h-4 shrink-0" /> },
      { id: 'crm', label: 'CRM Cabinet & Pipeline', icon: <Users className="w-4 h-4 shrink-0" /> },
      { id: 'temps', label: 'Temps passés', icon: <Clock className="w-4 h-4 shrink-0" /> },
      { id: 'tiers_facturation', label: 'Tiers, Factures & Âgée', icon: <Receipt className="w-4 h-4 shrink-0" /> },
    ],
  },
  {
    title: 'Production Comptable',
    items: [
      { id: 'saisie', label: 'Saisie & Journaux', icon: <PenLine className="w-4 h-4 shrink-0" /> },
      { id: 'ged_ocr', label: 'OCR Factures & GED', icon: <ScanLine className="w-4 h-4 shrink-0" /> },
      { id: 'banque', label: 'Banque & Règles', icon: <Landmark className="w-4 h-4 shrink-0" /> },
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
      { id: 'juridique', label: 'Juridique annuel', icon: <Gavel className="w-4 h-4 shrink-0" /> },
      { id: 'fiscal_hub', label: 'Liasse, Plaquette & EDI', icon: <FileCheck2 className="w-4 h-4 shrink-0" /> },
      { id: 'facturx', label: 'Factur-X PDF/A-3', icon: <FileCode2 className="w-4 h-4 shrink-0" /> },
    ],
  },
  {
    title: 'Groupe, Gouvernance & IA',
    items: [
      { id: 'gouvernance', label: 'NDF/IK, Devises, Conso & LAB', icon: <Globe2 className="w-4 h-4 shrink-0" /> },
      { id: 'audit', label: 'Benford & Chaîne PAF', icon: <ShieldAlert className="w-4 h-4 shrink-0" /> },
      { id: 'continuous', label: 'Clôture Continue & Cash', icon: <RefreshCw className="w-4 h-4 shrink-0" /> },
      { id: 'carbon', label: 'Carbone & Bilan CARE', icon: <Leaf className="w-4 h-4 shrink-0" /> },
      { id: 'veille', label: 'Veille réglementaire', icon: <Newspaper className="w-4 h-4 shrink-0" /> },
    ],
  },
]

const STORAGE_KEY = 'zl_sidebar_collapsed'

const UserAvatar: React.FC<{ user: LocalUser; size?: 'sm' | 'md' }> = ({ user, size = 'md' }) => {
  const dim = size === 'sm' ? 'w-7 h-7 text-[10px]' : 'w-9 h-9 text-xs'
  if (user.avatar_url) {
    return (
      <img
        src={user.avatar_url}
        alt={user.full_name}
        className={`${dim} rounded-full object-cover border border-pistache-400/70 shrink-0`}
      />
    )
  }
  return (
    <div
      className={`${dim} rounded-full bg-gradient-to-br from-pistache-400 via-pistache-500 to-pistache-700 text-white font-bold flex items-center justify-center shrink-0 shadow-2xs`}
    >
      {getUserInitials(user.full_name)}
    </div>
  )
}

export const Sidebar: React.FC<SidebarProps> = ({
  activePage,
  onNavigate,
  users,
  selectedUser,
  onSelectUser,
  onOpenProfileSettings,
  onLogout,
  logoutLabel = 'Se déconnecter',
  onOpenCabinets,
  onOpenAccounts,
  onOpenClientCodes,
  onJoinCabinet,
  onLeaveCabinet,
  mobileOpen,
  onCloseMobile,
  usage,
  onSwitchUsage,
}) => {
  const [collapsedPref, setCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) === '1'
    } catch {
      return false
    }
  })
  // Ouvert sur un téléphone, le menu affiche toujours les libellés
  const collapsed = collapsedPref && !mobileOpen
  const [profileMenuOpen, setProfileMenuOpen] = useState(false)
  // Sans cabinet, « Expert-Comptable » ne veut rien dire pour le dirigeant
  const roleLabel = (role: string) => (usage === 'ENTREPRISE' ? 'Version entreprise' : ROLE_LABELS[role] || role)
  const profileBoxRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!profileMenuOpen) return
    const handleOutside = (e: MouseEvent) => {
      if (profileBoxRef.current && !profileBoxRef.current.contains(e.target as Node)) {
        setProfileMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutside)
    return () => document.removeEventListener('mousedown', handleOutside)
  }, [profileMenuOpen])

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
    <>
    {mobileOpen && <div className="md:hidden fixed inset-0 z-40 bg-black/45" onClick={onCloseMobile} aria-hidden="true" />}
    <aside
      className={`${collapsed ? 'w-[72px]' : 'w-64'} ${
        mobileOpen ? 'flex fixed inset-y-0 left-0' : 'hidden'
      } md:flex md:sticky md:top-0 md:min-h-screen shrink-0 border-r border-[#e6ece0] dark:border-forest-800 bg-white dark:bg-forest-900 flex-col justify-between h-dvh transition-all duration-200 ease-in-out z-50 md:z-40`}
    >
      {/* En-tête fixe avec logo + bouton rétracter/déplier */}
      <div
        className={`shrink-0 border-b border-[#eef3e8] dark:border-forest-800/80 ${
          collapsed ? 'px-3 py-3 flex flex-col items-center gap-2.5' : 'px-4 py-3.5 flex items-center justify-between gap-2'
        }`}
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <ZlLogo
            variant="badge"
            onClick={collapsed ? toggleCollapsed : undefined}
            title={collapsed ? 'Déplier le menu' : 'ZLCompta'}
            className={`w-10 h-10 rounded-xl ${
              collapsed ? 'cursor-pointer hover:ring-2 hover:ring-pistache-400/50 transition-all' : ''
            }`}
          />
          {!collapsed && (
            <div className="min-w-0">
              <div className="font-bold text-base tracking-tight text-[#14291a] dark:text-white leading-none truncate">
                ZL<span className="text-pistache-600 dark:text-pistache-400">Compta</span>
              </div>
              <div className="text-[10px] font-medium text-[#5c7361] dark:text-pistache-200/60 mt-1 flex items-center gap-1 truncate">
                <Sparkles className="w-3 h-3 text-pistache-500 shrink-0" />
                <span className="truncate">{usage === 'ENTREPRISE' ? 'Ventes et facturation' : 'Suite Cabinet & ERP Beta'}</span>
              </div>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={mobileOpen ? onCloseMobile : toggleCollapsed}
          aria-expanded={!collapsed}
          aria-label={mobileOpen ? 'Fermer le menu' : collapsed ? 'Déplier la barre latérale' : 'Réduire la barre latérale'}
          title={mobileOpen ? 'Fermer le menu' : collapsed ? 'Déplier le menu' : 'Réduire le menu'}
          className="p-1.5 rounded-lg text-[#5c7361] dark:text-slate-400 hover:text-[#14291a] dark:hover:text-white hover:bg-[#f4f7f0] dark:hover:bg-forest-800 transition-colors cursor-pointer shrink-0"
        >
          {collapsed ? <PanelLeftOpen className="w-4 h-4" /> : <PanelLeftClose className="w-4 h-4" />}
        </button>
      </div>

      {/* Navigation */}
      <div className={`flex-1 overflow-y-auto ${collapsed ? 'px-2 py-3' : 'p-3.5'}`}>
        <nav className={collapsed ? 'space-y-2' : 'space-y-4'}>
          {(usage === 'ENTREPRISE' ? BUSINESS_SECTIONS : usage ? SECTIONS : []).map((sec, idx) => (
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

      {/* Pied de sidebar : Profil utilisateur, changement de rôle & paramètres photo */}
      {selectedUser && (
        <div
          ref={profileBoxRef}
          className="relative shrink-0 p-2.5 border-t border-[#e6ece0] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-900"
        >
          {/* Popover menu vers le haut */}
          {profileMenuOpen && (
            <div
              className={`absolute bottom-full mb-2 ${
                collapsed ? 'left-2 w-64' : 'left-2.5 right-2.5'
              } bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 rounded-2xl shadow-xl overflow-hidden z-50 text-xs`}
            >
              <div className="p-3 bg-[#f6f9f2] dark:bg-forest-800/70 border-b border-[#e6ece0] dark:border-forest-700 flex items-center gap-2.5">
                <UserAvatar user={selectedUser} size="md" />
                <div className="min-w-0 flex-1">
                  <div className="font-bold text-[#14291a] dark:text-white truncate">
                    {getCleanDisplayName(selectedUser.full_name)}
                  </div>
                  <div className="text-[10px] text-[#5c7361] dark:text-slate-400 truncate">
                    {selectedUser.email}
                  </div>
                </div>
              </div>

              <div className="p-1.5 border-b border-[#eef3e8] dark:border-forest-800">
                <button
                  type="button"
                  onClick={() => {
                    setProfileMenuOpen(false)
                    onOpenProfileSettings()
                  }}
                  className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-left font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer transition"
                >
                  <Settings className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                  <span>Paramètres du profil &amp; Photo</span>
                </button>
                {onOpenCabinets && (
                  <button
                    type="button"
                    onClick={() => {
                      setProfileMenuOpen(false)
                      onOpenCabinets()
                    }}
                    className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-left font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer transition"
                  >
                    <Building2 className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                    <span>Cabinets invités</span>
                  </button>
                )}
                {onOpenAccounts && (
                  <button
                    type="button"
                    onClick={() => {
                      setProfileMenuOpen(false)
                      onOpenAccounts()
                    }}
                    className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-left font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer transition"
                  >
                    <Users className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                    <span>Comptes du cabinet</span>
                  </button>
                )}
                {onOpenClientCodes && (
                  <button
                    type="button"
                    onClick={() => {
                      setProfileMenuOpen(false)
                      onOpenClientCodes()
                    }}
                    className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-left font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer transition"
                  >
                    <KeyRound className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                    <span>Accès des clients par code</span>
                  </button>
                )}
                {onJoinCabinet && (
                  <button
                    type="button"
                    onClick={() => {
                      setProfileMenuOpen(false)
                      onJoinCabinet()
                    }}
                    className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-left font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer transition"
                  >
                    <Link2 className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                    <span>J&apos;ai un code d&apos;accès</span>
                  </button>
                )}
                {onSwitchUsage && (
                  <button
                    type="button"
                    onClick={() => {
                      setProfileMenuOpen(false)
                      onSwitchUsage()
                    }}
                    className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-left font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer transition"
                  >
                    <ArrowLeftRight className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                    <span>{usage === 'ENTREPRISE' ? 'Passer à la version cabinet' : 'Passer à la version entreprise (CRM)'}</span>
                  </button>
                )}
                {onLeaveCabinet && (
                  <button
                    type="button"
                    onClick={() => {
                      setProfileMenuOpen(false)
                      onLeaveCabinet()
                    }}
                    className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-left font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer transition"
                  >
                    <Link2 className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                    <span>Revenir à mes dossiers</span>
                  </button>
                )}
                {onLogout && (
                  <button
                    type="button"
                    onClick={onLogout}
                    className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-left font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer transition"
                  >
                    <LogOut className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                    <span>{logoutLabel}</span>
                  </button>
                )}
              </div>

              {users.length > 0 && (
                <div className="p-1.5 max-h-48 overflow-y-auto">
                  <div className="px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-[#7a8f7e]">
                    Changer de profil
                  </div>
                  {users.map((u) => {
                    const isCurrent = u.id === selectedUser.id
                    return (
                      <button
                        key={u.id}
                        type="button"
                        onClick={() => {
                          onSelectUser(u)
                          setProfileMenuOpen(false)
                        }}
                        className={`w-full flex items-center gap-2 px-2.5 py-1.5 rounded-xl text-left cursor-pointer transition ${
                          isCurrent
                            ? 'bg-pistache-50 dark:bg-pistache-500/15 text-[#14291a] dark:text-pistache-200 font-semibold'
                            : 'text-[#445949] dark:text-slate-300 hover:bg-[#f4f7f0] dark:hover:bg-forest-800'
                        }`}
                      >
                        <UserAvatar user={u} size="sm" />
                        <div className="min-w-0 flex-1">
                          <div className="truncate leading-tight">{getCleanDisplayName(u.full_name)}</div>
                          <div className="text-[10px] text-[#7a8f7e] truncate">
                            {roleLabel(u.role)}
                          </div>
                        </div>
                        {isCurrent && <Check className="w-3.5 h-3.5 text-pistache-600 shrink-0" />}
                      </button>
                    )
                  })}
                </div>
              )}
            </div>
          )}

          {/* Bouton principal Profil en bas de sidebar */}
          <div className={`flex items-center ${collapsed ? 'justify-center' : 'gap-1.5'}`}>
            <button
              type="button"
              onClick={() => setProfileMenuOpen((o) => !o)}
              title={`${getCleanDisplayName(selectedUser.full_name)} (${roleLabel(selectedUser.role)}) — Cliquer pour ouvrir le menu du profil`}
              className={`flex-1 min-w-0 flex items-center ${
                collapsed ? 'justify-center p-1' : 'gap-2.5 p-2'
              } rounded-xl hover:bg-[#eef3e8] dark:hover:bg-forest-800 transition cursor-pointer text-left`}
            >
              <UserAvatar user={selectedUser} size="md" />
              {!collapsed && (
                <>
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-bold text-[#14291a] dark:text-white truncate leading-tight">
                      {getCleanDisplayName(selectedUser.full_name)}
                    </div>
                    <div className="text-[10px] font-medium text-[#5c7361] dark:text-pistache-200/70 truncate mt-0.5">
                      {roleLabel(selectedUser.role)}
                    </div>
                  </div>
                  <ChevronsUpDown className="w-3.5 h-3.5 text-[#7a8f7e] shrink-0" />
                </>
              )}
            </button>

            {!collapsed && (
              <button
                type="button"
                onClick={() => {
                  setProfileMenuOpen(false)
                  onOpenProfileSettings()
                }}
                title="Paramètres du profil & photo"
                aria-label="Paramètres du profil"
                className="p-2 rounded-xl text-[#5c7361] dark:text-slate-400 hover:text-[#14291a] dark:hover:text-white hover:bg-[#eef3e8] dark:hover:bg-forest-800 transition cursor-pointer shrink-0"
              >
                <Settings className="w-4 h-4" />
              </button>
            )}
          </div>
        </div>
      )}
    </aside>
    </>
  )
}
