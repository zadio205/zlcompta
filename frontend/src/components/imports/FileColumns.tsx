import React from 'react'
import type { RememberedColumns } from '../../utils/columnMemory'
import { field } from './styles'

/** Règle graduée : 1, 11, 21… au-dessus du caractère de ce rang. */
const ruler = (length: number) => Array.from({ length: Math.ceil(length / 10) }, (_, i) => String(i * 10 + 1).padEnd(10, '·')).join('')

interface Props {
  fields: [string, string][]
  preview: { header_row: number; columns: Record<string, number>; cuts: number[]; raw_lines: string[]; sample: string[][] }
  cents: boolean
  onChange: (patch: RememberedColumns) => void
}

/** Colonnes d'un fichier texte ou Excel, à désigner ou à corriger. */
export const FileColumns: React.FC<Props> = ({ fields, preview, cents, onChange }) => {
  const width = Math.max(0, ...preview.sample.map((r) => r.length))
  const columnName = (i: number) => (preview.header_row >= 0 && preview.sample[0]?.[i]) || `Colonne ${i + 1}`
  const setColumn = (role: string, value: string) => {
    const columns = { ...preview.columns }
    if (value === '') delete columns[role]
    else columns[role] = Number(value)
    onChange({ columns, header_row: preview.header_row })
  }
  return (
    <>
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
                if (cuts.length && cuts.join() !== preview.cuts.join()) onChange({ cuts, columns: undefined, header_row: undefined })
              }}
            />
          </label>
          <pre className="overflow-x-auto rounded-lg border border-[#e3ecd9] dark:border-forest-700 bg-white dark:bg-forest-900 p-2 text-[11px] num">
            {[ruler(Math.max(...preview.raw_lines.map((l) => l.length))), ...preview.raw_lines].join('\n')}
          </pre>
        </div>
      )}
      <label className="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" className="accent-pistache-600" checked={cents} onChange={(e) => onChange({ cents: e.target.checked })} />
        Montants écrits en centimes, sans virgule
      </label>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
        {fields.map(([role, name]) => (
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
            onChange={(e) => onChange({ header_row: Math.max(0, Number(e.target.value) || 0) - 1, columns: preview.columns })}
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
    </>
  )
}
