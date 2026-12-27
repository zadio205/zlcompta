import React from 'react'
import type { AddedValue } from '../../types'
import { field } from './styles'

const CHOICES: Record<string, string> = { LINEAIRE: 'Linéaire', DEGRESSIF: 'Dégressif', DEROGATOIRE: 'Dérogatoire', NON_AMORTISSABLE: 'Non amortissable' }

interface Props {
  values: AddedValue[]
  min?: string
  max?: string
  onChange: (role: string, value: string) => void
}

/** Colonnes que le fichier n'a pas, ou pas partout : la valeur mise à la place se voit et se change avant l'import. */
export const AddedValues: React.FC<Props> = ({ values, min, max, onChange }) => {
  if (values.length === 0) return null
  return (
    <section aria-label="Colonnes ajoutées par défaut" className="p-3.5 rounded-xl bg-amber-50 dark:bg-amber-500/10 border border-amber-300 text-xs">
      <h3 className="font-bold">Colonnes ajoutées par défaut</h3>
      <p className="mt-0.5">Le fichier ne donne pas ces informations. Vérifiez les valeurs mises à la place.</p>
      <div className="mt-2.5 grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {values.map((v) => (
          <label key={v.role} className="block">
            <span className="block">
              <strong>{v.name}</strong> · {v.absent ? 'colonne absente' : `vide sur ${v.lines} ligne${v.lines > 1 ? 's' : ''}`}
            </span>
            {v.kind === 'info' ? (
              <span className="block py-1.5">{v.value}</span>
            ) : v.kind === 'choice' ? (
              <select aria-label={`${v.name} par défaut`} className={`${field} mt-1 w-full`} value={v.value} onChange={(e) => onChange(v.role, e.target.value)}>
                {(v.choices || []).map((c) => (
                  <option key={c} value={c}>{CHOICES[c] || c}</option>
                ))}
              </select>
            ) : (
              <input
                key={v.value}
                aria-label={`${v.name} par défaut`}
                type={v.kind}
                min={v.kind === 'date' ? min : 1}
                max={v.kind === 'date' ? max : undefined}
                aria-invalid={(v.kind === 'date' && !v.value) || undefined}
                placeholder={v.kind === 'number' ? 'Selon le compte' : undefined}
                className={`${field} mt-1 w-full`}
                defaultValue={v.value}
                onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
                onBlur={(e) => e.target.value.trim() !== v.value && onChange(v.role, e.target.value.trim())}
              />
            )}
            {v.note && <span className="block mt-1 text-[11px]">{v.note}</span>}
          </label>
        ))}
      </div>
    </section>
  )
}
