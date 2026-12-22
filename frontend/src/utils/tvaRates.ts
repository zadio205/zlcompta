export interface TvaRateOption {
  value: number
  shortLabel: string
  label: string
  zone: 'METROPOLE' | 'DOM' | 'CORSE' | 'EXONERE'
}

export const FRENCH_TVA_RATES: TvaRateOption[] = [
  { value: 20, shortLabel: '20 %', label: '20 % — Normal (Métropole)', zone: 'METROPOLE' },
  { value: 13, shortLabel: '13 %', label: '13 % — Corse (produits pétroliers)', zone: 'CORSE' },
  { value: 10, shortLabel: '10 %', label: '10 % — Intermédiaire (Métropole / Corse)', zone: 'METROPOLE' },
  { value: 8.5, shortLabel: '8,5 %', label: '8,5 % — Normal DOM (Réunion, Guadeloupe, Martinique)', zone: 'DOM' },
  { value: 5.5, shortLabel: '5,5 %', label: '5,5 % — Réduit (Métropole)', zone: 'METROPOLE' },
  { value: 2.1, shortLabel: '2,1 %', label: '2,1 % — Réduit DOM / Particulier Métropole & Corse', zone: 'METROPOLE' },
  { value: 1.75, shortLabel: '1,75 %', label: '1,75 % — Particulier DOM', zone: 'DOM' },
  { value: 1.05, shortLabel: '1,05 %', label: '1,05 % — Super-réduit DOM', zone: 'DOM' },
  { value: 0.9, shortLabel: '0,9 %', label: '0,9 % — Super-réduit Corse', zone: 'CORSE' },
  { value: 0, shortLabel: '0 %', label: '0 % — Exonéré / Autoliquidation / Export / Franchise', zone: 'EXONERE' },
]

export function parseTvaRate(raw: string | number | null | undefined, fallback = 20): number {
  if (raw === null || raw === undefined || raw === '') return fallback
  const n = typeof raw === 'number' ? raw : parseFloat(String(raw).replace(',', '.'))
  return Number.isFinite(n) && n >= 0 ? n : fallback
}

export function formatTvaRate(rate: number | null | undefined): string {
  const n = typeof rate === 'number' && Number.isFinite(rate) ? rate : 0
  const found = FRENCH_TVA_RATES.find((r) => Math.abs(r.value - n) < 0.001)
  if (found) return found.shortLabel
  return `${String(Number(n.toFixed(2))).replace('.', ',')} %`
}

/** Taux normal de TVA du dossier : 8,5 % en Guadeloupe, Martinique et à La Réunion, aucun en Guyane, à Mayotte et en franchise. */
export function vatRateFor(company: { postal_code?: string; tva_regime?: string }): number {
  const cp = (company.postal_code || '').trim()
  if ((company.tva_regime || '').toUpperCase().startsWith('FRANCHISE') || /^97[36]/.test(cp)) return 0
  return /^97[124]/.test(cp) ? 8.5 : 20
}
