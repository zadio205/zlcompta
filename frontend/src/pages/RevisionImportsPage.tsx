import React, { useEffect, useState } from 'react'
import {
  ClipboardCheck,
  Upload,
  Zap,
  CheckCircle2,
  AlertTriangle,
  MessageSquare,
  CheckSquare,
  Square,
  Link2,
  ArrowRightLeft,
  Plus,
  Download,
  FileText,
  ChevronDown,
  ChevronRight,
  BookOpenCheck,
  ArrowRight,
  ArrowLeft,
  Users,
  X,
  Calculator,
  Sparkles,
  AlertCircle,
  Send,
  SlidersHorizontal,
  Paperclip,
  Loader2,
  FileSpreadsheet,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { EdiTransmitModal } from '../components/EdiTransmitModal'
import {
  DEFAULT_FEC_THIRD_PARTY_OPTIONS,
  FecThirdPartyOptions,
  FecThirdPartyRootsPanel,
} from '../components/FecThirdPartyRootsPanel'
import { PeriodicTvaPanel } from '../components/revision/PeriodicTvaPanel'
import { RevisionInventoryProPanel } from '../components/revision/RevisionInventoryProPanel'
import { Company, FiscalYear, RevisionDeepLink } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
  deepLink?: RevisionDeepLink | null
}

