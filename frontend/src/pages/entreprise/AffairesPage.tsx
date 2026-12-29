import React, { useEffect, useState } from 'react'
import { ArrowRight, Download, Plus, Settings2, Trash2 } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { CatalogItem, Client, crm, Deal, DealBoard, Quote, Stage } from '../../api/entreprise'
import { DOC_STATUSES } from '../../components/facturation/DocumentsTab'
import { LineEditor } from '../../components/facturation/LineEditor'
import { Actions, card, danger, Empty, Field, field, frDate, Modal, muted, PageTitle, plural, primary, secondary, TextField, toNumber, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'
import { emptyLine, toLines } from '../../utils/invoiceLines'
import { vatRateFor } from '../../utils/tvaRates'

const NEW = 'new'

const NewDealModal: React.FC<{ companyId: number; onClose: () => void; onSaved: () => void }> = ({ companyId, onClose, onSaved }) => {
  const { busy, run, notices, setError } = useAction()
  const [clients, setClients] = useState<Client[]>([])
  const [f, setF] = useState({ title: '', client: '', amount: '', expected: '', name: '', contact: '', email: '', phone: '' })
  const set = (patch: Partial<typeof f>) => setF((prev) => ({ ...prev, ...patch }))
  useEffect(() => {
    crm.clients(companyId).then(setClients).catch((e) => setError(e.message))
  }, [companyId])
  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      const customer = f.client === NEW ? { prospect: { name: f.name, contact: f.contact, email: f.email, phone: f.phone } } : { client_id: Number(f.client) }
      await crm.createDeal(companyId, { title: f.title, amount_ht: toNumber(f.amount), expected_on: f.expected || null, ...customer })
      onSaved()
    })
  }
  return (
    <Modal title="Nouvelle affaire" onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        <TextField label="Objet de l’affaire" required maxLength={200} value={f.title} onChange={(title) => set({ title })} />
        <Field label="Client">
          {(id) => (
            <select id={id} required value={f.client} onChange={(e) => set({ client: e.target.value })} className={field}>
              <option value="">Choisir un client</option>
              <option value={NEW}>Nouveau contact…</option>
              {clients.filter((c) => c.status !== 'ARCHIVE').map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          )}
        </Field>
        {f.client === NEW && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 p-3 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/50">
            <TextField label="Nom ou raison sociale" required maxLength={150} value={f.name} onChange={(name) => set({ name })} />
            <TextField label="Interlocuteur" maxLength={150} value={f.contact} onChange={(contact) => set({ contact })} />
            <TextField label="E-mail" type="email" value={f.email} onChange={(email) => set({ email })} />
            <TextField label="Téléphone" type="tel" value={f.phone} onChange={(phone) => set({ phone })} />
            <p className={`sm:col-span-2 ${muted}`}>Sa fiche client sera créée avec le premier devis.</p>
          </div>
        )}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="Montant estimé HT" inputMode="decimal" value={f.amount} onChange={(amount) => set({ amount })} />
          <TextField label="Décision attendue le" type="date" value={f.expected} onChange={(expected) => set({ expected })} />
        </div>
        <Actions busy={busy} submit="Créer l’affaire" onCancel={onClose} />
      </form>
    </Modal>
  )
}

const QuoteForm: React.FC<{ company: Company; deal: Deal; onCancel: () => void; onSaved: (q: Quote) => void }> = ({ company, deal, onCancel, onSaved }) => {
  const rate = vatRateFor(company)
  const { busy, run, notices } = useAction()
  const [lines, setLines] = useState([emptyLine(rate)])
  const [days, setDays] = useState('30')
  const [catalogue, setCatalogue] = useState<CatalogItem[]>([])
  useEffect(() => {
    crm.catalogue(company.id, true).then(setCatalogue).catch(() => setCatalogue([]))
  }, [company.id])
  return (
    <form onSubmit={(e) => { e.preventDefault(); run(async () => onSaved(await crm.quoteDeal(company.id, deal.id, { lines: toLines(lines), validity_days: Number(days) || 30, subject: deal.title }))) }} className="space-y-3 p-3 rounded-xl border border-[#dfe8d5] dark:border-forest-700">
      {notices}
      <LineEditor lines={lines} onChange={setLines} defaultRate={rate} catalogue={catalogue} />
      <TextField label="Valable (jours)" type="number" min={1} max={365} value={days} onChange={setDays} className="max-w-40" />
      <Actions busy={busy} submit="Créer le devis" onCancel={onCancel} />
    </form>
  )
}

