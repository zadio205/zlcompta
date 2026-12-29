import React, { useState } from 'react'
import { ArrowRight, Bell, ChevronDown, ChevronRight, Download, FileMinus, Percent } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { CatalogItem, crm } from '../../api/entreprise'
import { CommercialDocument, Company, FiscalYear } from '../../types'
import { addDays, dateWithin, todayIso } from '../../utils/fiscalYear'
import { emptyLine, needsExemption, toLines } from '../../utils/invoiceLines'
import { formatTvaRate, vatRateFor } from '../../utils/tvaRates'
import { LineEditor } from './LineEditor'

const field = 'w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950'
const label = 'block font-semibold text-[#5c7361] mb-1'
const small = 'inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 text-[11px] cursor-pointer'

const KINDS: Record<string, string> = { ACOMPTE: 'Acompte', SOLDE: 'Solde' }
export const DOC_TYPES: Record<string, string> = { DEVIS: 'Devis', FACTURE: 'Facture', AVOIR: 'Avoir' }
export const DOC_STATUSES: Record<string, string> = { EMIS: 'Émis', ACCEPTE: 'Accepté', REFUSE: 'Refusé', CONVERTI: 'Facturé', PAYE: 'Payé', EN_RETARD: 'En retard' }

interface Props {
  company: Company
  fy: FiscalYear
  parties: any[]
  documents: CommercialDocument[]
  onDone: (message: string) => void
  onError: (message: string) => void
  catalogue?: CatalogItem[]
  /** Écran des relances, s'il existe : la relance s'y rédige au lieu d'être seulement comptée. */
  onRemind?: () => void
}

