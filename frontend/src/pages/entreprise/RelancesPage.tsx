import React, { useEffect, useState } from 'react'
import { Check, Copy, Mail } from 'lucide-react'
import { fmtEur } from '../../api/client'
import { crm, Reminder } from '../../api/entreprise'
import { card, Empty, Field, field, frDate, muted, PageTitle, plural, primary, secondary, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'

const LEVELS: Record<number, string> = { 1: 'Rappel courtois', 2: 'Relance ferme', 3: 'Mise en demeure' }

const Card: React.FC<{ companyId: number; reminder: Reminder; onNoted: () => Promise<unknown> }> = ({ companyId, reminder: r, onNoted }) => {
  const [message, setMessage] = useState(r.message)
  const { busy, run, notices } = useAction()
  return (
    <article aria-label={`Facture ${r.doc_number}`} className={`${card} p-4 space-y-3`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold">{r.customer}</h2>
          <p className={muted}><span className="num">{r.doc_number}</span>, à régler le {frDate(r.due_date)}</p>
        </div>
        <div className="text-right">
          <div className="text-sm font-bold num">{fmtEur(r.amount_ttc)} TTC</div>
          <div className="text-red-700 dark:text-red-300 font-semibold">{plural(r.days_late, 'jour')} de retard</div>
        </div>
      </div>
      <p className={muted}>{r.reminder_count ? `${plural(r.reminder_count, 'relance')}, la dernière le ${r.last_reminder_on ? frDate(r.last_reminder_on) : '—'}` : 'Jamais relancée'}</p>
      {notices}
      <Field label="Message">{(id) => <textarea id={id} rows={9} value={message} onChange={(e) => setMessage(e.target.value)} className={field} />}</Field>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold">{LEVELS[r.level]}</span>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => run(async () => { await navigator.clipboard.writeText(message); return 'Message copié.' })} className={secondary}><Copy className="w-3.5 h-3.5" /> Copier</button>
          <a href={`mailto:${r.email}?subject=${encodeURIComponent(r.subject)}&body=${encodeURIComponent(message)}`} className={secondary}><Mail className="w-3.5 h-3.5" /> Ouvrir dans ma messagerie</a>
          <button type="button" disabled={busy || !message.trim()} onClick={() => run(async () => { await crm.noteReminder(companyId, r.id, message); await onNoted() })} className={primary}><Check className="w-3.5 h-3.5" /> Noter comme envoyée</button>
        </div>
      </div>
    </article>
  )
}

export const RelancesPage: React.FC<{ company: Company }> = ({ company }) => {
  const [reminders, setReminders] = useState<Reminder[] | null>(null)
  const { notices, setError } = useAction()
  const load = () => crm.reminders(company.id).then(setReminders).catch((e) => setError(e.message))
  useEffect(() => { load() }, [company.id])
  const total = (reminders || []).reduce((sum, r) => sum + r.amount_ttc, 0)
  return (
    <div className="space-y-4 text-xs">
      <PageTitle title="Relances" text="Les factures échues et non réglées, avec un message prêt à partir. ZLCompta n’envoie rien : envoyez-le vous-même, puis notez-le ici." />
      {notices}
      {reminders?.length === 0 && <div className={card}><Empty>Aucune facture en retard.</Empty></div>}
      {!!reminders?.length && <p className="font-semibold">{plural(reminders.length, 'facture')} en retard, pour {fmtEur(total)} TTC. Une facture marquée « Payée » dans « Devis et factures » disparaît de cette liste.</p>}
      {/* La relance suivante est plus ferme : la carte repart de son nouveau message */}
      {reminders?.map((r) => <Card key={`${r.id}-${r.reminder_count}`} companyId={company.id} reminder={r} onNoted={load} />)}
    </div>
  )
}
