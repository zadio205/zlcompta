import React, { useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, Loader2, Upload, Users } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import type { Company, FiscalYear, PayrollColumn, PayrollFileOptions, PayrollFilePreview, PayrollFileResult } from '../../types'
import { ignoreSecondClick } from '../../utils/doubleClick'

const COLUMNS: [PayrollColumn, string][] = [
  ['account', 'Compte'],
  ['debit', 'Débit'],
  ['credit', 'Crédit'],
  ['amount', 'Montant (si une seule colonne)'],
  ['sense', 'Sens (D ou C)'],
  ['date', 'Date'],
  ['label', 'Libellé'],
  ['account_label', 'Intitulé du compte'],
  ['piece', 'Pièce'],
  ['entry_num', "Numéro d'écriture"],
  ['journal', 'Journal'],
  ['aux', 'Compte auxiliaire'],
]

const field = 'px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-xs'
const box = 'p-3.5 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#dce6d2] dark:border-forest-700 text-xs'
/** Règle graduée : 1, 11, 21… au-dessus du caractère de ce rang. */
const ruler = (length: number) => Array.from({ length: Math.ceil(length / 10) }, (_, i) => String(i * 10 + 1).padEnd(10, '·')).join('')
const frDate = (iso: string) => iso.split('-').reverse().join('/')

// Un export garde ses colonnes d'un mois à l'autre : celles indiquées à la main sont retenues sur ce poste
const MEMORY = 'zl-paie-colonnes'
// Première lecture d'un fichier aux colonnes inconnues : sa forme, plutôt que son contenu qui change chaque mois
const signature = (p: PayrollFilePreview) => [...p.sample.map((r) => r.length), 'x', ...p.raw_lines.map((l) => l.length)].join('-')
type Layout = Pick<PayrollFileOptions, 'header_row' | 'columns' | 'cuts' | 'cents'>
const readMemory = (): Record<string, Layout> => {
  try {
    return JSON.parse(localStorage.getItem(MEMORY) || '{}') || {}
  } catch {
    return {}
  }
}

interface Props {
  company: Company
  fy: FiscalYear
  onImported: () => void
}

