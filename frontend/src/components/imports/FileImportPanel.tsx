import React, { useEffect, useRef, useState } from 'react'
import { AlertCircle, Loader2, Upload, X } from 'lucide-react'
import { fmtEur } from '../../api/client'
import type { FileImportOptions, FileImportPreview } from '../../types'
import { fileShape, recallColumns, rememberColumns } from '../../utils/columnMemory'
import { ignoreSecondClick } from '../../utils/doubleClick'
import { AddedValues } from './AddedValues'
import { FileColumns } from './FileColumns'
import { RemovedColumns } from './RemovedColumns'
import { box, field } from './styles'

const cell = (value: string | number) =>
  typeof value === 'number' ? fmtEur(value) : /^\d{4}-\d{2}-\d{2}$/.test(value) ? value.split('-').reverse().join('/') : value

interface Props {
  title: string
  file: File
  memory: string // nom sous lequel les colonnes indiquées sont retenues
  noun: [string, string] // « opération », « opérations »
  onPreview: (options: FileImportOptions) => Promise<FileImportPreview>
  onImport: (options: FileImportOptions) => Promise<void>
  onClose: () => void
}

/** Contrôle d'un fichier TXT, CSV ou Excel avant son import : colonnes, valeurs par défaut, premières lignes. À monter avec key={fichier}. */
export const FileImportPanel: React.FC<Props> = ({ title, file, memory, noun, onPreview, onImport, onClose }) => {
  const [options, setOptions] = useState<FileImportOptions>({})
  const [preview, setPreview] = useState<FileImportPreview | null>(null)
  const [busy, setBusy] = useState<'' | 'LECTURE' | 'IMPORT'>('LECTURE')
  const [error, setError] = useState('')
  const [remembered, setRemembered] = useState(false)
  const shape = useRef('') // forme du fichier s'il n'a pas été reconnu tout seul
  const latest = useRef(0) // seule la réponse au dernier réglage compte
  const panel = useRef<HTMLElement>(null)

  const check = async (next: FileImportOptions) => {
    const mine = ++latest.current
    setOptions(next)
    setBusy('LECTURE')
    setError('')
    try {
      const res = await onPreview(next)
      if (mine !== latest.current) return
      if (!next.columns && !next.cuts && !next.cents && !next.defaults) {
        shape.current = res.recognised && !res.guessed ? '' : fileShape(res)
        const known = recallColumns(memory, shape.current)
        setRemembered(!!known)
        if (known) return await check({ ...next, ...known })
      }
      setPreview(res)
    } catch (e: any) {
      if (mine !== latest.current) return
      setPreview(null)
      setError(e.message || 'Lecture du fichier impossible.')
    }
    setBusy('')
  }

  useEffect(() => {
    void check({})
    panel.current?.scrollIntoView({ block: 'nearest' })
    return () => {
      latest.current = -1 // panneau fermé : la réponse en cours ne compte plus
    }
  }, [])

  const change = (patch: FileImportOptions) => void check({ ...options, ...patch })

  const run = async () => {
    if (!preview || busy) return
    setBusy('IMPORT')
    setError('')
    try {
      await onImport(options)
      if (shape.current && (options.columns || options.cuts || options.cents)) {
        rememberColumns(memory, shape.current, { header_row: preview.header_row, columns: preview.columns, cuts: options.cuts, cents: options.cents })
      }
      onClose()
    } catch (e: any) {
      setError(e.message || "L'import a échoué. Rien n'a été enregistré.")
      setBusy('')
    }
  }

  const fresh = preview ? preview.count - preview.duplicates : 0

  // Les choix en cours de contrôle comptent déjà : le suivant s'y ajoute au lieu de les effacer
  const shown = preview && { ...preview, columns: options.columns ?? preview.columns, header_row: options.header_row ?? preview.header_row }

  return (
    <section ref={panel} aria-label={title} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-base font-bold flex items-center gap-2 min-w-0">
          <Upload className="w-4 h-4 text-pistache-600 shrink-0" /> <span className="truncate">{title} · {file.name}</span>
        </h2>
        <button type="button" onClick={onClose} disabled={busy === 'IMPORT'} aria-label="Annuler l'import" className="p-1 cursor-pointer">
          <X className="w-4 h-4" />
        </button>
      </div>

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

      {preview && (
        <div className="space-y-3" aria-busy={busy !== ''}>
          {preview.sheets.length > 1 && (
            <label className="text-xs flex items-center gap-2">
              <span className="font-semibold">Feuille</span>
              <select className={field} value={preview.sheet} onChange={(e) => change({ sheet: Number(e.target.value), columns: undefined, header_row: undefined })}>
                {preview.sheets.map((name, i) => (
                  <option key={i} value={i}>{name}</option>
                ))}
              </select>
            </label>
          )}

          <details className={box} open={!preview.recognised || preview.guessed || !!options.columns || undefined}>
            <summary className="font-bold cursor-pointer">Colonnes du fichier</summary>
            <div className="mt-3 space-y-3">
              {remembered && <p>Colonnes reprises de votre dernier import de ce format : vérifiez-les.</p>}
              {shown && <FileColumns fields={preview.fields.map((f) => [f.role, f.name])} preview={shown} cents={!!options.cents} onChange={change} />}
            </div>
          </details>

          <RemovedColumns columns={preview.removed} />

          <AddedValues values={preview.defaults} onChange={(role, value) => change({ defaults: { ...options.defaults, [role]: value } })} />

          {preview.problems.length > 0 && (
            <div role="alert" className="p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-xs text-red-800 dark:text-red-200">
              <strong>À corriger avant l'import</strong>
              <ul className="list-disc pl-4 mt-1">
                {preview.problems.map((p, i) => <li key={i}>{p[0].toUpperCase() + p.slice(1)}</li>)}
                {preview.problems_count > preview.problems.length && <li>et {preview.problems_count - preview.problems.length} autre(s).</li>}
              </ul>
            </div>
          )}
          {preview.warnings.length > 0 && (
            <ul className="p-3 pl-7 list-disc rounded-xl bg-amber-50 dark:bg-amber-500/10 border border-amber-300 text-xs text-amber-900 dark:text-amber-200">
              {preview.warnings.map((w, i) => <li key={i}>{w}</li>)}
            </ul>
          )}

          {preview.rows.length > 0 && (
            <div className={box}>
              <p>
                <strong>{preview.count} {noun[preview.count > 1 ? 1 : 0]}</strong>, total {fmtEur(preview.total)}
                {preview.duplicates > 0 && ` · ${preview.duplicates} déjà importée${preview.duplicates > 1 ? 's' : ''}, qui ne sera${preview.duplicates > 1 ? 'ont' : ''} pas reprise${preview.duplicates > 1 ? 's' : ''}`}
              </p>
              <div className="overflow-x-auto mt-2">
                <table className="w-full text-[11px]">
                  <thead className="text-left text-[#5c7361] dark:text-slate-400">
                    <tr>
                      <th className="py-1 pr-3">Ligne</th>
                      {preview.table.map((c) => <th key={c.role} className="py-1 pr-3">{c.name}</th>)}
                      <th className="py-1" />
                    </tr>
                  </thead>
                  <tbody>
                    {preview.rows.map((r) => (
                      <tr key={r.line} className={`border-t border-[#e3ecd9] dark:border-forest-700 ${r.duplicate ? 'opacity-60' : ''}`}>
                        <td className="py-1 pr-3 num">{r.line}</td>
                        {preview.table.map((c) => (
                          <td key={c.role} className="py-1 pr-3 num">
                            {r.added.includes(c.role) ? (
                              <span title="Valeur par défaut" className="px-1 rounded bg-amber-100 dark:bg-amber-500/20 italic">{cell(r.values[c.role] ?? '') || 'à indiquer'}</span>
                            ) : (
                              cell(r.values[c.role] ?? '')
                            )}
                          </td>
                        ))}
                        <td className="py-1 whitespace-nowrap">{r.duplicate && 'déjà importée'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {preview.count > preview.rows.length && <p className="mt-1">Et {preview.count - preview.rows.length} autres lignes.</p>}
            </div>
          )}

          <button
            type="button"
            onClick={run}
            onClickCapture={ignoreSecondClick}
            disabled={busy !== '' || preview.problems_count > 0 || fresh === 0}
            className="w-full inline-flex items-center justify-center gap-1.5 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-45"
          >
            {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
            Importer {fresh} {noun[fresh > 1 ? 1 : 0]}
          </button>
        </div>
      )}
    </section>
  )
}
