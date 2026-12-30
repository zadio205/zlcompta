import React, { useEffect, useState } from 'react'
import { Leaf, Users, Globe, Plus } from 'lucide-react'
import { ResponsiveContainer, BarChart, Bar, XAxis, YAxis, Tooltip, CartesianGrid } from 'recharts'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

export const CarbonCarePage: React.FC<Props> = ({ company, fy }) => {
  const [data, setData] = useState<any>(null)
  const [capType, setCapType] = useState<'NATUREL' | 'HUMAIN'>('NATUREL')
  const [label, setLabel] = useState('')
  const [presCost, setPresCost] = useState('')
  const [spent, setSpent] = useState('')
  const [unit, setUnit] = useState('')

  const load = () => {
    api.getCarbonCare(company.id, fy.id).then(setData)
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault()
    await api.addCareItem(company.id, {
      fiscal_year_id: fy.id,
      capital_type: capType,
      label,
      preservation_cost: parseFloat(presCost) || 0,
      actual_spent: parseFloat(spent) || 0,
      unit_indicator: unit,
    })
    setLabel('')
    setPresCost('')
    setSpent('')
    setUnit('')
    load()
  }

  if (!data) return <div className="p-6 text-sm text-[#5c7361]">Calcul de l'empreinte carbone et du bilan CARE...</div>

  const { carbon, care_multi_capital: care } = data

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
          Comptabilité Carbone (EEIO) & Méthode CARE Multi-Capitaux
        </h1>
        <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
          Traduction automatique de vos comptes de charges en tCO₂e et calcul du Résultat Durable (Capital Financier, Naturel & Humain)
        </p>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <div className="text-xs font-semibold text-[#5c7361] flex items-center gap-1.5">
            <Globe className="w-4 h-4 text-pistache-600" /> Empreinte Totale
          </div>
          <div className="num text-2xl font-bold mt-2">{carbon.total_tons_co2} tCO₂e</div>
          <div className="text-xs text-[#5c7361] mt-1">Intensité : {carbon.intensity_kg_per_keur_ca} kg / k€ CA</div>
        </div>

        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <div className="text-xs font-semibold text-[#5c7361] flex items-center gap-1.5">
            <Leaf className="w-4 h-4 text-pistache-600" /> Dette Capital Naturel
          </div>
          <div className="num text-2xl font-bold text-amber-600 mt-2">{fmtEur(care.natural_capital_debt)}</div>
          <div className="text-xs text-[#5c7361] mt-1">Inclut prix carbone {carbon.shadow_carbon_price_eur_per_ton} €/t</div>
        </div>

        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <div className="text-xs font-semibold text-[#5c7361] flex items-center gap-1.5">
            <Users className="w-4 h-4 text-pistache-600" /> Dette Capital Humain
          </div>
          <div className="num text-2xl font-bold text-amber-600 mt-2">{fmtEur(care.human_capital_debt)}</div>
          <div className="text-xs text-[#5c7361] mt-1">Écart maintien compétences / QVT</div>
        </div>

        <div className="bg-gradient-to-br from-[#14291a] to-[#264c2e] text-white rounded-2xl p-5 shadow-sm">
          <div className="text-xs font-semibold text-pistache-200">Résultat Durable CARE</div>
          <div className="num text-2xl font-bold text-pistache-300 mt-2">{fmtEur(care.care_sustainable_result)}</div>
          <div className="text-xs text-pistache-100/75 mt-1">
            vs Résultat financier : {fmtEur(care.financial_net_result)}
          </div>
        </div>
      </div>

      {/* Carbon Chart + CARE Items */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <h2 className="text-base font-bold mb-3">Émissions CO₂e par Compte Comptable (kgCO₂e)</h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={carbon.breakdown.slice(0, 8)} layout="vertical">
                <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
                <XAxis type="number" tick={{ fontSize: 11 }} />
                <YAxis dataKey="account_num" type="category" width={65} tick={{ fontSize: 11 }} />
                <Tooltip formatter={(v: any) => `${v} kgCO₂e`} />
                <Bar dataKey="co2_kg" name="Émissions (kgCO₂e)" fill="#84cc16" radius={[0, 6, 6, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs space-y-4">
          <h2 className="text-base font-bold">Engagements de Préservation CARE</h2>
          <div className="space-y-2.5">
            {care.items.map((it: any) => (
              <div
                key={it.id}
                className="p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800/70 border border-[#eef3e8] dark:border-forest-700 text-xs"
              >
                <div className="flex items-center justify-between font-bold">
                  <span>
                    <span className="px-1.5 py-0.5 rounded bg-pistache-100 dark:bg-pistache-500/20 text-pistache-800 dark:text-pistache-300 mr-2 text-[10px]">
                      {it.capital_type}
                    </span>
                    {it.label}
                  </span>
                  <span className="num text-amber-600">Dette : {fmtEur(it.ecological_debt)}</span>
                </div>
                <div className="text-[11px] text-[#5c7361] mt-1">
                  Coût préservation : {fmtEur(it.preservation_cost)} • Engagé : {fmtEur(it.actual_spent)} • {it.unit_indicator}
                </div>
              </div>
            ))}
          </div>

          <form onSubmit={handleAdd} className="pt-3 border-t border-[#e6ece0] dark:border-forest-800 space-y-2.5">
            <div className="text-xs font-bold flex items-center gap-1">
              <Plus className="w-3.5 h-3.5 text-pistache-600" /> Ajouter un poste CARE
            </div>
            <div className="grid grid-cols-3 gap-2">
              <select
                value={capType}
                onChange={(e) => setCapType(e.target.value as any)}
                className="px-2 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              >
                <option value="NATUREL">Capital Naturel</option>
                <option value="HUMAIN">Capital Humain</option>
              </select>
              <input
                required
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="Intitulé de préservation..."
                className="col-span-2 px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div className="grid grid-cols-3 gap-2">
              <input
                type="number"
                required
                value={presCost}
                onChange={(e) => setPresCost(e.target.value)}
                placeholder="Coût maintien (€)"
                className="num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
              <input
                type="number"
                required
                value={spent}
                onChange={(e) => setSpent(e.target.value)}
                placeholder="Déjà dépensé (€)"
                className="num px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
              <button
                type="submit"
                className="py-1.5 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer"
              >
                Ajouter
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}
