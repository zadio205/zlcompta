import React, { useEffect, useState } from 'react'
import {
  ArrowRight,
  Bell,
  CheckCircle2,
  FileMinus,
  Plus,
  Save,
  Search,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { addDays, dateWithin } from '../utils/fiscalYear'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'
import { VirementsFournisseurs } from '../components/paiements/VirementsFournisseurs'
import { FRENCH_TVA_RATES, parseTvaRate, vatRateFor } from '../utils/tvaRates'

interface Props {
  company: Company
  fy: FiscalYear
}

export const TiersFacturationPage: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<'TIERS' | 'DOCS' | 'AGEE' | 'VIREMENTS'>('TIERS')
  const [data, setData] = useState<any>(null)
  const [auxData, setAuxData] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')
  const [partyFilter, setPartyFilter] = useState<'ALL' | 'CLIENT' | 'FOURNISSEUR'>('ALL')
  const [search, setSearch] = useState('')
  const [selectedDetail, setSelectedDetail] = useState<any>(null)
  const [partyDraft, setPartyDraft] = useState<any>(null)

  // Création tiers + INSEE
  const [sirenQuery, setSirenQuery] = useState('')
  const [pName, setPName] = useState('')
  const [pSiren, setPSiren] = useState('')
  const [pTva, setPTva] = useState('')
  const [pAddr, setPAddr] = useState('')
  const [pEmail, setPEmail] = useState('')
  const [pType, setPType] = useState<'CLIENT' | 'FOURNISSEUR'>('CLIENT')

  // Création document commercial
  const [docType, setDocType] = useState<'DEVIS' | 'FACTURE'>('DEVIS')
  const [docPartyId, setDocPartyId] = useState('')
  const [docDesc, setDocDesc] = useState('Prestation conseil & accompagnement')
  const [docHt, setDocHt] = useState('2500')
  const [docTvaRate, setDocTvaRate] = useState(String(vatRateFor(company)))

  const load = () => {
    Promise.all([api.getCrm(company.id, fy.id), api.getAuxiliaryBalance(company.id, fy.id)])
      .then(([res, aux]) => {
        setData(res)
        setAuxData(aux)
        if (!docPartyId && res.third_parties?.length) {
          const firstClient = res.third_parties.find((p: any) => p.party_type === 'CLIENT') || res.third_parties[0]
          setDocPartyId(String(firstClient.id))
        }
      })
      .catch((e) => setErrMsg(e.message))
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const handleInsee = async () => {
    if (!sirenQuery.trim()) return
    try {
      setErrMsg('')
      const res = await api.inseeLookup(sirenQuery)
      if (!res?.found) {
        setErrMsg(res?.error || 'Aucune entreprise officielle trouvée dans la base INSEE / RNE.')
        return
      }
      setPName(res.name || '')
      setPSiren(res.siren || '')
      setPTva(res.tva_intracom || '')
      setPAddr(res.address || '')
      setMsg(`Données officielles INSEE / RNE chargées : ${res.name} ✓`)
    } catch (e: any) {
      setErrMsg(e.message)
    }
  }

  const handleAddParty = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!pName.trim()) return
    try {
      await api.createThirdParty(company.id, {
        party_type: pType,
        code_aux: `${pType === 'CLIENT' ? 'C' : 'F'}-${pName.slice(0, 6).toUpperCase().replace(/[^A-Z0-9]/g, '')}`,
        name: pName.trim(),
        siren: pSiren,
        tva_intracom: pTva,
        address: pAddr,
        email: pEmail,
        payment_terms_days: 30,
      })
      setMsg(`Fiche ${pType === 'CLIENT' ? 'client' : 'fournisseur'} « ${pName} » créée ✓`)
      setPName('')
      setPSiren('')
      setPTva('')
      setPAddr('')
      setPEmail('')
      load()
    } catch (e: any) {
      setErrMsg(e.message)
    }
  }

  const openParty = async (partyId: number) => {
    try {
      const det = await api.getThirdPartyDetail(company.id, partyId, fy.id)
      setSelectedDetail(det)
      setPartyDraft({ ...det.party })
    } catch (e: any) {
      setErrMsg(e.message)
    }
  }

  const saveParty = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedDetail || !partyDraft) return
    try {
      await api.updateThirdParty(company.id, selectedDetail.party.id, {
        ...partyDraft,
        payment_terms_days: Number(partyDraft.payment_terms_days) || 30,
        credit_limit: Number(partyDraft.credit_limit) || 0,
      })
      setMsg(`Fiche tiers « ${partyDraft.name} » mise à jour ✓`)
      setSelectedDetail(null)
      load()
    } catch (e: any) {
      setErrMsg(e.message)
    }
  }

  const handleCreateDoc = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!docPartyId) return
    const issueDate = dateWithin(fy)
    try {
      const res = await api.createCommercialDoc(company.id, {
        fiscal_year_id: fy.id,
        third_party_id: Number(docPartyId),
        doc_type: docType,
        doc_number: '', // numéro suivant de la suite, donné par le serveur
        issue_date: issueDate,
        due_date: addDays(issueDate, 30),
        description: docDesc,
        amount_ht: parseFloat(docHt) || 0,
        tva_rate: parseTvaRate(docTvaRate, 20),
      })
      setMsg(`${docType === 'DEVIS' ? 'Devis' : 'Facture'} ${res.doc_number} créé(e) (${fmtEur(res.amount_ttc)} TTC) ✓`)
      load()
    } catch (e: any) {
      setErrMsg(e.message)
    }
  }

  if (!data) return <div className="p-6 text-sm text-[#5c7361]">Chargement Tiers & Facturation...</div>

  const parties = (data.third_parties || []).filter((p: any) => {
    if (partyFilter !== 'ALL' && p.party_type !== partyFilter) return false
    if (search.trim()) {
      const q = search.toLowerCase()
      if (!`${p.name} ${p.siren} ${p.code_aux} ${p.email}`.toLowerCase().includes(q)) return false
    }
    return true
  })

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Tiers (411 / 401), Facturation &amp; Balance Âgée
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Référentiel clients/fournisseurs enrichi INSEE, cycle Devis → Facture Factur-X → Avoir et suivi des échéances (0-30 / 31-60 / 61-90 / &gt;90 j)
          </p>
        </div>

        <div className="inline-flex flex-wrap p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
          {([
            ['TIERS', 'Fiches Tiers (411/401)'],
            ['DOCS', 'Devis / Factures / Avoirs'],
            ['AGEE', 'Balance Âgée & Relances'],
            ['VIREMENTS', 'Virements fournisseurs'],
          ] as const).map(([k, l]) => (
            <button
              key={k}
              type="button"
              onClick={() => setTab(k)}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                tab === k ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
              }`}
            >
              {l}
            </button>
          ))}
        </div>
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-pistache-50 border border-pistache-300 text-xs font-semibold text-pistache-900 flex items-center justify-between">
          <span className="flex items-center gap-2"><CheckCircle2 className="w-4 h-4 text-pistache-600" /> {msg}</span>
          <button type="button" onClick={() => setMsg('')} className="cursor-pointer"><X className="w-3.5 h-3.5" /></button>
        </div>
      )}
      {errMsg && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs font-semibold text-red-700 flex items-center justify-between">
          <span>{errMsg}</span>
          <button type="button" onClick={() => setErrMsg('')} className="cursor-pointer"><X className="w-3.5 h-3.5" /></button>
        </div>
      )}

      {tab === 'TIERS' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          {/* Liste Tiers */}
          <div className="lg:col-span-2 rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative flex-1 min-w-[180px]">
                <Search className="w-3.5 h-3.5 text-[#7a8f7e] absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Filtrer par nom, SIREN, code auxiliaire..."
                  className="w-full pl-8 pr-3 py-1.5 rounded-xl border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800 text-xs"
                />
              </div>
              {(['ALL', 'CLIENT', 'FOURNISSEUR'] as const).map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setPartyFilter(f)}
                  className={`px-2.5 py-1.5 rounded-xl text-xs font-semibold cursor-pointer ${
                    partyFilter === f ? 'bg-[#14291a] text-white' : 'bg-[#f4f7f0] text-[#5c7361]'
                  }`}
                >
                  {f === 'ALL' ? 'Tous' : f === 'CLIENT' ? 'Clients (411)' : 'Fournisseurs (401)'}
                </button>
              ))}
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b border-[#e6ece0] text-[#5c7361]">
                    <th className="text-left py-2">Code Aux.</th>
                    <th className="text-left py-2">Raison sociale</th>
                    <th className="text-left py-2">Type</th>
                    <th className="text-left py-2">SIREN / TVA</th>
                    <th className="text-right py-2">Délai</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {parties.map((p: any) => (
                    <tr
                      key={p.id}
                      onClick={() => openParty(p.id)}
                      className="hover:bg-[#f9fbf6] dark:hover:bg-forest-800/40 cursor-pointer"
                    >
                      <td className="py-2 font-mono font-bold text-pistache-700">{p.code_aux}</td>
                      <td className="py-2 font-semibold">{p.name}</td>
                      <td className="py-2">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${p.party_type === 'CLIENT' ? 'bg-pistache-100 text-pistache-800' : 'bg-sky-100 text-sky-800'}`}>
                          {p.party_type}
                        </span>
                      </td>
                      <td className="py-2 font-mono text-[11px] text-[#5c7361]">{p.siren || '—'}</td>
                      <td className="py-2 text-right">{p.payment_terms_days} j</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Formulaire création rapide avec INSEE */}
          <form
            onSubmit={handleAddParty}
            className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3 text-xs h-fit"
          >
            <h3 className="text-sm font-bold">Nouveau tiers (Annuaire INSEE)</h3>
            <div className="flex gap-1.5">
              <input
                value={sirenQuery}
                onChange={(e) => setSirenQuery(e.target.value)}
                placeholder="SIREN ou nom à enrichir..."
                className="flex-1 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
              />
              <button
                type="button"
                onClick={handleInsee}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-pistache-100 text-pistache-800 font-semibold cursor-pointer"
              >
                <Sparkles className="w-3.5 h-3.5" /> INSEE
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setPType('CLIENT')}
                className={`py-1.5 rounded-lg font-semibold cursor-pointer ${pType === 'CLIENT' ? 'bg-[#14291a] text-white' : 'bg-[#f4f7f0]'}`}
              >
                Client (411)
              </button>
              <button
                type="button"
                onClick={() => setPType('FOURNISSEUR')}
                className={`py-1.5 rounded-lg font-semibold cursor-pointer ${pType === 'FOURNISSEUR' ? 'bg-[#14291a] text-white' : 'bg-[#f4f7f0]'}`}
              >
                Fournisseur (401)
              </button>
            </div>
            <input required value={pName} onChange={(e) => setPName(e.target.value)} placeholder="Raison sociale *" className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            <div className="grid grid-cols-2 gap-2">
              <input value={pSiren} onChange={(e) => setPSiren(e.target.value)} placeholder="SIREN" className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] font-mono" />
              <input value={pTva} onChange={(e) => setPTva(e.target.value)} placeholder="TVA Intracom." className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] font-mono" />
            </div>
            <input value={pAddr} onChange={(e) => setPAddr(e.target.value)} placeholder="Adresse complète" className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            <input value={pEmail} onChange={(e) => setPEmail(e.target.value)} placeholder="E-mail facturation" className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            <button type="submit" className="w-full py-2 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer flex items-center justify-center gap-1.5">
              <Plus className="w-3.5 h-3.5" /> Créer le tiers
            </button>
          </form>
        </div>
      )}

      {tab === 'DOCS' && (
        <div className="space-y-4">
          <form onSubmit={handleCreateDoc} className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] p-4 grid grid-cols-1 md:grid-cols-7 gap-2.5 text-xs items-end">
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Type</label>
              <select value={docType} onChange={(e) => setDocType(e.target.value as any)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]">
                <option value="DEVIS">Devis</option>
                <option value="FACTURE">Facture</option>
              </select>
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Tiers</label>
              <select value={docPartyId} onChange={(e) => setDocPartyId(e.target.value)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]">
                {(data.third_parties || []).map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
            <div className="md:col-span-2">
              <label className="block font-semibold text-[#5c7361] mb-1">Libellé</label>
              <input value={docDesc} onChange={(e) => setDocDesc(e.target.value)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Montant HT (€)</label>
              <input type="number" value={docHt} onChange={(e) => setDocHt(e.target.value)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] font-mono" />
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">TVA</label>
              <select value={docTvaRate} onChange={(e) => setDocTvaRate(e.target.value)} className="w-full num px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]">
                {FRENCH_TVA_RATES.map((r) => (
                  <option key={r.value} value={String(r.value)}>
                    {r.shortLabel}
                  </option>
                ))}
              </select>
            </div>
            <button type="submit" className="py-2 px-3 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer">
              + Émettre
            </button>
          </form>

          <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] overflow-hidden">
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#f6f9f2] border-b border-[#e6ece0] text-[#5c7361]">
                  <th className="text-left px-4 py-2.5">Numéro</th>
                  <th className="text-left px-3 py-2.5">Tiers</th>
                  <th className="text-left px-3 py-2.5">Description</th>
                  <th className="text-right px-3 py-2.5">TTC</th>
                  <th className="text-left px-3 py-2.5">Statut</th>
                  <th className="text-right px-4 py-2.5">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8]">
                {(data.documents || []).map((d: any) => (
                  <tr key={d.id}>
                    <td className="px-4 py-2.5 font-mono font-bold">{d.doc_number}</td>
                    <td className="px-3 py-2.5 font-semibold">{d.party_name}</td>
                    <td className="px-3 py-2.5">{d.description}</td>
                    <td className="px-3 py-2.5 text-right font-mono font-bold">{fmtEur(d.amount_ttc)}</td>
                    <td className="px-3 py-2.5">
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-pistache-100 text-pistache-800">{d.status}</span>
                    </td>
                    <td className="px-4 py-2.5 text-right space-x-1.5">
                      {d.doc_type === 'DEVIS' && d.status !== 'CONVERTI' && (
                        <button
                          type="button"
                          onClick={async () => {
                            const franchise = (company.tva_regime || '').toUpperCase().startsWith('FRANCHISE')
                            const reason =
                              d.tva_rate || franchise
                                ? ''
                                : window.prompt('Facture sans TVA : motif à indiquer (article du CGI, export, autoliquidation…)')
                            if (reason === null) return
                            try {
                              const r = await api.convertQuote(company.id, d.id, reason)
                              setMsg(`Converti en facture ${r.doc_number} ✓`)
                            } catch (err: any) {
                              setMsg(err.message)
                            }
                            load()
                          }}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[#14291a] text-white text-[11px] font-semibold cursor-pointer"
                        >
                          <ArrowRight className="w-3 h-3" /> Facturer
                        </button>
                      )}
                      {d.doc_type === 'FACTURE' && d.status !== 'PAYE' && (
                        <>
                          <button
                            type="button"
                            onClick={async () => {
                              await api.markDocPaid(company.id, d.id)
                              setMsg(`Facture ${d.doc_number} marquée PAYÉE ✓`)
                              load()
                            }}
                            className="px-2 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-semibold cursor-pointer"
                          >
                            Payée
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              const r = await api.remindDoc(company.id, d.id)
                              setMsg(r.message)
                              load()
                            }}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-amber-300 bg-amber-50 text-amber-800 text-[11px] cursor-pointer"
                          >
                            <Bell className="w-3 h-3" /> Relancer
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              const r = await api.createCreditNote(company.id, d.id)
                              setMsg(`Avoir ${r.doc_number} généré ✓`)
                              load()
                            }}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-[#dfe8d5] text-[11px] cursor-pointer"
                          >
                            <FileMinus className="w-3 h-3" /> Avoir
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'VIREMENTS' && <VirementsFournisseurs key={company.id} company={company} />}

      {tab === 'AGEE' && auxData && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] p-4">
              <div className="text-[11px] text-[#5c7361]">Encours Clients (411)</div>
              <div className="text-lg font-bold font-mono mt-1">{fmtEur(auxData.totals.clients_solde)}</div>
            </div>
            <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] p-4">
              <div className="text-[11px] text-[#5c7361]">Clients &gt; 90 jours</div>
              <div className="text-lg font-bold font-mono text-red-600 mt-1">{fmtEur(auxData.totals.clients_d90_plus)}</div>
            </div>
            <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] p-4">
              <div className="text-[11px] text-[#5c7361]">Dettes Fournisseurs (401)</div>
              <div className="text-lg font-bold font-mono mt-1">{fmtEur(auxData.totals.suppliers_solde)}</div>
            </div>
            <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] p-4">
              <div className="text-[11px] text-[#5c7361]">Fournisseurs &gt; 90 jours</div>
              <div className="text-lg font-bold font-mono text-amber-700 mt-1">{fmtEur(auxData.totals.suppliers_d90_plus)}</div>
            </div>
          </div>

          {[
            { title: 'Balance Âgée Clients (411)', rows: auxData.clients },
            { title: 'Balance Âgée Fournisseurs (401)', rows: auxData.suppliers },
          ].map((sec) => (
            <div key={sec.title} className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] overflow-hidden">
              <div className="px-4 py-3 border-b border-[#e6ece0] font-bold text-sm">{sec.title}</div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="bg-[#f6f9f2] border-b border-[#e6ece0] text-[#5c7361]">
                      <th className="text-left px-4 py-2">Tiers</th>
                      <th className="text-right px-3 py-2">Solde</th>
                      <th className="text-right px-3 py-2">Non échu</th>
                      <th className="text-right px-3 py-2">0 - 30 j</th>
                      <th className="text-right px-3 py-2">31 - 60 j</th>
                      <th className="text-right px-3 py-2">61 - 90 j</th>
                      <th className="text-right px-4 py-2 text-red-700">&gt; 90 j</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8]">
                    {sec.rows.length === 0 ? (
                      <tr><td colSpan={7} className="px-4 py-4 text-center text-[#5c7361]">Aucun solde auxiliaire ouvert.</td></tr>
                    ) : (
                      sec.rows.map((r: any) => (
                        <tr key={r.code_aux}>
                          <td className="px-4 py-2 font-semibold">{r.label} <span className="font-mono text-[10px] text-[#7a8f7e]">({r.code_aux})</span></td>
                          <td className="px-3 py-2 text-right font-mono font-bold">{fmtEur(r.solde)}</td>
                          <td className="px-3 py-2 text-right font-mono">{fmtEur(r.non_echu)}</td>
                          <td className="px-3 py-2 text-right font-mono">{fmtEur(r.d0_30)}</td>
                          <td className="px-3 py-2 text-right font-mono">{fmtEur(r.d31_60)}</td>
                          <td className="px-3 py-2 text-right font-mono text-amber-700">{fmtEur(r.d61_90)}</td>
                          <td className="px-4 py-2 text-right font-mono font-bold text-red-600">{fmtEur(r.d90_plus)}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Modale édition fiche tiers */}
      {selectedDetail && partyDraft && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <form onSubmit={saveParty} className="w-full max-w-xl rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] p-6 space-y-3 text-xs shadow-2xl">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Fiche Tiers — {partyDraft.name}</h3>
              <button type="button" onClick={() => setSelectedDetail(null)} className="cursor-pointer"><X className="w-4 h-4" /></button>
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <input value={partyDraft.name || ''} onChange={(e) => setPartyDraft({ ...partyDraft, name: e.target.value })} placeholder="Raison sociale" className="col-span-2 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5]" />
              <input value={partyDraft.siren || ''} onChange={(e) => setPartyDraft({ ...partyDraft, siren: e.target.value })} placeholder="SIREN" className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] font-mono" />
              <input value={partyDraft.tva_intracom || ''} onChange={(e) => setPartyDraft({ ...partyDraft, tva_intracom: e.target.value })} placeholder="TVA intracom." className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] font-mono" />
              <input value={partyDraft.email || ''} onChange={(e) => setPartyDraft({ ...partyDraft, email: e.target.value })} placeholder="E-mail" className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5]" />
              <input type="number" value={partyDraft.payment_terms_days || 30} onChange={(e) => setPartyDraft({ ...partyDraft, payment_terms_days: Number(e.target.value) })} placeholder="Délai (jours)" className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5]" />
              <input value={partyDraft.iban || ''} onChange={(e) => setPartyDraft({ ...partyDraft, iban: e.target.value })} placeholder="IBAN" className="col-span-2 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] font-mono" />
            </div>
            <div className="flex items-center justify-between pt-2">
              <button
                type="button"
                onClick={async () => {
                  try {
                    await api.deleteThirdParty(company.id, selectedDetail.party.id)
                    setSelectedDetail(null)
                    setMsg('Fiche tiers supprimée ✓')
                    load()
                  } catch (e: any) {
                    setErrMsg(e.message)
                  }
                }}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-red-700 hover:bg-red-50 cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" /> Supprimer
              </button>
              <div className="flex gap-2">
                <button type="button" onClick={() => setSelectedDetail(null)} className="px-3 py-1.5 rounded-xl border border-[#dfe8d5] cursor-pointer">Annuler</button>
                <button type="submit" className="inline-flex items-center gap-1 px-4 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer">
                  <Save className="w-3.5 h-3.5" /> Enregistrer
                </button>
              </div>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
