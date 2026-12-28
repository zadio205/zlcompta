import React, { useEffect, useRef, useState } from 'react'
import { Download, Loader2, Search } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { ClientSpaceView, SharedStatement, StatementGroup } from '../types'

const card = 'rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-800'
const muted = 'text-[#5c7361] dark:text-slate-400'
const field =
  'px-3 py-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-base sm:text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500'

const Table: React.FC<{ label: string; columns: SharedStatement['columns']; rows: StatementGroup['rows'] }> = ({ label, columns, rows }) => (
  <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={label}>
    <table className="w-full text-sm">
      <thead className={`text-xs ${muted}`}>
        <tr>
          {columns.map((c) => (
            <th key={c.label} scope="col" className={`px-3 py-2 font-semibold ${c.amount ? 'text-right' : 'text-left'}`}>
              {c.label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className={`border-t border-[#eef3e8] dark:border-forest-800 ${r.strong ? 'font-bold bg-[#f6f9f2] dark:bg-forest-800/60' : ''}`}>
            {r.cells.map((cell, j) => (
              <td key={j} className={`px-3 py-2 ${columns[j].amount ? 'text-right whitespace-nowrap tabular-nums' : 'min-w-24'}`}>
                {columns[j].amount ? fmtEur(Number(cell)) : cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  </div>
)

/** Un compte du grand livre, replié : ses lignes au-delà des premières ne sont demandées qu'au besoin. */
const Account: React.FC<{ group: StatementGroup; columns: SharedStatement['columns']; readAll?: () => Promise<StatementGroup | undefined> }> = ({ group, columns, readAll }) => {
  const [open, setOpen] = useState(false)
  const [whole, setWhole] = useState<StatementGroup | null>(null)
  const [error, setError] = useState('')
  const shown = whole ?? group
  return (
    <details className={card} open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="p-3 cursor-pointer text-sm">
        <span className="font-semibold break-words">{group.title}</span>
        <span className="float-right pl-3 tabular-nums">{fmtEur(group.balance ?? 0)}</span>
      </summary>
      {open && <Table label={group.title} columns={columns} rows={shown.rows} />}
      {open && !!shown.hidden_rows && (
        <div className="p-3 text-sm">
          {readAll ? (
            <button
              type="button"
              className="font-semibold underline cursor-pointer"
              onClick={() =>
                readAll().then(
                  (g) => g && setWhole(g),
                  (e) => setError(e.message),
                )
              }
            >
              Afficher les {shown.hidden_rows} lignes suivantes
            </button>
          ) : (
            <span className={muted}>{shown.hidden_rows} autres lignes : précisez votre recherche.</span>
          )}
          {error && <p role="alert" className="text-red-700 dark:text-red-300">{error}</p>}
        </div>
      )}
    </details>
  )
}

/** États comptables que le cabinet laisse consulter, en lecture seule. */
export const SharedStatements: React.FC<{ space: ClientSpaceView }> = ({ space }) => {
  const { company_id: companyId, statements, fiscal_years: years } = space
  const [view, setView] = useState('')
  const [chosen, setYear] = useState(0)
  const [search, setSearch] = useState('')
  const [asked, setAsked] = useState('')
  const [data, setData] = useState<SharedStatement | null>(null)
  const [error, setError] = useState('')
  const [preparing, setPreparing] = useState(false)
  const latest = useRef(0)
  const year = chosen || (years[0]?.id ?? 0)

  useEffect(() => {
    if (!view) return
    const mine = ++latest.current
    setData(null)
    setError('')
    api.getMyStatement(companyId, view, year, { search: asked }).then(
      (d) => mine === latest.current && setData(d),
      (e) => mine === latest.current && setError(e.message),
    )
  }, [companyId, view, year, asked])

  if (!statements.length) return null

  const choose = (id: string) => {
    setSearch('')
    setAsked('')
    setView(id === view ? '' : id)
  }
  const download = async () => {
    setPreparing(true)
    setError('')
    try {
      await api.downloadMyStatement(companyId, view, year)
    } catch (e: any) {
      setError(e.message)
    } finally {
      setPreparing(false)
    }
  }

  return (
    <section className="space-y-3">
      <h2 className="font-bold">Consulter ma comptabilité</h2>
      {!years.length && <p className={`${card} p-4 text-sm`}>Aucune écriture n&apos;est encore enregistrée par votre cabinet.</p>}
      <div className="flex flex-wrap gap-2">
        {(years.length ? statements : []).map((s) => (
          <button
            key={s.id}
            type="button"
            aria-pressed={view === s.id}
            onClick={() => choose(s.id)}
            className={`px-3.5 py-2 rounded-xl text-sm font-semibold border cursor-pointer ${
              view === s.id ? 'bg-pistache-600 border-pistache-600 text-white' : 'bg-white dark:bg-forest-900 border-[#dce6d2] dark:border-forest-700'
            }`}
          >
            {s.label}
          </button>
        ))}
      </div>

      {view && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <select aria-label="Exercice" value={year} onChange={(e) => setYear(Number(e.target.value))} className={field}>
              {years.map((y) => (
                <option key={y.id} value={y.id}>
                  {y.label}
                </option>
              ))}
            </select>
            <button type="button" disabled={preparing || !data} onClick={download} className="inline-flex items-center gap-1.5 text-sm font-semibold underline cursor-pointer disabled:opacity-50">
              {preparing ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />} Télécharger en PDF
            </button>
          </div>
          {view === 'GRAND_LIVRE' && (
            <form
              className="flex gap-2"
              onSubmit={(e) => {
                e.preventDefault()
                setAsked(search.trim())
              }}
            >
              <input type="search" aria-label="Chercher dans le grand livre" placeholder="Compte, pièce ou libellé" maxLength={200} value={search} onChange={(e) => setSearch(e.target.value)} className={`${field} flex-1 min-w-0`} />
              <button type="submit" aria-label="Chercher" className="p-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 cursor-pointer">
                <Search className="w-4 h-4" />
              </button>
            </form>
          )}
          {error && (
            <p role="alert" className="p-3 rounded-2xl text-sm bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300">
              {error}
            </p>
          )}
          {!data && !error && (
            <p className={`${card} p-3 text-sm flex items-center gap-2`}>
              <Loader2 className="w-4 h-4 animate-spin" /> Lecture en cours…
            </p>
          )}
          {data && (
            <>
              <p className={`text-xs ${muted}`}>
                {data.period}
                {data.provisional && '. Situation provisoire : votre cabinet peut encore la modifier.'}
              </p>
              {data.groups.every((g) => g.rows.length === 0) && <p className={`${card} p-4 text-sm`}>{asked ? 'Aucune ligne trouvée.' : 'Rien à afficher pour cet exercice.'}</p>}
              {data.groups
                .filter((g) => g.rows.length > 0)
                .map((g) =>
                  g.account ? (
                    <Account
                      key={`${year}-${asked}-${g.account}`}
                      group={g}
                      columns={data.columns}
                      readAll={asked ? undefined : async () => (await api.getMyStatement(companyId, view, year, { account: g.account })).groups[0]}
                    />
                  ) : (
                    <div key={g.title} className={`${card} overflow-hidden`}>
                      {g.title && <h3 className="px-3 pt-3 text-sm font-bold">{g.title}</h3>}
                      <Table label={g.title || data.label} columns={data.columns} rows={g.rows} />
                    </div>
                  ),
                )}
            </>
          )}
        </div>
      )}
    </section>
  )
}
