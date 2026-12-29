import React, { useEffect, useRef, useState } from 'react'
import { Check, FileUp, Paperclip, Pencil, Plus, Trash2, Undo2 } from 'lucide-react'
import { fmtEur } from '../../api/client'
import { crm, Purchase, PurchaseBook, PurchaseStatus, Supplier } from '../../api/entreprise'
import { Actions, card, Empty, Field, field, frDate, Modal, muted, PageTitle, plural, primary, secondary, TextField, toNumber, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'
import { addDays, todayIso } from '../../utils/fiscalYear'
import { FRENCH_TVA_RATES } from '../../utils/tvaRates'

const METHODS: Record<string, string> = { VIREMENT: 'Virement', PRELEVEMENT: 'Prélèvement', CB: 'Carte bancaire', CHEQUE: 'Chèque', ESPECES: 'Espèces', AUTRE: 'Autre moyen' }
const NEW = 'new'
const written = (n: number) => n.toFixed(2).replace('.', ',')
const vatOf = (ht: string, rate: string) => written(Math.round(toNumber(ht) * Number(rate)) / 100)

const PurchaseModal: React.FC<{ company: Company; natures: PurchaseBook['natures']; purchase?: Purchase; onClose: () => void; onSaved: (message: string) => void }> = ({ company, natures, purchase: p, onClose, onSaved }) => {
  const { busy, run, notices, setError } = useAction()
  const [suppliers, setSuppliers] = useState<Supplier[] | null>(null)
  const [file, setFile] = useState<File | null>(null)
  // La facture est enregistrée avant sa pièce : si la pièce est refusée, un nouvel essai ne la crée pas une seconde fois
  const [savedId, setSavedId] = useState(p?.id)
  const [f, setF] = useState({
    supplier: p ? String(p.supplier_id) : NEW, name: '', siren: '', number: p?.number || '', issued: p?.issue_date || todayIso(), due: p?.due_date || addDays(todayIso(), 30),
    ht: p ? written(p.amount_ht) : '', rate: String(p?.tva_rate ?? 20), tva: p ? written(p.amount_tva) : '', nature: p?.nature || 'AUTRE', note: p?.description || '',
  })
  const [reading, setReading] = useState(false)
  const [read, setRead] = useState<{ missing: string[]; warnings: string[] } | null>(null)
  const typed = useRef(new Set<string>())
  const lastFile = useRef(0)
  useEffect(() => { crm.suppliers(company.id).then(setSuppliers).catch((e) => setError(e.message)) }, [company.id])
  const locked = p?.entry_status === 'VALIDE'
  const change = (values: Partial<typeof f>) => {
    Object.keys(values).forEach((key) => typed.current.add(key))
    setF((was) => ({ ...was, ...values }))
  }

  /** Remplit une nouvelle facture d'après sa pièce, sans toucher à ce qui a déjà été saisi à la main. */
  const chooseFile = async (chosen: File | null) => {
    const turn = ++lastFile.current
    setFile(chosen)
    setRead(null)
    setError('')
    setReading(false)
    if (!chosen || p || savedId) return
    setReading(true)
    try {
      const found = await crm.readPurchaseFile(company.id, chosen)
      if (turn !== lastFile.current) return
      const terms = suppliers?.find((s) => s.id === found.supplier_id)?.payment_terms_days ?? 30
      const filled: Partial<typeof f> = {
        supplier: found.supplier_id ? String(found.supplier_id) : NEW, name: found.supplier?.name || '', siren: found.supplier?.siren || '', number: found.number || '',
        issued: found.issue_date || '', due: found.due_date || (found.issue_date ? addDays(found.issue_date, terms) : ''),
        ht: found.amount_ht === null ? '' : written(found.amount_ht), rate: String(found.tva_rate ?? 20), tva: found.amount_tva === null ? '' : written(found.amount_tva), nature: found.nature || 'AUTRE',
      }
      // Un fournisseur ou des montants commencés à la main se gardent en entier : mélangés, ils ne correspondraient plus
      const groups = [['supplier', 'name', 'siren'], ['ht', 'rate', 'tva'], ['number'], ['issued'], ['due'], ['nature']] as (keyof typeof f)[][]
      const kept = groups.filter((group) => group.some((key) => typed.current.has(key))).flat()
      setF((was) => ({ ...was, ...Object.fromEntries(Object.entries(filled).filter(([key]) => !kept.includes(key as keyof typeof f))) }))
      const missing: [keyof typeof f, boolean, string][] = [
        ['supplier', !found.supplier_id && !found.supplier, 'le fournisseur'], ['number', !found.number, 'le numéro'], ['issued', !found.issue_date, 'la date'],
        ['ht', found.amount_ht === null, 'les montants'], ['due', !found.due_date, 'l’échéance'], ['nature', !found.nature, 'la nature de la dépense'],
      ]
      setRead({ missing: missing.filter(([key, absent]) => absent && !kept.includes(key)).map(([, , label]) => label), warnings: found.warnings })
    } catch (e: any) {
      if (turn === lastFile.current) setError(`${e.message} Vous pouvez saisir la facture à la main.`)
    } finally {
      if (turn === lastFile.current) setReading(false)
    }
  }
  const choose = (supplier: string) => {
    const terms = suppliers?.find((s) => String(s.id) === supplier)?.payment_terms_days
    change({ supplier, ...(terms !== undefined && f.issued ? { due: addDays(f.issued, terms) } : {}) })
  }

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      const who = f.supplier === NEW ? { supplier: { name: f.name, siren: f.siren } } : { supplier_id: Number(f.supplier) }
      const kept = await crm.savePurchase(company.id, {
        ...who, number: f.number, issue_date: f.issued, due_date: f.due || null, amount_ht: toNumber(f.ht), tva_rate: Number(f.rate), amount_tva: toNumber(f.tva),
        nature: f.nature, description: f.note,
      }, savedId)
      setSavedId(kept.id)
      if (file) await crm.attachPurchaseFile(company.id, kept.id, file)
      onSaved(p ? 'Facture d’achat corrigée.' : 'Facture d’achat enregistrée.')
    })
  }

  return (
    <Modal title={p ? `Modifier la facture ${p.number}` : 'Nouvelle facture d’achat'} onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        <Field label="Facture reçue (PDF ou photo)">
          {(id) => <input id={id} type="file" accept="application/pdf,image/png,image/jpeg" onChange={(e) => chooseFile(e.target.files?.[0] || null)} className={field} />}
        </Field>
        {p?.document && <p className={muted}>Pièce actuelle : {p.document.filename}. Un nouveau fichier la remplace.</p>}
        {!p && !file && <p className={`flex items-center gap-1.5 ${muted}`}><FileUp className="w-3.5 h-3.5 shrink-0" /> Ajoutez la facture : ZLCompta remplit le formulaire. La lecture se fait sur votre ordinateur.</p>}
        {reading && <p role="status" className="font-semibold animate-pulse">Lecture de la facture…</p>}
        {read && (
          <div role="status" className="p-3 rounded-xl border border-pistache-300 dark:border-pistache-700 bg-pistache-50 dark:bg-pistache-500/15 space-y-1">
            <p className="font-semibold">{read.missing.length >= 6 ? 'Rien n’a pu être lu sur ce document : saisissez la facture à la main.' : 'Formulaire rempli d’après la facture. Vérifiez-le avant d’enregistrer.'}</p>
            {read.missing.length > 0 && read.missing.length < 6 && <p>Non trouvé, à vérifier ou compléter : {read.missing.join(', ')}.</p>}
            {read.warnings.map((w) => <p key={w} className="font-semibold text-amber-800 dark:text-amber-300">{w}</p>)}
          </div>
        )}
        {locked && <p className={muted}>Votre comptable a validé l’écriture de cette facture : seules l’échéance et la note peuvent encore changer.</p>}
        <fieldset disabled={locked} className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {!!suppliers?.length && (
            <Field label="Fournisseur" className="sm:col-span-2">
              {(id) => (
                <select id={id} value={f.supplier} onChange={(e) => choose(e.target.value)} className={field}>
                  <option value={NEW}>Nouveau fournisseur…</option>
                  {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
              )}
            </Field>
          )}
          {f.supplier === NEW && (
            <>
              <TextField label="Nom du fournisseur" required maxLength={150} value={f.name} onChange={(name) => change({ name })} />
              <TextField label="SIREN (facultatif)" maxLength={9} inputMode="numeric" value={f.siren} onChange={(siren) => change({ siren })} />
            </>
          )}
          <TextField label="Numéro de la facture" required maxLength={60} value={f.number} onChange={(number) => change({ number })} />
          <TextField label="Date de la facture" type="date" required max={todayIso()} value={f.issued} onChange={(issued) => change({ issued })} />
          <TextField label="Montant HT" required inputMode="decimal" value={f.ht} onChange={(ht) => change({ ht, tva: vatOf(ht, f.rate) })} />
          <Field label="Taux de TVA">
            {(id) => (
              <select id={id} value={f.rate} onChange={(e) => change({ rate: e.target.value, tva: vatOf(f.ht, e.target.value) })} className={field}>
                {!FRENCH_TVA_RATES.some((r) => String(r.value) === f.rate) && <option value={f.rate}>{f.rate.replace('.', ',')} %</option>}
                {FRENCH_TVA_RATES.map((r) => <option key={r.value} value={String(r.value)}>{r.shortLabel}</option>)}
              </select>
            )}
          </Field>
          <TextField label="TVA (€)" inputMode="decimal" value={f.tva} onChange={(tva) => change({ tva })} />
          <div className="self-end pb-1.5 text-sm font-bold num">{fmtEur(toNumber(f.ht) + toNumber(f.tva))} TTC</div>
          <Field label="Nature de la dépense" className="sm:col-span-2">
            {(id) => <select id={id} value={f.nature} onChange={(e) => change({ nature: e.target.value })} className={field}>{natures.map((n) => <option key={n.code} value={n.code}>{n.label}</option>)}</select>}
          </Field>
        </fieldset>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="À payer avant le" type="date" required min={f.issued} value={f.due} onChange={(due) => change({ due })} />
          <TextField label="Note" maxLength={250} value={f.note} onChange={(note) => change({ note })} />
        </div>
        <p className={muted}>Reprenez la TVA écrite sur la facture. L’écriture est passée pour votre comptable, qui la validera.</p>
        <Actions busy={busy || reading} submit="Enregistrer" onCancel={onClose} />
      </form>
    </Modal>
  )
}

