// Un export garde ses colonnes d'une fois à l'autre : celles indiquées à la main sont retenues sur ce poste
export interface RememberedColumns {
  header_row?: number
  columns?: Record<string, number>
  cuts?: number[]
  cents?: boolean
}

/** Forme d'un fichier aux colonnes inconnues, plutôt que son contenu qui change à chaque export. */
export const fileShape = (p: { sample: string[][]; raw_lines: string[] }) =>
  [...p.sample.map((r) => r.length), 'x', ...p.raw_lines.map((l) => l.length)].join('-')

const read = (key: string): Record<string, RememberedColumns> => {
  try {
    return JSON.parse(localStorage.getItem(key) || '{}') || {}
  } catch {
    return {}
  }
}

export const recallColumns = (key: string, shape: string): RememberedColumns | undefined => (shape ? read(key)[shape] : undefined)

export const rememberColumns = (key: string, shape: string, columns: RememberedColumns) => {
  try {
    localStorage.setItem(key, JSON.stringify({ ...read(key), [shape]: columns }))
  } catch {
    // stockage indisponible : les colonnes seront à indiquer de nouveau
  }
}
