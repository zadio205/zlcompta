import React, { useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { fmtEur } from '../../api/client'
import { crm, SalesDashboard } from '../../api/entreprise'
import { card, Empty, muted, PageTitle, plural, useAction } from '../../components/entreprise/ui'
import { Company, PageId } from '../../types'

const ROUND = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 })
const monthName = (month: string, style: 'short' | 'long' = 'long') => new Date(`${month}-15T12:00:00`).toLocaleDateString('fr-FR', style === 'short' ? { month: 'short' } : { month: 'long', year: 'numeric' })

const MonthTooltip: React.FC<any> = ({ active, payload }) => {
  const row = payload?.[0]?.payload
  if (!active || !row) return null
  return (
    <div className="rounded-xl border border-[#e6ece0] dark:border-forest-700 bg-white dark:bg-forest-800 px-3 py-2 text-xs shadow-sm">
      <div className="font-semibold">{monthName(row.month)}</div>
      <div className="num mt-0.5">{fmtEur(row.ht)} HT</div>
    </div>
  )
}

const Tile: React.FC<{ label: string; value: string; detail: string; alert?: boolean; onClick: () => void }> = ({ label, value, detail, alert, onClick }) => (
  <button type="button" onClick={onClick} className={`${card} p-4 text-left cursor-pointer hover:border-pistache-400 min-w-0`}>
    <span className={`block ${muted}`}>{label}</span>
    <span className="block text-xl font-bold num mt-1 break-words">{value}</span>
    <span className={`block mt-0.5 ${alert ? 'font-semibold text-red-700 dark:text-red-300' : muted}`}>{detail}</span>
  </button>
)

