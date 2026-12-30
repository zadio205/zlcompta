import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  Send,
  ShieldCheck,
  ShieldAlert,
  AlertTriangle,
  CheckCircle2,
  Download,
  Upload,
  CopyPlus,
  ExternalLink,
  Calendar,
  CreditCard,
  FileSpreadsheet,
  ArrowLeft,
  Save,
  X,
  RefreshCw,
  RotateCcw,
  FileText,
  ArrowUpRight,
  SlidersHorizontal,
  Sparkles,
  Search,
} from 'lucide-react'
import { tvaPeriodCode, tvaPeriods } from '../utils/fiscalYear'
import { api, downloadBlobFromUrl, fmtEur } from '../api/client'
import { LiasseZoneDrawer } from '../components/LiasseZoneDrawer'
import {
  Company,
  EdiFormUi,
  EdiTransmission,
  EdiValidationItem,
  EdiWorkspacePreview,
  FiscalYear,
} from '../types'
import { recomputeFormsRealtime, resolveValidationTarget } from '../utils/formulaEval'
import { PdfPreview } from '../components/PdfPreview'

interface Props {
  company: Company
  fy: FiscalYear
  onGoToPlaquette: () => void
  canAdminister: boolean
}

const REGIME_OPTIONS: { value: string; label: string; regime: string; taxSystem: string; sciComplete?: boolean }[] = [
  { value: 'REEL_NORMAL:IS', label: 'IS — Réel Normal (2065 + 2050–2058)', regime: 'REEL_NORMAL', taxSystem: 'IS' },
  { value: 'REEL_SIMPLIFIE:IS', label: 'IS — Réel Simplifié (2065 + 2033-A..G)', regime: 'REEL_SIMPLIFIE', taxSystem: 'IS' },
  { value: 'REEL_NORMAL:IR', label: 'BIC / IR — Réel Normal (2031 + 2050–2058)', regime: 'REEL_NORMAL', taxSystem: 'IR' },
  { value: 'REEL_SIMPLIFIE:IR', label: 'BIC / IR — Réel Simplifié (2031 + 2033-A..G)', regime: 'REEL_SIMPLIFIE', taxSystem: 'IR' },
  { value: 'BNC:IR', label: 'BNC — Déclaration Contrôlée (2035-SD / A / B / E)', regime: 'BNC', taxSystem: 'IR' },
  { value: 'SCI_S:IR', label: 'SCI — Revenus Fonciers Simplifiée (2072-S / A1 / A2)', regime: 'SCI', taxSystem: 'IR', sciComplete: false },
  { value: 'SCI_C:IR', label: 'SCI — Revenus Fonciers Complète (2072-C / A1 / A2)', regime: 'SCI', taxSystem: 'IR', sciComplete: true },
]

function statusBadgeClasses(tx: EdiTransmission): string {
  const s = (tx.status || '').toUpperCase()
  if (tx.transmission_kind !== 'REEL') {
    return 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-forest-800 dark:text-slate-300 dark:border-forest-700'
  }
  if (s === 'ACCEPTED' || s === 'ACCEPTE_ACS') {
    return 'bg-pistache-100 text-pistache-900 border-pistache-300 dark:bg-pistache-500/20 dark:text-pistache-300 dark:border-pistache-500/40'
  }
  if (s === 'REJECTED' || s === 'REJETE_ARS') {
    return 'bg-red-100 text-red-800 border-red-300 dark:bg-red-950/60 dark:text-red-300 dark:border-red-800'
  }
  return 'bg-amber-100 text-amber-900 border-amber-300 dark:bg-amber-950/50 dark:text-amber-300 dark:border-amber-800'
}

