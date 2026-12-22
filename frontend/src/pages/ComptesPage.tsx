import React, { useEffect, useState } from 'react'
import { AlertTriangle, FileText, Link2, Search, Sparkles, Unlink } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { Account, Company, FiscalYear, TrialBalanceRow } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

/** Mouvements affichés par compte avant de demander la suite. */
const GL_ROWS = 100

export const ComptesPage: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<'BALANCE' | 'GL' | 'AUX' | 'PCG'>('BALANCE')
  const [balance, setBalance] = useState<{
    rows: TrialBalanceRow[]
    total_debit: number
    total_credit: number
    anomalies_count?: number
  }>({
    rows: [],
    total_debit: 0,
    total_credit: 0,
    anomalies_count: 0,
  })
  const [gl, setGl] = useState<any[] | null>(null)
  const [glVisible, setGlVisible] = useState<Record<string, number>>({})
  const [auxData, setAuxData] = useState<any>(null)
  const [accounts, setAccounts] = useState<Account[]>([])
  const [search, setSearch] = useState('')
  const [classFilter, setClassFilter] = useState<number | 'ALL'>('ALL')
  const [onlyAnomalies, setOnlyAnomalies] = useState(false)
  const [onlyUnmatchedGl, setOnlyUnmatchedGl] = useState(false)
  const [selectedLines, setSelectedLines] = useState<number[]>([])
  const [msg, setMsg] = useState('')

  const load = () => {
    Promise.all([
      api.getTrialBalance(company.id, fy.id),
      api.getAuxiliaryBalance(company.id, fy.id),
      api.listAccounts(company.id),
    ]).then(([b, aux, a]) => {
      setBalance(b)
      setAuxData(aux)
      setAccounts(a)
    })
  }

  // Le grand livre porte tous les mouvements : il n'est lu qu'à l'ouverture de son onglet.
  const loadGl = () => api.getGeneralLedger(company.id, fy.id).then(setGl)

  useEffect(() => {
    setGl(null)
    setGlVisible({})
    setSelectedLines([])
    load()
  }, [company.id, fy.id])

  useEffect(() => {
    if (tab === 'GL' && gl === null) loadGl()
  }, [tab, gl])

  const handleLettrage = async () => {
    setMsg('')
    try {
      const res = await api.applyLettrage(company.id, selectedLines)
      setMsg(`Lettrage ${res.letter_code} appliqué sur ${res.matched_lines} lignes (${fmtEur(res.amount)}) ✓`)
      setSelectedLines([])
      load()
      setGl(null)
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const handleUnlettrageCode = async (letterCode: string) => {
    setMsg('')
    try {
      const res = await api.applyUnlettrage(company.id, { letter_code: letterCode })
      setMsg(`Code ${letterCode} délettré (${res.unmatched_lines} lignes libérées) ✓`)
      load()
      setGl(null)
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const handleAutoLettrage = async () => {
    setMsg('')
    try {
      const res = await api.autoLettrage(company.id, fy.id)
      setMsg(`Lettrage automatique terminé : ${res.groups_matched ?? res.matched_groups ?? 0} groupe(s) lettré(s) ✓`)
      load()
      setGl(null)
    } catch (err: any) {
      setMsg(err.message)
    }
  }

  const toggleLine = (id: number) => {
    setSelectedLines((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const filteredBalance = balance.rows.filter((r) => {
    if (classFilter !== 'ALL' && r.account_class !== classFilter) return false
    if (onlyAnomalies && !r.anomaly) return false
    if (
      search.trim() &&
      !r.account_num.includes(search) &&
      !r.account_label.toLowerCase().includes(search.toLowerCase())
    ) {
      return false
    }
    return true
  })

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Balance Comparative N / N-1, Grand Livre &amp; Auxiliaires
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Revue analytique N vs N-1, détection des soldes anormaux, lettrage/délettrage, justificatifs GED 1 clic et Balance Âgée
          </p>
        </div>

        <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
          {([
            ['BALANCE', 'Balance N / N-1'],
            ['GL', 'Grand Livre & Lettrage'],
            ['AUX', 'Auxiliaire & Âgée'],
            ['PCG', 'PCG 2025'],
          ] as const).map(([t, lbl]) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${
                tab === t
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                  : 'text-[#5c7361] dark:text-slate-400'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      {/* Barre de recherche & actions */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative w-full max-w-sm">
          <Search className="w-4 h-4 absolute left-3 top-2.5 text-[#7a8f7e]" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filtrer par numéro ou libellé de compte..."
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500"
          />
        </div>

        {tab === 'BALANCE' && (
          <div className="flex flex-wrap items-center gap-1.5">
            {(['ALL', 1, 2, 3, 4, 5, 6, 7] as const).map((cls) => (
              <button
                key={String(cls)}
                type="button"
                onClick={() => setClassFilter(cls)}
                className={`px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                  classFilter === cls ? 'bg-[#14291a] text-white' : 'bg-white border border-[#dfe8d5] text-[#5c7361]'
                }`}
              >
                {cls === 'ALL' ? 'Toutes' : `Cl. ${cls}`}
              </button>
            ))}
            <button
              type="button"
              onClick={() => setOnlyAnomalies((v) => !v)}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                onlyAnomalies
                  ? 'bg-amber-600 text-white'
                  : 'bg-amber-50 border border-amber-300 text-amber-900'
              }`}
            >
              <AlertTriangle className="w-3.5 h-3.5" />
              Anomalies ({balance.anomalies_count || 0})
            </button>
          </div>
        )}

        {tab === 'GL' && (
          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#5c7361] cursor-pointer">
              <input
                type="checkbox"
                checked={onlyUnmatchedGl}
                onChange={(e) => setOnlyUnmatchedGl(e.target.checked)}
              />
              Non lettrées uniquement
            </label>
            <button
              type="button"
              onClick={handleAutoLettrage}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-pistache-100 text-pistache-900 hover:bg-pistache-200 cursor-pointer"
            >
              <Sparkles className="w-3.5 h-3.5" /> Lettrage automatique
            </button>
            {selectedLines.length >= 2 && (
              <button
                type="button"
                onClick={handleLettrage}
                className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer"
              >
                <Link2 className="w-3.5 h-3.5" />
                Lettrer ({selectedLines.length})
              </button>
            )}
          </div>
        )}
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200">
          {msg}
        </div>
      )}

      {/* TAB 1 : BALANCE COMPARATIVE N / N-1 */}
      {tab === 'BALANCE' && (
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-x-auto shadow-xs">
          <table className="w-full text-xs">
            <thead className="bg-[#f5f8f1] dark:bg-forest-800/80 text-[11px] uppercase tracking-wider text-[#5c7361]">
              <tr>
                <th className="text-left px-4 py-3">Compte</th>
                <th className="text-left px-3 py-3">Libellé</th>
                <th className="hidden md:table-cell text-right px-3 py-3">Débit N</th>
                <th className="hidden md:table-cell text-right px-3 py-3">Crédit N</th>
                <th className="text-right px-3 py-3">Solde N</th>
                <th className="hidden md:table-cell text-right px-3 py-3">Solde N-1</th>
                <th className="hidden md:table-cell text-right px-3 py-3">Var. €</th>
                <th className="hidden md:table-cell text-right px-4 py-3">Var. %</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {filteredBalance.map((r) => (
                <tr key={r.account_num} className="hover:bg-[#fafcf8] dark:hover:bg-forest-800/40">
                  <td className="px-4 py-2.5 font-mono font-bold text-pistache-800 dark:text-pistache-300">
                    {r.account_num}
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="font-medium">{r.account_label}</div>
                    {r.anomaly && (
                      <div className="inline-flex items-center gap-1 mt-0.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 text-[10px] font-semibold">
                        <AlertTriangle className="w-3 h-3" /> {r.anomaly}
                      </div>
                    )}
                  </td>
                  <td className="hidden md:table-cell px-3 py-2.5 font-mono text-right">{fmtEur(r.debit)}</td>
                  <td className="hidden md:table-cell px-3 py-2.5 font-mono text-right">{fmtEur(r.credit)}</td>
                  <td className="px-3 py-2.5 font-mono text-right font-bold">{fmtEur(r.solde_net)}</td>
                  <td className="hidden md:table-cell px-3 py-2.5 font-mono text-right text-[#5c7361]">{fmtEur(r.solde_n1 ?? 0)}</td>
                  <td
                    className={`hidden md:table-cell px-3 py-2.5 font-mono text-right font-semibold ${
                      (r.variation_eur || 0) > 0 ? 'text-pistache-700' : (r.variation_eur || 0) < 0 ? 'text-red-600' : 'text-[#7a8f7e]'
                    }`}
                  >
                    {(r.variation_eur || 0) > 0 ? '+' : ''}
                    {fmtEur(r.variation_eur ?? 0)}
                  </td>
                  <td className="hidden md:table-cell px-4 py-2.5 font-mono text-right text-[#5c7361]">
                    {r.variation_pct != null ? `${r.variation_pct > 0 ? '+' : ''}${r.variation_pct} %` : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot className="bg-[#f5f8f1] dark:bg-forest-800 font-bold text-xs">
              <tr>
                <td colSpan={2} className="px-4 py-3">
                  TOTAUX BALANCE ({filteredBalance.length} comptes)
                </td>
                <td className="hidden md:table-cell px-3 py-3 font-mono text-right">{fmtEur(balance.total_debit)}</td>
                <td className="hidden md:table-cell px-3 py-3 font-mono text-right">{fmtEur(balance.total_credit)}</td>
                {Math.abs(balance.total_debit - balance.total_credit) < 0.01 ? (
                  <td colSpan={4} className="px-4 py-3 text-right text-pistache-700">Équilibrée ✓</td>
                ) : (
                  <td colSpan={4} className="px-4 py-3 text-right text-red-600">
                    Écart : {fmtEur(balance.total_debit - balance.total_credit)}
                  </td>
                )}
              </tr>
            </tfoot>
          </table>
        </div>
      )}

      {/* TAB 2 : GRAND LIVRE, LETTRAGE, DÉLETTRAGE & JUSTIFICATIFS GED */}
      {tab === 'GL' && (
        <div className="space-y-4">
          {gl === null && <div className="p-6 text-sm text-[#5c7361]">Lecture du grand livre...</div>}
          {(gl || [])
            .filter(
              (acc) =>
                !search.trim() ||
                acc.account_num.includes(search) ||
                acc.account_label.toLowerCase().includes(search.toLowerCase())
            )
            .map((acc) => {
              const movs = onlyUnmatchedGl ? acc.movements.filter((m: any) => !m.ecriture_let) : acc.movements
              if (onlyUnmatchedGl && movs.length === 0) return null
              const visible = glVisible[acc.account_num] || GL_ROWS
              const shown = movs.slice(0, visible)
              return (
                <div
                  key={acc.account_num}
                  className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs"
                >
                  <div className="px-4 py-2.5 bg-[#f5f8f1] dark:bg-forest-800/80 flex items-center justify-between text-xs">
                    <div>
                      <span className="font-mono font-bold text-pistache-800 dark:text-pistache-300 mr-2">
                        {acc.account_num}
                      </span>
                      <span className="font-bold">{acc.account_label}</span>
                    </div>
                    <div className="font-mono font-bold">Solde : {fmtEur(acc.solde_final)}</div>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b border-[#eef3e8] text-[10px] uppercase text-[#5c7361]">
                          <th className="w-8 px-3 py-1.5" />
                          <th className="text-left px-2 py-1.5">Date</th>
                          <th className="hidden md:table-cell text-left px-2 py-1.5">Jnl / Pièce</th>
                          <th className="text-left px-2 py-1.5">Libellé</th>
                          <th className="text-right px-2 py-1.5">Débit</th>
                          <th className="text-right px-2 py-1.5">Crédit</th>
                          <th className="hidden md:table-cell text-right px-2 py-1.5">Cumulé</th>
                          <th className="text-center px-2 py-1.5">Lettrage</th>
                          <th className="hidden md:table-cell text-right px-3 py-1.5">Pièce</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                        {shown.map((m: any) => (
                          <tr key={m.line_id} className="hover:bg-[#fafcf8]">
                            <td className="px-3 py-1.5 text-center">
                              {!m.ecriture_let && (
                                <input
                                  type="checkbox"
                                  checked={selectedLines.includes(m.line_id)}
                                  onChange={() => toggleLine(m.line_id)}
                                />
                              )}
                            </td>
                            <td className="px-2 py-1.5 font-mono text-[#5c7361] whitespace-nowrap">{m.ecriture_date}</td>
                            <td className="hidden md:table-cell px-2 py-1.5 font-mono text-[11px] whitespace-nowrap">
                              {m.journal_code} · {m.piece_ref}
                            </td>
                            <td className="px-2 py-1.5">
                              {m.line_label}
                              <div className="md:hidden font-mono text-[10px] text-[#5c7361]">
                                {m.journal_code} • {m.piece_ref}
                              </div>
                            </td>
                            <td className="px-2 py-1.5 font-mono text-right">{m.debit > 0 ? fmtEur(m.debit) : ''}</td>
                            <td className="px-2 py-1.5 font-mono text-right">{m.credit > 0 ? fmtEur(m.credit) : ''}</td>
                            <td className="hidden md:table-cell px-2 py-1.5 font-mono text-right font-semibold">{fmtEur(m.solde_cumule)}</td>
                            <td className="px-2 py-1.5 text-center">
                              {m.ecriture_let ? (
                                <button
                                  type="button"
                                  title={`Délettrer le groupe ${m.ecriture_let}`}
                                  onClick={() => handleUnlettrageCode(m.ecriture_let)}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-800 hover:bg-red-100 hover:text-red-700 font-mono font-bold text-[10px] cursor-pointer"
                                >
                                  {m.ecriture_let} <Unlink className="w-2.5 h-2.5" />
                                </button>
                              ) : (
                                <span className="text-[#94a3b8]">—</span>
                              )}
                            </td>
                            <td className="hidden md:table-cell px-3 py-1.5 text-right">
                              {m.ged_doc_id ? (
                                <a
                                  href={api.getGedFileUrl(company.id, m.ged_doc_id)}
                                  target="_blank"
                                  rel="noreferrer"
                                  title={m.ged_filename}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-sky-50 text-sky-700 hover:bg-sky-100 text-[10px] font-semibold"
                                >
                                  <FileText className="w-3 h-3" /> PDF
                                </a>
                              ) : (
                                <span className="text-[#cbd5e1]">—</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {shown.length < movs.length && (
                    <button
                      type="button"
                      onClick={() => setGlVisible((prev) => ({ ...prev, [acc.account_num]: visible + GL_ROWS }))}
                      className="w-full px-4 py-2 text-xs font-semibold text-pistache-800 dark:text-pistache-300 border-t border-[#eef3e8] dark:border-forest-800 hover:bg-[#fafcf8] cursor-pointer"
                    >
                      Afficher la suite ({shown.length} sur {movs.length})
                    </button>
                  )}
                </div>
              )
            })}
        </div>
      )}

      {/* TAB 3 : BALANCE AUXILIAIRE & BALANCE ÂGÉE */}
      {tab === 'AUX' && auxData && (
        <div className="space-y-4">
          {[
            { title: 'Balance Auxiliaire & Âgée Clients (411)', rows: auxData.clients },
            { title: 'Balance Auxiliaire & Âgée Fournisseurs (401)', rows: auxData.suppliers },
          ].map((sec) => (
            <div key={sec.title} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] overflow-hidden">
              <div className="px-4 py-3 border-b border-[#e6ece0] font-bold text-sm">{sec.title}</div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="bg-[#f5f8f1] text-[#5c7361] border-b border-[#e6ece0]">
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
                    {sec.rows.map((r: any) => (
                      <tr key={r.code_aux}>
                        <td className="px-4 py-2 font-semibold">
                          {r.label} <span className="font-mono text-[10px] text-[#7a8f7e]">({r.code_aux})</span>
                        </td>
                        <td className="px-3 py-2 text-right font-mono font-bold">{fmtEur(r.solde)}</td>
                        <td className="px-3 py-2 text-right font-mono">{fmtEur(r.non_echu)}</td>
                        <td className="px-3 py-2 text-right font-mono">{fmtEur(r.d0_30)}</td>
                        <td className="px-3 py-2 text-right font-mono">{fmtEur(r.d31_60)}</td>
                        <td className="px-3 py-2 text-right font-mono text-amber-700">{fmtEur(r.d61_90)}</td>
                        <td className="px-4 py-2 text-right font-mono font-bold text-red-600">{fmtEur(r.d90_plus)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* TAB 4 : PLAN COMPTABLE PCG 2025 */}
      {tab === 'PCG' && (
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] overflow-hidden shadow-xs">
          <table className="w-full text-xs">
            <thead className="bg-[#f5f8f1] text-[11px] uppercase text-[#5c7361]">
              <tr>
                <th className="text-left px-4 py-2.5">Numéro</th>
                <th className="text-left px-3 py-2.5">Libellé PCG 2025</th>
                <th className="text-left px-3 py-2.5">Statut ANC 2022-06</th>
                <th className="text-left px-3 py-2.5">Mapping IFRS</th>
                <th className="text-right px-4 py-2.5">Facteur CO2</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8]">
              {accounts
                .filter(
                  (a) =>
                    !search.trim() ||
                    a.number.includes(search) ||
                    a.label.toLowerCase().includes(search.toLowerCase())
                )
                .map((a) => (
                  <tr key={a.id}>
                    <td className="px-4 py-2 font-mono font-bold text-pistache-800">{a.number}</td>
                    <td className="px-3 py-2 font-medium">{a.label}</td>
                    <td className="px-3 py-2">
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-pistache-100 text-pistache-800">
                        {a.pcg_2025_status}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#5c7361]">{a.ifrs_code || '—'}</td>
                    <td className="px-4 py-2 text-right font-mono">{a.co2_factor_kg_per_eur} kg/€</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
