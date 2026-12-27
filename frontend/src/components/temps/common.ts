export const card = 'rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800'
export const input =
  'w-full px-3 py-2 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs text-[#14291a] dark:text-white'
export const label = 'block text-[11px] font-semibold text-[#5c7361] dark:text-slate-400 mb-1'
export const primary =
  'inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 disabled:opacity-50 cursor-pointer'
export const secondary =
  'inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold border border-[#dfe8d5] dark:border-forest-700 hover:bg-[#f4f7f0] dark:hover:bg-forest-800 disabled:opacity-50 cursor-pointer'
export const errorBox =
  'p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-xs text-red-700 dark:text-red-300'

/** Date du calendrier local : toISOString() donnerait la veille le matin, à l'est de Greenwich. */
export const isoDay = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

export const addDays = (iso: string, days: number) => {
  const [y, m, d] = iso.split('-').map(Number)
  return isoDay(new Date(y, m - 1, d + days))
}

export const mondayOf = (iso: string) => {
  const [y, m, d] = iso.split('-').map(Number)
  return addDays(iso, -((new Date(y, m - 1, d).getDay() + 6) % 7))
}

export const frDay = (iso: string, options: Intl.DateTimeFormatOptions) => {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString('fr-FR', options)
}
