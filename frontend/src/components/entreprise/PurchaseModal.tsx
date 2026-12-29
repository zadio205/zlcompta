import React, { useEffect, useRef, useState } from 'react'
import { FileUp, Paperclip } from 'lucide-react'
import { fmtEur } from '../../api/client'
import { crm, Purchase, PurchaseBook, PurchaseReading, ReceivedInvoice, Supplier } from '../../api/entreprise'
import { Company } from '../../types'
import { addDays, todayIso } from '../../utils/fiscalYear'
import { FRENCH_TVA_RATES } from '../../utils/tvaRates'
import { Actions, Field, field, Modal, muted, TextField, toNumber, useAction } from './ui'

const NEW = 'new'
const written = (n: number) => n.toFixed(2).replace('.', ',')
const vatOf = (ht: string, rate: string) => written(Math.round(toNumber(ht) * Number(rate)) / 100)

interface Props {
  company: Company
  natures: PurchaseBook['natures']
  purchase?: Purchase
  /** Facture arrivée par la plateforme : son fichier est déjà là, il n'y a rien à joindre. */
  received?: ReceivedInvoice
  onClose: () => void
  onSaved: (message: string) => void
}

export const PurchaseModal: React.FC<Props> = ({ company, natures, purchase: p, received, onClose, onSaved }) => {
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
  const fill = async (source: () => Promise<PurchaseReading>) => {
    const turn = ++lastFile.current
    setReading(true)
    try {
      const found = await source()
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
  const chooseFile = (chosen: File | null) => {
    lastFile.current++
    setFile(chosen)
    setRead(null)
    setError('')
    setReading(false)
    if (chosen && !p && !savedId) fill(() => crm.readPurchaseFile(company.id, chosen))
  }
  useEffect(() => {
    if (received) fill(() => crm.readReceived(company.id, received.id))
    return () => { lastFile.current++ }
  }, [company.id, received?.id])
  const choose = (supplier: string) => {
    const terms = suppliers?.find((s) => String(s.id) === supplier)?.payment_terms_days
    change({ supplier, ...(terms !== undefined && f.issued ? { due: addDays(f.issued, terms) } : {}) })
  }

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      const who = f.supplier === NEW ? { supplier: { name: f.name, siren: f.siren } } : { supplier_id: Number(f.supplier) }
      const data = {
        ...who, number: f.number, issue_date: f.issued, due_date: f.due || null, amount_ht: toNumber(f.ht), tva_rate: Number(f.rate), amount_tva: toNumber(f.tva),
        nature: f.nature, description: f.note,
      }
      const kept = received ? await crm.bookReceived(company.id, received.id, data) : await crm.savePurchase(company.id, data, savedId)
      setSavedId(kept.id)
      if (file) await crm.attachPurchaseFile(company.id, kept.id, file)
      onSaved(p ? 'Facture d’achat corrigée.' : 'Facture d’achat enregistrée.')
    })
  }

  return (
    <Modal title={p ? `Modifier la facture ${p.number}` : 'Nouvelle facture d’achat'} onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        {received ? (
          received.document_id && <a href={crm.purchaseFileUrl(company.id, received.document_id)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 font-semibold underline"><Paperclip className="w-3.5 h-3.5" /> Ouvrir la facture reçue</a>
        ) : (
          <Field label="Facture reçue (PDF ou photo)">
            {(id) => <input id={id} type="file" accept="application/pdf,image/png,image/jpeg" onChange={(e) => chooseFile(e.target.files?.[0] || null)} className={field} />}
          </Field>
        )}
        {p?.document && <p className={muted}>Pièce actuelle : {p.document.filename}. Un nouveau fichier la remplace.</p>}
        {!p && !file && !received && <p className={`flex items-center gap-1.5 ${muted}`}><FileUp className="w-3.5 h-3.5 shrink-0" /> Ajoutez la facture : ZLCompta remplit le formulaire. La lecture se fait sur votre ordinateur.</p>}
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
