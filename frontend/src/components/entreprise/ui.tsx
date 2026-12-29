import React, { useEffect, useId, useRef } from 'react'
import { CheckCircle2, X } from 'lucide-react'

export const card = 'rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800'
export const field = 'w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs'
export const muted = 'text-[#5c7361] dark:text-slate-400'
export const primary =
  'inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-semibold cursor-pointer hover:opacity-90 disabled:opacity-50 disabled:cursor-default'
export const secondary =
  'inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs font-semibold cursor-pointer hover:border-pistache-400 disabled:opacity-50'
export const danger = 'inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold text-red-700 dark:text-red-300 hover:bg-red-50 dark:hover:bg-red-950/40 cursor-pointer'

export const frDate = (iso: string) => iso.slice(0, 10).split('-').reverse().join('/')
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n > 1 ? many : one}`
export const toNumber = (raw: string) => {
  const n = parseFloat(raw.replace(/\s/g, '').replace(',', '.'))
  return Number.isFinite(n) ? n : 0
}

export const PageTitle: React.FC<{ title: string; text: string; children?: React.ReactNode }> = ({ title, text, children }) => (
  <div className="flex flex-wrap items-start justify-between gap-3">
    <div className="min-w-0">
      <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">{title}</h1>
      <p className={`text-xs mt-1 ${muted}`}>{text}</p>
    </div>
    <div className="flex flex-wrap items-center gap-2">{children}</div>
  </div>
)

export const Field: React.FC<{ label: string; className?: string; children: (id: string) => React.ReactNode }> = ({ label, className, children }) => {
  const id = useId()
  return (
    <div className={className}>
      <label htmlFor={id} className={`block font-semibold mb-1 ${muted}`}>{label}</label>
      {children(id)}
    </div>
  )
}

interface TextProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'className'> {
  label: string
  value: string
  onChange: (value: string) => void
  className?: string
}
export const TextField: React.FC<TextProps> = ({ label, onChange, className, ...props }) => (
  <Field label={label} className={className}>{(id) => <input id={id} {...props} onChange={(e) => onChange(e.target.value)} className={field} />}</Field>
)

/** Message après une action, lu aussi par les lecteurs d'écran. */
export const Notice: React.FC<{ message: string; error?: boolean; onClose: () => void }> = ({ message, error, onClose }) =>
  message ? (
    <div
      role={error ? 'alert' : 'status'}
      className={`p-3 rounded-xl border text-xs font-semibold flex items-start justify-between gap-3 ${
        error
          ? 'bg-red-50 dark:bg-red-950/40 border-red-200 dark:border-red-800 text-red-700 dark:text-red-300'
          : 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-300 dark:border-pistache-700 text-pistache-900 dark:text-pistache-200'
      }`}
    >
      <span className="flex items-start gap-2">{!error && <CheckCircle2 className="w-4 h-4 shrink-0" />}{message}</span>
      <button type="button" onClick={onClose} aria-label="Masquer le message" className="cursor-pointer"><X className="w-3.5 h-3.5" /></button>
    </div>
  ) : null

export const Modal: React.FC<{ title: string; onClose: () => void; wide?: boolean; children: React.ReactNode }> = ({ title, onClose, wide, children }) => {
  const id = useId()
  const box = useRef<HTMLDivElement>(null)
  const close = useRef(onClose)
  close.current = onClose
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    box.current?.querySelector<HTMLElement>('input, select, textarea')?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && close.current()
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      before?.focus?.()
    }
  }, [])
  return (
    <div className="fixed inset-0 z-50 bg-black/45 flex items-start justify-center p-3 sm:p-8 overflow-y-auto">
      <div ref={box} role="dialog" aria-modal="true" aria-labelledby={id} className={`w-full ${wide ? 'max-w-4xl' : 'max-w-xl'} ${card} p-5 space-y-4 text-xs shadow-2xl`}>
        <div className="flex items-center justify-between gap-3">
          <h2 id={id} className="text-base font-bold text-[#14291a] dark:text-white min-w-0 break-words">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Fermer" className="p-1.5 rounded-lg hover:bg-[#f4f7f0] dark:hover:bg-forest-800 cursor-pointer"><X className="w-4 h-4" /></button>
        </div>
        {children}
      </div>
    </div>
  )
}

export const Actions: React.FC<{ busy: boolean; submit: string; onCancel: () => void; children?: React.ReactNode }> = ({ busy, submit, onCancel, children }) => (
  <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
    <div>{children}</div>
    <div className="flex gap-2">
      <button type="button" onClick={onCancel} className={secondary}>Annuler</button>
      <button type="submit" disabled={busy} className={primary}>{submit}</button>
    </div>
  </div>
)

export const Empty: React.FC<{ children: React.ReactNode }> = ({ children }) => <p className={`py-6 px-4 text-center text-xs ${muted}`}>{children}</p>

/** Une action à la fois, avec son message de réussite ou d'erreur. */
export function useAction() {
  const [busy, setBusy] = React.useState(false)
  const [message, setMessage] = React.useState('')
  const [error, setError] = React.useState('')
  const running = useRef(false)
  const run = async (action: () => Promise<string | void>): Promise<boolean> => {
    if (running.current) return false
    running.current = true
    setBusy(true)
    setError('')
    try {
      setMessage((await action()) || '')
      return true
    } catch (e: any) {
      setMessage('')
      setError(typeof e.message === 'string' && e.message !== '[object Object]' ? e.message : 'Vérifiez les champs saisis.')
      return false
    } finally {
      running.current = false
      setBusy(false)
    }
  }
  const notices = (
    <>
      <Notice message={message} onClose={() => setMessage('')} />
      <Notice message={error} error onClose={() => setError('')} />
    </>
  )
  return { busy, run, notices, setError }
}
