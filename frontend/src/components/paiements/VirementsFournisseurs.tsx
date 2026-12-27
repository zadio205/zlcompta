import React, { useEffect, useState } from 'react'
import { AlertTriangle, Download, Pencil } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import type { Company, Payable, PaymentsOverview } from '../../types'
import { card, errorBox, frDay, input, isoDay, label, primary, secondary } from '../temps/common'

const keyOf = (p: Payable) => `${p.entry_id}|${p.account_num}|${p.supplier_code}`
const day = (iso: string) => frDay(iso, { day: '2-digit', month: '2-digit', year: 'numeric' })
const spaced = (iban: string) => iban.replace(/(.{4})(?=.)/g, '$1 ')
const toCents = (text: string) => {
  const value = text.replace(/[\s\u202f\u00a0€]/g, '').replace(',', '.')
  return /^\d+(\.\d{1,2})?$/.test(value) ? Math.round(Number(value) * 100) : NaN
}
const asText = (amount: number) => amount.toFixed(2).replace('.', ',')
const plural = (n: number, word: string) => `${n} ${word}${n > 1 ? 's' : ''}`
const STATES = { EN_COURS: 'À rapprocher', REGLE: 'Réglé et lettré', ANNULE: 'Annulé', SANS_ECRITURE: 'Écriture supprimée ou corrigée' }

