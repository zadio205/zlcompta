import React, { useEffect, useState } from 'react'
import { api } from '../../api/client'
import type { Company, TimeSettings } from '../../types'
import { card, errorBox, input, label, primary } from './common'

const number = (text: string) => Number(text.trim().replace(',', '.'))

export const ReglagesTemps: React.FC<{ companies: Company[] }> = ({ companies }) => {
  const [settings, setSettings] = useState<TimeSettings | null>(null)
  const [defaultRate, setDefaultRate] = useState('')
  const [cabinet, setCabinet] = useState('')
  const [rates, setRates] = useState<Record<number, string>>({})
  const [applyFrom, setApplyFrom] = useState('')
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)

  const show = (s: TimeSettings) => {
    setSettings(s)
    setDefaultRate(String(s.default_rate).replace('.', ','))
    setCabinet(s.cabinet_dossier_id ? String(s.cabinet_dossier_id) : '')
    setRates(Object.fromEntries(s.users.map((u) => [u.id, u.hourly_rate == null ? '' : String(u.hourly_rate).replace('.', ',')])))
  }
  useEffect(() => {
    api.getTimeSettings().then(show).catch((e) => setError(e.message))
  }, [])

  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaved(false)
    setError('')
    const userRates = Object.fromEntries(Object.entries(rates).map(([id, text]) => [id, text.trim() ? number(text) : null]))
    if (!defaultRate.trim() || [number(defaultRate), ...Object.values(userRates)].some((r) => r !== null && !(r >= 0))) {
      setError('Un taux horaire est un montant en euros, par exemple 95 ou 87,50.')
      return
    }
    try {
      show(
        await api.saveTimeSettings({
          default_rate: number(defaultRate),
          cabinet_dossier_id: cabinet ? Number(cabinet) : null,
          user_rates: userRates,
          apply_from: applyFrom || null,
        })
      )
      setApplyFrom('')
      setSaved(true)
    } catch (err: any) {
      setError(err.message)
    }
  }

  if (!settings) return error ? <p role="alert" className={errorBox}>{error}</p> : null

  return (
    <form onSubmit={save} className={`${card} p-5 space-y-5 max-w-2xl`}>
      <div>
        <label htmlFor="temps-cabinet" className={label}>Dossier du cabinet</label>
        <select id="temps-cabinet" className={input} value={cabinet} onChange={(e) => setCabinet(e.target.value)}>
          <option value="">Non choisi : honoraires annuels des fiches clients</option>
          {companies.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <p className="text-[11px] text-[#5c7361] dark:text-slate-400 mt-1">
          Le dossier où vous facturez vos clients. Chaque client est rapproché de son dossier par le SIREN.
        </p>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label htmlFor="temps-taux" className={label}>Taux horaire par défaut (€ HT)</label>
          <input id="temps-taux" inputMode="decimal" className={input} value={defaultRate} onChange={(e) => setDefaultRate(e.target.value)} />
        </div>
        {settings.users.map((u) => (
          <div key={u.id}>
            <label htmlFor={`temps-taux-${u.id}`} className={label}>{u.full_name}</label>
            <input
              id={`temps-taux-${u.id}`}
              inputMode="decimal"
              className={input}
              value={rates[u.id] ?? ''}
              placeholder="Taux par défaut"
              onChange={(e) => setRates({ ...rates, [u.id]: e.target.value })}
            />
          </div>
        ))}
      </div>
      <div>
        <label htmlFor="temps-depuis" className={label}>Appliquer aussi aux temps déjà saisis depuis le (facultatif)</label>
        <input id="temps-depuis" type="date" className={`${input} sm:max-w-[200px]`} value={applyFrom} onChange={(e) => setApplyFrom(e.target.value)} />
        <p className="text-[11px] text-[#5c7361] dark:text-slate-400 mt-1">Sans date, un nouveau taux ne vaut que pour les prochains temps saisis.</p>
      </div>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      <div className="flex items-center gap-3">
        <button type="submit" className={primary}>Enregistrer</button>
        {saved && <span role="status" className="text-xs text-pistache-800 dark:text-pistache-300">Réglages enregistrés.</span>}
      </div>
    </form>
  )
}
