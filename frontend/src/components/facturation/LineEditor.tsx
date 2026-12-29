import React from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { fmtEur } from '../../api/client'
import type { CatalogItem } from '../../api/entreprise'
import { draftTotals, emptyLine, lineCents, LineDraft, SALE_ACCOUNTS } from '../../utils/invoiceLines'
import { formatTvaRate, FRENCH_TVA_RATES } from '../../utils/tvaRates'

const field = 'w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs'

interface Props {
  lines: LineDraft[]
  onChange: (lines: LineDraft[]) => void
  defaultRate: number
  /** Une facture d'achat n'a pas de compte de vente. */
  withAccounts?: boolean
  /** Articles proposés ; sans catalogue, la liste n'apparaît pas. */
  catalogue?: CatalogItem[]
}

/** Lignes d'un devis, d'une facture ou d'un abonnement, avec le total de chaque taux de TVA. */
export const LineEditor: React.FC<Props> = ({ lines, onChange, defaultRate, withAccounts = true, catalogue = [] }) => {
  const set = (index: number, patch: Partial<LineDraft>) => onChange(lines.map((l, i) => (i === index ? { ...l, ...patch } : l)))
  const totals = draftTotals(lines)
  const addItem = (id: number) => {
    const item = catalogue.find((i) => i.id === id)
    if (!item) return
    const line = { description: item.designation, quantity: '1', unit_price: String(item.price_ht).replace('.', ','), tva_rate: String(item.tva_rate), account_num: item.account_num }
    // Une dernière ligne encore vide est remplie plutôt que laissée devant
    const last = lines[lines.length - 1]
    onChange([...(last && !last.description && !last.unit_price ? lines.slice(0, -1) : lines), line])
  }

  return (
    <div className="space-y-2.5 text-xs">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px]">
          <thead>
            <tr className="text-left text-[11px] text-[#5c7361]">
              <th className="font-semibold pb-1 pr-2">Désignation</th>
              <th className="font-semibold pb-1 pr-2 w-20">Quantité</th>
              <th className="font-semibold pb-1 pr-2 w-28">Prix unitaire HT</th>
              <th className="font-semibold pb-1 pr-2 w-24">TVA</th>
              {withAccounts && <th className="font-semibold pb-1 pr-2 w-40">Compte</th>}
              <th className="font-semibold pb-1 pr-2 w-28 text-right">Total HT</th>
              <th className="w-8" />
            </tr>
          </thead>
          <tbody>
            {lines.map((l, i) => (
              <tr key={i}>
                <td className="pb-1.5 pr-2">
                  <input required maxLength={500} aria-label={`Désignation, ligne ${i + 1}`} value={l.description} onChange={(e) => set(i, { description: e.target.value })} className={field} />
                </td>
                <td className="pb-1.5 pr-2">
                  <input required inputMode="decimal" aria-label={`Quantité, ligne ${i + 1}`} value={l.quantity} onChange={(e) => set(i, { quantity: e.target.value })} className={`${field} num text-right`} />
                </td>
                <td className="pb-1.5 pr-2">
                  <input required inputMode="decimal" aria-label={`Prix unitaire HT, ligne ${i + 1}`} value={l.unit_price} onChange={(e) => set(i, { unit_price: e.target.value })} className={`${field} num text-right`} />
                </td>
                <td className="pb-1.5 pr-2">
                  <select aria-label={`TVA, ligne ${i + 1}`} value={l.tva_rate} onChange={(e) => set(i, { tva_rate: e.target.value })} className={`${field} num`}>
                    {FRENCH_TVA_RATES.map((r) => (
                      <option key={r.value} value={String(r.value)}>
                        {r.shortLabel}
                      </option>
                    ))}
                  </select>
                </td>
                {withAccounts && (
                  <td className="pb-1.5 pr-2">
                    <select aria-label={`Compte, ligne ${i + 1}`} value={l.account_num} onChange={(e) => set(i, { account_num: e.target.value })} className={field}>
                      {SALE_ACCOUNTS.map((a) => (
                        <option key={a.value} value={a.value}>
                          {a.label}
                        </option>
                      ))}
                      {!SALE_ACCOUNTS.some((a) => a.value === l.account_num) && <option value={l.account_num}>{l.account_num}</option>}
                    </select>
                  </td>
                )}
                <td className="pb-1.5 pr-2 text-right num font-semibold whitespace-nowrap">{fmtEur(lineCents(l) / 100)}</td>
                <td className="pb-1.5 text-right">
                  {lines.length > 1 && (
                    <button type="button" aria-label={`Retirer la ligne ${i + 1}`} onClick={() => onChange(lines.filter((_, j) => j !== i))} className="p-1.5 rounded-lg text-[#7a8f7e] hover:text-red-700 hover:bg-red-50 cursor-pointer">
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <button type="button" onClick={() => onChange([...lines, emptyLine(defaultRate)])} className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 font-semibold cursor-pointer">
            <Plus className="w-3.5 h-3.5" /> Ajouter une ligne
          </button>
          {catalogue.length > 0 && (
            <select aria-label="Ajouter depuis le catalogue" value="" onChange={(e) => addItem(Number(e.target.value))} className={`${field} mt-1.5 sm:max-w-xs`}>
              <option value="">Ajouter depuis le catalogue…</option>
              {catalogue.map((i) => <option key={i.id} value={i.id}>{`${i.designation} — ${fmtEur(i.price_ht)}`}</option>)}
            </select>
          )}
          <p className="text-[11px] text-[#5c7361]">Pour une remise, ajoutez une ligne avec un prix négatif.</p>
        </div>
        <dl className="grid grid-cols-[auto_auto] gap-x-6 gap-y-0.5 text-right num">
          <dt className="text-[#5c7361]">Total HT</dt>
          <dd>{fmtEur(totals.ht)}</dd>
          {totals.rates.map((r) => (
            <React.Fragment key={r.rate}>
              <dt className="text-[#5c7361]">
                TVA {formatTvaRate(r.rate)} sur {fmtEur(r.base)}
              </dt>
              <dd>{fmtEur(r.tva)}</dd>
            </React.Fragment>
          ))}
          <dt className="font-bold">Total TTC</dt>
          <dd className="font-bold">{fmtEur(totals.ttc)}</dd>
        </dl>
      </div>
    </div>
  )
}
