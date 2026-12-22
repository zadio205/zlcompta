import React, { useEffect, useState } from 'react'
import { Car, Globe2, Building, ShieldCheck, Download, CheckCircle2 } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

export const GouvernanceV3Page: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<'NDF' | 'FX' | 'CONSO' | 'LAB'>('NDF')
  const [data, setData] = useState<any>(null)
  const [msg, setMsg] = useState('')

  // NDF/IK form
  const [emp, setEmp] = useState('')
  const [expType, setExpType] = useState<'IK' | 'REPAS' | 'HOTEL'>('IK')
  const [desc, setDesc] = useState('')
  const [km, setKm] = useState('')
  const [cv, setCv] = useState('5')
  const [ttc, setTtc] = useState('')

  // LAB interactive state
  const [labForm, setLabForm] = useState<any>(null)
  const [intercoElim, setIntercoElim] = useState('0')
  const [consoData, setConsoData] = useState<any>(null)

  // FX creation state
  const [fxOpType, setFxOpType] = useState<'CREANCE_CLIENT' | 'DETTE_FOURNISSEUR'>('CREANCE_CLIENT')
  const [fxRef, setFxRef] = useState('INV-USD-2025-88')
  const [fxParty, setFxParty] = useState('Acme Global Inc.')
  const [fxCurr, setFxCurr] = useState<'USD' | 'GBP' | 'CHF'>('USD')
  const [fxAmt, setFxAmt] = useState('12000')
  const [fxBookRate, setFxBookRate] = useState('1.08')
  const [fxCloseRate, setFxCloseRate] = useState('1.04')

  const load = () => {
    api.getGovernance(company.id, fy.id).then((res) => {
      setData(res)
      setLabForm(res.lab)
      setConsoData(res.consolidation)
    })
  }

  const handleSaveLab = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!labForm) return
    const res = await api.updateLab(company.id, labForm)
    setMsg(`Fiche LAB/KYC enregistrée : Vigilance ${res.vigilance_level} (Score ${res.risk_score}/100) ✓`)
    load()
  }

  const handleRecalcConso = async () => {
    const res = await api.getConsolidation(fy.millesime, parseFloat(intercoElim) || 0)
    setConsoData(res)
    setMsg(`Consolidation recalculée avec élimination intercompagnies de ${fmtEur(res.intercompany_eliminations)} ✓`)
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const handleAddExp = async (e: React.FormEvent) => {
    e.preventDefault()
    const res = await api.addExpense(company.id, {
      fiscal_year_id: fy.id,
      employee_name: emp,
      report_date: fy.end_date,
      expense_type: expType,
      description: desc,
      km_distance: parseFloat(km) || 0,
      vehicle_cv: parseInt(cv) || 5,
      amount_ttc: parseFloat(ttc) || 0,
      tva_recoverable: expType === 'REPAS' ? Math.round((parseFloat(ttc) || 0) * 0.0909 * 100) / 100 : 0,
    })
    setMsg(`Note de frais enregistrée (${fmtEur(res.amount_ttc)}) ✓`)
    load()
  }

  const handleBookExp = async (id: number) => {
    const res = await api.bookExpense(company.id, id)
    setMsg(`Note de frais comptabilisée (${res.ecriture_num}) ✓`)
    load()
  }

  const handleBookFx = async () => {
    const res = await api.bookFxConversion(company.id, fy.id)
    setMsg(`Écarts de conversion 476/477 comptabilisés (${res.created_entries.join(', ')}) ✓`)
    load()
  }

  const handleAddFx = async (e: React.FormEvent) => {
    e.preventDefault()
    await api.addFx(company.id, {
      fiscal_year_id: fy.id,
      op_type: fxOpType,
      reference: fxRef,
      counterparty: fxParty,
      currency: fxCurr,
      amount_fx: parseFloat(fxAmt) || 0,
      booking_rate: parseFloat(fxBookRate) || 1.0,
      closing_rate: parseFloat(fxCloseRate) || 1.0,
    })
    setMsg(`Opération devise ${fxRef} (${fxAmt} ${fxCurr}) ajoutée & réévaluée ✓`)
    load()
  }

  if (!data) return <div className="p-6 text-sm text-[#5c7361]">Chargement de la gouvernance & modules internationaux...</div>

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Notes de Frais / IK, Multi-Devises (476/477), Consolidation Groupe & LAB/KYC
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Barème fiscal IK français, réévaluation devises USD/GBP/CHF, bilan consolidé multi-dossiers et vigilance LAB OEC
          </p>
        </div>

        <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
          {(['NDF', 'FX', 'CONSO', 'LAB'] as const).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                tab === t ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
              }`}
            >
              {t === 'NDF' ? 'Notes de Frais & IK' : t === 'FX' ? 'Multi-Devises (476/477)' : t === 'CONSO' ? 'Consolidation Groupe' : 'Conformité LAB / KYC'}
            </button>
          ))}
        </div>
      </div>

      {msg && (
        <div className="p-3.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-pistache-600" />
          {msg}
        </div>
      )}

      {tab === 'NDF' && (
        <div className="space-y-4">
          <form onSubmit={handleAddExp} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 grid grid-cols-1 md:grid-cols-6 gap-2.5 text-xs items-end">
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Salarié</label>
              <input value={emp} onChange={(e) => setEmp(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Nature</label>
              <select value={expType} onChange={(e) => setExpType(e.target.value as any)} className="w-full px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950">
                <option value="IK">Indemnités Km (Barème FR)</option>
                <option value="REPAS">Repas d'affaires (TVA 10%)</option>
                <option value="HOTEL">Hôtel / Déplacement</option>
              </select>
            </div>
            <div className="md:col-span-2">
              <label className="block text-[10px] text-[#5c7361] mb-1">Description</label>
              <input value={desc} onChange={(e) => setDesc(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            {expType === 'IK' ? (
              <div className="flex gap-1">
                <input type="number" value={km} onChange={(e) => setKm(e.target.value)} placeholder="Km" className="w-1/2 num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                <select value={cv} onChange={(e) => setCv(e.target.value)} className="w-1/2 num px-1.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950">
                  <option value="3">3 CV</option>
                  <option value="4">4 CV</option>
                  <option value="5">5 CV</option>
                  <option value="6">6 CV</option>
                  <option value="7">7+ CV</option>
                </select>
              </div>
            ) : (
              <input type="number" value={ttc} onChange={(e) => setTtc(e.target.value)} placeholder="Montant TTC €" className="num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            )}
            <button type="submit" className="py-2 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">
              + Ajouter NDF
            </button>
          </form>

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                <tr>
                  <th className="px-4 py-2.5 text-left">Collaborateur</th>
                  <th className="px-4 py-2.5 text-left">Type / Détail</th>
                  <th className="px-4 py-2.5 text-right">TTC</th>
                  <th className="px-4 py-2.5 text-right">TVA Récup.</th>
                  <th className="px-4 py-2.5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {data.expenses.map((e: any) => (
                  <tr key={e.id}>
                    <td className="px-4 py-2.5 font-semibold flex items-center gap-1.5"><Car className="w-3.5 h-3.5 text-pistache-600" /> {e.employee_name}</td>
                    <td className="px-4 py-2.5">{e.expense_type} — {e.description} {e.km_distance > 0 ? `(${e.km_distance} km • ${e.vehicle_cv} CV)` : ''}</td>
                    <td className="px-4 py-2.5 num text-right font-bold">{fmtEur(e.amount_ttc)}</td>
                    <td className="px-4 py-2.5 num text-right">{fmtEur(e.tva_recoverable)}</td>
                    <td className="px-4 py-2.5 text-right">
                      {e.status === 'COMPTABILISE' ? (
                        <span className="text-pistache-700 font-semibold">Comptabilisée ✓</span>
                      ) : (
                        <button onClick={() => handleBookExp(e.id)} className="px-2.5 py-1 rounded-lg bg-pistache-600 text-white font-semibold cursor-pointer">
                          Comptabiliser (OD)
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'FX' && (
        <div className="space-y-4">
          <form onSubmit={handleAddFx} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 grid grid-cols-1 md:grid-cols-7 gap-2 text-xs items-end">
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Type</label>
              <select value={fxOpType} onChange={(e) => setFxOpType(e.target.value as any)} className="w-full px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950">
                <option value="CREANCE_CLIENT">Créance Client</option>
                <option value="DETTE_FOURNISSEUR">Dette Fournisseur</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Référence</label>
              <input required value={fxRef} onChange={(e) => setFxRef(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Contrepartie</label>
              <input required value={fxParty} onChange={(e) => setFxParty(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div className="flex gap-1">
              <input required type="number" step="0.01" value={fxAmt} onChange={(e) => setFxAmt(e.target.value)} placeholder="Montant" className="w-2/3 num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <select value={fxCurr} onChange={(e) => setFxCurr(e.target.value as any)} className="w-1/3 px-1 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950">
                <option value="USD">USD</option>
                <option value="GBP">GBP</option>
                <option value="CHF">CHF</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Cours Hist.</label>
              <input required type="number" step="0.001" value={fxBookRate} onChange={(e) => setFxBookRate(e.target.value)} className="w-full num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Cours Clôture</label>
              <input required type="number" step="0.001" value={fxCloseRate} onChange={(e) => setFxCloseRate(e.target.value)} className="w-full num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <button type="submit" className="py-2 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">+ Ajouter Devise</button>
          </form>

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-bold flex items-center gap-2"><Globe2 className="w-4 h-4 text-pistache-600" /> Réévaluation Multi-Devises & Écarts de Conversion</h2>
                <p className="text-xs text-[#5c7361]">
                  Perte latente 476000 : <strong className="num text-amber-600">{fmtEur(data.fx.total_476_perte_latente)}</strong> • Gain latent 477000 :{' '}
                  <strong className="num text-pistache-700">{fmtEur(data.fx.total_477_gain_latent)}</strong>
                </p>
              </div>
              <button onClick={handleBookFx} className="px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-semibold cursor-pointer">
                Passer les OD d'Écarts 476 / 477
              </button>
            </div>
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                <tr>
                  <th className="px-3 py-2 text-left">Référence / Tiers</th>
                  <th className="px-3 py-2 text-right">Montant Devise</th>
                  <th className="px-3 py-2 text-right">Cours Hist. → Clôture</th>
                  <th className="px-3 py-2 text-right">476 (Perte)</th>
                  <th className="px-3 py-2 text-right">477 (Gain)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {data.fx.operations.map((o: any) => (
                  <tr key={o.id}>
                    <td className="px-3 py-2.5 font-semibold">{o.reference} — {o.counterparty} ({o.op_type})</td>
                    <td className="px-3 py-2.5 num text-right font-bold">{o.amount_fx.toLocaleString('fr-FR')} {o.currency}</td>
                    <td className="px-3 py-2.5 num text-right">{o.booking_rate} → {o.closing_rate}</td>
                    <td className="px-3 py-2.5 num text-right text-amber-600 font-bold">{fmtEur(o.ecart_476_perte_latente)}</td>
                    <td className="px-3 py-2.5 num text-right text-pistache-700 font-bold">{fmtEur(o.ecart_477_gain_latent)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'CONSO' && consoData && (
        <div className="space-y-4">
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="font-semibold">Élimination des flux réciproques intercompagnies (CA & créances intra-groupe) :</div>
            <div className="flex items-center gap-2">
              <input type="number" step="100" value={intercoElim} onChange={(e) => setIntercoElim(e.target.value)} className="w-36 num px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <button onClick={handleRecalcConso} className="px-3.5 py-1.5 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">
                Appliquer l'élimination
              </button>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
            <div className="bg-gradient-to-br from-[#14291a] to-[#264c2e] text-white rounded-2xl p-4">
              <div className="text-xs text-pistache-200">CA Consolidé ({consoData.entities_count} entités)</div>
              <div className="num text-xl font-bold text-pistache-300 mt-1">{fmtEur(consoData.consolidated.chiffre_affaires)}</div>
            </div>
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
              <div className="text-xs text-[#5c7361]">EBE Consolidé</div>
              <div className="num text-xl font-bold mt-1">{fmtEur(consoData.consolidated.ebe)}</div>
            </div>
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
              <div className="text-xs text-[#5c7361]">Résultat Net Groupe</div>
              <div className="num text-xl font-bold text-pistache-700 mt-1">{fmtEur(consoData.consolidated.resultat_net)}</div>
            </div>
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
              <div className="text-xs text-[#5c7361]">Trésorerie Consolidée</div>
              <div className="num text-xl font-bold mt-1">{fmtEur(consoData.consolidated.tresorerie)}</div>
            </div>
          </div>

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                <tr>
                  <th className="px-4 py-2.5 text-left">Entité du Groupe</th>
                  <th className="px-4 py-2.5 text-right">CA HT</th>
                  <th className="px-4 py-2.5 text-right">EBE</th>
                  <th className="px-4 py-2.5 text-right">Résultat Net</th>
                  <th className="px-4 py-2.5 text-right">Total Bilan</th>
                  <th className="px-4 py-2.5 text-right">Trésorerie</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {consoData.entities.map((ent: any) => (
                  <tr key={ent.company_id}>
                    <td className="px-4 py-2.5 font-semibold flex items-center gap-1.5"><Building className="w-3.5 h-3.5 text-pistache-600" /> {ent.name} ({ent.siren})</td>
                    <td className="px-4 py-2.5 num text-right">{fmtEur(ent.chiffre_affaires)}</td>
                    <td className="px-4 py-2.5 num text-right">{fmtEur(ent.ebe)}</td>
                    <td className="px-4 py-2.5 num text-right font-bold">{fmtEur(ent.resultat_net)}</td>
                    <td className="px-4 py-2.5 num text-right">{fmtEur(ent.total_actif)}</td>
                    <td className="px-4 py-2.5 num text-right">{fmtEur(ent.tresorerie)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'LAB' && labForm && (
        <form onSubmit={handleSaveLab} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-bold flex items-center gap-2">
                <ShieldCheck className="w-4 h-4 text-pistache-600" /> Questionnaire Interactif LAB / KYC (Norme OEC / TRACFIN)
              </h2>
              <p className="text-xs text-[#5c7361]">
                {data.lab.vigilance_level === 'A_EVALUER' ? (
                  <strong className="text-amber-700">À évaluer : remplissez le questionnaire puis enregistrez.</strong>
                ) : (
                  <>
                    Niveau de vigilance : <strong className="text-pistache-700">{data.lab.vigilance_level}</strong> • Score de risque :{' '}
                    <strong className="num">{data.lab.risk_score} / 100</strong>
                  </>
                )}
              </p>
            </div>
            <div className="flex gap-2">
              <button type="submit" className="px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer">
                Enregistrer & Recalculer Score LAB
              </button>
              <a href={api.getLabPdfUrl(company.id)} download className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-pistache-600 text-white font-semibold">
                <Download className="w-3.5 h-3.5" /> Fiche LAB PDF
              </a>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label className="block font-bold mb-1">Bénéficiaire(s) Effectif(s) (RBE)</label>
              <input value={labForm.beneficial_owner} onChange={(e) => setLabForm({ ...labForm, beneficial_owner: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block font-bold mb-1">Observations & Diligences Cabinet</label>
              <input value={labForm.notes} onChange={(e) => setLabForm({ ...labForm, notes: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 pt-1">
            {[
              ['rbe_verified', 'Registre RBE vérifié'],
              ['pep_exposed', 'Personne Politiquement Exposée (PPE)'],
              ['high_risk_country', 'Flux pays à risque GAFI'],
              ['cash_intensive', 'Activité à fort volume espèces'],
            ].map(([k, lbl]) => (
              <label key={k} className="flex items-center gap-2 p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700 cursor-pointer">
                <input type="checkbox" checked={!!labForm[k]} onChange={(e) => setLabForm({ ...labForm, [k]: e.target.checked })} />
                <span className="font-medium">{lbl}</span>
              </label>
            ))}
          </div>
        </form>
      )}
    </div>
  )
}