export const EdiTeletransmissionPage: React.FC<Props> = ({ company, fy, onGoToPlaquette, canAdminister }) => {
  const [tab, setTab] = useState<'LIASSE' | 'TVA' | 'PAIEMENT' | 'JOURNAL' | 'MILLESIMES'>('LIASSE')

  // État Liasse Fiscale & Télétransmission (/api/edi/*)
  const [selectedMillesime, setSelectedMillesime] = useState<number>(fy.millesime || 2026)
  const [selectedRegimeKey, setSelectedRegimeKey] = useState<string>(
    company.tax_regime === 'BNC'
      ? 'BNC:IR'
      : company.tax_regime === 'SCI'
        ? 'SCI_S:IR'
        : `${company.tax_regime}:${company.tax_system}`
  )
  const [workspace, setWorkspace] = useState<EdiWorkspacePreview | null>(null)
  const [activeFormCode, setActiveFormCode] = useState<string>('')
  const [zoneOverrides, setZoneOverrides] = useState<Record<string, Record<string, number | string>>>({})
  const [validationState, setValidationState] = useState<{
    checked: boolean
    valid: boolean
    blockingErrors: EdiValidationItem[]
    warnings: EdiValidationItem[]
    allChecks: EdiValidationItem[]
  }>({ checked: false, valid: true, blockingErrors: [], warnings: [], allChecks: [] })
  const [highlightedZone, setHighlightedZone] = useState<{ formCode: string; zoneCode: string } | null>(null)
  const [drawerTarget, setDrawerTarget] = useState<{ formCode: string; zoneCode: string } | null>(null)
  const [simulateOutcome, setSimulateOutcome] = useState<'ACCEPTED' | 'REJECTED'>('ACCEPTED')
  const [busyAction, setBusyAction] = useState<string>('')
  const [refreshingTxId, setRefreshingTxId] = useState<number | null>(null)

  // États complémentaires (TVA, Paiement, Transmissions, Millésimes)
  const [tva, setTva] = useState<any>(null)
  const [tvaPdfReady, setTvaPdfReady] = useState(false) // imprimé officiel rempli et affiché dans l'onglet TVA
  const [tvaPeriod, setTvaPeriod] = useState('') // vide : dernière période terminée
  const [tvaExig, setTvaExig] = useState<'DEBITS' | 'ENCAISSEMENTS'>('DEBITS')
  const [transmissions, setTransmissions] = useState<EdiTransmission[]>([])
  const [millesimes, setMillesimes] = useState<any[]>([])
  const [editingYear, setEditingYear] = useState<number | null>(null)
  const [editDraft, setEditDraft] = useState<any>(null)
  const [cloneToYear, setCloneToYear] = useState<string>('2027')
  const [payTaxType, setPayTaxType] = useState('IS')
  const [payAmount, setPayAmount] = useState('')
  const [expandedTxId, setExpandedTxId] = useState<number | null>(null)
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')

  const rowRefs = useRef<Record<string, HTMLTableRowElement | null>>({})

  const activeRegimeCfg = useMemo(() => {
    return (
      REGIME_OPTIONS.find((o) => o.value === selectedRegimeKey) || {
        value: `${company.tax_regime}:${company.tax_system}`,
        label: `${company.tax_regime} (${company.tax_system})`,
        regime: company.tax_regime,
        taxSystem: company.tax_system,
        sciComplete: false,
      }
    )
  }, [selectedRegimeKey, company.tax_regime, company.tax_system])

  // Réinitialiser le régime/millésime quand le dossier ou l'exercice change
  useEffect(() => {
    setSelectedMillesime(fy.millesime || 2026)
    const defaultKey =
      company.tax_regime === 'BNC'
        ? 'BNC:IR'
        : company.tax_regime === 'SCI'
          ? 'SCI_S:IR'
          : `${company.tax_regime}:${company.tax_system}`
    setSelectedRegimeKey(defaultKey)
    setZoneOverrides({})
  }, [company.id, fy.id])

  const loadWorkspace = async (
    targetMillesime = selectedMillesime,
    regimeCfg = activeRegimeCfg,
    overrides = zoneOverrides
  ) => {
    try {
      setErrMsg('')
      const ws: EdiWorkspacePreview = await api.previewEdiLiasse({
        company_id: company.id,
        fiscal_year_id: fy.id,
        millesime: targetMillesime,
        regime: regimeCfg.regime,
        tax_system: regimeCfg.taxSystem,
        sci_complete: Boolean(regimeCfg.sciComplete),
        zone_overrides: overrides,
      })
      setWorkspace(ws)
      if (!activeFormCode || !ws.forms_ui.some((f) => f.form_code === activeFormCode)) {
        setActiveFormCode(ws.forms_ui[0]?.form_code || '')
      }
      setValidationState({
        checked: true,
        valid: ws.is_valid,
        blockingErrors: ws.blocking_errors || [],
        warnings: (ws.validation_results || []).filter((v) => !v.blocking && v.ok === false),
        allChecks: ws.validation_results || [],
      })
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors du chargement de la liasse.')
    }
  }

  const loadMeta = async () => {
    const [txs, m] = await Promise.all([
      api.listEdiGatewayTransmissions(company.id),
      api.listMillesimesV2(),
    ])
    setTransmissions(txs)
    setMillesimes(m)
    const maxY = Math.max(...m.map((x: any) => x.millesime), 2026)
    setCloneToYear(String(maxY + 1))
  }

  useEffect(() => {
    setTvaPeriod('')
  }, [company.id, fy.id])

  useEffect(() => {
    let current = true
    api
      .getTva(company.id, fy.id, tvaPeriod, tvaExig)
      .then((t) => current && setTva(t))
      .catch((err) => current && tvaPeriod && setErrMsg(err.message))
    return () => {
      current = false
    }
  }, [company.id, fy.id, tvaPeriod, tvaExig])

  const tvaPdfUrl = tva ? api.getTvaPdfUrl(company.id, fy.id, tva.period_code, tva.exigibilite) : ''

  useEffect(() => {
    loadMeta()
  }, [company.id, fy.id])

  useEffect(() => {
    loadWorkspace(selectedMillesime, activeRegimeCfg, {})
    setZoneOverrides({})
  }, [company.id, fy.id, selectedMillesime, selectedRegimeKey])

  // Recalcul temps réel (0 ms) des champs COMPUTED lors de la saisie manuelle d'une surcharge
  const liveFormsUi: EdiFormUi[] = useMemo(() => {
    if (!workspace) return []
    return recomputeFormsRealtime(workspace.forms_ui, zoneOverrides)
  }, [workspace, zoneOverrides])

  const activeForm = useMemo(() => {
    return liveFormsUi.find((f) => f.form_code === activeFormCode) || liveFormsUi[0] || null
  }, [liveFormsUi, activeFormCode])

  const overrideCount = useMemo(() => {
    return Object.values(zoneOverrides).reduce((acc, m) => acc + Object.keys(m).length, 0)
  }, [zoneOverrides])

  const handleZoneChange = (formCode: string, zoneCode: string, rawVal: string, fieldType: 'NUMERIC' | 'TEXT' | 'COMPUTED') => {
    setZoneOverrides((prev) => {
      const nextForm = { ...(prev[formCode] || {}) }
      if (rawVal === '') {
        delete nextForm[zoneCode]
      } else if (fieldType === 'TEXT') {
        nextForm[zoneCode] = rawVal
      } else {
        const parsed = parseFloat(rawVal.replace(',', '.'))
        if (!Number.isNaN(parsed)) {
          nextForm[zoneCode] = parsed
        }
      }
      const next = { ...prev }
      if (Object.keys(nextForm).length === 0) {
        delete next[formCode]
      } else {
        next[formCode] = nextForm
      }
      return next
    })
  }

  const handleResetZone = (formCode: string, zoneCode: string) => {
    setZoneOverrides((prev) => {
      const nextForm = { ...(prev[formCode] || {}) }
      delete nextForm[zoneCode]
      const next = { ...prev }
      if (Object.keys(nextForm).length === 0) delete next[formCode]
      else next[formCode] = nextForm
      return next
    })
  }

  const handleResetAllOverrides = async () => {
    setZoneOverrides({})
    await loadWorkspace(selectedMillesime, activeRegimeCfg, {})
    setMsg('Toutes les surcharges manuelles ont été réinitialisées depuis la balance.')
  }

  const handleDrawerOverrideChanged = (res: any, action: 'SAVED' | 'DELETED') => {
    if (workspace && res.forms_ui) {
      setWorkspace({
        ...workspace,
        forms_ui: res.forms_ui,
        pivot: res.pivot,
        is_valid: Boolean(res.is_valid),
        overrides_count: res.overrides_count,
        validation_results: res.validation_results || [],
        blocking_errors: res.blocking_errors || [],
      })
      setValidationState({
        checked: true,
        valid: Boolean(res.is_valid),
        blockingErrors: res.blocking_errors || [],
        warnings: (res.validation_results || []).filter((v: any) => !v.blocking && v.ok === false),
        allChecks: res.validation_results || [],
      })
    }
    if (drawerTarget) {
      handleResetZone(drawerTarget.formCode, drawerTarget.zoneCode)
      setMsg(
        action === 'SAVED'
          ? `Surcharge persistée & scellée PAF sur ${drawerTarget.formCode} case ${drawerTarget.zoneCode} — totaux recalculés ✓`
          : `Surcharge supprimée sur ${drawerTarget.formCode} case ${drawerTarget.zoneCode} — valeur balance rétablie ✓`
      )
    }
  }

  // Bouton "Contrôler la liasse" -> POST /api/edi/validate
  const handleValidateLiasse = async () => {
    setBusyAction('validate')
    setMsg('')
    setErrMsg('')
    try {
      const res = await api.validateEdiGateway({
        company_id: company.id,
        fiscal_year_id: fy.id,
        millesime: selectedMillesime,
        regime: activeRegimeCfg.regime,
        tax_system: activeRegimeCfg.taxSystem,
        sci_complete: Boolean(activeRegimeCfg.sciComplete),
        zone_overrides: zoneOverrides,
      })
      if (res.forms_ui && workspace) {
        setWorkspace({ ...workspace, forms_ui: res.forms_ui, pivot: res.pivot, is_valid: res.valid })
      }
      setValidationState({
        checked: true,
        valid: Boolean(res.valid),
        blockingErrors: res.blocking_errors || [],
        warnings: res.warnings || [],
        allChecks: res.schema_validations || [],
      })
      if (res.valid) {
        setMsg(`Contrôle EDI-TDFC validé (${res.forms_count} formulaires, 0 erreur bloquante) — Prêt à télétransmettre ✓`)
      } else {
        setErrMsg(`${(res.blocking_errors || []).length} erreur(s) bloquante(s) détectée(s) — corrigez les cases signalées avant envoi.`)
      }
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setBusyAction('')
    }
  }

  // Bouton "Télétransmettre (EDI-TDFC)" -> POST /api/edi/submit
  const handleSubmitLiasse = async () => {
    setBusyAction('submit')
    setMsg('')
    setErrMsg('')
    try {
      const tx = await api.submitEdiGateway({
        company_id: company.id,
        fiscal_year_id: fy.id,
        millesime: selectedMillesime,
        regime: activeRegimeCfg.regime,
        tax_system: activeRegimeCfg.taxSystem,
        sci_complete: Boolean(activeRegimeCfg.sciComplete),
        zone_overrides: zoneOverrides,
        simulate_outcome: workspace?.provider === 'mock' ? simulateOutcome : undefined,
      })
      setMsg(
        `Liasse ${tx.form_type || ''} millésime ${tx.millesime} : ${tx.status_label || tx.status}. Suivi ${tx.external_tracking_id}.`
      )
      await loadMeta()
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setBusyAction('')
    }
  }

  // Bouton "Actualiser le statut" -> GET /api/edi/transmissions/{id}/status
  const handleRefreshStatus = async (txId: number) => {
    setRefreshingTxId(txId)
    setErrMsg('')
    try {
      const updated = await api.refreshEdiTransmissionStatus(txId)
      setTransmissions((prev) => prev.map((t) => (t.id === txId ? { ...t, ...updated } : t)))
      setMsg(
        `Statut actualisé (${updated.external_tracking_id || txId}) : ${updated.status_label || updated.status}${
          updated.dgfip_ack_ref ? ` • Réf. ${updated.dgfip_ack_ref}` : ''
        }`
      )
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setRefreshingTxId(null)
    }
  }

  // Navigation directe depuis une erreur/avertissement vers le tableau & la case concernés
  const handleJumpToValidationItem = (item: EdiValidationItem) => {
    const target = resolveValidationTarget(item, liveFormsUi)
    if (target.formCode) {
      setActiveFormCode(target.formCode)
      if (target.zoneCode) {
        setHighlightedZone({ formCode: target.formCode, zoneCode: target.zoneCode })
        setTimeout(() => {
          const el = rowRefs.current[`${target.formCode}:${target.zoneCode}`]
          if (el) {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' })
          }
        }, 60)
      }
    }
  }

  // Actions existantes (TVA, Paiement, Millésimes)
  const handleGenerateLegacy = async (procedure: 'EDI-TVA' | 'EDI-PAIEMENT') => {
    setMsg('')
    setErrMsg('')
    try {
      const tx = await api.generateEdi(company.id, {
        fiscal_year_id: fy.id,
        procedure,
        period_label: fy.label,
        period_code: tva?.period_code,
        exigibilite: tvaExig,
        tax_type: payTaxType,
        amount_override: payAmount ? parseFloat(payAmount) : undefined,
      })
      setMsg(`${procedure} : fichier généré, non transmis à la DGFiP. Réf. ${tx.interchange_ref}.`)
      setExpandedTxId(tx.id)
      setTab('JOURNAL')
      await loadMeta()
    } catch (err: any) {
      setErrMsg(err.message)
    }
  }

  const handleCloneMillesime = async (fromYear: number) => {
    const toYr = parseInt(cloneToYear, 10)
    if (!toYr || toYr < 2024) return
    await api.cloneMillesime({ from_year: fromYear, to_year: toYr })
    setMsg(`Millésime ${toYr} créé depuis ${fromYear} (taux, dates et numéros CERFA repris) ✓`)
    await loadMeta()
  }

  const handleImportMillesime = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (!f) return
    try {
      const res = await api.importMillesimeFile(f)
      setMsg(`Pack Millésime ${res.millesime} importé avec succès (${res.forms_registry?.length || 0} formulaires) ✓`)
      await loadMeta()
    } catch (err: any) {
      setErrMsg(err.message)
    }
  }

  const startEditMillesime = (m: any) => {
    setEditingYear(m.millesime)
    setEditDraft({
      label: m.label,
      campaign_open_tva: m.campaign_open_tva,
      campaign_open_paiement: m.campaign_open_paiement,
      campaign_open_tdfc: m.campaign_open_tdfc,
      dgfip_acceptance_deadline: m.dgfip_acceptance_deadline,
      is_reduced_rate: m.is_reduced_rate,
      is_reduced_threshold: m.is_reduced_threshold,
      is_normal_rate: m.is_normal_rate,
      cir_operating_rate: m.cir_operating_rate,
      cii_rate: m.cii_rate,
      cvae_rate_max: m.cvae_rate_max,
      cerfa_revisions: { ...(m.cerfa_revisions || {}) },
    })
  }

  const handleSaveMillesime = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editingYear || !editDraft) return
    await api.updateMillesime(editingYear, editDraft)
    setMsg(`Millésime ${editingYear} mis à jour et persisté dans le référentiel JSON ✓`)
    setEditingYear(null)
    setEditDraft(null)
    await loadMeta()
  }

  const blockingCountByForm = useMemo(() => {
    const map: Record<string, number> = {}
    for (const err of validationState.blockingErrors) {
      if (err.form) map[err.form] = (map[err.form] || 0) + 1
    }
    return map
  }, [validationState.blockingErrors])

  const availableYears = useMemo(() => {
    const set = new Set<number>([2024, 2025, 2026])
    millesimes.forEach((m) => set.add(Number(m.millesime)))
    return Array.from(set).sort((a, b) => a - b)
  }, [millesimes])

  const hasBlockingErrors = validationState.blockingErrors.length > 0

  return (
    <div className="space-y-4">
      {/* === EN-TÊTE COMPACT & ONGLETS PRINCIPAUX === */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 flex-wrap">
          <h1 className="text-lg font-bold text-[#14291a] dark:text-white tracking-tight">
            Liasse Fiscale & Télétransmission (EDI-TDFC)
          </h1>
          <span className="num px-2.5 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 text-xs font-semibold">
            SIREN {company.siren} • {workspace?.provider === 'mock' ? 'Connecteur Mock Local' : `Partenaire ${workspace?.provider || 'EDI'}`}
          </span>
          {msg && (
            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-pistache-50 border border-pistache-300 text-[11px] font-medium text-pistache-900 max-w-lg truncate">
              <CheckCircle2 className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
              <span className="truncate">{msg}</span>
              <button onClick={() => setMsg('')} className="cursor-pointer opacity-60 hover:opacity-100">
                <X className="w-3 h-3" />
              </button>
            </span>
          )}
          {errMsg && (
            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-red-50 border border-red-300 text-[11px] font-medium text-red-800 max-w-lg truncate">
              <ShieldAlert className="w-3.5 h-3.5 text-red-600 shrink-0" />
              <span className="truncate">{errMsg}</span>
              <button onClick={() => setErrMsg('')} className="cursor-pointer opacity-60 hover:opacity-100">
                <X className="w-3 h-3" />
              </button>
            </span>
          )}
        </div>

        <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-xs flex-wrap">
          {(
            [
              ['LIASSE', 'Liasse & EDI-TDFC'],
              ['JOURNAL', `Historique (${transmissions.length})`],
              ['TVA', 'EDI-TVA'],
              ['PAIEMENT', 'EDI-PAIEMENT'],
              ['MILLESIMES', `Millésimes (${millesimes.length})`],
            ] as const
          ).map(([id, lbl]) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className={`px-3 py-1 rounded-lg font-semibold cursor-pointer ${
                tab === id
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                  : 'text-[#5c7361]'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      {/* ========================================================================= */}
      {/* TAB 1 : LIASSE FISCALE INTERACTIVE, CONTRÔLES & TÉLÉTRANSMISSION EDI-TDFC */}
      {/* ========================================================================= */}
      {tab === 'LIASSE' && (
        <div className="space-y-4">
          {/* Barre de pilotage : Sélecteur Millésime, Régime / Pack, Contrôle & Envoi */}
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 shadow-xs flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <div>
                <label className="block text-[10px] font-semibold uppercase tracking-wide text-[#5c7361] mb-1">
                  Millésime DGFiP
                </label>
                <div className="inline-flex rounded-xl bg-[#f4f7f0] dark:bg-forest-800 p-0.5 border border-[#dce6d2] dark:border-forest-700">
                  {availableYears.map((yr) => (
                    <button
                      key={yr}
                      onClick={() => setSelectedMillesime(yr)}
                      className={`num px-3 py-1 rounded-lg font-bold transition-all cursor-pointer ${
                        selectedMillesime === yr
                          ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 shadow-xs'
                          : 'text-[#445949] dark:text-slate-300 hover:bg-white/70'
                      }`}
                    >
                      {yr}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-[10px] font-semibold uppercase tracking-wide text-[#5c7361] mb-1">
                  Régime & Pack de formulaires
                </label>
                <select
                  value={selectedRegimeKey}
                  onChange={(e) => setSelectedRegimeKey(e.target.value)}
                  className="px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold text-xs text-[#14291a] dark:text-white"
                >
                  {REGIME_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              {workspace?.provider === 'mock' && (
                <div>
                  <label className="block text-[10px] font-semibold uppercase tracking-wide text-[#5c7361] mb-1">
                    Simulation, aucun envoi à la DGFiP
                  </label>
                  <select
                    value={simulateOutcome}
                    onChange={(e) => setSimulateOutcome(e.target.value as 'ACCEPTED' | 'REJECTED')}
                    className="px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold text-xs"
                  >
                    <option value="ACCEPTED">Simuler une acceptation</option>
                    <option value="REJECTED">Simuler un rejet</option>
                  </select>
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {overrideCount > 0 && (
                <button
                  onClick={handleResetAllOverrides}
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-amber-300 bg-amber-50 text-amber-900 text-xs font-semibold cursor-pointer hover:bg-amber-100"
                >
                  <RotateCcw className="w-3.5 h-3.5" /> Réinitialiser ({overrideCount})
                </button>
              )}
              <button
                onClick={handleValidateLiasse}
                disabled={busyAction !== ''}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-[#14291a] dark:border-pistache-400 text-[#14291a] dark:text-pistache-300 bg-white dark:bg-forest-800 hover:bg-[#f4f7f0] text-xs font-bold cursor-pointer disabled:opacity-50"
              >
                <ShieldCheck className="w-3.5 h-3.5" />
                {busyAction === 'validate' ? 'Contrôle...' : 'Contrôler la liasse'}
              </button>
              <button
                onClick={handleSubmitLiasse}
                disabled={hasBlockingErrors || busyAction !== '' || !workspace}
                title={
                  hasBlockingErrors
                    ? 'Corrigez les erreurs bloquantes avant de télétransmettre.'
                    : 'Transmettre la liasse au connecteur EDI-TDFC'
                }
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed hover:opacity-95"
              >
                <Send className="w-3.5 h-3.5" />
                {busyAction === 'submit' ? 'Transmission...' : 'Télétransmettre (EDI-TDFC)'}
              </button>
            </div>
          </div>

          {/* Onglets automatiques des formulaires du pack correspondant au régime */}
          {workspace && (
            <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
              {liveFormsUi.map((f) => {
                const active = activeForm?.form_code === f.form_code
                const errCount = blockingCountByForm[f.form_code] || 0
                const modCount = f.fields.filter((fld) => !fld.internal && fld.is_overridden).length
                return (
                  <button
                    key={f.form_code}
                    onClick={() => setActiveFormCode(f.form_code)}
                    className={`shrink-0 px-3 py-2 rounded-xl border text-xs font-semibold flex items-center gap-2 transition-all cursor-pointer ${
                      active
                        ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 border-[#14291a] dark:border-pistache-500 shadow-xs'
                        : 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-slate-200 border-[#e6ece0] dark:border-forest-800 hover:bg-[#f4f7f0]'
                    }`}
                  >
                    <span className="num font-bold">{f.form_code.replace('-SD', '')}</span>
                    {f.cerfa_ref && (
                      <span className={`num text-[10px] ${active ? 'opacity-75' : 'text-[#5c7361]'}`}>
                        {f.cerfa_ref}
                      </span>
                    )}
                    {modCount > 0 && (
                      <span className="px-1.5 py-0.2 rounded-full bg-amber-400 text-[#14291a] text-[9px] font-bold">
                        {modCount}
                      </span>
                    )}
                    {errCount > 0 && (
                      <span className="px-1.5 py-0.2 rounded-full bg-red-600 text-white text-[9px] font-bold">
                        {errCount}
                      </span>
                    )}
                  </button>
                )
              })}
            </div>
          )}

          {/* Grille principale : Tableau des cases à gauche (8 cols) + Panneau de contrôle à droite (4 cols) */}
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-start">
            {/* === GAUCHE : VISUALISATION & ÉDITION MANUELLE DES CASES === */}
            <div className="xl:col-span-8 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 shadow-xs overflow-hidden">
              {!activeForm ? (
                <div className="p-8 text-center text-xs text-[#5c7361]">
                  Chargement des tableaux de la liasse fiscale...
                </div>
              ) : (
                <>
                  <div className="px-5 py-3.5 border-b border-[#eef3e8] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2 bg-[#fafcf8] dark:bg-forest-950/40">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="num px-2 py-0.5 rounded-lg bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 font-extrabold text-xs">
                          {activeForm.form_code}
                        </span>
                        <h2 className="text-sm font-bold text-[#14291a] dark:text-white">{activeForm.title}</h2>
                      </div>
                      <div className="text-[11px] text-[#5c7361] mt-0.5 flex items-center gap-2 flex-wrap">
                        <span>Cerfa {activeForm.cerfa_ref || 'DGFiP'}</span>
                        <span>•</span>
                        <span>Code EDI : <strong className="num">{activeForm.edifact_code || '—'}</strong></span>
                        <span>•</span>
                        <span className="inline-flex items-center gap-1 text-pistache-700 dark:text-pistache-400 font-medium">
                          <Sparkles className="w-3 h-3" /> Cliquez sur une ligne pour ouvrir le détail PCG & surcharge auditée
                        </span>
                      </div>
                    </div>
                    <button
                      onClick={onGoToPlaquette}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 text-[11px] font-semibold text-[#445949] dark:text-slate-200 hover:bg-[#f4f7f0] cursor-pointer"
                    >
                      <ArrowLeft className="w-3 h-3" /> Aperçu PDF CERFA
                    </button>
                  </div>

                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase tracking-wider text-[#5c7361]">
                        <tr>
                          <th className="px-3 py-2.5 text-left w-24">Code Zone</th>
                          <th className="px-3 py-2.5 text-left">Libellé officiel DGFiP</th>
                          <th className="px-3 py-2.5 text-right w-32">Balance</th>
                          <th className="px-3 py-2.5 text-right w-44">Valeur déclarée (Surcharge)</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                        {activeForm.fields
                          .filter((fld) => !fld.internal)
                          .map((fld) => {
                            const rowKey = `${activeForm.form_code}:${fld.zone_code}`
                            const isHighlighted =
                              highlightedZone?.formCode === activeForm.form_code &&
                              highlightedZone?.zoneCode === fld.zone_code
                            const isComputed = fld.type === 'COMPUTED'
                            const isText = fld.type === 'TEXT'
                            const ovVal = zoneOverrides[activeForm.form_code]?.[fld.zone_code]
                            const inputVal =
                              ovVal !== undefined
                                ? String(ovVal)
                                : isText
                                  ? String(fld.effective_value ?? '')
                                  : String(fld.effective_value ?? 0)

                            return (
                              <tr
                                key={fld.zone_code}
                                ref={(el) => {
                                  rowRefs.current[rowKey] = el
                                }}
                                onClick={() => setDrawerTarget({ formCode: activeForm.form_code, zoneCode: fld.zone_code })}
                                title="Cliquer pour inspecter les comptes PCG et saisir une surcharge auditée"
                                className={`transition-colors cursor-pointer group ${
                                  isHighlighted
                                    ? 'bg-red-50/90 dark:bg-red-950/40 ring-2 ring-inset ring-red-400'
                                    : fld.is_total
                                      ? 'bg-[#f4f8ee] dark:bg-forest-800/50 font-semibold hover:bg-pistache-100/70 dark:hover:bg-forest-800'
                                      : fld.is_overridden
                                        ? 'bg-amber-50/60 dark:bg-amber-950/20 hover:bg-amber-100/60'
                                        : 'hover:bg-[#f4f8ee]/70 dark:hover:bg-forest-800/40'
                                }`}
                              >
                                <td className="px-3 py-2 align-middle">
                                  <div className="flex items-center gap-1.5">
                                    <span
                                      className={`num inline-flex items-center justify-center min-w-[2.5rem] px-1.5 py-0.5 rounded-md font-bold text-[11px] border ${
                                        isHighlighted
                                          ? 'bg-red-600 text-white border-red-700'
                                          : fld.is_total
                                            ? 'bg-[#14291a] text-pistache-300 border-[#14291a]'
                                            : 'bg-[#f5f8f1] dark:bg-forest-800 text-[#14291a] dark:text-pistache-300 border-[#dce6d2] dark:border-forest-700'
                                      }`}
                                    >
                                      {fld.zone_code}
                                    </span>
                                  </div>
                                  {fld.column && fld.column !== 'MONTANT' && fld.column !== 'TEXT' && (
                                    <div className="text-[9px] uppercase text-[#7a8f7e] mt-0.5 font-semibold">
                                      {fld.column}
                                    </div>
                                  )}
                                </td>

                                <td className="px-3 py-2 align-middle">
                                  <div className="text-[#14291a] dark:text-slate-100 leading-snug">
                                    {fld.label}
                                  </div>
                                  <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
                                    {isComputed && (
                                      <span className="inline-flex items-center gap-1 px-1.5 py-0.2 rounded bg-pistache-100/80 dark:bg-pistache-500/15 text-pistache-800 dark:text-pistache-300 text-[9px] font-semibold">
                                        CALCULÉ{fld.formula ? ` : ${fld.formula}` : ''}
                                      </span>
                                    )}
                                    {fld.is_overridden && (
                                      <span
                                        title={fld.override_reason || 'Surcharge manuelle'}
                                        className="inline-flex items-center gap-1 px-1.5 py-0.2 rounded bg-amber-200/80 text-amber-950 text-[9px] font-bold"
                                      >
                                        <SlidersHorizontal className="w-2.5 h-2.5" />
                                        {fld.override_reason ? `Surcharge : ${fld.override_reason}` : 'Surcharge manuelle'}
                                      </span>
                                    )}
                                    <span className="inline-flex items-center gap-0.5 text-[9px] text-pistache-700 dark:text-pistache-400 opacity-0 group-hover:opacity-100 transition-opacity font-semibold">
                                      <Search className="w-2.5 h-2.5" /> Détail PCG
                                    </span>
                                  </div>
                                </td>

                                <td className="px-3 py-2 text-right align-middle num text-[#5c7361]">
                                  {isText
                                    ? String(fld.base_value || '—')
                                    : fmtEur(Number(fld.base_value || 0))}
                                </td>

                                <td className="px-3 py-2 text-right align-middle">
                                  {isComputed ? (
                                    <div className="inline-flex items-center justify-end gap-1.5">
                                      <span
                                        className={`num text-xs font-extrabold ${
                                          fld.is_total
                                            ? 'text-[#14291a] dark:text-pistache-300 text-[13px]'
                                            : 'text-[#14291a] dark:text-white'
                                        }`}
                                      >
                                        {fmtEur(Number(fld.effective_value || 0))}
                                      </span>
                                    </div>
                                  ) : (
                                    <div
                                      className="flex items-center justify-end gap-1"
                                      onClick={(e) => e.stopPropagation()}
                                    >
                                      <input
                                        type={isText ? 'text' : 'number'}
                                        step={isText ? undefined : '0.01'}
                                        value={inputVal}
                                        onChange={(e) =>
                                          handleZoneChange(activeForm.form_code, fld.zone_code, e.target.value, fld.type)
                                        }
                                        className={`w-36 px-2 py-1 rounded-lg border text-xs transition-colors ${
                                          isText ? 'text-left' : 'text-right num font-semibold'
                                        } ${
                                          fld.is_overridden
                                            ? 'border-amber-400 bg-amber-50 dark:bg-amber-950/40 text-amber-950 dark:text-amber-200'
                                            : 'border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-[#14291a] dark:text-white'
                                        }`}
                                      />
                                      <button
                                        type="button"
                                        onClick={() =>
                                          setDrawerTarget({ formCode: activeForm.form_code, zoneCode: fld.zone_code })
                                        }
                                        title="Ouvrir le détail PCG & enregistrer la surcharge avec motif"
                                        className="p-1 rounded-md text-pistache-700 hover:bg-pistache-100 cursor-pointer"
                                      >
                                        <Search className="w-3.5 h-3.5" />
                                      </button>
                                      {ovVal !== undefined && (
                                        <button
                                          type="button"
                                          onClick={() => handleResetZone(activeForm.form_code, fld.zone_code)}
                                          title="Annuler la saisie locale"
                                          className="p-1 rounded-md text-amber-700 hover:bg-amber-100 cursor-pointer"
                                        >
                                          <RotateCcw className="w-3 h-3" />
                                        </button>
                                      )}
                                    </div>
                                  )}
                                </td>
                              </tr>
                            )
                          })}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>

            {/* === DROITE : PANNEAU DE CONTRÔLE DE COHÉRENCE === */}
            <div className="xl:col-span-4 space-y-4">
              <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 shadow-xs space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-sm font-bold flex items-center gap-1.5 text-[#14291a] dark:text-white">
                    <ShieldCheck className="w-4 h-4 text-pistache-600" />
                    Contrôles de cohérence DGFiP
                  </h2>
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                      hasBlockingErrors
                        ? 'bg-red-100 text-red-800 border border-red-300'
                        : 'bg-pistache-100 text-pistache-900 border border-pistache-300'
                    }`}
                  >
                    {hasBlockingErrors
                      ? `${validationState.blockingErrors.length} bloquante(s)`
                      : 'Recevable ✓'}
                  </span>
                </div>

                <p className="text-[11px] text-[#5c7361]">
                  Cliquez sur « Contrôler la liasse » après toute surcharge manuelle pour exécuter les règles bloquantes
                  du millésime {selectedMillesime} et du connecteur EDI.
                </p>

                {/* Erreurs bloquantes (ROUGE) */}
                {validationState.blockingErrors.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-red-700 flex items-center gap-1">
                      <ShieldAlert className="w-3.5 h-3.5" /> Erreurs bloquantes ({validationState.blockingErrors.length})
                    </div>
                    {validationState.blockingErrors.map((err, idx) => (
                      <button
                        key={`${err.code}-${idx}`}
                        onClick={() => handleJumpToValidationItem(err)}
                        className="w-full text-left p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 dark:border-red-800 hover:bg-red-100/80 transition-colors cursor-pointer group"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <span className="num text-[10px] font-bold px-1.5 py-0.5 rounded bg-red-600 text-white">
                            {err.code}
                          </span>
                          <span className="inline-flex items-center gap-0.5 text-[10px] font-semibold text-red-700 group-hover:underline">
                            {err.form || 'Voir la case'} <ArrowUpRight className="w-3 h-3" />
                          </span>
                        </div>
                        <div className="text-xs font-semibold text-red-900 dark:text-red-200 mt-1">
                          {err.label || err.message}
                        </div>
                        {err.detail && (
                          <div className="text-[10px] text-red-700/80 dark:text-red-300/80 mt-0.5 num">
                            {err.detail}
                          </div>
                        )}
                      </button>
                    ))}
                  </div>
                )}

                {/* Avertissements (ORANGE) */}
                {validationState.warnings.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-amber-700 flex items-center gap-1">
                      <AlertTriangle className="w-3.5 h-3.5" /> Avertissements ({validationState.warnings.length})
                    </div>
                    {validationState.warnings.map((warn, idx) => (
                      <button
                        key={`${warn.code}-${idx}`}
                        onClick={() => handleJumpToValidationItem(warn)}
                        className="w-full text-left p-3 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-300 dark:border-amber-800 hover:bg-amber-100/70 transition-colors cursor-pointer group"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <span className="num text-[10px] font-bold px-1.5 py-0.5 rounded bg-amber-500 text-white">
                            {warn.code}
                          </span>
                          <span className="inline-flex items-center gap-0.5 text-[10px] font-semibold text-amber-800 group-hover:underline">
                            {warn.form || 'Inspecter'} <ArrowUpRight className="w-3 h-3" />
                          </span>
                        </div>
                        <div className="text-xs font-semibold text-amber-950 dark:text-amber-200 mt-1">
                          {warn.label || warn.message}
                        </div>
                      </button>
                    ))}
                  </div>
                )}

                {/* Contrôles validés (VERT) */}
                <div className="space-y-1.5 pt-1">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[#5c7361]">
                    Règles vérifiées ({validationState.allChecks.filter((c) => c.ok).length}/{validationState.allChecks.length})
                  </div>
                  <div className="space-y-1.5 max-h-64 overflow-y-auto pr-0.5">
                    {validationState.allChecks
                      .filter((c) => c.ok)
                      .map((ctrl, idx) => (
                        <button
                          key={`${ctrl.code}-${idx}`}
                          onClick={() => handleJumpToValidationItem(ctrl)}
                          className="w-full text-left p-2.5 rounded-xl bg-pistache-50/60 dark:bg-pistache-500/10 border border-pistache-200 dark:border-pistache-500/25 hover:bg-pistache-100/70 transition-colors cursor-pointer flex items-start justify-between gap-2"
                        >
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <CheckCircle2 className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
                              <span className="num text-[10px] font-bold text-[#14291a] dark:text-pistache-300">
                                {ctrl.code}
                              </span>
                            </div>
                            <div className="text-[11px] text-[#445949] dark:text-slate-300 mt-0.5 leading-tight">
                              {ctrl.label}
                            </div>
                          </div>
                          <span className="text-[10px] text-pistache-700 dark:text-pistache-400 font-semibold shrink-0">
                            {ctrl.form?.replace('-SD', '')}
                          </span>
                        </button>
                      ))}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* === SUIVI DES TÉLÉTRANSMISSIONS & STATUTS (ACCÈS DIRECT SOUS LA LIASSE) === */}
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 shadow-xs overflow-hidden">
            <div className="px-5 py-3.5 border-b border-[#eef3e8] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-2">
                  <FileText className="w-4 h-4 text-pistache-600" />
                  Suivi des Télétransmissions EDI-TDFC ({transmissions.length})
                </h2>
                <p className="text-[11px] text-[#5c7361]">
                  Actualisez le statut auprès du partenaire EDI, consultez les motifs de rejet DGFiP et téléchargez l'attestation de dépôt PDF.
                </p>
              </div>
            </div>

            {transmissions.length === 0 ? (
              <div className="p-8 text-center text-xs text-[#5c7361]">
                Aucune télétransmission enregistrée pour ce dossier. Cliquez sur « Télétransmettre (EDI-TDFC) » pour initier un dépôt.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase tracking-wider text-[#5c7361]">
                    <tr>
                      <th className="px-4 py-2.5 text-left">Référence / Tracking</th>
                      <th className="px-4 py-2.5 text-left">Liasse & Millésime</th>
                      <th className="px-4 py-2.5 text-left">Statut</th>
                      <th className="px-4 py-2.5 text-left">Date d'envoi</th>
                      <th className="px-4 py-2.5 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {transmissions.map((tx) => {
                      const reasons = tx.rejection_reasons || []
                      const hasTracking = Boolean(tx.external_tracking_id)
                      return (
                        <React.Fragment key={tx.id}>
                          <tr className="hover:bg-[#fafcf8] dark:hover:bg-forest-800/30">
                            <td className="px-4 py-3">
                              <div className="num font-bold text-[#14291a] dark:text-white">
                                {tx.external_tracking_id || tx.interchange_ref}
                              </div>
                              <div className="text-[10px] text-[#5c7361]">
                                {tx.procedure} • Connecteur : <strong>{tx.provider_name || 'edifact_local'}</strong>
                                {tx.dgfip_ack_ref ? ` • Accusé ${tx.dgfip_ack_ref}` : ''}
                              </div>
                            </td>
                            <td className="px-4 py-3">
                              <div className="font-semibold text-[#14291a] dark:text-white">
                                {tx.form_type ? `Liasse ${tx.form_type}` : tx.form_code} — {tx.millesime}
                              </div>
                              <div className="text-[10px] text-[#5c7361] truncate max-w-xs">{tx.form_code}</div>
                            </td>
                            <td className="px-4 py-3">
                              <span
                                className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-[10px] font-bold border ${statusBadgeClasses(tx)}`}
                              >
                                {tx.status_label || tx.status}
                              </span>
                            </td>
                            <td className="px-4 py-3 num text-[11px] text-[#5c7361]">
                              {(tx.submitted_at || tx.created_at || '').replace('T', ' ').slice(0, 19)}
                            </td>
                            <td className="px-4 py-3 text-right">
                              <div className="inline-flex items-center justify-end gap-1.5 flex-wrap">
                                {hasTracking && (
                                  <button
                                    onClick={() => handleRefreshStatus(tx.id)}
                                    disabled={refreshingTxId === tx.id}
                                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-800 hover:bg-[#f4f7f0] font-semibold cursor-pointer disabled:opacity-50"
                                  >
                                    <RefreshCw className={`w-3 h-3 ${refreshingTxId === tx.id ? 'animate-spin' : ''}`} />
                                    Actualiser le statut
                                  </button>
                                )}
                                {hasTracking && (
                                  <a
                                    href={api.getEdiReceiptUrl(tx.id)}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white font-semibold"
                                  >
                                    <Download className="w-3 h-3" /> {tx.transmission_kind === 'REEL' ? 'Attestation PDF' : 'Simulation PDF'}
                                  </a>
                                )}
                              </div>
                            </td>
                          </tr>
                          {tx.status === 'REJECTED' && reasons.length > 0 && (
                            <tr className="bg-red-50/70 dark:bg-red-950/30">
                              <td colSpan={5} className="px-4 py-2.5">
                                <div className="text-[11px] font-bold text-red-800 dark:text-red-300 flex items-center gap-1.5 mb-1">
                                  <ShieldAlert className="w-3.5 h-3.5" /> Motifs de rejet DGFiP / Partenaire :
                                </div>
                                <ul className="space-y-0.5 text-[11px] text-red-800 dark:text-red-200 list-disc pl-5">
                                  {reasons.map((r, i) => (
                                    <li key={i}>
                                      {r.code && <strong className="num mr-1">[{r.code}]</strong>}
                                      {r.message || JSON.stringify(r)}
                                    </li>
                                  ))}
                                </ul>
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* === TAB 2 : JOURNAL DÉTAILLÉ DES TRANSMISSIONS (PIVOT JSON & EDIFACT) === */}
      {tab === 'JOURNAL' && (
        <div className="space-y-3">
          {transmissions.length === 0 ? (
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-8 text-center text-xs text-[#5c7361]">
              Aucune télétransmission EDI enregistrée sur ce dossier.
            </div>
          ) : (
            transmissions.map((tx) => {
              const open = expandedTxId === tx.id
              return (
                <div
                  key={tx.id}
                  className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs text-xs"
                >
                  <div className="px-4 py-3 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2.5 flex-wrap">
                      <span className="px-2 py-0.5 rounded-lg bg-[#14291a] text-pistache-300 font-bold text-[10px]">
                        {tx.procedure}
                      </span>
                      <span className="num font-bold">{tx.external_tracking_id || tx.interchange_ref}</span>
                      <span className="text-[#5c7361]">{[tx.form_code, tx.period_label].filter(Boolean).join(' • ')}</span>
                      <span className={`px-2 py-0.5 rounded-full border text-[10px] font-bold ${statusBadgeClasses(tx)}`}>
                        {tx.status_label || tx.status}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      {tx.external_tracking_id && (
                        <button
                          onClick={() => handleRefreshStatus(tx.id)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] font-semibold cursor-pointer"
                        >
                          <RefreshCw className="w-3 h-3" /> Actualiser
                        </button>
                      )}
                      {tx.has_file && (
                        <button
                          onClick={() => downloadBlobFromUrl(api.getEdificasDownloadUrl(tx.id), `${tx.procedure}_${tx.id}.edi`).catch((err) => setErrMsg(err.message))}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-pistache-600 text-white font-semibold cursor-pointer"
                        >
                          <Download className="w-3 h-3" /> Télécharger le fichier
                        </button>
                      )}
                      {tx.pivot_json && (
                        <button
                          onClick={() => setExpandedTxId(open ? null : tx.id)}
                          className="px-2.5 py-1 rounded-lg bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] font-semibold cursor-pointer"
                        >
                          {open ? 'Masquer JSON Pivot' : 'Voir Snapshot JSON'}
                        </button>
                      )}
                      {tx.external_tracking_id && (
                        <a
                          href={api.getEdiReceiptUrl(tx.id)}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-pistache-600 text-white font-semibold"
                        >
                          <Download className="w-3 h-3" /> {tx.transmission_kind === 'REEL' ? 'Attestation PDF' : 'Simulation PDF'}
                        </a>
                      )}
                    </div>
                  </div>
                  {open && tx.pivot_json && (
                    <div className="p-4 border-t border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-950/60">
                      <div className="text-[10px] font-bold uppercase text-[#5c7361] mb-1">
                        Snapshot immuable EdiDeclarationPivot (JSON transmis)
                      </div>
                      <pre className="p-3 rounded-xl bg-[#14291a] text-pistache-200 text-[10px] font-mono overflow-x-auto max-h-72">
                        {JSON.stringify(tx.pivot_json, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )
            })
          )}
        </div>
      )}

      {/* === TAB 3 : EDI-TVA (CA3 / CA12) === */}
      {tab === 'TVA' && tva && (
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-bold flex items-center gap-2">
                <FileSpreadsheet className="w-4 h-4 text-pistache-600" />
                Déclaration {tva.form}, {tva.period_label}
              </h2>
              <p className="text-xs text-[#5c7361]">
                TVA collectée : <strong className="num">{fmtEur(tva.tva_collectee)}</strong> • Déductible :{' '}
                <strong className="num">{fmtEur(tva.tva_deductible)}</strong> • Net à payer :{' '}
                <strong className="num text-pistache-700">{fmtEur(tva.tva_a_payer)}</strong>
              </p>
              <p className="text-xs text-[#5c7361]">
                {tva.cerfa}
                {tva.form_edition.status !== 'OFFICIELLE' && ` : ${tva.form_edition.label}`}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={() => downloadBlobFromUrl(tvaPdfUrl, `${tva.form_code}.pdf`).catch((err) => setErrMsg(err.message))}
                disabled={!tvaPdfReady}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                <Download className="w-3.5 h-3.5" /> Télécharger l'imprimé
              </button>
              <button
                onClick={() => handleGenerateLegacy('EDI-TVA')}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer"
              >
                <Send className="w-3.5 h-3.5" /> Générer le fichier EDI-TVA
              </button>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <label className="flex items-center gap-1.5 font-semibold">
              Période
              <select
                value={tvaPeriod || tvaPeriodCode(tva.period_code, fy)}
                onChange={(e) => setTvaPeriod(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              >
                {tvaPeriods(fy).map((p) => (
                  <option key={p.code} value={p.code}>{p.label}</option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-1.5 font-semibold">
              TVA due
              <select
                value={tvaExig}
                onChange={(e) => setTvaExig(e.target.value as 'DEBITS' | 'ENCAISSEMENTS')}
                className="px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              >
                <option value="DEBITS">à la facture (débits)</option>
                <option value="ENCAISSEMENTS">au règlement (encaissements)</option>
              </select>
            </label>
          </div>
          {(tva.warnings || []).map((w: string) => (
            <div key={w} className="p-3 rounded-xl bg-amber-50 dark:bg-amber-500/10 border border-amber-300 text-xs text-amber-900 dark:text-amber-200">
              {w}
            </div>
          ))}
          <PdfPreview
            url={tvaPdfUrl}
            title={`Imprimé ${tva.form_code}`}
            loadingLabel="Remplissage de l'imprimé…"
            errorLabel="L'imprimé n'a pas pu être rempli."
            onReady={setTvaPdfReady}
          />
          <table className="w-full text-xs">
            <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
              <tr>
                <th className="px-3 py-2 text-left w-20">Ligne</th>
                <th className="px-3 py-2 text-left">Libellé officiel DGFiP</th>
                <th className="px-3 py-2 text-right">Base HT</th>
                <th className="px-3 py-2 text-right">Montant</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {tva.lines.map((l: any) => (
                <tr key={l.code}>
                  <td className="px-3 py-2 num font-bold text-pistache-800 dark:text-pistache-300">{l.code}</td>
                  <td className="px-3 py-2">{l.label}</td>
                  <td className="px-3 py-2 num text-right">{l.base === undefined ? '' : fmtEur(l.base)}</td>
                  <td className="px-3 py-2 num text-right font-semibold">{fmtEur(l.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* === TAB 4 : EDI-PAIEMENT === */}
      {tab === 'PAIEMENT' && (
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 shadow-xs text-xs">
          <h2 className="text-sm font-bold flex items-center gap-2">
            <CreditCard className="w-4 h-4 text-pistache-600" />
            Télérèglement SEPA B2B — EDI-PAIEMENT (DGFiP)
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
            <div>
              <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Impôt / Formulaire</label>
              <select
                value={payTaxType}
                onChange={(e) => setPayTaxType(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              >
                <option value="IS">IS — Solde / Acompte (2572-SD / 2571-SD)</option>
                <option value="TVA">TVA — CA3 / CA12 (3310-CA3)</option>
                <option value="CVAE">CVAE — 1329-AC / 1329-DEF</option>
                <option value="TS">Taxe sur les Salaires — 2501 / 2502-SD</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">IBAN Débiteur (Mandat SEPA B2B)</label>
              <input readOnly value={company.iban} className="w-full num px-3 py-2 rounded-xl border border-[#e6ece0] bg-[#f5f8f1] dark:bg-forest-800" />
            </div>
            <div>
              <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Montant (€ — vide = auto)</label>
              <input
                type="number"
                step="0.01"
                value={payAmount}
                onChange={(e) => setPayAmount(e.target.value)}
                placeholder="Auto depuis liquidation"
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
            </div>
            <button
              onClick={() => handleGenerateLegacy('EDI-PAIEMENT')}
              className="py-2 px-4 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer"
            >
              Générer le fichier EDI-PAIEMENT
            </button>
          </div>
        </div>
      )}

      {/* === TAB 5 : GESTIONNAIRE DE MILLÉSIMES ÉVOLUTIFS === */}
      {tab === 'MILLESIMES' && (
        <div className="space-y-4">
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-3 text-xs shadow-xs">
            <div>
              <div className="font-bold text-sm flex items-center gap-1.5">
                <Calendar className="w-4 h-4 text-pistache-600" />
                Mise à jour annuelle des Millésimes & Schémas JSON (Sans redéveloppement)
              </div>
              <p className="text-[11px] text-[#5c7361] mt-0.5">
                Dupliquez le millésime précédent (taux, dates et numéros CERFA repris tels quels) ou importez un pack JSON. Les imprimés officiels de la liasse sont fournis avec ZLCompta.
              </p>
            </div>
            {canAdminister ? <div className="flex flex-wrap items-center gap-2">
              <input
                type="number"
                value={cloneToYear}
                onChange={(e) => setCloneToYear(e.target.value)}
                className="w-20 num px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-bold"
              />
              <button
                onClick={() => handleCloneMillesime(Math.max(...millesimes.map((m) => m.millesime), 2026))}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer"
              >
                <CopyPlus className="w-3.5 h-3.5" /> Préparer Millésime {cloneToYear}
              </button>
              <label className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer">
                <Upload className="w-3.5 h-3.5" /> Importer Pack JSON
                <input type="file" accept=".json,application/json" onChange={handleImportMillesime} className="hidden" />
              </label>
            </div> : <p className="text-[11px] text-[#5c7361]">Ces réglages valent pour tous les dossiers : seul l'expert-comptable les modifie.</p>}
          </div>

          {editingYear && editDraft && (
            <form
              onSubmit={handleSaveMillesime}
              className="bg-pistache-50/70 dark:bg-forest-900 rounded-2xl border-2 border-pistache-500 p-5 space-y-4 text-xs"
            >
              <div className="flex items-center justify-between">
                <h3 className="font-bold text-sm">Modifier les barèmes, dates DGFiP & révisions CERFA — Millésime {editingYear}</h3>
                <button type="button" onClick={() => setEditingYear(null)} className="text-[#5c7361] cursor-pointer">
                  <X className="w-4 h-4" />
                </button>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <div>
                  <label className="block text-[10px] font-semibold mb-1">Ouverture EDI-TVA</label>
                  <input value={editDraft.campaign_open_tva} onChange={(e) => setEditDraft({ ...editDraft, campaign_open_tva: e.target.value })} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold mb-1">Ouverture EDI-PAIEMENT</label>
                  <input value={editDraft.campaign_open_paiement} onChange={(e) => setEditDraft({ ...editDraft, campaign_open_paiement: e.target.value })} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold mb-1">Ouverture EDI-TDFC</label>
                  <input value={editDraft.campaign_open_tdfc} onChange={(e) => setEditDraft({ ...editDraft, campaign_open_tdfc: e.target.value })} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold mb-1">Date limite acceptation</label>
                  <input value={editDraft.dgfip_acceptance_deadline} onChange={(e) => setEditDraft({ ...editDraft, dgfip_acceptance_deadline: e.target.value })} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold mb-1">Cerfa 15949 (RN)</label>
                  <input value={editDraft.cerfa_revisions['15949'] || ''} onChange={(e) => setEditDraft({ ...editDraft, cerfa_revisions: { ...editDraft.cerfa_revisions, '15949': e.target.value } })} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold mb-1">Cerfa 15948 (RS)</label>
                  <input value={editDraft.cerfa_revisions['15948'] || ''} onChange={(e) => setEditDraft({ ...editDraft, cerfa_revisions: { ...editDraft.cerfa_revisions, '15948': e.target.value } })} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold mb-1">Cerfa 11176 (BNC 2035)</label>
                  <input value={editDraft.cerfa_revisions['11176'] || ''} onChange={(e) => setEditDraft({ ...editDraft, cerfa_revisions: { ...editDraft.cerfa_revisions, '11176': e.target.value } })} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold mb-1">Cerfa 14349 (SCI 2072-C)</label>
                  <input value={editDraft.cerfa_revisions['14349'] || ''} onChange={(e) => setEditDraft({ ...editDraft, cerfa_revisions: { ...editDraft.cerfa_revisions, '14349': e.target.value } })} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-950" />
                </div>
              </div>
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setEditingYear(null)} className="px-3 py-1.5 rounded-xl text-[#5c7361] cursor-pointer">
                  Annuler
                </button>
                <button type="submit" className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">
                  <Save className="w-3.5 h-3.5" /> Enregistrer Millésime {editingYear}
                </button>
              </div>
            </form>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            {millesimes.map((m) => (
              <div key={m.millesime} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3 text-xs shadow-xs">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="num text-base font-extrabold text-[#14291a] dark:text-white">
                      Millésime {m.millesime}
                    </div>
                    <div className="text-[11px] text-[#5c7361]">{m.pcg_version} • EDIFACT {m.edifact_version}</div>
                  </div>
                  <div className="flex items-center gap-1">
                    {canAdminister && <button
                      onClick={() => startEditMillesime(m)}
                      className="px-2 py-1 rounded-lg bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] text-[10px] font-semibold cursor-pointer"
                    >
                      Éditer
                    </button>}
                    <a
                      href={api.getMillesimeExportUrl(m.millesime)}
                      download
                      title="Exporter pack JSON"
                      className="p-1.5 rounded-lg bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300"
                    >
                      <Download className="w-3 h-3" />
                    </a>
                  </div>
                </div>

                <div className="p-2.5 rounded-xl bg-[#fafcf8] dark:bg-forest-800/60 border border-[#eef3e8] dark:border-forest-700 space-y-1 text-[11px] num">
                  <div>Ouverture EDI-TVA : <strong>{m.campaign_open_tva}</strong></div>
                  <div>Ouverture EDI-PAIEMENT : <strong>{m.campaign_open_paiement}</strong></div>
                  <div>Ouverture EDI-TDFC : <strong>{m.campaign_open_tdfc}</strong></div>
                  <div>Acceptation DGFiP jusqu'au : <strong>{m.dgfip_acceptance_deadline}</strong></div>
                </div>

                <div className="text-[11px] space-y-1">
                  <div className="font-bold text-[#14291a] dark:text-pistache-300">Révisions CERFA actives :</div>
                  <div className="flex flex-wrap gap-1 num text-[10px]">
                    <span className="px-1.5 py-0.5 rounded bg-[#f5f8f1] dark:bg-forest-800">RN: {m.cerfa_revisions?.['15949']}</span>
                    <span className="px-1.5 py-0.5 rounded bg-[#f5f8f1] dark:bg-forest-800">RS: {m.cerfa_revisions?.['15948']}</span>
                    <span className="px-1.5 py-0.5 rounded bg-[#f5f8f1] dark:bg-forest-800">2065: {m.cerfa_revisions?.['11084']}</span>
                    <span className="px-1.5 py-0.5 rounded bg-[#f5f8f1] dark:bg-forest-800">2035: {m.cerfa_revisions?.['11176']}</span>
                    <span className="px-1.5 py-0.5 rounded bg-[#f5f8f1] dark:bg-forest-800">2072-C: {m.cerfa_revisions?.['14349']}</span>
                  </div>
                </div>

                <div className="flex items-center justify-between pt-2 border-t border-[#eef3e8] dark:border-forest-800 text-[10px]">
                  <a href={m.official_source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-pistache-700 font-semibold hover:underline">
                    impots.gouv.fr <ExternalLink className="w-3 h-3" />
                  </a>
                  <a href={m.edificas_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-pistache-700 font-semibold hover:underline">
                    edificas.org <ExternalLink className="w-3 h-3" />
                  </a>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
      <LiasseZoneDrawer
        open={Boolean(drawerTarget)}
        companyId={company.id}
        fiscalYearId={fy.id}
        millesime={selectedMillesime}
        formCode={drawerTarget?.formCode || ''}
        zoneCode={drawerTarget?.zoneCode || ''}
        regime={activeRegimeCfg.regime}
        taxSystem={activeRegimeCfg.taxSystem}
        sciComplete={Boolean(activeRegimeCfg.sciComplete)}
        onClose={() => setDrawerTarget(null)}
        onNavigateZone={(fc, zc) => {
          setActiveFormCode(fc)
          setDrawerTarget({ formCode: fc, zoneCode: zc })
        }}
        onOverrideChanged={handleDrawerOverrideChanged}
      />
    </div>
  )
}
