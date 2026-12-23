import React, { useEffect, useState } from 'react'
import { FileText, Upload, Plus, CheckCircle2, Download } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { PdfPreview } from '../components/PdfPreview'
import { Company, FacturXInvoice, FiscalYear } from '../types'
import { mayValidate } from '../utils/rights'
import { FRENCH_TVA_RATES, parseTvaRate } from '../utils/tvaRates'

interface Props {
  company: Company
  fy: FiscalYear
}

const importMessage = (res: { invoice_number: string; amount_ttc: number; warnings?: string[] }) =>
  [
    `Facture ${res.invoice_number} importée (${fmtEur(res.amount_ttc)}). Écriture en brouillard : vérifiez le compte, puis validez-la.`,
    ...(res.warnings || []),
  ].join(' ')

/** Aujourd'hui si l'exercice le permet, sinon à saisir : la date d'une facture ne s'invente pas. */
const defaultIssueDate = (fy: FiscalYear) => {
  const today = new Date().toLocaleDateString('sv-SE')
  return today >= fy.start_date && today <= fy.end_date ? today : ''
}

const NO_MENTIONS = {
  address: '', postal_code: '', city: '', country: 'FR', description: '', quantity: '1', delivery_date: '', late_payment_terms: '', discount_terms: '',
}

