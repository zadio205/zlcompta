import React, { useEffect, useState } from 'react'
import { api, fmtEur } from '../../api/client'
import type { TimeReport, TimeTotals } from '../../types'
import { fmtDuration } from '../../utils/duration'
import { card, errorBox, input, isoDay, label } from './common'

const pct = (part: number, whole: number) => (whole ? `${Math.round((part / whole) * 100)} %` : '—')

const Totals: React.FC<{ title: string; first: string; rows: (TimeTotals & { key: number | string; label: string })[]; share: 'client' | 'total'; total: number }> = ({
  title,
  first,
  rows,
  share,
  total,
}) => (
  <div className={`${card} p-4`}>
    <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-2">{title}</h3>
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="border-b border-[#e6ece0] dark:border-forest-800 text-[#5c7361] dark:text-slate-400">
            <th className="text-left py-2">{first}</th>
            <th className="text-right py-2">Temps</th>
            <th className="text-right py-2">{share === 'client' ? 'Part facturable' : 'Part du total'}</th>
            <th className="text-right py-2">Valeur</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
          {rows.map((r) => (
            <tr key={r.key}>
              <td className="py-2 font-medium">{r.label}</td>
              <td className="py-2 text-right whitespace-nowrap">{fmtDuration(r.minutes)}</td>
              <td className="py-2 text-right">{share === 'client' ? pct(r.billable_minutes, r.minutes) : pct(r.minutes, total)}</td>
              <td className="py-2 text-right font-mono whitespace-nowrap">{fmtEur(r.value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  </div>
)

export const SuiviTemps: React.FC<{ onOpenSettings: () => void }> = ({ onOpenSettings }) => {
  const now = new Date()
  const [from, setFrom] = useState(isoDay(new Date(now.getFullYear(), now.getMonth(), 1)))
  const [to, setTo] = useState(isoDay(new Date(now.getFullYear(), now.getMonth() + 1, 0)))
  const [report, setReport] = useState<TimeReport | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!from || !to) return
    let current = true
    api
      .getTimeReport(from, to)
      .then((r) => {
        if (!current) return
        setReport(r)
        setError('')
      })
      .catch((e) => current && setError(e.message))
    return () => {
      current = false
    }
  }, [from, to])

  const period = (start: Date, end: Date) => () => {
    setFrom(isoDay(start))
    setTo(isoDay(end))
  }
  const y = now.getFullYear()
  const m = now.getMonth()
  const shortcuts: [string, () => void][] = [
    ['Ce mois', period(new Date(y, m, 1), new Date(y, m + 1, 0))],
    ['Mois dernier', period(new Date(y, m - 1, 1), new Date(y, m, 0))],
    ['Cette année', period(new Date(y, 0, 1), new Date(y, 11, 31))],
  ]

  return (
    <div className="space-y-4">
      <div className={`${card} p-4 flex flex-wrap items-end gap-3`}>
        <div>
          <label htmlFor="suivi-du" className={label}>Du</label>
          <input id="suivi-du" type="date" className={input} value={from} onChange={(e) => setFrom(e.target.value)} />
        </div>
        <div>
          <label htmlFor="suivi-au" className={label}>Au</label>
          <input id="suivi-au" type="date" className={input} value={to} onChange={(e) => setTo(e.target.value)} />
        </div>
        <div className="flex flex-wrap gap-3 pb-2">
          {shortcuts.map(([name, apply]) => (
            <button key={name} type="button" onClick={apply} className="text-xs font-semibold text-pistache-800 dark:text-pistache-300 hover:underline cursor-pointer">
              {name}
            </button>
          ))}
        </div>
      </div>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {!report ? null : (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            {[
              ['Temps total', fmtDuration(report.total.minutes), `dont ${fmtDuration(report.internal.minutes)} interne`],
              ['Temps facturable', fmtDuration(report.total.billable_minutes), `${pct(report.total.billable_minutes, report.total.minutes)} du total`],
              ['Valeur du temps client', fmtEur(report.total.value - report.internal.value), 'au taux horaire de chacun'],
              report.cabinet_dossier_id
                ? ['Honoraires facturés HT', fmtEur(report.total.fees), 'factures moins avoirs de la période']
                : ['Honoraires prévus HT', fmtEur(report.total.fees), 'fiches clients, au prorata de la période'],
            ].map(([name, value, sub]) => (
              <div key={name} className={`${card} p-4`}>
                <div className="text-[11px] text-[#5c7361] dark:text-slate-400">{name}</div>
                <div className="text-lg font-bold text-[#14291a] dark:text-white mt-1">{value}</div>
                <div className="text-[11px] text-[#5c7361] dark:text-slate-400">{sub}</div>
              </div>
            ))}
          </div>
          {!report.cabinet_dossier_id && (
            <p className="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 text-xs text-amber-900 dark:text-amber-200">
              Les honoraires viennent des fiches clients. Pour prendre ceux réellement facturés, indiquez le dossier où le cabinet facture ses clients.{' '}
              <button type="button" onClick={onOpenSettings} className="font-semibold underline cursor-pointer">
                Ouvrir les réglages
              </button>
            </p>
          )}
          <div className={`${card} p-4`}>
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-2">Rentabilité par dossier</h3>
            {!report.by_dossier.length ? (
              <p className="text-xs text-[#5c7361] dark:text-slate-400 py-2">Ni temps ni honoraires sur cette période.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-[#e6ece0] dark:border-forest-800 text-[#5c7361] dark:text-slate-400">
                      <th className="text-left py-2">Dossier</th>
                      <th className="text-right py-2 pl-3">Temps</th>
                      <th className="hidden sm:table-cell text-right py-2 pl-3">Facturable</th>
                      <th className="text-right py-2 pl-3">Valeur</th>
                      <th className="text-right py-2 pl-3">Honoraires</th>
                      <th className="text-right py-2 pl-3">Marge</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {report.by_dossier.map((r) => (
                      <tr key={r.company_id}>
                        <td className="py-2 font-medium">{r.company_name}</td>
                        <td className="py-2 pl-3 text-right whitespace-nowrap">{fmtDuration(r.minutes)}</td>
                        <td className="hidden sm:table-cell py-2 pl-3 text-right whitespace-nowrap">{fmtDuration(r.billable_minutes)}</td>
                        <td className="py-2 pl-3 text-right font-mono whitespace-nowrap">{fmtEur(r.value)}</td>
                        <td className="py-2 pl-3 text-right font-mono whitespace-nowrap">{r.fees ? fmtEur(r.fees) : '—'}</td>
                        <td className={`py-2 pl-3 text-right font-semibold whitespace-nowrap ${(r.margin_pct ?? 0) < 0 ? 'text-red-600 dark:text-red-400' : 'text-pistache-800 dark:text-pistache-300'}`}>
                          {r.margin_pct == null ? '—' : `${r.margin_pct.toLocaleString('fr-FR')} %`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          {report.total.minutes > 0 && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <Totals title="Par personne" first="Personne" rows={report.by_user} share="client" total={report.total.minutes} />
              <Totals title="Par mission" first="Mission" rows={report.by_mission} share="total" total={report.total.minutes} />
            </div>
          )}
        </>
      )}
    </div>
  )
}
