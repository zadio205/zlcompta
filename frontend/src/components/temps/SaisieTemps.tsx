import React, { useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Pencil, Play, Square, Trash2 } from 'lucide-react'
import { api } from '../../api/client'
import type { Company, TimeEntry, TimeOptions } from '../../types'
import { fmtDuration, parseDuration } from '../../utils/duration'
import { addDays, card, errorBox, frDay, input, isoDay, label, mondayOf, primary, secondary } from './common'

interface Props {
  companies: Company[]
  company: Company
  options: TimeOptions
  /** Personne dont on affiche et saisit les temps. */
  userId: number
}

const INTERNAL = 'interne'
const chronoKey = (userId: number) => `zl_temps_chrono_${userId}`
const readChrono = (userId: number): number | null => {
  try {
    return Number(localStorage.getItem(chronoKey(userId))) || null
  } catch {
    return null
  }
}

export const SaisieTemps: React.FC<Props> = ({ companies, company, options, userId }) => {
  const today = isoDay(new Date())
  const [day, setDay] = useState(today)
  const [entries, setEntries] = useState<TimeEntry[]>([])
  const [editing, setEditing] = useState<number | null>(null)
  const [target, setTarget] = useState(String(company.id))
  const [mission, setMission] = useState(options.client_missions[0].code)
  const [duration, setDuration] = useState('')
  const [comment, setComment] = useState('')
  const [billable, setBillable] = useState(true)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [chrono, setChrono] = useState<number | null>(() => readChrono(userId))
  const [now, setNow] = useState(Date.now())
  const request = useRef(0)

  const monday = mondayOf(day)
  const days = Array.from({ length: 7 }, (_, i) => addDays(monday, i))
  const internal = target === INTERNAL
  const missions = internal ? options.internal_missions : options.client_missions
  const minutes = parseDuration(duration)
  const open = companies.filter((c) => !c.archived_at)

  const load = () => {
    const id = ++request.current
    api
      .listTimeEntries(monday, addDays(monday, 6), userId)
      .then((list) => id === request.current && setEntries(list))
      .catch((e) => id === request.current && setError(e.message))
  }
  useEffect(load, [monday, userId])

  useEffect(() => {
    if (!chrono) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [chrono])

  const chooseTarget = (value: string) => {
    setTarget(value)
    if ((value === INTERNAL) !== internal) setMission((value === INTERNAL ? options.internal_missions : options.client_missions)[0].code)
  }

  const reset = () => {
    setEditing(null)
    setDuration('')
    setComment('')
    setBillable(true)
    setError('')
  }

  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!minutes) {
      setError('Durée illisible. Exemples : 1h30, 45 (minutes) ou 1,5 (heures).')
      return
    }
    setSaving(true)
    setError('')
    try {
      await api.saveTimeEntry(
        { company_id: internal ? null : Number(target), user_id: userId, work_date: day, minutes, mission, comment, billable: billable && !internal },
        editing
      )
      reset()
      load()
    } catch (err: any) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  const edit = (t: TimeEntry) => {
    setEditing(t.id)
    setDay(t.work_date)
    setTarget(t.company_id ? String(t.company_id) : INTERNAL)
    setMission(t.mission)
    setDuration(fmtDuration(t.minutes).replace(/ /g, ''))
    setComment(t.comment)
    setBillable(t.billable)
    setError('')
  }

  const remove = async (t: TimeEntry) => {
    if (!window.confirm(`Supprimer ${fmtDuration(t.minutes)} sur « ${t.company_name} » ?`)) return
    try {
      await api.deleteTimeEntry(t.id)
      if (editing === t.id) reset()
      load()
    } catch (err: any) {
      setError(err.message)
    }
  }

  const startChrono = () => {
    const start = Date.now()
    localStorage.setItem(chronoKey(userId), String(start))
    setNow(start)
    setChrono(start)
  }
  const stopChrono = () => {
    const spent = Math.max(1, Math.round((Date.now() - (chrono || Date.now())) / 60000))
    localStorage.removeItem(chronoKey(userId))
    setChrono(null)
    setDuration(`${Math.min(spent, 1440)}min`)
  }

  const totalOf = (list: TimeEntry[]) => list.reduce((sum, t) => sum + t.minutes, 0)
  const elapsed = chrono ? Math.max(0, Math.floor((now - chrono) / 1000)) : 0
  const clock = [Math.floor(elapsed / 3600), Math.floor(elapsed / 60) % 60, elapsed % 60].map((n) => String(n).padStart(2, '0')).join(':')

  return (
    <div className="space-y-4">
      <div className={`${card} p-4 space-y-3`}>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" aria-label="Semaine précédente" className={secondary} onClick={() => setDay(addDays(day, -7))}>
            <ChevronLeft className="w-4 h-4" />
          </button>
          <button type="button" aria-label="Semaine suivante" className={secondary} onClick={() => setDay(addDays(day, 7))}>
            <ChevronRight className="w-4 h-4" />
          </button>
          <button type="button" className={secondary} onClick={() => setDay(today)}>
            Aujourd'hui
          </button>
          <span className="text-sm font-bold text-[#14291a] dark:text-white">
            Semaine du {frDay(monday, { day: 'numeric', month: 'long', year: 'numeric' })}
          </span>
          <span className="ml-auto text-xs text-[#5c7361] dark:text-slate-400">
            Total : <strong className="text-[#14291a] dark:text-white">{fmtDuration(totalOf(entries))}</strong>
          </span>
        </div>
        <div className="grid grid-cols-7 gap-1.5">
          {days.map((d) => {
            const total = totalOf(entries.filter((t) => t.work_date === d))
            return (
              <button
                key={d}
                type="button"
                aria-pressed={d === day}
                aria-label={`${frDay(d, { weekday: 'long', day: 'numeric', month: 'long' })}, ${fmtDuration(total)}`}
                onClick={() => setDay(d)}
                className={`rounded-xl px-1 py-2 text-center border cursor-pointer min-w-0 ${
                  d === day
                    ? 'border-pistache-500 bg-pistache-100 dark:bg-pistache-500/20'
                    : 'border-[#e6ece0] dark:border-forest-800 hover:bg-[#f4f7f0] dark:hover:bg-forest-800'
                }`}
              >
                <div className={`text-[11px] truncate ${d === today ? 'font-bold text-pistache-800 dark:text-pistache-300' : 'text-[#5c7361] dark:text-slate-400'}`}>
                  <span className="block sm:inline">{frDay(d, { weekday: 'short' })}</span> {Number(d.slice(8))}
                </div>
                <div className="text-[11px] sm:text-xs font-bold text-[#14291a] dark:text-white">{total ? fmtDuration(total) : '—'}</div>
              </button>
            )
          })}
        </div>
      </div>

      <form onSubmit={save} className={`${card} p-4 space-y-3`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold text-[#14291a] dark:text-white">
            {editing ? 'Modifier ce temps' : 'Ajouter un temps'} : {frDay(day, { weekday: 'long', day: 'numeric', month: 'long' })}
          </h2>
          {chrono ? (
            <button type="button" onClick={stopChrono} className={secondary}>
              <Square className="w-3.5 h-3.5 text-red-600" /> Arrêter <span className="font-mono">{clock}</span>
            </button>
          ) : (
            <button type="button" onClick={startChrono} className={secondary}>
              <Play className="w-3.5 h-3.5 text-pistache-700" /> Démarrer le chronomètre
            </button>
          )}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <div>
            <label htmlFor="temps-dossier" className={label}>Dossier</label>
            <select id="temps-dossier" className={input} value={target} onChange={(e) => chooseTarget(e.target.value)}>
              <option value={INTERNAL}>Temps interne au cabinet</option>
              {/* Un temps ancien peut porter sur un dossier archivé depuis */}
              {companies
                .filter((c) => open.includes(c) || String(c.id) === target)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
            </select>
          </div>
          <div>
            <label htmlFor="temps-mission" className={label}>Mission</label>
            <select id="temps-mission" className={input} value={mission} onChange={(e) => setMission(e.target.value)}>
              {missions.map((m) => (
                <option key={m.code} value={m.code}>
                  {m.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="temps-duree" className={label}>
              Durée {minutes ? <span className="text-pistache-700 dark:text-pistache-400">= {fmtDuration(minutes)}</span> : null}
            </label>
            <input id="temps-duree" className={input} value={duration} placeholder="1h30, 45 ou 1,5" autoComplete="off" onChange={(e) => setDuration(e.target.value)} />
          </div>
          <div>
            <label htmlFor="temps-commentaire" className={label}>Commentaire</label>
            <input id="temps-commentaire" className={input} value={comment} maxLength={500} placeholder="Facultatif" onChange={(e) => setComment(e.target.value)} />
          </div>
        </div>
        {error && <p role="alert" className={errorBox}>{error}</p>}
        <div className="flex flex-wrap items-center gap-3">
          <label className={`inline-flex items-center gap-2 text-xs ${internal ? 'opacity-50' : ''}`}>
            <input type="checkbox" checked={billable && !internal} disabled={internal} onChange={(e) => setBillable(e.target.checked)} />
            Facturable au client
          </label>
          <div className="ml-auto flex gap-2">
            {editing && (
              <button type="button" className={secondary} onClick={reset}>
                Annuler
              </button>
            )}
            <button type="submit" className={primary} disabled={saving}>
              {editing ? 'Enregistrer' : 'Ajouter'}
            </button>
          </div>
        </div>
      </form>

      <div className={`${card} overflow-hidden`}>
        {!entries.length ? (
          <p className="p-5 text-xs text-[#5c7361] dark:text-slate-400">Aucun temps saisi cette semaine.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#f6f9f2] dark:bg-forest-800/70 text-[#5c7361] dark:text-slate-400 text-left">
                  <th className="px-4 py-2.5">Jour</th>
                  <th className="px-3 py-2.5">Dossier et mission</th>
                  <th className="hidden md:table-cell px-3 py-2.5">Commentaire</th>
                  <th className="px-3 py-2.5 text-right">Durée</th>
                  <th className="px-3 py-2.5"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {entries.map((t) => (
                  <tr key={t.id} className={editing === t.id ? 'bg-pistache-50 dark:bg-pistache-500/10' : ''}>
                    <td className="px-4 py-2.5 whitespace-nowrap">{frDay(t.work_date, { weekday: 'short', day: 'numeric' })}</td>
                    <td className="px-3 py-2.5">
                      <div className="font-semibold text-[#14291a] dark:text-white">{t.company_name}</div>
                      <div className="text-[11px] text-[#5c7361] dark:text-slate-400">
                        {t.mission_label}
                        {t.company_id && !t.billable ? ' • non facturable' : ''}
                      </div>
                    </td>
                    <td className="hidden md:table-cell px-3 py-2.5 text-[#5c7361] dark:text-slate-400">{t.comment}</td>
                    <td className="px-3 py-2.5 text-right font-semibold whitespace-nowrap">{fmtDuration(t.minutes)}</td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap">
                      <button type="button" aria-label="Modifier" onClick={() => edit(t)} className="p-1.5 rounded-lg hover:bg-[#eef3e8] dark:hover:bg-forest-800 cursor-pointer">
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      <button type="button" aria-label="Supprimer" onClick={() => remove(t)} className="p-1.5 rounded-lg hover:bg-red-50 dark:hover:bg-red-950/40 text-red-700 dark:text-red-400 cursor-pointer">
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
