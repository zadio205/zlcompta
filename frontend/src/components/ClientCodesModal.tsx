import React, { useEffect, useState } from 'react'
import { Copy, KeyRound, Power, UserPlus, X } from 'lucide-react'
import { api } from '../api/client'
import { ClientAccess, ClientCode, Company } from '../types'
import { CLIENT_VIEWS } from '../utils/collect'
import { DossierPicker, ViewPicker } from './AccountsModal'

const inputClass =
  'w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500'
const primary =
  'inline-flex items-center gap-1.5 px-4 py-2 rounded-xl font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50'
const link = 'font-semibold underline cursor-pointer disabled:opacity-50'
const box = 'p-3.5 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#e3ecd9] dark:border-forest-700 space-y-3'
const muted = 'text-[#5c7361] dark:text-slate-400'

/** Le code et le code d'activation ne sont affichés qu'une fois. */
const NewCode: React.FC<{ issued: ClientCode }> = ({ issued }) => {
  const [copied, setCopied] = useState(false)
  const until = new Date(issued.expires_at).toLocaleDateString('fr-FR')
  const message = `Bonjour,\n\nVoici votre code d'accès à ZLCompta :\n${issued.code}\n\nInstallez ZLCompta sur votre Mac ou votre PC Windows, choisissez « J'ai un code d'accès » et collez ce code. Je vous donnerai à part un code d'activation à 6 chiffres.\n\nLe code ne sert qu'une fois et reste valable jusqu'au ${until}.`
  return (
    <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 space-y-2">
      <div>
        1. Envoyez ce code d&apos;accès à <strong>{issued.full_name}</strong> :
      </div>
      <code data-testid="code-acces" className="block font-mono text-[11px] break-all select-all">
        {issued.code}
      </code>
      <button type="button" onClick={() => navigator.clipboard?.writeText(message).then(() => setCopied(true))} className={`${link} inline-flex items-center gap-1`}>
        <Copy className="w-3 h-3" /> {copied ? 'Copié' : 'Copier un message prêt à envoyer'}
      </button>
      <div>
        2. Donnez à part, de vive voix ou par SMS, son code d&apos;activation :{' '}
        <strong data-testid="code-activation" className="font-mono text-sm select-all">
          {issued.activation_code}
        </strong>
      </div>
      <p className={`text-[11px] ${muted}`}>Valable une seule fois, jusqu&apos;au {until}. Ces deux codes ne seront plus affichés.</p>
    </div>
  )
}

