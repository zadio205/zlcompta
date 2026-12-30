import React, { useCallback, useEffect, useState } from 'react'
import { KeyRound, LogIn, RefreshCw, ShieldCheck } from 'lucide-react'
import { api, AUTH_REQUIRED_EVENT } from '../api/client'
import { AuthStatus, LocalUser } from '../types'
import { rememberRights } from '../utils/rights'
import { Card, Field } from './GateCard'
import { InvitationGate } from './InvitationGate'
import { CabinetLinkFooter } from './JoinCabinet'

export interface ServerSession {
  user: LocalUser
  logout: () => void
  /** Accès par lien d'invitation, sans mot de passe. */
  byInvitation: boolean
  /** Propriétaire du logiciel, dans l'espace de démonstration du portail web. */
  managesCabinets: boolean
  /** Application installée, reliée au cabinet par un code d'accès. */
  throughApp: boolean
  /** Espace d'une TPE ou PME sur le portail web : fixé à sa création. */
  usage: 'CABINET' | 'ENTREPRISE'
}

const hasInvitation = () => window.location.hash.includes('invitation=')

export const AuthGate: React.FC<{ children: (session: ServerSession | null) => React.ReactNode }> = ({ children }) => {
  const [status, setStatus] = useState<AuthStatus | null>(null)
  const [form, setForm] = useState({ code: '', username: '', full_name: '', email: '', password: '', next: '', confirm: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  // Un lien d'invitation passe avant une session déjà ouverte : il peut venir d'un autre cabinet
  const [invited, setInvited] = useState(hasInvitation)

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
    const onLink = () => hasInvitation() && setInvited(true)
    window.addEventListener(AUTH_REQUIRED_EVENT, refresh)
    window.addEventListener('hashchange', onLink)
    return () => {
      window.removeEventListener(AUTH_REQUIRED_EVENT, refresh)
      window.removeEventListener('hashchange', onLink)
    }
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

  if (status.unreachable)
    return (
      <Card title="Cabinet injoignable" intro={status.unreachable} error="" busy={busy} submitLabel="Réessayer" icon={<RefreshCw className="w-4 h-4" />} onSubmit={() => run(async () => {})} footer={<CabinetLinkFooter />} />
    )

  if (status.by_invitation && (!status.user || invited)) {
    const enter = async () => {
      await refresh()
      setInvited(false)
    }
    return <InvitationGate status={status} onEntered={enter} />
  }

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
  return <React.Fragment key={status.user.id}>{children({ user: status.user, logout, byInvitation: !!status.by_invitation, managesCabinets: !!status.manages_cabinets, throughApp: !!status.through_app, usage: status.usage || 'CABINET' })}</React.Fragment>
}
