import React, { useEffect, useState } from 'react'
import { CalendarPlus, Plus, Trash2 } from 'lucide-react'
import { api } from '../../api/client'
import { AgendaEvent, crm } from '../../api/entreprise'
import { ExchangeModal, TaskModal } from '../../components/entreprise/FollowUpModals'
import { card, Empty, frDate, muted, PageTitle, primary, secondary, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'
import { addDays, todayIso } from '../../utils/fiscalYear'

const KINDS: Record<AgendaEvent['kind'], string> = { TACHE: 'Tâche', RENDEZ_VOUS: 'Rendez-vous', DEVIS: 'Devis', FACTURE: 'Facture', ACHAT: 'Achat' }

const longDay = (iso: string) => {
  const text = new Date(`${iso}T12:00:00`).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' })
  return text[0].toUpperCase() + text.slice(1)
}

export const AgendaPage: React.FC<{ company: Company }> = ({ company }) => {
  const [tasks, setTasks] = useState<any[] | null>(null)
  const [events, setEvents] = useState<AgendaEvent[]>([])
  const [modal, setModal] = useState<'task' | 'meeting' | null>(null)
  const [showDone, setShowDone] = useState(false)
  const { run, notices, setError } = useAction()
  const today = todayIso()

  const load = () =>
    Promise.all([api.getCrmActivities(company.id), crm.agenda(company.id, today, addDays(today, 30))])
      .then(([all, next]) => { setTasks(all.tasks); setEvents(next) })
      .catch((e) => setError(e.message))
  useEffect(() => { load() }, [company.id])

  const saved = (message: string) => { setModal(null); run(async () => { await load(); return message }) }
  const open = (tasks || []).filter((t) => !t.fait)
  const shown = showDone ? tasks || [] : open
  const days = [...new Set(events.map((e) => e.date))]

  return (
    <div className="space-y-4 text-xs">
      <PageTitle title="Agenda et tâches" text="Ce qui est à faire, et les trente prochains jours : rendez-vous, fins de validité des devis, échéances des factures et des achats.">
        <button type="button" onClick={() => setModal('meeting')} className={secondary}><CalendarPlus className="w-3.5 h-3.5" /> Nouveau rendez-vous</button>
        <button type="button" onClick={() => setModal('task')} className={primary}><Plus className="w-3.5 h-3.5" /> Nouvelle tâche</button>
      </PageTitle>
      {notices}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 items-start">
        <section className={`${card} p-4 min-w-0`}>
          <div className="flex items-center justify-between gap-2 mb-2">
            <h2 className="text-sm font-bold">Tâches</h2>
            <label className="flex items-center gap-2"><input type="checkbox" checked={showDone} onChange={(e) => setShowDone(e.target.checked)} /> Voir celles faites</label>
          </div>
          {tasks && open.length === 0 && <Empty>Aucune tâche en attente.</Empty>}
          <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {shown.map((t) => {
              const late = !t.fait && t.echeance && t.echeance < today
              return (
                <li key={t.id} className="py-2.5 flex items-start gap-2.5">
                  <input type="checkbox" aria-label={t.titre} checked={t.fait} onChange={() => run(async () => { await api.patchCrmTask(company.id, t.id, { fait: !t.fait }); await load(); return t.fait ? 'Tâche remise à faire.' : 'Tâche faite.' })} className="mt-0.5 cursor-pointer" />
                  <div className="flex-1 min-w-0">
                    <div className={t.fait ? `line-through ${muted}` : 'font-semibold'}>{t.titre}{t.priorite === 'haute' && !t.fait && <span className="ml-1.5 font-normal text-red-700 dark:text-red-300">Priorité haute</span>}</div>
                    <div className={late ? 'text-red-700 dark:text-red-300' : muted}>
                      {[t.echeance && `${late ? 'En retard, prévue le' : 'Pour le'} ${frDate(t.echeance)}`, t.target_name !== '—' && t.target_name].filter(Boolean).join(' · ')}
                    </div>
                  </div>
                  <button type="button" aria-label={`Supprimer la tâche ${t.titre}`} onClick={() => window.confirm(`Supprimer « ${t.titre} » ?`) && run(async () => { await crm.deleteTask(company.id, t.id); await load(); return 'Tâche supprimée.' })} className={`p-1 cursor-pointer ${muted}`}><Trash2 className="w-3.5 h-3.5" /></button>
                </li>
              )
            })}
          </ul>
        </section>

        <section className={`${card} p-4 min-w-0`}>
          <h2 className="text-sm font-bold mb-2">Les 30 prochains jours</h2>
          {tasks && days.length === 0 && <Empty>Rien de prévu.</Empty>}
          {days.map((day) => (
            <div key={day} className="py-2">
              <h3 className="font-semibold">{day === today ? 'Aujourd’hui' : longDay(day)}</h3>
              <ul className="mt-1 space-y-1">
                {events.filter((e) => e.date === day).map((e) => (
                  <li key={`${e.kind}-${e.id}`} className="flex gap-2">
                    <span className={`w-24 shrink-0 ${muted}`}>{e.time || KINDS[e.kind]}</span>
                    <span className="min-w-0">{e.title}{e.customer && <span className={muted}> · {e.customer}</span>}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </section>
      </div>
      {modal === 'task' && <TaskModal companyId={company.id} onClose={() => setModal(null)} onSaved={saved} />}
      {modal === 'meeting' && <ExchangeModal companyId={company.id} kind="rendez_vous" onClose={() => setModal(null)} onSaved={saved} />}
    </div>
  )
}
