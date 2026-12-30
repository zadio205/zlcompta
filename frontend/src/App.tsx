import { Suspense, lazy, useEffect, useRef, useState } from 'react'
import { Building2, Database, KeyRound, Plus, ShieldCheck, Sparkles, Store, Upload } from 'lucide-react'
import { defaultFiscalYear } from './utils/fiscalYear'
import { api, setApiActor, writesCount } from './api/client'
import { crm, Usage } from './api/entreprise'
import { AnomaliesReport, AnomalyItem, Company, FiscalYear, LocalUser, PageId, RevisionDeepLink } from './types'
import { Sidebar } from './components/Sidebar'
import { TopBar } from './components/TopBar'
import { AnomaliesDrawer } from './components/AnomaliesDrawer'
import { NewCompanyModal } from './components/NewCompanyModal'
import { BackupRestoreModal } from './components/BackupRestoreModal'
import { McpConnectorModal } from './components/McpConnectorModal'
import { ProfileSettingsModal } from './components/ProfileSettingsModal'
import { AiAgentDrawer } from './components/AiAgentDrawer'
import { AccountsModal } from './components/AccountsModal'
import { ClientCodesModal } from './components/ClientCodesModal'
import { JoinCabinet, backToMyFiles } from './components/JoinCabinet'
import { CabinetsModal } from './components/CabinetsModal'
import { isHosted } from './utils/rights'
import type { ServerSession } from './components/AuthGate'
import { ZlLogo } from './components/ZlLogo'
import { DataCheckupBanner } from './components/DataCheckupBanner'
import { ErrorBoundary } from './components/ErrorBoundary'
import { UpkeepAlerts } from './components/UpkeepAlerts'
import { ExerciceNotice } from './components/entreprise/ExerciceNotice'
import { NewBusinessModal } from './components/entreprise/NewBusinessModal'

