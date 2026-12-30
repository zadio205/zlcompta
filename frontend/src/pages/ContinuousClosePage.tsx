import React, { useEffect, useState } from 'react'
import { AlertCircle, CheckCircle2, Circle, Loader2, Play, Sparkles } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'
import { ignoreSecondClick } from '../utils/doubleClick'

interface Props {
  company: Company
  fy: FiscalYear
}

export const ContinuousClosePage: React.FC<Props> = ({ company, fy }) => {
  const [data, setData] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const [posting, setPosting] = useState<'' | 'CUTOFF' | 'DOTATIONS'>('')
  const [cutoffType, setCutoffType] = useState<'CCA' | 'PCA' | 'FNP' | 'FAE'>('CCA')
  const [baseAcc, setBaseAcc] = useState('616000')
  const [label, setLabel] = useState('Quote-part assurance N+1')
  const [amount, setAmount] = useState('650')

  const load = () => {
    api.getContinuous(company.id, fy.id).then(setData)
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const handleRunDep = async () => {
    if (posting) return
    setPosting('DOTATIONS')
    setMsg('')
    setErr('')
    try {
      const res = await api.runDepreciation(company.id, fy.id)
      setMsg(
        res.created
          ? `Dotations aux amortissements générées (${res.ecriture_num}) : ${fmtEur(res.total_depreciation)}`
          : res.message
      )
      load()
    } catch (e: any) {
      setErr(e.message || 'Erreur lors de la comptabilisation des dotations.')
    } finally {
      setPosting('')
    }
  }

  const handleCutoff = async (e: React.FormEvent) => {
    e.preventDefault()
    if (posting) return
    setPosting('CUTOFF')
    setMsg('')
    setErr('')
    try {
      const res = await api.createCutoff(company.id, {
        fiscal_year_id: fy.id,
        cutoff_type: cutoffType,
        cutoff_date: fy.end_date,
        base_account: baseAcc,
        label,
        amount_ht: parseFloat(amount) || 0,
        tva_rate: cutoffType === 'FNP' || cutoffType === 'FAE' ? 20 : 0,
      })
      setMsg(`OD de cut-off générée et scellée : ${res.ecriture_num} (${res.label})`)
      load()
    } catch (err: any) {
      setErr(err.message || 'Erreur lors de la génération de l’OD de cut-off.')
    } finally {
      setPosting('')
    }
  }

  if (!data) return <div className="p-6 text-sm text-[#5c7361]">Chargement de la clôture continue...</div>

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Continuous Accounting — Clôture Continue & Inventaire Auto
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Fini le tunnel de fin d'année : amortissements prorata temporis et cut-off (CCA/PCA/FNP/FAE) en un clic
          </p>
        </div>

        <div className="px-4 py-2 rounded-2xl bg-pistache-100 dark:bg-pistache-500/20 border border-pistache-300 dark:border-pistache-500/30">
          <span className="text-xs text-pistache-900 dark:text-pistache-200 font-semibold">
            Score de préparation clôture :{' '}
          </span>
          <span className="num text-lg font-bold text-pistache-800 dark:text-pistache-300">
            {data.readiness_score} / 100
          </span>
        </div>
      </div>

      {msg && (
        <div className="p-3.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200">
          {msg}
        </div>
      )}

      {err && (
        <div
          role="alert"
          className="p-3.5 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-xs font-semibold text-red-800 dark:text-red-200 flex items-center gap-2"
        >
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{err}</span>
        </div>
      )}

      {/* Checklist + Cutoff generator */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs space-y-3">
          <h2 className="text-base font-bold">Checklist de Clôture Permanente</h2>
          {data.checklist.map((item: any) => (
            <div
              key={item.id}
              className="flex items-start gap-3 p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800/60 border border-[#eef3e8] dark:border-forest-700"
            >
              {item.done ? (
                <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0 mt-0.5" />
              ) : (
                <Circle className="w-4 h-4 text-amber-500 shrink-0 mt-0.5" />
              )}
              <div>
                <div className="text-xs font-bold">{item.label}</div>
                <div className="text-[11px] text-[#5c7361] dark:text-slate-400 mt-0.5">{item.detail}</div>
              </div>
            </div>
          ))}
        </div>

        <form
          onSubmit={handleCutoff}
          className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs space-y-4"
        >
          <h2 className="text-base font-bold flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-pistache-600" />
            Générateur Automatique de Cut-Off (OD d'inventaire)
          </h2>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Type de régularisation</label>
              <select
                value={cutoffType}
                onChange={(e) => {
                  const v = e.target.value as any
                  setCutoffType(v)
                  setBaseAcc(v === 'CCA' ? '616000' : v === 'PCA' ? '706000' : v === 'FNP' ? '622600' : '706000')
                }}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs font-semibold"
              >
                <option value="CCA">CCA — Charge Constatée d'Avance (486)</option>
                <option value="PCA">PCA — Produit Constaté d'Avance (487)</option>
                <option value="FNP">FNP — Facture Non Parvenue (4081)</option>
                <option value="FAE">FAE — Facture À Établir (4181)</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Compte de charge/produit</label>
              <input
                value={baseAcc}
                onChange={(e) => setBaseAcc(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs font-semibold"
              />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div className="col-span-2">
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Libellé de l'OD</label>
              <input
                required
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Montant HT (€)</label>
              <input
                type="number"
                step="0.01"
                required
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={posting !== ''}
            onClickCapture={ignoreSecondClick}
            className="w-full inline-flex items-center justify-center gap-1.5 py-2.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
          >
            {posting === 'CUTOFF' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Passer l'OD de Cut-Off ({cutoffType}) automatiquement
          </button>
        </form>
      </div>

      {/* Immobilisations & Auto Depreciation */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-bold">Registre des Immobilisations & Amortissements</h2>
            <p className="text-xs text-[#5c7361]">Calcul linéaire prorata temporis + génération automatique des comptes 681 / 28</p>
          </div>
          <button
            onClick={handleRunDep}
            disabled={posting !== ''}
            onClickCapture={ignoreSecondClick}
            className="flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-semibold cursor-pointer hover:opacity-90 disabled:opacity-50"
          >
            {posting === 'DOTATIONS' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
            Comptabiliser les dotations ({fy.millesime})
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
              <tr>
                <th className="px-3 py-2 text-left">Immobilisation</th>
                <th className="px-3 py-2 text-left">Compte</th>
                <th className="px-3 py-2 text-left">Acquis le</th>
                <th className="px-3 py-2 text-right">Valeur Brute</th>
                <th className="px-3 py-2 text-right">Durée</th>
                <th className="px-3 py-2 text-right">Dotation Exercice</th>
                <th className="px-3 py-2 text-right">VNC Fin Exercice</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {data.assets.map((a: any) => (
                <tr key={a.id}>
                  <td className="px-3 py-2.5 font-semibold">{a.name}</td>
                  <td className="px-3 py-2.5 num text-pistache-700 dark:text-pistache-400">{a.asset_account}</td>
                  <td className="px-3 py-2.5 num">{a.acquisition_date}</td>
                  <td className="px-3 py-2.5 num text-right">{fmtEur(a.acquisition_value)}</td>
                  <td className="px-3 py-2.5 num text-right">{a.useful_life_years} ans</td>
                  <td className="px-3 py-2.5 num text-right font-semibold">{fmtEur(a.fy_depreciation)}</td>
                  <td className="px-3 py-2.5 num text-right font-bold">{fmtEur(a.net_book_value_vnc)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