export const AccueilPage: React.FC<{ company: Company; onNavigate: (p: PageId) => void }> = ({ company, onNavigate }) => {
  const [data, setData] = useState<SalesDashboard | null>(null)
  const { notices, setError } = useAction()
  useEffect(() => {
    crm.dashboard(company.id).then(setData).catch((e) => setError(e.message))
  }, [company.id])
  if (!data) return <>{notices}<Empty>Calcul du tableau de bord…</Empty></>

  const { sales, quotes, unpaid, purchases, deals, tasks, claims_open, accountant, e_invoicing } = data
  const todo: [string, PageId][] = []
  if (unpaid.late_count) todo.push([`${plural(unpaid.late_count, 'facture')} à relancer (${fmtEur(unpaid.late_ttc)})`, 'e_relances'])
  if (purchases.late_count) todo.push([`${plural(purchases.late_count, 'facture')} d’achat à payer en retard (${fmtEur(purchases.late_ttc)})`, 'e_achats'])
  if (e_invoicing.stopped) todo.push(['Facture électronique arrêtée : reliez de nouveau votre compte Super PDP', 'e_facture_electronique'])
  if (e_invoicing.to_fix) todo.push([`${plural(e_invoicing.to_fix, 'facture')} de vente refusée${e_invoicing.to_fix > 1 ? 's' : ''} ou non envoyée${e_invoicing.to_fix > 1 ? 's' : ''}`, 'e_facture_electronique'])
  if (e_invoicing.to_handle) todo.push([`${plural(e_invoicing.to_handle, 'facture')} reçue${e_invoicing.to_handle > 1 ? 's' : ''} à traiter`, 'e_facture_electronique'])
  if (accountant.stopped) todo.push(['Envoi au comptable arrêté : demandez un nouveau code à votre cabinet', 'e_comptable'])
  if (accountant.to_fix) todo.push([`${plural(accountant.to_fix, 'facture')} à revoir pour votre comptable`, 'e_comptable'])
  if (quotes.expired_count) todo.push([`${plural(quotes.expired_count, 'devis', 'devis')} sans réponse, validité dépassée`, 'e_ventes'])
  if (tasks.late) todo.push([`${plural(tasks.late, 'tâche')} en retard`, 'e_agenda'])
  if (tasks.today) todo.push([`${plural(tasks.today, 'tâche')} pour aujourd’hui`, 'e_agenda'])
  if (claims_open) todo.push([`${plural(claims_open, 'demande')} de service après-vente en cours`, 'e_sav'])

  return (
    <div className="space-y-4 text-xs">
      <PageTitle title="Tableau de bord" text={`Où en sont les ventes et les achats de ${company.name}.`} />
      {notices}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-5 gap-3">
        <Tile label="Chiffre d’affaires du mois" value={fmtEur(sales.month_ht)} detail={`${fmtEur(sales.year_ht)} HT depuis janvier`} onClick={() => onNavigate('e_ventes')} />
        <Tile label="Devis en attente" value={fmtEur(quotes.pending_ht)} detail={`${plural(quotes.pending_count, 'devis', 'devis')} à confirmer, HT`} onClick={() => onNavigate('e_affaires')} />
        <Tile label="Affaires en cours" value={fmtEur(deals.open_ht)} detail={`${fmtEur(deals.weighted_ht)} probables, HT`} onClick={() => onNavigate('e_affaires')} />
        <Tile label="À encaisser TTC" value={fmtEur(unpaid.ttc)} detail={unpaid.late_ttc ? `Dont ${fmtEur(unpaid.late_ttc)} en retard` : 'Aucun retard'} alert={unpaid.late_ttc > 0} onClick={() => onNavigate('e_relances')} />
        <Tile label="À payer TTC" value={fmtEur(purchases.ttc)} detail={purchases.late_ttc ? `Dont ${fmtEur(purchases.late_ttc)} en retard` : 'Aucun retard'} alert={purchases.late_ttc > 0} onClick={() => onNavigate('e_achats')} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-start">
        <div className="lg:col-span-2 space-y-4 min-w-0">
        <section className={`${card} p-4 min-w-0 [--ventes:#65a30d] dark:[--ventes:#72b010]`}>
          <h2 className="text-sm font-bold">Ventes HT des douze derniers mois</h2>
          <p className={`mb-3 ${muted}`}>Factures moins avoirs, à leur date d’émission.</p>
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.months} margin={{ top: 5, right: 0, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="currentColor" strokeOpacity={0.08} />
                <XAxis dataKey="month" tickFormatter={(m) => monthName(m, 'short')} axisLine={false} tickLine={false} tick={{ fontSize: 11, fill: 'currentColor', opacity: 0.7 }} />
                <YAxis tickFormatter={(v) => ROUND.format(v)} width={72} axisLine={false} tickLine={false} tick={{ fontSize: 11, fill: 'currentColor', opacity: 0.7 }} />
                <Tooltip cursor={{ fill: 'currentColor', opacity: 0.05 }} content={<MonthTooltip />} />
                <Bar dataKey="ht" fill="var(--ventes)" maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <details className="mt-2">
            <summary className={`cursor-pointer ${muted}`}>Voir les montants</summary>
            <table className="mt-2 w-full max-w-sm">
              <tbody>{data.months.map((m) => <tr key={m.month}><td className="py-0.5">{monthName(m.month)}</td><td className="py-0.5 text-right num">{fmtEur(m.ht)}</td></tr>)}</tbody>
            </table>
          </details>
        </section>

        <section className={`${card} p-4 min-w-0`}>
          <h2 className="text-sm font-bold">Meilleurs clients</h2>
          <p className={`mb-2 ${muted}`}>Ventes HT des douze derniers mois.</p>
          {data.best_clients.length === 0 && <Empty>Aucune vente sur la période.</Empty>}
          <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {data.best_clients.map((c) => <li key={c.id} className="py-2 flex justify-between gap-3"><span className="font-semibold min-w-0 break-words">{c.name}</span><span className="num whitespace-nowrap">{fmtEur(c.ht)}</span></li>)}
          </ul>
        </section>
        </div>
        <div className="space-y-4 min-w-0">
        <section className={`${card} p-4 min-w-0`}>
          <h2 className="text-sm font-bold mb-2">À faire</h2>
          {todo.length === 0 && <Empty>Rien en attente.</Empty>}
          <ul className="space-y-1">
            {todo.map(([text, page]) => <li key={text}><button type="button" onClick={() => onNavigate(page)} className="w-full text-left px-2.5 py-2 rounded-lg bg-[#f6f9f2] dark:bg-forest-800/60 hover:bg-pistache-100 dark:hover:bg-forest-800 cursor-pointer">{text}</button></li>)}
          </ul>
        </section>

        <section className={`${card} p-4 min-w-0`}>
          <h2 className="text-sm font-bold">Ventes à venir</h2>
          <p className={`mb-2 ${muted}`}>Montant probable des affaires en cours, HT, au mois où la décision est attendue.</p>
          {data.forecast.length === 0 && <Empty>Aucune affaire en cours.</Empty>}
          <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {data.forecast.map((f) => <li key={f.month ?? 'sans-date'} className="py-2 flex justify-between gap-3"><span>{f.month ? monthName(f.month) : 'Sans date'}</span><span className="num whitespace-nowrap">{fmtEur(f.weighted_ht)}</span></li>)}
          </ul>
        </section>
        </div>
      </div>
    </div>
  )
}
