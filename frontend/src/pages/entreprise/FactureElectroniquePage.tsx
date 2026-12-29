import React, { useEffect, useState } from 'react'
import { AlertTriangle, Archive, BookPlus, Link2, MessageSquareWarning, Paperclip, RefreshCw, RotateCcw, Send, Unlink } from 'lucide-react'
import { fmtEur } from '../../api/client'
import { Client, crm, EInvoiceStatus, EInvoicing, PurchaseBook, ReceivedInvoice, WaitingInvoice } from '../../api/entreprise'
import { ClientModal } from '../../components/entreprise/ClientModal'
import { PurchaseModal } from '../../components/entreprise/PurchaseModal'
import { Actions, card, danger, Empty, Field, field, frDate, Modal, muted, PageTitle, plural, primary, secondary, TextField, useAction } from '../../components/entreprise/ui'
import { Company, PageId } from '../../types'

const neutral = 'bg-[#eef3e8] dark:bg-forest-800'
const good = 'bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200'
const bad = 'bg-red-50 dark:bg-red-950/40 text-red-700 dark:text-red-300'
const attention = 'bg-amber-50 dark:bg-amber-950/40 text-amber-900 dark:text-amber-200'
const STATUS: Record<EInvoiceStatus, [string, string]> = {
  ENVOI: ['Envoi à confirmer', attention], ERREUR: ['Non envoyée', bad], DEPOSEE: ['Déposée', neutral], RECUE: ['Reçue', neutral], REJETEE: ['Rejetée', bad],
  PRISE_EN_CHARGE: ['Prise en charge', neutral], APPROUVEE: ['Approuvée', good], APPROUVEE_EN_PARTIE: ['Approuvée en partie', attention], LITIGE: ['En litige', attention],
  SUSPENDUE: ['En attente d’un complément', attention], COMPLETEE: ['Complétée', neutral], REFUSEE: ['Refusée', bad], PAIEMENT_ANNONCE: ['Paiement annoncé', good], ENCAISSEE: ['Encaissée', good],
}
const moment = (iso: string) => new Date(iso).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })

const Warning: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <p role="alert" className={`p-3 rounded-xl border border-amber-300 dark:border-amber-800 flex items-start gap-2 ${attention}`}>
    <AlertTriangle className="w-4 h-4 shrink-0" /><span>{children}</span>
  </p>
)
const Badge: React.FC<{ row: ReceivedInvoice }> = ({ row }) => (
  <>
    <span className={`inline-block px-2 py-0.5 rounded-full font-semibold ${STATUS[row.status][1]}`}>{STATUS[row.status][0]}</span>
    {row.reason && <span className="block mt-1 max-w-md">{row.reason}</span>}
  </>
)
const Table: React.FC<{ heads: string[]; children: React.ReactNode }> = ({ heads, children }) => (
  <div className="relative overflow-x-auto">
    <table className="w-full text-left">
      <thead><tr className={muted}>{heads.map((h) => <th key={h} className={`py-2 pr-3 font-semibold ${h === 'Montant TTC' ? 'text-right' : ''}`}>{h || <span className="sr-only">Actions</span>}</th>)}</tr></thead>
      <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">{children}</tbody>
    </table>
  </div>
)
const Amount: React.FC<{ value: number | null }> = ({ value }) => <td className="py-2 pr-3 text-right num whitespace-nowrap">{value === null ? '' : fmtEur(value)}</td>
const FileLink: React.FC<{ href: string; number: string }> = ({ href, number }) => (
  <a href={href} target="_blank" rel="noreferrer" aria-label={`Voir la facture ${number}`} className="inline-block align-middle ml-1.5 p-0.5"><Paperclip className="w-3.5 h-3.5" /></a>
)

