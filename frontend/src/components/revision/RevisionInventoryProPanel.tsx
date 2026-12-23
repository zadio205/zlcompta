import React, { useEffect, useMemo, useState } from 'react'
import {
  SlidersHorizontal,
  CalendarClock,
  ShieldAlert,
  CheckCircle2,
  Sparkles,
  FileDown,
  Package,
} from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, FiscalYear } from '../../types'
import { ignoreSecondClick } from '../../utils/doubleClick'
import { FRENCH_TVA_RATES, parseTvaRate } from '../../utils/tvaRates'

interface Props {
  company: Company
  fy: FiscalYear
  materialityAmount: number
  materialityPctCa: number
  onSettingsSaved: (amount: number, pctCa: number) => void
  onOdGenerated: (message: string) => void
}

export const RevisionInventoryProPanel: React.FC<Props> = ({
  company,
  fy,
  materialityAmount,
  materialityPctCa,
  onSettingsSaved,
  onOdGenerated,
}) => {
  // 1. Seuil de signification
  const [matAmount, setMatAmount] = useState(String(materialityAmount))
  const [matPct, setMatPct] = useState(String(materialityPctCa))
  const [savingSettings, setSavingSettings] = useState(false)

  // 2. Cut-Off Prorata Temporis + Auto Extourne N+1
  const [cutoffType, setCutoffType] = useState<'CCA' | 'PCA' | 'FNP' | 'FAE'>('CCA')
  const [baseAccount, setBaseAccount] = useState('616000')
  const [cutoffLabel, setCutoffLabel] = useState('Assurance multirisque annuelle')
  const [totalAmountHt, setTotalAmountHt] = useState('3600')
  const [periodStart, setPeriodStart] = useState(`${fy.millesime}-07-01`)
  const [periodEnd, setPeriodEnd] = useState(`${fy.millesime + 1}-06-30`)
  const [cutoffTvaRate, setCutoffTvaRate] = useState('20')
  const [autoExtourne, setAutoExtourne] = useState(true)
  const [cutoffBusy, setCutoffBusy] = useState(false)
  const [cutoffProposalsData, setCutoffProposalsData] = useState<any>(null)
  const [cutoffProposalsBusy, setCutoffProposalsBusy] = useState(false)
  const [cutoffFilter, setCutoffFilter] = useState<'ALL' | 'CCA' | 'PCA' | 'FNP' | 'FAE'>('ALL')
  const [bookingCutoffId, setBookingCutoffId] = useState<string | null>(null)

  // 3. Créances douteuses (416 / 491 / 68174 / 78174 / 654)
  const [doubtfulAction, setDoubtfulAction] = useState<'RECLASS_AND_PROVISION' | 'PROVISION_ONLY' | 'REPRISE' | 'IRRECOUVRABLE'>('RECLASS_AND_PROVISION')
  const [clientAccount, setClientAccount] = useState('411000')
  const [clientName, setClientName] = useState('')
  const [compAuxNum, setCompAuxNum] = useState('')
  const [amountTtc, setAmountTtc] = useState('6000')
  const [doubtfulTvaRate, setDoubtfulTvaRate] = useState('20')
  const [provisionPct, setProvisionPct] = useState('50')
  const [doubtfulBusy, setDoubtfulBusy] = useState(false)
  const [proposalMinDays, setProposalMinDays] = useState<number>(365)
  const [proposalsData, setProposalsData] = useState<any>(null)
  const [proposalsBusy, setProposalsBusy] = useState(false)
  const [bookingProposalKey, setBookingProposalKey] = useState<string | null>(null)

  // 4. Variation de stocks & dépréciations (31..37 / 39x / 603 / 713) & Historique OD d'inventaire
  const [stockAccount, setStockAccount] = useState('370000')
  const [initialStock, setInitialStock] = useState('0')
  const [finalStock, setFinalStock] = useState('0')
  const [initialDepreciation, setInitialDepreciation] = useState('0')
  const [finalDepreciation, setFinalDepreciation] = useState('0')
  const [stockLabel, setStockLabel] = useState('Inventaire physique de clôture')
  const [stockBusy, setStockBusy] = useState(false)
  const [inventoryEntries, setInventoryEntries] = useState<any[]>([])
  const [downloadingPdf, setDownloadingPdf] = useState(false)

  const [err, setErr] = useState('')

  const nextFyDates = useMemo(() => {
    const end = new Date(`${fy.end_date}T00:00:00`)
    if (isNaN(end.getTime())) {
      return { iso: `${fy.millesime + 1}-01-01`, fr: `01/01/${fy.millesime + 1}` }
    }
    const nextStart = new Date(end.getTime() + 86400000)
    const dd = String(nextStart.getDate()).padStart(2, '0')
    const mm = String(nextStart.getMonth() + 1).padStart(2, '0')
    const yyyy = nextStart.getFullYear()
    return { iso: `${yyyy}-${mm}-${dd}`, fr: `${dd}/${mm}/${yyyy}` }
  }, [fy.end_date, fy.millesime])

  const loadInventoryEntries = async () => {
    try {
      const res = await api.getInventoryEntries(company.id, fy.id)
      setInventoryEntries(res.items || [])
    } catch {
      // Ignore if endpoint is not yet hydrated
    }
  }

  const loadCutoffProposals = async () => {
    setCutoffProposalsBusy(true)
    try {
      const res = await api.getCutoffProposals(company.id, fy.id)
      setCutoffProposalsData(res)
    } catch {
      setCutoffProposalsData(null)
    } finally {
      setCutoffProposalsBusy(false)
    }
  }

  const loadDoubtfulProposals = async (days: number = proposalMinDays) => {
    setProposalsBusy(true)
    try {
      const res = await api.getDoubtfulProposals(company.id, fy.id, days)
      setProposalsData(res)
    } catch {
      setProposalsData(null)
    } finally {
      setProposalsBusy(false)
    }
  }

  useEffect(() => {
    setMatAmount(String(materialityAmount))
    setMatPct(String(materialityPctCa))
  }, [materialityAmount, materialityPctCa])

  useEffect(() => {
    setPeriodStart(`${fy.millesime}-07-01`)
    setPeriodEnd(`${fy.millesime + 1}-06-30`)
    loadInventoryEntries()
    loadCutoffProposals()
  }, [company.id, fy.id, fy.millesime])

  useEffect(() => {
    loadDoubtfulProposals(proposalMinDays)
  }, [company.id, fy.id, proposalMinDays])

  const handleCutoffTypeChange = (next: 'CCA' | 'PCA' | 'FNP' | 'FAE') => {
    setCutoffType(next)
    if (next === 'CCA') {
      setBaseAccount('616000')
      setCutoffLabel('Assurance / Abonnement annuel')
    } else if (next === 'PCA') {
      setBaseAccount('706000')
      setCutoffLabel('Contrat de maintenance facturé d’avance')
    } else if (next === 'FNP') {
      setBaseAccount('622600')
      setCutoffLabel('Honoraires ou prestation non encore facturée')
    } else {
      setBaseAccount('706000')
      setCutoffLabel('Prestation réalisée en fin d’exercice à facturer')
    }
  }

  // Live prorata calculation preview for CCA / PCA
  const prorataPreview = useMemo(() => {
    const ht = parseFloat(totalAmountHt) || 0
    if (cutoffType === 'FNP' || cutoffType === 'FAE') {
      const rate = parseFloat(cutoffTvaRate) || 0
      const tva = Math.round(ht * (rate / 100) * 100) / 100
      return { isProrata: false, cutoffHt: ht, tva, ttc: ht + tva, daysTotal: 0, daysN1: 0, valid: ht > 0 }
    }
    if (!periodStart || !periodEnd) {
      return { isProrata: true, cutoffHt: ht, tva: 0, ttc: ht, daysTotal: 0, daysN1: 0, valid: ht > 0 }
    }
    const start = new Date(`${periodStart}T00:00:00`)
    const end = new Date(`${periodEnd}T00:00:00`)
    const fyEnd = new Date(`${fy.end_date}T00:00:00`)
    if (isNaN(start.getTime()) || isNaN(end.getTime()) || end <= start || end <= fyEnd) {
      return { isProrata: true, cutoffHt: 0, tva: 0, ttc: 0, daysTotal: 0, daysN1: 0, valid: false }
    }
    const dayMs = 86400000
    const daysTotal = Math.round((end.getTime() - start.getTime()) / dayMs) + 1
    const nextDayAfterFy = new Date(fyEnd.getTime() + dayMs)
    const startN1 = start > nextDayAfterFy ? start : nextDayAfterFy
    const daysN1 = Math.max(0, Math.round((end.getTime() - startN1.getTime()) / dayMs) + 1)
    const cutoffHt = Math.round(ht * (daysN1 / daysTotal) * 100) / 100
    return { isProrata: true, cutoffHt, tva: 0, ttc: cutoffHt, daysTotal, daysN1, valid: cutoffHt > 0 }
  }, [cutoffType, totalAmountHt, periodStart, periodEnd, cutoffTvaRate, fy.end_date])

  const doubtfulPreview = useMemo(() => {
    const ttc = parseFloat(amountTtc) || 0
    const rate = parseFloat(doubtfulTvaRate) || 0
    const pct = parseFloat(provisionPct) || 0
    const ht = Math.round((ttc / (1 + rate / 100)) * 100) / 100
    const depr = Math.round(ht * (pct / 100) * 100) / 100
    return { ttc, ht, depr }
  }, [amountTtc, doubtfulTvaRate, provisionPct])

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault()
    setSavingSettings(true)
    setErr('')
    try {
      const amount = Math.max(0, parseFloat(matAmount) || 0)
      const pct = Math.max(0, parseFloat(matPct) || 0)
      await api.saveRevisionSettings(company.id, {
        materiality_amount: amount,
        materiality_pct_ca: pct,
      })
      onSettingsSaved(amount, pct)
      onOdGenerated(`Seuil de signification enregistré : ${fmtEur(amount)} (${pct} % du CA) ✓`)
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la sauvegarde des paramètres.')
    } finally {
      setSavingSettings(false)
    }
  }

  const handleSubmitCutoff = async (e: React.FormEvent) => {
    e.preventDefault()
    setCutoffBusy(true)
    setErr('')
    try {
      const res = await api.postCutoffProrata(company.id, {
        fiscal_year_id: fy.id,
        cutoff_type: cutoffType,
        base_account: baseAccount.trim(),
        label: cutoffLabel.trim() || `Régularisation ${cutoffType}`,
        total_amount_ht: parseFloat(totalAmountHt) || 0,
        period_start: cutoffType === 'CCA' || cutoffType === 'PCA' ? periodStart : null,
        period_end: cutoffType === 'CCA' || cutoffType === 'PCA' ? periodEnd : null,
        tva_rate: cutoffType === 'FNP' || cutoffType === 'FAE' ? parseTvaRate(cutoffTvaRate, 0) : 0,
        auto_extourne_n1: autoExtourne,
      })
      const extInfo = res.extourne_ecriture_num
        ? ` + Extourne auto ${res.extourne_ecriture_num} au ${nextFyDates.fr}`
        : ''
      await Promise.all([loadInventoryEntries(), loadCutoffProposals()])
      onOdGenerated(
        `OD ${res.cutoff_type} (${res.ecriture_num}) comptabilisée pour ${fmtEur(res.cutoff_ht)} HT${extInfo} ✓`
      )
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la génération de l’OD Cut-Off.')
    } finally {
      setCutoffBusy(false)
    }
  }

  const filteredCutoffProposals = useMemo(() => {
    const list: any[] = cutoffProposalsData?.proposals || []
    if (cutoffFilter === 'ALL') return list
    return list.filter((p) => p.cutoff_type === cutoffFilter)
  }, [cutoffProposalsData, cutoffFilter])

  const applyCutoffProposalToForm = (p: any) => {
    const ct = (p.cutoff_type || 'CCA') as 'CCA' | 'PCA' | 'FNP' | 'FAE'
    setCutoffType(ct)
    setBaseAccount(String(p.base_account || '616000'))
    setCutoffLabel(String(p.label || `Régularisation ${ct}`))
    setTotalAmountHt(String(p.total_amount_ht || p.cutoff_ht || 0))
    if (ct === 'CCA' || ct === 'PCA') {
      if (p.period_start) setPeriodStart(String(p.period_start))
      if (p.period_end) setPeriodEnd(String(p.period_end))
    } else {
      setCutoffTvaRate(String(p.tva_rate ?? 20))
    }
  }

  const handleBookCutoffProposal = async (p: any) => {
    if (!p.actionable) return
    setBookingCutoffId(String(p.id))
    setErr('')
    try {
      const res = await api.postCutoffProrata(company.id, {
        fiscal_year_id: fy.id,
        cutoff_type: p.cutoff_type,
        base_account: p.base_account,
        label: p.label || `Régularisation ${p.cutoff_type}`,
        total_amount_ht: Number(p.total_amount_ht || p.cutoff_ht || 0),
        period_start: p.period_start || null,
        period_end: p.period_end || null,
        tva_rate: Number(p.tva_rate ?? 0),
        auto_extourne_n1: autoExtourne,
      })
      const extInfo = res.extourne_ecriture_num
        ? ` + Extourne auto ${res.extourne_ecriture_num} au ${nextFyDates.fr}`
        : ''
      await Promise.all([loadInventoryEntries(), loadCutoffProposals()])
      onOdGenerated(`OD ${res.cutoff_type} (${res.ecriture_num}) comptabilisée pour ${fmtEur(res.cutoff_ht)} HT${extInfo} ✓`)
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la comptabilisation de la proposition Cut-Off.')
    } finally {
      setBookingCutoffId(null)
    }
  }

  const handleSubmitDoubtful = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!clientName.trim()) {
      setErr('Veuillez renseigner le nom du client douteux.')
      return
    }
    setDoubtfulBusy(true)
    setErr('')
    try {
      const res = await api.postDoubtfulReceivable(company.id, {
        fiscal_year_id: fy.id,
        client_name: clientName.trim(),
        comp_aux_num: compAuxNum.trim() || null,
        amount_ttc: parseFloat(amountTtc) || 0,
        tva_rate: parseTvaRate(doubtfulTvaRate, 20),
        provision_pct: parseFloat(provisionPct) || 50,
        action: doubtfulAction,
        client_account: clientAccount.trim() || '411000',
      })
      await loadInventoryEntries()
      await loadDoubtfulProposals(proposalMinDays)
      const msgParts = []
      if (res.reclass_ecriture_num) msgParts.push(`reclassement 416 (${res.reclass_ecriture_num})`)
      if (res.depreciation_ecriture_num) {
        msgParts.push(
          doubtfulAction === 'REPRISE'
            ? `reprise 491/78174 (${res.depreciation_ecriture_num}, ${fmtEur(res.depreciation_ht)})`
            : doubtfulAction === 'IRRECOUVRABLE'
              ? `perte irrécouvrable 654 (${res.depreciation_ecriture_num}, ${fmtEur(res.amount_ht)} HT)`
              : `dotation 68174/491 (${res.depreciation_ecriture_num}, ${fmtEur(res.depreciation_ht)})`
        )
      }
      onOdGenerated(`Créance douteuse ${clientName.trim()} : ${msgParts.join(' + ')} ✓`)
      setClientName('')
      setCompAuxNum('')
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la comptabilisation de la créance douteuse.')
    } finally {
      setDoubtfulBusy(false)
    }
  }

  const getEffectiveProvisionPct = (p: any): number => {
    if (p.already_provisioned_ht > 0.05 && p.remaining_ht > 0) {
      return Math.max(1, Math.min(100, Math.round((p.additional_provision_ht / p.remaining_ht) * 10000) / 100))
    }
    return Number(p.recommended_pct || 50)
  }

  const applyProposalToForm = (p: any) => {
    setDoubtfulAction(p.recommended_action === 'PROVISION_ONLY' ? 'PROVISION_ONLY' : 'RECLASS_AND_PROVISION')
    setClientName(String(p.client_name || ''))
    setClientAccount(String(p.account_num || '411000'))
    setCompAuxNum(String(p.comp_aux_num || ''))
    setAmountTtc(String(p.remaining_ttc || 0))
    setDoubtfulTvaRate(String(p.tva_rate ?? 20))
    setProvisionPct(String(getEffectiveProvisionPct(p)))
  }

  const handleBookProposal = async (p: any) => {
    if (p.recommended_action === 'NONE') return
    const pKey = `${p.entry_id}-${p.account_num}-${p.comp_aux_num || ''}`
    setBookingProposalKey(pKey)
    setErr('')
    try {
      const actionToRun = p.recommended_action === 'PROVISION_ONLY' ? 'PROVISION_ONLY' : 'RECLASS_AND_PROVISION'
      const effPct = getEffectiveProvisionPct(p)
      const res = await api.postDoubtfulReceivable(company.id, {
        fiscal_year_id: fy.id,
        client_name: p.client_name,
        comp_aux_num: p.comp_aux_num || null,
        amount_ttc: Number(p.remaining_ttc),
        tva_rate: Number(p.tva_rate ?? 20),
        provision_pct: effPct,
        action: actionToRun,
        client_account: p.account_num || '411000',
      })
      await Promise.all([loadInventoryEntries(), loadDoubtfulProposals(proposalMinDays)])
      const msgParts = []
      if (res.reclass_ecriture_num) msgParts.push(`reclassement 416 (${res.reclass_ecriture_num})`)
      if (res.depreciation_ecriture_num) msgParts.push(`dotation 68174/491 (${res.depreciation_ecriture_num}, ${fmtEur(res.depreciation_ht)})`)
      onOdGenerated(`Créance ${p.client_name} (${p.piece_ref}) : ${msgParts.join(' + ')} ✓`)
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la comptabilisation de la proposition.')
    } finally {
      setBookingProposalKey(null)
    }
  }

  const stockPreview = useMemo(() => {
    const acc = stockAccount.trim()
    const prefixMap: Record<string, { varAcc: string; deprAcc: string }> = {
      '31': { varAcc: '603100', deprAcc: '391000' },
      '32': { varAcc: '603200', deprAcc: '392000' },
      '33': { varAcc: '713300', deprAcc: '393000' },
      '34': { varAcc: '713400', deprAcc: '394000' },
      '35': { varAcc: '713500', deprAcc: '395000' },
      '37': { varAcc: '603700', deprAcc: '397000' },
    }
    const resolved = prefixMap[acc.slice(0, 2)] || null
    const si = parseFloat(initialStock) || 0
    const sf = parseFloat(finalStock) || 0
    const depI = parseFloat(initialDepreciation) || 0
    const depF = parseFloat(finalDepreciation) || 0
    const hasNeg = si < 0 || sf < 0 || depI < 0 || depF < 0
    const hasAny = si > 0 || sf > 0 || depI > 0 || depF > 0
    const exceedsFinal = (si > 0 || sf > 0) && depF > sf + 0.005
    const netFinal = sf > 0 ? Math.max(0, Math.round((sf - depF) * 100) / 100) : null
    return {
      validAccount: Boolean(resolved),
      varAcc: resolved?.varAcc || '—',
      deprAcc: resolved?.deprAcc || '—',
      si,
      sf,
      depI,
      depF,
      netVar: Math.round((sf - si) * 100) / 100,
      netFinal,
      exceedsFinal,
      valid: Boolean(resolved) && !hasNeg && hasAny && !exceedsFinal,
    }
  }, [stockAccount, initialStock, finalStock, initialDepreciation, finalDepreciation])

  const handleSubmitStock = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!stockPreview.valid) return
    setStockBusy(true)
    setErr('')
    try {
      const res = await api.postStockVariation(company.id, {
        fiscal_year_id: fy.id,
        stock_account: stockAccount.trim(),
        initial_stock: parseFloat(initialStock) || 0,
        final_stock: parseFloat(finalStock) || 0,
        initial_depreciation: parseFloat(initialDepreciation) || 0,
        final_depreciation: parseFloat(finalDepreciation) || 0,
        label: stockLabel.trim() || 'Inventaire physique des stocks',
      })
      await loadInventoryEntries()
      const msgs: string[] = []
      if (res.variation_ecriture_num) {
        msgs.push(
          `Variation ${res.variation_ecriture_num} (${res.stock_account} / ${res.variation_account} : ${res.net_variation >= 0 ? '+' : ''}${fmtEur(res.net_variation)})`
        )
      }
      if (res.depreciation_ecriture_num) {
        msgs.push(
          `Dépréciation ${res.depreciation_ecriture_num} (${res.depreciation_account} : reprise ${fmtEur(res.initial_depreciation)} / dotation ${fmtEur(res.final_depreciation)})`
        )
      }
      onOdGenerated(`Inventaire stocks comptabilisé — ${msgs.join(' + ')} ✓`)
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la comptabilisation de la variation de stock.')
    } finally {
      setStockBusy(false)
    }
  }

  return (
    <div className="space-y-5">
      {err && (
        <div className="p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-xs text-red-800 dark:text-red-200">
          {err}
        </div>
      )}

      {/* Row 1 : Seuil de signification & Export Dossier de Révision Complet PDF */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <form
          onSubmit={handleSaveSettings}
          className="lg:col-span-2 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3 shadow-xs"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-2">
              <SlidersHorizontal className="w-4 h-4 text-pistache-600" />
              Seuil de Signification du Dossier
            </h2>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs items-end">
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                Seuil fixe (€)
              </label>
              <input
                type="number"
                step="50"
                min="0"
                value={matAmount}
                onChange={(e) => setMatAmount(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
              />
            </div>
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                % du Chiffre d’affaires
              </label>
              <input
                type="number"
                step="0.1"
                min="0"
                max="100"
                value={matPct}
                onChange={(e) => setMatPct(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
              />
            </div>
            <button
              type="submit"
              disabled={savingSettings}
              className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-bold cursor-pointer disabled:opacity-50"
            >
              <CheckCircle2 className="w-3.5 h-3.5" />
              {savingSettings ? 'Enregistrement...' : 'Enregistrer le seuil'}
            </button>
          </div>
        </form>

        <div className="bg-gradient-to-br from-[#14291a] to-[#1e3d26] text-white rounded-2xl p-5 flex flex-col justify-between gap-3 shadow-xs">
          <div>
            <div className="text-[11px] font-bold uppercase tracking-wider text-pistache-300">
              Dossier de Travail Consolidé
            </div>
            <h3 className="text-sm font-bold mt-1">Export PDF Dossier de Révision Complet</h3>
            <p className="text-xs text-white/75 mt-1">
              Page de garde, Bilan & SIG, feuilles maîtresses N/N-1 et programmes NEP (A → H), cadrage TVA, cut-off & inventaire, contrôles annexes, anomalies et visa EC.
            </p>
          </div>
          <button
            type="button"
            disabled={downloadingPdf}
            onClick={async () => {
              setDownloadingPdf(true)
              setErr('')
              try {
                const slug = (company.name || 'dossier').replace(/[^a-z0-9]+/gi, '-').toLowerCase()
                await api.downloadFullRevisionDossierPdf(company.id, fy.id, `dossier-revision-${slug}-${fy.millesime}.pdf`)
                onOdGenerated(`Dossier de révision PDF (${fy.millesime}) téléchargé ✓`)
              } catch (e: any) {
                setErr(e.message || 'Erreur lors du téléchargement du dossier PDF.')
              } finally {
                setDownloadingPdf(false)
              }
            }}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-xl bg-pistache-500 hover:bg-pistache-400 text-[#14291a] text-xs font-extrabold transition cursor-pointer disabled:opacity-50"
          >
            <FileDown className="w-4 h-4" />
            {downloadingPdf ? 'Génération PDF...' : `Télécharger le Dossier PDF (${fy.millesime})`}
          </button>
        </div>
      </div>

      {/* Row 2 : Cut-Off Prorata Temporis + Créances Douteuses */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        {/* Cut-Off Prorata Temporis */}
        <form
          onSubmit={handleSubmitCutoff}
          className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 shadow-xs"
        >
          <div>
            <h2 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-2">
              <CalendarClock className="w-4 h-4 text-pistache-600" />
              Cut-Off Prorata Temporis & Extourne Auto N+1
            </h2>
          </div>

          {/* Propositions automatiques : Cut-Off détectés */}
          <div className="rounded-xl border border-pistache-300/80 dark:border-forest-700 bg-pistache-50/40 dark:bg-forest-950/40 p-3 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="text-xs font-bold text-[#14291a] dark:text-white">
                  Propositions — Cut-Off détectés
                </span>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-pistache-100 text-pistache-900 dark:bg-pistache-900/40 dark:text-pistache-200 num">
                  {cutoffProposalsData?.actionable_count ?? 0} à traiter
                </span>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-medium text-[#5c7361] dark:text-slate-400">
                  PCG art. 512-4
                </span>
                <select
                  aria-label="Filtre des propositions cut-off"
                  value={cutoffFilter}
                  onChange={(e) => setCutoffFilter(e.target.value as 'ALL' | 'CCA' | 'PCA' | 'FNP' | 'FAE')}
                  className="text-[11px] font-semibold px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-[#14291a] dark:text-slate-200 cursor-pointer"
                >
                  <option value="ALL">Tous</option>
                  <option value="CCA">CCA (486)</option>
                  <option value="PCA">PCA (487)</option>
                  <option value="FNP">FNP (4081)</option>
                  <option value="FAE">FAE (4181)</option>
                </select>
              </div>
            </div>

            {cutoffProposalsBusy ? (
              <div className="text-[11px] text-[#5c7361] py-1">Analyse des écritures et périodes à cheval...</div>
            ) : !filteredCutoffProposals.length ? (
              <div className="text-[11px] text-[#5c7361] dark:text-slate-400 py-1">
                Aucune écriture Cut-Off à régulariser détectée automatiquement sur cet exercice.
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] bg-white/75 dark:bg-forest-950/60 px-2.5 py-1.5 rounded-lg border border-[#e6ece0] dark:border-forest-800">
                  <span className="text-[#445949] dark:text-slate-300">
                    Détections : <strong className="num text-[#14291a] dark:text-white">{filteredCutoffProposals.length}</strong>
                  </span>
                  <span className="text-pistache-800 dark:text-pistache-300 font-semibold">
                    Total à régulariser : <strong className="num">{fmtEur(cutoffProposalsData?.total_actionable_ht || 0)} HT</strong>
                  </span>
                </div>
                <div className="max-h-52 overflow-y-auto space-y-1.5 pr-0.5">
                  {filteredCutoffProposals.map((p: any) => {
                    const isBooking = bookingCutoffId === String(p.id)
                    return (
                      <div
                        key={p.id}
                        className="flex flex-wrap items-center justify-between gap-2 p-2 rounded-lg bg-white dark:bg-forest-950 border border-[#e6ece0] dark:border-forest-800 text-[11px]"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="num px-1.5 py-0.5 rounded bg-pistache-100 text-pistache-900 dark:bg-pistache-900/40 dark:text-pistache-200 text-[10px] font-bold">
                              {p.cutoff_type}
                            </span>
                            <span
                              className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                                p.confidence === 'HAUTE'
                                  ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200'
                                  : 'bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-200'
                              }`}
                            >
                              {p.confidence === 'HAUTE' ? 'Haute' : 'Moyenne'}
                            </span>
                            <span className="font-bold text-[#14291a] dark:text-white truncate">{p.label}</span>
                            <span className="num text-[10px] text-[#5c7361] dark:text-slate-400">
                              {p.base_account} • {p.piece_ref}
                            </span>
                          </div>
                          <div className="text-[10px] text-[#5c7361] dark:text-slate-400 mt-0.5">
                            {p.reason} —{' '}
                            <span className="num font-bold text-[#14291a] dark:text-slate-200">
                              OD {fmtEur(p.cutoff_ht)} HT
                            </span>
                            {p.cutoff_type === 'CCA' || p.cutoff_type === 'PCA'
                              ? ` (${p.prorata_days_n1} j / ${p.prorata_days_total} j)`
                              : ` (+ TVA ${p.tva_rate}%)`}
                          </div>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          {!p.actionable ? (
                            <span className="px-2 py-1 rounded-lg bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300 text-[10px] font-bold">
                              Déjà régularisée
                            </span>
                          ) : (
                            <>
                              <button
                                type="button"
                                onClick={() => applyCutoffProposalToForm(p)}
                                className="px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 text-[#14291a] dark:text-slate-200 hover:bg-[#f2f6ee] dark:hover:bg-forest-800 text-[10px] font-bold cursor-pointer"
                              >
                                Pré-remplir
                              </button>
                              <button
                                type="button"
                                disabled={isBooking || cutoffBusy}
                                onClickCapture={ignoreSecondClick}
                                onClick={() => handleBookCutoffProposal(p)}
                                className="px-2 py-1 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white text-[10px] font-bold cursor-pointer disabled:opacity-45"
                              >
                                {isBooking ? '...' : 'Comptabiliser'}
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </>
            )}
          </div>

          <div className="grid grid-cols-4 gap-1.5 text-xs">
            {(['CCA', 'PCA', 'FNP', 'FAE'] as const).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => handleCutoffTypeChange(t)}
                className={`py-2 rounded-xl font-bold border cursor-pointer transition ${
                  cutoffType === t
                    ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 border-[#14291a]'
                    : 'bg-[#fafbf8] dark:bg-forest-950 text-[#445949] dark:text-slate-300 border-[#dce6d2] dark:border-forest-700'
                }`}
              >
                {t}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                Compte
              </label>
              <input
                required
                value={baseAccount}
                onChange={(e) => setBaseAccount(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
              />
            </div>
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                Montant facture total HT (€)
              </label>
              <input
                required
                type="number"
                step="0.01"
                min="0.01"
                value={totalAmountHt}
                onChange={(e) => setTotalAmountHt(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
              />
            </div>
            <div className="sm:col-span-2">
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                Libellé de la régularisation
              </label>
              <input
                required
                value={cutoffLabel}
                onChange={(e) => setCutoffLabel(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
            </div>

            {(cutoffType === 'CCA' || cutoffType === 'PCA') ? (
              <>
                <div>
                  <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                    Début de période couverte
                  </label>
                  <input
                    type="date"
                    required
                    value={periodStart}
                    onChange={(e) => setPeriodStart(e.target.value)}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                    Fin de période couverte (N+1)
                  </label>
                  <input
                    type="date"
                    required
                    value={periodEnd}
                    onChange={(e) => setPeriodEnd(e.target.value)}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
              </>
            ) : (
              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                  Taux de TVA (%)
                </label>
                <select
                  value={cutoffTvaRate}
                  onChange={(e) => setCutoffTvaRate(e.target.value)}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                >
                  {FRENCH_TVA_RATES.map((r) => (
                    <option key={r.value} value={String(r.value)}>
                      {r.label}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* Live prorata preview box */}
          <div className="p-3 rounded-xl bg-[#f4f8ef] dark:bg-forest-800/70 border border-[#dce6d2] dark:border-forest-700 text-xs flex flex-wrap items-center justify-between gap-2">
            <div>
              {prorataPreview.isProrata ? (
                prorataPreview.valid ? (
                  <span>
                    Prorata N+1 : <strong className="num">{prorataPreview.daysN1} j</strong> /{' '}
                    <span className="num">{prorataPreview.daysTotal} j</span> → OD {cutoffType} au{' '}
                    <span className="num">{fy.end_date}</span>
                  </span>
                ) : (
                  <span className="text-amber-800 font-semibold">
                    La date de fin doit dépasser la clôture ({fy.end_date}) pour un prorata.
                  </span>
                )
              ) : (
                <span>
                  OD {cutoffType} au <span className="num">{fy.end_date}</span> (TVA {fmtEur(prorataPreview.tva)} • TTC{' '}
                  {fmtEur(prorataPreview.ttc)})
                </span>
              )}
            </div>
            <div className="num text-sm font-extrabold text-pistache-800 dark:text-pistache-300">
              {fmtEur(prorataPreview.cutoffHt)} HT
            </div>
          </div>

          <label className="flex items-center gap-2 text-xs font-medium text-[#14291a] dark:text-slate-200 cursor-pointer">
            <input
              type="checkbox"
              checked={autoExtourne}
              onChange={(e) => setAutoExtourne(e.target.checked)}
              className="rounded border-[#dce6d2] text-pistache-600 focus:ring-pistache-500"
            />
            <span>
              Générer automatiquement l’OD d’extourne au <strong>{nextFyDates.fr}</strong> (crée l’exercice suivant si absent)
            </span>
          </label>

          <button
            type="submit"
            disabled={cutoffBusy || !prorataPreview.valid}
            onClickCapture={ignoreSecondClick}
            className="w-full inline-flex items-center justify-center gap-2 py-2.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-bold cursor-pointer disabled:opacity-45"
          >
            <Sparkles className="w-4 h-4" />
            {cutoffBusy
              ? 'Comptabilisation...'
              : `Comptabiliser OD ${cutoffType}${autoExtourne ? ` + Extourne ${fy.millesime + 1}` : ''}`}
          </button>
        </form>

        {/* Feuille de travail Créances Douteuses */}
        <form
          onSubmit={handleSubmitDoubtful}
          className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 shadow-xs"
        >
          <div>
            <h2 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-2">
              <ShieldAlert className="w-4 h-4 text-amber-600" />
              Feuille de Travail — Créances Douteuses & Dépréciations
            </h2>
          </div>

          {/* Propositions automatiques : factures clients non soldées */}
          <div className="rounded-xl border border-amber-200/80 dark:border-amber-800/60 bg-amber-50/40 dark:bg-amber-950/20 p-3 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="text-xs font-bold text-[#14291a] dark:text-white">
                  Propositions — Factures non soldées
                </span>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-900 dark:bg-amber-900/50 dark:text-amber-200 num">
                  {proposalsData?.actionable_count ?? 0} à traiter
                </span>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-medium text-[#5c7361] dark:text-slate-400">
                  Base HT (CGI art. 39-1-5°)
                </span>
                <select
                  aria-label="Seuil d'ancienneté des factures non soldées"
                  value={proposalMinDays}
                  onChange={(e) => setProposalMinDays(Number(e.target.value))}
                  className="text-[11px] font-semibold px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-[#14291a] dark:text-slate-200 cursor-pointer"
                >
                  <option value={365}>&gt; 1 an (365 j)</option>
                  <option value={180}>&gt; 6 mois (180 j)</option>
                  <option value={90}>&gt; 90 jours</option>
                  <option value={30}>&gt; 30 jours</option>
                </select>
              </div>
            </div>

            {proposalsBusy ? (
              <div className="text-[11px] text-[#5c7361] py-1">Analyse des factures clients non lettrées...</div>
            ) : !proposalsData?.proposals?.length ? (
              <div className="text-[11px] text-[#5c7361] dark:text-slate-400 py-1">
                Aucune facture client non soldée de plus de {proposalMinDays === 365 ? '1 an' : `${proposalMinDays} jours`} à la clôture.
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] bg-white/75 dark:bg-forest-950/60 px-2.5 py-1.5 rounded-lg border border-[#e6ece0] dark:border-forest-800">
                  <span className="text-[#445949] dark:text-slate-300">
                    Reste dû : <strong className="num text-[#14291a] dark:text-white">{fmtEur(proposalsData.total_remaining_ttc)} TTC</strong>{' '}
                    (<span className="num">{fmtEur(proposalsData.total_remaining_ht)} HT</span>)
                  </span>
                  <span className="text-amber-900 dark:text-amber-300 font-semibold">
                    Dotation suggérée : <strong className="num">{fmtEur(proposalsData.total_additional_provision_ht)} HT</strong>
                  </span>
                </div>
                <div className="max-h-52 overflow-y-auto space-y-1.5 pr-0.5">
                  {proposalsData.proposals.map((p: any) => {
                    const pKey = `${p.entry_id}-${p.account_num}-${p.comp_aux_num || ''}`
                    const isBooking = bookingProposalKey === pKey
                    return (
                      <div
                        key={pKey}
                        className="flex flex-wrap items-center justify-between gap-2 p-2 rounded-lg bg-white dark:bg-forest-950 border border-[#e6ece0] dark:border-forest-800 text-[11px]"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-bold text-[#14291a] dark:text-white truncate">{p.client_name}</span>
                            <span className="num px-1.5 py-0.5 rounded bg-red-100/80 dark:bg-red-900/40 text-red-800 dark:text-red-200 text-[10px] font-bold">
                              {p.age_days} j
                            </span>
                            <span className="num text-[10px] text-[#5c7361] dark:text-slate-400">
                              {p.piece_ref} • {p.invoice_date} • {p.account_num}
                            </span>
                          </div>
                          <div className="text-[10px] text-[#5c7361] dark:text-slate-400 num mt-0.5">
                            Reste {fmtEur(p.remaining_ttc)} TTC ({fmtEur(p.remaining_ht)} HT, TVA {p.tva_rate}%) →{' '}
                            <span className="font-bold text-amber-800 dark:text-amber-300">
                              {p.recommended_pct}% = {fmtEur(p.additional_provision_ht)} HT
                            </span>
                            {p.already_provisioned_ht > 0.05 && ` (déjà prov. ${fmtEur(p.already_provisioned_ht)})`}
                          </div>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          {p.recommended_action === 'NONE' ? (
                            <span className="px-2 py-1 rounded-lg bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300 text-[10px] font-bold">
                              Déjà provisionnée
                            </span>
                          ) : (
                            <>
                              <button
                                type="button"
                                onClick={() => applyProposalToForm(p)}
                                className="px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 text-[#14291a] dark:text-slate-200 hover:bg-[#f2f6ee] dark:hover:bg-forest-800 text-[10px] font-bold cursor-pointer"
                              >
                                Pré-remplir
                              </button>
                              <button
                                type="button"
                                disabled={isBooking || doubtfulBusy}
                                onClickCapture={ignoreSecondClick}
                                onClick={() => handleBookProposal(p)}
                                className="px-2 py-1 rounded-lg bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 text-[10px] font-bold cursor-pointer disabled:opacity-45"
                              >
                                {isBooking ? '...' : 'Comptabiliser'}
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </>
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 text-[11px]">
            {(
              [
                ['RECLASS_AND_PROVISION', '416 + Dotation'],
                ['PROVISION_ONLY', 'Dotation 491'],
                ['REPRISE', 'Reprise 78174'],
                ['IRRECOUVRABLE', 'Perte 654'],
              ] as const
            ).map(([code, lbl]) => (
              <button
                key={code}
                type="button"
                onClick={() => setDoubtfulAction(code)}
                className={`py-1.5 px-2 rounded-xl font-bold border cursor-pointer transition ${
                  doubtfulAction === code
                    ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 border-[#14291a]'
                    : 'bg-[#fafbf8] dark:bg-forest-950 text-[#445949] dark:text-slate-300 border-[#dce6d2] dark:border-forest-700'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                Nom du client douteux *
              </label>
              <input
                required
                value={clientName}
                onChange={(e) => setClientName(e.target.value)}
                placeholder="Ex: SAS Client Litigieux"
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                  Compte client
                </label>
                <input
                  value={clientAccount}
                  onChange={(e) => setClientAccount(e.target.value)}
                  placeholder="411000"
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                  Auxiliaire
                </label>
                <input
                  value={compAuxNum}
                  onChange={(e) => setCompAuxNum(e.target.value)}
                  placeholder="CLI004"
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
            </div>
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                Montant de la créance TTC (€)
              </label>
              <input
                required
                type="number"
                step="0.01"
                min="0.01"
                value={amountTtc}
                onChange={(e) => setAmountTtc(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
              />
            </div>
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                Taux de TVA de la facture (%)
              </label>
              <select
                value={doubtfulTvaRate}
                onChange={(e) => setDoubtfulTvaRate(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              >
                {FRENCH_TVA_RATES.map((r) => (
                  <option key={r.value} value={String(r.value)}>
                    {r.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="sm:col-span-2">
              <div className="flex items-center justify-between mb-1">
                <label className="font-semibold text-[#445949] dark:text-slate-300">
                  Taux de dépréciation estimé (risque d’irrécouvrabilité)
                </label>
                <span className="num font-extrabold text-amber-800 dark:text-amber-300">{provisionPct} %</span>
              </div>
              <input
                type="range"
                min="5"
                max="100"
                step="5"
                value={provisionPct}
                onChange={(e) => setProvisionPct(e.target.value)}
                className="w-full accent-pistache-600 cursor-pointer"
              />
            </div>
          </div>

          {/* Preview of both ODs */}
          <div className="grid grid-cols-2 gap-2.5 text-xs">
            <div className="p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700">
              <div className="text-[10px] font-bold uppercase text-[#5c7361]">
                {doubtfulAction === 'RECLASS_AND_PROVISION'
                  ? `1. Reclassement 416 / ${clientAccount || '411000'}`
                  : doubtfulAction === 'IRRECOUVRABLE'
                    ? '1. Solde client 416000'
                    : 'Base créance HT / TTC'}
              </div>
              <div className="num text-sm font-extrabold text-[#14291a] dark:text-white mt-0.5">
                {fmtEur(doubtfulPreview.ttc)} TTC
              </div>
              <div className="text-[10px] text-[#7a8f7e] num">Base HT : {fmtEur(doubtfulPreview.ht)}</div>
            </div>
            <div className="p-3 rounded-xl bg-amber-50/70 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800">
              <div className="text-[10px] font-bold uppercase text-amber-900 dark:text-amber-300">
                {doubtfulAction === 'REPRISE'
                  ? 'Reprise 491000 / 781740'
                  : doubtfulAction === 'IRRECOUVRABLE'
                    ? 'Perte 654000 + TVA 445710'
                    : '2. Dotation 681740 / 491000'}
              </div>
              <div className="num text-sm font-extrabold text-amber-950 dark:text-amber-200 mt-0.5">
                {doubtfulAction === 'IRRECOUVRABLE' ? `${fmtEur(doubtfulPreview.ht)} HT` : `${fmtEur(doubtfulPreview.depr)} HT`}
              </div>
              <div className="text-[10px] text-amber-800 dark:text-amber-300">
                {doubtfulAction === 'IRRECOUVRABLE'
                  ? `TVA récupérable : ${fmtEur(Math.round((doubtfulPreview.ttc - doubtfulPreview.ht) * 100) / 100)}`
                  : `${provisionPct} % de la créance HT`}
              </div>
            </div>
          </div>

          <button
            type="submit"
            disabled={doubtfulBusy || !clientName.trim()}
            onClickCapture={ignoreSecondClick}
            className="w-full inline-flex items-center justify-center gap-2 py-2.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold cursor-pointer hover:opacity-95 disabled:opacity-45"
          >
            <ShieldAlert className="w-4 h-4" />
            {doubtfulBusy
              ? 'Comptabilisation...'
              : doubtfulAction === 'RECLASS_AND_PROVISION'
                ? 'Générer Reclassement 416 + Dépréciation 491'
                : doubtfulAction === 'PROVISION_ONLY'
                  ? 'Comptabiliser Dotation 681740 / 491000'
                  : doubtfulAction === 'REPRISE'
                    ? 'Comptabiliser Reprise 491000 / 781740'
                    : 'Solder Créance Irrécouvrable 654 / 445710'}
          </button>
        </form>
      </div>

      {/* Row 3 : Variation de Stocks (31..37 / 603 / 713) & Historique OD Inventaire / Cut-Off */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <form
          onSubmit={handleSubmitStock}
          className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3 shadow-xs"
        >
          <h2 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-2">
            <Package className="w-4 h-4 text-pistache-600" />
            Variation de Stocks
          </h2>
          <datalist id="pcg-stock-accounts">
            <option value="310000">Matières premières (6031 / 391)</option>
            <option value="320000">Autres approvisionnements (6032 / 392)</option>
            <option value="331000">En-cours de production de biens (7133 / 393)</option>
            <option value="341000">En-cours de production de services (7134 / 394)</option>
            <option value="355000">Produits finis (7135 / 395)</option>
            <option value="370000">Marchandises (6037 / 397)</option>
          </datalist>
          <div className="grid grid-cols-3 gap-2 text-xs">
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">Compte stock</label>
              <input
                required
                list="pcg-stock-accounts"
                value={stockAccount}
                onChange={(e) => setStockAccount(e.target.value)}
                className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
              />
            </div>
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">Stock initial</label>
              <input
                type="number"
                step="0.01"
                min="0"
                value={initialStock}
                onChange={(e) => setInitialStock(e.target.value)}
                className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
            </div>
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">Stock final</label>
              <input
                type="number"
                step="0.01"
                min="0"
                value={finalStock}
                onChange={(e) => setFinalStock(e.target.value)}
                className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
            </div>
          </div>

          <div className="rounded-xl border border-amber-200/80 dark:border-amber-800/60 bg-amber-50/40 dark:bg-amber-950/20 p-3 space-y-2 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-[#14291a] dark:text-white">Dépréciation des stocks</span>
              <span className="num text-[10px] font-semibold px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 dark:bg-amber-900/50 dark:text-amber-200">
                {stockPreview.deprAcc}
              </span>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                  Dépréciation initiale
                </label>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={initialDepreciation}
                  onChange={(e) => setInitialDepreciation(e.target.value)}
                  className="w-full num px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950"
                />
                <span className="block text-[10px] text-[#5c7361] dark:text-slate-400 mt-0.5 num">
                  Reprise {stockPreview.deprAcc} / 781730
                </span>
              </div>
              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                  Dépréciation finale
                </label>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={finalDepreciation}
                  onChange={(e) => setFinalDepreciation(e.target.value)}
                  className="w-full num px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950"
                />
                <span className="block text-[10px] text-[#5c7361] dark:text-slate-400 mt-0.5 num">
                  Dotation 681730 / {stockPreview.deprAcc}
                </span>
              </div>
            </div>
          </div>

          <div className="text-xs">
            <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">Libellé</label>
            <input
              value={stockLabel}
              onChange={(e) => setStockLabel(e.target.value)}
              className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
            />
          </div>

          {!stockPreview.validAccount ? (
            <div className="p-2.5 rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-800 text-[11px] text-red-800 dark:text-red-200">
              Compte de stock invalide : utilisez un compte 31x, 32x, 33x, 34x, 35x ou 37x.
            </div>
          ) : stockPreview.exceedsFinal ? (
            <div className="p-2.5 rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-800 text-[11px] text-red-800 dark:text-red-200">
              PCG art. 214-22 : la dépréciation finale ({fmtEur(stockPreview.depF)}) ne peut pas excéder le stock final brut ({fmtEur(stockPreview.sf)}).
            </div>
          ) : (
            <div className="p-2.5 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700 text-[11px] space-y-0.5 num">
              <div className="flex items-center justify-between text-[#445949] dark:text-slate-300">
                <span>Variation ({stockPreview.varAcc}) :</span>
                <strong className="text-[#14291a] dark:text-white">
                  {stockPreview.netVar >= 0 ? '+' : ''}
                  {fmtEur(stockPreview.netVar)}
                </strong>
              </div>
              {(stockPreview.depI > 0 || stockPreview.depF > 0) && (
                <div className="flex items-center justify-between text-amber-800 dark:text-amber-300">
                  <span>Dépréciation ({stockPreview.deprAcc}) :</span>
                  <strong>
                    Reprise {fmtEur(stockPreview.depI)} • Dotation {fmtEur(stockPreview.depF)}
                  </strong>
                </div>
              )}
              {stockPreview.netFinal !== null && (
                <div className="flex items-center justify-between text-pistache-800 dark:text-pistache-300 font-bold">
                  <span>Stock net au Bilan :</span>
                  <span>{fmtEur(stockPreview.netFinal)}</span>
                </div>
              )}
            </div>
          )}

          <button
            type="submit"
            disabled={stockBusy || !stockPreview.valid}
            onClickCapture={ignoreSecondClick}
            className="w-full py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-bold cursor-pointer disabled:opacity-45"
          >
            {stockBusy ? 'Comptabilisation...' : 'Comptabiliser OD Stocks & Dépréciation'}
          </button>
        </form>

        <div className="xl:col-span-2 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
          <div className="px-5 py-3 border-b border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-800/50 flex items-center justify-between text-xs">
            <h3 className="font-bold text-[#14291a] dark:text-white">
              OD d’Inventaire & Cut-Off comptabilisées ({inventoryEntries.length})
            </h3>
            <span className="text-[11px] text-[#5c7361]">Clôture {fy.end_date}</span>
          </div>
          {inventoryEntries.length === 0 ? (
            <div className="p-6 text-center text-xs text-[#5c7361]">
              Aucune OD d’inventaire ou de cut-off comptabilisée sur cet exercice.
            </div>
          ) : (
            <div className="overflow-x-auto max-h-60">
              <table className="w-full text-xs">
                <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                  <tr>
                    <th className="px-3 py-2 text-left">Pièce</th>
                    <th className="px-3 py-2 text-left">Libellé</th>
                    <th className="px-3 py-2 text-left">Comptes</th>
                    <th className="px-3 py-2 text-right">Montant</th>
                    <th className="px-3 py-2 text-left">Extourne N+1</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {inventoryEntries.map((it) => (
                    <tr key={it.id}>
                      <td className="px-3 py-2 num font-bold text-[#14291a] dark:text-white whitespace-nowrap">
                        {it.ecriture_num}
                      </td>
                      <td className="px-3 py-2">{it.label}</td>
                      <td className="px-3 py-2 num text-[11px] text-[#5c7361]">
                        {(it.accounts || []).join(', ')}
                      </td>
                      <td className="px-3 py-2 text-right num font-bold whitespace-nowrap">{fmtEur(it.amount)}</td>
                      <td className="px-3 py-2 num text-[11px]">
                        {it.extourne_ecriture_num ? (
                          <span className="px-2 py-0.5 rounded bg-pistache-100 text-pistache-900 font-semibold">
                            {it.extourne_ecriture_num} ({it.extourne_date})
                          </span>
                        ) : (
                          <span className="text-[#7a8f7e]">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
