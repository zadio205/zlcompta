import React, { useState } from 'react'
import { Archive } from 'lucide-react'
import { api } from '../api/client'
import { Company } from '../types'

const button =
  'px-2.5 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 text-[11px] font-semibold cursor-pointer disabled:opacity-50'

/** Dossiers archivés : consultables, à réactiver ou à supprimer définitivement. */
export const ArchivedDossiers: React.FC<{
  companies: Company[]
  canAdminister: boolean
  onOpen: (c: Company) => void
  onChanged: () => void
}> = ({ companies, canAdminister, onOpen, onChanged }) => {
  const [deleting, setDeleting] = useState<Company | null>(null)
  const [siren, setSiren] = useState('')
  const [kept, setKept] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)

  const close = () => {
    setDeleting(null)
    setSiren('')
    setKept(false)
  }

  const run = async (action: () => Promise<any>) => {
    setBusy(true)
    setMessage(null)
    try {
      const res = await action()
      if (res?.message) setMessage({ ok: true, text: res.message })
      close()
      onChanged()
    } catch (e: any) {
      setMessage({ ok: false, text: e.message })
    } finally {
      setBusy(false)
    }
  }

  if (companies.length === 0 && !message) return null
  return (
    <section className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3 text-xs">
      <h2 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
        <Archive className="w-4 h-4 text-pistache-600" /> Dossiers archivés ({companies.length})
      </h2>
      {message && (
        <p role={message.ok ? 'status' : 'alert'} className={message.ok ? 'text-emerald-800 dark:text-emerald-300' : 'text-red-700 dark:text-red-300'}>
          {message.text}
        </p>
      )}
      {companies.map((c) => (
        <div key={c.id} className="border-t border-[#eef3e8] dark:border-forest-800 pt-3 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>
              <strong>{c.name}</strong> <span className="num text-[#5c7361]">{c.siren}</span>
            </span>
            <span className="flex gap-1.5">
              <button type="button" className={button} onClick={() => onOpen(c)}>
                Consulter
              </button>
              {canAdminister && (
                <>
                  <button type="button" disabled={busy} className={button} onClick={() => run(() => api.setCompanyArchived(c.id, false))}>
                    Désarchiver
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    className={`${button} text-red-700 dark:text-red-300`}
                    onClick={() => {
                      close()
                      setMessage(null)
                      setDeleting(c)
                    }}
                  >
                    Supprimer…
                  </button>
                </>
              )}
            </span>
          </div>
          {deleting?.id === c.id && (
            <form
              className="rounded-xl border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950/30 p-3 space-y-2.5"
              onSubmit={(e) => {
                e.preventDefault()
                run(() => api.deleteCompany(c.id, siren, kept))
              }}
            >
              <p>
                <strong>Suppression définitive de {c.name}</strong> : écritures, pièces, tiers et déclarations. Une archive est
                d’abord écrite dans vos sauvegardes.
              </p>
              <label className="flex items-start gap-2 cursor-pointer">
                <input type="checkbox" className="mt-0.5" checked={kept} onChange={(e) => setKept(e.target.checked)} />
                <span>
                  La comptabilité doit être conservée dix ans (art. L123-22 du Code de commerce). Je la conserve ailleurs, ou ce
                  délai est passé.
                </span>
              </label>
              <label className="block space-y-1">
                <span>
                  Pour confirmer, saisissez le SIREN <span className="num font-semibold">{c.siren}</span>
                </span>
                <input
                  value={siren}
                  onChange={(e) => setSiren(e.target.value)}
                  autoComplete="off"
                  className="block num px-2.5 py-1.5 rounded-lg border border-red-200 dark:border-red-900 bg-white dark:bg-forest-950"
                />
              </label>
              <div className="flex gap-2">
                <button
                  type="submit"
                  disabled={busy || siren.replace(/\D/g, '') !== c.siren}
                  className="px-3 py-1.5 rounded-lg bg-red-700 text-white font-semibold cursor-pointer disabled:opacity-50"
                >
                  {busy ? 'Suppression…' : 'Supprimer définitivement'}
                </button>
                <button type="button" disabled={busy} className={button} onClick={close}>
                  Annuler
                </button>
              </div>
            </form>
          )}
        </div>
      ))}
    </section>
  )
}