export const PayrollImportPanel: React.FC<Props> = ({ company, fy, onImported }) => {
  const [file, setFile] = useState<File | null>(null)
  const [options, setOptions] = useState<PayrollFileOptions>({})
  const [preview, setPreview] = useState<PayrollFilePreview | null>(null)
  const [result, setResult] = useState<PayrollFileResult | null>(null)
  const [busy, setBusy] = useState<'' | 'LECTURE' | 'IMPORT'>('')
  const [error, setError] = useState('')
  const [remembered, setRemembered] = useState(false)
  const shape = useRef('') // forme du fichier s'il n'a pas été reconnu tout seul
  const latest = useRef(0) // seule la réponse au dernier réglage compte

  const check = async (target: File, next: PayrollFileOptions) => {
    const mine = ++latest.current
    setOptions(next)
    setBusy('LECTURE')
    setError('')
    try {
      const res = await api.payrollFile<PayrollFilePreview>('preview', company.id, fy.id, target, next)
      if (mine !== latest.current) return
      if (!next.columns && !next.cuts && !next.cents) {
        shape.current = res.recognised && !res.guessed ? '' : signature(res)
        const known = shape.current ? readMemory()[shape.current] : undefined
        setRemembered(!!known)
        if (known) return await check(target, { ...next, ...known })
      }
      setPreview(res)
      setBusy('')
    } catch (e: any) {
      if (mine !== latest.current) return
      setPreview(null)
      setError(e.message || 'Lecture du fichier impossible.')
      setBusy('')
    }
  }

  const choose = (e: React.ChangeEvent<HTMLInputElement>) => {
    const chosen = e.target.files?.[0]
    e.target.value = '' // le même fichier corrigé peut être choisi à nouveau
    if (!chosen) return
    setFile(chosen)
    setPreview(null)
    setResult(null)
    void check(chosen, {})
  }

  const change = (patch: PayrollFileOptions) => {
    if (file) void check(file, { ...options, ...patch })
  }

  const setColumn = (role: PayrollColumn, value: string) => {
    if (!preview) return
    const columns = { ...preview.columns }
    if (value === '') delete columns[role]
    else columns[role] = Number(value)
    change({ columns, header_row: preview.header_row })
  }

  const run = async () => {
    if (!file || !preview || busy) return
    setBusy('IMPORT')
    setError('')
    try {
      const res = await api.payrollFile<PayrollFileResult>('import', company.id, fy.id, file, {
        ...options,
        journal_code: preview.journal_code,
        create_accounts: true, // les comptes à créer sont affichés au-dessus du bouton
      })
      if (shape.current && (options.columns || options.cuts || options.cents)) {
        const layout: Layout = { header_row: preview.header_row, columns: preview.columns, cuts: options.cuts, cents: options.cents }
        try {
          localStorage.setItem(MEMORY, JSON.stringify({ ...readMemory(), [shape.current]: layout }))
        } catch {
          // stockage indisponible : les colonnes seront à indiquer de nouveau
        }
      }
      setResult(res)
      setPreview(null)
      setFile(null)
      onImported()
    } catch (e: any) {
      setError(e.message || "L'import a échoué. Rien n'a été enregistré.")
    } finally {
      setBusy('')
    }
  }

  const toCreate = preview?.accounts.filter((a) => !a.exists) || []
  const width = Math.max(0, ...(preview?.sample.map((r) => r.length) || []))
  const columnName = (i: number) => (preview && preview.header_row >= 0 && preview.sample[0]?.[i]) || `Colonne ${i + 1}`

  return (
    <section aria-labelledby="titre-paie" className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="titre-paie" className="text-base font-bold flex items-center gap-2">
          <Users className="w-4 h-4 text-pistache-600" /> Import des écritures de paie
        </h2>
        <label className="px-3 py-1.5 rounded-lg bg-pistache-600 hover:bg-pistache-700 focus-within:ring-2 focus-within:ring-pistache-400 text-white text-[11px] font-semibold cursor-pointer">
          {file ? 'Changer de fichier' : 'Choisir le fichier de paie'}
          <input type="file" accept=".txt,.csv,.xlsx,.xls,.xlsm,.fec,.pnm,.asc" onChange={choose} disabled={busy === 'IMPORT'} className="sr-only" />
        </label>
      </div>
      <p className="text-xs text-[#5c7361] dark:text-slate-400">
        Exportez les écritures comptables depuis votre logiciel de paie : Silae, PayFit, Fulll, ACD ou tout autre, en TXT, CSV, FEC ou Excel. Elles arrivent en brouillard, après votre contrôle.
      </p>

      {error && (
        <div role="alert" className="p-2.5 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-xs text-red-800 dark:text-red-200 flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" /> {error}
        </div>
      )}
      {busy === 'LECTURE' && !preview && (
        <p className="text-xs flex items-center gap-1.5">
          <Loader2 className="w-3.5 h-3.5 animate-spin" /> Lecture du fichier…
        </p>
      )}

      {result && (
        <div role="status" className="p-3 rounded-xl bg-pistache-50/80 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 text-xs flex gap-1.5">
          <CheckCircle2 className="w-4 h-4 shrink-0 text-pistache-700" />
          <span>
            <strong>
              {result.entries.length > 1 ? `${result.entries.length} écritures de paie importées` : 'Écriture de paie importée'} en brouillard
            </strong>{' '}
            dans le journal {result.journal_code} : <span className="num">{result.entries.map((e) => e.ecriture_num).join(', ')}</span>.
            {result.accounts_created.length > 0 && <> Comptes créés : <span className="num">{result.accounts_created.join(', ')}</span>.</>}
          </span>
        </div>
      )}

      {preview && file && (
        <div className="space-y-3" aria-busy={busy !== ''}>
          <div className={`${box} flex flex-wrap items-end gap-3`}>
            <div className="font-bold basis-full truncate">
              {file.name}
              {preview.layout && <span className="font-normal"> · format {preview.layout}</span>}
            </div>
            {preview.sheets.length > 1 && (
              <label>
                <span className="block font-semibold mb-1">Feuille</span>
                <select className={field} value={preview.sheet} onChange={(e) => change({ sheet: Number(e.target.value), columns: undefined, header_row: undefined })}>
                  {preview.sheets.map((name, i) => (
                    <option key={i} value={i}>{name}</option>
                  ))}
                </select>
              </label>
            )}
            <label>
              <span className="block font-semibold mb-1">Journal</span>
              <select className={field} value={preview.journal_code} onChange={(e) => change({ journal_code: e.target.value })}>
                {!preview.journals.some((j) => j.code === preview.journal_code) && <option value={preview.journal_code}>{preview.journal_code}</option>}
                {preview.journals.map((j) => (
                  <option key={j.code} value={j.code}>{j.code} · {j.label}</option>
                ))}
              </select>
            </label>
            {preview.needs_date && (
              <label>
                <span className="block font-semibold mb-1">Date de l'écriture</span>
                <input type="date" className={field} min={fy.start_date} max={fy.end_date} value={options.entry_date || ''} onChange={(e) => change({ entry_date: e.target.value || undefined })} />
              </label>
            )}
            <label className="flex items-center gap-2 py-1.5 cursor-pointer">
              <input type="checkbox" className="accent-pistache-600" checked={!!options.one_line_per_account} onChange={(e) => change({ one_line_per_account: e.target.checked })} />
              Une seule ligne par compte (sans le détail par salarié)
            </label>
          </div>

          <details className={box} open={!preview.recognised || preview.guessed || !!options.columns || undefined}>
            <summary className="font-bold cursor-pointer">Colonnes du fichier</summary>
            <div className="mt-3 space-y-3">
              {remembered && <p>Colonnes reprises de votre dernier import de ce format : vérifiez-les.</p>}
              {preview.cuts.length > 0 && (
                <div className="space-y-2">
                  <label className="block">
                    <span className="block font-semibold mb-1">Début de chaque colonne (positions séparées par un espace)</span>
                    <input
                      key={preview.cuts.join(' ')}
                      className={`${field} num w-full`}
                      defaultValue={preview.cuts.join(' ')}
                      onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
                      onBlur={(e) => {
                        const cuts = (e.target.value.match(/\d+/g) || []).map(Number).filter((n) => n > 0)
                        if (cuts.length && cuts.join() !== preview.cuts.join()) change({ cuts, columns: undefined, header_row: undefined })
                      }}
                    />
                  </label>
                  <pre className="overflow-x-auto rounded-lg border border-[#e3ecd9] dark:border-forest-700 bg-white dark:bg-forest-900 p-2 text-[11px] num">
                    {[ruler(Math.max(...preview.raw_lines.map((l) => l.length))), ...preview.raw_lines].join('\n')}
                  </pre>
                </div>
              )}
              <label className="flex items-center gap-2 cursor-pointer">
                <input type="checkbox" className="accent-pistache-600" checked={!!options.cents} onChange={(e) => change({ cents: e.target.checked })} />
                Montants écrits en centimes, sans virgule
              </label>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                {COLUMNS.map(([role, name]) => (
                  <label key={role}>
                    <span className="block font-semibold mb-1">{name}</span>
                    <select aria-label={name} className={`${field} w-full`} value={preview.columns[role] ?? ''} onChange={(e) => setColumn(role, e.target.value)}>
                      <option value="">Aucune</option>
                      {Array.from({ length: width }, (_, i) => (
                        <option key={i} value={i}>{columnName(i)}</option>
                      ))}
                    </select>
                  </label>
                ))}
                <label>
                  <span className="block font-semibold mb-1">Ligne des titres (0 si aucune)</span>
                  <input
                    type="number"
                    min={0}
                    className={`${field} w-full`}
                    value={preview.header_row + 1}
                    onChange={(e) => change({ header_row: Math.max(0, Number(e.target.value) || 0) - 1, columns: preview.columns })}
                  />
                </label>
              </div>
              <div className="overflow-x-auto rounded-lg border border-[#e3ecd9] dark:border-forest-700 bg-white dark:bg-forest-900">
                <table className="text-[11px] num whitespace-nowrap">
                  <tbody>
                    {preview.sample.map((row, i) => (
                      <tr key={i} className="border-b border-[#eef3e8] dark:border-forest-800">
                        {Array.from({ length: width }, (_, c) => (
                          <td key={c} className="px-2 py-1">{row[c]}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </details>

          {preview.problems.length > 0 && (
            <div role="alert" className="p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-xs text-red-800 dark:text-red-200">
              <strong>À corriger avant l'import</strong>
              <ul className="list-disc pl-4 mt-1">
                {preview.problems.map((p, i) => <li key={i}>{p}</li>)}
                {preview.problems_count > preview.problems.length && <li>et {preview.problems_count - preview.problems.length} autre(s).</li>}
              </ul>
            </div>
          )}
          {preview.warnings.length > 0 && (
            <ul className="p-3 pl-7 list-disc rounded-xl bg-amber-50 dark:bg-amber-500/10 border border-amber-300 text-xs text-amber-900 dark:text-amber-200">
              {preview.warnings.map((w, i) => <li key={i}>{w}</li>)}
            </ul>
          )}

          {preview.totals.length > 0 && (
            <div className={box}>
              <strong>À comparer au livre de paie</strong>
              <dl className="mt-2 grid sm:grid-cols-2 gap-x-6 gap-y-1">
                {preview.totals.map((t) => (
                  <div key={t.label} className="flex justify-between gap-3">
                    <dt>{t.label}</dt>
                    <dd className="num font-semibold whitespace-nowrap">{fmtEur(t.amount)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}

          {preview.accounts.length > 0 && (
            <details className={box} open={toCreate.length > 0 || preview.accounts.some((a) => a.note) || undefined}>
              <summary className="font-bold cursor-pointer">
                Comptes ({preview.accounts.length}){toCreate.length > 0 && ` dont ${toCreate.length} à créer`}
              </summary>
              <div className="overflow-x-auto mt-2">
                <table className="w-full text-[11px]">
                  <thead className="text-left text-[#5c7361] dark:text-slate-400">
                    <tr>
                      <th className="py-1 pr-3">Fichier</th>
                      <th className="py-1 pr-3">Compte du dossier</th>
                      <th className="py-1 pr-3">Intitulé</th>
                      <th className="py-1 pr-3 text-right">Débit</th>
                      <th className="py-1 text-right">Crédit</th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.accounts.map((a) => (
                      <tr key={a.source} className="border-t border-[#e3ecd9] dark:border-forest-700">
                        <td className="py-1 pr-3 num">{a.source}</td>
                        <td className="py-1 pr-3">
                          <input
                            key={a.target}
                            aria-label={`Compte du dossier pour ${a.source}`}
                            className={`${field} num w-28 py-1`}
                            defaultValue={a.target}
                            onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
                            onBlur={(e) => e.target.value.trim() !== a.target && change({ accounts: { ...options.accounts, [a.source]: e.target.value.trim() } })}
                          />
                        </td>
                        <td className="py-1 pr-3">
                          {a.label || a.file_label} {!a.exists && <span className="font-bold text-amber-800 dark:text-amber-300">à créer</span>}
                          {a.note && <span className="block text-amber-800 dark:text-amber-300">{a.note}</span>}
                        </td>
                        <td className="py-1 pr-3 num text-right">{a.debit ? fmtEur(a.debit) : ''}</td>
                        <td className="py-1 num text-right">{a.credit ? fmtEur(a.credit) : ''}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}

          {preview.entries.map((entry, i) => (
            <details key={i} className={box}>
              <summary className="cursor-pointer">
                <strong>{frDate(entry.date)} · {entry.label}</strong> <span className="num">({entry.lines_count} lignes, {fmtEur(entry.total)})</span>
              </summary>
              <table className="w-full text-[11px] mt-2">
                <tbody>
                  {entry.lines.map((l, n) => (
                    <tr key={n} className="border-t border-[#e3ecd9] dark:border-forest-700">
                      <td className="py-1 pr-3 num">{l.account_num}</td>
                      <td className="py-1 pr-3">{l.label}</td>
                      <td className="py-1 pr-3 num text-right">{l.debit ? fmtEur(l.debit) : ''}</td>
                      <td className="py-1 num text-right">{l.credit ? fmtEur(l.credit) : ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {entry.lines.length < entry.lines_count && <p className="mt-1">Les {entry.lines_count - entry.lines.length} autres lignes seront aussi importées.</p>}
            </details>
          ))}

          <button
            type="button"
            onClick={run}
            onClickCapture={ignoreSecondClick}
            disabled={busy !== '' || preview.problems_count > 0 || preview.entries.length === 0}
            className="w-full inline-flex items-center justify-center gap-1.5 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-45"
          >
            {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
            {preview.entries.length > 1 ? `Importer les ${preview.entries.length} écritures en brouillard` : "Importer l'écriture en brouillard"}
            {toCreate.length > 0 && ` et créer ${toCreate.length} compte${toCreate.length > 1 ? 's' : ''}`}
          </button>
        </div>
      )}
    </section>
  )
}
