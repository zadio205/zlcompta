import React, { useMemo, useState } from 'react'
import {
  SlidersHorizontal,
  CalendarClock,
  ShieldAlert,
  CheckCircle2,
  Sparkles,
  FileDown,
} from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, FiscalYear } from '../../types'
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

  // 3. Créances douteuses (416 / 491 / 68174)
  const [clientName, setClientName] = useState('')
  const [compAuxNum, setCompAuxNum] = useState('')
  const [amountTtc, setAmountTtc] = useState('6000')
  const [doubtfulTvaRate, setDoubtfulTvaRate] = useState('20')
  const [provisionPct, setProvisionPct] = useState('50')
  const [doubtfulBusy, setDoubtfulBusy] = useState(false)

  const [err, setErr] = useState('')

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
        ? ` + Extourne auto ${res.extourne_ecriture_num} au 01/01/${fy.millesime + 1}`
        : ''
      onOdGenerated(
        `OD ${res.cutoff_type} (${res.ecriture_num}) comptabilisée pour ${fmtEur(res.cutoff_ht)} HT${extInfo} ✓`
      )
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la génération de l’OD Cut-Off.')
    } finally {
      setCutoffBusy(false)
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
      })
      onOdGenerated(
        `Créance douteuse ${clientName.trim()} : reclassement 416 (${res.reclass_ecriture_num}) + dotation 68174/491 (${res.depreciation_ecriture_num}, ${fmtEur(res.depreciation_ht)}) ✓`
      )
      setClientName('')
      setCompAuxNum('')
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la comptabilisation de la créance douteuse.')
    } finally {
      setDoubtfulBusy(false)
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
              Seuil de Signification du Dossier (Materiality — MyUnisoft)
            </h2>
            <span className="text-[11px] text-[#5c7361]">
              Filtre les comptes non significatifs dans la console de révision
            </span>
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
              Regroupe la synthèse des cycles A → J, le seuil de signification, l’avancement des diligences NEP et les notes / questions client.
            </p>
          </div>
          <a
            href={api.getFullRevisionDossierPdfUrl(company.id, fy.id)}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-xl bg-pistache-500 hover:bg-pistache-400 text-[#14291a] text-xs font-extrabold transition"
          >
            <FileDown className="w-4 h-4" />
            Télécharger le Dossier PDF ({fy.millesime})
          </a>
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
            <p className="text-xs text-[#5c7361] mt-0.5">
              Calcule automatiquement la quote-part N+1 au jour près (CCA 486 / PCA 487) ou passe une FNP (4081) / FAE (4181) avec contre-passation immédiate au 01/01/{fy.millesime + 1}.
            </p>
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
                Compte d’origine (6xx / 7xx)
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
              Générer automatiquement l’OD d’extourne au <strong>01/01/{fy.millesime + 1}</strong> (crée l’exercice N+1 si absent)
            </span>
          </label>

          <button
            type="submit"
            disabled={cutoffBusy || !prorataPreview.valid}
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
            <p className="text-xs text-[#5c7361] mt-0.5">
              Passe en 1 clic le reclassement client <span className="num font-semibold">416000 / 411000</span> (TTC) puis la dotation fiscale déductible <span className="num font-semibold">681740 / 491000</span> calculée sur le montant HT.
            </p>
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
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                Code auxiliaire (optionnel)
              </label>
              <input
                value={compAuxNum}
                onChange={(e) => setCompAuxNum(e.target.value)}
                placeholder="Ex: CLI004"
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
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
              <div className="text-[10px] font-bold uppercase text-[#5c7361]">1. Reclassement 416 / 411</div>
              <div className="num text-sm font-extrabold text-[#14291a] dark:text-white mt-0.5">
                {fmtEur(doubtfulPreview.ttc)} TTC
              </div>
              <div className="text-[10px] text-[#7a8f7e] num">Base HT : {fmtEur(doubtfulPreview.ht)}</div>
            </div>
            <div className="p-3 rounded-xl bg-amber-50/70 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800">
              <div className="text-[10px] font-bold uppercase text-amber-900 dark:text-amber-300">
                2. Dotation 681740 / 491000
              </div>
              <div className="num text-sm font-extrabold text-amber-950 dark:text-amber-200 mt-0.5">
                {fmtEur(doubtfulPreview.depr)} HT
              </div>
              <div className="text-[10px] text-amber-800 dark:text-amber-300">
                {provisionPct} % de la créance HT
              </div>
            </div>
          </div>

          <button
            type="submit"
            disabled={doubtfulBusy || !clientName.trim()}
            className="w-full inline-flex items-center justify-center gap-2 py-2.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold cursor-pointer hover:opacity-95 disabled:opacity-45"
          >
            <ShieldAlert className="w-4 h-4" />
            {doubtfulBusy
              ? 'Comptabilisation...'
              : 'Générer Reclassement 416 + Dépréciation 491'}
          </button>
        </form>
      </div>
    </div>
  )
}
