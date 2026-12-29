import { FiscalYear } from '../types'

/** Date locale au format AAAA-MM-JJ. */
export function todayIso(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** Exercice à ouvrir par défaut : celui qui contient la date du jour s'il est ouvert, sinon le plus récent. */
export function defaultFiscalYear(years: FiscalYear[]): FiscalYear | null {
  const today = todayIso()
  const sorted = [...years].sort((a, b) => b.start_date.localeCompare(a.start_date))
  return sorted.find((f) => !f.is_closed && f.start_date <= today && today <= f.end_date) || sorted[0] || null
}

/** Date du jour, ramenée dans l'exercice. */
export function dateWithin(fy: FiscalYear, day = todayIso()): string {
  if (day < fy.start_date) return fy.start_date
  return day > fy.end_date ? fy.end_date : day
}

export function addDays(iso: string, days: number): string {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10)
}

/** Douze mois qui suivent une date de clôture. */
export function nextPeriod(endDate: string): { start: string; end: string } {
  const start = addDays(endDate, 1)
  const [y, m, d] = start.split('-').map(Number)
  return { start, end: new Date(Date.UTC(y + 1, m - 1, d - 1)).toISOString().slice(0, 10) }
}

export interface TvaPeriod {
  code: string
  label: string
}

const MONTHS = ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.']

/** Mois et trimestres civils d'un exercice, dans l'ordre, même s'il est décalé. */
export function tvaPeriods(fy: FiscalYear): TvaPeriod[] {
  const months: TvaPeriod[] = []
  const quarters = new Map<string, TvaPeriod>()
  let [y, m] = fy.start_date.split('-').map(Number)
  const [endY, endM] = fy.end_date.split('-').map(Number)
  while (y < endY || (y === endY && m <= endM)) {
    months.push({ code: `${y}-${String(m).padStart(2, '0')}`, label: `${MONTHS[m - 1]} ${y}` })
    const q = Math.ceil(m / 3)
    // Un trimestre touché deux fois (exercice de février à janvier) porte son année la seconde fois
    if (!quarters.has(`${y}-T${q}`)) {
      const seen = [...quarters.values()].some((p) => p.code === `T${q}`)
      quarters.set(`${y}-T${q}`, { code: seen ? `${y}-T${q}` : `T${q}`, label: `Trimestre ${q} (${y})` })
    }
    m += 1
    if (m > 12) {
      m = 1
      y += 1
    }
  }
  return [...months, ...quarters.values(), { code: 'ANNUEL', label: 'Exercice entier' }]
}

/** Code de la liste pour une période renvoyée par le serveur (M03 devient 2025-03). */
export function tvaPeriodCode(code: string, fy: FiscalYear): string {
  if (!/^M\d\d$/.test(code)) return code
  return tvaPeriods(fy).find((p) => p.code.endsWith(`-${code.slice(1)}`))?.code || code
}
