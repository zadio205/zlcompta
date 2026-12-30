import React, { Fragment, useEffect, useState } from 'react'
import { Copy, KeyRound, Link2, UserPlus, X } from 'lucide-react'
import { api } from '../api/client'
import { Company, Invitation, ServerAccount } from '../types'
import { InvitationLink } from './InvitationLink'
import { CLIENT_VIEWS } from '../utils/collect'
import { sendsMail } from '../utils/rights'

const ROLES = [
  { id: 'COLLABORATEUR', label: 'Collaborateur' },
  { id: 'EXPERT_COMPTABLE', label: 'Expert-comptable' },
]
const CLIENT = { id: 'DIRIGEANT', label: 'Client (espace client seulement)' }
const BUSINESS_ROLES = [
  { id: 'COLLABORATEUR', label: "Membre de l'équipe" },
  { id: 'EXPERT_COMPTABLE', label: 'Administrateur' },
]
const inputClass =
  'w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500'
const EMPTY = { username: '', full_name: '', email: '', role: 'COLLABORATEUR', all_dossiers: false, company_ids: [] as number[], can_validate: false, shared_views: [] as string[] }

interface Access {
  all_dossiers: boolean
  company_ids: number[]
}

/** Choix des dossiers visibles par un collaborateur ou un client. */
export const DossierPicker: React.FC<{ companies: Company[]; value: Access; onChange: (v: Access) => void; noAll?: boolean }> = ({ companies, value, onChange, noAll }) => {
  const [search, setSearch] = useState('')
  const wanted = search.trim().toLowerCase()
  const shown = wanted ? companies.filter((c) => c.name.toLowerCase().includes(wanted) || c.siren.includes(wanted)) : companies
  const toggle = (id: number) =>
    onChange({
      ...value,
      company_ids: value.company_ids.includes(id) ? value.company_ids.filter((x) => x !== id) : [...value.company_ids, id],
    })
  return (
    <div className="space-y-2">
      {!noAll && (
        <label className="flex items-center gap-2 font-semibold cursor-pointer">
          <input type="checkbox" checked={value.all_dossiers} onChange={(e) => onChange({ ...value, all_dossiers: e.target.checked })} />
          Tous les dossiers, y compris ceux créés plus tard
        </label>
      )}
      {(noAll || !value.all_dossiers) && (
        <>
          {companies.length > 8 && (
            <input aria-label="Chercher un dossier" placeholder="Chercher un dossier" value={search} onChange={(e) => setSearch(e.target.value)} className={inputClass} />
          )}
          <div className="max-h-44 overflow-y-auto grid grid-cols-1 sm:grid-cols-2 gap-x-3 gap-y-1.5">
            {shown.map((c) => (
              <label key={c.id} className="flex items-center gap-2 cursor-pointer min-w-0">
                <input type="checkbox" checked={value.company_ids.includes(c.id)} onChange={() => toggle(c.id)} />
                <span className="truncate">{c.name}</span>
              </label>
            ))}
            {companies.length === 0 && <span className="text-[#5c7361] dark:text-slate-400">Aucun dossier dans la base.</span>}
          </div>
        </>
      )}
    </div>
  )
}

/** États comptables qu'un client peut lire. Rien n'est coché au départ. */
export const ViewPicker: React.FC<{ value: string[]; onChange: (v: string[]) => void }> = ({ value, onChange }) => (
  <fieldset className="space-y-1.5">
    <legend className="font-semibold text-[#445949] dark:text-slate-300">Ce qu&apos;il peut consulter, en lecture seule</legend>
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-3 gap-y-1.5">
      {CLIENT_VIEWS.map((v) => (
        <label key={v.id} className="flex items-start gap-2 cursor-pointer min-w-0">
          <input type="checkbox" className="mt-0.5" checked={value.includes(v.id)} onChange={(e) => onChange(e.target.checked ? [...value, v.id] : value.filter((x) => x !== v.id))} />
          <span>
            {v.label}
            {v.hint && <span className="text-[#5c7361] dark:text-slate-400"> ({v.hint})</span>}
          </span>
        </label>
      ))}
    </div>
    <p className="text-[#5c7361] dark:text-slate-400">Sans case cochée, il voit seulement les pièces demandées, ses envois et les documents partagés.</p>
  </fieldset>
)

