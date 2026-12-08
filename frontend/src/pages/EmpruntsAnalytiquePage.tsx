import React, { useEffect, useState } from 'react'
import { Landmark, PieChart, CheckCircle2 } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

export const EmpruntsAnalytiquePage: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<'EMPRUNTS' | 'ANALYTIQUE'>('EMPRUNTS')
  const [loans, setLoans] = useState<any>(null)
  const [ana, setAna] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const [newLoanName, setNewLoanName] = useState('')
  const [newLender, setNewLender] = useState('BNP Paribas')
  const [newPrincipal, setNewPrincipal] = useState('25000')
  const [newRate, setNewRate] = useState('3.9')
  const [newMonths, setNewMonths] = useState('48')
  const [newBudgetAcc, setNewBudgetAcc] = useState('622600')
  const [newBudgetLbl, setNewBudgetLbl] = useState('Budget Honoraires')
  const [newBudgetAmt, setNewBudgetAmt] = useState('12000')
  const [allocAxis, setAllocAxis] = useState('PROJET')
  const [allocTag, setAllocTag] = useState('PRJ-EXPANSION')
  const [allocAcc, setAllocAcc] = useState('706000')
  const [allocAmt, setAllocAmt] = useState('18500')

  const load = () => {
    Promise.all([api.getLoans(company.id, fy.id), api.getAnalytics(company.id, fy.id)]).then(([l, a]) => {
      setLoans(l)
      setAna(a)
    })
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const handleCreateLoan = async (e: React.FormEvent) => {
    e.preventDefault()
    await api.createLoan(company.id, {
      name: newLoanName,
      lender: newLender,
      principal: parseFloat(newPrincipal) || 0,
      annual_rate: parseFloat(newRate) || 0,
      duration_months: parseInt(newMonths) || 48,
      start_date: `${fy.millesime}-01-15`,
      monthly_insurance: 15.0,
    })
    setMsg(`Emprunt « ${newLoanName} » ajouté avec échéancier complet ✓`)
    setNewLoanName('')
    load()
  }

  const handleBookInstallment = async (loanId: number, inst: number) => {
    const res = await api.bookLoanInstallment(company.id, loanId, fy.id, inst)
    setMsg(`Échéance #${inst} comptabilisée en journal BQ (${res.ecriture_num} — ${fmtEur(res.total_payment)}) ✓`)
    load()
  }

  const handleAddBudget = async (e: React.FormEvent) => {
    e.preventDefault()
    await api.addBudget(company.id, {
      fiscal_year_id: fy.id,
      account_num: newBudgetAcc,
      label: newBudgetLbl,
      analytic_tag: 'GLOBAL',
      annual_budget: parseFloat(newBudgetAmt) || 0,
    })
    setMsg(`Ligne budgétaire ${newBudgetAcc} ajoutée ✓`)
    load()
  }

  const handleAddAlloc = async (e: React.FormEvent) => {
    e.preventDefault()
    await api.addAnalyticAlloc(company.id, {
      fiscal_year_id: fy.id,
      axis_name: allocAxis,
      tag_code: allocTag,
      account_num: allocAcc,
      amount: parseFloat(allocAmt) || 0,
    })
    setMsg(`Ventilation analytique ${allocAxis} / ${allocTag} (${fmtEur(parseFloat(allocAmt) || 0)}) enregistrée ✓`)
    load()
  }

  const handleIcne = async (loanId: number) => {
    const res = await api.bookLoanIcne(company.id, loanId, fy.id)
    setMsg(`OD d'ICNE (168840) générée : ${res.ecriture_num} (${fmtEur(res.icne)}) ✓`)
    load()
  }

  if (!loans || !ana) return <div className="p-6 text-sm text-[#5c7361]">Chargement des emprunts & analytique...</div>

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Emprunts (ICNE 168840) & Comptabilité Analytique / Budgets
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Tableaux d'amortissement financiers + rapprochement compte 164, axes analytiques multi-projets et Réel vs Budget
          </p>
        </div>

        <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
          <button
            onClick={() => setTab('EMPRUNTS')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              tab === 'EMPRUNTS' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            Emprunts & ICNE
          </button>
          <button
            onClick={() => setTab('ANALYTIQUE')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              tab === 'ANALYTIQUE' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            Analytique & Budgets
          </button>
        </div>
      </div>

      {msg && (
        <div className="p-3.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-pistache-600" />
          {msg}
        </div>
      )}

      {tab === 'EMPRUNTS' ? (
        <div className="space-y-5">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
              <div className="text-xs text-[#5c7361]">CRD Tableaux d'amortissement</div>
              <div className="num text-xl font-bold mt-1">{fmtEur(loans.reconciliation_164.capital_restant_du_tableaux)}</div>
            </div>
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
              <div className="text-xs text-[#5c7361]">Solde Comptable (164000)</div>
              <div className="num text-xl font-bold text-pistache-700 mt-1">{fmtEur(loans.reconciliation_164.solde_comptable_164000)}</div>
            </div>
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
              <div className="text-xs text-[#5c7361]">Écart de Rapprochement 164</div>
              <div className="num text-xl font-bold mt-1">{fmtEur(loans.reconciliation_164.ecart)}</div>
            </div>
          </div>

          <form onSubmit={handleCreateLoan} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 grid grid-cols-1 md:grid-cols-6 gap-2.5 text-xs items-end">
            <div className="md:col-span-2">
              <label className="block text-[10px] text-[#5c7361] mb-1">Nom de l'emprunt</label>
              <input required value={newLoanName} onChange={(e) => setNewLoanName(e.target.value)} placeholder="Ex: Prêt Équipement 2025" className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Banque</label>
              <input required value={newLender} onChange={(e) => setNewLender(e.target.value)} className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Capital (€)</label>
              <input required type="number" value={newPrincipal} onChange={(e) => setNewPrincipal(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div className="flex gap-1">
              <input required type="number" step="0.05" value={newRate} onChange={(e) => setNewRate(e.target.value)} placeholder="%" className="w-1/2 num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input required type="number" value={newMonths} onChange={(e) => setNewMonths(e.target.value)} placeholder="Mois" className="w-1/2 num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <button type="submit" className="py-2 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">+ Créer Emprunt</button>
          </form>

          {loans.loans.map((l: any) => (
            <div key={l.id} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="font-bold text-base flex items-center gap-2">
                    <Landmark className="w-4 h-4 text-pistache-600" /> {l.name} ({l.lender})
                  </h2>
                  <p className="text-xs text-[#5c7361]">
                    Capital : <strong className="num">{fmtEur(l.principal)}</strong> • Taux : <strong className="num">{l.annual_rate}%</strong> •{' '}
                    {l.duration_months} mois • Mensualité hors ass. : <strong className="num">{fmtEur(l.monthly_payment_excl_ins)}</strong>
                  </p>
                </div>
                <button
                  onClick={() => handleIcne(l.id)}
                  className="px-3.5 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer"
                >
                  Passer OD ICNE 168840 ({fmtEur(l.icne_estimated)})
                </button>
              </div>
              <table className="w-full text-xs">
                <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                  <tr>
                    <th className="px-3 py-2 text-left">Échéance</th>
                    <th className="px-3 py-2 text-right">Capital (164)</th>
                    <th className="px-3 py-2 text-right">Intérêts (6611)</th>
                    <th className="px-3 py-2 text-right">Assurance (616)</th>
                    <th className="px-3 py-2 text-right">Total Prélevé</th>
                    <th className="px-3 py-2 text-right">CRD Fin</th>
                    <th className="px-3 py-2 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {l.schedule.slice(0, 12).map((row: any) => (
                    <tr key={row.installment}>
                      <td className="px-3 py-2 num font-semibold">#{row.installment} ({row.month})</td>
                      <td className="px-3 py-2 num text-right">{fmtEur(row.principal_part)}</td>
                      <td className="px-3 py-2 num text-right">{fmtEur(row.interest_part)}</td>
                      <td className="px-3 py-2 num text-right">{fmtEur(row.insurance_part)}</td>
                      <td className="px-3 py-2 num text-right font-semibold">{fmtEur(row.total_payment)}</td>
                      <td className="px-3 py-2 num text-right font-bold">{fmtEur(row.remaining_capital)}</td>
                      <td className="px-3 py-2 text-right">
                        <button onClick={() => handleBookInstallment(l.id, row.installment)} className="px-2 py-0.5 rounded bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 text-[10px] font-semibold cursor-pointer">
                          Comptabiliser (BQ)
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </div>
      ) : (
        <div className="space-y-5">
          <form onSubmit={handleAddAlloc} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 grid grid-cols-1 md:grid-cols-5 gap-2 text-xs items-end">
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Axe Analytique</label>
              <select value={allocAxis} onChange={(e) => setAllocAxis(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950">
                <option value="PROJET">PROJET</option>
                <option value="SITE">SITE</option>
                <option value="DEPARTEMENT">DEPARTEMENT</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Section / Tag</label>
              <input required value={allocTag} onChange={(e) => setAllocTag(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Compte (6xx / 7xx)</label>
              <input required value={allocAcc} onChange={(e) => setAllocAcc(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Montant €</label>
              <input required type="number" step="0.01" value={allocAmt} onChange={(e) => setAllocAmt(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <button type="submit" className="py-2 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">+ Ventilation Analytique</button>
          </form>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {ana.axes.map((ax: any) => (
              <div key={ax.axis} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5">
                <h2 className="text-sm font-bold flex items-center gap-2 mb-3">
                  <PieChart className="w-4 h-4 text-pistache-600" /> Axe Analytique : {ax.axis}
                </h2>
                <table className="w-full text-xs">
                  <thead className="text-[10px] uppercase text-[#5c7361] border-b border-[#eef3e8] dark:border-forest-800">
                    <tr>
                      <th className="py-2 text-left">Section / Tag</th>
                      <th className="py-2 text-right">Produits</th>
                      <th className="py-2 text-right">Charges</th>
                      <th className="py-2 text-right">Résultat</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#f4f7f0] dark:divide-forest-800">
                    {ax.tags.map((t: any) => (
                      <tr key={t.tag}>
                        <td className="py-2 font-bold text-pistache-800 dark:text-pistache-300">{t.tag}</td>
                        <td className="py-2 num text-right">{fmtEur(t.produits)}</td>
                        <td className="py-2 num text-right">{fmtEur(t.charges)}</td>
                        <td className="py-2 num text-right font-bold">{fmtEur(t.resultat)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}
          </div>

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4">
            <h2 className="text-base font-bold">Contrôle Budgétaire — Réel vs Budget ({fy.millesime})</h2>
            <form onSubmit={handleAddBudget} className="grid grid-cols-1 md:grid-cols-4 gap-2 text-xs">
              <input required value={newBudgetAcc} onChange={(e) => setNewBudgetAcc(e.target.value)} placeholder="Compte PCG" className="num px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input required value={newBudgetLbl} onChange={(e) => setNewBudgetLbl(e.target.value)} placeholder="Intitulé budget" className="px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input required type="number" value={newBudgetAmt} onChange={(e) => setNewBudgetAmt(e.target.value)} placeholder="Montant annuel €" className="num px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <button type="submit" className="py-1.5 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">+ Ajouter Budget</button>
            </form>
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                <tr>
                  <th className="px-3 py-2 text-left">Compte</th>
                  <th className="px-3 py-2 text-left">Poste</th>
                  <th className="px-3 py-2 text-right">Budget Annuel</th>
                  <th className="px-3 py-2 text-right">Réalisé Comptable</th>
                  <th className="px-3 py-2 text-right">Écart €</th>
                  <th className="px-3 py-2 text-right">Écart %</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {ana.budget_vs_actual.map((b: any) => (
                  <tr key={b.id}>
                    <td className="px-3 py-2.5 num font-bold text-pistache-800 dark:text-pistache-300">{b.account_num}</td>
                    <td className="px-3 py-2.5 font-medium">{b.label}</td>
                    <td className="px-3 py-2.5 num text-right">{fmtEur(b.annual_budget)}</td>
                    <td className="px-3 py-2.5 num text-right font-semibold">{fmtEur(b.actual)}</td>
                    <td className="px-3 py-2.5 num text-right">{fmtEur(b.variance_eur)}</td>
                    <td className="px-3 py-2.5 num text-right font-bold">{b.variance_pct}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