export const RevisionImportsPage: React.FC<Props> = ({ company, fy, deepLink }) => {
  const [tab, setTab] = useState<'CONSOLE' | 'INVENTAIRE' | 'TVA' | 'IMPORTS'>('CONSOLE')
  const [dossier, setDossier] = useState<any>(null)
  const [materialityAmount, setMaterialityAmount] = useState<number>(500)
  const [materialityPctCa, setMaterialityPctCa] = useState<number>(1.0)
  const [onlySignificant, setOnlySignificant] = useState<boolean>(false)
  const [selectedCycleCode, setSelectedCycleCode] = useState<string>('A')
  const [rightMode, setRightMode] = useState<'ACCOUNT' | 'GUIDE'>('ACCOUNT')
  const [selectedAccountNum, setSelectedAccountNum] = useState<string | null>(null)
  const [selectedAuxNum, setSelectedAuxNum] = useState<string | null>(null)
  const [expandedCollective, setExpandedCollective] = useState<Record<string, boolean>>({ '411000': true, '401000': true })
  const [collectiveView, setCollectiveView] = useState<'AUX' | 'ALL'>('AUX')
  const [workpaper, setWorkpaper] = useState<any>(null)
  const [selectedLines, setSelectedLines] = useState<number[]>([])
  const [msg, setMsg] = useState('')

  // Account revision note & question state
  const [accNote, setAccNote] = useState('')
  const [accQuestion, setAccQuestion] = useState('')
  const [accAnswer, setAccAnswer] = useState('')

  // Cycle Revision Guide state
  const [guideItems, setGuideItems] = useState<any[]>([])
  const [cycleComment, setCycleComment] = useState('')
  const [cycleQuestion, setCycleQuestion] = useState('')

  // Quick Revision OD drawer state
  const [showOdForm, setShowOdForm] = useState(false)
  const [odType, setOdType] = useState<'CCA' | 'PCA' | 'FNP' | 'FAE' | 'PROVISION' | 'RECLASSEMENT'>('CCA')
  const [odCounterpart, setOdCounterpart] = useState('681500')
  const [odLabel, setOdLabel] = useState('')
  const [odAmount, setOdAmount] = useState('')

  // Modal de Réimputation d'une ligne (zéro window.prompt natif)
  const [reclassifyTarget, setReclassifyTarget] = useState<{ lineId: number; currentAcc: string; label?: string } | null>(null)
  const [reclassifyNewAcc, setReclassifyNewAcc] = useState('')

  // Payroll OD form
  const [payPeriod, setPayPeriod] = useState(`Décembre ${fy.millesime}`)
  const [brut, setBrut] = useState('14500')
  const [pat, setPat] = useState('5800')
  const [sal, setSal] = useState('3190')
  const [pas, setPas] = useState('1150')

  // Import FEC + Attachement documents GED par PieceRef
  const [fecFile, setFecFile] = useState<File | null>(null)
  const [fecPreview, setFecPreview] = useState<any>(null)
  const [fecAttachDocs, setFecAttachDocs] = useState(true)
  const [fecKeepValidated, setFecKeepValidated] = useState(false)
  const [fecDocs, setFecDocs] = useState<File[]>([])
  const [fecBusy, setFecBusy] = useState(false)
  const [fecReport, setFecReport] = useState<any>(null)
  const [fecTpOptions, setFecTpOptions] = useState<FecThirdPartyOptions>(DEFAULT_FEC_THIRD_PARTY_OPTIONS)
  const [fecPreviewBusy, setFecPreviewBusy] = useState(false)

  // Cadrage TVA OD generation state
  const [tvaOdPeriod, setTvaOdPeriod] = useState(`Clôture ${fy.millesime}`)
  const [tvaOdDate, setTvaOdDate] = useState(fy.end_date)
  const [tvaBusy, setTvaBusy] = useState<'' | 'CA3' | 'REGULARISATION'>('')
  const [tvaErr, setTvaErr] = useState('')
  const [tvaEdiModalOpen, setTvaEdiModalOpen] = useState(false)

  const syncCycleGuideState = (cyc: any) => {
    if (!cyc) return
    setGuideItems((cyc.guide_items || []).map((g: any) => ({ ...g })))
    setCycleComment(cyc.reviewer_comment || '')
    setCycleQuestion(cyc.client_question || '')
  }

  const loadDossier = async (
    keepAccount?: string | null,
    keepCycle?: string,
    keepMode?: 'ACCOUNT' | 'GUIDE',
    keepAux?: string | null
  ) => {
    const res = await api.getRevision(company.id, fy.id)
    setDossier(res)
    const cycCode = keepCycle || selectedCycleCode
    const cyc = res.cycles.find((c: any) => c.cycle_code === cycCode) || res.cycles[0]
    if (cyc) {
      setSelectedCycleCode(cyc.cycle_code)
      syncCycleGuideState(cyc)
      if (keepMode === 'GUIDE') {
        setRightMode('GUIDE')
        return
      }
      const targetAcc = keepAccount || (cyc.lead_sheet[0]?.account_num ?? null)
      if (targetAcc) {
        await loadAccount(targetAcc, keepAux !== undefined ? keepAux : selectedAuxNum)
      } else {
        setSelectedAccountNum(null)
        setSelectedAuxNum(null)
        setWorkpaper(null)
      }
    }
  }

  const loadAccount = async (accountNum: string, compAuxNum: string | null = null) => {
    setRightMode('ACCOUNT')
    setSelectedAccountNum(accountNum)
    setSelectedAuxNum(compAuxNum)
    setSelectedLines([])
    setShowOdForm(false)
    if (!compAuxNum) {
      setCollectiveView('AUX')
    }
    const wp = await api.getAccountWorkpaper(company.id, fy.id, accountNum, compAuxNum)
    setWorkpaper(wp)
    setAccNote(wp.revision_state.note || '')
    setAccQuestion(wp.revision_state.client_question || '')
    setAccAnswer(wp.revision_state.client_answer || '')
  }

  useEffect(() => {
    loadDossier(null, undefined, undefined, null)
    api
      .getRevisionSettings(company.id)
      .then((s) => {
        if (s && typeof s.materiality_amount === 'number') setMaterialityAmount(s.materiality_amount)
        if (s && typeof s.materiality_pct_ca === 'number') setMaterialityPctCa(s.materiality_pct_ca)
      })
      .catch(() => {})
  }, [company.id, fy.id])

  // Deep-link depuis le Centre d'Anomalies Bloquantes (ouvre directement le bon onglet / cycle / compte)
  useEffect(() => {
    if (!deepLink || !dossier) return
    if (deepLink.tab) {
      setTab(deepLink.tab)
    }
    if (deepLink.account) {
      setTab('CONSOLE')
      setOnlySignificant(false)
      const matchingCycle = dossier.cycles?.find((c: any) =>
        (c.lead_sheet || []).some((r: any) => r.account_num === deepLink.account)
      )
      if (matchingCycle) {
        setSelectedCycleCode(matchingCycle.cycle_code)
        syncCycleGuideState(matchingCycle)
      }
      if (deepLink.aux) {
        setExpandedCollective((prev) => ({ ...prev, [deepLink.account!]: true }))
      }
      loadAccount(deepLink.account, deepLink.aux ?? null)
    }
  }, [deepLink?.nonce, dossier?.cycles?.length])

  const activeCycle = dossier?.cycles.find((c: any) => c.cycle_code === selectedCycleCode) || dossier?.cycles[0]

  const handleToggleCycle = (c: any) => {
    setSelectedCycleCode(c.cycle_code)
    syncCycleGuideState(c)
    if (c.lead_sheet.length > 0) {
      loadAccount(c.lead_sheet[0].account_num, null)
    } else {
      setSelectedAccountNum(null)
      setSelectedAuxNum(null)
      setWorkpaper(null)
      setRightMode('GUIDE')
    }
  }

  const handleOpenCycleGuide = (c: any) => {
    setSelectedCycleCode(c.cycle_code)
    syncCycleGuideState(c)
    setRightMode('GUIDE')
  }

  const handleUpdateGuideAnswer = (idx: number, answer: 'OUI' | 'NON' | 'NA') => {
    setGuideItems((prev) => prev.map((it, i) => (i === idx ? { ...it, answer } : it)))
  }

  const handleUpdateGuideComment = (idx: number, comment: string) => {
    setGuideItems((prev) => prev.map((it, i) => (i === idx ? { ...it, comment } : it)))
  }

  const handleSaveCycleGuide = async (newStatus?: string) => {
    if (!activeCycle) return
    const res = await api.patchRevisionCycle(company.id, activeCycle.id, {
      status: newStatus || activeCycle.status,
      reviewer_comment: cycleComment,
      client_question: cycleQuestion,
      guide_items: guideItems,
    })
    setMsg(
      `Guide de révision Cycle ${activeCycle.cycle_code} enregistré (${res.guide_completed_count}/${res.guide_total_count} points • ${res.status}) ✓`
    )
    await loadDossier(selectedAccountNum, activeCycle.cycle_code, 'GUIDE')
  }

  const handleGoNextCycle = () => {
    if (!dossier?.cycles || !activeCycle) return
    const idx = dossier.cycles.findIndex((c: any) => c.cycle_code === activeCycle.cycle_code)
    const next = dossier.cycles[idx + 1]
    if (next) handleToggleCycle(next)
  }

  const handleSaveAccountStatus = async (newStatus: string) => {
    if (!selectedAccountNum) return
    await api.patchAccountRevision(
      company.id,
      fy.id,
      selectedAccountNum,
      {
        status: newStatus,
        note: accNote,
        client_question: accQuestion,
        client_answer: accAnswer,
      },
      selectedAuxNum
    )
    setMsg(`${selectedAuxNum ? `Tiers ${selectedAuxNum}` : `Compte ${selectedAccountNum}`} : ${newStatus} ✓`)
    await loadDossier(selectedAccountNum, selectedCycleCode, 'ACCOUNT', selectedAuxNum)
  }

  const handleTogglePoint = async (lineId: number) => {
    await api.toggleLinePointage(company.id, lineId)
    if (selectedAccountNum) {
      await loadAccount(selectedAccountNum, selectedAuxNum)
      const res = await api.getRevision(company.id, fy.id)
      setDossier(res)
    }
  }

  const handlePointAll = async (pointed: boolean) => {
    if (!selectedAccountNum) return
    await api.pointAllAccountLines(company.id, fy.id, selectedAccountNum, pointed, selectedAuxNum)
    setMsg(
      `${selectedAuxNum ? `Tiers ${selectedAuxNum}` : `Compte ${selectedAccountNum}`} : ${pointed ? 'tous les mouvements pointés ✓' : 'pointage retiré'}`
    )
    await loadDossier(selectedAccountNum, selectedCycleCode, 'ACCOUNT', selectedAuxNum)
  }

  const handleLettrageSelected = async () => {
    setMsg('')
    try {
      const res = await api.applyLettrage(company.id, selectedLines)
      setMsg(`Lettrage ${res.letter_code} appliqué (${fmtEur(res.amount)}) ✓`)
      if (selectedAccountNum) await loadDossier(selectedAccountNum, selectedCycleCode, 'ACCOUNT', selectedAuxNum)
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const openReclassifyModal = (lineId: number, currentAcc: string, label?: string) => {
    setReclassifyTarget({ lineId, currentAcc, label })
    setReclassifyNewAcc(currentAcc)
  }

  const handleConfirmReclassify = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!reclassifyTarget) return
    const nextAcc = reclassifyNewAcc.trim()
    if (!nextAcc || nextAcc === reclassifyTarget.currentAcc) {
      setReclassifyTarget(null)
      return
    }
    setMsg('')
    try {
      const res = await api.reclassifyLine(company.id, reclassifyTarget.lineId, nextAcc)
      setMsg(`Ligne réimputée : ${res.from_account} → ${res.to_account} ✓`)
      setReclassifyTarget(null)
      await loadDossier(selectedAccountNum, selectedCycleCode, 'ACCOUNT', selectedAuxNum)
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const handlePostOd = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedAccountNum) return
    setMsg('')
    try {
      const res = await api.postRevisionOd(company.id, {
        fiscal_year_id: fy.id,
        od_type: odType,
        account_num: selectedAccountNum,
        counterpart_account: odCounterpart,
        label: odLabel || `Régularisation ${odType} sur ${selectedAccountNum}`,
        amount_ht: parseFloat(odAmount) || 0,
        tva_rate: odType === 'FNP' || odType === 'FAE' ? 20 : 0,
      })
      setMsg(`OD de révision (${res.od_type}) passée : ${res.ecriture_num} ✓`)
      setShowOdForm(false)
      setOdLabel('')
      setOdAmount('')
      await loadDossier(selectedAccountNum, selectedCycleCode, 'ACCOUNT', selectedAuxNum)
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const refreshFecPreview = async (f: File, opts: FecThirdPartyOptions, clearOnErr = false) => {
    setFecPreviewBusy(true)
    try {
      const prev = await api.previewFec(f, opts)
      setFecPreview(prev)
    } catch (err: any) {
      setMsg(err.message || 'Fichier FEC invalide.')
      if (clearOnErr) {
        setFecFile(null)
        setFecPreview(null)
      }
    } finally {
      setFecPreviewBusy(false)
    }
  }

  const handleSelectFecFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    setFecFile(f)
    setFecReport(null)
    setMsg('')
    await refreshFecPreview(f, fecTpOptions, true)
  }

  const handleAddFecDocs = (e: React.ChangeEvent<HTMLInputElement>) => {
    const list = Array.from(e.target.files || [])
    e.target.value = ''
    if (!list.length) return
    setFecAttachDocs(true)
    setFecDocs((prev) => {
      const existing = new Set(prev.map((x) => x.name))
      return [...prev, ...list.filter((f) => !existing.has(f.name))]
    })
  }

  const handleRunFecImport = async () => {
    if (!fecFile) return
    setFecBusy(true)
    setMsg('')
    try {
      const res = await api.importFec(company.id, fy.id, fecFile, {
        attachDocuments: fecAttachDocs && fecDocs.length > 0,
        documents: fecDocs,
        keepValidated: fecKeepValidated,
        thirdPartyMode: fecTpOptions.thirdPartyMode,
        supplierRoots: fecTpOptions.supplierRoots,
        clientRoots: fecTpOptions.clientRoots,
        targetSupplierPrefix: fecTpOptions.targetSupplierPrefix,
        targetClientPrefix: fecTpOptions.targetClientPrefix,
      })
      setFecReport(res)
      setMsg(
        `Import FEC terminé : ${res.imported_entries} écritures (${res.imported_lines} lignes)` +
          (res.already_present > 0 ? ` • ${res.already_present} déjà présente(s), non reprise(s)` : '') +
          (res.skipped_entries > res.already_present ? ` • ${res.skipped_entries - res.already_present} écriture(s) refusée(s), voir le rapport` : '') +
          (res.attached_documents_count > 0 ? ` • ${res.attached_documents_count} document(s) rattaché(s) sur PieceRef ✓` : ' ✓')
      )
      setFecFile(null)
      setFecPreview(null)
      setFecDocs([])
      loadDossier()
    } catch (err: any) {
      setMsg(err.message || 'Erreur import FEC.')
    } finally {
      setFecBusy(false)
    }
  }

  const handlePayroll = async (e: React.FormEvent) => {
    e.preventDefault()
    const res = await api.importPayroll(company.id, {
      fiscal_year_id: fy.id,
      period_label: payPeriod,
      od_date: fy.end_date,
      salaires_bruts: parseFloat(brut) || 0,
      charges_patronales: parseFloat(pat) || 0,
      charges_salariales: parseFloat(sal) || 0,
      pas_impot_source: parseFloat(pas) || 0,
    })
    setMsg(`OD de Paie Silae/DSN comptabilisée (${res.ecriture_num}) — Net : ${fmtEur(res.net_a_payer)} ✓`)
    loadDossier()
  }

  const handleAutoLettrage = async () => {
    const res = await api.autoLettrage(company.id, fy.id)
    setMsg(`Lettrage auto : ${res.matched_pairs} paires (${fmtEur(res.matched_amount)}) lettrées ✓`)
    loadDossier(selectedAccountNum, selectedCycleCode, rightMode)
  }

  if (!dossier) return <div className="p-6 text-sm text-[#5c7361]">Chargement de la révision...</div>

  const guideCompletedLocal = guideItems.filter((g) => g.answer && g.answer !== 'NON_TRAITE').length

  return (
    <div className="space-y-4">
      {/* Single Compact, Airy Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <h1 className="text-lg font-bold text-[#14291a] dark:text-white tracking-tight">
            Révision Comptable
          </h1>
          <span className="num px-2.5 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/20 text-pistache-800 dark:text-pistache-300 text-xs font-semibold">
            {dossier.reviewed_accounts_total}/{dossier.accounts_total} comptes ({dossier.progress_pct} %)
          </span>
          {msg && (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-[11px] font-medium text-pistache-900 dark:text-pistache-200 max-w-md truncate">
              <CheckCircle2 className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
              <span className="truncate">{msg}</span>
              <button onClick={() => setMsg('')} className="ml-0.5 opacity-60 hover:opacity-100 cursor-pointer">
                <X className="w-3 h-3" />
              </button>
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {tab === 'CONSOLE' && (
            <button
              type="button"
              onClick={() => setOnlySignificant((v) => !v)}
              title="Masquer les comptes dont le solde net est inférieur au seuil de signification du dossier"
              className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-semibold border cursor-pointer transition ${
                onlySignificant
                  ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 border-[#14291a]'
                  : 'bg-white dark:bg-forest-900 text-[#445949] dark:text-slate-200 border-[#dce6d2] dark:border-forest-700 hover:border-pistache-400'
              }`}
            >
              <SlidersHorizontal className="w-3.5 h-3.5" />
              Seuil ≥ {materialityAmount.toLocaleString('fr-FR')} €
            </button>
          )}
          <a
            href={api.getFullRevisionDossierPdfUrl(company.id, fy.id)}
            target="_blank"
            rel="noreferrer"
            title="Télécharger le dossier de révision complet consolidé en PDF"
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 hover:border-pistache-500 text-xs font-semibold text-[#14291a] dark:text-pistache-300"
          >
            <Download className="w-3.5 h-3.5 text-pistache-600" />
            Dossier PDF
          </a>
          <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
            {(['CONSOLE', 'INVENTAIRE', 'TVA', 'IMPORTS'] as const).map((t) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={`px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer transition ${
                  tab === t
                    ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                    : 'text-[#5c7361] hover:text-[#14291a]'
                }`}
              >
                {t === 'CONSOLE'
                  ? 'Cycles & Comptes'
                  : t === 'INVENTAIRE'
                    ? 'Inventaire & Cut-Off'
                    : t === 'TVA'
                      ? 'TVA & Verrouillage'
                      : 'Imports & Lettrage'}
              </button>
            ))}
          </div>
        </div>
      </div>

      {tab === 'CONSOLE' && (
        /* 3-Column Full-Height Console (ACCOUNT mode): Left = Cycles & Comptes, Center = Full-Height Movements Table, Right = Notes & Validation */
        <div
          className={`grid grid-cols-1 gap-4 items-stretch ${
            rightMode === 'ACCOUNT' && workpaper
              ? 'xl:grid-cols-[275px_minmax(0,1fr)_315px]'
              : 'xl:grid-cols-[300px_minmax(0,1fr)]'
          }`}
        >
          {/* COLUMN 1 (LEFT): Cycles & Accounts unified accordion */}
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 divide-y divide-[#eef3e8] dark:divide-forest-800 overflow-y-auto xl:h-[calc(100vh-148px)] shadow-xs">
            {dossier.cycles.map((c: any) => {
              const isOpen = selectedCycleCode === c.cycle_code
              const shortTitle = c.label.split('—')[1]?.trim() || c.label
              const isGuideActive = isOpen && rightMode === 'GUIDE'
              return (
                <div key={c.cycle_code}>
                  {/* Cycle Accordion Header */}
                  <button
                    onClick={() => handleToggleCycle(c)}
                    className={`w-full px-3.5 py-2.5 flex items-center justify-between gap-2 text-left transition cursor-pointer ${
                      isOpen
                        ? 'bg-[#f4f8ef] dark:bg-forest-800/80'
                        : 'hover:bg-[#fafcf8] dark:hover:bg-forest-800/40'
                    }`}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      {isOpen ? (
                        <ChevronDown className="w-3.5 h-3.5 text-pistache-700 shrink-0" />
                      ) : (
                        <ChevronRight className="w-3.5 h-3.5 text-[#7a8f7e] shrink-0" />
                      )}
                      <span
                        className={`w-5 h-5 rounded-md text-[11px] font-bold flex items-center justify-center shrink-0 ${
                          c.status === 'REVISE' || c.status === 'VALIDE_EC'
                            ? 'bg-pistache-600 text-white'
                            : isOpen
                              ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950'
                              : 'bg-[#eef3e8] dark:bg-forest-800 text-[#445949] dark:text-slate-300'
                        }`}
                      >
                        {c.cycle_code}
                      </span>
                      <span className="text-xs font-bold text-[#14291a] dark:text-white truncate">
                        {shortTitle}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="num text-[10px] font-semibold px-1.5 py-0.5 rounded bg-white dark:bg-forest-900 border border-[#e3ebd9] dark:border-forest-700 text-[#445949] dark:text-slate-300">
                        {c.reviewed_accounts_count}/{c.accounts_count}
                      </span>
                    </div>
                  </button>

                  {/* Expanded Cycle: Accounts + Guide de révision du cycle */}
                  {isOpen && (() => {
                    const visibleRows = onlySignificant
                      ? c.lead_sheet.filter((r: any) => Math.abs(Number(r.solde_net ?? r.solde ?? 0)) >= materialityAmount)
                      : c.lead_sheet
                    const hiddenCount = c.lead_sheet.length - visibleRows.length
                    return (
                    <div className="px-2.5 py-2 space-y-1.5 bg-[#fcfdf9] dark:bg-forest-950/30">
                      {hiddenCount > 0 && (
                        <div className="text-[10px] text-[#5c7361] px-2 py-1 rounded-lg bg-[#eef3e8]/70 dark:bg-forest-800/60 flex items-center justify-between">
                          <span>{hiddenCount} compte(s) sous le seuil ({materialityAmount} €) masqué(s)</span>
                          <button
                            type="button"
                            onClick={() => setOnlySignificant(false)}
                            className="font-bold text-pistache-700 hover:underline cursor-pointer"
                          >
                            Tout afficher
                          </button>
                        </div>
                      )}
                      {visibleRows.length === 0 ? (
                        <div className="text-[11px] text-[#7a8f7e] py-3 text-center">
                          {c.lead_sheet.length === 0
                            ? 'Aucun compte mouvementé.'
                            : `Aucun compte ≥ ${materialityAmount} € dans ce cycle.`}
                        </div>
                      ) : (
                        visibleRows.map((r: any) => {
                          const hasAux = r.is_collective && Array.isArray(r.auxiliaries) && r.auxiliaries.length > 0
                          const isColOpen = !!expandedCollective[r.account_num]
                          const isSel = rightMode === 'ACCOUNT' && selectedAccountNum === r.account_num && !selectedAuxNum
                          return (
                            <div key={r.account_num} className="space-y-1">
                              <button
                                onClick={() => {
                                  if (hasAux) {
                                    setExpandedCollective((prev) => ({ ...prev, [r.account_num]: true }))
                                  }
                                  loadAccount(r.account_num, null)
                                }}
                                className={`w-full text-left px-3 py-2 rounded-xl border transition cursor-pointer ${
                                  isSel
                                    ? 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-500 shadow-2xs'
                                    : 'bg-white dark:bg-forest-900 border-[#eef3e8] dark:border-forest-800 hover:border-pistache-300'
                                }`}
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <div className="flex items-center gap-1 truncate">
                                    {hasAux && (
                                      <span
                                        onClick={(e) => {
                                          e.stopPropagation()
                                          setExpandedCollective((prev) => ({
                                            ...prev,
                                            [r.account_num]: !prev[r.account_num],
                                          }))
                                        }}
                                        className="p-0.5 -ml-1 rounded hover:bg-pistache-100 text-[#5c7361]"
                                      >
                                        {isColOpen ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
                                      </span>
                                    )}
                                    <span className="num font-bold text-xs text-pistache-800 dark:text-pistache-300 mr-1">
                                      {r.account_num}
                                    </span>
                                    <span className="text-xs font-medium text-[#14291a] dark:text-slate-100 truncate">
                                      {r.account_label}
                                    </span>
                                  </div>
                                  <div className="flex items-center gap-1.5 shrink-0">
                                    {hasAux && (
                                      <span className="num text-[10px] font-semibold px-1.5 py-0.5 rounded bg-[#f5f8f1] dark:bg-forest-800 text-[#5c7361]">
                                        {r.auxiliaries.length} tiers
                                      </span>
                                    )}
                                    {r.has_note && <FileText className="w-3 h-3 text-pistache-600" />}
                                    {r.has_question && <MessageSquare className="w-3 h-3 text-amber-500" />}
                                    <StatusPill status={r.revision_status} />
                                  </div>
                                </div>
                              </button>

                              {/* Indented Auxiliary Accounts (individual Clients / Suppliers) */}
                              {hasAux && isColOpen && (
                                <div className="ml-4 pl-2.5 border-l-2 border-pistache-200 dark:border-forest-700 space-y-1">
                                  {r.auxiliaries.map((ax: any) => {
                                    const isAuxSel =
                                      rightMode === 'ACCOUNT' &&
                                      selectedAccountNum === r.account_num &&
                                      selectedAuxNum === ax.aux_num
                                    return (
                                      <button
                                        key={ax.aux_num}
                                        onClick={() => loadAccount(r.account_num, ax.aux_num)}
                                        className={`w-full text-left px-2.5 py-1.5 rounded-lg border transition cursor-pointer ${
                                          isAuxSel
                                            ? 'bg-pistache-50 dark:bg-pistache-500/20 border-pistache-500'
                                            : 'bg-white/80 dark:bg-forest-900/70 border-[#eef3e8] dark:border-forest-800 hover:border-pistache-300'
                                        }`}
                                      >
                                        <div className="flex items-center justify-between gap-2">
                                          <div className="truncate">
                                            <span className="num font-bold text-[11px] text-pistache-700 dark:text-pistache-400 mr-1.5">
                                              {ax.aux_num === '__NON_AFFECTE__' ? 'SANS AUX' : ax.aux_num}
                                            </span>
                                            <span className="text-[11px] font-medium text-[#14291a] dark:text-slate-200">
                                              {ax.aux_label}
                                            </span>
                                          </div>
                                          <div className="flex items-center gap-1 shrink-0">
                                            {ax.has_note && <FileText className="w-3 h-3 text-pistache-600" />}
                                            {ax.has_question && <MessageSquare className="w-3 h-3 text-amber-500" />}
                                            <StatusPill status={ax.revision_status} />
                                          </div>
                                        </div>
                                      </button>
                                    )
                                  })}
                                </div>
                              )}
                            </div>
                          )
                        })
                      )}

                      {/* Cycle Revision Guide Trigger + PDF right beneath the cycle's accounts */}
                      <div className="pt-1.5 flex items-center gap-1.5">
                        <button
                          onClick={() => handleOpenCycleGuide(c)}
                          className={`flex-1 flex items-center justify-between gap-2 px-3 py-2 rounded-xl text-xs font-semibold border transition cursor-pointer ${
                            isGuideActive
                              ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 border-[#14291a]'
                              : 'bg-pistache-50 dark:bg-pistache-500/10 text-pistache-900 dark:text-pistache-200 border-pistache-300 hover:bg-pistache-100'
                          }`}
                        >
                          <span className="flex items-center gap-1.5 truncate">
                            <BookOpenCheck className="w-3.5 h-3.5 shrink-0" />
                            Guide de révision Cycle {c.cycle_code}
                          </span>
                          <span className="num text-[10px] opacity-90 shrink-0">
                            {c.guide_completed_count}/{c.guide_total_count}
                          </span>
                        </button>
                        <a
                          href={api.getRevisionCyclePdfUrl(company.id, fy.id, c.cycle_code)}
                          download
                          title={`Télécharger Feuille Maîtresse & Guide Cycle ${c.cycle_code} (PDF)`}
                          className="p-2 rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 text-pistache-800 dark:text-pistache-300 hover:bg-pistache-50"
                        >
                          <Download className="w-3.5 h-3.5" />
                        </a>
                      </div>
                    </div>
                    )
                  })()}
                </div>
              )
            })}
          </div>

          {/* COLUMN 2 (CENTER): Interactive Account Workpaper OR Cycle Revision Guide */}
          <div className="min-w-0 flex flex-col xl:h-[calc(100vh-148px)]">
            {rightMode === 'GUIDE' && activeCycle ? (
              /* === GUIDE DE RÉVISION DU CYCLE (Programme de travail OEC) === */
              <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-6 space-y-5 shadow-xs overflow-y-auto flex-1">
                <div className="flex flex-wrap items-start justify-between gap-3 pb-4 border-b border-[#eef3e8] dark:border-forest-800">
                  <div>
                    <div className="flex items-center gap-2">
                      <BookOpenCheck className="w-5 h-5 text-pistache-600" />
                      <h2 className="text-base font-bold text-[#14291a] dark:text-white">
                        Guide de révision — {activeCycle.label}
                      </h2>
                      <StatusPill status={activeCycle.status} />
                    </div>
                    <p className="text-xs text-[#5c7361] mt-1">
                      Programme de travail OEC • Comptes révisés :{' '}
                      <strong className="num">{activeCycle.reviewed_accounts_count}/{activeCycle.accounts_count}</strong> •
                      Points complétés :{' '}
                      <strong className="num text-pistache-700">{guideCompletedLocal}/{guideItems.length}</strong>
                    </p>
                  </div>
                  <a
                    href={api.getRevisionCyclePdfUrl(company.id, fy.id, activeCycle.cycle_code)}
                    download
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 text-xs font-semibold"
                  >
                    <Download className="w-3.5 h-3.5" /> Feuille Maîtresse & Guide PDF
                  </a>
                </div>

                {/* Diligences Checklist */}
                <div className="space-y-3">
                  {guideItems.map((item, idx) => (
                    <div
                      key={item.code}
                      className="p-3.5 rounded-xl border border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-950/40 space-y-2.5"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="flex-1 min-w-[220px]">
                          <div className="flex items-center gap-2">
                            <span className="num px-1.5 py-0.5 rounded bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 text-[10px] font-bold">
                              {item.code}
                            </span>
                            <span className="text-xs font-semibold text-[#14291a] dark:text-white">
                              {item.question}
                            </span>
                          </div>
                          <div className="text-[10px] text-[#7a8f7e] mt-0.5 ml-8">{item.reference}</div>
                        </div>

                        <div className="inline-flex gap-1 shrink-0">
                          {(
                            [
                              ['OUI', 'Oui', 'bg-pistache-600 text-white border-pistache-600'],
                              ['NON', 'Non', 'bg-amber-600 text-white border-amber-600'],
                              ['NA', 'N/A', 'bg-slate-600 text-white border-slate-600'],
                            ] as const
                          ).map(([val, lbl, activeCls]) => (
                            <button
                              key={val}
                              type="button"
                              onClick={() => handleUpdateGuideAnswer(idx, val)}
                              className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition cursor-pointer ${
                                item.answer === val
                                  ? activeCls
                                  : 'bg-white dark:bg-forest-900 border-[#dce6d2] dark:border-forest-700 text-[#5c7361] hover:border-pistache-400'
                              }`}
                            >
                              {lbl}
                            </button>
                          ))}
                        </div>
                      </div>

                      <input
                        value={item.comment || ''}
                        onChange={(e) => handleUpdateGuideComment(idx, e.target.value)}
                        placeholder="Observation, référence pièce justificative ou point de vigilance..."
                        className="w-full px-3 py-1.5 rounded-lg border border-[#e3ebd9] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs"
                      />
                    </div>
                  ))}
                </div>

                {/* Cycle General Conclusion & Validation */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-[#eef3e8] dark:border-forest-800 text-xs">
                  <div>
                    <label className="font-bold block mb-1.5">Conclusion générale du Cycle {activeCycle.cycle_code}</label>
                    <textarea
                      rows={2}
                      value={cycleComment}
                      onChange={(e) => setCycleComment(e.target.value)}
                      placeholder="Synthèse de révision du cycle, ajustements passés, points en suspens..."
                      className="w-full p-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                    />
                  </div>
                  <div>
                    <label className="font-bold flex items-center gap-1.5 mb-1.5">
                      <MessageSquare className="w-3.5 h-3.5 text-pistache-600" /> Questions dirigeant sur le cycle
                    </label>
                    <textarea
                      rows={2}
                      value={cycleQuestion}
                      onChange={(e) => setCycleQuestion(e.target.value)}
                      placeholder="Liste des pièces ou confirmations attendues du client..."
                      className="w-full p-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                    />
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 pt-2">
                  <button
                    onClick={() => handleSaveCycleGuide('EN_COURS')}
                    className="px-3.5 py-2 rounded-xl bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-xs font-semibold cursor-pointer"
                  >
                    Enregistrer (En cours)
                  </button>
                  <div className="flex flex-wrap gap-2">
                    <button
                      onClick={() => handleSaveCycleGuide('REVISE')}
                      className="px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer"
                    >
                      Valider le Cycle {activeCycle.cycle_code} ✓
                    </button>
                    <button
                      onClick={() => handleSaveCycleGuide('VALIDE_EC')}
                      className="px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-semibold cursor-pointer"
                    >
                      Visa Expert-Comptable ✓✓
                    </button>
                    {dossier.cycles.findIndex((c: any) => c.cycle_code === activeCycle.cycle_code) < dossier.cycles.length - 1 && (
                      <button
                        onClick={handleGoNextCycle}
                        className="inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 text-xs font-semibold cursor-pointer hover:bg-[#f5f8f1]"
                      >
                        Cycle suivant <ArrowRight className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ) : workpaper ? (
              /* === FEUILLE DE TRAVAIL DU COMPTE (Grand Livre Interactif — Pleine hauteur disponible) === */
              <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-col gap-3 shadow-xs flex-1 min-h-0">
                  {/* Account / Auxiliary Header & Direct Actions */}
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      {workpaper.comp_aux_num && (
                        <button
                          onClick={() => loadAccount(workpaper.account_num, null)}
                          className="inline-flex items-center gap-1 text-[11px] font-semibold text-pistache-700 hover:underline mb-1 cursor-pointer"
                        >
                          <ArrowLeft className="w-3 h-3" /> Balance auxiliaire {workpaper.account_num} ({workpaper.auxiliaries?.length || 0} tiers)
                        </button>
                      )}
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="num text-base font-bold text-pistache-700 dark:text-pistache-400">
                          {workpaper.comp_aux_num
                            ? `${workpaper.account_num} • ${workpaper.comp_aux_num === '__NON_AFFECTE__' ? 'SANS AUX' : workpaper.comp_aux_num}`
                            : workpaper.account_num}
                        </span>
                        <h2 className="text-base font-bold text-[#14291a] dark:text-white">
                          {workpaper.comp_aux_num ? workpaper.comp_aux_lib : workpaper.account_label}
                        </h2>
                        <StatusPill status={workpaper.revision_state.status} />
                      </div>
                      {(() => {
                        const varPct =
                          Math.abs(workpaper.solde_n1) >= 1
                            ? Math.round((workpaper.variation_eur / Math.abs(workpaper.solde_n1)) * 1000) / 10
                            : Math.abs(workpaper.solde_n) > 0
                              ? 100.0
                              : 0.0
                        const isAlert = Math.abs(varPct) >= 20 && Math.abs(workpaper.variation_eur) >= 1000
                        const pctStr = `${varPct > 0 ? '+' : ''}${varPct.toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`
                        return (
                          <div className="text-xs text-[#5c7361] mt-1 num">
                            Solde N : <strong>{fmtEur(workpaper.solde_n)}</strong> • N-1 : {fmtEur(workpaper.solde_n1)} •
                            Écart : <strong>{fmtEur(workpaper.variation_eur)}</strong>{' '}
                            <span className={isAlert ? 'text-amber-600 font-bold' : 'text-pistache-700 font-semibold'}>
                              ({pctStr})
                            </span>{' '}
                            • Pointés : {workpaper.pointed_count}/{workpaper.total_movements}
                          </div>
                        )
                      })()}
                    </div>

                    <div className="flex flex-wrap gap-1.5 items-center">
                      {workpaper.is_collective && !workpaper.comp_aux_num && workpaper.auxiliaries?.length > 0 && (
                        <div className="inline-flex p-0.5 rounded-lg bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 mr-1">
                          <button
                            onClick={() => setCollectiveView('AUX')}
                            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold cursor-pointer ${
                              collectiveView === 'AUX' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-2xs' : 'text-[#5c7361]'
                            }`}
                          >
                            <Users className="w-3 h-3" /> Par Tiers ({workpaper.auxiliaries.length})
                          </button>
                          <button
                            onClick={() => setCollectiveView('ALL')}
                            className={`px-2.5 py-1 rounded-md text-[11px] font-semibold cursor-pointer ${
                              collectiveView === 'ALL' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-2xs' : 'text-[#5c7361]'
                            }`}
                          >
                            Collectif ({workpaper.total_movements})
                          </button>
                        </div>
                      )}
                      {(!workpaper.is_collective || workpaper.comp_aux_num || collectiveView === 'ALL') && (
                        <button
                          onClick={() => handlePointAll(workpaper.pointed_count < workpaper.total_movements)}
                          className="px-2.5 py-1.5 rounded-lg bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[11px] font-semibold cursor-pointer"
                        >
                          {workpaper.pointed_count < workpaper.total_movements ? 'Tout pointer (P)' : 'Dépointer tout'}
                        </button>
                      )}
                      <button
                        onClick={() => setShowOdForm((s) => !s)}
                        className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 text-[11px] font-semibold cursor-pointer"
                      >
                        <Plus className="w-3 h-3" /> Passer une OD
                      </button>
                      {selectedLines.length >= 2 && (
                        <button
                          onClick={handleLettrageSelected}
                          className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-pistache-600 text-white text-[11px] font-semibold cursor-pointer"
                        >
                          <Link2 className="w-3 h-3" /> Lettrer ({selectedLines.length})
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Compact Automatic Account Warnings */}
                  {workpaper.warnings.length > 0 && (
                    <div className="px-3 py-2 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 text-[11px] text-amber-900 dark:text-amber-300 flex flex-wrap gap-x-4 gap-y-1">
                      {workpaper.warnings.map((w: string, i: number) => (
                        <span key={i} className="inline-flex items-center gap-1">
                          <AlertTriangle className="w-3 h-3 shrink-0" /> {w}
                        </span>
                      ))}
                    </div>
                  )}

                  {/* Inline Quick OD Form */}
                  {showOdForm && (
                    <form onSubmit={handlePostOd} className="p-3.5 rounded-xl bg-[#f5f8f1] dark:bg-forest-800 border border-pistache-300 space-y-2.5 text-xs">
                      <div className="font-bold">Passer une OD de révision sur le compte {workpaper.account_num}</div>
                      <div className="grid grid-cols-1 md:grid-cols-4 gap-2">
                        <select value={odType} onChange={(e) => setOdType(e.target.value as any)} className="px-2 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950">
                          <option value="CCA">CCA (486)</option>
                          <option value="PCA">PCA (487)</option>
                          <option value="FNP">FNP (4081)</option>
                          <option value="FAE">FAE (4181)</option>
                          <option value="PROVISION">Provision</option>
                          <option value="RECLASSEMENT">Reclassement</option>
                        </select>
                        {(odType === 'PROVISION' || odType === 'RECLASSEMENT') && (
                          <input value={odCounterpart} onChange={(e) => setOdCounterpart(e.target.value)} placeholder="Contrepartie (ex 681500)" className="num px-2 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                        )}
                        <input required value={odLabel} onChange={(e) => setOdLabel(e.target.value)} placeholder="Libellé de l'OD..." className="px-2 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                        <input required type="number" step="0.01" value={odAmount} onChange={(e) => setOdAmount(e.target.value)} placeholder="Montant HT (€)" className="num px-2 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                      </div>
                      <div className="flex justify-end gap-2">
                        <button type="button" onClick={() => setShowOdForm(false)} className="px-3 py-1 rounded-lg text-[#5c7361] cursor-pointer">Annuler</button>
                        <button type="submit" className="px-3 py-1 rounded-lg bg-pistache-600 text-white font-semibold cursor-pointer">Comptabiliser l'OD</button>
                      </div>
                    </form>
                  )}

                  {/* Collective Balance Auxiliaire par Tiers OR Interactive Grand Livre Table */}
                  {workpaper.is_collective && !workpaper.comp_aux_num && collectiveView === 'AUX' && workpaper.auxiliaries?.length > 0 ? (
                    <div className="flex-1 min-h-[320px] overflow-auto border border-[#eef3e8] dark:border-forest-800 rounded-xl">
                      <table className="w-full text-xs">
                        <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361] sticky top-0">
                          <tr>
                            <th className="px-3 py-2 text-left">Tiers Auxiliaire</th>
                            <th className="px-2.5 py-2 text-right">Débit</th>
                            <th className="px-2.5 py-2 text-right">Crédit</th>
                            <th className="px-2.5 py-2 text-right">Solde N</th>
                            <th className="px-2.5 py-2 text-center">Pointés</th>
                            <th className="px-2.5 py-2 text-center">Non lettrés</th>
                            <th className="px-2.5 py-2 text-center">Statut</th>
                            <th className="px-3 py-2 text-right">Détail</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#f1f5ec] dark:divide-forest-800">
                          {workpaper.auxiliaries.map((ax: any) => (
                            <tr
                              key={ax.aux_num}
                              onClick={() => loadAccount(workpaper.account_num, ax.aux_num)}
                              className="hover:bg-pistache-50/50 dark:hover:bg-forest-800/50 cursor-pointer transition"
                            >
                              <td className="px-3 py-2.5">
                                <span className="num font-bold text-pistache-800 dark:text-pistache-300 mr-2">
                                  {ax.aux_num === '__NON_AFFECTE__' ? 'SANS AUX' : ax.aux_num}
                                </span>
                                <span className="font-semibold text-[#14291a] dark:text-white">{ax.aux_label}</span>
                              </td>
                              <td className="px-2.5 py-2.5 num text-right">{fmtEur(ax.total_debit)}</td>
                              <td className="px-2.5 py-2.5 num text-right">{fmtEur(ax.total_credit)}</td>
                              <td className="px-2.5 py-2.5 num text-right font-bold">{fmtEur(ax.solde_n)}</td>
                              <td className="px-2.5 py-2.5 num text-center">{ax.lines_pointed}/{ax.lines_total}</td>
                              <td className="px-2.5 py-2.5 num text-center">
                                {ax.unlettred_count > 0 ? (
                                  <span className="text-amber-600 font-semibold">{ax.unlettred_count}</span>
                                ) : (
                                  <span className="text-pistache-700 font-semibold">0 ✓</span>
                                )}
                              </td>
                              <td className="px-2.5 py-2.5 text-center">
                                <StatusPill status={ax.revision_status} />
                              </td>
                              <td className="px-3 py-2.5 text-right">
                                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 text-[11px] font-semibold">
                                  Réviser <ArrowRight className="w-3 h-3" />
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <div className="flex-1 min-h-[320px] overflow-auto border border-[#eef3e8] dark:border-forest-800 rounded-xl">
                      <table className="w-full text-xs">
                        <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361] sticky top-0">
                          <tr>
                            <th className="px-2.5 py-2 text-center">P</th>
                            <th className="px-2 py-2 text-center">Let.</th>
                            <th className="px-2.5 py-2 text-left">Date / Pièce</th>
                            <th className="px-2.5 py-2 text-left">Libellé</th>
                            <th className="px-2.5 py-2 text-right">Débit</th>
                            <th className="px-2.5 py-2 text-right">Crédit</th>
                            <th className="px-2.5 py-2 text-right">Action</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#f1f5ec] dark:divide-forest-800">
                          {workpaper.movements.map((m: any) => (
                            <tr key={m.line_id} className={m.is_pointed ? 'bg-pistache-50/40 dark:bg-pistache-500/5' : ''}>
                              <td className="px-2.5 py-2 text-center">
                                <button
                                  onClick={() => handleTogglePoint(m.line_id)}
                                  title="Pointer / dépointer cette ligne"
                                  className="cursor-pointer text-pistache-700 dark:text-pistache-400"
                                >
                                  {m.is_pointed ? <CheckSquare className="w-4 h-4" /> : <Square className="w-4 h-4 text-slate-400" />}
                                </button>
                              </td>
                              <td className="px-2 py-2 text-center">
                                {m.ecriture_let ? (
                                  <span className="num text-[10px] font-bold px-1.5 py-0.5 rounded bg-pistache-100 dark:bg-pistache-500/20 text-pistache-800">
                                    {m.ecriture_let}
                                  </span>
                                ) : (
                                  <input
                                    type="checkbox"
                                    checked={selectedLines.includes(m.line_id)}
                                    onChange={() =>
                                      setSelectedLines((prev) =>
                                        prev.includes(m.line_id) ? prev.filter((x) => x !== m.line_id) : [...prev, m.line_id]
                                      )
                                    }
                                  />
                                )}
                              </td>
                              <td className="px-2.5 py-2 num whitespace-nowrap">
                                <div>{m.ecriture_date}</div>
                                <div className="text-[10px] text-[#7a8f7e]">{m.journal_code} • {m.piece_ref}</div>
                              </td>
                              <td className="px-2.5 py-2">
                                <div className="font-medium">{m.line_label}</div>
                                {m.comp_aux_lib && !workpaper.comp_aux_num && (
                                  <div className="text-[10px] text-[#7a8f7e]">{m.comp_aux_num} — {m.comp_aux_lib}</div>
                                )}
                              </td>
                              <td className="px-2.5 py-2 num text-right">{m.debit > 0 ? fmtEur(m.debit) : ''}</td>
                              <td className="px-2.5 py-2 num text-right">{m.credit > 0 ? fmtEur(m.credit) : ''}</td>
                              <td className="px-2.5 py-2 text-right">
                                {m.can_reclassify ? (
                                  <button
                                    onClick={() => openReclassifyModal(m.line_id, workpaper.account_num, m.line_label)}
                                    className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded border border-[#dce6d2] hover:bg-pistache-100 text-[10px] font-semibold cursor-pointer"
                                  >
                                    <ArrowRightLeft className="w-3 h-3" /> Réimputer
                                  </button>
                                ) : (
                                  <span className="text-[10px] text-[#7a8f7e]">Scellée</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
              </div>
            ) : (
              <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-10 text-center text-xs text-[#5c7361] flex-1 flex items-center justify-center">
                Sélectionnez un compte ou un guide de révision dans la colonne de gauche.
              </div>
            )}
          </div>

          {/* COLUMN 3 (RIGHT): Per-Account Revision Note, Client Question & Validation Actions */}
          {rightMode === 'ACCOUNT' && workpaper && (
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-col justify-between gap-4 text-xs shadow-xs xl:h-[calc(100vh-148px)] overflow-y-auto">
              <div className="space-y-4">
                <div className="pb-2.5 border-b border-[#eef3e8] dark:border-forest-800 flex items-center justify-between gap-2">
                  <div className="font-bold text-[#14291a] dark:text-white truncate">
                    Révision —{' '}
                    <span className="num text-pistache-700 dark:text-pistache-400">
                      {workpaper.comp_aux_num ? workpaper.comp_aux_num : workpaper.account_num}
                    </span>
                  </div>
                  <StatusPill status={workpaper.revision_state.status} />
                </div>

                <div>
                  <label className="font-bold block mb-1.5 text-[#14291a] dark:text-white">
                    Note de révision —{' '}
                    {workpaper.comp_aux_num
                      ? `${workpaper.comp_aux_lib} (${workpaper.comp_aux_num})`
                      : `Compte ${workpaper.account_num}`}
                  </label>
                  <textarea
                    rows={5}
                    value={accNote}
                    onChange={(e) => setAccNote(e.target.value)}
                    placeholder="Conclusion de contrôle, justification du solde..."
                    className="w-full p-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 resize-y"
                  />
                </div>

                <div>
                  <label className="font-bold flex items-center gap-1.5 mb-1.5 text-[#14291a] dark:text-white">
                    <MessageSquare className="w-3.5 h-3.5 text-pistache-600" /> Question au dirigeant
                  </label>
                  <textarea
                    rows={4}
                    value={accQuestion}
                    onChange={(e) => setAccQuestion(e.target.value)}
                    placeholder="Demande de pièce justificative ou d'explication..."
                    className="w-full p-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 resize-y"
                  />
                </div>

                {activeCycle && (
                  <button
                    onClick={() => handleOpenCycleGuide(activeCycle)}
                    className="w-full inline-flex items-center justify-between gap-1.5 px-3 py-2 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-pistache-900 dark:text-pistache-200 font-semibold cursor-pointer hover:bg-pistache-100"
                  >
                    <span className="inline-flex items-center gap-1.5 truncate">
                      <BookOpenCheck className="w-3.5 h-3.5 shrink-0" />
                      Guide Cycle {activeCycle.cycle_code}
                    </span>
                    <span className="num text-[11px] font-bold shrink-0">
                      {activeCycle.guide_completed_count}/{activeCycle.guide_total_count}
                    </span>
                  </button>
                )}
              </div>

              <div className="pt-3 border-t border-[#eef3e8] dark:border-forest-800 space-y-2">
                <div className="text-[10px] font-bold uppercase tracking-wider text-[#5c7361]">
                  Statut de validation
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    onClick={() => handleSaveAccountStatus('A_JUSTIFIER')}
                    className="px-2.5 py-2 rounded-xl bg-amber-100 hover:bg-amber-200/80 text-amber-900 font-semibold cursor-pointer transition"
                  >
                    À justifier
                  </button>
                  <button
                    onClick={() => handleSaveAccountStatus('EN_COURS')}
                    className="px-2.5 py-2 rounded-xl bg-[#f5f8f1] hover:bg-[#eaf1e2] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 font-semibold cursor-pointer transition"
                  >
                    En cours
                  </button>
                </div>
                <button
                  onClick={() => handleSaveAccountStatus('REVISE')}
                  className="w-full px-3 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer transition"
                >
                  {workpaper.comp_aux_num ? 'Marquer Tiers Révisé ✓' : 'Marquer Compte Révisé ✓'}
                </button>
                <button
                  onClick={() => handleSaveAccountStatus('VALIDE_EC')}
                  className="w-full px-3 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 hover:opacity-95 text-white dark:text-forest-950 font-semibold cursor-pointer transition"
                >
                  Valider EC ✓✓
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {tab === 'INVENTAIRE' && (
        <RevisionInventoryProPanel
          company={company}
          fy={fy}
          materialityAmount={materialityAmount}
          materialityPctCa={materialityPctCa}
          onSettingsSaved={(amt, pct) => {
            setMaterialityAmount(amt)
            setMaterialityPctCa(pct)
          }}
          onOdGenerated={(message) => {
            setMsg(message)
            loadDossier(selectedAccountNum, selectedCycleCode, rightMode, selectedAuxNum)
          }}
        />
      )}

      {tab === 'TVA' && (() => {
        const tva = dossier.cadrage_tva || {}
        const byRate: any[] = tva.by_rate || []
        const collectedAccs: any[] = tva.collected_accounts || []
        const deductibleAccs: any[] = tva.deductible_accounts || []
        const ecart = Number(tva.ecart_collectee || 0)
        const isOk = tva.status_collectee === 'OK'

        const handleGenerateTvaOd = async (mode: 'CA3' | 'REGULARISATION') => {
          setTvaBusy(mode)
          setTvaErr('')
          setMsg('')
          try {
            const res = await api.generateTvaOd(company.id, {
              fiscal_year_id: fy.id,
              mode,
              period_label: tvaOdPeriod || `Clôture ${fy.millesime}`,
              od_date: tvaOdDate || fy.end_date,
            })
            setDossier((prev: any) => (prev ? { ...prev, cadrage_tva: res.cadrage_tva } : prev))
            setMsg(
              mode === 'CA3'
                ? `OD de déclaration CA3 ${res.ecriture_num} générée et scellée PAF (${
                    res.tva_a_decaisser > 0
                      ? `TVA à décaisser : ${fmtEur(res.tva_a_decaisser)}`
                      : `Crédit de TVA : ${fmtEur(res.credit_tva)}`
                  }) ✓`
                : `OD de régularisation TVA ${res.ecriture_num} générée pour ${fmtEur(res.amount)} et scellée PAF ✓`
            )
            await loadDossier(selectedAccountNum, selectedCycleCode, rightMode, selectedAuxNum)
          } catch (err: any) {
            setTvaErr(err.message || 'Erreur lors de la génération de l’OD TVA.')
          } finally {
            setTvaBusy('')
          }
        }

        return (
          <div className="space-y-5">
            {/* Panneau TVA Périodique (CA3 M01..M12 / T1..T4 / CA12) + Débits/Encaissements + Verrouillage */}
            <PeriodicTvaPanel
              company={company}
              fy={fy}
              onNotify={(m) => {
                setMsg(m)
                loadDossier(selectedAccountNum, selectedCycleCode, rightMode, selectedAuxNum)
              }}
            />

            {/* Header & 1-Click OD Action Bar */}
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 shadow-xs">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2 flex-wrap">
                    <Calculator className="w-5 h-5 text-pistache-600" />
                    <h2 className="text-base font-bold text-[#14291a] dark:text-white">
                      Cadrage de TVA Automatisé — Multi-Taux & Liquidation CA3
                    </h2>
                    <span
                      className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-bold ${
                        isOk
                          ? 'bg-pistache-100 text-pistache-900 border border-pistache-300'
                          : 'bg-amber-100 text-amber-900 border border-amber-300'
                      }`}
                    >
                      {isOk ? <CheckCircle2 className="w-3.5 h-3.5" /> : <AlertTriangle className="w-3.5 h-3.5" />}
                      {isOk ? 'Cadrage conforme ✓' : `Écart à justifier (${fmtEur(ecart)})`}
                    </span>
                    {(tva.ca3_entries_count || 0) > 0 && (
                      <span className="px-2.5 py-0.5 rounded-full bg-[#14291a] text-pistache-300 text-[11px] font-bold">
                        {tva.ca3_entries_count} OD CA3 comptabilisée(s)
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-[#5c7361] mt-1">
                    Croisement automatique des produits (classe 7 par taux 20 % / 10 % / 5,5 % / 2,1 % / 0 %) avec la TVA collectée (4457*) et déductible (4456*).
                  </p>
                </div>

                {/* 1-Click OD Controls */}
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <input
                    value={tvaOdPeriod}
                    onChange={(e) => setTvaOdPeriod(e.target.value)}
                    placeholder="Période CA3"
                    className="w-36 px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-medium"
                  />
                  <input
                    type="date"
                    value={tvaOdDate}
                    onChange={(e) => setTvaOdDate(e.target.value)}
                    className="num px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                  <button
                    type="button"
                    disabled={!tva.can_generate_regularisation || tvaBusy !== ''}
                    onClick={() => handleGenerateTvaOd('REGULARISATION')}
                    title={
                      tva.can_generate_regularisation
                        ? 'Passe une OD d’ajustement entre 445710 et 445800 pour solder l’écart détecté'
                        : 'Aucun écart de TVA collectée à régulariser'
                    }
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-amber-400 bg-amber-50 hover:bg-amber-100 text-amber-950 font-bold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    {tvaBusy === 'REGULARISATION' ? 'Génération...' : 'OD Régularisation écart'}
                  </button>
                  <button
                    type="button"
                    disabled={!tva.can_generate_ca3 || tvaBusy !== ''}
                    onClick={() => handleGenerateTvaOd('CA3')}
                    title={
                      tva.can_generate_ca3
                        ? 'Liquide les comptes 4457* et 4456* vers 445510 (TVA à décaisser) ou 445670 (Crédit TVA)'
                        : 'Les comptes 4457* et 4456* sont déjà soldés'
                    }
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-bold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    <Zap className="w-3.5 h-3.5" />
                    {tvaBusy === 'CA3' ? 'Liquidation...' : 'Générer OD CA3'}
                  </button>
                  <button
                    type="button"
                    onClick={() => setTvaEdiModalOpen(true)}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95"
                  >
                    <Send className="w-3.5 h-3.5" />
                    Télétransmettre CA3 (EDI-TVA)
                  </button>
                </div>
              </div>

              {tvaErr && (
                <div className="p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-xs text-red-800 dark:text-red-200 flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{tvaErr}</span>
                </div>
              )}

              {/* 4 KPI Summary Cards */}
              <div className="grid grid-cols-1 md:grid-cols-4 gap-3 text-xs">
                <div className="p-4 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700">
                  <div className="text-[#5c7361] font-medium">CA HT Classe 7 • TVA Théorique</div>
                  <div className="num text-lg font-extrabold text-[#14291a] dark:text-white mt-1">
                    {fmtEur(tva.tva_theorique_total ?? tva.tva_theorique_20)}
                  </div>
                  <div className="text-[11px] text-[#5c7361] num mt-0.5">
                    Base CA HT : {fmtEur(tva.ca_ht_70)}
                  </div>
                </div>

                <div className="p-4 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700">
                  <div className="text-[#5c7361] font-medium">TVA Collectée (4457*)</div>
                  <div className="num text-lg font-extrabold text-pistache-700 dark:text-pistache-400 mt-1">
                    {fmtEur(tva.tva_collectee_total ?? tva.tva_collectee_44571)}
                  </div>
                  <div className="text-[11px] text-[#5c7361] num mt-0.5">
                    Solde restant à liquider : <strong>{fmtEur(tva.tva_collectee_solde_restant ?? 0)}</strong>
                  </div>
                </div>

                <div className="p-4 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700">
                  <div className="text-[#5c7361] font-medium">TVA Déductible (44562 / 44566)</div>
                  <div className="num text-lg font-extrabold text-[#14291a] dark:text-white mt-1">
                    {fmtEur(tva.tva_deductible_total ?? (Number(tva.tva_deductible_abs_44566 || 0) + Number(tva.tva_deductible_immo_44562 || 0)))}
                  </div>
                  <div className="text-[11px] text-[#5c7361] num mt-0.5">
                    ABS : {fmtEur(tva.tva_deductible_abs_44566)} • Immo : {fmtEur(tva.tva_deductible_immo_44562)}
                  </div>
                </div>

                <div
                  className={`p-4 rounded-xl border ${
                    !isOk
                      ? 'bg-amber-50/80 dark:bg-amber-950/30 border-amber-300 dark:border-amber-700'
                      : 'bg-pistache-50/70 dark:bg-pistache-500/15 border-pistache-300 dark:border-pistache-500/40'
                  }`}
                >
                  <div className="text-[#5c7361] font-medium">
                    {(tva.credit_tva_ca3 || 0) > 0 ? 'Crédit de TVA CA3 (445670)' : 'Solde CA3 à décaisser (445510)'}
                  </div>
                  <div className="num text-lg font-extrabold text-[#14291a] dark:text-white mt-1">
                    {(tva.credit_tva_ca3 || 0) > 0
                      ? fmtEur(tva.credit_tva_ca3)
                      : fmtEur(tva.tva_a_decaisser_ca3 ?? tva.tva_nette_theorique)}
                  </div>
                  <div className={`text-[11px] num font-bold mt-0.5 ${isOk ? 'text-pistache-800' : 'text-amber-900'}`}>
                    Écart collectée : {ecart >= 0 ? '+' : ''}{fmtEur(ecart)}
                  </div>
                </div>
              </div>
            </div>

            {/* Tableau 1 : Ventilation multi-taux des produits classe 7 */}
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
              <div className="px-5 py-3 border-b border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-800/50 flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[#14291a] dark:text-white">
                  1. Contrôle de la TVA Collectée — Ventilation des Produits (Classe 7) par Taux
                </h3>
                <span className="text-[11px] text-[#5c7361]">
                  TVA théorique vs TVA comptabilisée (4457*)
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                    <tr>
                      <th className="px-4 py-2.5 text-left">Taux TVA</th>
                      <th className="px-4 py-2.5 text-left">Comptes de produits (Classe 7)</th>
                      <th className="px-4 py-2.5 text-right">Base HT (€)</th>
                      <th className="px-4 py-2.5 text-right">TVA Théorique (€)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {byRate.map((row) => (
                      <tr key={row.rate} className={row.base_ht === 0 ? 'opacity-55' : ''}>
                        <td className="px-4 py-2.5 font-bold text-[#14291a] dark:text-white whitespace-nowrap">
                          <span className="num px-2 py-0.5 rounded-md bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 mr-2">
                            {row.rate.toFixed(1)} %
                          </span>
                          <span className="font-medium text-[#5c7361]">{row.label}</span>
                        </td>
                        <td className="px-4 py-2.5">
                          {row.accounts && row.accounts.length > 0 ? (
                            <div className="flex flex-wrap gap-1">
                              {row.accounts.map((a: any) => (
                                <span
                                  key={a.account_num}
                                  title={`${a.account_label} : ${fmtEur(a.base_ht)}`}
                                  className="num px-1.5 py-0.5 rounded bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[10px] font-semibold"
                                >
                                  {a.account_num} ({fmtEur(a.base_ht)})
                                </span>
                              ))}
                            </div>
                          ) : (
                            <span className="text-[#7a8f7e]">—</span>
                          )}
                        </td>
                        <td className="px-4 py-2.5 text-right num font-semibold">{fmtEur(row.base_ht)}</td>
                        <td className="px-4 py-2.5 text-right num font-bold text-[#14291a] dark:text-pistache-300">
                          {fmtEur(row.tva_theorique)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot className="bg-[#f4f8ee] dark:bg-forest-800/80 border-t border-[#dce6d2] dark:border-forest-700 font-bold">
                    <tr>
                      <td colSpan={2} className="px-4 py-2.5 text-[#14291a] dark:text-white">
                        TOTAL PRODUITS SOUMIS & TVA THÉORIQUE
                      </td>
                      <td className="px-4 py-2.5 text-right num">{fmtEur(tva.ca_ht_70)}</td>
                      <td className="px-4 py-2.5 text-right num text-[#14291a] dark:text-pistache-300">
                        {fmtEur(tva.tva_theorique_total ?? tva.tva_theorique_20)}
                      </td>
                    </tr>
                    <tr className="bg-white dark:bg-forest-900">
                      <td colSpan={3} className="px-4 py-2 text-right text-[#5c7361]">
                        TVA Collectée comptabilisée (4457* cumul exercice hors OD CA3)
                      </td>
                      <td className="px-4 py-2 text-right num text-pistache-700 dark:text-pistache-400">
                        {fmtEur(tva.tva_collectee_total ?? tva.tva_collectee_44571)}
                      </td>
                    </tr>
                    <tr className={isOk ? 'bg-pistache-50/70 dark:bg-pistache-500/10' : 'bg-amber-50 dark:bg-amber-950/30'}>
                      <td colSpan={3} className="px-4 py-2.5 text-right">
                        ÉCART DE CADRAGE (TVA Collectée − TVA Théorique)
                      </td>
                      <td className={`px-4 py-2.5 text-right num ${isOk ? 'text-pistache-800' : 'text-amber-900 dark:text-amber-300'}`}>
                        {ecart >= 0 ? '+' : ''}{fmtEur(ecart)}
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>
            </div>

            {/* Tableau 2 : Détail des comptes 4457* (Collectée) & 4456* (Déductible) */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
                <div className="px-4 py-3 border-b border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-800/50 flex items-center justify-between text-xs">
                  <h3 className="font-bold text-[#14291a] dark:text-white">
                    2. Comptes TVA Collectée (4457* & 44587)
                  </h3>
                  <span className="num text-[11px] font-semibold text-[#5c7361]">
                    44551 déjà déclaré : {fmtEur(tva.tva_declaree_44551 || 0)}
                  </span>
                </div>
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                    <tr>
                      <th className="px-3 py-2 text-left">Compte</th>
                      <th className="px-3 py-2 text-left">Libellé</th>
                      <th className="px-3 py-2 text-right">Cumul Exercice</th>
                      <th className="px-3 py-2 text-right">Reste CA3</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {collectedAccs.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="px-4 py-6 text-center text-[#5c7361]">
                          Aucun mouvement sur les comptes 4457* / 44587.
                        </td>
                      </tr>
                    ) : (
                      collectedAccs.map((a) => (
                        <tr key={a.account_num}>
                          <td className="px-3 py-2 num font-bold text-pistache-800 dark:text-pistache-300">
                            {a.account_num}
                          </td>
                          <td className="px-3 py-2">
                            <span>{a.account_label}</span>
                            {a.category === 'ATTENTE_FAE' && (
                              <span className="ml-1.5 px-1.5 py-0.2 rounded bg-slate-100 text-slate-600 text-[9px] font-bold">
                                FAE en attente
                              </span>
                            )}
                          </td>
                          <td className="px-3 py-2 text-right num">{fmtEur(a.cumul_exercice)}</td>
                          <td className="px-3 py-2 text-right num font-bold">{fmtEur(a.solde_restant)}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>

              <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
                <div className="px-4 py-3 border-b border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-800/50 flex items-center justify-between text-xs">
                  <h3 className="font-bold text-[#14291a] dark:text-white">
                    3. Comptes TVA Déductible (44562 / 44566 / 44567 / 44586)
                  </h3>
                  <span className="num text-[11px] font-semibold text-[#5c7361]">
                    Reste CA3 : {fmtEur(tva.tva_deductible_solde_restant || 0)}
                  </span>
                </div>
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                    <tr>
                      <th className="px-3 py-2 text-left">Compte</th>
                      <th className="px-3 py-2 text-left">Libellé</th>
                      <th className="px-3 py-2 text-right">Cumul Exercice</th>
                      <th className="px-3 py-2 text-right">Reste CA3</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {deductibleAccs.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="px-4 py-6 text-center text-[#5c7361]">
                          Aucun mouvement sur les comptes 4456* / 44586.
                        </td>
                      </tr>
                    ) : (
                      deductibleAccs.map((a) => (
                        <tr key={a.account_num}>
                          <td className="px-3 py-2 num font-bold text-pistache-800 dark:text-pistache-300">
                            {a.account_num}
                          </td>
                          <td className="px-3 py-2">
                            <span>{a.account_label}</span>
                            {a.category === 'IMMOBILISATIONS' && (
                              <span className="ml-1.5 px-1.5 py-0.2 rounded bg-sky-100 text-sky-900 text-[9px] font-bold">
                                Immo
                              </span>
                            )}
                            {a.category === 'ATTENTE_FNP' && (
                              <span className="ml-1.5 px-1.5 py-0.2 rounded bg-slate-100 text-slate-600 text-[9px] font-bold">
                                FNP en attente
                              </span>
                            )}
                          </td>
                          <td className="px-3 py-2 text-right num">{fmtEur(a.cumul_exercice)}</td>
                          <td className="px-3 py-2 text-right num font-bold">{fmtEur(a.solde_restant)}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )
      })()}

      {tab === 'IMPORTS' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-base font-bold flex items-center gap-2">
                <Upload className="w-4 h-4 text-pistache-600" /> Import FEC (Reprise Dossier) &amp; Documents GED
              </h2>
              <button
                type="button"
                onClick={handleAutoLettrage}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-[11px] font-semibold cursor-pointer"
              >
                <Zap className="w-3.5 h-3.5" /> Lettrage Auto (401/411)
              </button>
            </div>
            <p className="text-xs text-[#5c7361]">
              Importez un FEC 18 colonnes (TAB, | ou ;) avec création automatique des comptes/journaux, conservation du lettrage, reclassement ANC 2022-06 et rattachement automatique des justificatifs par N° de pièce (<span className="num font-semibold">PieceRef</span>).
            </p>

            {/* Étape 1 : Fichier FEC */}
            <div className="p-3.5 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#dce6d2] dark:border-forest-700 space-y-2.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                  <FileSpreadsheet className="w-3.5 h-3.5 text-pistache-700" />
                  1. Fichier FEC (.txt / .csv)
                </span>
                <label className="px-3 py-1.5 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white text-[11px] font-semibold cursor-pointer">
                  {fecFile ? 'Changer le FEC' : 'Choisir un fichier FEC'}
                  <input type="file" accept=".txt,.csv,.fec" onChange={handleSelectFecFile} className="hidden" />
                </label>
              </div>
              {fecPreview && (
                <div className="p-2.5 rounded-lg bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 text-[11px] space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold truncate">{fecPreview.filename}</span>
                    <span className={`px-1.5 py-0.5 rounded-full text-[10px] font-bold ${fecPreview.is_balanced ? 'bg-pistache-100 text-pistache-900' : 'bg-amber-100 text-amber-900'}`}>
                      {fecPreview.is_balanced ? 'Équilibré ✓' : 'Déséquilibre D/C'}
                    </span>
                  </div>
                  <div className="num text-[#445949] dark:text-slate-300">
                    {fecPreview.entries_count} écritures • {fecPreview.lines_count} lignes • {fecPreview.journals_count} journaux • {fecPreview.piece_refs_count} pièces (<span className="font-semibold">PieceRef</span>) • Du {fecPreview.start_date} au {fecPreview.end_date}
                  </div>
                  <FecThirdPartyRootsPanel
                    analysis={fecPreview.third_party_analysis}
                    postImportHints={fecPreview.post_import_hints}
                    options={fecTpOptions}
                    loading={fecPreviewBusy}
                    onChange={(next, refreshNow) => {
                      setFecTpOptions(next)
                      if (refreshNow && fecFile) {
                        void refreshFecPreview(fecFile, next, false)
                      }
                    }}
                    onRefreshPreview={() => {
                      if (fecFile) void refreshFecPreview(fecFile, fecTpOptions, false)
                    }}
                  />
                </div>
              )}

              {/* Étape 2 : Options de reprise */}
              <div className="pt-2 border-t border-[#e3ecd9] dark:border-forest-700 space-y-2">
                <label className="flex items-start gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={fecKeepValidated}
                    onChange={(e) => setFecKeepValidated(e.target.checked)}
                    className="mt-0.5 accent-pistache-600"
                  />
                  <span>
                    <strong className="text-[#14291a] dark:text-white">Garder validées les écritures déjà validées</strong>
                    <span className="block text-[11px] text-[#5c7361]">
                      Celles qui portent une date de validation dans le FEC ne seront plus modifiables. Sinon, tout arrive en brouillard.
                    </span>
                  </span>
                </label>
                <label className="flex items-start gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={fecAttachDocs}
                    onChange={(e) => setFecAttachDocs(e.target.checked)}
                    className="mt-0.5 accent-pistache-600"
                  />
                  <span>
                    <strong className="text-[#14291a] dark:text-white">
                      Attacher automatiquement les documents justificatifs
                    </strong>
                    <span className="block text-[11px] text-[#5c7361]">
                      Condition : nom du document (sans extension) = numéro de pièce <span className="num font-semibold">PieceRef</span> dans le FEC (PDF, images ou archive <span className="num">.zip</span>).
                    </span>
                  </span>
                </label>

                {fecAttachDocs && (
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 hover:bg-pistache-50 text-[11px] font-semibold cursor-pointer">
                        <Paperclip className="w-3.5 h-3.5 text-pistache-700" />
                        Ajouter des justificatifs (PDF / images / .zip)
                        <input
                          type="file"
                          multiple
                          accept=".pdf,.png,.jpg,.jpeg,.webp,.zip,.xml,.txt"
                          onChange={handleAddFecDocs}
                          className="hidden"
                        />
                      </label>
                      {fecDocs.length > 0 && (
                        <span className="text-[11px] font-semibold text-[#445949]">{fecDocs.length} fichier(s)</span>
                      )}
                    </div>

                    {fecDocs.length > 0 && (() => {
                      const refSet = new Set<string>(
                        (fecPreview?.piece_refs || []).map((r: string) => String(r).replace(/\s+/g, ' ').trim().toLowerCase())
                      )
                      return (
                        <div className="max-h-32 overflow-y-auto rounded-lg bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 divide-y divide-[#eef3e8] dark:divide-forest-800 text-[11px]">
                          {fecDocs.map((doc) => {
                            const isZip = doc.name.toLowerCase().endsWith('.zip')
                            const dotIdx = doc.name.lastIndexOf('.')
                            const stem = (dotIdx > 0 ? doc.name.slice(0, dotIdx) : doc.name).replace(/\s+/g, ' ').trim().toLowerCase()
                            const matched = !isZip && (refSet.has(stem) || refSet.has(doc.name.trim().toLowerCase()))
                            return (
                              <div key={doc.name} className="px-2.5 py-1.5 flex items-center justify-between gap-2">
                                <span className="num truncate">{doc.name}</span>
                                <div className="flex items-center gap-1.5 shrink-0">
                                  {isZip ? (
                                    <span className="px-1.5 py-0.5 rounded bg-sky-100 text-sky-900 text-[10px] font-bold">ZIP</span>
                                  ) : !fecPreview ? (
                                    <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px]">En attente FEC</span>
                                  ) : matched ? (
                                    <span className="px-1.5 py-0.5 rounded bg-pistache-100 text-pistache-900 text-[10px] font-bold">
                                      Match PieceRef ✓
                                    </span>
                                  ) : (
                                    <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 text-[10px] font-bold">
                                      Aucun PieceRef
                                    </span>
                                  )}
                                  <button
                                    type="button"
                                    onClick={() => setFecDocs((prev) => prev.filter((x) => x.name !== doc.name))}
                                    className="text-slate-400 hover:text-red-600 cursor-pointer"
                                  >
                                    <X className="w-3 h-3" />
                                  </button>
                                </div>
                              </div>
                            )
                          })}
                        </div>
                      )
                    })()}
                  </div>
                )}
              </div>

              <button
                type="button"
                disabled={!fecFile || fecBusy}
                onClick={handleRunFecImport}
                className="w-full inline-flex items-center justify-center gap-1.5 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-45"
              >
                {fecBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
                {fecBusy
                  ? 'Import FEC en cours...'
                  : `Importer le FEC${fecAttachDocs && fecDocs.length > 0 ? ` & rattacher les pièces (${fecDocs.length})` : ''}`}
              </button>
            </div>

            {fecReport && (
              <div className="p-3 rounded-xl bg-pistache-50/80 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 text-xs space-y-1.5">
                <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-pistache-700" />
                  Rapport d&apos;import FEC
                </div>
                <div className="num text-[11px] text-[#445949] dark:text-slate-200">
                  • <strong>{fecReport.imported_entries}</strong> écritures ({fecReport.imported_lines} lignes) •{' '}
                  <strong>{fecReport.accounts_created || 0}</strong> comptes, <strong>{fecReport.journals_created || 0}</strong> journaux &amp; <strong>{fecReport.third_parties_created || 0}</strong> fiches tiers créés
                  {fecReport.third_party_analysis?.remapped_lines_count > 0 && (
                    <span> ({fecReport.third_party_analysis.remapped_lines_count} ligne(s) normalisée(s))</span>
                  )}
                </div>
                {fecReport.skipped_entries > 0 && (
                  <div className="text-[11px] text-red-700 dark:text-red-300">
                    <div className="font-semibold">{fecReport.skipped_entries} écriture(s) non importée(s) :</div>
                    <ul className="list-disc pl-4 max-h-32 overflow-y-auto">
                      {fecReport.skipped_details.map((s: any, i: number) => (
                        <li key={i}>
                          {s.journal_code} {s.ecriture_num} : {s.reason}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {fecReport.documents_provided > 0 && (
                  <div className="text-[11px] space-y-1">
                    <div className="font-semibold text-pistache-900 dark:text-pistache-200">
                      • Documents GED rattachés sur PieceRef : <strong>{fecReport.attached_documents_count}/{fecReport.documents_provided}</strong>
                    </div>
                    {fecReport.attached_details?.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {fecReport.attached_details.map((ad: any) => (
                          <span key={ad.document_id} className="num px-2 py-0.5 rounded bg-white dark:bg-forest-900 border border-pistache-300 text-[10px]">
                            {ad.filename} → {ad.piece_ref}
                          </span>
                        ))}
                      </div>
                    )}
                    {fecReport.unmatched_documents?.length > 0 && (
                      <div className="text-amber-800 dark:text-amber-300">
                        Non rattachés (aucun PieceRef identique) : {fecReport.unmatched_documents.join(', ')}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          <form onSubmit={handlePayroll} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3">
            <h2 className="text-base font-bold flex items-center gap-2">
              <ClipboardCheck className="w-4 h-4 text-pistache-600" /> Import OD de Paie (Silae / DSN)
            </h2>
            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <input value={payPeriod} onChange={(e) => setPayPeriod(e.target.value)} placeholder="Période" className="col-span-2 px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input type="number" value={brut} onChange={(e) => setBrut(e.target.value)} placeholder="Salaires bruts (641)" className="num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input type="number" value={pat} onChange={(e) => setPat(e.target.value)} placeholder="Charges patronales (645)" className="num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input type="number" value={sal} onChange={(e) => setSal(e.target.value)} placeholder="Charges salariales" className="num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input type="number" value={pas} onChange={(e) => setPas(e.target.value)} placeholder="PAS Impôt source (4421)" className="num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <button type="submit" className="w-full py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer">
              Comptabiliser l'OD de Paie équilibrée
            </button>
          </form>
        </div>
      )}

      {/* Modal Réimputation Compte PCG */}
      {reclassifyTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4"
          onClick={() => setReclassifyTarget(null)}
        >
          <form
            onSubmit={handleConfirmReclassify}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-sm bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl overflow-hidden text-xs"
          >
            <div className="px-5 py-3.5 bg-[#f5f8f1] dark:bg-forest-800 border-b border-[#e6ece0] dark:border-forest-700 flex items-center justify-between">
              <h3 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                <ArrowRightLeft className="w-4 h-4 text-pistache-600" />
                Réimputer la ligne comptable
              </h3>
              <button
                type="button"
                onClick={() => setReclassifyTarget(null)}
                className="p-1 rounded-lg hover:bg-black/5 text-[#5c7361] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3">
              <div className="text-[11px] text-[#5c7361]">
                Compte actuel : <strong className="num text-[#14291a] dark:text-white">{reclassifyTarget.currentAcc}</strong>
                {reclassifyTarget.label && <div className="truncate mt-0.5">{reclassifyTarget.label}</div>}
              </div>
              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                  Nouveau compte PCG 2025
                </label>
                <input
                  required
                  autoFocus
                  value={reclassifyNewAcc}
                  onChange={(e) => setReclassifyNewAcc(e.target.value)}
                  placeholder="Ex: 622600"
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                />
                <p className="text-[10px] text-[#7a8f7e] mt-1">
                  Les comptes 79x sont bloqués en PCG 2025 (ANC 2022-06).
                </p>
              </div>
            </div>
            <div className="px-5 py-3 bg-[#fafcf8] dark:bg-forest-800/60 border-t border-[#eef3e8] dark:border-forest-800 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setReclassifyTarget(null)}
                className="px-3 py-1.5 rounded-xl border border-[#dce6d2] text-[#5c7361] font-semibold cursor-pointer"
              >
                Annuler
              </button>
              <button
                type="submit"
                className="px-4 py-1.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer"
              >
                Confirmer la réimputation
              </button>
            </div>
          </form>
        </div>
      )}
      <EdiTransmitModal
        open={tvaEdiModalOpen}
        company={company}
        fy={fy}
        flowType="TVA"
        periodLabel={tvaOdPeriod}
        onClose={() => setTvaEdiModalOpen(false)}
        onTransmissionSuccess={(tx) => {
          setMsg(`Déclaration EDI-TVA (${tx.form_code}) transmise via ${tx.partner} (${tx.status}) — Suivi ${tx.external_tracking_id} ✓`)
        }}
      />
    </div>
  )
}

const StatusPill: React.FC<{ status: string }> = ({ status }) => {
  const styles: Record<string, string> = {
    VALIDE_EC: 'bg-[#14291a] text-pistache-300',
    REVISE: 'bg-pistache-100 text-pistache-800 dark:bg-pistache-500/20 dark:text-pistache-300',
    EN_COURS: 'bg-blue-100 text-blue-800 dark:bg-blue-500/20 dark:text-blue-300',
    A_JUSTIFIER: 'bg-amber-100 text-amber-900 dark:bg-amber-500/20 dark:text-amber-300',
    A_REVISER: 'bg-slate-100 text-slate-600 dark:bg-forest-800 dark:text-slate-400',
  }
  const labels: Record<string, string> = {
    VALIDE_EC: 'Validé EC',
    REVISE: 'Révisé ✓',
    EN_COURS: 'En cours',
    A_JUSTIFIER: 'À justifier',
    A_REVISER: 'À réviser',
  }
  return (
    <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold shrink-0 ${styles[status] || styles.A_REVISER}`}>
      {labels[status] || status}
    </span>
  )
}
