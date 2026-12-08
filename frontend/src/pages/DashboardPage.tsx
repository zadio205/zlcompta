import React, { useEffect, useState } from 'react'
import {
  TrendingUp,
  Wallet,
  ShieldCheck,
  AlertTriangle,
  Leaf,
  RefreshCw,
  ArrowUpRight,
  Lock,
} from 'lucide-react'
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear, PageId } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
  onNavigate: (page: PageId) => void
}

export const DashboardPage: React.FC<Props> = ({ company, fy, onNavigate }) => {
  const [stmts, setStmts] = useState<any>(null)
  const [forensic, setForensic] = useState<any>(null)
  const [continuous, setContinuous] = useState<any>(null)
  const [carbon, setCarbon] = useState<any>(null)
  const [paf, setPaf] = useState<any>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    Promise.all([
      api.getStatements(company.id, fy.id),
      api.getForensic(company.id, fy.id),
      api.getContinuous(company.id, fy.id),
      api.getCarbonCare(company.id, fy.id),
      api.getPafChain(company.id),
    ])
      .then(([s, f, c, cb, p]) => {
        setStmts(s)
        setForensic(f)
        setContinuous(c)
        setCarbon(cb)
        setPaf(p)
      })
      .finally(() => setLoading(false))
  }, [company.id, fy.id])

  if (loading || !stmts) {
    return <div className="p-8 text-sm text-[#5c7361]">Chargement du cockpit financier...</div>
  }

  const cr = stmts.compte_de_resultat
  const actif = stmts.bilan.actif
  const sig = stmts.sig

  return (
    <div className="space-y-6">
      {/* Editorial Hero Header */}
      <div className="rounded-2xl p-6 bg-gradient-to-br from-[#14291a] via-[#1c3924] to-[#264c2e] text-white shadow-lg relative overflow-hidden">
        <div className="absolute -right-16 -top-16 w-64 h-64 rounded-full bg-pistache-400/15 blur-3xl pointer-events-none" />
        <div className="relative flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-pistache-400/20 border border-pistache-400/35 text-pistache-200 text-xs font-semibold mb-3">
              <ShieldCheck className="w-3.5 h-3.5" />
              {company.name} • SIREN {company.siren} • Millésime {fy.millesime}
            </div>
            <h1 className="text-2xl md:text-3xl font-bold tracking-tight">
              Cockpit Comptable & Intelligence Financière
            </h1>
            <p className="text-sm text-pistache-100/75 mt-1">
              Comptabilité continue conforme PCG 2025 (ANC 2022-06), prête pour EDI-TDFC, EDI-TVA, FEC & Factur-X 2026.
            </p>
          </div>
          <div className="flex items-center gap-3">
            <button
              onClick={() => onNavigate('saisie')}
              className="px-4 py-2.5 rounded-xl bg-pistache-400 hover:bg-pistache-300 text-forest-950 font-semibold text-sm transition cursor-pointer shadow-sm"
            >
              + Saisir une écriture
            </button>
            <button
              onClick={() => onNavigate('edi')}
              className="px-4 py-2.5 rounded-xl bg-white/10 hover:bg-white/20 text-white border border-white/15 font-semibold text-sm transition cursor-pointer"
            >
              Télédéclarer EDI
            </button>
          </div>
        </div>
      </div>

      {/* KPI Row */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <KpiCard
          label="Chiffre d'affaires HT"
          value={fmtEur(cr.chiffre_affaires)}
          sub={`Marge EBE : ${sig.taux_marge_ebe} %`}
          icon={<TrendingUp className="w-4 h-4 text-pistache-700 dark:text-pistache-400" />}
        />
        <KpiCard
          label="Résultat Net"
          value={fmtEur(cr.resultat_net)}
          sub={`EBE : ${fmtEur(sig.ebe)}`}
          highlight={cr.resultat_net >= 0}
          icon={<ArrowUpRight className="w-4 h-4 text-pistache-700 dark:text-pistache-400" />}
        />
        <KpiCard
          label="Trésorerie disponible"
          value={fmtEur(actif.disponibilites)}
          sub={`Total Bilan : ${fmtEur(actif.total_actif)}`}
          icon={<Wallet className="w-4 h-4 text-pistache-700 dark:text-pistache-400" />}
        />
        <KpiCard
          label="Score Clôture Continue"
          value={`${continuous?.readiness_score ?? 0} / 100`}
          sub={`Chaîne PAF : ${paf?.is_intact ? 'Intacte ✓' : 'Alerte'} (${paf?.total_blocks ?? 0} blocs)`}
          icon={<RefreshCw className="w-4 h-4 text-pistache-700 dark:text-pistache-400" />}
        />
      </div>

      {/* Main Grid: Predictive Cashflow + Innovation Signals */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <div className="lg:col-span-2 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h2 className="text-base font-bold text-[#14291a] dark:text-white">
                Trésorerie Prédictive 3-États (6 mois)
              </h2>
              <p className="text-xs text-[#5c7361] dark:text-slate-400">
                Scénarios Central, Optimiste (+15% CA) et Stress Test (-22% CA)
              </p>
            </div>
            <button
              onClick={() => onNavigate('continuous')}
              className="text-xs font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer"
            >
              Ouvrir Clôture Continue →
            </button>
          </div>

          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={continuous?.cashflow_forecast?.series || []}>
                <defs>
                  <linearGradient id="pistacheGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#84cc16" stopOpacity={0.35} />
                    <stop offset="95%" stopColor="#84cc16" stopOpacity={0.0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#e6ece0" opacity={0.4} />
                <XAxis dataKey="month" tick={{ fontSize: 12 }} />
                <YAxis tick={{ fontSize: 11 }} tickFormatter={(v) => `${Math.round(v / 1000)}k€`} />
                <Tooltip formatter={(v: any) => fmtEur(Number(v))} />
                <Area type="monotone" dataKey="optimiste" name="Optimiste" stroke="#65a30d" strokeDasharray="4 4" fill="none" strokeWidth={1.8} />
                <Area type="monotone" dataKey="central" name="Scénario Central" stroke="#84cc16" fill="url(#pistacheGrad)" strokeWidth={2.5} />
                <Area type="monotone" dataKey="stress_test" name="Stress Test" stroke="#ef4444" fill="none" strokeWidth={1.8} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Innovation Radar Card */}
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs flex flex-col justify-between space-y-4">
          <div>
            <h2 className="text-base font-bold text-[#14291a] dark:text-white mb-1">
              Radar Audit & Innovations
            </h2>
            <p className="text-xs text-[#5c7361] dark:text-slate-400 mb-4">
              Contrôles temps réel rares en comptabilité française
            </p>

            <div className="space-y-3">
              {/* Benford & Anomalies */}
              <div
                onClick={() => onNavigate('audit')}
                className="p-3.5 rounded-xl bg-[#fafbf8] dark:bg-forest-800/70 border border-[#e6ece0] dark:border-forest-700 hover:border-pistache-400 transition cursor-pointer"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold flex items-center gap-1.5 text-[#14291a] dark:text-white">
                    <AlertTriangle className="w-3.5 h-3.5 text-amber-500" />
                    Audit Forensique & Benford
                  </span>
                  <span className="num text-xs font-bold px-2 py-0.5 rounded-md bg-amber-100 dark:bg-amber-500/20 text-amber-800 dark:text-amber-300">
                    {forensic?.anomalies_count ?? 0} alertes
                  </span>
                </div>
                <p className="text-[11px] text-[#5c7361] dark:text-slate-400 mt-1">
                  Altman Z'' : <strong className="num">{forensic?.scoring?.altman_z?.score}</strong> • Conan-Holder :{' '}
                  <strong className="num">{forensic?.scoring?.conan_holder?.score}</strong>
                </p>
              </div>

              {/* Carbon & CARE */}
              <div
                onClick={() => onNavigate('carbon')}
                className="p-3.5 rounded-xl bg-[#fafbf8] dark:bg-forest-800/70 border border-[#e6ece0] dark:border-forest-700 hover:border-pistache-400 transition cursor-pointer"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold flex items-center gap-1.5 text-[#14291a] dark:text-white">
                    <Leaf className="w-3.5 h-3.5 text-pistache-600" />
                    Empreinte Carbone & CARE
                  </span>
                  <span className="num text-xs font-bold text-pistache-700 dark:text-pistache-400">
                    {carbon?.carbon?.total_tons_co2 ?? 0} tCO₂e
                  </span>
                </div>
                <p className="text-[11px] text-[#5c7361] dark:text-slate-400 mt-1">
                  Résultat durable CARE : <strong className="num">{fmtEur(carbon?.care_multi_capital?.care_sustainable_result)}</strong>
                </p>
              </div>

              {/* PAF SHA-256 */}
              <div
                onClick={() => onNavigate('audit')}
                className="p-3.5 rounded-xl bg-[#fafbf8] dark:bg-forest-800/70 border border-[#e6ece0] dark:border-forest-700 hover:border-pistache-400 transition cursor-pointer"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold flex items-center gap-1.5 text-[#14291a] dark:text-white">
                    <Lock className="w-3.5 h-3.5 text-pistache-600" />
                    Piste d'Audit Fiable (SHA-256)
                  </span>
                  <span className="text-[11px] font-semibold px-2 py-0.5 rounded-md bg-pistache-100 dark:bg-pistache-500/20 text-pistache-800 dark:text-pistache-300">
                    {paf?.is_intact ? 'Scellée ✓' : 'Erreur'}
                  </span>
                </div>
                <p className="num text-[10px] text-[#5c7361] dark:text-slate-400 mt-1 truncate">
                  Hash: {paf?.latest_hash || '—'}
                </p>
              </div>
            </div>
          </div>

          <div className="pt-2 border-t border-[#e6ece0] dark:border-forest-800 flex items-center justify-between text-xs">
            <span className="text-[#5c7361] dark:text-slate-400">Dual-Ledger IFRS 16</span>
            <button
              onClick={() => onNavigate('etats')}
              className="font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer"
            >
              Actif ROU : {fmtEur(stmts.ifrs_dual_ledger.right_of_use_asset_ifrs16)}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

const KpiCard: React.FC<{
  label: string
  value: string
  sub: string
  highlight?: boolean
  icon: React.ReactNode
}> = ({ label, value, sub, icon }) => (
  <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs hover:border-pistache-300 dark:hover:border-pistache-600/40 transition">
    <div className="flex items-center justify-between mb-3">
      <span className="text-xs font-semibold text-[#5c7361] dark:text-slate-400">{label}</span>
      <div className="w-8 h-8 rounded-lg bg-pistache-100/80 dark:bg-pistache-500/15 flex items-center justify-center">
        {icon}
      </div>
    </div>
    <div className="num text-2xl font-bold text-[#14291a] dark:text-white tracking-tight">{value}</div>
    <div className="text-xs text-[#69806d] dark:text-slate-400 mt-1.5">{sub}</div>
  </div>
)
