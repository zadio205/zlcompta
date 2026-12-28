import React from 'react'
import type { RemovedColumn } from '../../types'
import { box } from './styles'

/** Colonnes en trop : elles ne sont pas importées, mais l'utilisateur voit lesquelles. */
export const RemovedColumns: React.FC<{ columns: RemovedColumn[] }> = ({ columns }) => {
  if (columns.length === 0) return null
  return (
    <section aria-label="Colonnes retirées" className={box}>
      <h3 className="font-bold">{columns.length > 1 ? `${columns.length} colonnes retirées` : '1 colonne retirée'}</h3>
      <p className="mt-0.5">
        ZLCompta n'en a pas besoin. Votre fichier n'est pas modifié. Si l'une d'elles est utile, choisissez-la dans Colonnes du fichier.
      </p>
      <ul className="mt-2 flex flex-wrap gap-1.5">
        {columns.map((c) => (
          <li key={c.index} className="px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950">
            <strong>{c.name}</strong> <span className="text-[#5c7361] dark:text-slate-400">ex. {c.example}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}
