import React, { useEffect, useState } from 'react'
import { Pause, Pencil, Play, Plus, Send, Trash2 } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, Subscription } from '../../types'
import { todayIso } from '../../utils/fiscalYear'
import { emptyLine, LineDraft, needsExemption, toDrafts, toLines } from '../../utils/invoiceLines'
import { vatRateFor } from '../../utils/tvaRates'
import { LineEditor } from './LineEditor'

const field = 'w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950'
const label = 'block font-semibold text-[#5c7361] mb-1'
const icon = 'p-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 cursor-pointer disabled:opacity-50'

const FREQUENCIES: Record<number, string> = { 1: 'Tous les mois', 3: 'Tous les trimestres', 6: 'Tous les six mois', 12: 'Tous les ans' }
const STATUSES: Record<string, string> = { ACTIF: 'Actif', SUSPENDU: 'Suspendu', TERMINE: 'Terminé' }
const day = (iso: string) => iso.split('-').reverse().join('/')

const invoices = (n: number) => `${n} facture${n > 1 ? 's' : ''}`

interface Draft {
  id?: number
  billed: boolean
  third_party_id: string
  label: string
  months: string
  start_date: string
  end_date: string
  tva_exemption_reason: string
  lines: LineDraft[]
}

interface Props {
  company: Company
  parties: any[]
  onDone: (message: string) => void
  onError: (message: string) => void
}

