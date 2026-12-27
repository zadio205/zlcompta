import React, { useEffect, useState } from 'react'
import { Clock } from 'lucide-react'
import { api } from '../api/client'
import { ReglagesTemps } from '../components/temps/ReglagesTemps'
import { SaisieTemps } from '../components/temps/SaisieTemps'
import { SuiviTemps } from '../components/temps/SuiviTemps'
import { errorBox, input } from '../components/temps/common'
import type { Company, LocalUser, TimeOptions } from '../types'

type Tab = 'SAISIE' | 'SUIVI' | 'REGLAGES'

export const TempsPage: React.FC<{ companies: Company[]; company: Company; user: LocalUser | null }> = ({ companies, company, user }) => {
  const [options, setOptions] = useState<TimeOptions | null>(null)
  const [userId, setUserId] = useState<number | null>(null)
  const [tab, setTab] = useState<Tab>('SAISIE')
  const [error, setError] = useState('')

  useEffect(() => {
    api
      .getTimeOptions()
      .then((o) => {
        setOptions(o)
        setUserId((o.users.find((u) => u.id === user?.id) || o.users[0])?.id ?? null)
      })
      .catch((e) => setError(e.message))
  }, [user?.id])

  const tabs: [Tab, string][] = options?.can_manage
    ? [['SAISIE', 'Saisie'], ['SUIVI', 'Suivi et rentabilité'], ['REGLAGES', 'Réglages']]
    : [['SAISIE', 'Saisie']]

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white flex items-center gap-2">
            <Clock className="w-5 h-5 text-pistache-600" /> Temps passés
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-0.5">Le temps du cabinet, dossier par dossier et mission par mission.</p>
        </div>
        {tab === 'SAISIE' && options && options.users.length > 1 && (
          <div>
            <label htmlFor="temps-personne" className="sr-only">Personne</label>
            <select id="temps-personne" className={input} value={userId ?? ''} onChange={(e) => setUserId(Number(e.target.value))}>
              {options.users.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.full_name}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>
      {tabs.length > 1 && (
        <div className="flex flex-wrap gap-1.5" role="tablist">
          {tabs.map(([id, name]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => setTab(id)}
              className={`px-3.5 py-2 rounded-xl text-xs font-semibold cursor-pointer ${
                tab === id
                  ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950'
                  : 'text-[#5c7361] dark:text-slate-300 hover:bg-[#eef3e8] dark:hover:bg-forest-800'
              }`}
            >
              {name}
            </button>
          ))}
        </div>
      )}
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {options && !userId && <p className={errorBox}>Aucun membre du cabinet n'est enregistré : ajoutez votre profil avant de saisir du temps.</p>}
      {options && userId && tab === 'SAISIE' && (
        <SaisieTemps key={`${userId}-${company.id}`} companies={companies} company={company} options={options} userId={userId} />
      )}
      {tab === 'SUIVI' && <SuiviTemps onOpenSettings={() => setTab('REGLAGES')} />}
      {tab === 'REGLAGES' && <ReglagesTemps companies={companies} />}
    </div>
  )
}
