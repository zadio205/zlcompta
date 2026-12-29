import React, { useEffect, useState } from 'react'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import { fmtEur } from '../../api/client'
import { CatalogItem, crm, ItemInput } from '../../api/entreprise'
import { Actions, card, Empty, Field, field, Modal, muted, PageTitle, primary, TextField, toNumber, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'
import { SALE_ACCOUNTS } from '../../utils/invoiceLines'
import { formatTvaRate, FRENCH_TVA_RATES, vatRateFor } from '../../utils/tvaRates'

const ItemModal: React.FC<{ company: Company; item?: CatalogItem; onClose: () => void; onSaved: () => void }> = ({ company, item, onClose, onSaved }) => {
  const { busy, run, notices } = useAction()
  const [f, setF] = useState({
    reference: item?.reference || '', designation: item?.designation || '', unit: item?.unit || '', price: item ? String(item.price_ht).replace('.', ',') : '',
    tva_rate: String(item?.tva_rate ?? vatRateFor(company)), account_num: item?.account_num || '', active: item?.active ?? true,
  })
  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      const { price, tva_rate, ...rest } = f
      await crm.saveItem(company.id, { ...rest, price_ht: toNumber(price), tva_rate: Number(tva_rate) } as ItemInput, item?.id)
      onSaved()
    })
  }
  return (
    <Modal title={item ? `Modifier ${item.designation}` : 'Nouvel article'} onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="Désignation" required maxLength={200} value={f.designation} onChange={(designation) => setF({ ...f, designation })} className="sm:col-span-2" />
          <TextField label="Prix unitaire HT" required inputMode="decimal" value={f.price} onChange={(price) => setF({ ...f, price })} />
          <TextField label="Unité (heure, pièce, m²…)" maxLength={30} value={f.unit} onChange={(unit) => setF({ ...f, unit })} />
          <TextField label="Référence" maxLength={40} value={f.reference} onChange={(reference) => setF({ ...f, reference })} />
          <Field label="TVA">{(id) => <select id={id} value={f.tva_rate} onChange={(e) => setF({ ...f, tva_rate: e.target.value })} className={field}>{FRENCH_TVA_RATES.map((r) => <option key={r.value} value={String(r.value)}>{r.shortLabel}</option>)}</select>}</Field>
          <Field label="Nature de la vente" className="sm:col-span-2">{(id) => <select id={id} value={f.account_num} onChange={(e) => setF({ ...f, account_num: e.target.value })} className={field}>{SALE_ACCOUNTS.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}</select>}</Field>
        </div>
        <label className="flex items-center gap-2"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} /> Proposer dans les devis et factures</label>
        <Actions busy={busy} submit="Enregistrer" onCancel={onClose} />
      </form>
    </Modal>
  )
}

export const CataloguePage: React.FC<{ company: Company }> = ({ company }) => {
  const [items, setItems] = useState<CatalogItem[] | null>(null)
  const [edited, setEdited] = useState<CatalogItem | 'new' | null>(null)
  const { run, notices, setError } = useAction()
  const load = () => crm.catalogue(company.id).then(setItems).catch((e) => setError(e.message))
  useEffect(() => { load() }, [company.id])

  return (
    <div className="space-y-4">
      <PageTitle title="Catalogue" text="Vos produits et prestations, à reprendre en un clic dans un devis. Changer un prix ne modifie pas les documents déjà faits.">
        <button type="button" onClick={() => setEdited('new')} className={primary}><Plus className="w-3.5 h-3.5" /> Nouvel article</button>
      </PageTitle>
      {notices}
      <div className={`${card} relative overflow-x-auto`}>
        <table className="w-full text-xs">
          <thead>
            <tr className={`border-b border-[#e6ece0] dark:border-forest-700 text-left ${muted}`}>
              <th className="px-4 py-2.5">Désignation</th><th className="px-3 py-2.5">Référence</th><th className="px-3 py-2.5 text-right">Prix HT</th><th className="px-3 py-2.5 text-right">TVA</th><th className="px-4 py-2.5"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {items?.length === 0 && <tr><td colSpan={5}><Empty>Catalogue vide. Ajoutez ce que vous vendez le plus souvent.</Empty></td></tr>}
            {items?.map((i) => (
              <tr key={i.id} className={i.active ? '' : 'opacity-60'}>
                <td className="px-4 py-2.5 font-semibold">{i.designation}{!i.active && <span className="font-normal"> (retiré des devis)</span>}</td>
                <td className="px-3 py-2.5 num">{i.reference || '—'}</td>
                <td className="px-3 py-2.5 text-right num whitespace-nowrap">{fmtEur(i.price_ht)}{i.unit && ` / ${i.unit}`}</td>
                <td className="px-3 py-2.5 text-right num">{formatTvaRate(i.tva_rate)}</td>
                <td className="px-4 py-2.5 text-right whitespace-nowrap">
                  <button type="button" aria-label={`Modifier ${i.designation}`} onClick={() => setEdited(i)} className="p-1.5 cursor-pointer"><Pencil className="w-3.5 h-3.5" /></button>
                  <button type="button" aria-label={`Supprimer ${i.designation}`} onClick={() => window.confirm(`Supprimer « ${i.designation} » du catalogue ?`) && run(async () => { await crm.deleteItem(company.id, i.id); await load(); return 'Article supprimé.' })} className="p-1.5 cursor-pointer text-red-700 dark:text-red-300"><Trash2 className="w-3.5 h-3.5" /></button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {edited && <ItemModal company={company} item={edited === 'new' ? undefined : edited} onClose={() => setEdited(null)} onSaved={() => { setEdited(null); run(async () => { await load(); return 'Article enregistré.' }) }} />}
    </div>
  )
}
