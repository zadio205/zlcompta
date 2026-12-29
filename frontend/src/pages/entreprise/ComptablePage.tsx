import React, { useEffect, useState } from 'react'
import { AlertTriangle, Link2, Pause, Play, RotateCcw, Send, Unlink } from 'lucide-react'
import { fmtEur } from '../../api/client'
import { AccountantCode, AccountantLink, AccountantSettings, crm, SendingStatus } from '../../api/entreprise'
import { card, danger, Empty, Field, field, frDate, muted, PageTitle, plural, primary, secondary, TextField, useAction } from '../../components/entreprise/ui'
import { Company, PageId } from '../../types'

const STATUS: Record<SendingStatus, [string, string]> = {
  RECUE: ['Reçue par le cabinet', 'bg-[#eef3e8] dark:bg-forest-800'],
  ACCEPTEE: ['Acceptée', 'bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200'],
  REFUSEE: ['Refusée', 'bg-red-50 dark:bg-red-950/40 text-red-700 dark:text-red-300'],
  ERREUR: ['Non envoyée', 'bg-red-50 dark:bg-red-950/40 text-red-700 dark:text-red-300'],
}
const KIND = { ACHAT: 'Achat', VENTE: 'Vente' }
const moment = (iso: string) => new Date(iso).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
const settingsOf = (s: AccountantLink): AccountantSettings => ({ dossier_id: s.dossier_id, since: s.since, purchases: s.purchases, sales: s.sales, active: s.active })

const Warning: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <p role="alert" className="p-3 rounded-xl border border-amber-300 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/30 text-amber-900 dark:text-amber-200 flex items-start gap-2">
    <AlertTriangle className="w-4 h-4 shrink-0" /><span>{children}</span>
  </p>
)