export const SubscriptionsTab: React.FC<Props> = ({ company, parties, onDone, onError }) => {
  const clients = parties.filter((p) => p.party_type === 'CLIENT')
  const rate = vatRateFor(company)
  const [subs, setSubs] = useState<Subscription[] | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [busy, setBusy] = useState(false)

  const load = () => api.listSubscriptions(company.id).then(setSubs).catch((e) => onError(e.message))
  useEffect(() => {
    setDraft(null)
    load()
  }, [company.id])

  const run = async (action: () => Promise<string>) => {
    if (busy) return
    setBusy(true)
    try {
      onDone(await action())
      await load()
    } catch (e: any) {
      onDone('') // efface le message de l'action précédente
      onError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const issue = async (ids?: number[]) => {
    let refused = ''
    await run(async () => {
      const r = await api.issueSubscriptions(company.id, ids)
      if (r.errors.length) refused = `${r.errors.length} abonnement(s) non facturé(s). ${r.errors.map((e) => `${e.label} : ${e.detail}`).join(' ')}`
      if (!r.invoices.length) return ''
      return `Émis : ${r.invoices.map((i) => i.doc_number).join(', ')}. Rien n'est transmis aux clients.`
    })
    if (refused) onError(refused)
  }

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    if (!draft) return
    run(async () => {
      await api.saveSubscription(
        company.id,
        {
          third_party_id: Number(draft.third_party_id),
          label: draft.label,
          months: Number(draft.months),
          start_date: draft.start_date,
          end_date: draft.end_date || null,
          tva_exemption_reason: draft.tva_exemption_reason,
          lines: toLines(draft.lines),
        },
        draft.id,
      )
      setDraft(null)
      return `Abonnement « ${draft.label} » enregistré ✓`
    })
  }

  if (!subs) return <div className="p-6 text-sm text-[#5c7361]">Chargement des abonnements…</div>
  const dueCount = subs.reduce((n, s) => n + s.due.length, 0)
  const dueTtc = subs.reduce((n, s) => n + s.due.length * s.amount_ttc, 0)

  return (
    <div className="space-y-4 text-xs">
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm font-bold">{dueCount ? `${invoices(dueCount)} à émettre, ${fmtEur(dueTtc)} TTC` : 'Aucune facture d’abonnement à émettre'}</p>
          <p className="text-[#5c7361] mt-0.5">Une période devient facturable le jour où elle commence. Les factures portent la date du jour.</p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={!clients.length}
            onClick={() => setDraft({ billed: false, third_party_id: String(clients[0].id), label: '', months: '1', start_date: todayIso(), end_date: '', tva_exemption_reason: '', lines: [emptyLine(rate)] })}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#dfe8d5] dark:border-forest-700 font-semibold cursor-pointer disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" /> Nouvel abonnement
          </button>
          {dueCount > 0 && (
            <button type="button" disabled={busy} onClick={() => issue()} className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer disabled:opacity-50">
              <Send className="w-3.5 h-3.5" /> {dueCount > 1 ? `Émettre les ${invoices(dueCount)}` : 'Émettre la facture'}
            </button>
          )}
        </div>
      </div>

      {draft && (
        <form onSubmit={save} className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
          <h3 className="text-sm font-bold">{draft.id ? 'Modifier l’abonnement' : 'Nouvel abonnement'}</h3>
          <div className="grid grid-cols-1 md:grid-cols-6 gap-2.5">
            <div>
              <label className={label} htmlFor="sub-party">Client</label>
              <select id="sub-party" value={draft.third_party_id} onChange={(e) => setDraft({ ...draft, third_party_id: e.target.value })} className={field}>
                {clients.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
            <div className="md:col-span-2">
              <label className={label} htmlFor="sub-label">Nom de l’abonnement</label>
              <input id="sub-label" required maxLength={200} value={draft.label} onChange={(e) => setDraft({ ...draft, label: e.target.value })} className={field} />
            </div>
            <div>
              <label className={label} htmlFor="sub-months">Fréquence</label>
              <select id="sub-months" disabled={draft.billed} value={draft.months} onChange={(e) => setDraft({ ...draft, months: e.target.value })} className={field}>
                {Object.entries(FREQUENCIES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </div>
            <div>
              <label className={label} htmlFor="sub-start">Première période</label>
              <input id="sub-start" type="date" required disabled={draft.billed} value={draft.start_date} onChange={(e) => setDraft({ ...draft, start_date: e.target.value })} className={`${field} num`} />
            </div>
            <div>
              <label className={label} htmlFor="sub-end">Fin (facultative)</label>
              <input id="sub-end" type="date" min={draft.start_date} value={draft.end_date} onChange={(e) => setDraft({ ...draft, end_date: e.target.value })} className={`${field} num`} />
            </div>
          </div>
          <LineEditor lines={draft.lines} onChange={(lines) => setDraft({ ...draft, lines })} defaultRate={rate} />
          {needsExemption(draft.lines, company.tva_regime) && (
            <div>
              <label className={label} htmlFor="sub-exemption">Motif de l’absence de TVA</label>
              <input id="sub-exemption" required maxLength={250} value={draft.tva_exemption_reason} onChange={(e) => setDraft({ ...draft, tva_exemption_reason: e.target.value })} className={field} />
            </div>
          )}
          <div className="flex items-center justify-end gap-2">
            {draft.billed && <span className="text-[#5c7361] mr-auto">Les changements valent pour les prochaines factures. Le début et la fréquence ne changent plus.</span>}
            <button type="button" onClick={() => setDraft(null)} className="px-3 py-2 rounded-xl border border-[#dfe8d5] dark:border-forest-700 cursor-pointer">Annuler</button>
            <button type="submit" disabled={busy} className="px-4 py-2 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer disabled:opacity-50">Enregistrer</button>
          </div>
        </form>
      )}

      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr className="bg-[#f6f9f2] dark:bg-forest-800 border-b border-[#e6ece0] dark:border-forest-700 text-[#5c7361]">
              <th className="text-left px-4 py-2.5">Abonnement</th>
              <th className="text-left px-3 py-2.5">Client</th>
              <th className="text-left px-3 py-2.5">Fréquence</th>
              <th className="text-right px-3 py-2.5">HT</th>
              <th className="text-right px-3 py-2.5">TTC</th>
              <th className="text-left px-3 py-2.5">Prochaine facture</th>
              <th className="text-left px-3 py-2.5">Statut</th>
              <th className="text-right px-4 py-2.5">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {subs.length === 0 && (
              <tr><td colSpan={8} className="px-4 py-6 text-center text-[#5c7361]">{clients.length ? 'Aucun abonnement. Créez-en un pour facturer un client à intervalle régulier.' : 'Créez d’abord un client dans l’onglet Fiches Tiers.'}</td></tr>
            )}
            {subs.map((s) => (
              <tr key={s.id}>
                <td className="px-4 py-2.5">
                  <div className="font-semibold">{s.label}</div>
                  {s.invoices.length > 0 && <div className="text-[11px] text-[#5c7361]">{invoices(s.invoices.length)}, dernière : <span className="num">{s.invoices[s.invoices.length - 1].doc_number}</span></div>}
                </td>
                <td className="px-3 py-2.5">{s.party_name}</td>
                <td className="px-3 py-2.5">{FREQUENCIES[s.months]}</td>
                <td className="px-3 py-2.5 text-right num whitespace-nowrap">{fmtEur(s.amount_ht)}</td>
                <td className="px-3 py-2.5 text-right num font-bold whitespace-nowrap">{fmtEur(s.amount_ttc)}</td>
                <td className="px-3 py-2.5 num">
                  {s.status !== 'ACTIF' ? '—' : s.due.length ? <span className="font-semibold text-amber-700">{s.due.length} à émettre, depuis le {day(s.due[0].start)}</span> : day(s.next_date)}
                </td>
                <td className="px-3 py-2.5"><span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${s.status === 'ACTIF' ? 'bg-pistache-100 text-pistache-800' : 'bg-[#eef3e8] text-[#5c7361]'}`}>{STATUSES[s.status]}</span></td>
                <td className="px-4 py-2.5">
                  <div className="flex justify-end gap-1.5">
                    {s.due.length > 0 && <button type="button" disabled={busy} title="Émettre" aria-label={`Émettre ${s.label}`} onClick={() => issue([s.id])} className={icon}><Send className="w-3.5 h-3.5" /></button>}
                    <button
                      type="button"
                      title="Modifier"
                      aria-label={`Modifier ${s.label}`}
                      onClick={() => setDraft({ id: s.id, billed: s.invoices.length > 0, third_party_id: String(s.third_party_id), label: s.label, months: String(s.months), start_date: s.start_date, end_date: s.end_date || '', tva_exemption_reason: s.tva_exemption_reason, lines: toDrafts(s.lines) })}
                      className={icon}
                    >
                      <Pencil className="w-3.5 h-3.5" />
                    </button>
                    {s.status === 'ACTIF' && <button type="button" disabled={busy} title="Suspendre" aria-label={`Suspendre ${s.label}`} onClick={() => run(async () => { await api.setSubscriptionSuspended(company.id, s.id, true); return `« ${s.label} » suspendu : rien ne sera facturé jusqu'à sa reprise.` })} className={icon}><Pause className="w-3.5 h-3.5" /></button>}
                    {s.status === 'SUSPENDU' && <button type="button" disabled={busy} title="Reprendre" aria-label={`Reprendre ${s.label}`} onClick={() => run(async () => { await api.setSubscriptionSuspended(company.id, s.id, false); return `« ${s.label} » repris. Les périodes commencées pendant la suspension ne sont pas facturées.` })} className={icon}><Play className="w-3.5 h-3.5" /></button>}
                    {s.invoices.length === 0 && <button type="button" disabled={busy} title="Supprimer" aria-label={`Supprimer ${s.label}`} onClick={() => run(async () => { await api.deleteSubscription(company.id, s.id); return `« ${s.label} » supprimé.` })} className={`${icon} text-red-700`}><Trash2 className="w-3.5 h-3.5" /></button>}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