export const FacturXPage: React.FC<Props> = ({ company, fy }) => {
  const [invoices, setInvoices] = useState<FacturXInvoice[]>([])
  const [selected, setSelected] = useState<FacturXInvoice | null>(null)
  const [showXml, setShowXml] = useState(false)
  const [mode, setMode] = useState<'CREATE' | 'IMPORT'>('CREATE')
  const [direction, setDirection] = useState<'SORTANTE' | 'ENTRANTE'>('SORTANTE')
  const [invNum, setInvNum] = useState('')
  const [party, setParty] = useState('')
  const [siren, setSiren] = useState('')
  const [ht, setHt] = useState('')
  const [tvaRate, setTvaRate] = useState('20')
  const [opCat, setOpCat] = useState('SERVICES')
  const [issueDate, setIssueDate] = useState(defaultIssueDate(fy))
  const [dueDate, setDueDate] = useState('')
  const [exemption, setExemption] = useState('')
  const [onDebits, setOnDebits] = useState(false)
  const [eRep, setERep] = useState(false)
  const [xmlInput, setXmlInput] = useState('')
  const [msg, setMsg] = useState('')
  const [mentions, setMentions] = useState(NO_MENTIONS)

  const load = () => {
    api.listFacturX(company.id).then((list) => {
      setInvoices(list)
      setSelected((current) => list.find((inv: FacturXInvoice) => inv.id === current?.id) || list[0] || null)
    })
  }

  useEffect(() => {
    load()
  }, [company.id])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg('')
    let res: any
    try {
      res = await api.createFacturX(company.id, {
        fiscal_year_id: fy.id,
        direction,
        invoice_number: invNum,
        issue_date: issueDate,
        due_date: dueDate || issueDate,
        counterparty_name: party,
        counterparty_siren: siren,
        counterparty_address: mentions.address,
        counterparty_postal_code: mentions.postal_code,
        counterparty_city: mentions.city,
        counterparty_country: mentions.country,
        description: mentions.description,
        quantity: parseFloat(mentions.quantity) || 0,
        delivery_date: mentions.delivery_date || null,
        late_payment_terms: mentions.late_payment_terms,
        discount_terms: mentions.discount_terms,
        operation_category: opCat,
        tva_on_debits: onDebits,
        tva_exemption_reason: exemption,
        amount_ht: parseFloat(ht) || 0,
        tva_rate: parseTvaRate(tvaRate, 20),
        profile: 'EN16931',
        e_reporting_required: eRep,
        auto_book: true,
      })
    } catch (err: any) {
      setMsg(err.message)
      return
    }
    setMsg(`Facture ${res.invoice_number} créée, écriture ${mayValidate() ? 'validée' : 'en brouillard'} ✓ Elle n'est pas transmise : envoyez-la au client ou déposez-la sur votre plateforme agréée.`)
    setInvNum('')
    setParty('')
    setHt('')
    setMentions({ ...NO_MENTIONS, late_payment_terms: mentions.late_payment_terms, discount_terms: mentions.discount_terms })
    load()
  }

  const handleImport = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg('')
    try {
      const res = await api.importFacturXXml(company.id, {
        fiscal_year_id: fy.id,
        xml_content: xmlInput,
        direction: 'ENTRANTE',
        auto_book: true,
      })
      setMsg(importMessage(res))
      setXmlInput('')
      load()
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const handleStatus = async (id: number, status: string) => {
    await api.updateFacturXStatus(company.id, id, status)
    load()
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Facturation Électronique 2026 — Factur-X (EN 16931) & E-Reporting
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Création et import de factures au format Factur-X, avec leur écriture. ZLCompta ne transmet rien : le dépôt se fait sur votre plateforme agréée, et le statut se suit à la main.
          </p>
        </div>
        <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
          <button
            onClick={() => setMode('CREATE')}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              mode === 'CREATE' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            <Plus className="w-3.5 h-3.5" /> Émettre Factur-X
          </button>
          <button
            onClick={() => setMode('IMPORT')}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              mode === 'IMPORT' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            <Upload className="w-3.5 h-3.5" /> Importer XML entrant
          </button>
        </div>
      </div>

      {msg && (
        <div className="p-3.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-pistache-600" />
          {msg}
        </div>
      )}

      {mode === 'CREATE' ? (
        <form
          onSubmit={handleCreate}
          className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs space-y-4"
        >
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Flux</label>
              <select
                value={direction}
                onChange={(e) => setDirection(e.target.value as any)}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs font-semibold"
              >
                <option value="SORTANTE">Facture Sortante (Vente)</option>
                <option value="ENTRANTE">Facture Entrante (Achat)</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">N° Facture</label>
              <input
                required
                value={invNum}
                onChange={(e) => setInvNum(e.target.value)}
                placeholder="FX-2026-001"
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Tiers (Client / Fournisseur)</label>
              <input
                required
                value={party}
                onChange={(e) => setParty(e.target.value)}
                placeholder="Ex: Atelier Solaire SAS"
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">SIREN du tiers (vide pour un particulier)</label>
              <input
                value={siren}
                onChange={(e) => setSiren(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-address">Adresse du tiers</label>
              <input
                id="fx-address"
                value={mentions.address}
                onChange={(e) => setMentions({ ...mentions, address: e.target.value })}
                required={direction === 'SORTANTE'}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-postal_code">Code postal</label>
              <input
                id="fx-postal_code"
                value={mentions.postal_code}
                onChange={(e) => setMentions({ ...mentions, postal_code: e.target.value })}
                required={direction === 'SORTANTE' && mentions.country === 'FR'}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-city">Ville</label>
              <input
                id="fx-city"
                value={mentions.city}
                onChange={(e) => setMentions({ ...mentions, city: e.target.value })}
                required={direction === 'SORTANTE'}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-country">Pays (deux lettres)</label>
              <input
                id="fx-country"
                value={mentions.country}
                onChange={(e) => setMentions({ ...mentions, country: e.target.value })}
                required
                pattern="[A-Z]{2}"
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <div className="md:col-span-2">
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-description">Désignation du bien ou du service</label>
              <input
                id="fx-description"
                value={mentions.description}
                onChange={(e) => setMentions({ ...mentions, description: e.target.value })}
                required={direction === 'SORTANTE'}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-quantity">Quantité</label>
              <input
                id="fx-quantity"
                value={mentions.quantity}
                onChange={(e) => setMentions({ ...mentions, quantity: e.target.value })}
                type="number"
                min="0.0001"
                step="any"
                required
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-delivery_date">Livraison ou fin de prestation, si autre date</label>
              <input
                id="fx-delivery_date"
                value={mentions.delivery_date}
                onChange={(e) => setMentions({ ...mentions, delivery_date: e.target.value })}
                type="date"
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
          </div>
          {direction === 'SORTANTE' && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-late_payment_terms">Pénalités de retard (vide : taux légal par défaut)</label>
              <input
                id="fx-late_payment_terms"
                value={mentions.late_payment_terms}
                onChange={(e) => setMentions({ ...mentions, late_payment_terms: e.target.value })}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1" htmlFor="fx-discount_terms">Escompte (vide : pas d'escompte)</label>
              <input
                id="fx-discount_terms"
                value={mentions.discount_terms}
                onChange={(e) => setMentions({ ...mentions, discount_terms: e.target.value })}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            </div>
          )}
          <div className="grid grid-cols-1 md:grid-cols-5 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Catégorie (mention 2026)</label>
              <select
                value={opCat}
                onChange={(e) => setOpCat(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              >
                <option value="SERVICES">Prestations de services</option>
                <option value="BIENS">Livraison de biens</option>
                <option value="MIXTE">Opération mixte</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Montant HT (€)</label>
              <input
                type="number"
                step="0.01"
                min="0.01"
                required
                value={ht}
                onChange={(e) => setHt(e.target.value)}
                placeholder="4500.00"
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Taux TVA</label>
              <select
                value={tvaRate}
                onChange={(e) => setTvaRate(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              >
                {FRENCH_TVA_RATES.map((r) => (
                  <option key={r.value} value={String(r.value)}>
                    {r.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Date de facture</label>
              <input
                type="date"
                required
                min={fy.start_date}
                max={fy.end_date}
                value={issueDate}
                onChange={(e) => setIssueDate(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Échéance</label>
              <input
                type="date"
                required
                min={issueDate}
                value={dueDate}
                onChange={(e) => setDueDate(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            {parseTvaRate(tvaRate, 20) === 0 && (
              <div className="md:col-span-2">
                <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Motif de l’absence de TVA</label>
                <input
                  value={exemption}
                  onChange={(e) => setExemption(e.target.value)}
                  placeholder="Ex. : Exonération, art. 262 I du CGI (vide en franchise : art. 293 B)"
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
                />
              </div>
            )}
            <label className="flex items-center gap-2 text-xs pb-2 cursor-pointer">
              <input type="checkbox" checked={onDebits} onChange={(e) => setOnDebits(e.target.checked)} />
              TVA sur les débits (option)
            </label>
            <label className="flex items-center gap-2 text-xs pb-2 cursor-pointer">
              <input type="checkbox" checked={eRep} onChange={(e) => setERep(e.target.checked)} />
              Flux soumis à E-Reporting (B2C / Export)
            </label>
            <button
              type="submit"
              className="py-2.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer"
            >
              Générer XML EN 16931 & Comptabiliser
            </button>
          </div>
        </form>
      ) : (
        <form
          onSubmit={handleImport}
          className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs space-y-3"
        >
          <label className="block text-xs font-bold">Coller un payload XML Factur-X (CrossIndustryInvoice EN 16931)</label>
          <textarea
            rows={6}
            required
            value={xmlInput}
            onChange={(e) => setXmlInput(e.target.value)}
            placeholder="<rsm:CrossIndustryInvoice ...>...</rsm:CrossIndustryInvoice>"
            className="w-full num text-xs p-3 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
          />
          <button
            type="submit"
            className="px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer"
          >
            Analyser le XML & Pré-comptabiliser automatiquement
          </button>
        </form>
      )}

      {/* Liste et aperçu de la facture */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 shadow-xs space-y-2.5">
          <h2 className="text-sm font-bold">Factures Factur-X ({invoices.length})</h2>
          {invoices.map((inv) => (
            <div
              key={inv.id}
              onClick={() => setSelected(inv)}
              className={`p-3 rounded-xl border text-xs cursor-pointer transition ${
                selected?.id === inv.id
                  ? 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-400'
                  : 'border-[#eef3e8] dark:border-forest-800 hover:bg-[#fafbf8] dark:hover:bg-forest-800'
              }`}
            >
              <div className="flex items-center justify-between font-bold">
                <span>{inv.invoice_number}</span>
                <span className="num text-pistache-700 dark:text-pistache-400">{fmtEur(inv.amount_ttc)}</span>
              </div>
              <div className="text-[11px] text-[#5c7361] mt-0.5">
                {inv.counterparty_name} • {inv.direction}
              </div>
              <div className="flex items-center justify-between mt-2">
                <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-pistache-100 dark:bg-pistache-500/20 text-pistache-800 dark:text-pistache-300">
                  {inv.lifecycle_status}
                </span>
                <select
                  value={inv.lifecycle_status}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => handleStatus(inv.id, e.target.value)}
                  className="text-[10px] px-1.5 py-0.5 rounded border border-[#dce6d2] dark:border-forest-700 bg-transparent"
                >
                  <option value="EMISE">Émise, non transmise</option>
                  <option value="DEPOSEE">Déposée</option>
                  <option value="RECUE">Reçue</option>
                  <option value="APPROUVEE">Approuvée</option>
                  <option value="ENCAISSEE">Encaissée</option>
                  <option value="REJETEE">Rejetée</option>
                </select>
              </div>
            </div>
          ))}
        </div>

        <div className="lg:col-span-2 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 shadow-xs space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-bold flex items-center gap-1.5">
              <FileText className="w-4 h-4 text-pistache-600" />
              {selected ? `Facture ${selected.invoice_number}` : 'Aperçu de la facture'}
            </h2>
            <div className="flex items-center gap-2">
              <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 cursor-pointer hover:bg-pistache-200">
                <Upload className="w-3.5 h-3.5" /> Importer un PDF Factur-X
                <input
                  type="file"
                  accept="application/pdf"
                  className="hidden"
                  onChange={async (e) => {
                    const f = e.target.files?.[0]
                    if (!f) return
                    setMsg('')
                    try {
                      const res = await api.importFacturXPdf(company.id, fy.id, f)
                      setMsg(importMessage(res))
                      load()
                    } catch (err: any) {
                      setMsg(err.message)
                    }
                  }}
                />
              </label>
              {selected && (
                <button
                  type="button"
                  onClick={() => setShowXml(!showXml)}
                  className="px-3 py-1.5 rounded-xl text-xs font-semibold bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 cursor-pointer"
                >
                  {showXml ? 'Voir le PDF' : 'Voir le XML'}
                </button>
              )}
              {selected && (
                <a
                  href={api.getFacturXPdfUrl(company.id, selected.id)}
                  download
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90"
                >
                  <Download className="w-3.5 h-3.5" /> Télécharger PDF/A-3 Hybride
                </a>
              )}
            </div>
          </div>
          {!selected ? (
            <div className="text-xs text-[#5c7361] py-10 text-center">Sélectionnez une facture pour l'afficher.</div>
          ) : showXml ? (
            <pre className="num text-[11px] bg-[#14291a] text-pistache-200 p-4 rounded-xl overflow-x-auto max-h-96 leading-relaxed">
              {selected.xml_payload}
            </pre>
          ) : (
            <PdfPreview
              url={api.getFacturXPdfUrl(company.id, selected.id)}
              title={`Facture ${selected.invoice_number}`}
              loadingLabel="Préparation de la facture…"
              errorLabel="Cette facture n'a pas pu être affichée en PDF."
            />
          )}
        </div>
      </div>
    </div>
  )
}
