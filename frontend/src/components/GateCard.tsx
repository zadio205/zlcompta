import React from 'react'
import { Loader2 } from 'lucide-react'
import { ZlLogo } from './ZlLogo'

export const SOURCE_URL = 'https://github.com/zadio205/zlcompta'

const inputClass =
  'w-full px-3.5 py-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500'

export const Field: React.FC<{ label: string; hint?: string } & React.InputHTMLAttributes<HTMLInputElement>> = ({
  label,
  hint,
  ...props
}) => (
  <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 space-y-1">
    <span>{label}</span>
    <input required className={inputClass} {...props} />
    {hint && <span className="block font-normal text-[11px] text-[#5c7361] dark:text-slate-400">{hint}</span>}
  </label>
)

/** Écran affiché avant l'application. Sans `submitLabel`, il ne demande aucune action. */
export const Card: React.FC<{
  title: string
  intro: string
  error: string
  busy: boolean
  submitLabel?: string
  icon?: React.ReactNode
  onSubmit?: () => void
  hosted?: boolean
  footer?: React.ReactNode
  children?: React.ReactNode
}> = ({ title, intro, error, busy, submitLabel, icon, onSubmit, hosted, footer, children }) => (
  <div className="min-h-screen flex flex-col items-center justify-center gap-4 p-4 bg-[#fafbf8] dark:bg-forest-950 text-[#14291a] dark:text-[#edf5ea]">
    <form
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit?.()
      }}
      className="w-full max-w-sm rounded-3xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-800 p-7 shadow-sm space-y-4"
    >
      <ZlLogo variant="badge" className="w-14 h-14 rounded-2xl p-1.5" />
      <div>
        <h1 className="text-xl font-bold tracking-tight">{title}</h1>
        <p className="text-xs text-[#5c7361] dark:text-slate-300 mt-1">{intro}</p>
      </div>
      {error && (
        <div
          role="alert"
          className="p-2.5 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-xs text-red-700 dark:text-red-300"
        >
          {error}
        </div>
      )}
      {children}
      {submitLabel && (
        <button
          type="submit"
          disabled={busy}
          className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer disabled:opacity-50"
        >
          {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : icon}
          {submitLabel}
        </button>
      )}
      {footer}
    </form>
    <p className="text-[11px] text-[#5c7361] dark:text-slate-400">
      {hosted ? 'Un espace séparé pour chaque cabinet et chaque entreprise' : 'Données hébergées par votre cabinet'} • Logiciel libre AGPL-3.0 •{' '}
      <a href={SOURCE_URL} target="_blank" rel="noreferrer" className="underline">
        Code source
      </a>
    </p>
  </div>
)
