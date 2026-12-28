import React, { useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, Loader2, Upload, Users } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import type { Company, FiscalYear, PayrollColumn, PayrollFileOptions, PayrollFilePreview, PayrollFileResult } from '../../types'
import { fileShape, recallColumns, rememberColumns } from '../../utils/columnMemory'
import { ignoreSecondClick } from '../../utils/doubleClick'
import { AddedValues } from '../imports/AddedValues'
import { FileColumns } from '../imports/FileColumns'
import { RemovedColumns } from '../imports/RemovedColumns'
import { box, field } from '../imports/styles'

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

const frDate = (iso: string) => iso.split('-').reverse().join('/')

const MEMORY = 'zl-paie-colonnes'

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
        shape.current = res.recognised && !res.guessed ? '' : fileShape(res)
        const known = recallColumns(MEMORY, shape.current)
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
        rememberColumns(MEMORY, shape.current, { header_row: preview.header_row, columns: preview.columns, cuts: options.cuts, cents: options.cents })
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

  // Les choix en cours de contrôle comptent déjà : le suivant s'y ajoute au lieu de les effacer
  const shown = preview && { ...preview, columns: options.columns ?? preview.columns, header_row: options.header_row ?? preview.header_row }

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
            <label className="flex items-center gap-2 py-1.5 cursor-pointer">
              <input type="checkbox" className="accent-pistache-600" checked={!!options.one_line_per_account} onChange={(e) => change({ one_line_per_account: e.target.checked })} />
              Une seule ligne par compte (sans le détail par salarié)
            </label>
          </div>

          <details className={box} open={!preview.recognised || preview.guessed || !!options.columns || undefined}>
            <summary className="font-bold cursor-pointer">Colonnes du fichier</summary>
            <div className="mt-3 space-y-3">
              {remembered && <p>Colonnes reprises de votre dernier import de ce format : vérifiez-les.</p>}
              {shown && <FileColumns fields={COLUMNS} preview={shown} cents={!!options.cents} onChange={change} />}
            </div>
          </details>

          <RemovedColumns columns={preview.removed} />

          <AddedValues
            values={preview.defaults.map((d) => ({
              ...d,
              kind: d.kind === 'journal' ? 'info' : d.kind,
              value: d.kind === 'journal' ? `Journal ${preview.journal_code}, choisi ci-dessus` : d.value,
            }))}
            min={fy.start_date}
            max={fy.end_date}
            onChange={(role, value) => change({ [role === 'date' ? 'entry_date' : role === 'piece' ? 'piece_ref' : 'label']: value || undefined })}
          />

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
