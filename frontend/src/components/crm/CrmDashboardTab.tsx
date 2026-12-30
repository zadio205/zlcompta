import React, { useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { AlertCircle, CalendarClock, TrendingUp, Users } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, FiscalYear, LocalUser } from '../../types'
import { fmtDuration } from '../../utils/duration'

interface Props {
  company: Company
  fy: FiscalYear
  users: LocalUser[]
  onGoToTab: (tab: string) => void
}

const fmtHours = (min: number | null) => (min == null ? '—' : fmtDuration(min))

const NO_TIME: Record<string, string> = {
  RESERVE: "Les temps du cabinet et la marge sont réservés à l'expert-comptable.",
  CABINET_A_CHOISIR: 'Temps et marge non calculés : indiquez le dossier du cabinet dans « Temps passés », onglet Réglages.',
  AUTRE_DOSSIER: "Temps et marge s'affichent dans le dossier du cabinet, choisi dans « Temps passés », onglet Réglages.",
}

const frDate = (iso: string) => iso.split('-').reverse().join('/')

export const CrmDashboardTab: React.FC<Props> = ({ company, fy, users, onGoToTab }) => {
  const [responsableId, setResponsableId] = useState<string>('')
  const [inactiveDays, setInactiveDays] = useState<number>(90)
  const [data, setData] = useState<any>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    api
      .getCrmDashboard(company.id, {
        fiscal_year_id: fy.id,
        responsable_id: responsableId ? Number(responsableId) : undefined,
        inactive_days: inactiveDays,
      })
      .then(setData)
      .finally(() => setLoading(false))
  }, [company.id, fy.id, responsableId, inactiveDays])

  if (loading || !data) {
    return <div className="p-6 text-xs text-[#5c7361]">Chargement du tableau de bord CRM...</div>
  }

  const k = data.indicateurs

  return (
    <div className="space-y-5">
      {/* Filtres */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2 text-xs min-w-0 max-w-full">
          <span className="font-semibold text-[#5c7361]">Collaborateur :</span>
          <select
            value={responsableId}
            onChange={(e) => setResponsableId(e.target.value)}
            className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
          >
            <option value="">Tout le cabinet</option>
            {users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name}
              </option>
            ))}
          </select>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <span className="font-semibold text-[#5c7361]">Sans échange depuis :</span>
          <select
            value={inactiveDays}
            onChange={(e) => setInactiveDays(Number(e.target.value))}
            className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
          >
            {[30, 60, 90, 180].map((d) => (
              <option key={d} value={d}>
                {d} jours
              </option>
            ))}
          </select>
        </div>
        <div className="ml-auto text-xs text-[#5c7361]">
          Exercice {fy.millesime} • Période du {frDate(data.periode.du)} au {frDate(data.periode.au)}
        </div>
      </div>

      {!data.temps.disponible && <p className="text-xs text-[#5c7361] dark:text-slate-400">{NO_TIME[data.temps.motif]}</p>}
      {data.temps.sans_client.length > 0 && (
        <p className="text-xs text-amber-800 dark:text-amber-300">
          Temps saisi sans fiche client au même SIREN dans ce dossier : {data.temps.sans_client.join(', ')}. Il compte dans le total, pas dans la rentabilité par client.
        </p>
      )}

      {/* 7 KPIs Direction */}
      <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-7 gap-3">
        {[
          { label: 'Clients actifs', val: String(k.clients_actifs), sub: `${k.nouveaux_prospects} nouveau(x) prospect(s)` },
          { label: 'Prospects actifs', val: String(k.prospects_actifs), sub: `${k.opportunites} opportunité(s) en cours` },
          { label: 'Pipeline pondéré', val: fmtEur(k.opportunites_pondere), sub: `sur ${fmtEur(k.opportunites_montant)}` },
          { label: 'Rendez-vous', val: String(k.rendez_vous), sub: `${k.rendez_vous_a_venir} à venir` },
          { label: 'Actions en retard', val: String(k.actions_en_retard), sub: k.actions_en_retard > 0 ? 'À traiter en priorité' : 'Tout est à jour' },
          { label: 'Honoraires HT', val: fmtEur(k.honoraires), sub: k.taux_marge != null ? `marge ${k.taux_marge} %` : '—' },
          { label: 'Temps passé', val: fmtHours(k.minutes), sub: k.valeur_temps == null ? '—' : `valorisé ${fmtEur(k.valeur_temps)}` },
        ].map((card) => (
          <div
            key={card.label}
            className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-3.5"
          >
            <div className="text-[11px] font-medium text-[#5c7361] dark:text-slate-400">{card.label}</div>
            <div className="text-lg font-bold text-[#14291a] dark:text-white mt-1 truncate">{card.val}</div>
            <div className="text-[11px] text-[#7a8f7e] dark:text-slate-400 mt-0.5 truncate">{card.sub}</div>
          </div>
        ))}
      </div>

      {/* Graphique mensuel Honoraires vs Temps */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-5">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2">
            <TrendingUp className="w-4 h-4 text-pistache-600" />
            <h2 className="text-sm font-bold text-[#14291a] dark:text-white">Honoraires HT et valeur du temps par mois</h2>
          </div>
        </div>
        <div className="h-60">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data.par_mois}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e6ece0" />
              <XAxis dataKey="libelle" tick={{ fontSize: 11 }} />
              <YAxis tick={{ fontSize: 11 }} />
              <Tooltip formatter={(val: any) => fmtEur(Number(val))} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Bar dataKey="honoraires" name="Honoraires HT" fill="#65a30d" radius={[6, 6, 0, 0]} />
              <Bar dataKey="valeur_temps" name="Valeur du temps" fill="#0d9488" radius={[6, 6, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Grille 2x2 analytique */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* CA par client */}
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-3">Chiffre d'affaires par client</h3>
          {!data.ca_par_client?.length ? (
            <div className="text-xs text-[#5c7361] py-4">Aucun honoraire sur la période.</div>
          ) : (
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-[#e6ece0] dark:border-forest-800 text-[#5c7361]">
                  <th className="text-left py-2">Client</th>
                  <th className="text-right py-2">Honoraires HT</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {data.ca_par_client.map((c: any) => (
                  <tr key={c.client_id}>
                    <td className="py-2 font-medium">{c.raison_sociale}</td>
                    <td className="py-2 text-right font-mono font-semibold">{fmtEur(c.honoraires)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Rentabilité par client */}
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <h3 className="text-sm font-bold text-[#14291a] dark:text-white mb-3">Rentabilité par client</h3>
          {!data.rentabilite?.length ? (
            <div className="text-xs text-[#5c7361] py-4">Ni honoraires ni temps sur la période.</div>
          ) : (
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-[#e6ece0] dark:border-forest-800 text-[#5c7361]">
                  <th className="text-left py-2">Client</th>
                  <th className="text-right py-2">Honoraires</th>
                  <th className="text-right py-2">Temps</th>
                  <th className="text-right py-2">Marge</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {data.rentabilite.map((r: any) => (
                  <tr key={r.client_id}>
                    <td className="py-2 font-medium">{r.raison_sociale}</td>
                    <td className="py-2 text-right font-mono">{fmtEur(r.honoraires)}</td>
                    <td className="py-2 text-right text-[#5c7361]">{fmtHours(r.minutes)}</td>
                    <td
                      className={`py-2 text-right font-semibold ${
                        r.marge_pct != null && r.marge_pct < 0 ? 'text-red-600' : 'text-pistache-700 dark:text-pistache-400'
                      }`}
                    >
                      {r.marge_pct == null ? '—' : `${r.marge_pct} %`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Clients sans échange */}
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
              <AlertCircle className="w-4 h-4 text-amber-600" />
              Clients sans échange ({inactiveDays} j)
            </h3>
            <button
              type="button"
              onClick={() => onGoToTab('ACTIVITES')}
              className="text-[11px] font-semibold text-pistache-700 hover:underline cursor-pointer"
            >
              Planifier un échange →
            </button>
          </div>
          {!data.sans_interaction?.length ? (
            <div className="text-xs text-pistache-700 py-3">Tous les clients ont eu un échange depuis {inactiveDays} jours.</div>
          ) : (
            <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
              {data.sans_interaction.map((c: any) => (
                <li key={c.client_id} className="py-2 flex items-center justify-between">
                  <span className="font-semibold">{c.raison_sociale}</span>
                  <span className="text-[#5c7361]">
                    {c.dernier_echange ? `dernier échange le ${new Date(c.dernier_echange).toLocaleDateString('fr-FR')}` : 'aucun échange enregistré'}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Propositions en attente */}
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
              <CalendarClock className="w-4 h-4 text-pistache-600" />
              Propositions commerciales à suivre
            </h3>
            <button
              type="button"
              onClick={() => onGoToTab('PROPOSITIONS')}
              className="text-[11px] font-semibold text-pistache-700 hover:underline cursor-pointer"
            >
              Voir toutes →
            </button>
          </div>
          {!data.propositions_a_suivre?.length ? (
            <div className="text-xs text-[#5c7361] py-3">Aucune proposition en attente.</div>
          ) : (
            <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
              {data.propositions_a_suivre.map((p: any) => (
                <li key={p.id} className="py-2 flex items-center justify-between gap-2">
                  <span className="font-medium truncate">{p.titre}</span>
                  <span className="font-mono font-semibold shrink-0">{fmtEur(p.total_ht)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {/* Répartition par collaborateur */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4">
        <div className="flex items-center gap-2 mb-3">
          <Users className="w-4 h-4 text-pistache-600" />
          <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Répartition par collaborateur</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-[#e6ece0] dark:border-forest-800 text-[#5c7361]">
                <th className="text-left py-2">Collaborateur</th>
                <th className="text-right py-2">Prospects</th>
                <th className="text-right py-2">Opportunités</th>
                <th className="text-right py-2">Activités</th>
                <th className="text-right py-2">Temps</th>
                <th className="text-right py-2">Valeur</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {data.par_collaborateur.map((u: any) => (
                <tr key={u.user_id}>
                  <td className="py-2 font-semibold">{u.name}</td>
                  <td className="py-2 text-right">{u.prospects}</td>
                  <td className="py-2 text-right font-mono">
                    {u.opportunites > 0 ? `${u.opportunites} · ${fmtEur(u.opportunites_montant)}` : '0'}
                  </td>
                  <td className="py-2 text-right">{u.activites}</td>
                  <td className="py-2 text-right">{fmtHours(u.minutes)}</td>
                  <td className="py-2 text-right font-mono font-semibold">{u.valeur_temps == null ? '—' : fmtEur(u.valeur_temps)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