// Chaque écran est chargé à sa première ouverture : la connexion depuis un téléphone reste rapide.
const DashboardPage = lazy(() => import('./pages/DashboardPage').then((m) => ({ default: m.DashboardPage })))
const PortefeuillePage = lazy(() => import('./pages/PortefeuillePage').then((m) => ({ default: m.PortefeuillePage })))
const FicheClientPage = lazy(() => import('./pages/FicheClientPage').then((m) => ({ default: m.FicheClientPage })))
const CollectePage = lazy(() => import('./pages/CollectePage').then((m) => ({ default: m.CollectePage })))
const TiersFacturationPage = lazy(() => import('./pages/TiersFacturationPage').then((m) => ({ default: m.TiersFacturationPage })))
const SaisiePage = lazy(() => import('./pages/SaisiePage').then((m) => ({ default: m.SaisiePage })))
const GedOcrPage = lazy(() => import('./pages/GedOcrPage').then((m) => ({ default: m.GedOcrPage })))
const BanquePage = lazy(() => import('./pages/BanquePage').then((m) => ({ default: m.BanquePage })))
const ImmobilisationsPage = lazy(() => import('./pages/ImmobilisationsPage').then((m) => ({ default: m.ImmobilisationsPage })))
const EmpruntsAnalytiquePage = lazy(() => import('./pages/EmpruntsAnalytiquePage').then((m) => ({ default: m.EmpruntsAnalytiquePage })))
const ComptesPage = lazy(() => import('./pages/ComptesPage').then((m) => ({ default: m.ComptesPage })))
const RevisionImportsPage = lazy(() => import('./pages/RevisionImportsPage').then((m) => ({ default: m.RevisionImportsPage })))
const CrmFacturationPage = lazy(() => import('./pages/CrmFacturationPage').then((m) => ({ default: m.CrmFacturationPage })))
const TempsPage = lazy(() => import('./pages/TempsPage').then((m) => ({ default: m.TempsPage })))
const GouvernanceV3Page = lazy(() => import('./pages/GouvernanceV3Page').then((m) => ({ default: m.GouvernanceV3Page })))
const EtatsFinanciersPage = lazy(() => import('./pages/EtatsFinanciersPage').then((m) => ({ default: m.EtatsFinanciersPage })))
const FiscalHubPage = lazy(() => import('./pages/FiscalHubPage').then((m) => ({ default: m.FiscalHubPage })))
const JuridiquePage = lazy(() => import('./pages/JuridiquePage').then((m) => ({ default: m.JuridiquePage })))
const PlaquettePage = lazy(() => import('./pages/PlaquettePage').then((m) => ({ default: m.PlaquettePage })))
const EdiTeletransmissionPage = lazy(() => import('./pages/EdiTeletransmissionPage').then((m) => ({ default: m.EdiTeletransmissionPage })))
const AuditPafPage = lazy(() => import('./pages/AuditPafPage').then((m) => ({ default: m.AuditPafPage })))
const ContinuousClosePage = lazy(() => import('./pages/ContinuousClosePage').then((m) => ({ default: m.ContinuousClosePage })))
const CarbonCarePage = lazy(() => import('./pages/CarbonCarePage').then((m) => ({ default: m.CarbonCarePage })))
const FacturXPage = lazy(() => import('./pages/FacturXPage').then((m) => ({ default: m.FacturXPage })))
const VeillePage = lazy(() => import('./pages/VeillePage').then((m) => ({ default: m.VeillePage })))
const AccueilPage = lazy(() => import('./pages/entreprise/AccueilPage').then((m) => ({ default: m.AccueilPage })))
const AffairesPage = lazy(() => import('./pages/entreprise/AffairesPage').then((m) => ({ default: m.AffairesPage })))
const ClientsPage = lazy(() => import('./pages/entreprise/ClientsPage').then((m) => ({ default: m.ClientsPage })))
const AgendaPage = lazy(() => import('./pages/entreprise/AgendaPage').then((m) => ({ default: m.AgendaPage })))
const SavPage = lazy(() => import('./pages/entreprise/SavPage').then((m) => ({ default: m.SavPage })))
const VentesPage = lazy(() => import('./pages/entreprise/VentesPage').then((m) => ({ default: m.VentesPage })))
const CataloguePage = lazy(() => import('./pages/entreprise/CataloguePage').then((m) => ({ default: m.CataloguePage })))
const RelancesPage = lazy(() => import('./pages/entreprise/RelancesPage').then((m) => ({ default: m.RelancesPage })))
const AchatsPage = lazy(() => import('./pages/entreprise/AchatsPage').then((m) => ({ default: m.AchatsPage })))
const ComptablePage = lazy(() => import('./pages/entreprise/ComptablePage').then((m) => ({ default: m.ComptablePage })))
const MonEntreprisePage = lazy(() => import('./pages/entreprise/MonEntreprisePage').then((m) => ({ default: m.MonEntreprisePage })))

