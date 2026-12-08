import React, { useEffect, useState } from 'react'
import { AlertTriangle, Calendar, CheckSquare, Mail, MessageSquare, Phone, Plus, Trash2, X } from 'lucide-react'
import { api } from '../../api/client'
import { Company, FiscalYear, LocalUser } from '../../types'

interface Props {
  company: Company
  fy: FiscalYear
  users: LocalUser[]
  onNotify: (msg: string) => void
  onError: (msg: string) => void
}

const ACT_TYPES: Record<string, { label: string; icon: React.ReactNode }> = {
  appel: { label: 'Appel', icon: <Phone className="w-3.5 h-3.5" /> },
  email: { label: 'E-mail', icon: <Mail className="w-3.5 h-3.5" /> },
  rendez_vous: { label: 'Rendez-vous', icon: <Calendar className="w-3.5 h-3.5" /> },
  compte_rendu: { label: 'Compte rendu', icon: <CheckSquare className="w-3.5 h-3.5" /> },
  note: { label: 'Note interne', icon: <MessageSquare className="w-3.5 h-3.5" /> },
}

export const CrmActivitesTab: React.FC<Props> = ({ company, fy, users, onNotify, onError }) => {
  const [subTab, setSubTab] = useState<'SYNTHESE' | 'AGENDA' | 'JOURNAL'>('SYNTHESE')
  const [userId, setUserId] = useState('')
  const [data, setData] = useState<any>({ activities: [], tasks: [], reclamations: [] })
  const [prospects, setProspects] = useState<any[]>([])
  const [clients, setClients] = useState<any[]>([])
  const [modal, setModal] = useState<'ACTIVITY' | 'TASK' | 'RECLAMATION' | null>(null)
  const [agendaMonth, setAgendaMonth] = useState(() => {
    const d = new Date()
    return new Date(d.getFullYear(), d.getMonth(), 1)
  })

  const [actForm, setActForm] = useState({
    target: '',
    type_activite: 'rendez_vous',
    sens: 'sortant',
    objet: '',
    contenu: '',
    debut: new Date().toISOString().slice(0, 16),
    lieu: '',
    visibilite: 'interne',
  })
  const [taskForm, setTaskForm] = useState({
    target: '',
    titre: '',
    description: '',
    echeance: new Date(Date.now() + 2 * 86400000).toISOString().slice(0, 10),
    rappel_le: new Date().toISOString().slice(0, 10),
    priorite: 'normale',
    assigne_id: '',
  })
  const [recForm, setRecForm] = useState({
    third_party_id: '',
    objet: '',
    description: '',
    gravite: 'moyenne',
    responsable_id: '',
  })

  const load = () => {
    Promise.all([
      api.getCrmActivities(company.id, { user_id: userId ? Number(userId) : undefined }),
      api.listCrmProspects(company.id),
      api.getCrm(company.id, fy.id),
    ])
      .then(([actData, pr, crmLegacy]) => {
        setData(actData)
        setProspects(pr)
        setClients((crmLegacy.third_parties || []).filter((t: any) => t.party_type === 'CLIENT'))
      })
      .catch((e) => onError(e.message))
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id, userId])

  const parseTarget = (t: string) => {
    const [k, id] = t.split(':')
    return {
      prospect_id: k === 'p' ? Number(id) : null,
      third_party_id: k === 'c' ? Number(id) : null,
    }
  }

  const handleCreateActivity = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!actForm.objet.trim()) return
    try {
      await api.createCrmActivity(company.id, {
        ...parseTarget(actForm.target),
        type_activite: actForm.type_activite,
        sens: actForm.sens,
        objet: actForm.objet.trim(),
        contenu: actForm.contenu,
        debut: new Date(actForm.debut).toISOString(),
        lieu: actForm.lieu,
        visibilite: actForm.visibilite,
        created_by_id: users[0]?.id || null,
      })
      setModal(null)
      setActForm({ ...actForm, objet: '', contenu: '', lieu: '' })
      onNotify('Activité enregistrée dans le journal ✓')
      load()
    } catch (err: any) {
      onError(err.message)
    }
  }

  const handleCreateTask = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!taskForm.titre.trim()) return
    try {
      await api.createCrmTask(company.id, {
        ...parseTarget(taskForm.target),
        titre: taskForm.titre.trim(),
        description: taskForm.description,
        echeance: taskForm.echeance || null,
        rappel_le: taskForm.rappel_le || null,
        priorite: taskForm.priorite,
        assigne_id: taskForm.assigne_id ? Number(taskForm.assigne_id) : users[0]?.id || null,
      })
      setModal(null)
      setTaskForm({ ...taskForm, titre: '', description: '' })
      onNotify('Tâche créée ✓')
      load()
    } catch (err: any) {
      onError(err.message)
    }
  }

  const handleCreateRec = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!recForm.objet.trim() || !recForm.third_party_id) return
    try {
      await api.createCrmReclamation(company.id, {
        third_party_id: Number(recForm.third_party_id),
        objet: recForm.objet.trim(),
        description: recForm.description,
        gravite: recForm.gravite,
        responsable_id: recForm.responsable_id ? Number(recForm.responsable_id) : users[0]?.id || null,
      })
      setModal(null)
      setRecForm({ ...recForm, objet: '', description: '' })
      onNotify('Réclamation client ouverte ✓')
      load()
    } catch (err: any) {
      onError(err.message)
    }
  }

  const toggleTask = async (t: any) => {
    try {
      await api.patchCrmTask(company.id, t.id, { fait: !t.fait })
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const updateRecStatut = async (r: any, statut: string) => {
    try {
      await api.patchCrmReclamation(company.id, r.id, { statut })
      onNotify(`Réclamation passée au statut « ${statut} »`)
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const todayIso = new Date().toISOString().slice(0, 10)
  const rdvs = (data.activities || []).filter((a: any) => a.type_activite === 'rendez_vous')
  const openTasks = (data.tasks || []).filter((t: any) => !t.fait)
  const lateTasks = openTasks.filter((t: any) => t.echeance && t.echeance < todayIso)
  const upcomingTasks = openTasks.filter((t: any) => !t.echeance || t.echeance >= todayIso)
  const openRecls = (data.reclamations || []).filter((r: any) => r.statut === 'ouverte' || r.statut === 'en_cours')

  // Grille mensuelle pour l'Agenda
  const year = agendaMonth.getFullYear()
  const month = agendaMonth.getMonth()
  const firstDayOfWeek = (new Date(year, month, 1).getDay() + 6) % 7 // Lundi=0
  const daysInMonth = new Date(year, month + 1, 0).getDate()
  const cells: (number | null)[] = [
    ...Array(firstDayOfWeek).fill(null),
    ...Array.from({ length: daysInMonth }, (_, i) => i + 1),
  ]

  const eventsForDay = (day: number) => {
    const iso = `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`
    const dayActs = (data.activities || [])
      .filter((a: any) => (a.debut || '').slice(0, 10) === iso)
      .map((a: any) => ({ id: `a-${a.id}`, label: a.objet, kind: 'rdv' }))
    const dayTasks = (data.tasks || [])
      .filter((t: any) => !t.fait && t.echeance === iso)
      .map((t: any) => ({ id: `t-${t.id}`, label: `Tâche : ${t.titre}`, kind: t.echeance < todayIso ? 'late' : 'task' }))
    return [...dayActs, ...dayTasks]
  }

  return (
    <div className="space-y-4">
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800">
          {([
            ['SYNTHESE', 'Synthèse'],
            ['AGENDA', 'Agenda'],
            ['JOURNAL', 'Journal complet'],
          ] as const).map(([k, l]) => (
            <button
              key={k}
              type="button"
              onClick={() => setSubTab(k)}
              className={`px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                subTab === k ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
              }`}
            >
              {l}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={userId}
            onChange={(e) => setUserId(e.target.value)}
            className="px-2.5 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
          >
            <option value="">Tout le cabinet</option>
            {users.map((u) => (
              <option key={u.id} value={u.id}>{u.full_name}</option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => setModal('ACTIVITY')}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] text-white cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" /> Activité / RDV
          </button>
          <button
            type="button"
            onClick={() => setModal('TASK')}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold border border-[#dfe8d5] bg-white dark:bg-forest-800 cursor-pointer"
          >
            <CheckSquare className="w-3.5 h-3.5 text-pistache-700" /> Tâche
          </button>
          <button
            type="button"
            onClick={() => setModal('RECLAMATION')}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold border border-amber-300 bg-amber-50 text-amber-900 cursor-pointer"
          >
            <AlertTriangle className="w-3.5 h-3.5" /> Réclamation
          </button>
        </div>
      </div>

      {subTab === 'SYNTHESE' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* Rendez-vous */}
          <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-3">Rendez-vous ({rdvs.length})</h3>
            {!rdvs.length ? (
              <div className="text-xs text-[#5c7361]">Aucun rendez-vous planifié.</div>
            ) : (
              <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
                {rdvs.map((a: any) => (
                  <li key={a.id} className="py-2 flex items-start justify-between gap-2">
                    <div>
                      <div className="font-semibold">{a.objet}</div>
                      <div className="text-[#5c7361] text-[11px]">
                        {a.target_name} {a.lieu ? `• ${a.lieu}` : ''}
                      </div>
                    </div>
                    <span className="font-mono text-[11px] text-pistache-700 shrink-0">
                      {new Date(a.debut).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* Rappels & retards */}
          <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-3">
              Rappels et tâches en retard ({lateTasks.length})
            </h3>
            {!lateTasks.length ? (
              <div className="text-xs text-pistache-700">Rien en retard.</div>
            ) : (
              <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
                {lateTasks.map((t: any) => (
                  <li key={t.id} className="py-2 flex items-center justify-between gap-2">
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input type="checkbox" checked={t.fait} onChange={() => toggleTask(t)} />
                      <div>
                        <div className="font-semibold text-red-700">{t.titre}</div>
                        <div className="text-[11px] text-[#5c7361]">
                          {t.target_name} • Échéance {t.echeance} • {t.assigne_name}
                        </div>
                      </div>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* Prochaines tâches */}
          <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-3">
              Prochaines tâches ({upcomingTasks.length})
            </h3>
            {!upcomingTasks.length ? (
              <div className="text-xs text-[#5c7361]">Aucune tâche à venir.</div>
            ) : (
              <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
                {upcomingTasks.map((t: any) => (
                  <li key={t.id} className="py-2 flex items-center justify-between gap-2">
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input type="checkbox" checked={t.fait} onChange={() => toggleTask(t)} />
                      <div>
                        <div className="font-semibold">{t.titre}</div>
                        <div className="text-[11px] text-[#5c7361]">
                          {t.target_name} {t.echeance ? `• Échéance ${t.echeance}` : ''} • {t.assigne_name}
                        </div>
                      </div>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* Réclamations clients */}
          <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-3">
              Réclamations clients en cours ({openRecls.length})
            </h3>
            {!openRecls.length ? (
              <div className="text-xs text-pistache-700">Aucune réclamation en cours.</div>
            ) : (
              <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
                {openRecls.map((r: any) => (
                  <li key={r.id} className="py-2 flex items-center justify-between gap-2">
                    <div>
                      <div className="font-semibold">{r.objet}</div>
                      <div className="text-[11px] text-[#5c7361]">
                        {r.client_name} • Gravité {r.gravite}
                      </div>
                    </div>
                    <select
                      value={r.statut}
                      onChange={(e) => updateRecStatut(r, e.target.value)}
                      className="px-2 py-1 rounded-lg border border-[#dfe8d5] text-[11px]"
                    >
                      <option value="ouverte">Ouverte</option>
                      <option value="en_cours">En cours</option>
                      <option value="resolue">Résolue</option>
                      <option value="close">Close</option>
                    </select>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      {subTab === 'AGENDA' && (
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold capitalize">
              {agendaMonth.toLocaleDateString('fr-FR', { month: 'long', year: 'numeric' })}
            </h3>
            <div className="flex gap-1.5 text-xs">
              <button
                type="button"
                onClick={() => setAgendaMonth(new Date(year, month - 1, 1))}
                className="px-2.5 py-1 rounded-lg border border-[#dfe8d5] cursor-pointer"
              >
                ← Précédent
              </button>
              <button
                type="button"
                onClick={() => {
                  const n = new Date()
                  setAgendaMonth(new Date(n.getFullYear(), n.getMonth(), 1))
                }}
                className="px-2.5 py-1 rounded-lg border border-[#dfe8d5] cursor-pointer"
              >
                Aujourd'hui
              </button>
              <button
                type="button"
                onClick={() => setAgendaMonth(new Date(year, month + 1, 1))}
                className="px-2.5 py-1 rounded-lg border border-[#dfe8d5] cursor-pointer"
              >
                Suivant →
              </button>
            </div>
          </div>
          <div className="grid grid-cols-7 gap-1.5 text-[11px]">
            {['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim'].map((d) => (
              <div key={d} className="text-center font-bold text-[#5c7361] py-1">
                {d}
              </div>
            ))}
            {cells.map((day, i) => {
              const evs = day ? eventsForDay(day) : []
              const iso = day ? `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}` : ''
              const isToday = iso === todayIso
              return (
                <div
                  key={i}
                  className={`min-h-[84px] rounded-xl border p-1.5 ${
                    day
                      ? isToday
                        ? 'border-pistache-500 bg-pistache-50/50 dark:bg-pistache-500/10'
                        : 'border-[#eef3e8] dark:border-forest-800 bg-[#fafbf8] dark:bg-forest-950/30'
                      : 'border-transparent'
                  }`}
                >
                  {day && (
                    <>
                      <div className="text-[11px] font-bold text-[#5c7361] mb-1">{day}</div>
                      <div className="space-y-1">
                        {evs.map((e) => (
                          <div
                            key={e.id}
                            className={`px-1.5 py-0.5 rounded text-[10px] font-medium truncate ${
                              e.kind === 'late'
                                ? 'bg-red-100 text-red-800'
                                : e.kind === 'task'
                                  ? 'bg-amber-100 text-amber-800'
                                  : 'bg-pistache-100 text-pistache-900'
                            }`}
                            title={e.label}
                          >
                            {e.label}
                          </div>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      )}

      {subTab === 'JOURNAL' && (
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-2">
          <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-2">
            Journal chronologique des échanges ({(data.activities || []).length})
          </h3>
          <div className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {(data.activities || []).map((a: any) => (
              <div key={a.id} className="py-3 flex items-start justify-between gap-3 text-xs">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-pistache-100 text-pistache-800 text-[10px] font-semibold">
                      {ACT_TYPES[a.type_activite]?.icon}
                      {ACT_TYPES[a.type_activite]?.label || a.type_activite}
                    </span>
                    <span className="font-bold text-[#14291a] dark:text-white">{a.objet}</span>
                    <span className="text-[#5c7361]">• {a.target_name}</span>
                    <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px]">
                      {a.visibilite === 'interne' ? 'Interne' : 'Partageable'}
                    </span>
                  </div>
                  {a.contenu && <p className="text-[#445949] dark:text-slate-300 whitespace-pre-line">{a.contenu}</p>}
                  <div className="text-[11px] text-[#7a8f7e]">
                    {new Date(a.debut).toLocaleString('fr-FR')} • {a.created_by_name}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={async () => {
                    await api.deleteCrmActivity(company.id, a.id)
                    load()
                  }}
                  className="p-1 text-red-600 hover:bg-red-50 rounded cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Modales création */}
      {modal === 'ACTIVITY' && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <form
            onSubmit={handleCreateActivity}
            className="w-full max-w-lg rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] p-6 space-y-3 text-xs shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Nouvelle activité</h3>
              <button type="button" onClick={() => setModal(null)} className="cursor-pointer"><X className="w-4 h-4" /></button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {Object.entries(ACT_TYPES).map(([k, v]) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setActForm({ ...actForm, type_activite: k })}
                  className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg font-semibold cursor-pointer ${
                    actForm.type_activite === k ? 'bg-[#14291a] text-white' : 'bg-[#f4f7f0] text-[#445949]'
                  }`}
                >
                  {v.icon} {v.label}
                </button>
              ))}
            </div>
            <select
              value={actForm.target}
              onChange={(e) => setActForm({ ...actForm, target: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            >
              <option value="">— Prospect ou client concerné —</option>
              <optgroup label="Prospects">
                {prospects.map((p) => <option key={`p-${p.id}`} value={`p:${p.id}`}>{p.raison_sociale}</option>)}
              </optgroup>
              <optgroup label="Clients">
                {clients.map((c) => <option key={`c-${c.id}`} value={`c:${c.id}`}>{c.name}</option>)}
              </optgroup>
            </select>
            <input
              required
              placeholder="Objet de l'échange *"
              value={actForm.objet}
              onChange={(e) => setActForm({ ...actForm, objet: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            />
            <div className="grid grid-cols-2 gap-2">
              <input
                type="datetime-local"
                value={actForm.debut}
                onChange={(e) => setActForm({ ...actForm, debut: e.target.value })}
                className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
              />
              <select
                value={actForm.visibilite}
                onChange={(e) => setActForm({ ...actForm, visibilite: e.target.value })}
                className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
              >
                <option value="interne">Interne au cabinet</option>
                <option value="partagee">Partageable</option>
              </select>
            </div>
            {actForm.type_activite === 'rendez_vous' && (
              <input
                placeholder="Lieu ou lien visioconférence"
                value={actForm.lieu}
                onChange={(e) => setActForm({ ...actForm, lieu: e.target.value })}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
              />
            )}
            <textarea
              rows={3}
              placeholder="Compte rendu / détail..."
              value={actForm.contenu}
              onChange={(e) => setActForm({ ...actForm, contenu: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setModal(null)} className="px-3 py-1.5 rounded-xl border border-[#dfe8d5] cursor-pointer">Annuler</button>
              <button type="submit" className="px-4 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer">Enregistrer</button>
            </div>
          </form>
        </div>
      )}

      {modal === 'TASK' && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <form
            onSubmit={handleCreateTask}
            className="w-full max-w-lg rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] p-6 space-y-3 text-xs shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Nouvelle tâche relationnelle</h3>
              <button type="button" onClick={() => setModal(null)} className="cursor-pointer"><X className="w-4 h-4" /></button>
            </div>
            <select
              value={taskForm.target}
              onChange={(e) => setTaskForm({ ...taskForm, target: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            >
              <option value="">— Prospect ou client concerné —</option>
              <optgroup label="Prospects">
                {prospects.map((p) => <option key={`p-${p.id}`} value={`p:${p.id}`}>{p.raison_sociale}</option>)}
              </optgroup>
              <optgroup label="Clients">
                {clients.map((c) => <option key={`c-${c.id}`} value={`c:${c.id}`}>{c.name}</option>)}
              </optgroup>
            </select>
            <input
              required
              placeholder="Titre de la tâche *"
              value={taskForm.titre}
              onChange={(e) => setTaskForm({ ...taskForm, titre: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            />
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-[#5c7361] mb-1">Échéance</label>
                <input type="date" value={taskForm.echeance} onChange={(e) => setTaskForm({ ...taskForm, echeance: e.target.value })} className="w-full px-2 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
              </div>
              <div>
                <label className="block text-[#5c7361] mb-1">Assignée à</label>
                <select value={taskForm.assigne_id} onChange={(e) => setTaskForm({ ...taskForm, assigne_id: e.target.value })} className="w-full px-2 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]">
                  {users.map((u) => <option key={u.id} value={u.id}>{u.full_name}</option>)}
                </select>
              </div>
            </div>
            <textarea
              rows={2}
              placeholder="Description..."
              value={taskForm.description}
              onChange={(e) => setTaskForm({ ...taskForm, description: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setModal(null)} className="px-3 py-1.5 rounded-xl border border-[#dfe8d5] cursor-pointer">Annuler</button>
              <button type="submit" className="px-4 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer">Créer la tâche</button>
            </div>
          </form>
        </div>
      )}

      {modal === 'RECLAMATION' && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <form
            onSubmit={handleCreateRec}
            className="w-full max-w-lg rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] p-6 space-y-3 text-xs shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Ouvrir une réclamation client</h3>
              <button type="button" onClick={() => setModal(null)} className="cursor-pointer"><X className="w-4 h-4" /></button>
            </div>
            <select
              required
              value={recForm.third_party_id}
              onChange={(e) => setRecForm({ ...recForm, third_party_id: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            >
              <option value="">— Client concerné * —</option>
              {clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
            <input
              required
              placeholder="Objet de la réclamation *"
              value={recForm.objet}
              onChange={(e) => setRecForm({ ...recForm, objet: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            />
            <select
              value={recForm.gravite}
              onChange={(e) => setRecForm({ ...recForm, gravite: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            >
              <option value="faible">Gravité faible</option>
              <option value="moyenne">Gravité moyenne</option>
              <option value="haute">Gravité haute</option>
            </select>
            <textarea
              rows={3}
              placeholder="Détails..."
              value={recForm.description}
              onChange={(e) => setRecForm({ ...recForm, description: e.target.value })}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setModal(null)} className="px-3 py-1.5 rounded-xl border border-[#dfe8d5] cursor-pointer">Annuler</button>
              <button type="submit" className="px-4 py-1.5 rounded-xl bg-amber-600 text-white font-semibold cursor-pointer">Enregistrer</button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
