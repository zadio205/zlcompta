import React, { useEffect, useState } from 'react'
import {
  Calendar,
  Lock,
  Unlock,
  CheckCircle2,
  AlertTriangle,
  ShieldCheck,
  RefreshCw,
} from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, FiscalYear } from '../../types'
import { formatTvaRate } from '../../utils/tvaRates'
import { tvaPeriods } from '../../utils/fiscalYear'
import { mayValidate } from '../../utils/rights'

interface Props {
  company: Company
  fy: FiscalYear
  onNotify?: (msg: string) => void
}

const PERIOD_GROUPS: Array<{ label: string; codes: string[] }> = [
  { label: 'Annuel', codes: ['ANNUEL'] },
  { label: 'Trimestres', codes: ['T1', 'T2', 'T3', 'T4'] },
  {
    label: 'Mois',
    codes: ['M01', 'M02', 'M03', 'M04', 'M05', 'M06', 'M07', 'M08', 'M09', 'M10', 'M11', 'M12'],
  },
]

export const PeriodicTvaPanel: React.FC<Props> = ({ company, fy, onNotify }) => {
  const [periodCode, setPeriodCode] = useState<string>('ANNUEL')
  const [exigibilite, setExigibilite] = useState<'DEBITS' | 'ENCAISSEMENTS'>('DEBITS')
  const [data, setData] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [busyLock, setBusyLock] = useState(false)
  const [busyOd, setBusyOd] = useState(false)
  const [roundToEuro, setRoundToEuro] = useState(false)
  const [err, setErr] = useState('')

  const load = async (p = periodCode, ex = exigibilite) => {
    setLoading(true)
    setErr('')
    try {
      const res = await api.getPeriodicTva(company.id, fy.id, p, ex)
      setData(res)
    } catch (e: any) {
      setErr(e.message || 'Erreur lors du calcul périodique de TVA.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load(periodCode, exigibilite)
  }, [company.id, fy.id, periodCode, exigibilite])

  const handleLock = async () => {
    setBusyLock(true)
    setErr('')
    try {
      const res = await api.lockTvaPeriod(company.id, {
        fiscal_year_id: fy.id,
        period_code: periodCode,
        exigibilite,
      })
      onNotify?.(res.message || `Période ${periodCode} verrouillée ✓`)
      await load(periodCode, exigibilite)
    } catch (e: any) {
      setErr(e.message || 'Impossible de verrouiller cette période.')
    } finally {
      setBusyLock(false)
    }
  }

  const handleUnlock = async (lockId: number, code: string) => {
    setBusyLock(true)
    setErr('')
    try {
      await api.unlockTvaPeriod(company.id, lockId)
      onNotify?.(`Période TVA ${code} déverrouillée ✓`)
      await load(periodCode, exigibilite)
    } catch (e: any) {
      setErr(e.message || 'Impossible de déverrouiller cette période.')
    } finally {
      setBusyLock(false)
    }
  }

  const handleGeneratePeriodOd = async () => {
    setBusyOd(true)
    setErr('')
    try {
      const res = await api.generateTvaOd(company.id, {
        fiscal_year_id: fy.id,
        mode: 'CA3',
        period_code: periodCode,
        period_label: data?.period_label,
        od_date: data?.end_date,
        round_to_euro: roundToEuro,
      })
      onNotify?.(`OD TVA ${res.ecriture_num} générée pour ${periodCode}${roundToEuro ? ' (arrondi DGFiP €)' : ''} ✓`)
      await load(periodCode, exigibilite)
    } catch (e: any) {
      setErr(e.message || `Impossible de générer l’OD CA3 pour ${periodCode}.`)
    } finally {
      setBusyOd(false)
    }
  }

  const periodGroups = PERIOD_GROUPS.map((g) =>
    g.label === 'Trimestres'
      ? { ...g, codes: [...g.codes, ...tvaPeriods(fy).map((p) => p.code).filter((c) => /^\d{4}-T/.test(c))] }
      : g
  )
  const totals = data?.totals || {}
  const locks: any[] = data?.locks || []
  const byRate: any[] = data?.by_rate || []
  const enc411 = data?.cadrage_encaissements_411
  const ecart = Number(totals.ecart_collectee || 0)
  const isOk = Math.abs(ecart) < 1.0

  return (
    <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 shadow-xs">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <Calendar className="w-4 h-4 text-pistache-600" />
            <h2 className="text-sm font-bold text-[#14291a] dark:text-white">
              Cadrage TVA Périodique (CA3 Mensuelle / Trimestrielle / CA12) & Verrouillage
            </h2>
            {data?.is_locked ? (
              <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-[#14291a] text-pistache-300 text-[11px] font-bold">
                <Lock className="w-3 h-3" /> Période verrouillée
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-[#eef3e8] dark:bg-forest-800 text-[#445949] dark:text-slate-300 text-[11px] font-semibold">
                <Unlock className="w-3 h-3" /> Ouverte
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          {/* Exigibilité toggle */}
          <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
            {(['DEBITS', 'ENCAISSEMENTS'] as const).map((ex) => (
              <button
                key={ex}
                type="button"
                onClick={() => setExigibilite(ex)}
                className={`px-2.5 py-1 rounded-lg text-[11px] font-bold cursor-pointer transition ${
                  exigibilite === ex
                    ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                    : 'text-[#5c7361] hover:text-[#14291a]'
                }`}
              >
                {ex === 'DEBITS' ? 'Débits' : 'Encaissements'}
              </button>
            ))}
          </div>

          <label className="inline-flex items-center gap-1.5 px-2 py-1 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-[11px] font-medium cursor-pointer">
            <input
              type="checkbox"
              checked={roundToEuro}
              onChange={(e) => setRoundToEuro(e.target.checked)}
              className="accent-pistache-600"
            />
            Arrondi DGFiP €
          </label>

          <button
            type="button"
            disabled={busyOd || !data || data?.is_locked}
            onClick={handleGeneratePeriodOd}
            title="Génère l’OD de liquidation CA3 pour la période sélectionnée"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-pistache-400 bg-pistache-50 hover:bg-pistache-100 text-pistache-950 font-bold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {busyOd ? 'OD...' : `OD CA3 ${periodCode}`}
          </button>

          <button
            type="button"
            onClick={() => load()}
            className="p-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 hover:bg-[#f5f8f1] dark:hover:bg-forest-800 cursor-pointer"
            title="Actualiser"
          >
            <RefreshCw className={`w-3.5 h-3.5 text-[#445949] ${loading ? 'animate-spin' : ''}`} />
          </button>

          {data?.is_locked && data.active_lock ? (
            <button
              type="button"
              disabled={busyLock}
              onClick={() => handleUnlock(data.active_lock.id, data.active_lock.period_code)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-amber-400 bg-amber-50 hover:bg-amber-100 text-amber-950 font-bold cursor-pointer disabled:opacity-50"
            >
              <Unlock className="w-3.5 h-3.5" />
              Déverrouiller {periodCode}
            </button>
          ) : (
            <button
              type="button"
              disabled={busyLock || !data || !mayValidate()}
              onClick={handleLock}
              title={!mayValidate() ? "Votre compte n'a pas ce droit : demandez-le à l'expert-comptable" : "Empêche toute saisie, modification ou suppression rétroactive sur cette période TVA"}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95 disabled:opacity-50"
            >
              <Lock className="w-3.5 h-3.5" />
              Verrouiller {periodCode}
            </button>
          )}
        </div>
      </div>

      {/* Period selector pills */}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {periodGroups.map((grp) => (
          <div key={grp.label} className="flex flex-wrap items-center gap-1">
            <span className="text-[10px] font-bold uppercase text-[#7a8f7e] mr-1">{grp.label}</span>
            {grp.codes.map((code) => {
              const isLockedCode = locks.some((l) => l.period_code === code)
              const active = periodCode === code
              return (
                <button
                  key={code}
                  type="button"
                  onClick={() => setPeriodCode(code)}
                  className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] font-bold cursor-pointer transition border ${
                    active
                      ? 'bg-pistache-600 text-white border-pistache-600'
                      : isLockedCode
                        ? 'bg-[#14291a]/10 dark:bg-pistache-500/15 text-[#14291a] dark:text-pistache-300 border-[#14291a]/25'
                        : 'bg-[#fafbf8] dark:bg-forest-950 text-[#445949] dark:text-slate-300 border-[#dce6d2] dark:border-forest-700 hover:border-pistache-400'
                  }`}
                >
                  {isLockedCode && <Lock className="w-2.5 h-2.5" />}
                  {code}
                </button>
              )
            })}
          </div>
        ))}
      </div>

      {err && (
        <div className="p-2.5 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-xs text-red-800 dark:text-red-200">
          {err}
        </div>
      )}

      {(data?.warnings || []).map((w: string) => (
        <div key={w} className="p-3 rounded-xl bg-amber-50 dark:bg-amber-500/10 border border-amber-300 text-xs text-amber-900 dark:text-amber-200">
          {w}
        </div>
      ))}

      {exigibilite === 'ENCAISSEMENTS' && (Number(data?.excluded_unpaid_ca || 0) > 0 || enc411) && (
        <div className="p-2.5 rounded-xl bg-sky-50 dark:bg-sky-950/30 border border-sky-200 dark:border-sky-800 text-xs text-sky-900 dark:text-sky-200 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 shrink-0" />
            <span>
              Mode <strong>TVA sur les encaissements (CGI art. 269-2-c)</strong> : exigible selon la date de règlement
              {Number(data?.excluded_unpaid_ca || 0) > 0 && (
                <>
                  {' '}• <strong className="num">{fmtEur(data.excluded_unpaid_ca)}</strong> de CA HT non encore encaissé sur la période exclu
                </>
              )}
              .
            </span>
          </div>
          {enc411 && (
            <span className="num text-[11px] font-semibold">
              Cadrage 411 TTC : Début {fmtEur(enc411.solde_411_debut)} + Ventes {fmtEur(enc411.ventes_ttc_periode)} − Fin {fmtEur(enc411.solde_411_fin)} = Encaissé {fmtEur(enc411.encaissements_ttc_theoriques)}
            </span>
          )}
        </div>
      )}

      {data && (
        <>
          {/* KPI Cards */}
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 text-xs">
            <div className="p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700">
              <div className="text-[11px] text-[#5c7361]">CA HT Période</div>
              <div className="num text-base font-extrabold text-[#14291a] dark:text-white mt-0.5">
                {fmtEur(totals.ca_ht)}
              </div>
              <div className="text-[10px] text-[#5c7361] num">TVA théo : {fmtEur(totals.tva_theorique)}</div>
            </div>
            <div className="p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700">
              <div className="text-[11px] text-[#5c7361]">
                {Array.isArray(data?.collected_account_nums) && data.collected_account_nums.length > 0
                  ? `TVA Collectée (${data.collected_account_nums.join(', ')})`
                  : 'TVA Collectée'}
              </div>
              <div className="num text-base font-extrabold text-pistache-700 dark:text-pistache-400 mt-0.5">
                {fmtEur(totals.tva_brute_totale ?? totals.tva_collectee)}
              </div>
              <div className={`text-[10px] num font-bold ${isOk ? 'text-pistache-700' : 'text-amber-700'}`}>
                Écart : {ecart >= 0 ? '+' : ''}
                {fmtEur(ecart)}
                {Number(totals.tva_intracom_due_4452 || 0) !== 0 && ` • UE ${fmtEur(totals.tva_intracom_due_4452)}`}
              </div>
            </div>
            <div className="p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700">
              <div className="text-[11px] text-[#5c7361]">TVA Déductible</div>
              <div className="num text-base font-extrabold text-[#14291a] dark:text-white mt-0.5">
                {fmtEur(totals.tva_deductible_totale)}
              </div>
              <div className="text-[10px] text-[#5c7361] num">
                ABS {fmtEur(totals.tva_deductible_abs)} • Immo {fmtEur(totals.tva_deductible_immo)}
              </div>
            </div>
            <div className="p-3 rounded-xl bg-pistache-50/70 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-500/40">
              <div className="text-[11px] text-[#5c7361]">
                {Number(totals.credit_tva_degage || 0) > 0 ? 'Crédit TVA dégagé' : 'TVA Nette à payer'}
              </div>
              <div className="num text-base font-extrabold text-[#14291a] dark:text-white mt-0.5">
                {Number(totals.credit_tva_degage || 0) > 0
                  ? fmtEur(totals.credit_tva_degage)
                  : fmtEur(totals.tva_nette_a_payer)}
              </div>
              <div className="text-[10px] text-[#5c7361] num">
                Arrondi DGFiP : {Number(totals.credit_tva_degage || 0) > 0
                  ? `${totals.credit_tva_arrondi_euro ?? 0} €`
                  : `${totals.tva_nette_a_payer_arrondie_euro ?? 0} €`} • Déclaré 4455 : {fmtEur(totals.tva_deja_declaree_4455)}
              </div>
            </div>
            <div className="p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700 flex flex-col justify-between">
              <div className="text-[11px] text-[#5c7361]">Contrôle période</div>
              <div className="flex items-center gap-1.5 mt-1">
                {isOk ? (
                  <>
                    <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0" />
                    <span className="font-bold text-pistache-800 dark:text-pistache-300">Cadré ✓</span>
                  </>
                ) : (
                  <>
                    <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
                    <span className="font-bold text-amber-800 dark:text-amber-300">Écart à vérifier</span>
                  </>
                )}
              </div>
              <div className="text-[10px] text-[#7a8f7e]">
                {locks.length} période(s) verrouillée(s)
              </div>
            </div>
          </div>

          {/* Compact rate breakdown table */}
          {byRate.length > 0 && (
            <div className="overflow-x-auto rounded-xl border border-[#eef3e8] dark:border-forest-800">
              <table className="w-full text-xs">
                <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                  <tr>
                    <th className="px-3 py-2 text-left">Taux</th>
                    <th className="px-3 py-2 text-right">Base HT</th>
                    <th className="px-3 py-2 text-right">TVA Théorique</th>
                    <th className="px-3 py-2 text-right">TVA Comptabilisée</th>
                    <th className="px-3 py-2 text-right">Écart</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {byRate.map((r) => (
                    <tr key={r.rate}>
                      <td className="px-3 py-1.5 font-semibold text-[#14291a] dark:text-white">
                        <span className="num px-1.5 py-0.5 rounded bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 mr-2">
                          {formatTvaRate(Number(r.rate))}
                        </span>
                        <span className="text-[#5c7361] font-normal">{r.label}</span>
                      </td>
                      <td className="px-3 py-1.5 text-right num">{fmtEur(r.base_ht)}</td>
                      <td className="px-3 py-1.5 text-right num">{fmtEur(r.tva_theorique)}</td>
                      <td className="px-3 py-1.5 text-right num font-semibold">{fmtEur(r.tva_comptabilisee)}</td>
                      <td
                        className={`px-3 py-1.5 text-right num font-bold ${
                          Math.abs(r.ecart || 0) <= 1 ? 'text-pistache-700' : 'text-amber-700'
                        }`}
                      >
                        {r.ecart >= 0 ? '+' : ''}
                        {fmtEur(r.ecart)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* Locked periods register */}
          {locks.length > 0 && (
            <div className="pt-1">
              <div className="text-[11px] font-bold uppercase tracking-wider text-[#5c7361] mb-2">
                Périodes TVA verrouillées ({locks.length}) — Saisie rétroactive bloquée
              </div>
              <div className="flex flex-wrap gap-2">
                {locks.map((lk) => (
                  <div
                    key={lk.id}
                    className="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl bg-[#f4f8ef] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-xs"
                  >
                    <Lock className="w-3.5 h-3.5 text-[#14291a] dark:text-pistache-300" />
                    <span className="font-bold num text-[#14291a] dark:text-white">{lk.period_code}</span>
                    <span className="text-[11px] text-[#5c7361]">
                      ({lk.exigibilite} • Net {fmtEur(lk.tva_nette)})
                    </span>
                    <button
                      type="button"
                      disabled={busyLock}
                      onClick={() => handleUnlock(lk.id, lk.period_code)}
                      className="text-[11px] font-bold text-amber-800 hover:underline cursor-pointer"
                    >
                      Déverrouiller
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  )
}