const PaymentModal: React.FC<{ company: Company; purchase: Purchase; onClose: () => void; onSaved: (message: string) => void }> = ({ company, purchase: p, onClose, onSaved }) => {
  const { busy, run, notices } = useAction()
  const [paidOn, setPaidOn] = useState(todayIso())
  const [method, setMethod] = useState('VIREMENT')
  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      await crm.payPurchase(company.id, p.id, paidOn, method)
      onSaved(`Facture ${p.number} notée payée.`)
    })
  }
  return (
    <Modal title={`Paiement de la facture ${p.number}`} onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        <p><strong>{p.supplier}</strong>, <span className="num">{fmtEur(p.amount_ttc)}</span> TTC.</p>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="Payée le" type="date" required max={todayIso()} value={paidOn} onChange={setPaidOn} />
          <Field label="Payée par">{(id) => <select id={id} value={method} onChange={(e) => setMethod(e.target.value)} className={field}>{Object.entries(METHODS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>}</Field>
        </div>
        <p className={muted}>ZLCompta ne paie rien : notez ici un paiement déjà fait.</p>
        <Actions busy={busy} submit="Noter comme payée" onCancel={onClose} />
      </form>
    </Modal>
  )
}

const Tile: React.FC<{ label: string; total: { count: number; ttc: number }; alert?: boolean; active: boolean; onClick: () => void }> = ({ label, total, alert, active, onClick }) => (
  <button type="button" aria-pressed={active} onClick={onClick} className={`${card} p-4 text-left cursor-pointer min-w-0 ${active ? 'ring-2 ring-pistache-500' : 'hover:border-pistache-400'}`}>
    <span className={`block ${muted}`}>{label}</span>
    <span className={`block text-xl font-bold num mt-1 ${alert && total.count ? 'text-red-700 dark:text-red-300' : ''}`}>{fmtEur(total.ttc)}</span>
    <span className={`block mt-0.5 ${muted}`}>{plural(total.count, 'facture')} TTC</span>
  </button>
)

const plain = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
const FILTERS: Record<PurchaseStatus, (p: Purchase) => boolean> = {
  A_PAYER: (p) => !p.paid_on,
  EN_RETARD: (p) => p.status === 'EN_RETARD',
  PAYEE: (p) => !!p.paid_on && p.paid_on.slice(0, 4) === todayIso().slice(0, 4),
}

export const AchatsPage: React.FC<{ company: Company }> = ({ company }) => {
  const [book, setBook] = useState<PurchaseBook | null>(null)
  const [filter, setFilter] = useState<PurchaseStatus | null>(null)
  const [search, setSearch] = useState('')
  const [edited, setEdited] = useState<Purchase | typeof NEW | null>(null)
  const [paying, setPaying] = useState<Purchase | null>(null)
  const { run, notices, setError } = useAction()
  const load = () => crm.purchases(company.id).then(setBook)
  useEffect(() => { load().catch((e) => setError(e.message)) }, [company.id])

  const saved = (message: string) => { setEdited(null); setPaying(null); run(async () => { await load(); return message }) }
  const shown = (book?.items || []).filter((p) => (!filter || FILTERS[filter](p)) && plain(`${p.supplier} ${p.number} ${p.description}`).includes(plain(search.trim())))
  const tile = (status: PurchaseStatus, label: string, total: { count: number; ttc: number }, alert = false) => (
    <Tile label={label} total={total} alert={alert} active={filter === status} onClick={() => setFilter(filter === status ? null : status)} />
  )

  return (
    <div className="space-y-4 text-xs">
      <PageTitle title="Factures d’achat" text="Ce que vous devez à vos fournisseurs, et ce que vous avez déjà payé.">
        <button type="button" disabled={!book} onClick={() => setEdited(NEW)} className={primary}><Plus className="w-3.5 h-3.5" /> Nouvelle facture d’achat</button>
      </PageTitle>
      {notices}
      {book && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          {tile('A_PAYER', 'À payer', book.totals.to_pay)}
          {tile('EN_RETARD', 'En retard', book.totals.late, true)}
          {tile('PAYEE', 'Payées cette année', book.totals.paid_this_year)}
        </div>
      )}
      {!!book?.items.length && <TextField label="Rechercher un achat" placeholder="Fournisseur, numéro ou note" value={search} onChange={setSearch} className="max-w-sm" />}
      <div className={`${card} relative overflow-x-auto`}>
        <table className="w-full text-xs">
          <thead>
            <tr className={`border-b border-[#e6ece0] dark:border-forest-700 text-left ${muted}`}>
              <th className="px-4 py-2.5">Fournisseur</th><th className="px-3 py-2.5">Facture</th><th className="px-3 py-2.5">Échéance</th><th className="px-3 py-2.5 text-right">Montant TTC</th><th className="px-3 py-2.5">État</th><th className="px-4 py-2.5"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {book && shown.length === 0 && <tr><td colSpan={6}><Empty>{book.items.length ? 'Aucune facture d’achat ne correspond.' : 'Aucune facture d’achat.'}</Empty></td></tr>}
            {shown.map((p) => (
              <tr key={p.id}>
                <td className="px-4 py-2.5"><span className="font-semibold">{p.supplier}</span><span className={`block ${muted}`}>{[p.nature_label, p.description].filter(Boolean).join(' · ')}</span></td>
                <td className="px-3 py-2.5 whitespace-nowrap">
                  <span className="num">{p.number}</span>
                  {p.document && <a href={crm.purchaseFileUrl(company.id, p.document.id)} target="_blank" rel="noreferrer" aria-label={`Voir la facture ${p.number}`} title={p.document.filename} className="inline-block align-middle ml-1.5 p-0.5"><Paperclip className="w-3.5 h-3.5" /></a>}
                  <span className={`block ${muted}`}>du {frDate(p.issue_date)}</span>
                </td>
                <td className="px-3 py-2.5 num whitespace-nowrap">{frDate(p.due_date)}</td>
                <td className="px-3 py-2.5 text-right num font-semibold whitespace-nowrap">{fmtEur(p.amount_ttc)}</td>
                <td className="px-3 py-2.5 whitespace-nowrap">
                  {p.paid_on ? <><span className="font-semibold text-pistache-800 dark:text-pistache-300">Payée le {frDate(p.paid_on)}</span><span className={`block ${muted}`}>{METHODS[p.payment_method]}</span></>
                    : p.days_late ? <span className="font-semibold text-red-700 dark:text-red-300">En retard de {plural(p.days_late, 'jour')}</span>
                    : <span className="font-semibold">À payer</span>}
                </td>
                <td className="px-4 py-2.5 text-right whitespace-nowrap">
                  {p.paid_on
                    ? <button type="button" onClick={() => run(async () => { await crm.undoPurchasePayment(company.id, p.id); await load(); return `La facture ${p.number} est de nouveau à payer.` })} className={secondary}><Undo2 className="w-3.5 h-3.5" /> Annuler le paiement</button>
                    : <button type="button" onClick={() => setPaying(p)} className={secondary}><Check className="w-3.5 h-3.5" /> Noter le paiement</button>}
                  <button type="button" aria-label={`Modifier la facture ${p.number}`} onClick={() => setEdited(p)} className="p-1.5 ml-1 cursor-pointer"><Pencil className="w-3.5 h-3.5" /></button>
                  <button type="button" aria-label={`Supprimer la facture ${p.number}`} onClick={() => window.confirm(`Supprimer la facture ${p.number} de ${p.supplier}, sa pièce et son écriture ?`) && run(async () => { await crm.deletePurchase(company.id, p.id); await load(); return 'Facture d’achat supprimée.' })} className="p-1.5 cursor-pointer text-red-700 dark:text-red-300"><Trash2 className="w-3.5 h-3.5" /></button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {edited && book && <PurchaseModal company={company} natures={book.natures} purchase={edited === NEW ? undefined : edited} onClose={() => { setEdited(null); load().catch(() => {}) }} onSaved={saved} />}
      {paying && <PaymentModal company={company} purchase={paying} onClose={() => setPaying(null)} onSaved={saved} />}
    </div>
  )
}