const DealModal: React.FC<{ company: Company; deal: Deal; stages: Stage[]; onClose: () => void; reload: () => Promise<unknown> }> = ({ company, deal, stages, onClose, reload }) => {
  const { busy, run, notices } = useAction()
  const [quoting, setQuoting] = useState(false)
  const [refusing, setRefusing] = useState<number | null>(null)
  const [reason, setReason] = useState('')
  const [f, setF] = useState({ title: deal.title, amount: String(deal.amount_ht).replace('.', ','), expected: deal.expected_on || '' })
  const stage = stages.find((s) => s.id === deal.stage_id)
  // Le montant suit le devis : un formulaire resté sur l'estimation l'écraserait
  useEffect(() => setF((prev) => ({ ...prev, amount: String(deal.amount_ht).replace('.', ',') })), [deal.amount_ht])
  const act = (action: () => Promise<string>) => run(async () => { const text = await action(); await reload(); return text })

  const invoice = (q: Quote) =>
    act(async () => {
      const convert = (why: string) => api.convertQuote(company.id, q.id, why)
      const done = await convert('').catch((e: any) => {
        if (!/motif est obligatoire/.test(e.message)) throw e
        const why = window.prompt('Facture sans TVA : motif à indiquer (article du CGI, export, autoliquidation…)')
        if (!why) throw new Error('Facture non émise : le motif de l’absence de TVA est obligatoire.')
        return convert(why)
      })
      return `Facture ${done.doc_number} émise (${fmtEur(done.amount_ttc)} TTC). Elle n’est pas envoyée au client : téléchargez-la dans « Devis et factures ».`
    })

  return (
    <Modal title={deal.title} onClose={onClose} wide>
      <p className="flex flex-wrap items-center gap-2">
        <span className="px-2 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/15 text-pistache-800 dark:text-pistache-300 font-semibold">{stage?.nom}</span>
        <span className="font-semibold">{deal.customer}</span>
        {deal.lost_reason && <span className={muted}>Motif : {deal.lost_reason}</span>}
      </p>
      {notices}
      <form
        onSubmit={(e) => { e.preventDefault(); act(async () => { await crm.updateDeal(company.id, deal.id, { title: f.title, amount_ht: toNumber(f.amount), expected_on: f.expected || null }); return 'Affaire enregistrée.' }) }}
        className="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end"
      >
        <TextField label="Objet" required maxLength={200} value={f.title} onChange={(title) => setF({ ...f, title })} className="sm:col-span-2" />
        <TextField label="Montant HT" inputMode="decimal" value={f.amount} onChange={(amount) => setF({ ...f, amount })} />
        <TextField label="Décision attendue le" type="date" value={f.expected} onChange={(expected) => setF({ ...f, expected })} />
        <Field label="Étape" className="sm:col-span-2">
          {(id) => (
            <select id={id} value={deal.stage_id} onChange={(e) => { const next = Number(e.target.value); act(async () => { await crm.moveDeal(company.id, deal.id, next); return 'Affaire déplacée.' }) }} className={field}>
              {stages.filter((s) => s.active || s.id === deal.stage_id).map((s) => <option key={s.id} value={s.id}>{s.nom} ({s.probabilite} %)</option>)}
            </select>
          )}
        </Field>
        <div className="sm:col-span-2 flex justify-end"><button type="submit" disabled={busy} className={secondary}>Enregistrer les changements</button></div>
      </form>

      <div className="flex items-center justify-between gap-2 pt-1">
        <h3 className="text-sm font-bold">Devis</h3>
        {!quoting && <button type="button" onClick={() => setQuoting(true)} className={secondary}><Plus className="w-3.5 h-3.5" /> Nouveau devis</button>}
      </div>
      {quoting && <QuoteForm company={company} deal={deal} onCancel={() => setQuoting(false)} onSaved={(q) => { setQuoting(false); act(async () => `Devis ${q.doc_number} créé. Téléchargez le PDF pour le remettre au client.`) }} />}
      {deal.quotes.length === 0 && !quoting && <Empty>Aucun devis pour cette affaire.</Empty>}
      <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
        {deal.quotes.map((q) => (
          <li key={q.id} className="py-2.5 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="flex items-center gap-2"><span className="num font-bold">{q.doc_number}</span><span className={muted}>{DOC_STATUSES[q.status] || q.status}</span></div>
                <div className={muted}>Du {frDate(q.issue_date)}, valable jusqu’au {frDate(q.valid_until)}</div>
              </div>
              <span className="num font-semibold">{fmtEur(q.amount_ttc)} TTC</span>
              <div className="flex flex-wrap gap-1.5">
                <a href={crm.quotePdfUrl(company.id, q.id)} download className={secondary}><Download className="w-3.5 h-3.5" /> PDF</a>
                {q.status === 'EMIS' && (
                  <>
                    <button type="button" disabled={busy} onClick={() => act(async () => { await crm.decideQuote(company.id, q.id, true); return `Devis ${q.doc_number} accepté : l’affaire est gagnée.` })} className={secondary}>Accepté</button>
                    <button type="button" disabled={busy} onClick={() => { setRefusing(q.id); setReason('') }} className={secondary}>Refusé</button>
                  </>
                )}
                {(q.status === 'EMIS' || q.status === 'ACCEPTE') && <button type="button" disabled={busy} onClick={() => invoice(q)} className={primary}><ArrowRight className="w-3.5 h-3.5" /> Facturer</button>}
              </div>
            </div>
            {refusing === q.id && (
              <form onSubmit={(e) => { e.preventDefault(); act(async () => { await crm.decideQuote(company.id, q.id, false, reason); setRefusing(null); return `Devis ${q.doc_number} refusé.` }) }} className="flex flex-wrap items-end gap-2">
                <TextField label="Motif du refus" maxLength={250} value={reason} onChange={setReason} className="flex-1 min-w-48" />
                <button type="submit" disabled={busy} className={primary}>Confirmer le refus</button>
                <button type="button" onClick={() => setRefusing(null)} className={secondary}>Annuler</button>
              </form>
            )}
          </li>
        ))}
      </ul>
      <button
        type="button"
        onClick={() => window.confirm(`Supprimer l’affaire « ${deal.title} » ? Ses devis restent dans la facturation.`) && run(async () => { await crm.deleteDeal(company.id, deal.id); onClose(); await reload() })}
        className={danger}
      >
        <Trash2 className="w-3.5 h-3.5" /> Supprimer l’affaire
      </button>
    </Modal>
  )
}

