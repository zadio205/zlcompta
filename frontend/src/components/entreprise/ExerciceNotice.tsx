import React from 'react'
import { CalendarClock } from 'lucide-react'
import { api } from '../../api/client'
import { Company } from '../../types'
import { addDays, nextPeriod, todayIso } from '../../utils/fiscalYear'
import { frDate, secondary, useAction } from './ui'

/** Sans Exercice ouvert à la date du jour, ni devis ni facture : l'entreprise l'ouvre ici, sans passer par le menu du cabinet. */
export const ExerciceNotice: React.FC<{ company: Company; onOpened: () => void }> = ({ company, onOpened }) => {
  const { busy, run, notices } = useAction()
  const last = [...company.fiscal_years].sort((a, b) => b.end_date.localeCompare(a.end_date))[0]
  if (!last || last.end_date > addDays(todayIso(), 15)) return null
  const { start, end } = nextPeriod(last.end_date)
  const year = Number(end.slice(0, 4))
  const ended = last.end_date < todayIso()
  const open = () =>
    run(async () => {
      await api.createFiscalYear(company.id, { label: `Exercice ${year}`, millesime: year, start_date: start, end_date: end })
      onOpened()
    })
  return (
    <div className="mb-4 space-y-2 text-xs">
      <div className="p-3 rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-2">
          <CalendarClock className="w-4 h-4 text-amber-700 dark:text-amber-300 shrink-0" />
          {ended ? `L’exercice s’est terminé le ${frDate(last.end_date)}. Ouvrez le suivant pour faire des devis et des factures.` : `L’exercice se termine le ${frDate(last.end_date)}. Ouvrez le suivant pour continuer à facturer ensuite.`}
        </span>
        <button type="button" disabled={busy} onClick={open} className={secondary}>Ouvrir l’exercice {year}</button>
      </div>
      {notices}
    </div>
  )
}
