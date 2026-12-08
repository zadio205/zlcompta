import React, { useEffect, useState } from 'react'
import {
  X,
  SlidersHorizontal,
  Calculator,
  BookOpen,
  RotateCcw,
  Save,
  ShieldCheck,
  AlertCircle,
  ArrowRight,
  History,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { LiasseZoneBreakdown } from '../types'

interface Props {
  open: boolean
  companyId: number
  fiscalYearId: number
  millesime: number
  formCode: string
  zoneCode: string
  regime?: string
  taxSystem?: string
  sciComplete?: boolean
  onClose: () => void
  onNavigateZone?: (formCode: string, zoneCode: string) => void
  onOverrideChanged: (updatedPayload: any, action: 'SAVED' | 'DELETED') => void
}

const REASON_PRESETS = [
  'Retraitement fiscal validé par l’EC',
  'Reclassement présentation bilan',
  'Arrondi / cadrage DGFiP',
  'Ajustement extracomptable',
]

export const LiasseZoneDrawer: React.FC<Props> = ({
  open,
  companyId,
  fiscalYearId,
  millesime,
  formCode,
  zoneCode,
  regime,
  taxSystem,
  sciComplete,
  onClose,
  onNavigateZone,
  onOverrideChanged,
}) => {
  const [data, setData] = useState<LiasseZoneBreakdown | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [overrideInput, setOverrideInput] = useState('')
  const [reasonInput, setReasonInput] = useState('')
  const [saving, setSaving] = useState(false)
  const [showMovements, setShowMovements] = useState(false)

  const fetchBreakdown = async () => {
    if (!open || !formCode || !zoneCode) return
    setLoading(true)
    setError('')
    try {
      const res: LiasseZoneBreakdown = await api.getEdiZoneBreakdown({
        company_id: companyId,
        fiscal_year_id: fiscalYearId,
        form_code: formCode,
        zone_code: zoneCode,
        millesime,
        regime,
        tax_system: taxSystem,
      })
      setData(res)
      setOverrideInput(
        res.override?.override_value ??
          (res.type === 'TEXT' ? String(res.effective_value ?? '') : String(res.effective_value ?? 0))
      )
      setReasonInput(res.override?.reason || '')
    } catch (err: any) {
      setError(err.message || 'Impossible de charger le détail de la case.')
      setData(null)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    setShowMovements(false)
    fetchBreakdown()
  }, [open, companyId, fiscalYearId, millesime, formCode, zoneCode, regime, taxSystem])

  if (!open) return null

  const handleSaveOverride = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!data) return
    if (reasonInput.trim().length < 2) {
      setError('Veuillez saisir un motif de surcharge (minimum 2 caractères) pour la piste d’audit PAF.')
      return
    }
    setSaving(true)
    setError('')
    try {
      const parsedValue =
        data.type === 'TEXT' ? overrideInput : parseFloat(overrideInput.replace(',', '.'))
      if (data.type !== 'TEXT' && Number.isNaN(parsedValue as number)) {
        setError('Montant numérique invalide.')
        setSaving(false)
        return
      }
      const res = await api.saveEdiOverride({
        company_id: companyId,
        fiscal_year_id: fiscalYearId,
        millesime,
        form_code: formCode,
        zone_code: zoneCode,
        override_value: parsedValue,
        reason: reasonInput.trim(),
        regime,
        tax_system: taxSystem,
        sci_complete: Boolean(sciComplete),
      })
      await fetchBreakdown()
      onOverrideChanged(res, 'SAVED')
    } catch (err: any) {
      setError(err.message || 'Erreur lors de la sauvegarde de la surcharge.')
    } finally {
      setSaving(false)
    }
  }

  const handleDeleteOverride = async () => {
    if (!data) return
    setSaving(true)
    setError('')
    try {
      const res = await api.deleteEdiOverride({
        company_id: companyId,
        fiscal_year_id: fiscalYearId,
        millesime,
        form_code: formCode,
        zone_code: zoneCode,
        regime,
        tax_system: taxSystem,
        sci_complete: Boolean(sciComplete),
      })
      await fetchBreakdown()
      onOverrideChanged(res, 'DELETED')
    } catch (err: any) {
      setError(err.message || 'Erreur lors de la suppression de la surcharge.')
    } finally {
      setSaving(false)
    }
  }

  const isText = data?.type === 'TEXT'

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xl h-full bg-white dark:bg-forest-900 border-l border-[#dce6d2] dark:border-forest-700 shadow-2xl flex flex-col overflow-hidden"
      >
        {/* Header */}
        <div className="px-5 py-4 bg-[#fafcf8] dark:bg-forest-950 border-b border-[#e6ece0] dark:border-forest-800 flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="num px-2 py-0.5 rounded-lg bg-[#14291a] text-pistache-300 text-xs font-extrabold">
                {formCode}
              </span>
              <span className="num px-2 py-0.5 rounded-lg bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 text-xs font-extrabold border border-pistache-300 dark:border-pistache-500/40">
                Case {zoneCode}
              </span>
              {data?.column && data.column !== 'MONTANT' && (
                <span className="px-1.5 py-0.5 rounded bg-[#eef3e8] dark:bg-forest-800 text-[10px] font-bold uppercase text-[#5c7361]">
                  {data.column}
                </span>
              )}
              {data?.is_overridden && (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-bold border border-amber-300">
                  <SlidersHorizontal className="w-2.5 h-2.5" /> Surchargée
                </span>
              )}
            </div>
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white mt-1.5 leading-snug">
              {data?.label || 'Détail de la case fiscale'}
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-xl hover:bg-black/5 dark:hover:bg-white/10 text-[#5c7361] cursor-pointer shrink-0"
            aria-label="Fermer le tiroir"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
          {error && (
            <div className="p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-red-800 dark:text-red-200 flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          {loading ? (
            <div className="py-12 text-center text-[#5c7361]">
              Analyse des comptes PCG & règles fiscales de la case {zoneCode}...
            </div>
          ) : data ? (
            <>
              {/* Summary KPIs */}
              <div className="grid grid-cols-2 gap-3">
                <div className="p-3.5 rounded-xl bg-[#fafcf8] dark:bg-forest-800/70 border border-[#e6ece0] dark:border-forest-700">
                  <div className="text-[10px] uppercase tracking-wider font-bold text-[#5c7361]">
                    Valeur Balance / Calculée
                  </div>
                  <div className="num text-base font-extrabold text-[#14291a] dark:text-white mt-1">
                    {isText ? String(data.base_value || '—') : fmtEur(Number(data.base_value || 0))}
                  </div>
                </div>
                <div
                  className={`p-3.5 rounded-xl border ${
                    data.is_overridden
                      ? 'bg-amber-50/80 dark:bg-amber-950/30 border-amber-300 dark:border-amber-700'
                      : 'bg-pistache-50/70 dark:bg-pistache-500/10 border-pistache-300 dark:border-pistache-500/40'
                  }`}
                >
                  <div className="text-[10px] uppercase tracking-wider font-bold text-[#5c7361]">
                    Valeur Déclarée Active
                  </div>
                  <div className="num text-base font-extrabold text-[#14291a] dark:text-white mt-1">
                    {isText ? String(data.effective_value || '—') : fmtEur(Number(data.effective_value || 0))}
                  </div>
                </div>
              </div>

              {/* Active Override Audit Info */}
              {data.override && (
                <div className="p-3.5 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-300 dark:border-amber-800 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-amber-950 dark:text-amber-200 flex items-center gap-1.5">
                      <ShieldCheck className="w-3.5 h-3.5 text-amber-700" />
                      Surcharge persistée & scellée PAF
                    </span>
                    <span className="text-[10px] text-amber-800 dark:text-amber-300">
                      {data.override.updated_by}
                    </span>
                  </div>
                  <div className="text-[11px] text-amber-900 dark:text-amber-200">
                    <strong>Motif :</strong> {data.override.reason}
                  </div>
                  {data.override.updated_at && (
                    <div className="text-[10px] text-amber-700 dark:text-amber-400 num">
                      Modifiée le {new Date(data.override.updated_at).toLocaleString('fr-FR')}
                    </div>
                  )}
                </div>
              )}

              {/* COMPUTED Formula Breakdown */}
              {data.type === 'COMPUTED' && (
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between">
                    <h4 className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                      <Calculator className="w-3.5 h-3.5 text-pistache-600" />
                      Formule officielle DGFiP
                    </h4>
                    <code className="px-2 py-0.5 rounded bg-[#eef3e8] dark:bg-forest-800 text-[11px] font-bold text-[#14291a] dark:text-pistache-300">
                      {data.formula || '—'}
                    </code>
                  </div>

                  {data.source_zones.length > 0 && (
                    <div className="rounded-xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
                      <table className="w-full text-xs">
                        <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                          <tr>
                            <th className="px-3 py-2 text-left">Case source</th>
                            <th className="px-3 py-2 text-left">Libellé</th>
                            <th className="px-3 py-2 text-right">Montant</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                          {data.source_zones.map((sz) => (
                            <tr
                              key={`${sz.form_code}:${sz.zone_code}`}
                              onClick={() => onNavigateZone?.(sz.form_code, sz.zone_code)}
                              className={
                                onNavigateZone
                                  ? 'hover:bg-pistache-50/70 dark:hover:bg-forest-800/60 cursor-pointer'
                                  : ''
                              }
                            >
                              <td className="px-3 py-2 num font-bold text-pistache-800 dark:text-pistache-300 whitespace-nowrap">
                                <span className="inline-flex items-center gap-1">
                                  {sz.form_code !== formCode ? `${sz.form_code}:` : ''}
                                  {sz.zone_code}
                                  {onNavigateZone && <ArrowRight className="w-3 h-3 opacity-60" />}
                                </span>
                              </td>
                              <td className="px-3 py-2 text-[#14291a] dark:text-slate-200">
                                {sz.label}
                                {sz.is_overridden && (
                                  <span className="ml-1.5 px-1 py-0.2 rounded bg-amber-100 text-amber-900 text-[9px] font-bold">
                                    Surchargée
                                  </span>
                                )}
                              </td>
                              <td className="px-3 py-2 text-right num font-semibold">
                                {fmtEur(sz.effective_value)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}

              {/* NUMERIC PCG Accounts Breakdown */}
              {data.type === 'NUMERIC' && (
                <div className="space-y-3">
                  <div className="flex items-center justify-between flex-wrap gap-2">
                    <h4 className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                      <BookOpen className="w-3.5 h-3.5 text-pistache-600" />
                      Comptes PCG alimentant la case ({data.pcg_breakdown.accounts.length})
                    </h4>
                    {data.anc_2022_06_active && (
                      <span className="px-2 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 text-[10px] font-semibold">
                        PCG 2025 (ANC 2022-06)
                      </span>
                    )}
                  </div>

                  {/* Mapping rules badges */}
                  {data.pcg_breakdown.rules.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {data.pcg_breakdown.rules.map((r, idx) => (
                        <span
                          key={idx}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[10px] text-[#445949] dark:text-slate-300"
                        >
                          <strong className="num text-[#14291a] dark:text-pistache-300">
                            {r.prefixes.map((p) => `${p}*`).join(', ')}
                          </strong>
                          <span>({r.side === 'CREDIT' ? 'Crédit − Débit' : 'Débit − Crédit'})</span>
                          {r.exclude_prefixes.length > 0 && (
                            <span className="text-red-700 dark:text-red-300">
                              hors {r.exclude_prefixes.join(', ')}
                            </span>
                          )}
                          {r.clamp_positive && <span className="text-pistache-700">≥ 0</span>}
                        </span>
                      ))}
                    </div>
                  )}

                  {data.source && (
                    <div className="p-3 rounded-xl bg-[#fafcf8] dark:bg-forest-800/60 border border-[#e6ece0] dark:border-forest-700 text-[11px] text-[#5c7361]">
                      Source extracomptable : <strong className="num text-[#14291a] dark:text-white">{data.source}</strong>
                    </div>
                  )}

                  {data.pcg_breakdown.accounts.length > 0 ? (
                    <div className="rounded-xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
                      <table className="w-full text-xs">
                        <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                          <tr>
                            <th className="px-2.5 py-2 text-left">Compte</th>
                            <th className="px-2.5 py-2 text-left">Libellé PCG</th>
                            <th className="px-2.5 py-2 text-right">Débit</th>
                            <th className="px-2.5 py-2 text-right">Crédit</th>
                            <th className="px-2.5 py-2 text-right">Contribution</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                          {data.pcg_breakdown.accounts.map((a, idx) => (
                            <tr key={`${a.account_num}-${idx}`} className={a.clamped_out ? 'opacity-50' : ''}>
                              <td className="px-2.5 py-2 num font-bold text-pistache-800 dark:text-pistache-300">
                                {a.account_num}
                              </td>
                              <td className="px-2.5 py-2 text-[#14291a] dark:text-slate-200 max-w-[170px] truncate" title={a.account_label}>
                                {a.account_label}
                              </td>
                              <td className="px-2.5 py-2 text-right num text-[#5c7361]">{fmtEur(a.debit)}</td>
                              <td className="px-2.5 py-2 text-right num text-[#5c7361]">{fmtEur(a.credit)}</td>
                              <td className="px-2.5 py-2 text-right num font-bold text-[#14291a] dark:text-white">
                                {fmtEur(a.contribution)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                        <tfoot className="bg-[#f4f8ee] dark:bg-forest-800/80 font-bold border-t border-[#dce6d2] dark:border-forest-700">
                          <tr>
                            <td colSpan={4} className="px-2.5 py-2 text-right text-[#14291a] dark:text-white">
                              Total calculé balance
                            </td>
                            <td className="px-2.5 py-2 text-right num text-[#14291a] dark:text-pistache-300">
                              {fmtEur(data.pcg_breakdown.total)}
                            </td>
                          </tr>
                        </tfoot>
                      </table>
                    </div>
                  ) : !data.source ? (
                    <div className="p-3.5 rounded-xl bg-[#fafcf8] dark:bg-forest-800/50 border border-[#eef3e8] dark:border-forest-800 text-[#5c7361]">
                      Aucun mouvement comptable sur les racines PCG de cette case pour l’exercice sélectionné (solde 0,00 €).
                    </div>
                  ) : null}

                  {/* Recent Journal Movements Toggle */}
                  {data.recent_movements.length > 0 && (
                    <div className="space-y-2">
                      <button
                        type="button"
                        onClick={() => setShowMovements((v) => !v)}
                        className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer"
                      >
                        <History className="w-3.5 h-3.5" />
                        {showMovements
                          ? 'Masquer les écritures comptables'
                          : `Voir les ${data.recent_movements.length} dernières écritures justificatives`}
                      </button>
                      {showMovements && (
                        <div className="rounded-xl border border-[#e6ece0] dark:border-forest-800 max-h-56 overflow-y-auto">
                          <table className="w-full text-[11px]">
                            <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[9px] uppercase text-[#5c7361] sticky top-0">
                              <tr>
                                <th className="px-2 py-1.5 text-left">Date</th>
                                <th className="px-2 py-1.5 text-left">Compte</th>
                                <th className="px-2 py-1.5 text-left">Libellé</th>
                                <th className="px-2 py-1.5 text-right">Débit</th>
                                <th className="px-2 py-1.5 text-right">Crédit</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                              {data.recent_movements.map((m, i) => (
                                <tr key={`${m.entry_id}-${i}`}>
                                  <td className="px-2 py-1.5 num whitespace-nowrap text-[#5c7361]">{m.ecriture_date}</td>
                                  <td className="px-2 py-1.5 num font-semibold">{m.account_num}</td>
                                  <td className="px-2 py-1.5 truncate max-w-[160px]" title={m.label}>{m.label}</td>
                                  <td className="px-2 py-1.5 text-right num">{m.debit > 0 ? fmtEur(m.debit) : '—'}</td>
                                  <td className="px-2 py-1.5 text-right num">{m.credit > 0 ? fmtEur(m.credit) : '—'}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}

              {/* Persistent Manual Override Form */}
              <form
                onSubmit={handleSaveOverride}
                className="p-4 rounded-2xl bg-[#fafcf8] dark:bg-forest-950/60 border border-[#dce6d2] dark:border-forest-700 space-y-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <h4 className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                    <SlidersHorizontal className="w-3.5 h-3.5 text-amber-600" />
                    Surcharge manuelle persistée (avec motif PAF)
                  </h4>
                  {data.is_overridden && (
                    <button
                      type="button"
                      onClick={handleDeleteOverride}
                      disabled={saving}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-amber-300 bg-amber-50 text-amber-900 text-[11px] font-semibold hover:bg-amber-100 cursor-pointer disabled:opacity-50"
                    >
                      <RotateCcw className="w-3 h-3" /> Rétablir calcul PCG
                    </button>
                  )}
                </div>

                <div className="grid grid-cols-1 gap-3">
                  <div>
                    <label className="block text-[11px] font-semibold text-[#445949] dark:text-slate-300 mb-1">
                      Nouvelle valeur déclarée {isText ? '(texte)' : '(€)'}
                    </label>
                    <input
                      type={isText ? 'text' : 'number'}
                      step={isText ? undefined : '0.01'}
                      required
                      value={overrideInput}
                      onChange={(e) => setOverrideInput(e.target.value)}
                      className="w-full num font-bold px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-sm"
                    />
                  </div>

                  <div>
                    <label className="block text-[11px] font-semibold text-[#445949] dark:text-slate-300 mb-1">
                      Motif de la surcharge (obligatoire — tracé dans la Piste d’Audit Fiable)
                    </label>
                    <textarea
                      rows={2}
                      required
                      value={reasonInput}
                      onChange={(e) => setReasonInput(e.target.value)}
                      placeholder="Ex: Retraitement fiscal validé par l’Expert-Comptable suite à revue du dossier..."
                      className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs"
                    />
                    <div className="flex flex-wrap gap-1 mt-1.5">
                      {REASON_PRESETS.map((preset) => (
                        <button
                          key={preset}
                          type="button"
                          onClick={() => setReasonInput(preset)}
                          className="px-2 py-0.5 rounded-md bg-[#eef3e8] dark:bg-forest-800 hover:bg-pistache-100 text-[10px] text-[#445949] dark:text-slate-300 cursor-pointer"
                        >
                          + {preset}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={onClose}
                    className="px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 text-[#5c7361] font-semibold cursor-pointer"
                  >
                    Fermer
                  </button>
                  <button
                    type="submit"
                    disabled={saving}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95 disabled:opacity-50"
                  >
                    <Save className="w-3.5 h-3.5" />
                    {saving ? 'Enregistrement...' : 'Enregistrer la surcharge & Recalculer'}
                  </button>
                </div>
              </form>
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}
