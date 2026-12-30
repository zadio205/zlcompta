import React, { useEffect, useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import { api } from '../api/client'
import { UpkeepAlert } from '../types'

const EVERY_MS = 15 * 60 * 1000

/** Sauvegarde en échec, disque presque plein, nouvelle version du serveur : sans ce message, seul le journal le dirait. */
export const UpkeepAlerts: React.FC<{ onOpenBackups: () => void }> = ({ onOpenBackups }) => {
  const [alerts, setAlerts] = useState<UpkeepAlert[]>([])

  useEffect(() => {
    const load = () => api.getUpkeepAlerts().then((r) => setAlerts(r.alerts)).catch(() => {})
    load()
    const timer = setInterval(load, EVERY_MS)
    return () => clearInterval(timer)
  }, [])

  return (
    <>
      {alerts.map((alert) => (
        <div
          key={alert.code}
          role="alert"
          className="mb-4 p-3 rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-xs flex flex-wrap items-center justify-between gap-2"
        >
          <span className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-700 shrink-0" />
            {alert.text}
          </span>
          {alert.url ? (
            <a href={alert.url} target="_blank" rel="noreferrer" className="px-3 py-1.5 rounded-xl border border-amber-300 font-semibold">
              Voir la version
            </a>
          ) : (
            <button type="button" onClick={onOpenBackups} className="px-3 py-1.5 rounded-xl border border-amber-300 font-semibold cursor-pointer">
              Ouvrir les sauvegardes
            </button>
          )}
        </div>
      ))}
    </>
  )
}
