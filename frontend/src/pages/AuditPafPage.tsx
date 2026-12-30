import React, { useEffect, useState } from 'react'
import { ShieldCheck, AlertTriangle, Lock, Activity } from 'lucide-react'
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
} from 'recharts'
import { api } from '../api/client'
import { Company, FiscalYear } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

export const AuditPafPage: React.FC<Props> = ({ company, fy }) => {
  const [forensic, setForensic] = useState<any>(null)
  const [paf, setPaf] = useState<any>(null)

  useEffect(() => {
    Promise.all([api.getForensic(company.id, fy.id), api.getPafChain(company.id)]).then(([f, p]) => {
      setForensic(f)
      setPaf(p)
    })
  }, [company.id, fy.id])

  if (!forensic || !paf) return <div className="p-6 text-sm text-[#5c7361]">Analyse forensique et vérification SHA-256...</div>

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
          Audit Forensique (Loi de Benford) & Chaîne PAF SHA-256
        </h1>
        <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
          Détection statistique des fraudes/erreurs, scoring prédictif (Altman Z'' & Conan-Holder) et registre immuable Triple-Entry
        </p>
      </div>

      {/* Scoring Row */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <div className="text-xs font-semibold text-[#5c7361] flex items-center gap-1.5">
            <Activity className="w-4 h-4 text-pistache-600" /> Score Z'' d'Altman (PME)
          </div>
          <div className="num text-3xl font-bold text-[#14291a] dark:text-white mt-2">
            {forensic.scoring.altman_z.score}
          </div>
          <div className="text-xs text-pistache-700 dark:text-pistache-400 font-medium mt-1">
            {forensic.scoring.altman_z.interpretation}
          </div>
        </div>

        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <div className="text-xs font-semibold text-[#5c7361] flex items-center gap-1.5">
            <ShieldCheck className="w-4 h-4 text-pistache-600" /> Score Conan-Holder (France)
          </div>
          <div className="num text-3xl font-bold text-[#14291a] dark:text-white mt-2">
            {forensic.scoring.conan_holder.score}
          </div>
          <div className="text-xs text-pistache-700 dark:text-pistache-400 font-medium mt-1">
            {forensic.scoring.conan_holder.interpretation}
          </div>
        </div>

        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <div className="text-xs font-semibold text-[#5c7361] flex items-center gap-1.5">
            <Lock className="w-4 h-4 text-pistache-600" /> Intégrité Chaîne PAF SHA-256
          </div>
          <div
            className={`text-2xl font-bold mt-2 ${
              paf.is_intact ? 'text-pistache-700 dark:text-pistache-400' : 'text-red-700 dark:text-red-300'
            }`}
          >
            {paf.is_intact ? 'Intacte et vérifiée' : `${paf.anomalies_count} anomalie(s)`}
          </div>
          <div className="text-xs text-[#5c7361] mt-1">
            {paf.total_blocks} blocs, {paf.entries_checked} écriture(s) validée(s) comparée(s) à leur scellement
          </div>
          {paf.entries_without_line_seal > 0 && (
            <div className="text-xs text-amber-700 dark:text-amber-300 mt-1">
              {paf.entries_without_line_seal} écriture(s) validée(s) par une ancienne version : date, pièce, libellé et
              total sont contrôlés, pas le détail des lignes.
            </div>
          )}
          {!paf.is_intact && (
            <ul className="text-xs text-red-700 dark:text-red-300 mt-2 list-disc pl-4 max-h-32 overflow-y-auto">
              {paf.anomalies.map((a: string, i: number) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {/* Benford Chart + Anomalies */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="min-w-0 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <div className="flex items-center justify-between mb-3">
            <div>
              <h2 className="text-base font-bold text-[#14291a] dark:text-white">Loi de Benford (1er chiffre)</h2>
              <p className="text-xs text-[#5c7361]">
                MAD : <strong className="num">{forensic.benford.mad}%</strong> • Chi² : <strong className="num">{forensic.benford.chi2}</strong> •{' '}
                {forensic.benford.verdict}
              </p>
            </div>
          </div>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={forensic.benford.distribution}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.35} />
                <XAxis dataKey="digit" />
                <YAxis unit="%" tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend />
                <Bar dataKey="expected_pct" name="Théorique Benford (%)" fill="#14291a" radius={[4, 4, 0, 0]} />
                <Bar dataKey="observed_pct" name="Observé dans vos comptes (%)" fill="#84cc16" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
          <h2 className="text-base font-bold text-[#14291a] dark:text-white mb-3 flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-500" />
            Alertes de Révision Détectées ({forensic.anomalies_count})
          </h2>
          <div className="space-y-2.5 max-h-64 overflow-y-auto pr-1">
            {forensic.anomalies.length === 0 ? (
              <div className="text-xs text-pistache-700 p-4 rounded-xl bg-pistache-50">Aucune anomalie détectée.</div>
            ) : (
              forensic.anomalies.map((a: any, i: number) => (
                <div
                  key={i}
                  className="p-3 rounded-xl border border-amber-200 dark:border-amber-800/60 bg-amber-50/70 dark:bg-amber-950/20 text-xs"
                >
                  <div className="flex items-center justify-between font-bold text-amber-900 dark:text-amber-300">
                    <span>{a.type}</span>
                    <span className="num text-[11px]">{a.ecriture_num}</span>
                  </div>
                  <p className="text-[#445949] dark:text-slate-300 mt-1">{a.message}</p>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      {/* Cryptographic PAF Hash Chain Ledger */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
        <h2 className="text-base font-bold text-[#14291a] dark:text-white mb-3">
          Registre Cryptographique PAF (Chaînage SHA-256)
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
              <tr>
                <th className="px-3 py-2 text-left">Bloc</th>
                <th className="px-3 py-2 text-left">Horodatage UTC</th>
                <th className="px-3 py-2 text-left">Auteur</th>
                <th className="px-3 py-2 text-left">Événement</th>
                <th className="px-3 py-2 text-left">Référence</th>
                <th className="px-3 py-2 text-left">Empreinte SHA-256</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {paf.blocks.slice(0, 12).map((b: any) => (
                <tr key={b.id}>
                  <td className="px-3 py-2 num font-bold">#{b.block_index}</td>
                  <td className="px-3 py-2 num text-[#5c7361]">{b.timestamp.slice(0, 19).replace('T', ' ')}</td>
                  <td className="px-3 py-2">{b.actor_name}</td>
                  <td className="px-3 py-2 font-semibold">{b.event_type}</td>
                  <td className="px-3 py-2 num">{b.reference}</td>
                  <td className="px-3 py-2 num text-[10px] text-pistache-800 dark:text-pistache-300">{b.block_hash}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
