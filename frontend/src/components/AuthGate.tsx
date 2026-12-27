import React, { useCallback, useEffect, useState } from 'react'
import { KeyRound, Loader2, LogIn, ShieldCheck } from 'lucide-react'
import { api, AUTH_REQUIRED_EVENT } from '../api/client'
import { AuthStatus, LocalUser } from '../types'
import { rememberRights } from '../utils/rights'
import { ZlLogo } from './ZlLogo'

export const SOURCE_URL = 'https://github.com/zadio205/zlcompta'

export interface ServerSession {
  user: LocalUser
  logout: () => void
}

const inputClass =
  'w-full px-3.5 py-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500'

const Field: React.FC<{ label: string; hint?: string } & React.InputHTMLAttributes<HTMLInputElement>> = ({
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

const Card: React.FC<{
  title: string
  intro: string
  error: string
  busy: boolean
  submitLabel: string
  icon: React.ReactNode
  onSubmit: () => void
  children: React.ReactNode
}> = ({ title, intro, error, busy, submitLabel, icon, onSubmit, children }) => (
  <div className="min-h-screen flex flex-col items-center justify-center gap-4 p-4 bg-[#fafbf8] dark:bg-forest-950 text-[#14291a] dark:text-[#edf5ea]">
    <form
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit()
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
      <button
        type="submit"
        disabled={busy}
        className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer disabled:opacity-50"
      >
        {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : icon}
        {submitLabel}
      </button>
    </form>
    <p className="text-[11px] text-[#5c7361] dark:text-slate-400">
      Données hébergées par votre cabinet • Logiciel libre AGPL-3.0 •{' '}
      <a href={SOURCE_URL} target="_blank" rel="noreferrer" className="underline">
        Code source
      </a>
    </p>
  </div>
)

export const AuthGate: React.FC<{ children: (session: ServerSession | null) => React.ReactNode }> = ({ children }) => {
  const [status, setStatus] = useState<AuthStatus | null>(null)
  const [form, setForm] = useState({ code: '', username: '', full_name: '', email: '', password: '', next: '', confirm: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const refresh = useCallback(
    () =>
      api
        .getAuthStatus()
        .then((next) => {
          rememberRights(next)
          setStatus(next)
        })
        // L'application affiche elle-même l'erreur si le moteur est injoignable.
        .catch(() => setStatus((prev) => prev || { server_mode: false, setup_required: false, user: null })),
    []
  )

  useEffect(() => {
    refresh()
    window.addEventListener(AUTH_REQUIRED_EVENT, refresh)
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, refresh)
  }, [refresh])

  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [key]: e.target.value }))

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await action()
      setForm((f) => ({ ...f, code: '', password: '', next: '', confirm: '' }))
      await refresh()
    } catch (err: any) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const withConfirmation = (password: string, action: () => Promise<unknown>) =>
    password === form.confirm ? run(action) : setError('Les deux mots de passe sont différents.')

  if (!status) return <div className="p-8 text-sm text-[#5c7361]">Initialisation de ZLCompta...</div>
  if (!status.server_mode) return <>{children(null)}</>

  const passwordHint = `${status.min_password_length} caractères minimum. Une phrase de plusieurs mots convient bien.`

  if (status.setup_required) {
    return (
      <Card
        title="Premier démarrage"
        intro="Créez le compte de l'expert-comptable qui administrera le serveur du cabinet."
        error={error}
        busy={busy}
        submitLabel="Créer le compte"
        icon={<ShieldCheck className="w-4 h-4" />}
        onSubmit={() =>
          withConfirmation(form.password, () =>
            api.setupServer({
              code: form.code,
              username: form.username,
              full_name: form.full_name,
              email: form.email,
              password: form.password,
            })
          )
        }
      >
        <Field
          label="Code de premier démarrage"
          hint="Affiché dans la console du serveur et dans le fichier code-premier-demarrage.txt du dossier de données."
          value={form.code}
          onChange={set('code')}
          autoComplete="off"
          autoFocus
        />
        <Field label="Nom et prénom" value={form.full_name} onChange={set('full_name')} autoComplete="name" />
        <Field label="Email professionnel" type="email" value={form.email} onChange={set('email')} autoComplete="email" />
        <Field label="Identifiant" placeholder="prenom.nom" value={form.username} onChange={set('username')} autoComplete="username" />
        <Field
          label="Mot de passe"
          type="password"
          hint={passwordHint}
          minLength={status.min_password_length}
          value={form.password}
          onChange={set('password')}
          autoComplete="new-password"
        />
        <Field label="Confirmer le mot de passe" type="password" value={form.confirm} onChange={set('confirm')} autoComplete="new-password" />
      </Card>
    )
  }

  if (!status.user) {
    return (
      <Card
        title="Connexion"
        intro="Accédez aux dossiers de votre cabinet, ou à votre espace client."
        error={error}
        busy={busy}
        submitLabel="Se connecter"
        icon={<LogIn className="w-4 h-4" />}
        onSubmit={() => run(() => api.login(form.username, form.password))}
      >
        <Field label="Identifiant" value={form.username} onChange={set('username')} autoComplete="username" autoFocus />
        <Field label="Mot de passe" type="password" value={form.password} onChange={set('password')} autoComplete="current-password" />
      </Card>
    )
  }

  if (status.must_change_password) {
    return (
      <Card
        title="Nouveau mot de passe"
        intro="Remplacez le mot de passe temporaire par un mot de passe connu de vous seul."
        error={error}
        busy={busy}
        submitLabel="Enregistrer"
        icon={<KeyRound className="w-4 h-4" />}
        onSubmit={() => withConfirmation(form.next, () => api.changePassword(form.password, form.next))}
      >
        <Field label="Mot de passe temporaire" type="password" value={form.password} onChange={set('password')} autoComplete="current-password" autoFocus />
        <Field
          label="Nouveau mot de passe"
          type="password"
          hint={passwordHint}
          minLength={status.min_password_length}
          value={form.next}
          onChange={set('next')}
          autoComplete="new-password"
        />
        <Field label="Confirmer" type="password" value={form.confirm} onChange={set('confirm')} autoComplete="new-password" />
      </Card>
    )
  }

  const logout = () => {
    api.logout().finally(refresh)
  }
  // La clé remonte l'application à neuf quand un autre utilisateur se connecte sur le même poste.
  return <React.Fragment key={status.user.id}>{children({ user: status.user, logout })}</React.Fragment>
}
