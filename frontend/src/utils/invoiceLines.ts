import { InvoiceLine } from '../types'
import { parseTvaRate } from './tvaRates'

/** Ligne en cours de saisie : les nombres restent du texte tant qu'ils ne sont pas envoyés. */
export interface LineDraft {
  description: string
  quantity: string
  unit_price: string
  tva_rate: string
  account_num: string
}

export const SALE_ACCOUNTS = [
  { value: '', label: '706 Prestations' },
  { value: '707000', label: '707 Marchandises' },
  { value: '701000', label: '701 Produits finis' },
  { value: '704000', label: '704 Travaux' },
  { value: '708500', label: '7085 Ports et frais' },
]

export const emptyLine = (rate: number): LineDraft => ({ description: '', quantity: '1', unit_price: '', tva_rate: String(rate), account_num: '' })

const decimal = (raw: string) => {
  const n = parseFloat(raw.replace(/\s/g, '').replace(',', '.'))
  return Number.isFinite(n) ? n : 0
}

/** Arrondi au centime, demi-centime vers le haut comme sur le serveur. */
const cents = (value: number) => Math.sign(value) * Math.round(Math.abs(value) * 100 + 1e-6)

export const lineCents = (l: LineDraft) => cents(decimal(l.quantity) * decimal(l.unit_price))

export const toLines = (drafts: LineDraft[]): InvoiceLine[] =>
  drafts.map((l) => ({
    description: l.description.trim(),
    quantity: decimal(l.quantity),
    unit_price: decimal(l.unit_price),
    tva_rate: parseTvaRate(l.tva_rate, 20),
    account_num: l.account_num,
  }))

export const toDrafts = (lines: InvoiceLine[]): LineDraft[] =>
  lines.map((l) => ({
    description: l.description,
    quantity: String(l.quantity).replace('.', ','),
    unit_price: String(l.unit_price).replace('.', ','),
    tva_rate: String(l.tva_rate),
    account_num: l.account_num || '',
  }))

/** Totaux affichés pendant la saisie. Le serveur refait le calcul : TVA sur le total de chaque taux. */
export function draftTotals(drafts: LineDraft[]) {
  const bases = new Map<number, number>()
  for (const l of drafts) {
    const rate = parseTvaRate(l.tva_rate, 20)
    bases.set(rate, (bases.get(rate) || 0) + lineCents(l))
  }
  const rates = [...bases].sort((a, b) => b[0] - a[0]).map(([rate, base]) => ({ rate, base: base / 100, tva: cents((base / 100) * (rate / 100)) / 100 }))
  const ht = rates.reduce((s, r) => s + r.base, 0)
  const tva = rates.reduce((s, r) => s + r.tva, 0)
  return { rates, ht, tva, ttc: ht + tva }
}

export const needsExemption = (drafts: LineDraft[], regime?: string) =>
  !(regime || '').toUpperCase().startsWith('FRANCHISE') && drafts.some((l) => parseTvaRate(l.tva_rate, 20) === 0)
