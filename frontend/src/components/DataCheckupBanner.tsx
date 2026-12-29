import React, { useEffect, useState } from 'react'
import { AlertTriangle, Loader2, UserRound } from 'lucide-react'
import { api } from '../api/client'
import { Company, DataCheckupReport, LocalUser } from '../types'

const PLACEHOLDER_FULL_NAME = 'Utilisateur à renseigner'
const DEMO_FULL_NAME = 'Claire Moreau (Expert-Comptable)'
const DEMO_SIRENS = ['892451203', '914782310']

interface Props {
  user: LocalUser | null
  /** Faux pour un collaborateur du serveur : le contrôle porte sur tous les dossiers. */
  canClean: boolean
  companies: Company[]
  /** Ce que le nom signe, dans la version affichée. */
  nameUsage?: string
  onNameUser: () => void
  onCleaned: () => void
}

/** Signale ce que l'application ne sait pas : le nom de l'utilisateur et les anciennes données supposées. */
export const DataCheckupBanner: React.FC<Props> = ({ user, canClean, companies, nameUsage = "il signe vos validations dans la piste d'audit et la plaquette", onNameUser, onCleaned }) => {
  const [report, setReport] = useState<DataCheckupReport | null>(null)
  const [showDetail, setShowDetail] = useState(false)
  const [cleaning, setCleaning] = useState(false)
  const [msg, setMsg] = useState('')

  useEffect(() => {
    if (canClean) api.getDataCheckup().then(setReport).catch(() => setReport(null))
  }, [canClean])

  const handleClean = async () => {
    setCleaning(true)
    setMsg('')
    try {
      const res = await api.cleanDataCheckup()
      setReport(await api.getDataCheckup())
      setMsg(`${res.to_fix_count} donnée(s) corrigée(s). Sauvegarde préalable : ${res.safety_backup}.`)
      onCleaned()
    } catch (err: any) {
      setMsg(err.message)
    } finally {
      setCleaning(false)
    }
  }

  // Le profil fictif de la démonstration ne doit pas signer de vrais dossiers
  const hasRealCompany = companies.some((c) => !DEMO_SIRENS.includes(c.siren))
  const needsName =
    user?.full_name === PLACEHOLDER_FULL_NAME || (user?.full_name === DEMO_FULL_NAME && hasRealCompany)
  const total = (report?.to_fix_count || 0) + (report?.to_review_count || 0)
  if (!needsName && total === 0 && !msg) return null

  return (
    <div className="mb-4 space-y-2 text-xs">
      {needsName && (
        <div className="p-3 rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 flex flex-wrap items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <UserRound className="w-4 h-4 text-amber-700 shrink-0" />
            Indiquez votre nom : {nameUsage}.
          </span>
          <button
            type="button"
            onClick={onNameUser}
            className="px-3 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer"
          >
            Renseigner mon nom
          </button>
        </div>
      )}
      {msg && (
        <div className="p-3 rounded-2xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300">{msg}</div>
      )}
      {report && total > 0 && (
        <div className="p-3 rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-700 shrink-0" />
              Une ancienne version de ZLCompta a laissé {total} donnée(s) à corriger ou à vérifier dans {report.dossiers.length} dossier(s).
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setShowDetail((v) => !v)}
                className="px-3 py-1.5 rounded-xl border border-amber-300 font-semibold cursor-pointer"
              >
                {showDetail ? 'Masquer' : 'Voir le détail'}
              </button>
              {showDetail && report.to_fix_count > 0 && (
                <button
                  type="button"
                  onClick={handleClean}
                  disabled={cleaning}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer disabled:opacity-50"
                >
                  {cleaning && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  Sauvegarder puis corriger
                </button>
              )}
            </div>
          </div>
          {showDetail && (
            <ul className="space-y-1.5 pl-6">
              {report.dossiers.map((d) => (
                <li key={d.company_id}>
                  <strong>{d.company_name}</strong>
                  <ul className="list-disc pl-4">
                    {d.items.map((it, idx) => (
                      <li key={idx}>
                        {it.label}
                        {it.count > 1 ? ` (${it.count})` : ''}
                        {it.action === 'VERIFIER' ? '. À vérifier vous-même : rien ne sera modifié.' : ''}
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
