import React, { useEffect, useState } from 'react'
import { Building2, Copy, KeyRound, Link2, X } from 'lucide-react'
import { api } from '../api/client'
import { Invitation, PortalCabinet } from '../types'
import { InvitationLink } from './InvitationLink'
import { sendsMail } from '../utils/rights'

const inputClass =
  'w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500'
const actionClass = 'inline-flex items-center gap-1 font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer disabled:opacity-50'
const muted = 'text-[#5c7361] dark:text-slate-400'
const ROLES: Record<string, string> = { EXPERT_COMPTABLE: 'Expert-comptable', COLLABORATEUR: 'Collaborateur', DIRIGEANT: 'Client' }
const BUSINESS_ROLES: Record<string, string> = { EXPERT_COMPTABLE: 'Administrateur', COLLABORATEUR: "Membre de l'équipe" }
const EMPTY = { name: '', contact_name: '', email: '', hosting: 'PORTAIL' as PortalCabinet['hosting'], usage: 'CABINET' as PortalCabinet['usage'] }
const when = (iso: string) => new Date(iso).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })

/** Écran du propriétaire du logiciel : cabinets et entreprises invités, et leurs personnes, jamais leurs dossiers. */
export const CabinetsModal: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const [cabinets, setCabinets] = useState<PortalCabinet[] | null>(null)
  const [form, setForm] = useState(EMPTY)
  const [invitation, setInvitation] = useState<Invitation | null>(null)
  const [attachKey, setAttachKey] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const run = async (action?: () => Promise<any>) => {
    setBusy(true)
    setError('')
    try {
      const res = await action?.()
      if (res?.invitation || res?.attach_key) {
        setInvitation(res.invitation || null)
        setAttachKey(res.attach_key || '')
      }
      setCabinets(await api.listCabinets())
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

  const business = form.usage === 'ENTREPRISE'
  const command = `python server_entry.py server rattacher ${window.location.origin} ${attachKey}`

  return (
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-label="Espaces invités"
        onClick={(e) => e.stopPropagation()}
        className="bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 rounded-2xl w-full max-w-3xl max-h-[90vh] overflow-y-auto p-4 md:p-6 shadow-2xl space-y-4 text-xs"
      >
        <div className="flex items-start justify-between">
          <div>
            <h2 className="text-base font-bold text-[#14291a] dark:text-white">Espaces invités</h2>
            <p className={muted}>Vous voyez les personnes qui utilisent ZLCompta. Leurs données ne vous sont pas accessibles.</p>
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
        {attachKey && (
          <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 space-y-2">
            <div>Commande à lancer sur le serveur du cabinet, une fois ZLCompta installé :</div>
            <code className="block font-mono text-[11px] break-all select-all">{command}</code>
            <button type="button" onClick={() => navigator.clipboard?.writeText(command)} className="inline-flex items-center gap-1 font-semibold underline cursor-pointer">
              <Copy className="w-3 h-3" /> Copier
            </button>
            <p className={`text-[11px] ${muted}`}>
              Affichée une seule fois. Son serveur enverra la liste des personnes, jamais les dossiers. Le cabinet crée lui-même ses liens d&apos;invitation.
            </p>
          </div>
        )}

        {!cabinets && !error && <p className={muted}>Chargement...</p>}
        {cabinets?.length === 0 && <p className={muted}>Aucun espace pour l&apos;instant.</p>}
        {cabinets?.map((c) => {
          const entered = c.users.some((u) => u.last_seen_at)
          return (
            <section key={c.slug} aria-label={c.name} className="rounded-2xl border border-[#e3ecd9] dark:border-forest-700 p-3.5 space-y-2">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="font-bold text-sm text-[#14291a] dark:text-white">{c.name}</div>
                  <div className={muted}>
                    {c.usage === 'ENTREPRISE' ? 'Entreprise (CRM)' : 'Cabinet'} • {c.hosting === 'PORTAIL' ? 'hébergé sur ce site' : 'hébergé au cabinet'}
                    {c.suspended_at ? ' • suspendu' : ''}
                    {c.hosting === 'CABINET' && (c.reported_at ? ` • liste reçue le ${when(c.reported_at)}` : ' • pas encore rattaché')}
                  </div>
                </div>
                <div className="flex flex-wrap gap-3">
                  {c.hosting === 'PORTAIL' && !c.suspended_at && !entered && c.available && (
                    <button type="button" disabled={busy} className={actionClass} onClick={() => run(() => api.renewCabinetLink(c.slug, { contact_name: c.contact_name, email: c.email }))}>
                      <Link2 className="w-3 h-3" /> Nouveau lien
                    </button>
                  )}
                  {c.hosting === 'CABINET' && !c.suspended_at && (
                    <button type="button" disabled={busy} className={actionClass} onClick={() => run(() => api.renewCabinetKey(c.slug))}>
                      <KeyRound className="w-3 h-3" /> Nouvelle clé
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={busy}
                    className={actionClass}
                    onClick={() => {
                      if (c.suspended_at || window.confirm(c.hosting === 'PORTAIL' ? `Couper l'accès de ${c.name} ? Ses données sont conservées.` : `Ne plus recevoir la liste de ${c.name} ? Son serveur continue de fonctionner.`))
                        run(() => api.suspendCabinet(c.slug, !c.suspended_at))
                    }}
                  >
                    {c.suspended_at ? 'Rétablir' : 'Suspendre'}
                  </button>
                </div>
              </div>
              {!c.available && <p className="text-amber-700 dark:text-amber-300">Cet espace ne répond pas. Rechargez dans un instant.</p>}
              {c.users.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[420px] text-left">
                    <thead className="text-[10px] uppercase tracking-wider text-[#7a8f7e]">
                      <tr>
                        <th className="py-1">Personne</th>
                        <th>Rôle</th>
                        <th>Dernière venue</th>
                      </tr>
                    </thead>
                    <tbody>
                      {c.users.map((u, i) => (
                        <tr key={i} className={`border-t border-[#eef3e8] dark:border-forest-800 ${u.is_active ? '' : 'opacity-60'}`}>
                          <td className="py-1.5 font-semibold">{u.full_name}</td>
                          <td>{(c.usage === 'ENTREPRISE' ? BUSINESS_ROLES : ROLES)[u.role] || u.role}</td>
                          <td>{!u.is_active ? 'Désactivé' : u.last_seen_at ? when(u.last_seen_at) : 'Invitation en attente'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )
        })}

        <form
          onSubmit={async (e) => {
            e.preventDefault()
            if (await run(() => api.addCabinet(form))) setForm(EMPTY)
          }}
          className="p-3.5 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#e3ecd9] dark:border-forest-700 space-y-3"
        >
          <div className="font-bold text-[#14291a] dark:text-white">Inviter un cabinet ou une entreprise</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <select aria-label="Type d'espace" value={form.usage} onChange={(e) => setForm({ ...form, usage: e.target.value as PortalCabinet['usage'], hosting: 'PORTAIL' })} className={`${inputClass} sm:col-span-2`}>
              <option value="CABINET">Cabinet comptable</option>
              <option value="ENTREPRISE">Entreprise, TPE ou PME (CRM)</option>
            </select>
            <input required aria-label={business ? "Nom de l'entreprise" : 'Nom du cabinet'} placeholder={business ? "Nom de l'entreprise" : 'Nom du cabinet'} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className={inputClass} />
            <input required aria-label={business ? 'Nom du dirigeant' : "Nom de l'expert-comptable"} placeholder={business ? 'Nom du dirigeant' : "Nom de l'expert-comptable"} value={form.contact_name} onChange={(e) => setForm({ ...form, contact_name: e.target.value })} className={inputClass} />
            <input type="email" required={sendsMail() && form.hosting === 'PORTAIL'} aria-label="Email" placeholder="Email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className={inputClass} />
            {!business && <select aria-label="Hébergement" value={form.hosting} onChange={(e) => setForm({ ...form, hosting: e.target.value as PortalCabinet['hosting'] })} className={inputClass}>
              <option value="PORTAIL">Hébergé sur ce site</option>
              <option value="CABINET">Hébergé au cabinet, sur son serveur</option>
            </select>}
          </div>
          <button type="submit" disabled={busy} className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50">
            <Building2 className="w-3.5 h-3.5" /> {busy ? 'En cours...' : business ? "Inviter l'entreprise" : 'Inviter le cabinet'}
          </button>
        </form>
      </div>
    </div>
  )
}