const ConnectSection: React.FC<{ company: Company; onLinked: (s: EInvoicing) => void }> = ({ company, onLinked }) => {
  const [id, setId] = useState('')
  const [secret, setSecret] = useState('')
  const { busy, run, notices } = useAction()
  return (
    <form onSubmit={(e) => { e.preventDefault(); run(async () => onLinked(await crm.connectEInvoicing(company.id, id, secret))) }} className={`${card} p-4 space-y-3 max-w-2xl`}>
      <h2 className="text-sm font-bold">Relier mon compte Super PDP</h2>
      {notices}
      <p className={muted}>Une facture électronique passe toujours par une plateforme agréée par l’État. ZLCompta travaille avec Super PDP, où votre entreprise a son propre compte.</p>
      <ol className="list-decimal pl-5 space-y-1">
        <li>Créez le compte de votre entreprise sur <a href="https://www.superpdp.tech" target="_blank" rel="noreferrer" className="font-semibold underline">superpdp.tech</a> et terminez la vérification demandée.</li>
        <li>Dans Super PDP, ouvrez « Applications », puis « Nouvelle application ».</li>
        <li>Copiez ici les deux codes affichés. Le code secret n’est montré qu’une fois.</li>
      </ol>
      <TextField label="Identifiant de l’application (client_id)" value={id} onChange={setId} required autoComplete="off" spellCheck={false} maxLength={500} />
      <TextField label="Code secret (client_secret)" type="password" value={secret} onChange={setSecret} required autoComplete="off" maxLength={500} />
      <button type="submit" disabled={busy} className={primary}><Link2 className="w-3.5 h-3.5" /> Relier mon compte</button>
      <p className={muted}>Rien n’est envoyé à cette étape. Le code secret reste chiffré sur cet ordinateur.</p>
    </form>
  )
}

/** Refuser est définitif et réservé à certains motifs ; un désaccord sur le contenu se conteste. */
const AnswerModal: React.FC<{ company: Company; state: EInvoicing; row: ReceivedInvoice; onClose: () => void; onDone: (s: EInvoicing, message: string) => void }> = ({ company, state, row, onClose, onDone }) => {
  const canRefuse = !row.purchase_id
  const [answer, setAnswer] = useState<'litige' | 'refus'>('litige')
  const [reason, setReason] = useState('')
  const [comment, setComment] = useState('')
  const { busy, run, notices } = useAction()
  const reasons = answer === 'refus' ? state.refusal_reasons : state.dispute_reasons
  const choose = (next: typeof answer) => { setAnswer(next); setReason('') }
  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => onDone(await crm.answerEInvoice(company.id, row.id, answer, reason, comment), answer === 'refus' ? `Facture ${row.number} refusée.` : `Désaccord envoyé pour la facture ${row.number}.`))
  }
  return (
    <Modal title={`Répondre à la facture ${row.number}`} onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        <fieldset className="space-y-2">
          <legend className="sr-only">Votre réponse</legend>
          <label className="flex items-start gap-2"><input type="radio" name="answer" checked={answer === 'litige'} onChange={() => choose('litige')} className="mt-0.5" /><span><strong>Contester</strong><span className={`block ${muted}`}>Prix, quantité, livraison… Vous réglerez ce point avec {row.party}. La facture reste à traiter.</span></span></label>
          <label className="flex items-start gap-2"><input type="radio" name="answer" checked={answer === 'refus'} disabled={!canRefuse} onChange={() => choose('refus')} className="mt-0.5" /><span><strong>Refuser définitivement</strong><span className={`block ${muted}`}>{canRefuse ? 'Facture en double, destinée à une autre entreprise, mention absente… Un refus ne s’annule pas.' : 'Cette facture est déjà dans vos achats : elle ne peut plus être refusée.'}</span></span></label>
        </fieldset>
        <Field label="Motif">
          {(id) => (
            <select id={id} required value={reason} onChange={(e) => setReason(e.target.value)} className={field}>
              <option value="">À choisir…</option>
              {Object.entries(reasons).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
            </select>
          )}
        </Field>
        <Field label="Explication pour le fournisseur">{(id) => <textarea id={id} required rows={3} maxLength={500} value={comment} onChange={(e) => setComment(e.target.value)} className={field} />}</Field>
        <Actions busy={busy} submit={answer === 'refus' ? 'Refuser la facture' : 'Envoyer le désaccord'} onCancel={onClose} />
      </form>
    </Modal>
  )
}