export const VirementsFournisseurs: React.FC<{ company: Company }> = ({ company }) => {
  const [data, setData] = useState<PaymentsOverview | null>(null)
  const [amounts, setAmounts] = useState<Record<string, string>>({}) // factures cochées, avec le montant à payer
  const [account, setAccount] = useState('')
  const [date, setDate] = useState('')
  const [format, setFormat] = useState('pain.001.001.09')
  const [checked, setChecked] = useState(false)
  const [editing, setEditing] = useState<{ key: string; iban: string; bic: string } | null>(null)
  const [error, setError] = useState('')
  const [done, setDone] = useState('')
  const [busy, setBusy] = useState(false)

  const show = (res: PaymentsOverview) => {
    setData(res)
    setAccount((a) => (res.accounts.some((x) => x.iban === a) ? a : res.accounts[0]?.iban || ''))
    const payable = new Set(res.payables.filter((p) => !p.blocked).map(keyOf))
    setAmounts((old) => Object.fromEntries(Object.entries(old).filter(([k]) => payable.has(k))))
    setChecked(false)
  }
  useEffect(() => {
    let current = true
    api
      .getPayments(company.id)
      .then((res) => {
        if (!current) return
        show(res)
        setDate(res.execution_date)
      })
      .catch((e) => current && setError(e.message))
    return () => {
      current = false
    }
  }, [company.id])

  /** Un seul envoi à la fois : deux clics ne font pas deux fichiers. */
  const run = async (action: () => Promise<void>) => {
    if (busy) return
    setBusy(true)
    setError('')
    setDone('')
    try {
      await action()
    } catch (e: any) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  if (!data) return error ? <p role="alert" className={errorBox}>{error}</p> : <p className="text-sm text-[#5c7361]">Chargement des factures à payer…</p>

  const chosen = data.payables.filter((p) => keyOf(p) in amounts)
  const wrong = chosen.filter((p) => {
    const cents = toCents(amounts[keyOf(p)])
    return !(cents > 0 && cents <= Math.round(p.remaining * 100))
  })
  const total = chosen.reduce((sum, p) => sum + (toCents(amounts[keyOf(p)]) || 0), 0) / 100
  const toCheck = chosen.filter((p) => p.iban_check || p.warnings.length)
  const today = isoDay(new Date())
  const due = data.payables.filter((p) => !p.blocked && !p.warnings.length && p.due_date <= (date || today))

  const toggle = (p: Payable) => {
    const next = { ...amounts }
    if (keyOf(p) in next) delete next[keyOf(p)]
    else next[keyOf(p)] = asText(p.remaining)
    setAmounts(next)
    setChecked(false)
  }

  const generate = () =>
    run(async () => {
      const res = await api.createPaymentBatch(company.id, {
        debtor_iban: account,
        execution_date: date,
        file_format: format,
        confirmed: checked,
        items: chosen.map((p) => ({
          entry_id: p.entry_id,
          account_num: p.account_num,
          supplier_code: p.supplier_code,
          iban: p.iban,
          amount: toCents(amounts[keyOf(p)]) / 100,
        })),
      })
      show(await api.getPayments(company.id))
      setDone(`Fichier prêt : ${plural(res.count, 'virement')}, ${fmtEur(res.total)}. Déposez-le sur le site de votre banque et vérifiez-y ce total avant de signer.`)
      await api.downloadPaymentFile(company.id, res.id)
    })

  const saveIban = (p: Payable) =>
    run(async () => {
      if (!editing) return
      show(await api.saveSupplierIban(company.id, { code: p.supplier_code, name: p.supplier_name, iban: editing.iban, bic: editing.bic }))
      setEditing(null)
    })

  const cancel = (batchId: number, question: string, orderId?: number) => {
    if (window.confirm(question)) run(async () => show(await api.cancelPayments(company.id, batchId, orderId)))
  }

  return (
    <div className="space-y-4 text-xs text-[#14291a] dark:text-slate-100">
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {done && (
        <p role="status" className="p-3 rounded-xl bg-pistache-50 dark:bg-forest-800 border border-pistache-300 font-semibold text-pistache-900 dark:text-pistache-300">
          {done}
        </p>
      )}

      <section className={`${card} p-4 space-y-4`}>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div>
            <label htmlFor="vir-compte" className={label}>Compte à débiter</label>
            <select id="vir-compte" className={input} value={account} onChange={(e) => setAccount(e.target.value)} disabled={!data.accounts.length}>
              {!data.accounts.length && <option value="">Aucun IBAN utilisable</option>}
              {data.accounts.map((a) => (
                <option key={a.iban} value={a.iban}>
                  {a.label} · {spaced(a.iban)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="vir-date" className={label}>Date d'exécution</label>
            <input id="vir-date" type="date" className={input} min={today} value={date} onChange={(e) => setDate(e.target.value)} />
          </div>
          <div>
            <label htmlFor="vir-format" className={label}>Format du fichier</label>
            <select id="vir-format" className={input} value={format} onChange={(e) => setFormat(e.target.value)}>
              <option value="pain.001.001.09">pain.001.001.09 (recommandé)</option>
              <option value="pain.001.001.03">pain.001.001.03 (ancienne version)</option>
            </select>
          </div>
        </div>
        {!data.accounts.length && (
          <p className="text-amber-800 dark:text-amber-300">
            Renseignez l'IBAN du dossier dans la fiche client ou dans Banque.{' '}
            {data.unusable_accounts.join(' ; ')}
          </p>
        )}
      </section>

      <section className={`${card} overflow-hidden`}>
        <div className="flex flex-wrap items-center gap-2 px-4 py-3 border-b border-[#e6ece0] dark:border-forest-800">
          <h2 className="text-sm font-bold mr-auto">Factures à payer</h2>
          <button
            type="button"
            className={secondary}
            disabled={!due.length}
            title="Sans les factures qui demandent une vérification"
            onClick={() => {
              setAmounts({ ...Object.fromEntries(due.map((p) => [keyOf(p), asText(p.remaining)])), ...amounts })
              setChecked(false)
            }}
          >
            Cocher les factures échues ({due.length})
          </button>
          <button type="button" className={secondary} disabled={!chosen.length} onClick={() => setAmounts({})}>
            Tout décocher
          </button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="bg-[#f6f9f2] dark:bg-forest-800 text-[#5c7361] dark:text-slate-400 text-left">
                <th className="pl-4 py-2 w-8"><span className="sr-only">Payer</span></th>
                <th className="px-3 py-2">Fournisseur</th>
                <th className="px-3 py-2">Facture</th>
                <th className="px-3 py-2">Échéance</th>
                <th className="px-3 py-2 text-right">Reste dû</th>
                <th className="px-4 py-2 text-right">À payer</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {!data.payables.length && (
                <tr><td colSpan={6} className="px-4 py-6 text-center text-[#5c7361]">Aucune facture fournisseur non lettrée.</td></tr>
              )}
              {data.payables.map((p) => {
                const key = keyOf(p)
                const on = key in amounts
                const name = `${p.supplier_name}, ${p.piece_ref}`
                return (
                  <tr key={key} className="align-top">
                    <td className="pl-4 py-2.5">
                      <input type="checkbox" aria-label={`Payer ${name}`} checked={on} disabled={!!p.blocked} onChange={() => toggle(p)} />
                    </td>
                    <td className="px-3 py-2.5 max-w-sm">
                      <div className="font-semibold">{p.supplier_name}</div>
                      {editing?.key === key ? (
                        <form
                          className="mt-1.5 flex flex-wrap gap-1.5"
                          onSubmit={(e) => {
                            e.preventDefault()
                            saveIban(p)
                          }}
                        >
                          <input autoFocus required aria-label="IBAN" placeholder="IBAN" className={`${input} font-mono sm:max-w-[270px]`} value={editing.iban} onChange={(e) => setEditing({ ...editing, iban: e.target.value })} />
                          <input aria-label="BIC" placeholder="BIC (facultatif)" className={`${input} font-mono sm:max-w-[140px]`} value={editing.bic} onChange={(e) => setEditing({ ...editing, bic: e.target.value })} />
                          <button type="submit" className={primary} disabled={busy}>Enregistrer</button>
                          <button type="button" className={secondary} onClick={() => setEditing(null)}>Annuler</button>
                        </form>
                      ) : (
                        p.supplier_code && (
                          <button
                            type="button"
                            className="mt-0.5 inline-flex items-center gap-1 whitespace-nowrap font-mono text-[11px] text-[#5c7361] dark:text-slate-400 hover:underline cursor-pointer"
                            aria-label={`Modifier l'IBAN de ${p.supplier_name}`}
                            onClick={() => setEditing({ key, iban: spaced(p.iban), bic: p.bic })}
                          >
                            {p.iban ? spaced(p.iban) : 'Ajouter un IBAN'} <Pencil className="w-3 h-3" />
                          </button>
                        )
                      )}
                      {p.blocked && <div className="mt-0.5 text-[#5c7361] dark:text-slate-400">{p.blocked}</div>}
                      {!p.blocked &&
                        [...(p.iban_check === 'CHANGE' ? ["L'IBAN a changé depuis le dernier virement"] : []), ...p.warnings].map((w) => (
                          <div key={w} className="mt-0.5 flex gap-1 text-amber-800 dark:text-amber-300">
                            <AlertTriangle className="w-3 h-3 mt-0.5 shrink-0" /> {w}
                          </div>
                        ))}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="font-mono">{p.piece_ref}</div>
                      <div className="text-[#5c7361] dark:text-slate-400">{day(p.invoice_date)}</div>
                    </td>
                    <td className={`px-3 py-2.5 whitespace-nowrap ${p.due_date < today ? 'font-semibold text-red-700 dark:text-red-300' : ''}`}>{day(p.due_date)}</td>
                    <td className="px-3 py-2.5 text-right font-mono whitespace-nowrap">
                      {fmtEur(p.remaining)}
                      {p.in_transfer > 0 && <div className="text-[11px] text-[#5c7361] dark:text-slate-400">{fmtEur(p.in_transfer)} en virement</div>}
                    </td>
                    <td className="px-4 py-2 text-right">
                      {on && (
                        <input
                          inputMode="decimal"
                          aria-label={`Montant à payer, ${name}`}
                          aria-invalid={wrong.includes(p)}
                          className={`${input} max-w-[110px] text-right font-mono ${wrong.includes(p) ? 'border-red-500!' : ''}`}
                          value={amounts[key]}
                          onChange={(e) => setAmounts({ ...amounts, [key]: e.target.value })}
                        />
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>

        <div className="px-4 py-3 border-t border-[#e6ece0] dark:border-forest-800 space-y-3">
          {wrong.length > 0 && <p role="alert" className="text-red-700 dark:text-red-300">Un montant à payer est vide, illisible ou supérieur au reste dû.</p>}
          {toCheck.length > 0 && (
            <label className="flex items-start gap-2 cursor-pointer">
              <input type="checkbox" className="mt-0.5" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
              <span>
                J'ai vérifié les points signalés et confirmé, par un contact déjà connu, les IBAN nouveaux ou modifiés :{' '}
                {[...new Set(toCheck.map((p) => p.supplier_name))].join(', ')}.
              </span>
            </label>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <span className="mr-auto text-sm">
              {plural(chosen.length, 'virement')} · <strong className="font-mono">{fmtEur(total)}</strong>
            </span>
            <button type="button" className={primary} disabled={busy || !chosen.length || !account || !date || wrong.length > 0 || (toCheck.length > 0 && !checked)} onClick={generate}>
              <Download className="w-3.5 h-3.5" /> Générer le fichier
            </button>
          </div>
          <p className="text-[#5c7361] dark:text-slate-400">
            ZLCompta n'envoie aucun paiement et ne passe aucune écriture : le règlement se comptabilise avec le relevé bancaire.
          </p>
        </div>
      </section>

      {data.batches.length > 0 && (
        <section className={`${card} p-4 space-y-2`}>
          <h2 className="text-sm font-bold">Fichiers générés</h2>
          {data.batches.map((b) => {
            const active = b.orders.filter((o) => o.state !== 'ANNULE')
            return (
              <details key={b.id} className="rounded-xl border border-[#e6ece0] dark:border-forest-800 px-3 py-2">
                <summary className="cursor-pointer">
                  <strong>{day(b.execution_date)}</strong> · {plural(b.orders.length, 'virement')} · <span className="font-mono">{fmtEur(b.total)}</span>
                  {b.cancelled ? ' · Annulé' : active.length < b.orders.length ? ' · Annulé en partie' : active.every((o) => o.state === 'REGLE') ? ' · Réglé et lettré' : ''}
                </summary>
                <p className="mt-2 text-[#5c7361] dark:text-slate-400">
                  Référence <span className="font-mono">{b.message_id}</span>, compte {spaced(b.debtor_iban)}
                  {b.created_by && `, préparé par ${b.created_by}`}.
                </p>
                <ul className="mt-2 divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {b.orders.map((o) => (
                    <li key={o.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-1.5">
                      <span className="mr-auto">{o.supplier_name} · <span className="font-mono">{o.piece_ref}</span></span>
                      <span className="font-mono">{fmtEur(o.amount)}</span>
                      <span className="text-[#5c7361] dark:text-slate-400">{STATES[o.state]}</span>
                      {(o.state === 'EN_COURS' || o.state === 'SANS_ECRITURE') && b.orders.length > 1 && (
                        <button type="button" className="underline cursor-pointer" disabled={busy} onClick={() => cancel(b.id, `La banque n'a pas exécuté le virement à ${o.supplier_name} ? La facture redeviendra à payer.`, o.id)}>
                          Refusé par la banque
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
                {!b.cancelled && (
                  <div className="flex flex-wrap gap-2 mt-2">
                    {active.length === b.orders.length && (
                      <button type="button" className={secondary} disabled={busy} onClick={() => run(() => api.downloadPaymentFile(company.id, b.id))}>
                        <Download className="w-3.5 h-3.5" /> Télécharger
                      </button>
                    )}
                    {active.some((o) => o.state !== 'REGLE') && (
                      <button type="button" className={secondary} disabled={busy} onClick={() => cancel(b.id, 'Ce fichier n’a pas été exécuté par la banque ? Ses factures redeviendront à payer.')}>
                        Annuler le fichier
                      </button>
                    )}
                  </div>
                )}
              </details>
            )
          })}
        </section>
      )}
    </div>
  )
}