const Devices: React.FC<{ account: ServerAccount; busy: boolean; onRemove: (id: number, label: string) => void }> = ({ account, busy, onRemove }) => (
  <div className="space-y-1 py-1">
    {account.devices?.map((d) => (
      <div key={d.id} title={`Vu le ${new Date(d.last_seen_at).toLocaleString('fr-FR')}`}>
        {d.label}
        {d.protected && ' • protégé'}{' '}
        <button type="button" disabled={busy} onClick={() => onRemove(d.id, d.label)} className="font-semibold underline cursor-pointer">
          Retirer
        </button>
      </div>
    ))}
    {account.invitation_expires_at && (
      <div className="text-[#5c7361] dark:text-slate-400">
        {new Date(account.invitation_expires_at) < new Date() ? 'Lien expiré' : `Lien en attente, jusqu'au ${new Date(account.invitation_expires_at).toLocaleDateString('fr-FR')}`}
      </div>
    )}
    {!account.devices?.length && !account.invitation_expires_at && 'Aucun'}
  </div>
)

/** Comptes de connexion du serveur du cabinet, ou de l'espace d'une entreprise, qui n'a ni clients à recevoir ni dossiers à répartir. */
export const AccountsModal: React.FC<{ companies: Company[]; currentUserId: number; byInvitation?: boolean; business?: boolean; onClose: () => void }> = ({ companies, currentUserId, byInvitation, business, onClose }) => {
  const title = business ? 'Équipe et accès' : 'Comptes du cabinet'
  const roles = business ? BUSINESS_ROLES : ROLES
  const [accounts, setAccounts] = useState<ServerAccount[]>([])
  const [form, setForm] = useState(EMPTY)
  const [issued, setIssued] = useState<{ username: string; password: string } | null>(null)
  const [invitation, setInvitation] = useState<Invitation | null>(null)
  const [recovery, setRecovery] = useState('')
  const [editing, setEditing] = useState<({ userId: number; shared_views: string[] } & Access) | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const run = async (action?: () => Promise<any>) => {
    setBusy(true)
    setError('')
    try {
      const res = await action?.()
      if (res?.temporary_password) setIssued({ username: res.username, password: res.temporary_password })
      if (res?.invitation) setInvitation(res.invitation)
      if (res?.recovery_code) setRecovery(res.recovery_code)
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
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
        className="bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 rounded-2xl w-full max-w-3xl max-h-[90vh] overflow-y-auto p-4 md:p-6 shadow-2xl space-y-4 text-xs"
      >
        <div className="flex items-start justify-between">
          <div>
            <h2 className="text-base font-bold text-[#14291a] dark:text-white">{title}</h2>
            <p className="text-[#5c7361] dark:text-slate-400">
              {business
                ? "Chacun entre par son lien personnel, puis avec son code à 6 chiffres. Seul un administrateur gère les accès et les sauvegardes."
                : byInvitation
                ? "Collaborateurs et clients : chacun entre par son lien personnel, puis avec son code à 6 chiffres. Son nom signe la piste d'audit."
                : "Collaborateurs et clients : chacun se connecte avec son propre compte, son nom signe la piste d'audit."}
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
        {invitation && <InvitationLink key={invitation.token} invitation={invitation} />}
        {recovery && (
          <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 space-y-1">
            <div>Votre nouveau code de secours. Il remplace le précédent et ne sera plus affiché :</div>
            <code className="block font-mono font-bold text-sm break-all select-all">{recovery}</code>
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

        <div className="overflow-x-auto">
        <table className="w-full min-w-[600px] text-left">
          <thead className="text-[10px] uppercase tracking-wider text-[#7a8f7e]">
            <tr>
              <th className="py-1.5">Personne</th>
              <th>Rôle</th>
              {!business && <th>Dossiers</th>}
              <th>{byInvitation ? 'Appareils' : 'Dernière connexion'}</th>
              <th className="text-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {accounts.map((a) => (
              <Fragment key={a.id}>
              <tr className={`border-t border-[#eef3e8] dark:border-forest-800 ${a.is_active ? '' : 'opacity-60'}`}>
                <td className="py-2">
                  <div className="font-semibold text-[#14291a] dark:text-white">{a.full_name}</div>
                  <div className="text-[#5c7361] dark:text-slate-400">
                    {byInvitation ? a.email : a.username}
                    {!a.is_active && ' • désactivé'}
                  </div>
                </td>
                <td>
                  {a.role === 'DIRIGEANT' ? (
                    'Client'
                  ) : (
                    <select
                      aria-label={`Rôle de ${a.full_name}`}
                      value={a.role}
                      disabled={busy || a.id === currentUserId}
                      onChange={(e) => run(() => api.updateAccountServer(a.id, { role: e.target.value }))}
                      className="bg-transparent border border-[#dce6d2] dark:border-forest-700 rounded-lg px-2 py-1"
                    >
                      {roles.map((r) => (
                        <option key={r.id} value={r.id} className="text-black">
                          {r.label}
                        </option>
                      ))}
                    </select>
                  )}
                  {!business && a.role === 'COLLABORATEUR' && a.has_password && (
                    <label className="flex items-center gap-1.5 mt-1 cursor-pointer" title="Peut valider les écritures et verrouiller la TVA">
                      <input
                        type="checkbox"
                        aria-label={`Droit de valider de ${a.full_name}`}
                        checked={!!a.can_validate}
                        disabled={busy}
                        onChange={(e) => run(() => api.updateAccountServer(a.id, { can_validate: e.target.checked }))}
                      />
                      Peut valider
                    </label>
                  )}
                </td>
                {!business && <td>
                  {a.role === 'EXPERT_COMPTABLE' ? (
                    'Tous'
                  ) : !a.has_password ? (
                    'À définir'
                  ) : (
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={`Dossiers de ${a.full_name}`}
                      onClick={() =>
                        setEditing(editing?.userId === a.id ? null : { userId: a.id, all_dossiers: a.all_dossiers, company_ids: a.company_ids, shared_views: a.shared_views })
                      }
                      className="font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer"
                    >
                      {a.all_dossiers ? 'Tous' : a.company_ids.length === 0 ? 'Aucun' : `${a.company_ids.length} dossier${a.company_ids.length > 1 ? 's' : ''}`}
                    </button>
                  )}
                  {a.role === 'DIRIGEANT' && a.shared_views.length > 0 && (
                    <div className="text-[#5c7361] dark:text-slate-400">
                      {a.shared_views.length} état{a.shared_views.length > 1 ? 's' : ''} à consulter
                    </div>
                  )}
                </td>}
                <td>
                  {byInvitation ? (
                    <Devices
                      account={a}
                      busy={busy}
                      onRemove={(id, label) => {
                        if (window.confirm(`Retirer l'accès de ${label} (${a.full_name}) ?`)) run(() => api.removeDevice(a.id, id))
                      }}
                    />
                  ) : a.last_login_at
                    ? new Date(a.last_login_at).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
                    : a.has_password
                      ? 'Jamais'
                      : 'Sans mot de passe'}
                </td>
                <td className="text-right whitespace-nowrap space-x-3">
                  {byInvitation && a.is_active && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        const email = sendsMail() && !a.email ? window.prompt(`Adresse e-mail de ${a.full_name}, pour recevoir le code d'activation :`) : ''
                        if (email !== null) run(() => api.inviteAgain(a.id, email))
                      }}
                      className="inline-flex items-center gap-1 font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer"
                    >
                      <Link2 className="w-3 h-3" /> {a.devices?.length ? 'Autre appareil' : 'Nouveau lien'}
                    </button>
                  )}
                  {!byInvitation && a.id !== currentUserId && (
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
              {editing?.userId === a.id && (
                <tr>
                  <td colSpan={5} className="pb-3">
                    <div className="p-3 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#e3ecd9] dark:border-forest-700 space-y-3">
                      <DossierPicker noAll={a.role === 'DIRIGEANT'} companies={companies} value={editing} onChange={(v) => setEditing({ ...editing, ...v })} />
                      {a.role === 'DIRIGEANT' && <ViewPicker value={editing.shared_views} onChange={(shared_views) => setEditing({ ...editing, shared_views })} />}
                      <button
                        type="button"
                        disabled={busy}
                        onClick={async () => {
                          const { all_dossiers, company_ids, shared_views } = editing
                          if (await run(() => api.updateAccountServer(a.id, { all_dossiers, company_ids, shared_views }))) setEditing(null)
                        }}
                        className="px-3 py-1.5 rounded-xl font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50"
                      >
                        {a.role === 'DIRIGEANT' ? 'Enregistrer les accès' : 'Enregistrer les dossiers'}
                      </button>
                    </div>
                  </td>
                </tr>
              )}
              </Fragment>
            ))}
          </tbody>
        </table>
        </div>

        {byInvitation && (
          <button type="button" disabled={busy} onClick={() => run(api.renewRecoveryCode)} className="inline-flex items-center gap-1 font-semibold underline cursor-pointer">
            <KeyRound className="w-3 h-3" /> Refaire mon code de secours
          </button>
        )}

        <form onSubmit={add} className="p-3.5 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#e3ecd9] dark:border-forest-700 space-y-3">
          <div className="font-bold text-[#14291a] dark:text-white">{byInvitation ? 'Inviter une personne' : 'Ajouter une personne'}</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <input required aria-label="Nom et prénom" placeholder="Nom et prénom" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} className={inputClass} />
            {!byInvitation && <input required aria-label="Identifiant" placeholder="Identifiant (prenom.nom)" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} className={inputClass} />}
            <input type="email" required={sendsMail()} aria-label="Email" placeholder="Email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className={inputClass} />
            <select aria-label="Rôle" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value, all_dossiers: false, can_validate: false, shared_views: [] })} className={inputClass}>
              {(business ? roles : [...ROLES, CLIENT]).map((r) => (
                <option key={r.id} value={r.id}>
                  {r.label}
                </option>
              ))}
            </select>
          </div>
          {!business && form.role !== 'EXPERT_COMPTABLE' && (
            <div className="space-y-1.5">
              <div className="font-semibold text-[#445949] dark:text-slate-300">Dossiers visibles</div>
              <DossierPicker noAll={form.role === 'DIRIGEANT'} companies={companies} value={form} onChange={({ all_dossiers, company_ids }) => setForm({ ...form, all_dossiers, company_ids })} />
              {form.role === 'DIRIGEANT' ? (
                <ViewPicker value={form.shared_views} onChange={(shared_views) => setForm({ ...form, shared_views })} />
              ) : (
                <label className="flex items-center gap-2 font-semibold cursor-pointer pt-1">
                  <input type="checkbox" checked={form.can_validate} onChange={(e) => setForm({ ...form, can_validate: e.target.checked })} />
                  Peut valider les écritures et verrouiller la TVA
                </label>
              )}
            </div>
          )}
          <button type="submit" disabled={busy} className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50">
            <UserPlus className="w-3.5 h-3.5" /> {byInvitation ? 'Inviter' : 'Créer le compte'}
          </button>
        </form>
      </div>
    </div>
  )
}