/** Application de bureau du cabinet : ouvrir l'espace client et donner un code à chaque client. */
export const ClientCodesModal: React.FC<{ companies: Company[]; currentCompanyId?: number; onClose: () => void }> = ({ companies, currentCompanyId, onClose }) => {
  const [access, setAccess] = useState<ClientAccess | null>(null)
  const [address, setAddress] = useState('')
  const [name, setName] = useState('')
  const [dossiers, setDossiers] = useState<number[]>(currentCompanyId ? [currentCompanyId] : [])
  const [editing, setEditing] = useState<{ id: number; company_ids: number[]; shared_views: string[] } | null>(null)
  const [views, setViews] = useState<string[]>([])
  const [issued, setIssued] = useState<ClientCode | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const show = (next: ClientAccess) => {
    setAccess(next)
    setAddress(next.address)
  }
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await action()
      return true
    } catch (e: any) {
      setError(e.message)
      return false
    } finally {
      setBusy(false)
    }
  }
  const issue = (action: () => Promise<ClientCode>) =>
    run(async () => {
      setIssued(await action())
      show(await api.getClientAccess())
    })

  useEffect(() => {
    run(async () => show(await api.getClientAccess()))
  }, [])

  const toggle = (enabled: boolean) => run(async () => show(await api.setClientAccess({ enabled, address, port: access!.port })))
  const names = (ids: number[]) => companies.filter((c) => ids.includes(c.id)).map((c) => c.name).join(', ') || 'Aucun dossier'

  return (
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-label="Accès des clients par code"
        onClick={(e) => e.stopPropagation()}
        className="bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 rounded-2xl w-full max-w-2xl max-h-[90vh] overflow-y-auto p-4 md:p-6 shadow-2xl space-y-4 text-xs"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-bold text-[#14291a] dark:text-white">Accès des clients par code</h2>
            <p className={muted}>
              Le client installe ZLCompta sur son Mac ou son PC et saisit son code. Il voit les pièces demandées, ses envois et les documents partagés de son dossier. Vous
              choisissez les états comptables qu&apos;il peut lire.
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Fermer" className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-forest-800 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        {(error || access?.error) && (
          <div role="alert" className="p-2.5 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300">
            {error || access?.error}
          </div>
        )}

        {access && (
          <>
            <div className={box}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="font-bold text-[#14291a] dark:text-white">{access.open ? 'Accès ouvert' : 'Accès fermé'}</div>
                  <p className={muted}>
                    {access.open
                      ? `Vos clients vous joignent à l'adresse ${access.site.replace('https://', '')}.`
                      : 'Aucun client ne peut se connecter. Activez cet accès pour donner un premier code.'}
                  </p>
                </div>
                <button type="button" disabled={busy} onClick={() => toggle(!access.open)} className={access.open ? link : primary}>
                  {!access.open && <Power className="w-3.5 h-3.5" />} {access.open ? "Fermer l'accès" : "Activer l'accès des clients"}
                </button>
              </div>
              <p className={muted}>
                ZLCompta doit rester ouvert sur ce poste. Sans réglage, seul un client relié au même réseau que vous peut se connecter. Depuis l&apos;extérieur, il faut le VPN du
                cabinet ou une redirection du port {access.port} sur votre box.
              </p>
              <details open={!!access.address}>
                <summary className="font-semibold cursor-pointer">Adresse inscrite dans les codes</summary>
                <form
                  className="mt-2 flex gap-2"
                  onSubmit={(e) => {
                    e.preventDefault()
                    toggle(access.open)
                  }}
                >
                  <input aria-label="Adresse du cabinet" placeholder={access.network_addresses[0] || 'compta.moncabinet.fr'} value={address} onChange={(e) => setAddress(e.target.value)} className={inputClass} />
                  <button type="submit" disabled={busy} className={link}>
                    Enregistrer
                  </button>
                </form>
                <p className={`mt-1 ${muted}`}>Laissez vide pour l&apos;adresse de ce poste sur votre réseau. Un code déjà donné garde l&apos;ancienne adresse.</p>
              </details>
            </div>

            {issued && <NewCode key={issued.code} issued={issued} />}

            {access.clients.length > 0 && (
              <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {access.clients.map((c) => (
                  <li key={c.id} className="py-2.5 space-y-2">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="font-semibold text-[#14291a] dark:text-white">{c.full_name}</div>
                        <div className={muted}>{names(c.company_ids)}</div>
                        <div className={muted}>
                          {c.shared_views.length
                            ? `Peut consulter : ${CLIENT_VIEWS.filter((v) => c.shared_views.includes(v.id)).map((v) => v.label.toLowerCase()).join(', ')}`
                            : 'Aucun état comptable à consulter'}
                        </div>
                        <div className={muted}>
                          {c.devices?.length
                            ? `Dernière venue le ${new Date(c.devices.map((d) => d.last_seen_at).sort().at(-1)!).toLocaleDateString('fr-FR')}`
                            : c.invitation_expires_at && new Date(c.invitation_expires_at) > new Date()
                              ? 'Code donné, pas encore utilisé'
                              : 'Sans code valable'}
                        </div>
                      </div>
                      <div className="flex flex-wrap gap-3">
                        <button type="button" disabled={busy || !access.open} className={link} onClick={() => issue(() => api.renewClientCode(c.id))}>
                          Nouveau code
                        </button>
                        <button type="button" disabled={busy} className={link} onClick={() => setEditing(editing?.id === c.id ? null : { id: c.id, company_ids: c.company_ids, shared_views: c.shared_views })}>
                          Modifier
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          className={link}
                          onClick={() => window.confirm(`Retirer l'accès de ${c.full_name} ? Ses envois restent dans le dossier.`) && run(async () => show(await api.removeClientAccess(c.id)))}
                        >
                          Retirer l&apos;accès
                        </button>
                      </div>
                    </div>
                    {editing?.id === c.id && (
                      <div className={box}>
                        <DossierPicker noAll companies={companies} value={{ all_dossiers: false, company_ids: editing.company_ids }} onChange={(v) => setEditing({ ...editing, company_ids: v.company_ids })} />
                        <ViewPicker value={editing.shared_views} onChange={(shared_views) => setEditing({ ...editing, shared_views })} />
                        <button
                          type="button"
                          disabled={busy || editing.company_ids.length === 0}
                          className={primary}
                          onClick={async () => {
                            if (await run(async () => show(await api.setClientRights(c.id, editing.company_ids, editing.shared_views)))) setEditing(null)
                          }}
                        >
                          Enregistrer les accès
                        </button>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}

            {access.open && (
              <form
                className={box}
                onSubmit={async (e) => {
                  e.preventDefault()
                  if (await issue(() => api.addClientAccess(name, dossiers, views))) {
                    setName('')
                    setViews([])
                  }
                }}
              >
                <div className="font-bold text-[#14291a] dark:text-white">Donner un accès</div>
                <input required aria-label="Nom et prénom du client" placeholder="Nom et prénom du client" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} className={inputClass} />
                <DossierPicker noAll companies={companies} value={{ all_dossiers: false, company_ids: dossiers }} onChange={(v) => setDossiers(v.company_ids)} />
                <ViewPicker value={views} onChange={setViews} />
                <button type="submit" disabled={busy || dossiers.length === 0} className={primary}>
                  {access.clients.length ? <UserPlus className="w-3.5 h-3.5" /> : <KeyRound className="w-3.5 h-3.5" />} Créer son code
                </button>
              </form>
            )}
          </>
        )}
      </div>
    </div>
  )
}