export const FactureElectroniquePage: React.FC<{ company: Company; onNavigate: (p: PageId) => void }> = ({ company, onNavigate }) => {
  const [state, setState] = useState<EInvoicing | null>(null)
  const [since, setSince] = useState('')
  const [client, setClient] = useState<Client | null>(null)
  const [booking, setBooking] = useState<{ row: ReceivedInvoice; natures: PurchaseBook['natures'] } | null>(null)
  const [answering, setAnswering] = useState<ReceivedInvoice | null>(null)
  const { busy, run, notices, setError } = useAction()

  const show = (s: EInvoicing) => { setState(s); setSince(s.since) }
  const load = () => crm.eInvoicing(company.id).then(show)
  useEffect(() => {
    let gone = false
    crm.eInvoicing(company.id).then((s) => !gone && show(s)).catch((e) => setError(e.message))
    return () => { gone = true }
  }, [company.id])

  // Les échanges se font en arrière-plan : les listes suivent, sans toucher à une saisie en cours
  const following = !!state?.linked && !state.access_removed && !busy
  useEffect(() => {
    if (!following) return
    let gone = false
    const timer = setInterval(() => crm.eInvoicing(company.id).then((s) => !gone && setState(s)).catch(() => undefined), 10000)
    return () => { gone = true; clearInterval(timer) }
  }, [company.id, following])

  if (!state) return <>{notices}<Empty>Ouverture…</Empty></>

  const act = (action: () => Promise<EInvoicing>, done: string | ((s: EInvoicing) => string)) => run(async () => {
    try {
      const s = await action()
      show(s)
      return typeof done === 'string' ? done : done(s)
    } catch (e) {
      await load().catch(() => undefined) // une partie des factures a pu partir
      throw e
    }
  })
  const ready = state.waiting.filter((w) => !w.blocker)
  const sandbox = state.env === 'sandbox'
  const send = (chosen: WaitingInvoice[]) => {
    const what = chosen.length === 1 ? `la facture ${chosen[0].number} à ${chosen[0].party}` : `${chosen.length} factures`
    if (!window.confirm(`Envoyer ${what} par Super PDP${sandbox ? ' (essai au bac à sable)' : ''} ?\n\nUn envoi ne s’annule pas : une erreur se corrige par un avoir.`)) return
    act(() => crm.sendEInvoices(company.id, chosen.map((w) => w.invoice_id)), (s) => {
      const failed = s.sent.filter((r) => r.status === 'ERREUR' && chosen.some((w) => w.number === r.number)).length
      if (failed) throw new Error(failed === chosen.length ? 'Super PDP n’a pas accepté l’envoi. La raison est indiquée plus bas.' : `${plural(failed, 'facture')} sur ${chosen.length} : envoi non accepté. La raison est indiquée plus bas.`)
      return chosen.length === 1 ? `Facture ${chosen[0].number} envoyée.` : `${chosen.length} factures envoyées.`
    })
  }
  const setAuto = (auto: boolean) => {
    const waiting = ready.length ? ` ${plural(ready.length, 'facture')} déjà prête${ready.length > 1 ? 's' : ''} ${ready.length > 1 ? 'partiront' : 'partira'} aussitôt.` : ''
    if (auto && !window.confirm(`Envoyer seules toutes vos factures datées à partir du ${frDate(state.since)} ?${waiting}`)) return
    act(() => crm.saveEInvoicing(company.id, { auto, since: state.since }), auto ? 'Envoi automatique activé.' : 'Envoi automatique arrêté : vous choisissez chaque facture.')
  }
  const refresh = () => act(() => crm.refreshEInvoicing(company.id), (s) => { if (s.problem) throw new Error(s.problem); return 'Liste à jour.' })
  const disconnect = () => {
    if (window.confirm('Retirer votre compte Super PDP de ZLCompta ? Plus rien ne sera envoyé ni reçu ici. Votre compte Super PDP reste ouvert.')) act(() => crm.disconnectEInvoicing(company.id), 'Compte Super PDP retiré.')
  }
  const file = (row: ReceivedInvoice) => act(() => crm.fileEInvoice(company.id, row.id), `Facture ${row.number} classée.`)

  return (
    <div className="space-y-4 text-xs">
      <PageTitle title="Facture électronique" text="Envoyez vos factures et recevez celles de vos fournisseurs par Super PDP, plateforme agréée par l’État.">
        {state.linked && !state.access_removed && <button type="button" disabled={busy} onClick={refresh} className={secondary}><RefreshCw className="w-3.5 h-3.5" /> Actualiser</button>}
      </PageTitle>
      {notices}
      {state.problem && <Warning>{state.problem}{state.linked && !state.access_removed && ' ZLCompta réessaie tout seul, rien n’est perdu.'}</Warning>}
      {(!state.linked || state.access_removed) && <ConnectSection company={company} onLinked={show} />}

      {state.linked && (
        <>
          {sandbox && <Warning><strong>Bac à sable : ce sont des essais.</strong> Aucune facture n’arrive à vos vrais clients. Reliez un compte de production pour envoyer pour de vrai.</Warning>}
          {!state.access_removed && !state.reception_open && <Warning>Vous ne pouvez pas encore recevoir de factures : ouvrez votre adresse de réception dans votre compte Super PDP.</Warning>}
          {!state.access_removed && state.vat_regime_missing && <Warning>Indiquez votre régime de TVA dans votre compte Super PDP : il en a besoin pour déclarer vos ventes aux particuliers et vos encaissements.</Warning>}

          <section className={`${card} p-4 space-y-3`}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h2 className="text-sm font-bold">{state.access_removed ? 'Échanges arrêtés' : `Compte relié : ${state.account_name}`}</h2>
                <p className={muted}>
                  Votre adresse de facturation électronique : <strong className="num">{state.address}</strong>.{' '}
                  {state.last_success_at ? `Dernier échange le ${moment(state.last_success_at)}.` : 'Aucun échange pour le moment.'}
                </p>
              </div>
              <button type="button" disabled={busy} onClick={disconnect} className={danger}><Unlink className="w-3.5 h-3.5" /> Retirer ce compte</button>
            </div>
            {!state.access_removed && (
              <form onSubmit={(e) => { e.preventDefault(); act(() => crm.saveEInvoicing(company.id, { auto: state.auto, since }), 'Date enregistrée.') }} className="flex flex-wrap items-end gap-4">
                <TextField label="Factures datées à partir du" type="date" required min="2000-01-01" value={since} onChange={setSince} />
                {since !== state.since && <button type="submit" disabled={busy} className={secondary}>Enregistrer la date</button>}
                <label className="inline-flex items-center gap-2 py-1.5"><input type="checkbox" checked={state.auto} disabled={busy || since !== state.since} onChange={(e) => setAuto(e.target.checked)} /> Envoyer mes nouvelles factures sans me demander</label>
              </form>
            )}
          </section>

          {!state.access_removed && (
            <section className={`${card} p-4 space-y-2 min-w-0`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-bold">{state.waiting.length ? `${plural(state.waiting.length, 'facture')} à envoyer` : 'Aucune facture à envoyer'}</h2>
                {ready.length > 1 && <button type="button" disabled={busy} onClick={() => send(ready)} className={primary}><Send className="w-3.5 h-3.5" /> Envoyer les {ready.length} factures prêtes</button>}
              </div>
              {state.waiting.length === 0 && <p className={muted}>Les factures et avoirs que vous émettez à partir du {frDate(state.since)} apparaîtront ici.</p>}
              <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {state.waiting.map((w) => (
                  <li key={w.invoice_id} className="py-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                    <span className="min-w-0 break-words flex-1 basis-56"><strong>{w.party}</strong> <span className="num">{w.number}</span><FileLink href={crm.facturxPdfUrl(company.id, w.invoice_id)} number={w.number} /><span className={`block ${muted}`}>{w.amount_ttc < 0 ? 'Avoir' : 'Facture'} du {frDate(w.issue_date)}</span>{w.blocker && <span className="block mt-0.5 font-semibold text-amber-800 dark:text-amber-300">{w.blocker}</span>}</span>
                    <span className="num whitespace-nowrap">{fmtEur(w.amount_ttc)}</span>
                    {!w.blocker
                      ? <button type="button" disabled={busy} onClick={() => send([w])} aria-label={`Envoyer la facture ${w.number}`} className={secondary}><Send className="w-3.5 h-3.5" /> Envoyer</button>
                      : w.client_id && <button type="button" disabled={busy} onClick={() => run(async () => setClient((await crm.client(company.id, w.client_id!)) as Client))} aria-label={`Ouvrir la fiche de ${w.party}`} className={secondary}>Ouvrir la fiche</button>}
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className={`${card} p-4 min-w-0`}>
            <h2 className="text-sm font-bold mb-2">Factures reçues</h2>
            {state.received.length === 0 ? <Empty>Aucune facture reçue pour le moment.</Empty> : (
              <Table heads={['Fournisseur', 'Date', 'Montant TTC', 'État', '']}>
                {state.received.map((r) => (
                  <tr key={r.id}>
                    <td className="py-2 pr-3"><strong>{r.party || 'Facture en cours de lecture'}</strong><span className="block whitespace-nowrap"><span className={muted}>{r.credit_note ? 'Avoir ' : ''}{r.number}</span>{r.document_id && <FileLink href={crm.purchaseFileUrl(company.id, r.document_id)} number={r.number} />}</span></td>
                    <td className="py-2 pr-3 whitespace-nowrap">{r.issue_date && frDate(r.issue_date)}</td>
                    <Amount value={r.amount_ttc} />
                    <td className="py-2 pr-3"><Badge row={r} />{r.purchase_id && <button type="button" onClick={() => onNavigate('e_achats')} className={`block mt-1 underline cursor-pointer ${muted}`}>Dans vos achats</button>}{!r.to_handle && !r.purchase_id && r.status !== 'REFUSEE' && <span className={`block mt-1 ${muted}`}>Classée</span>}</td>
                    <td className="py-2">
                      {!state.access_removed && r.number && r.status !== 'REFUSEE' && (
                        <div className="flex flex-wrap justify-end gap-1.5">
                          {r.to_handle && !r.credit_note && <button type="button" disabled={busy} onClick={() => run(async () => setBooking({ row: r, natures: (await crm.purchases(company.id)).natures }))} className={primary}><BookPlus className="w-3.5 h-3.5" /> Enregistrer dans mes achats</button>}
                          {(r.to_handle || r.purchase_id) && <button type="button" disabled={busy} onClick={() => setAnswering(r)} aria-label={`Contester ou refuser la facture ${r.number}`} className={secondary}><MessageSquareWarning className="w-3.5 h-3.5" /> Contester</button>}
                          {r.to_handle && <button type="button" disabled={busy} onClick={() => window.confirm(`Classer la facture ${r.number} sans l’enregistrer dans vos achats ?`) && file(r)} aria-label={`Classer la facture ${r.number}`} className={secondary}><Archive className="w-3.5 h-3.5" /> Classer</button>}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </section>

          <section className={`${card} p-4 min-w-0`}>
            <h2 className="text-sm font-bold mb-2">Factures envoyées</h2>
            {state.sent.length === 0 ? <Empty>Aucun envoi pour le moment.</Empty> : (
              <Table heads={['Client', 'Date', 'Montant TTC', 'Envoyée le', 'État', '']}>
                {state.sent.map((r) => (
                  <tr key={r.id}>
                    <td className="py-2 pr-3"><strong>{r.party}</strong><span className="block whitespace-nowrap"><span className={muted}>{r.credit_note ? 'Avoir ' : ''}{r.number}</span>{r.facturx_id && <FileLink href={crm.facturxPdfUrl(company.id, r.facturx_id)} number={r.number} />}</span></td>
                    <td className="py-2 pr-3 whitespace-nowrap">{r.issue_date && frDate(r.issue_date)}</td>
                    <Amount value={r.amount_ttc} />
                    <td className="py-2 pr-3 whitespace-nowrap">{r.status === 'ERREUR' ? '' : moment(r.at)}</td>
                    <td className="py-2 pr-3">
                      <Badge row={r} />
                      {r.status === 'REFUSEE' && r.to_handle && <span className={`block mt-1 max-w-md ${muted}`}>Faites un avoir pour l’annuler, puis une nouvelle facture si besoin.</span>}
                    </td>
                    <td className="py-2">
                      {r.to_handle && !state.access_removed && (
                        <div className="flex flex-wrap justify-end gap-1.5">
                          {r.can_resend && <button type="button" disabled={busy} onClick={() => act(() => crm.resendEInvoice(company.id, r.id), `Facture ${r.number} de nouveau à envoyer.`)} className={secondary}><RotateCcw className="w-3.5 h-3.5" /> Préparer un nouvel envoi</button>}
                          {r.status === 'REFUSEE' && <button type="button" onClick={() => onNavigate('e_ventes')} className={secondary}>Faire un avoir</button>}
                          <button type="button" disabled={busy} onClick={() => file(r)} aria-label={`Classer la facture ${r.number}`} className={secondary}><Archive className="w-3.5 h-3.5" /> Classer</button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </section>
        </>
      )}

      {client && <ClientModal companyId={company.id} client={client} onClose={() => setClient(null)} onSaved={() => { setClient(null); act(() => crm.eInvoicing(company.id), 'Fiche mise à jour.') }} />}
      {booking && <PurchaseModal company={company} natures={booking.natures} received={booking.row} onClose={() => setBooking(null)} onSaved={(message) => { setBooking(null); act(() => crm.eInvoicing(company.id), message) }} />}
      {answering && <AnswerModal company={company} state={state} row={answering} onClose={() => setAnswering(null)} onDone={(s, message) => { setAnswering(null); act(async () => s, message) }} />}
    </div>
  )
}
