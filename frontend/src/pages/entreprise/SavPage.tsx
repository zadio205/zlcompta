import React, { useEffect, useState } from 'react'
import { Plus } from 'lucide-react'
import { api } from '../../api/client'
import { ClaimModal } from '../../components/entreprise/FollowUpModals'
import { card, Empty, field, frDate, muted, PageTitle, primary, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'

const STATES = [['ouverte', 'Ouverte'], ['en_cours', 'En cours'], ['resolue', 'Résolue']] as const
const URGENCY: Record<string, string> = { faible: 'Urgence faible', moyenne: 'Urgence moyenne', haute: 'Urgence haute' }
const isOpen = (c: any) => c.statut === 'ouverte' || c.statut === 'en_cours'

export const SavPage: React.FC<{ company: Company }> = ({ company }) => {
  const [claims, setClaims] = useState<any[] | null>(null)
  const [creating, setCreating] = useState(false)
  const [all, setAll] = useState(false)
  const { run, notices, setError } = useAction()
  const load = () => api.getCrmActivities(company.id).then((r) => setClaims(r.reclamations)).catch((e) => setError(e.message))
  useEffect(() => { load() }, [company.id])
  const open = (claims || []).filter(isOpen)
  const shown = all ? claims || [] : open

  return (
    <div className="space-y-4 text-xs">
      <PageTitle title="Service après-vente" text="Les problèmes signalés par vos clients, jusqu’à leur résolution.">
        <button type="button" onClick={() => setCreating(true)} className={primary}><Plus className="w-3.5 h-3.5" /> Nouvelle demande</button>
      </PageTitle>
      {notices}
      <label className="flex items-center gap-2"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Voir aussi les demandes résolues</label>
      {claims && open.length === 0 && <div className={card}><Empty>Aucune demande en cours.</Empty></div>}
      <ul className="space-y-3">
        {shown.map((c) => (
          <li key={c.id} className={`${card} p-4 flex flex-wrap items-start justify-between gap-3`}>
            <div className="min-w-0 flex-1">
              <div className="font-semibold text-sm">{c.objet}</div>
              <div className={c.gravite === 'haute' && isOpen(c) ? 'text-red-700 dark:text-red-300' : muted}>{[c.client_name, URGENCY[c.gravite], c.created_at && `signalé le ${frDate(c.created_at)}`, c.resolue_le && `résolu le ${frDate(c.resolue_le)}`].filter(Boolean).join(' · ')}</div>
              {c.description && <p className="mt-1.5 whitespace-pre-wrap">{c.description}</p>}
            </div>
            <select aria-label={`État de « ${c.objet} »`} value={c.statut === 'close' ? 'resolue' : c.statut} onChange={(e) => { const statut = e.target.value; run(async () => { await api.patchCrmReclamation(company.id, c.id, { statut }); await load(); return `« ${c.objet} » : ${STATES.find(([v]) => v === statut)?.[1].toLowerCase()}.` }) }} className={`${field} max-w-36`}>
              {STATES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </li>
        ))}
      </ul>
      {creating && <ClaimModal companyId={company.id} onClose={() => setCreating(false)} onSaved={(m) => { setCreating(false); run(async () => { await load(); return m }) }} />}
    </div>
  )
}
