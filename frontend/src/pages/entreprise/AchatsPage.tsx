import React, { useEffect, useState } from 'react'
import { Check, Paperclip, Pencil, Plus, Trash2, Undo2 } from 'lucide-react'
import { fmtEur } from '../../api/client'
import { crm, Purchase, PurchaseBook, PurchaseStatus } from '../../api/entreprise'
import { PurchaseModal } from '../../components/entreprise/PurchaseModal'
import { Actions, card, Empty, Field, field, frDate, Modal, muted, PageTitle, plural, primary, secondary, TextField, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'
import { todayIso } from '../../utils/fiscalYear'

const METHODS: Record<string, string> = { VIREMENT: 'Virement', PRELEVEMENT: 'Prélèvement', CB: 'Carte bancaire', CHEQUE: 'Chèque', ESPECES: 'Espèces', AUTRE: 'Autre moyen' }
const NEW = 'new'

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
