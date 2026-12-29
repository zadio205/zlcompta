import React, { useEffect, useState } from 'react'
import { api } from '../../api/client'
import { Client, crm } from '../../api/entreprise'
import { todayIso } from '../../utils/fiscalYear'
import { Actions, Field, field, Modal, TextField, useAction } from './ui'

interface Props {
  companyId: number
  /** Client déjà choisi : la liste n'est pas proposée. */
  clientId?: number
  onClose: () => void
  onSaved: (message: string) => void
}

const ClientSelect: React.FC<{ companyId: number; value: string; onChange: (v: string) => void; required?: boolean }> = ({ companyId, value, onChange, required }) => {
  const [clients, setClients] = useState<Client[]>([])
  useEffect(() => {
    crm.clients(companyId).then(setClients).catch(() => setClients([]))
  }, [companyId])
  return (
    <Field label="Client">
      {(id) => (
        <select id={id} required={required} value={value} onChange={(e) => onChange(e.target.value)} className={field}>
          <option value="">{required ? 'Choisir un client' : 'Aucun'}</option>
          {clients.filter((c) => c.status !== 'ARCHIVE').map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      )}
    </Field>
  )
}

export const TaskModal: React.FC<Props> = ({ companyId, clientId, onClose, onSaved }) => {
  const { busy, run, notices } = useAction()
  const [f, setF] = useState({ title: '', due: todayIso(), priority: 'normale', client: clientId ? String(clientId) : '' })
  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      await api.createCrmTask(companyId, { titre: f.title.trim(), echeance: f.due || null, priorite: f.priority, third_party_id: Number(f.client) || null })
      onSaved('Tâche ajoutée.')
    })
  }
  return (
    <Modal title="Nouvelle tâche" onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        <TextField label="À faire" required maxLength={200} value={f.title} onChange={(title) => setF({ ...f, title })} />
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="Pour le" type="date" value={f.due} onChange={(due) => setF({ ...f, due })} />
          <Field label="Priorité">
            {(id) => (
              <select id={id} value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })} className={field}>
                <option value="basse">Basse</option>
                <option value="normale">Normale</option>
                <option value="haute">Haute</option>
              </select>
            )}
          </Field>
        </div>
        {!clientId && <ClientSelect companyId={companyId} value={f.client} onChange={(client) => setF({ ...f, client })} />}
        <Actions busy={busy} submit="Enregistrer" onCancel={onClose} />
      </form>
    </Modal>
  )
}

const KINDS = [['appel', 'Appel'], ['email', 'E-mail'], ['rendez_vous', 'Rendez-vous'], ['note', 'Note']] as const

export const ExchangeModal: React.FC<Props & { kind?: 'appel' | 'rendez_vous' }> = ({ companyId, clientId, kind = 'appel', onClose, onSaved }) => {
  const { busy, run, notices } = useAction()
  const now = new Date()
  const [f, setF] = useState({
    kind: kind as string, subject: '', content: '', place: '', client: clientId ? String(clientId) : '',
    at: `${todayIso()}T${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`,
  })
  const meeting = kind === 'rendez_vous'
  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      // Heure locale, telle que saisie : l'agenda l'affiche sans la convertir
      await api.createCrmActivity(companyId, { type_activite: f.kind, objet: f.subject.trim(), contenu: f.content, lieu: f.place, debut: `${f.at}:00`, third_party_id: Number(f.client) || null })
      onSaved(meeting ? 'Rendez-vous ajouté.' : 'Échange noté.')
    })
  }
  return (
    <Modal title={meeting ? 'Nouveau rendez-vous' : 'Noter un échange'} onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        <TextField label="Objet" required maxLength={200} value={f.subject} onChange={(subject) => setF({ ...f, subject })} />
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="Date et heure" type="datetime-local" required value={f.at} onChange={(at) => setF({ ...f, at })} />
          {meeting ? (
            <TextField label="Lieu" maxLength={200} value={f.place} onChange={(place) => setF({ ...f, place })} />
          ) : (
            <Field label="Type">{(id) => <select id={id} value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })} className={field}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>}</Field>
          )}
        </div>
        {!clientId && <ClientSelect companyId={companyId} value={f.client} onChange={(client) => setF({ ...f, client })} />}
        <Field label="Notes">{(id) => <textarea id={id} rows={4} value={f.content} onChange={(e) => setF({ ...f, content: e.target.value })} className={field} />}</Field>
        <Actions busy={busy} submit="Enregistrer" onCancel={onClose} />
      </form>
    </Modal>
  )
}

export const ClaimModal: React.FC<Props> = ({ companyId, clientId, onClose, onSaved }) => {
  const { busy, run, notices } = useAction()
  const [f, setF] = useState({ subject: '', detail: '', severity: 'moyenne', client: clientId ? String(clientId) : '' })
  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      await api.createCrmReclamation(companyId, { third_party_id: Number(f.client), objet: f.subject.trim(), description: f.detail, gravite: f.severity })
      onSaved('Demande enregistrée.')
    })
  }
  return (
    <Modal title="Nouvelle demande" onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        {!clientId && <ClientSelect companyId={companyId} required value={f.client} onChange={(client) => setF({ ...f, client })} />}
        <TextField label="Problème signalé" required maxLength={200} value={f.subject} onChange={(subject) => setF({ ...f, subject })} />
        <Field label="Détail">{(id) => <textarea id={id} rows={4} value={f.detail} onChange={(e) => setF({ ...f, detail: e.target.value })} className={field} />}</Field>
        <Field label="Urgence">
          {(id) => (
            <select id={id} value={f.severity} onChange={(e) => setF({ ...f, severity: e.target.value })} className={field}>
              <option value="faible">Faible</option>
              <option value="moyenne">Moyenne</option>
              <option value="haute">Haute</option>
            </select>
          )}
        </Field>
        <Actions busy={busy} submit="Enregistrer" onCancel={onClose} />
      </form>
    </Modal>
  )
}