const StagesModal: React.FC<{ companyId: number; stages: Stage[]; onClose: () => void; onSaved: () => void }> = ({ companyId, stages, onClose, onSaved }) => {
  const { busy, run, notices } = useAction()
  const [draft, setDraft] = useState<(Omit<Stage, 'id'> & { id?: number })[]>(stages)
  const set = (i: number, patch: Partial<Stage>) => setDraft(draft.map((s, j) => (j === i ? { ...s, ...patch } : s)))
  const add = () => {
    const at = draft.findIndex((s) => s.nature !== 'en_cours')
    const open = at < 0 ? draft : draft.slice(0, at)
    setDraft([...open, { nom: '', ordre: 0, probabilite: 50, nature: 'en_cours', active: true }, ...(at < 0 ? [] : draft.slice(at))])
  }
  const remove = (i: number) =>
    run(async () => {
      const { id } = draft[i]
      if (id) await api.deleteCrmStage(companyId, id)
      setDraft(draft.filter((_, j) => j !== i))
    })
  return (
    <Modal title="Étapes de vente" onClose={onSaved}>
      <form onSubmit={(e) => { e.preventDefault(); run(async () => { await api.saveCrmStages(companyId, draft.map((s, i) => ({ ...s, ordre: (i + 1) * 10 }))); onSaved() }) }} className="space-y-3">
        <p className={muted}>Le pourcentage estime vos chances de signer : il sert au montant probable.</p>
        {notices}
        {draft.map((s, i) => (
          <div key={s.id ?? `n${i}`} className="flex items-center gap-2">
            <input required aria-label={`Nom de l’étape ${i + 1}`} maxLength={100} value={s.nom} onChange={(e) => set(i, { nom: e.target.value })} className={field} />
            <input type="number" min={0} max={100} aria-label={`Chances de signer, étape ${i + 1}`} disabled={s.nature !== 'en_cours'} value={s.probabilite} onChange={(e) => set(i, { probabilite: Number(e.target.value) })} className={`${field} num max-w-20`} />
            <span className={muted}>%</span>
            {s.nature === 'en_cours' ? <button type="button" disabled={busy} aria-label={`Supprimer l’étape ${s.nom || i + 1}`} onClick={() => remove(i)} className="p-1.5 text-red-700 dark:text-red-300 cursor-pointer"><Trash2 className="w-3.5 h-3.5" /></button> : <span className="w-6.5" />}
          </div>
        ))}
        <Actions busy={busy} submit="Enregistrer" onCancel={onClose}><button type="button" onClick={add} className={secondary}><Plus className="w-3.5 h-3.5" /> Ajouter une étape</button></Actions>
      </form>
    </Modal>
  )
}

