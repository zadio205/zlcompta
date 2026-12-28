import React, { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowRight, X } from 'lucide-react'
import { api } from '../api/client'
import { CabinetLink } from '../types'

const linkClass = 'w-full text-center text-xs font-semibold underline text-[#445949] dark:text-slate-300 cursor-pointer disabled:opacity-50'

/** L'accès au cabinet reste enregistré : on y retourne avec son code personnel. */
export const backToMyFiles = () => api.switchCabinet(false).then(() => window.location.reload())

export const BackToMyFiles: React.FC<{ className?: string }> = ({ className = linkClass }) => (
  <button type="button" className={className} onClick={backToMyFiles}>
    Revenir à mes dossiers
  </button>
)

/** Application du client : saisie du code reçu de son cabinet, ou retour vers un espace déjà ouvert. */
export const JoinCabinet: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const [link, setLink] = useState<CabinetLink | null>(null)
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (e: any) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    run(async () => setLink(await api.getCabinetLink()))
  }, [])

  const join = (e: React.FormEvent) => {
    e.preventDefault()
    e.stopPropagation() // la fenêtre peut être ouverte depuis un écran qui est lui-même un formulaire
    run(async () => {
      const { token } = await api.joinCabinet(code)
      // La suite est la même qu'avec un lien : code personnel, puis code d'activation
      window.history.replaceState(null, '', `${window.location.pathname}#invitation=${token}`)
      window.location.reload()
    })
  }
  const known = link?.linked && !link.active

  return createPortal(
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-label="Code d'accès"
        onClick={(e) => e.stopPropagation()}
        className="bg-white dark:bg-forest-900 text-[#14291a] dark:text-[#edf5ea] border border-[#e3ecd9] dark:border-forest-700 rounded-2xl w-full max-w-md p-5 shadow-2xl space-y-4 text-xs"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-bold">J&apos;ai un code d&apos;accès</h2>
            <p className="text-[#5c7361] dark:text-slate-400 mt-0.5">Collez le code donné par votre cabinet pour ouvrir votre dossier. Vos propres dossiers restent sur cet ordinateur.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Fermer" className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-forest-800 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
        {error && (
          <div role="alert" className="p-2.5 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300">
            {error}
          </div>
        )}
        {known && (
          <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 space-y-2">
            <p>Cet ordinateur est déjà relié à votre cabinet.</p>
            <div className="flex flex-wrap gap-4">
              <button type="button" disabled={busy} className="font-semibold underline cursor-pointer" onClick={() => run(() => api.switchCabinet(true).then(() => window.location.reload()))}>
                Ouvrir mon espace
              </button>
              <button
                type="button"
                disabled={busy}
                className="font-semibold underline cursor-pointer"
                onClick={() => window.confirm('Oublier cet accès ? Il faudra un nouveau code pour revenir.') && run(async () => setLink(await api.leaveCabinet()))}
              >
                Oublier cet accès
              </button>
            </div>
          </div>
        )}
        <form onSubmit={join} className="space-y-3">
          <textarea
            required
            autoFocus
            rows={4}
            aria-label="Code d'accès"
            placeholder="ZLC-…"
            spellCheck={false}
            value={code}
            onChange={(e) => {
              setCode(e.target.value)
              setError('')
            }}
            className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-mono break-all focus:outline-none focus:ring-2 focus:ring-pistache-500"
          />
          <button type="submit" disabled={busy} className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50">
            <ArrowRight className="w-3.5 h-3.5" /> {busy ? 'Connexion…' : 'Ouvrir mon dossier'}
          </button>
        </form>
      </div>
    </div>,
    document.body
  )
}

/** Sous les écrans d'entrée du cabinet, dans l'application installée. */
export const CabinetLinkFooter: React.FC = () => {
  const [open, setOpen] = useState(false)
  return (
    <div className="space-y-2">
      <button type="button" className={linkClass} onClick={() => setOpen(true)}>
        J&apos;ai un nouveau code d&apos;accès
      </button>
      <BackToMyFiles />
      {open && <JoinCabinet onClose={() => setOpen(false)} />}
    </div>
  )
}