export function App({ session }: { session: ServerSession | null }) {
  // Sur le serveur du cabinet, sauvegardes, connecteur IA et comptes sont réservés à l'expert-comptable.
  const canAdminister = !session || session.user.role === 'EXPERT_COMPTABLE'
  const [showAccounts, setShowAccounts] = useState(false)
  const [showClientCodes, setShowClientCodes] = useState(false)
  const [codesGiven, setCodesGiven] = useState(0) // relit la collecte quand la fenêtre des codes se ferme
  const [showJoin, setShowJoin] = useState(false)
  const [companies, setCompanies] = useState<Company[]>([])
  const [users, setUsers] = useState<LocalUser[]>([])
  const [selectedUser, setSelectedUser] = useState<LocalUser | null>(session?.user ?? null)
  const [selectedCompany, setSelectedCompany] = useState<Company | null>(null)
  const [selectedFy, setSelectedFy] = useState<FiscalYear | null>(null)
  const [usage, setUsage] = useState<Usage | null>(null) // inconnue tant que l'installation n'a pas répondu
  const business = usage === 'ENTREPRISE'
  const [requestedPage, setActivePage] = useState<PageId>('dashboard')
  // Chaque version a ses écrans : en changer ramène à son accueil
  const activePage: PageId = requestedPage.startsWith('e_') === business ? requestedPage : business ? 'e_accueil' : 'dashboard'
  const [showNewBusiness, setShowNewBusiness] = useState(false)
  const [showNewCompany, setShowNewCompany] = useState(false)
  const [newCompanyMode, setNewCompanyMode] = useState<'MANUAL' | 'FEC'>('MANUAL')
  const [menuOpen, setMenuOpen] = useState(false)
  const [showBackups, setShowBackups] = useState(false)
  const [showMcp, setShowMcp] = useState(false)
  const [showCabinets, setShowCabinets] = useState(false)
  const [showProfileSettings, setShowProfileSettings] = useState(false)
  const [showAiAgent, setShowAiAgent] = useState(false)
  const [showAnomalies, setShowAnomalies] = useState(false)
  const [anomalies, setAnomalies] = useState<AnomaliesReport | null>(null)
  const anomaliesFor = useRef({ key: '', writes: 0, at: 0 })
  const [anomaliesLoading, setAnomaliesLoading] = useState(false)
  const [revisionDeepLink, setRevisionDeepLink] = useState<RevisionDeepLink | null>(null)
  const [seedingDemo, setSeedingDemo] = useState(false)
  const [loading, setLoading] = useState(true)
  const [darkMode, setDarkMode] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    document.documentElement.classList.toggle('dark', darkMode)
  }, [darkMode])

  const loadCompanies = (selectId?: number) => {
    setError('')
    // Sur le web, la version est celle de l'espace. Sur un poste, l'utilisateur peut en changer
    Promise.all([api.listCompanies(), api.listUsers(), session ? Promise.resolve<Usage>(session.usage) : crm.getUsage()])
      .then(([list, uList, installed]: [Company[], LocalUser[], Usage]) => {
        setUsage(installed)
        setCompanies(list)
        setUsers(uList)
        if (uList.length > 0 && !selectedUser) {
          setSelectedUser(uList[0])
          setApiActor(uList[0].full_name, uList[0].role)
        }
        if (list.length > 0) {
          const first = list.find((c) => !c.archived_at) || list[0]
          const target = list.find((c) => c.id === selectId) || first
          setSelectedCompany(target)
          // Un simple rafraîchissement ne change pas l'exercice affiché.
          setSelectedFy((prev) => target.fiscal_years.find((f) => f.id === prev?.id) || defaultFiscalYear(target.fiscal_years))
        } else {
          setSelectedCompany(null)
          setSelectedFy(null)
        }
      })
      .catch((err) => setError(`Impossible de joindre le backend Python ZLCompta : ${err.message}`))
      .finally(() => setLoading(false))
  }

  const switchUsage = async () => {
    const active = companies.filter((c) => !c.archived_at).length
    if (!business && active > 1) {
      window.alert(
        `La version entreprise (CRM pour TPE et PME) tient une seule entreprise, et cette installation a ${active} dossiers actifs.\n\n` +
          'Archivez les autres dans « Portefeuille Cabinet », puis revenez ici. Un dossier archivé reste consultable et se désarchive en version cabinet.'
      )
      return
    }
    try {
      await crm.setUsage(business ? 'CABINET' : 'ENTREPRISE')
      loadCompanies(selectedCompany?.id)
    } catch (err: any) {
      window.alert(err.message)
    }
  }

  const handleQuickSeedDemo = async () => {
    setSeedingDemo(true)
    setError('')
    try {
      const res = await api.seedDemoCompanies()
      const firstId = res.created?.[0]?.id
      loadCompanies(firstId)
    } catch (err: any) {
      setError(err.message || 'Impossible de charger les dossiers de démonstration.')
    } finally {
      setSeedingDemo(false)
    }
  }

  useEffect(() => {
    loadCompanies()
  }, [])

  const loadAnomalies = (companyId?: number, fyId?: number) => {
    const cid = companyId ?? selectedCompany?.id
    const fid = fyId ?? selectedFy?.id
    if (!cid || !fid) {
      setAnomalies(null)
      return
    }
    const request = { key: `${cid}-${fid}`, writes: writesCount(), at: Date.now() }
    anomaliesFor.current = request
    setAnomaliesLoading(true)
    api
      .getCompanyAnomalies(cid, fid)
      .then((res) => {
        // Une réponse en retard ne doit pas remplacer celle du dossier ouvert entre-temps
        if (anomaliesFor.current === request) setAnomalies(res)
      })
      .catch(() => {
        // Échec : le contrôle sera redemandé au prochain changement de page
        if (anomaliesFor.current === request) request.at = 0
      })
      .finally(() => {
        if (anomaliesFor.current === request) setAnomaliesLoading(false)
      })
  }

  // Le contrôle relit tout le dossier : on ne le refait en changeant de page que si quelque chose a été
  // enregistré, ou après cinq minutes (un collègue a pu travailler sur le dossier).
  useEffect(() => {
    if (business) return
    const last = anomaliesFor.current
    const upToDate =
      last.key === `${selectedCompany?.id}-${selectedFy?.id}` &&
      last.writes === writesCount() &&
      Date.now() - last.at < 5 * 60_000
    if (!upToDate) loadAnomalies()
  }, [selectedCompany?.id, selectedFy?.id, activePage, business])

  const handleNavigateToAnomaly = (item: AnomalyItem) => {
    setShowAnomalies(false)
    if (item.target_page === 'revision') {
      setRevisionDeepLink({
        tab: (item.target_tab as RevisionDeepLink['tab']) || 'CONSOLE',
        account: item.target_account,
        aux: item.target_aux,
        nonce: Date.now(),
      })
    }
    setActivePage(item.target_page)
  }

  const handleSelectCompany = (c: Company) => {
    setSelectedCompany(c)
    setSelectedFy(defaultFiscalYear(c.fiscal_years))
  }

  const handleSelectUser = (u: LocalUser) => {
    setSelectedUser(u)
    setApiActor(u.full_name, u.role)
  }

  return (
    <div className="min-h-screen flex bg-[#fafbf8] dark:bg-forest-950 text-[#14291a] dark:text-[#edf5ea] transition-colors">
      <Sidebar
        activePage={activePage}
        onNavigate={(p) => {
          setActivePage(p)
          setMenuOpen(false)
        }}
        mobileOpen={menuOpen}
        onCloseMobile={() => setMenuOpen(false)}
        users={session ? [] : users}
        onLogout={session?.logout}
        logoutLabel={session?.byInvitation ? 'Verrouiller' : undefined}
        onOpenCabinets={session?.managesCabinets ? () => setShowCabinets(true) : undefined}
        onOpenAccounts={session && canAdminister ? () => setShowAccounts(true) : undefined}
        usage={usage}
        onSwitchUsage={!session && companies.length > 0 ? switchUsage : undefined}
        onOpenClientCodes={session || business ? undefined : () => setShowClientCodes(true)}
        onJoinCabinet={session ? undefined : () => setShowJoin(true)}
        onLeaveCabinet={session?.throughApp ? backToMyFiles : undefined}
        selectedUser={selectedUser}
        onSelectUser={handleSelectUser}
        onOpenProfileSettings={() => setShowProfileSettings(true)}
      />

      <div className="flex-1 flex flex-col min-w-0">
        <TopBar
          companies={companies.filter((c) => !c.archived_at || c.id === selectedCompany?.id)}
          selectedCompany={selectedCompany}
          selectedFy={selectedFy}
          anomalies={anomalies}
          onOpenMenu={() => setMenuOpen(true)}
          onOpenAnomalies={business ? undefined : () => {
            setShowAnomalies(true)
            loadAnomalies()
          }}
          onSelectCompany={handleSelectCompany}
          onSelectFy={setSelectedFy}
          onOpenNewCompany={business ? undefined : () => {
            setNewCompanyMode('MANUAL')
            setShowNewCompany(true)
          }}
          onOpenBackups={canAdminister ? () => setShowBackups(true) : undefined}
          onOpenAiAgent={business ? undefined : () => setShowAiAgent(true)}
          onOpenMcp={canAdminister && !isHosted() ? () => setShowMcp(true) : undefined}
          darkMode={darkMode}
          onToggleDarkMode={() => setDarkMode((d) => !d)}
        />

        <main
          className={
            activePage === 'revision'
              ? 'flex-1 px-3 md:px-5 py-4 w-full min-w-0'
              : 'flex-1 p-3 md:p-6 min-w-0 max-w-[1440px] w-full mx-auto'
          }
        >
          {canAdminister && <UpkeepAlerts onOpenBackups={() => setShowBackups(true)} />}
          <DataCheckupBanner
            user={selectedUser}
            canClean={canAdminister && usage === 'CABINET'}
            nameUsage={business ? 'il apparaît à côté de ce que vous notez dans ZLCompta' : undefined}
            companies={companies}
            onNameUser={() => setShowProfileSettings(true)}
            onCleaned={() => loadCompanies(selectedCompany?.id)}
          />
          {selectedCompany?.archived_at && (
            <p className="mb-3 p-3 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 text-xs text-amber-900 dark:text-amber-200">
              <strong>{selectedCompany.name}</strong> est archivé : consultation seule. Il se désarchive depuis le Portefeuille.
            </p>
          )}
          {business && selectedCompany && (
            <ExerciceNotice
              company={selectedCompany}
              onOpened={() => {
                setSelectedFy(null)
                loadCompanies(selectedCompany.id)
              }}
            />
          )}
          <ErrorBoundary inPage resetKey={`${activePage}-${selectedCompany?.id}`}>
          <Suspense fallback={<div className="p-6 text-sm text-[#5c7361]">Ouverture de l'écran...</div>}>
            {error ? (
              <div className="p-5 rounded-2xl bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-sm text-red-700 dark:text-red-300">
                {error}
              </div>
            ) : selectedCompany && selectedFy ? (
              <>
                {activePage === 'portefeuille' && (
                  <PortefeuillePage
                    companies={companies}
                    activeCompanyId={selectedCompany.id}
                    onOpenDossier={(c, page) => {
                      handleSelectCompany(c)
                      setActivePage(page || 'dashboard')
                    }}
                    onOpenNewCompany={() => {
                      setNewCompanyMode('MANUAL')
                      setShowNewCompany(true)
                    }}
                    canAdminister={canAdminister}
                    onReloadCompanies={() => loadCompanies(selectedCompany.id)}
                    onOpenRepriseFec={() => {
                      setNewCompanyMode('FEC')
                      setShowNewCompany(true)
                    }}
                  />
                )}
                {activePage === 'dashboard' && (
                  <DashboardPage company={selectedCompany} fy={selectedFy} onNavigate={setActivePage} />
                )}
                {activePage === 'fiche_client' && (
                  <FicheClientPage
                    company={selectedCompany}
                    fy={selectedFy}
                    onReloadCompanies={() => loadCompanies(selectedCompany.id)}
                  />
                )}
                {activePage === 'espace_client' && (
                  <CollectePage
                    company={selectedCompany}
                    fy={selectedFy}
                    key={`${selectedCompany.id}-${codesGiven}`}
                    onOpenClientCodes={session ? undefined : () => setShowClientCodes(true)}
                    onOpenAccounts={session && canAdminister ? () => setShowAccounts(true) : undefined}
                    onOpenDossier={(id) => {
                      const found = companies.find((c) => c.id === id)
                      if (found) handleSelectCompany(found)
                    }}
                  />
                )}
                {activePage === 'tiers_facturation' && <TiersFacturationPage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'saisie' && <SaisiePage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'ged_ocr' && <GedOcrPage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'banque' && <BanquePage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'immobilisations' && <ImmobilisationsPage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'emprunts_ana' && <EmpruntsAnalytiquePage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'comptes' && <ComptesPage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'revision' && (
                  <RevisionImportsPage
                    company={selectedCompany}
                    fy={selectedFy}
                    deepLink={revisionDeepLink}
                  />
                )}
                {activePage === 'crm' && <CrmFacturationPage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'temps' && <TempsPage companies={companies} company={selectedCompany} user={selectedUser} />}
                {activePage === 'gouvernance' && <GouvernanceV3Page company={selectedCompany} fy={selectedFy} />}
                {activePage === 'etats' && (
                  <EtatsFinanciersPage
                    company={selectedCompany}
                    fy={selectedFy}
                    onReloadCompanies={() => loadCompanies(selectedCompany.id)}
                  />
                )}
                {activePage === 'juridique' && (
                  <JuridiquePage
                    key={`${selectedCompany.id}-${selectedFy.id}`}
                    company={selectedCompany}
                    fy={selectedFy}
                    role={selectedUser?.role}
                    onNavigate={setActivePage}
                    onOpenDossier={(companyId, fyId) => {
                      const found = companies.find((c) => c.id === companyId)
                      if (!found) return
                      setSelectedCompany(found)
                      setSelectedFy(found.fiscal_years.find((f) => f.id === fyId) || defaultFiscalYear(found.fiscal_years))
                    }}
                  />
                )}
                {activePage === 'fiscal_hub' && <FiscalHubPage company={selectedCompany} fy={selectedFy} canAdminister={canAdminister} />}
                {activePage === 'plaquette' && (
                  <PlaquettePage
                    company={selectedCompany}
                    fy={selectedFy}
                    onGoToEdi={() => setActivePage('edi')}
                  />
                )}
                {activePage === 'edi' && (
                  <EdiTeletransmissionPage
                    company={selectedCompany}
                    fy={selectedFy}
                    onGoToPlaquette={() => setActivePage('plaquette')}
                    canAdminister={canAdminister}
                  />
                )}
                {activePage === 'audit' && <AuditPafPage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'continuous' && <ContinuousClosePage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'carbon' && <CarbonCarePage company={selectedCompany} fy={selectedFy} />}
                {activePage === 'veille' && <VeillePage />}
                {activePage === 'e_accueil' && <AccueilPage company={selectedCompany} onNavigate={setActivePage} />}
                {activePage === 'e_affaires' && <AffairesPage company={selectedCompany} />}
                {activePage === 'e_clients' && <ClientsPage company={selectedCompany} />}
                {activePage === 'e_agenda' && <AgendaPage company={selectedCompany} />}
                {activePage === 'e_sav' && <SavPage company={selectedCompany} />}
                {activePage === 'e_ventes' && <VentesPage company={selectedCompany} fy={selectedFy} onRemind={() => setActivePage('e_relances')} />}
                {activePage === 'e_catalogue' && <CataloguePage company={selectedCompany} />}
                {activePage === 'e_relances' && <RelancesPage company={selectedCompany} />}
                {activePage === 'e_achats' && <AchatsPage company={selectedCompany} />}
                {activePage === 'e_comptable' && <ComptablePage company={selectedCompany} onNavigate={setActivePage} />}
                {activePage === 'e_fiche' && <MonEntreprisePage company={selectedCompany} onSaved={() => loadCompanies(selectedCompany.id)} />}
                {activePage === 'facturx' && <FacturXPage key={selectedCompany.id} company={selectedCompany} fy={selectedFy} />}
              </>
            ) : loading ? (
              <div className="p-8 text-sm text-[#5c7361]">Initialisation de ZLCompta...</div>
            ) : session && business ? (
              <div className="max-w-3xl mx-auto py-10">
                <div className="rounded-3xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-800 p-8 shadow-sm space-y-5">
                  <ZlLogo variant="badge" className="w-16 h-16 rounded-2xl p-1.5 shadow-md shadow-pistache-500/20" />
                  <div className="space-y-1">
                    <h1 className="text-2xl font-bold tracking-tight text-[#14291a] dark:text-white">Bienvenue dans ZLCompta</h1>
                    <p className="text-sm text-[#5c7361] dark:text-slate-300">
                      Clients, affaires, devis, factures, achats et relances au même endroit. Commencez par la fiche de votre entreprise.
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-3">
                    <button type="button" onClick={() => setShowNewBusiness(true)} className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer">
                      <Store className="w-4 h-4" /> Créer mon entreprise
                    </button>
                    {canAdminister && (
                      <button type="button" onClick={() => setShowBackups(true)} className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold border border-[#dfe8d5] dark:border-forest-700 hover:border-pistache-400 cursor-pointer">
                        <Upload className="w-4 h-4" /> Restaurer une sauvegarde
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ) : (
              <div className="max-w-3xl mx-auto py-10 space-y-6">
                <div className="rounded-3xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-800 p-8 shadow-sm space-y-6">
                  <div className="flex items-start gap-4">
                    <ZlLogo
                      variant="badge"
                      className="w-16 h-16 rounded-2xl p-1.5 shadow-md shadow-pistache-500/20"
                    />
                    <div className="space-y-1">
                      <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/15 text-[11px] font-semibold text-pistache-800 dark:text-pistache-300">
                        <ShieldCheck className="w-3.5 h-3.5" />
                        Édition Production • PCG 2025 (ANC 2022-06)
                      </div>
                      <h1 className="text-2xl font-bold tracking-tight text-[#14291a] dark:text-white">
                        Bienvenue dans ZLCompta
                      </h1>
                      <p className="text-sm text-[#5c7361] dark:text-slate-300">
                        {canAdminister
                          ? 'Votre base locale est vierge et prête pour la production. Créez votre premier dossier client, restaurez une sauvegarde existante ou chargez des dossiers de démonstration pour explorer la suite.'
                          : "Aucun dossier ne vous est attribué pour l'instant. Demandez à l'expert-comptable de vous donner accès à vos dossiers, ou créez-en un nouveau."}
                      </p>
                    </div>
                  </div>

                  {!session && (
                    <>
                      <button
                        type="button"
                        onClick={() => setShowNewBusiness(true)}
                        className="w-full text-left rounded-2xl p-5 border-2 border-pistache-500 bg-pistache-50 dark:bg-pistache-500/10 hover:bg-pistache-100 dark:hover:bg-pistache-500/20 transition cursor-pointer flex items-center gap-4"
                      >
                        <span className="w-10 h-10 rounded-xl bg-pistache-200 dark:bg-pistache-500/20 text-pistache-800 dark:text-pistache-300 flex items-center justify-center shrink-0">
                          <Store className="w-5 h-5" />
                        </span>
                        <span>
                          <span className="block font-bold text-base text-[#14291a] dark:text-white">Je gère mon entreprise</span>
                          <span className="block text-xs text-[#445949] dark:text-slate-300 mt-0.5">CRM pour TPE et PME : clients, affaires, devis, factures, agenda et relances.</span>
                        </span>
                      </button>
                      <h2 className="font-bold text-sm text-[#14291a] dark:text-white">Je suis un cabinet comptable</h2>
                    </>
                  )}

                  <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                    <button
                      type="button"
                      onClick={() => setShowNewCompany(true)}
                      className="text-left rounded-2xl p-5 bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-95 transition cursor-pointer flex flex-col justify-between gap-4 shadow-sm"
                    >
                      <div className="w-10 h-10 rounded-xl bg-white/15 dark:bg-forest-950/15 flex items-center justify-center">
                        <Plus className="w-5 h-5" />
                      </div>
                      <div>
                        <div className="font-bold text-sm">{canAdminister ? 'Créer mon premier dossier' : 'Créer un dossier'}</div>
                        <div className="text-xs opacity-80 mt-1">
                          SAS, SARL, EURL, BNC ou SCI avec plan comptable PCG 2025 et exercice initial.
                        </div>
                      </div>
                    </button>

                    {canAdminister && (<>
                    <button
                      type="button"
                      onClick={() => setShowBackups(true)}
                      className="text-left rounded-2xl p-5 bg-[#f6f9f2] dark:bg-forest-800 border border-[#dfe8d5] dark:border-forest-700 hover:border-pistache-400 transition cursor-pointer flex flex-col justify-between gap-4"
                    >
                      <div className="w-10 h-10 rounded-xl bg-pistache-100 dark:bg-pistache-500/15 text-pistache-700 dark:text-pistache-400 flex items-center justify-center">
                        <Upload className="w-5 h-5" />
                      </div>
                      <div>
                        <div className="font-bold text-sm text-[#14291a] dark:text-white">Restaurer une sauvegarde</div>
                        <div className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
                          Importez une archive complète (.zip) ou une base SQLite (.db) ZLCompta.
                        </div>
                      </div>
                    </button>

                    <button
                      type="button"
                      disabled={seedingDemo}
                      onClick={handleQuickSeedDemo}
                      className="text-left rounded-2xl p-5 bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 hover:border-pistache-400 transition cursor-pointer flex flex-col justify-between gap-4 disabled:opacity-60"
                    >
                      <div className="w-10 h-10 rounded-xl bg-pistache-100 dark:bg-pistache-500/15 text-pistache-700 dark:text-pistache-400 flex items-center justify-center">
                        <Sparkles className="w-5 h-5" />
                      </div>
                      <div>
                        <div className="font-bold text-sm text-[#14291a] dark:text-white">
                          {seedingDemo ? 'Création en cours...' : 'Charger les dossiers démo'}
                        </div>
                        <div className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
                          Ajoute SAS Atelier Pistache (RN) &amp; EURL Studio Verveine (RS) avec écritures.
                        </div>
                      </div>
                    </button>
                    </>)}
                  </div>

                  {!session && (
                    <button
                      type="button"
                      onClick={() => setShowJoin(true)}
                      className="w-full text-left rounded-2xl p-4 border border-[#dfe8d5] dark:border-forest-700 hover:border-pistache-400 transition cursor-pointer flex items-center gap-3"
                    >
                      <KeyRound className="w-5 h-5 text-pistache-700 dark:text-pistache-400 shrink-0" />
                      <span>
                        <span className="block font-bold text-sm text-[#14291a] dark:text-white">J&apos;ai un code d&apos;accès</span>
                        <span className="block text-xs text-[#5c7361] dark:text-slate-400">Votre cabinet vous a donné un code : ouvrez votre dossier.</span>
                      </span>
                    </button>
                  )}

                  <div className="pt-2 border-t border-[#eef3e8] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2 text-xs text-[#5c7361] dark:text-slate-400">
                    <span className="inline-flex items-center gap-1.5">
                      <Building2 className="w-3.5 h-3.5 text-pistache-600" />
                      Multi-dossiers illimités • Liasses 2033 / 2050-2059 / 2065 / 2035 / 2072 • EDI &amp; FEC
                    </span>
                    {canAdminister && (
                    <button
                      type="button"
                      onClick={() => setShowBackups(true)}
                      className="inline-flex items-center gap-1 font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer"
                    >
                      <Database className="w-3.5 h-3.5" />
                      Gérer le stockage &amp; sauvegardes
                    </button>
                    )}
                  </div>
                </div>
              </div>
            )}
          </Suspense>
          </ErrorBoundary>
        </main>
      </div>

      {showNewCompany && (
        <NewCompanyModal
          initialMode={newCompanyMode}
          companies={companies}
          onClose={() => setShowNewCompany(false)}
          onCreated={(c) => {
            setShowNewCompany(false)
            // Seul l'accueil d'une installation vide mène ici en version entreprise : ce choix-ci est celui du cabinet
            const ready = business ? crm.setUsage('CABINET') : Promise.resolve()
            ready.then(() => loadCompanies(c.id)).catch((err) => setError(err.message))
          }}
        />
      )}

      {showNewBusiness && (
        <NewBusinessModal
          onClose={() => setShowNewBusiness(false)}
          onCreated={(c) => {
            setShowNewBusiness(false)
            loadCompanies(c.id)
          }}
        />
      )}

      {showMcp && <McpConnectorModal companies={companies} business={business ? selectedCompany : null} onClose={() => setShowMcp(false)} />}

      {showBackups && (
        <BackupRestoreModal
          activeCompanyId={selectedCompany?.id}
          onClose={() => setShowBackups(false)}
          onDataChanged={(selectId) => {
            loadCompanies(selectId)
          }}
        />
      )}

      {selectedCompany && selectedFy && (
        <AnomaliesDrawer
          open={showAnomalies}
          report={anomalies}
          loading={anomaliesLoading}
          companyName={selectedCompany.name}
          millesime={selectedFy.millesime}
          onClose={() => setShowAnomalies(false)}
          onRefresh={() => loadAnomalies()}
          onNavigateToAnomaly={handleNavigateToAnomaly}
        />
      )}
      {showClientCodes && (
        <ClientCodesModal companies={companies.filter((c) => !c.archived_at)} currentCompanyId={selectedCompany?.id} onClose={() => { setShowClientCodes(false); setCodesGiven((n) => n + 1) }} />
      )}
      {showJoin && <JoinCabinet onClose={() => setShowJoin(false)} />}
      {showCabinets && <CabinetsModal onClose={() => setShowCabinets(false)} />}
      {showAccounts && session && (
        <AccountsModal companies={companies} currentUserId={session.user.id} byInvitation={session.byInvitation} business={business} onClose={() => setShowAccounts(false)} />
      )}
      <ProfileSettingsModal
        serverSession={session}
        open={showProfileSettings}
        user={selectedUser}
        onClose={() => setShowProfileSettings(false)}
        onSaved={(savedUser, isNew) => {
          setUsers((prev) =>
            isNew ? [...prev, savedUser] : prev.map((u) => (u.id === savedUser.id ? savedUser : u))
          )
          handleSelectUser(savedUser)
        }}
      />
      <AiAgentDrawer
        open={showAiAgent && !business}
        company={selectedCompany}
        fy={selectedFy}
        activePage={activePage}
        onClose={() => setShowAiAgent(false)}
        onNavigate={(p) => setActivePage(p)}
        onRefreshData={() => {
          loadAnomalies()
          if (selectedCompany) loadCompanies(selectedCompany.id)
        }}
      />
    </div>
  )
}

export default App