export const AffairesPage: React.FC<{ company: Company }> = ({ company }) => {
  const [board, setBoard] = useState<DealBoard | null>(null)
  const [creating, setCreating] = useState(false)
  const [editingStages, setEditingStages] = useState(false)
  const [opened, setOpened] = useState<number | null>(null)
  const [over, setOver] = useState<number | null>(null)
  const { run, notices, setError } = useAction()
  const load = () => crm.deals(company.id).then(setBoard).catch((e) => setError(e.message))
  useEffect(() => { load() }, [company.id])
  if (!board) return <>{notices}<Empty>Chargement des affaires…</Empty></>

  const { totals } = board
  const deal = board.columns.flatMap((c) => c.deals).find((d) => d.id === opened)
  const drop = (e: React.DragEvent, stage: Stage) => {
    e.preventDefault()
    setOver(null)
    const id = Number(e.dataTransfer.getData('text/plain'))
    const moved = board.columns.flatMap((c) => c.deals).find((d) => d.id === id)
    if (moved && moved.stage_id !== stage.id) run(async () => { await crm.moveDeal(company.id, id, stage.id); await load(); return `« ${moved.title} » passe à « ${stage.nom} ».` })
  }

  return (
    <div className="space-y-4">
      <PageTitle title="Affaires" text="Du premier contact à la commande. Glissez une affaire d’une colonne à l’autre, ou ouvrez-la.">
        <button type="button" onClick={() => setEditingStages(true)} className={secondary}><Settings2 className="w-3.5 h-3.5" /> Étapes</button>
        <button type="button" onClick={() => setCreating(true)} className={primary}><Plus className="w-3.5 h-3.5" /> Nouvelle affaire</button>
      </PageTitle>
      {notices}
      <dl className="grid grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
        {[
          ['En cours HT', fmtEur(totals.open_ht), plural(totals.open_count, 'affaire')],
          ['Montant probable HT', fmtEur(totals.weighted_ht), 'Selon les chances de signer'],
          ['Gagnées', String(totals.won_count), 'Depuis le début'],
          ['Taux de réussite', totals.success_rate === null ? '—' : `${String(totals.success_rate).replace('.', ',')} %`, `${plural(totals.lost_count, 'perdue')}`],
        ].map(([label, value, sub]) => (
          <div key={label} className={`${card} p-4 min-w-0`}>
            <dt className={muted}>{label}</dt>
            <dd className="text-lg font-bold num mt-0.5 truncate">{value}</dd>
            <dd className={muted}>{sub}</dd>
          </div>
        ))}
      </dl>

      <div className="flex gap-3 overflow-x-auto pb-2">
        {board.columns.map(({ stage, amount_ht, deals }) => (
          <section
            key={stage.id}
            aria-label={stage.nom}
            onDragOver={(e) => { e.preventDefault(); setOver(stage.id) }}
            onDragLeave={() => setOver(null)}
            onDrop={(e) => drop(e, stage)}
            className={`flex-1 min-w-[170px] rounded-2xl p-2.5 text-xs bg-[#f1f5ec] dark:bg-forest-900/60 border ${over === stage.id ? 'border-pistache-500' : 'border-transparent'}`}
          >
            <header className="px-1 pb-2">
              <h2 className="font-bold flex justify-between gap-2"><span>{stage.nom}</span><span className={`num font-normal ${muted}`}>{deals.length}</span></h2>
              <div className={`num ${muted}`}>{fmtEur(amount_ht)}</div>
            </header>
            <div className="space-y-2 min-h-16">
              {deals.map((d) => (
                <button
                  key={d.id}
                  type="button"
                  draggable
                  onDragStart={(e) => e.dataTransfer.setData('text/plain', String(d.id))}
                  onClick={() => setOpened(d.id)}
                  aria-label={`Ouvrir ${d.title}`}
                  className={`${card} w-full text-left p-3 cursor-pointer hover:border-pistache-400`}
                >
                  <span className="block font-semibold break-words">{d.title}</span>
                  <span className={`block break-words ${muted}`}>{d.customer}</span>
                  <span className="block num mt-1.5">{fmtEur(d.amount_ht)}</span>
                  {d.expected_on && stage.nature === 'en_cours' && <span className={`block mt-0.5 ${muted}`}>Décision le {frDate(d.expected_on)}</span>}
                  {d.lost_reason && <span className={`block mt-0.5 ${muted}`}>{d.lost_reason}</span>}
                </button>
              ))}
            </div>
          </section>
        ))}
      </div>

      {creating && <NewDealModal companyId={company.id} onClose={() => setCreating(false)} onSaved={() => { setCreating(false); run(async () => { await load(); return 'Affaire créée.' }) }} />}
      {editingStages && <StagesModal companyId={company.id} stages={board.stages} onClose={() => setEditingStages(false)} onSaved={() => { setEditingStages(false); load() }} />}
      {deal && <DealModal key={deal.id} company={company} deal={deal} stages={board.stages} onClose={() => setOpened(null)} reload={load} />}
    </div>
  )
}
