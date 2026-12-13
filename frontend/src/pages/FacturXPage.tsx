import React, { useEffect, useState } from 'react'
import { FileCode2, Upload, Plus, CheckCircle2, Download } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { Company, FacturXInvoice, FiscalYear } from '../types'
import { FRENCH_TVA_RATES, parseTvaRate } from '../utils/tvaRates'

interface Props {
  company: Company
  fy: FiscalYear
}

export const FacturXPage: React.FC<Props> = ({ company, fy }) => {
  const [invoices, setInvoices] = useState<FacturXInvoice[]>([])
  const [selected, setSelected] = useState<FacturXInvoice | null>(null)
  const [mode, setMode] = useState<'CREATE' | 'IMPORT'>('CREATE')
  const [direction, setDirection] = useState<'SORTANTE' | 'ENTRANTE'>('SORTANTE')
  const [invNum, setInvNum] = useState('')
  const [party, setParty] = useState('')
  const [siren, setSiren] = useState('552100554')
  const [ht, setHt] = useState('')
  const [tvaRate, setTvaRate] = useState('20')
  const [opCat, setOpCat] = useState('SERVICES')
  const [eRep, setERep] = useState(false)
  const [xmlInput, setXmlInput] = useState('')
  const [msg, setMsg] = useState('')

  const load = () => {
    api.listFacturX(company.id).then((list) => {
      setInvoices(list)
      if (list.length > 0 && !selected) setSelected(list[0])
    })
  }

  useEffect(() => {
    load()
  }, [company.id])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg('')
    const today = fy.end_date.slice(0, 7) + '-20'
    const res = await api.createFacturX(company.id, {
      fiscal_year_id: fy.id,
      direction,
      invoice_number: invNum || `FX-${fy.millesime}-${Date.now().toString().slice(-3)}`,
      issue_date: today,
      due_date: today,
      counterparty_name: party,
      counterparty_siren: siren,
      operation_category: opCat,
      tva_on_debits: false,
      amount_ht: parseFloat(ht) || 0,
      tva_rate: parseTvaRate(tvaRate, 20),
      profile: 'EN16931',
      e_reporting_required: eRep,
      auto_book: true,
    })
    setMsg(`Factur-X ${res.invoice_number} générée (XML EN 16931), comptabilisée et scellée PAF ✓`)
    setInvNum('')
    setParty('')
    setHt('')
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
      setMsg(`Facture entrante ${res.invoice_number} importée (${fmtEur(res.amount_ttc)}) et pré-comptabilisée ✓`)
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
            Génération/Import XML CII UN/CEFACT, cycle de vie PDP/PPF obligatoire et pré-comptabilisation automatique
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
              <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">SIREN Tiers (obligatoire 2026)</label>
              <input
                required
                value={siren}
                onChange={(e) => setSiren(e.target.value)}
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
          </div>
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

      {/* List & XML Inspector */}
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
              <FileCode2 className="w-4 h-4 text-pistache-600" />
              Factur-X Hybride PDF/A-3 & Payload XML EN 16931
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
                      setMsg(`PDF Factur-X importé (${res.extracted_xml_filename} extrait) : ${res.invoice_number} — ${fmtEur(res.amount_ttc)} comptabilisée ✓`)
                      load()
                    } catch (err: any) {
                      setMsg(err.message)
                    }
                  }}
                />
              </label>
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
          {selected ? (
            <pre className="num text-[11px] bg-[#14291a] text-pistache-200 p-4 rounded-xl overflow-x-auto max-h-96 leading-relaxed">
              {selected.xml_payload}
            </pre>
          ) : (
            <div className="text-xs text-[#5c7361] py-10 text-center">Sélectionnez une facture pour inspecter son XML Factur-X.</div>
          )}
        </div>
      </div>
    </div>
  )
}
