import React, { useEffect, useState } from 'react'
import { Copy, KeyRound, UserPlus, X } from 'lucide-react'
import { api } from '../api/client'
import { ServerAccount } from '../types'

const ROLES = [
  { id: 'COLLABORATEUR', label: 'Collaborateur' },
  { id: 'EXPERT_COMPTABLE', label: 'Expert-comptable' },
]
const inputClass =
  'w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500'
const EMPTY = { username: '', full_name: '', email: '', role: 'COLLABORATEUR' }

/** Comptes de connexion du serveur du cabinet (expert-comptable uniquement). */
export const AccountsModal: React.FC<{ currentUserId: number; onClose: () => void }> = ({ currentUserId, onClose }) => {
  const [accounts, setAccounts] = useState<ServerAccount[]>([])
  const [form, setForm] = useState(EMPTY)
  const [issued, setIssued] = useState<{ username: string; password: string } | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const run = async (action?: () => Promise<any>) => {
    setBusy(true)
    setError('')
    try {
      const res = await action?.()
      if (res?.temporary_password) setIssued({ username: res.username, password: res.temporary_password })
      setAccounts(await api.listAccountsServer())
      return true
    } catch (err: any) {
      setError(err.message)
      return false
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    run()
  }, [])

  const add = async (e: React.FormEvent) => {
    e.preventDefault()
    if (await run(() => api.createAccountServer(form))) setForm(EMPTY)
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-label="Comptes du cabinet"
        onClick={(e) => e.stopPropagation()}
        className="bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 rounded-2xl w-full max-w-3xl max-h-[90vh] overflow-y-auto p-6 shadow-2xl space-y-4 text-xs"
      >
        <div className="flex items-start justify-between">
          <div>
            <h2 className="text-base font-bold text-[#14291a] dark:text-white">Comptes du cabinet</h2>
            <p className="text-[#5c7361] dark:text-slate-400">
              Chaque personne se connecte avec son propre compte : son nom signe la piste d&apos;audit.
            </p>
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
        {issued && (
          <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 flex flex-wrap items-center gap-2">
            <span>
              Mot de passe temporaire de <strong>{issued.username}</strong> :
            </span>
            <code className="font-mono font-bold text-sm select-all">{issued.password}</code>
            <button
              type="button"
              onClick={() => navigator.clipboard?.writeText(issued.password)}
              className="inline-flex items-center gap-1 font-semibold underline cursor-pointer"
            >
              <Copy className="w-3 h-3" /> Copier
            </button>
            <span className="w-full text-[11px] text-[#5c7361] dark:text-slate-400">
              Transmettez-le maintenant : il ne sera plus affiché. La personne choisira le sien à la première connexion.
            </span>
          </div>
        )}

        <table className="w-full text-left">
          <thead className="text-[10px] uppercase tracking-wider text-[#7a8f7e]">
            <tr>
              <th className="py-1.5">Personne</th>
              <th>Rôle</th>
              <th>Dernière connexion</th>
              <th className="text-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {accounts.map((a) => (
              <tr key={a.id} className={`border-t border-[#eef3e8] dark:border-forest-800 ${a.is_active ? '' : 'opacity-60'}`}>
                <td className="py-2">
                  <div className="font-semibold text-[#14291a] dark:text-white">{a.full_name}</div>
                  <div className="text-[#5c7361] dark:text-slate-400">
                    {a.username}
                    {!a.is_active && ' • désactivé'}
                  </div>
                </td>
                <td>
                  {a.role === 'DIRIGEANT' ? (
                    'Dirigeant (pas d’accès web)'
                  ) : (
                    <select
                      aria-label={`Rôle de ${a.full_name}`}
                      value={a.role}
                      disabled={busy || a.id === currentUserId}
                      onChange={(e) => run(() => api.updateAccountServer(a.id, { role: e.target.value }))}
                      className="bg-transparent border border-[#dce6d2] dark:border-forest-700 rounded-lg px-2 py-1"
                    >
                      {ROLES.map((r) => (
                        <option key={r.id} value={r.id} className="text-black">
                          {r.label}
                        </option>
                      ))}
                    </select>
                  )}
                </td>
                <td>
                  {a.last_login_at
                    ? new Date(a.last_login_at).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
                    : a.has_password
                      ? 'Jamais'
                      : 'Sans mot de passe'}
                </td>
                <td className="text-right whitespace-nowrap space-x-3">
                  {a.id !== currentUserId && a.role !== 'DIRIGEANT' && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => run(() => api.resetAccountPasswordServer(a.id))}
                      className="inline-flex items-center gap-1 font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer"
                    >
                      <KeyRound className="w-3 h-3" /> {a.has_password ? 'Réinitialiser' : 'Donner accès'}
                    </button>
                  )}
                  {a.id !== currentUserId && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => run(() => api.updateAccountServer(a.id, { is_active: !a.is_active }))}
                      className="font-semibold text-[#445949] dark:text-slate-300 hover:underline cursor-pointer"
                    >
                      {a.is_active ? 'Désactiver' : 'Réactiver'}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        <form onSubmit={add} className="p-3.5 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#e3ecd9] dark:border-forest-700 space-y-3">
          <div className="font-bold text-[#14291a] dark:text-white">Ajouter une personne</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <input required aria-label="Nom et prénom" placeholder="Nom et prénom" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} className={inputClass} />
            <input required aria-label="Identifiant" placeholder="Identifiant (prenom.nom)" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} className={inputClass} />
            <input type="email" aria-label="Email" placeholder="Email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className={inputClass} />
            <select aria-label="Rôle" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} className={inputClass}>
              {ROLES.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.label}
                </option>
              ))}
            </select>
          </div>
          <button type="submit" disabled={busy} className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50">
            <UserPlus className="w-3.5 h-3.5" /> Créer le compte
          </button>
        </form>
      </div>
    </div>
  )
}