/** Deux étapes, comme chez le cabinet : le code d'accès, puis le code d'activation remis à part. */
const ConnectSection: React.FC<{ company: Company; onLinked: (s: AccountantLink) => void }> = ({ company, onLinked }) => {
  const [code, setCode] = useState('')
  const [activation, setActivation] = useState('')
  const [known, setKnown] = useState<AccountantCode | null>(null)
  const { busy, run, notices } = useAction()

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      if (known) onLinked(await crm.connectAccountant(company.id, code, activation))
      else setKnown(await crm.checkAccountantCode(company.id, code))
    })
  }
  return (
    <form onSubmit={submit} className={`${card} p-4 space-y-3 max-w-2xl`}>
      <h2 className="text-sm font-bold">Relier mon entreprise à mon cabinet</h2>
      {notices}
      <p className={muted}>Votre cabinet doit utiliser ZLCompta. Demandez-lui un code d’accès : il le crée dans « Espace Client &amp; Pièces », bouton « Donner un code d’accès ».</p>
      <Field label="Code d’accès">
        {(id) => <textarea id={id} required rows={3} readOnly={!!known} value={code} onChange={(e) => setCode(e.target.value)} placeholder="ZLC-…" autoComplete="off" spellCheck={false} className={`${field} font-mono break-all`} />}
      </Field>
      {known && (
        <>
          <p role="status">
            Code reconnu : accès donné par <strong>{known.invited_by || 'votre cabinet'}</strong> à <strong>{known.full_name}</strong>.{' '}
            {known.by_mail ? `Le code d’activation vient d’être envoyé à ${known.email}.` : 'Saisissez le code d’activation à 6 chiffres que votre cabinet vous a donné à part.'}
          </p>
          <TextField label="Code d’activation" value={activation} onChange={setActivation} required inputMode="numeric" autoComplete="one-time-code" maxLength={10} className="max-w-48" />
        </>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={primary}><Link2 className="w-3.5 h-3.5" /> {known ? 'Relier mon entreprise' : 'Vérifier le code'}</button>
        {known && <button type="button" disabled={busy} onClick={() => { setKnown(null); setActivation('') }} className={secondary}>Changer de code</button>}
      </div>
      <p className={muted}>Rien n’est envoyé à cette étape : vous choisirez ensuite quelles factures partent, et depuis quelle date.</p>
    </form>
  )
}

export const ComptablePage: React.FC<{ company: Company; onNavigate: (p: PageId) => void }> = ({ company, onNavigate }) => {
  const [state, setState] = useState<AccountantLink | null>(null)
  const [draft, setDraft] = useState<AccountantSettings | null>(null)
  const { busy, run, notices, setError } = useAction()

  const show = (s: AccountantLink) => { setState(s); setDraft(settingsOf(s)) }
  useEffect(() => {
    let gone = false
    crm.accountant(company.id).then((s) => !gone && show(s)).catch((e) => setError(e.message))
    return () => { gone = true }
  }, [company.id])

  // L'envoi se fait en arrière-plan : la liste suit, sans toucher aux réglages en cours de saisie
  const following = !!state?.active && !busy
  useEffect(() => {
    if (!following) return
    let gone = false
    const timer = setInterval(() => crm.accountant(company.id).then((s) => !gone && setState(s)).catch(() => undefined), 5000)
    return () => { gone = true; clearInterval(timer) }
  }, [company.id, following])

  if (!state || !draft) return <>{notices}<Empty>Ouverture…</Empty></>

  const save = (changes: Partial<AccountantSettings>, done = '') => run(async () => { show(await crm.saveAccountant(company.id, { ...draft, ...changes })); return done })
  /** Tant que rien n'est activé, un réglage change aussitôt l'aperçu. Ensuite, il attend le bouton. */
  const change = (changes: Partial<AccountantSettings>) => {
    const next = { ...draft, ...changes }
    setDraft(next)
    if (!state.active && next.since >= '2000-01-01') save(changes)
  }
  const changed = JSON.stringify(draft) !== JSON.stringify(settingsOf(state))

  const disconnect = () => {
    if (window.confirm('Se déconnecter du cabinet ? Plus aucune facture ne partira. Votre cabinet garde celles qu’il a reçues.')) run(async () => { show(await crm.disconnectAccountant(company.id)); return 'Entreprise déconnectée du cabinet.' })
  }
  const sendNow = () => run(async () => {
    const s = await crm.sendToAccountant(company.id)
    show(s)
    if (s.problem) throw new Error(s.problem)
    return s.waiting_count ? 'Envoi en cours : la suite part en arrière-plan.' : 'Tout est envoyé.'
  })

  return (
    <div className="space-y-4 text-xs">
      <PageTitle title="Mon comptable" text="Vos factures d’achat et de vente partent seules vers votre cabinet d’expertise comptable.">
        {state.linked && state.active && !state.access_removed && <button type="button" disabled={busy} onClick={sendNow} className={primary}><Send className="w-3.5 h-3.5" /> Envoyer maintenant</button>}
      </PageTitle>
      {notices}
      {state.problem && <Warning>{state.problem}{state.linked && !state.access_removed && state.active && ' ZLCompta réessaie tout seul, rien n’est perdu.'}</Warning>}
      {(!state.linked || state.access_removed) && <ConnectSection company={company} onLinked={show} />}

      {state.linked && (
        <>
          <section className={`${card} p-4 space-y-3`}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h2 className="text-sm font-bold">{state.access_removed ? 'Envoi arrêté' : state.active ? 'Envoi automatique activé' : 'Envoi automatique arrêté'}</h2>
                <p className={muted}>
                  {state.dossier_name ? `Dossier « ${state.dossier_name} » chez votre cabinet.` : 'Choisissez votre dossier chez votre cabinet.'}{' '}
                  {state.last_success_at ? `Dernier échange le ${moment(state.last_success_at)}.` : 'Aucun échange pour le moment.'}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                {state.active
                  ? <button type="button" disabled={busy} onClick={() => save({ ...settingsOf(state), active: false }, 'Envoi suspendu. Rien ne part jusqu’à ce que vous le repreniez.')} className={secondary}><Pause className="w-3.5 h-3.5" /> Suspendre</button>
                  : <button type="button" disabled={busy || draft.dossier_id === null || state.access_removed} onClick={() => save({ active: true }, 'Envoi automatique activé.')} className={primary}><Play className="w-3.5 h-3.5" /> Activer l’envoi automatique</button>}
                <button type="button" disabled={busy} onClick={disconnect} className={danger}><Unlink className="w-3.5 h-3.5" /> Se déconnecter</button>
              </div>
            </div>
            <form onSubmit={(e) => { e.preventDefault(); save({}, 'Réglages enregistrés.') }} className="flex flex-wrap items-end gap-4">
              {(state.dossiers.length > 1 || state.dossier_id === null) && (
                <Field label="Dossier chez le cabinet">
                  {(id) => (
                    <select id={id} value={draft.dossier_id ?? ''} onChange={(e) => change({ dossier_id: Number(e.target.value) || null })} className={field}>
                      <option value="">À choisir…</option>
                      {state.dossiers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                    </select>
                  )}
                </Field>
              )}
              <TextField label="Factures datées à partir du" type="date" required value={draft.since} onChange={(since) => change({ since })} />
              <label className="inline-flex items-center gap-2 py-1.5"><input type="checkbox" checked={draft.purchases} onChange={(e) => change({ purchases: e.target.checked })} /> Factures d’achat</label>
              <label className="inline-flex items-center gap-2 py-1.5"><input type="checkbox" checked={draft.sales} onChange={(e) => change({ sales: e.target.checked })} /> Factures de vente</label>
              {state.active && changed && <button type="submit" disabled={busy} className={secondary}>Enregistrer les réglages</button>}
            </form>
          </section>

          <section className={`${card} p-4 space-y-2`}>
            <h2 className="text-sm font-bold">{state.waiting_count ? `${plural(state.waiting_count, 'facture')} à envoyer` : 'Rien à envoyer'}</h2>
            {!state.active && state.waiting_count > 0 && <p className={muted}>Elles partiront quand vous activerez l’envoi.</p>}
            <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 max-h-64 overflow-y-auto">
              {state.waiting.map((d, i) => (
                <li key={i} className="py-2 flex justify-between gap-3">
                  <span className="min-w-0 break-words"><span className={muted}>{KIND[d.kind]}</span> <strong>{d.label}</strong>, {frDate(d.issue_date)}</span>
                  <span className="num whitespace-nowrap">{fmtEur(d.amount_ttc)}</span>
                </li>
              ))}
            </ul>
            {state.without_file > 0 && (
              <p className="flex flex-wrap items-center gap-2">
                {plural(state.without_file, 'facture')} d’achat sans document : {state.without_file > 1 ? 'elles ne partiront pas' : 'elle ne partira pas'} tant que le PDF ou la photo n’est pas ajouté.
                <button type="button" onClick={() => onNavigate('e_achats')} className={secondary}>Voir les factures d’achat</button>
              </p>
            )}
            {state.credit_notes > 0 && <p>{plural(state.credit_notes, 'avoir')} de vente sur la période : ZLCompta n’en fait pas encore de PDF. Prévenez votre cabinet vous-même.</p>}
          </section>

          <section className={`${card} p-4 min-w-0`}>
            <h2 className="text-sm font-bold mb-2">Factures envoyées</h2>
            {state.sent.length === 0 ? <Empty>Aucun envoi pour le moment.</Empty> : (
              <div className="overflow-x-auto">
                <table className="w-full text-left">
                  <thead><tr className={muted}>{['Facture', 'Date', 'Montant TTC', 'Envoyée le', 'Réponse du cabinet', ''].map((h) => <th key={h} className={`py-2 pr-3 font-semibold ${h === 'Montant TTC' ? 'text-right' : ''}`}>{h || <span className="sr-only">Actions</span>}</th>)}</tr></thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {state.sent.map((d) => (
                      <tr key={d.id}>
                        <td className="py-2 pr-3"><strong>{d.label}</strong><span className={`block ${muted}`}>{KIND[d.kind]}</span></td>
                        <td className="py-2 pr-3 whitespace-nowrap">{frDate(d.issue_date)}</td>
                        <td className="py-2 pr-3 text-right num whitespace-nowrap">{fmtEur(d.amount_ttc)}</td>
                        <td className="py-2 pr-3 whitespace-nowrap">{d.status === 'ERREUR' ? '' : moment(d.sent_at)}</td>
                        <td className="py-2 pr-3"><span className={`inline-block px-2 py-0.5 rounded-full font-semibold ${STATUS[d.status][1]}`}>{STATUS[d.status][0]}</span>{d.reason && <span className="block mt-1">{d.reason}</span>}</td>
                        <td className="py-2 text-right whitespace-nowrap">
                          {d.can_resend && <button type="button" disabled={busy} onClick={() => run(async () => { show(await crm.resendToAccountant(company.id, d.id)); return 'La facture repartira dans un instant.' })} className={secondary}><RotateCcw className="w-3.5 h-3.5" /> Renvoyer</button>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}