export const DocumentsTab: React.FC<Props> = ({ company, fy, parties, documents, onDone, onError, catalogue, onRemind }) => {
  const clients = parties.filter((p) => p.party_type === 'CLIENT')
  const rate = vatRateFor(company)
  const [docType, setDocType] = useState<'DEVIS' | 'FACTURE'>('DEVIS')
  const [partyId, setPartyId] = useState('')
  const [subject, setSubject] = useState('')
  const [issueDate, setIssueDate] = useState(dateWithin(fy))
  const [lines, setLines] = useState([emptyLine(rate)])
  const [exemption, setExemption] = useState('')
  const [opened, setOpened] = useState<number | null>(null)
  const [deposit, setDeposit] = useState<{ id: number; value: string; unit: 'PERCENT' | 'HT' } | null>(null)
  const [busy, setBusy] = useState(false)
  const party = clients.find((p) => String(p.id) === partyId) || clients[0]

  const run = async (action: () => Promise<string>) => {
    if (busy) return
    setBusy(true)
    try {
      onDone(await action())
    } catch (e: any) {
      onError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const create = (e: React.FormEvent) => {
    e.preventDefault()
    if (!party) return
    run(async () => {
      const res = await api.createCommercialDoc(company.id, {
        fiscal_year_id: fy.id,
        third_party_id: party.id,
        doc_type: docType,
        issue_date: issueDate,
        due_date: addDays(issueDate, party.payment_terms_days ?? 30),
        description: subject,
        lines: toLines(lines),
        tva_exemption_reason: exemption,
      })
      setLines([emptyLine(rate)])
      setSubject('')
      setExemption('')
      return docType === 'DEVIS'
        ? `Devis ${res.doc_number} créé (${fmtEur(res.amount_ttc)} TTC) ✓`
        : `Facture ${res.doc_number} émise (${fmtEur(res.amount_ttc)} TTC), avec son Factur-X et son écriture ✓ Elle n'est pas transmise au client.`
    })
  }

  /** Motif demandé pour une ligne sans TVA ; null si l'utilisateur renonce. */
  const askReason = (d: CommercialDocument): string | null =>
    d.lines.every((l) => l.tva_rate) || (company.tva_regime || '').toUpperCase().startsWith('FRANCHISE')
      ? ''
      : window.prompt('Facture sans TVA : motif à indiquer (article du CGI, export, autoliquidation…)')

  const invoice = (d: CommercialDocument) => {
    const reason = askReason(d)
    if (reason === null) return
    run(async () => {
      const r = await api.convertQuote(company.id, d.id, reason)
      return d.deposits.length ? `Facture de solde ${r.doc_number} émise : ${fmtEur(r.amount_ttc)} TTC après acomptes ✓` : `Converti en facture ${r.doc_number} ✓`
    })
  }

  const invoiceDeposit = (e: React.FormEvent, d: CommercialDocument) => {
    e.preventDefault()
    const value = parseFloat((deposit?.value || '').replace(/\s/g, '').replace(',', '.'))
    const reason = askReason(d)
    if (!deposit || reason === null) return
    run(async () => {
      const r = await api.createDepositInvoice(company.id, d.id, { [deposit.unit === 'PERCENT' ? 'percent' : 'amount_ht']: value, tva_exemption_reason: reason })
      setDeposit(null)
      return `Facture d'acompte ${r.doc_number} émise (${fmtEur(r.amount_ttc)} TTC) ✓`
    })
  }

  return (
    <div className="space-y-4">
      <form onSubmit={create} className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3 text-xs">
        <div className="grid grid-cols-1 md:grid-cols-5 gap-2.5">
          <div>
            <label className={label} htmlFor="doc-type">Type</label>
            <select id="doc-type" value={docType} onChange={(e) => setDocType(e.target.value as any)} className={field}>
              <option value="DEVIS">Devis</option>
              <option value="FACTURE">Facture</option>
            </select>
          </div>
          <div>
            <label className={label} htmlFor="doc-party">Client</label>
            <select id="doc-party" value={party ? String(party.id) : ''} onChange={(e) => setPartyId(e.target.value)} className={field}>
              {clients.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </div>
          <div className="md:col-span-2">
            <label className={label} htmlFor="doc-subject">Objet (vide : la première ligne)</label>
            <input id="doc-subject" maxLength={250} value={subject} onChange={(e) => setSubject(e.target.value)} className={field} />
          </div>
          <div>
            <label className={label} htmlFor="doc-date">Date</label>
            <input id="doc-date" type="date" required min={fy.start_date} max={fy.end_date} value={issueDate} onChange={(e) => setIssueDate(e.target.value)} className={`${field} num`} />
          </div>
        </div>
        <LineEditor lines={lines} onChange={setLines} defaultRate={rate} catalogue={catalogue} />
        {docType === 'FACTURE' && needsExemption(lines, company.tva_regime) && (
          <div>
            <label className={label} htmlFor="doc-exemption">Motif de l’absence de TVA</label>
            <input id="doc-exemption" required value={exemption} onChange={(e) => setExemption(e.target.value)} placeholder="Ex. : Exonération, art. 262 I du CGI" className={field} />
          </div>
        )}
        <div className="flex flex-wrap items-center justify-end gap-3">
          {!party && <span className="text-[#5c7361]">Créez d’abord un client.</span>}
          {docType === 'FACTURE' && <span className="text-[#5c7361]">Une facture émise est numérotée et comptabilisée : seul un avoir l’annule.</span>}
          <button type="submit" disabled={busy || !party} className="py-2 px-4 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer disabled:opacity-50">
            {docType === 'DEVIS' ? 'Créer le devis' : 'Émettre la facture'}
          </button>
        </div>
      </form>

      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="bg-[#f6f9f2] dark:bg-forest-800 border-b border-[#e6ece0] dark:border-forest-700 text-[#5c7361]">
              <th className="text-left px-4 py-2.5">Numéro</th>
              <th className="text-left px-3 py-2.5">Tiers</th>
              <th className="text-left px-3 py-2.5">Description</th>
              <th className="text-right px-3 py-2.5">HT</th>
              <th className="text-right px-3 py-2.5">TTC</th>
              <th className="text-left px-3 py-2.5">Statut</th>
              <th className="text-right px-4 py-2.5">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {documents.length === 0 && (
              <tr><td colSpan={7} className="px-4 py-6 text-center text-[#5c7361]">Aucun document sur cet exercice.</td></tr>
            )}
            {documents.map((d) => (
              <React.Fragment key={d.id}>
                <tr>
                  <td className="px-4 py-2.5 num font-bold whitespace-nowrap">
                    <button type="button" aria-expanded={opened === d.id} aria-label={`Détail de ${d.doc_number}`} onClick={() => setOpened(opened === d.id ? null : d.id)} className="inline-flex items-center gap-1 cursor-pointer">
                      {opened === d.id ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />} {d.doc_number}
                    </button>
                  </td>
                  <td className="px-3 py-2.5 font-semibold">{d.party_name}</td>
                  <td className="px-3 py-2.5">
                    {KINDS[d.kind] && <span className="mr-1.5 px-1.5 py-0.5 rounded bg-sky-100 text-sky-800 text-[10px] font-semibold">{KINDS[d.kind]}</span>}
                    {d.description}
                  </td>
                  <td className="px-3 py-2.5 text-right num whitespace-nowrap">{fmtEur(d.amount_ht)}</td>
                  <td className="px-3 py-2.5 text-right num font-bold whitespace-nowrap">{fmtEur(d.amount_ttc)}</td>
                  <td className="px-3 py-2.5">
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-pistache-100 text-pistache-800 whitespace-nowrap">{d.credited ? 'Annulé par avoir' : DOC_STATUSES[d.status] || d.status}</span>
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex flex-wrap justify-end gap-1.5">
                      {d.facturx_id && (
                        <a href={api.getFacturXPdfUrl(company.id, d.facturx_id)} download className={small}>
                          <Download className="w-3 h-3" /> PDF
                        </a>
                      )}
                      {d.doc_type === 'DEVIS' && (
                        <a href={crm.quotePdfUrl(company.id, d.id)} download className={small}>
                          <Download className="w-3 h-3" /> PDF
                        </a>
                      )}
                      {d.doc_type === 'DEVIS' && d.status === 'EMIS' && (
                        <>
                          <button type="button" disabled={busy} onClick={() => run(async () => { await crm.decideQuote(company.id, d.id, true); return `Devis ${d.doc_number} noté comme accepté ✓` })} className={small}>
                            Accepté
                          </button>
                          <button type="button" disabled={busy} onClick={() => window.confirm(`Le client a refusé le devis ${d.doc_number} ?`) && run(async () => { await crm.decideQuote(company.id, d.id, false); return `Devis ${d.doc_number} noté comme refusé ✓` })} className={small}>
                            Refusé
                          </button>
                        </>
                      )}
                      {d.doc_type === 'DEVIS' && d.status !== 'CONVERTI' && d.status !== 'REFUSE' && (
                        <>
                          {d.remaining_ht > 0 && (
                            <button type="button" onClick={() => setDeposit(deposit?.id === d.id ? null : { id: d.id, value: '30', unit: 'PERCENT' })} className={small}>
                              <Percent className="w-3 h-3" /> Acompte
                            </button>
                          )}
                          <button type="button" disabled={busy} onClick={() => invoice(d)} className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[#14291a] text-white text-[11px] font-semibold cursor-pointer disabled:opacity-50">
                            <ArrowRight className="w-3 h-3" /> {d.deposits.length ? 'Facturer le solde' : 'Facturer'}
                          </button>
                        </>
                      )}
                      {d.doc_type === 'FACTURE' && !d.credited && (
                        <>
                          {d.status !== 'PAYE' && (
                            <>
                              <button type="button" disabled={busy} onClick={() => run(async () => { await api.markDocPaid(company.id, d.id); return `Facture ${d.doc_number} marquée PAYÉE ✓` })} className="px-2 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-semibold cursor-pointer disabled:opacity-50">
                                Payée
                              </button>
                              {(!onRemind || d.due_date < todayIso()) && <button type="button" disabled={busy} onClick={() => (onRemind ? onRemind() : run(async () => (await api.remindDoc(company.id, d.id)).message))} className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-amber-300 bg-amber-50 text-amber-800 text-[11px] cursor-pointer disabled:opacity-50">
                                <Bell className="w-3 h-3" /> Relancer
                              </button>}
                            </>
                          )}
                          <button type="button" disabled={busy} onClick={() => run(async () => `Avoir ${(await api.createCreditNote(company.id, d.id)).doc_number} généré ✓`)} className={small}>
                            <FileMinus className="w-3 h-3" /> Avoir
                          </button>
                        </>
                      )}
                    </div>
                  </td>
                </tr>
                {deposit?.id === d.id && (
                  <tr className="bg-[#fafbf8] dark:bg-forest-800/40">
                    <td colSpan={7} className="px-4 py-3">
                      <form onSubmit={(e) => invoiceDeposit(e, d)} className="flex flex-wrap items-center justify-end gap-2">
                        <label htmlFor="deposit-value" className="font-semibold">Facture d’acompte de</label>
                        <input id="deposit-value" required inputMode="decimal" value={deposit.value} onChange={(e) => setDeposit({ ...deposit, value: e.target.value })} className="w-24 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-950 num text-right" />
                        <select aria-label="Unité de l’acompte" value={deposit.unit} onChange={(e) => setDeposit({ ...deposit, unit: e.target.value as any })} className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-950">
                          <option value="PERCENT">% du devis</option>
                          <option value="HT">€ HT</option>
                        </select>
                        <span className="text-[#5c7361]">Reste à facturer : {fmtEur(d.remaining_ht)} HT</span>
                        <button type="submit" disabled={busy} className="px-3 py-1.5 rounded-lg bg-[#14291a] text-white font-semibold cursor-pointer disabled:opacity-50">Émettre l’acompte</button>
                      </form>
                    </td>
                  </tr>
                )}
                {opened === d.id && (
                  <tr className="bg-[#fafbf8] dark:bg-forest-800/40">
                    <td colSpan={7} className="px-4 py-3">
                      <table className="w-full">
                        <tbody>
                          {d.lines.map((l, i) => (
                            <tr key={i}>
                              <td className="py-1 pr-3">{l.description}</td>
                              <td className="py-1 pr-3 text-right num whitespace-nowrap">{String(l.quantity).replace('.', ',')} × {fmtEur(l.unit_price)}</td>
                              <td className="py-1 pr-3 text-right num whitespace-nowrap">TVA {formatTvaRate(l.tva_rate)}</td>
                              <td className="py-1 text-right num font-semibold whitespace-nowrap">{fmtEur(l.amount_ht || 0)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      <p className="mt-2 text-[#5c7361]">
                        Du {d.issue_date.split('-').reverse().join('/')}, échéance le {d.due_date.split('-').reverse().join('/')}.
                        {d.quote_number && ` Devis d’origine : ${d.quote_number}.`}
                        {d.deposits.length > 0 && ` Acomptes facturés : ${d.deposits.map((x) => `${x.doc_number} (${fmtEur(x.amount_ht)} HT)`).join(', ')}.`}
                      </p>
                    </td>
                  </tr>
                )}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
