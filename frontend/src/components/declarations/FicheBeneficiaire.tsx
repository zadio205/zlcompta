import React, { useEffect, useState } from 'react'
import { Search, X } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import type { Company, DirectoryCompany, ReturnIdentity, ReturnRow, ThirdPartyReturn } from '../../types'
import { card, errorBox, frDay, input, label, primary, secondary } from '../temps/common'

interface Props {
  company: Company
  data: ThirdPartyReturn
  /** Absent : bénéficiaire ajouté à la main. */
  row: ReturnRow | null
  onClose: () => void
  onSaved: (data: ThirdPartyReturn) => void
}

const EMPTY: ReturnIdentity = {
  is_person: false, last_name: '', first_names: '', company_name: '', siret: '', profession: '', address_extra: '', street_number: '', street_index: '',
  street: '', insee_code: '', postal_code: '', city: '', country_code: '', country_name: '', sex: '', birth_date: '', birth_insee_code: '', birth_place: '',
}
// Code officiel géographique de l'INSEE
const COUNTRIES: Record<string, string> = {
  '99109': 'Allemagne', '99352': 'Algérie', '99131': 'Belgique', '99401': 'Canada', '99134': 'Espagne', '99404': 'États-Unis', '99136': 'Irlande',
  '99127': 'Italie', '99137': 'Luxembourg', '99350': 'Maroc', '99138': 'Monaco', '99135': 'Pays-Bas', '99139': 'Portugal', '99132': 'Royaume-Uni',
  '99140': 'Suisse', '99351': 'Tunisie',
}
const muted = 'text-[#5c7361] dark:text-slate-400'
const title = 'text-sm font-bold text-[#14291a] dark:text-white'
const toText = (n: number) => String(n).replace('.', ',')

export const FicheBeneficiaire: React.FC<Props> = ({ company, data, row, onClose, onSaved }) => {
  const [who, setWho] = useState<ReturnIdentity>(row?.identity || EMPTY)
  const [amounts, setAmounts] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(row?.manual || {}).map(([zone, n]) => [zone, toText(n)]))
  )
  const [options, setOptions] = useState(row?.options || [])
  const [excluded, setExcluded] = useState(row?.state === 'ECARTE')
  const [note, setNote] = useState(row?.note || '')
  const [into, setInto] = useState('')
  const [found, setFound] = useState<DirectoryCompany[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const ifu = data.kind === 'IFU'

  useEffect(() => {
    const close = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [onClose])

  const run = async (work: () => Promise<ThirdPartyReturn>) => {
    setBusy(true)
    setError('')
    try {
      onSaved(await work())
    } catch (e: any) {
      setError(e.message)
      setBusy(false)
    }
  }

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    const manual: Record<string, number> = {}
    for (const [zone, text] of Object.entries(amounts)) {
      if (!text.trim()) continue
      const n = Number(text.replace(/[\s\u202f\u00a0€]/g, '').replace(',', '.'))
      if (!Number.isFinite(n) || n < 0) {
        setError(`Montant illisible : « ${text} ».`)
        return
      }
      manual[zone] = n
    }
    run(() => api.saveReturnRow(company.id, data.kind, data.year, { key: row?.key || '', identity: who, amounts: manual, options, excluded, note }))
  }

  const search = async () => {
    setBusy(true)
    setError('')
    try {
      setFound(await api.searchCompanyDirectory(who.siret || who.company_name || `${who.first_names} ${who.last_name}`))
    } catch (e: any) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const field = (name: Exclude<keyof ReturnIdentity, 'is_person'>, text: string, extra: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <div className={extra.className}>
      <label className={label} htmlFor={`fiche-${name}`}>{text}</label>
      <input id={`fiche-${name}`} {...extra} className={input} value={who[name]} onChange={(e) => setWho({ ...who, [name]: e.target.value })} />
    </div>
  )
  const abroad = who.country_code !== ''
  const named = (who.is_person ? who.last_name : who.company_name) || who.siret

  return (
    <div className="fixed inset-0 z-50 bg-black/45 flex items-start justify-center p-3 sm:p-6 overflow-y-auto" role="dialog" aria-modal="true" aria-labelledby="fiche-titre">
      <form onSubmit={save} className={`${card} w-full max-w-4xl p-5 space-y-5`}>
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 id="fiche-titre" className="text-lg font-bold text-[#14291a] dark:text-white">{row?.name || 'Nouveau bénéficiaire'}</h2>
            <p className={`text-xs ${muted}`}>{data.kind}, versements de {data.year}</p>
          </div>
          <button type="button" className={secondary} onClick={onClose} aria-label="Fermer"><X className="w-4 h-4" /></button>
        </div>

        {row && row.errors.length > 0 && (
          <ul className="p-3 rounded-xl bg-amber-50 dark:bg-amber-500/10 border border-amber-200 dark:border-amber-500/30 text-xs text-amber-900 dark:text-amber-200 space-y-1">
            {row.errors.map((e) => <li key={e}>{e}</li>)}
          </ul>
        )}

        <section className="space-y-3">
          <div className="flex flex-wrap items-center gap-4">
            <h3 className={title}>Identité et adresse</h3>
            {([[false, 'Société'], [true, 'Personne physique']] as const).map(([value, text]) => (
              <label key={text} className="flex items-center gap-1.5 text-xs cursor-pointer">
                <input type="radio" name="fiche-type" checked={who.is_person === value} onChange={() => setWho({ ...who, is_person: value })} /> {text}
              </label>
            ))}
            <button type="button" className={`${secondary} ml-auto`} disabled={busy || !named} onClick={search}>
              <Search className="w-3.5 h-3.5" /> Chercher dans l'annuaire des entreprises
            </button>
          </div>
          {found && (
            <div className="text-xs rounded-xl border border-[#dfe8d5] dark:border-forest-700 divide-y divide-[#eef3e8] dark:divide-forest-800">
              {found.length === 0 && <p className="p-3">Aucune entreprise trouvée à ce nom.</p>}
              {found.map((c) => (
                <button
                  key={c.siret}
                  type="button"
                  className="block w-full text-left p-2.5 hover:bg-[#f4f7f0] dark:hover:bg-forest-800 cursor-pointer"
                  onClick={() => {
                    setWho({ ...who, ...c.address, siret: c.siret, ...(who.is_person ? {} : { company_name: c.name }) })
                    setFound(null)
                  }}
                >
                  <strong>{c.name}</strong> {c.siret}, {c.address.postal_code} {c.address.city}{c.closed && ' (entreprise fermée)'}
                </button>
              ))}
            </div>
          )}
          <div className="grid sm:grid-cols-6 gap-3">
            {who.is_person ? (
              <>
                {field('last_name', 'Nom de naissance', { className: 'sm:col-span-2' })}
                {field('first_names', 'Prénoms', { className: 'sm:col-span-2' })}
              </>
            ) : (
              field('company_name', 'Raison sociale', { className: 'sm:col-span-4' })
            )}
            {field('siret', who.is_person && ifu ? 'SIRET (s’il y en a un)' : 'SIRET', { className: 'sm:col-span-2', inputMode: 'numeric' })}
            {field('street_number', 'N°', { inputMode: 'numeric' })}
            {field('street_index', 'Bis, ter', { maxLength: 6 })}
            {field('street', 'Voie', { className: 'sm:col-span-4' })}
            {field('address_extra', 'Complément', { className: 'sm:col-span-2' })}
            {field('postal_code', 'Code postal')}
            {field('city', 'Ville', { className: 'sm:col-span-2' })}
            {!abroad && field('insee_code', 'Code INSEE')}
            <div className="sm:col-span-2">
              <label className={label} htmlFor="fiche-pays">Pays</label>
              <select
                id="fiche-pays"
                className={input}
                value={!abroad ? '' : COUNTRIES[who.country_code] ? who.country_code : 'AUTRE'}
                onChange={(e) => {
                  const code = e.target.value === 'AUTRE' ? '99999' : e.target.value
                  setWho({ ...who, country_code: code, country_name: COUNTRIES[code] || '' })
                }}
              >
                <option value="">France</option>
                {Object.entries(COUNTRIES).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
                <option value="AUTRE">Autre pays</option>
              </select>
            </div>
            {abroad && !COUNTRIES[who.country_code] && (
              <>
                {field('country_name', 'Nom du pays', { className: 'sm:col-span-2' })}
                {field('country_code', 'Code INSEE du pays')}
              </>
            )}
            {field('profession', 'Profession', { className: 'sm:col-span-2' })}
            {who.is_person && (
              <>
                {ifu && (
                  <div>
                    <label className={label} htmlFor="fiche-sexe">Sexe</label>
                    <select id="fiche-sexe" className={input} value={who.sex} onChange={(e) => setWho({ ...who, sex: e.target.value })}>
                      <option value="">À choisir</option>
                      <option value="1">Homme</option>
                      <option value="2">Femme</option>
                    </select>
                  </div>
                )}
                {field('birth_date', 'Date de naissance', { type: 'date', className: 'sm:col-span-2' })}
                {ifu && (
                  <>
                    {field('birth_place', 'Commune de naissance', { className: 'sm:col-span-2' })}
                    {field('birth_insee_code', 'Son code INSEE')}
                  </>
                )}
              </>
            )}
          </div>
          {ifu && who.is_person && (
            <p className={`text-xs ${muted}`}>Le code INSEE de la commune n'est pas son code postal. Pour une naissance à l'étranger : le pays et son code (99…).</p>
          )}
        </section>

        <section className="space-y-3">
          <h3 className={title}>Montants</h3>
          <p className={`text-xs ${muted}`}>Laissez vide pour garder le montant calculé. Le fichier arrondit chaque montant à l'euro.</p>
          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {data.zones.map((z) => (
              <div key={z.code}>
                <label className={label} htmlFor={`zone-${z.code}`}>{z.label}{ifu && ` (${z.code})`}</label>
                <input
                  id={`zone-${z.code}`}
                  className={`${input} text-right num`}
                  inputMode="decimal"
                  placeholder={fmtEur(row?.computed[z.code] || 0)}
                  value={amounts[z.code] || ''}
                  onChange={(e) => setAmounts({ ...amounts, [z.code]: e.target.value })}
                />
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {data.options.map((o) => (
              <label key={o.code} className="flex items-center gap-1.5 text-xs cursor-pointer">
                <input
                  type="checkbox"
                  checked={options.includes(o.code)}
                  onChange={(e) => setOptions(e.target.checked ? [...options, o.code] : options.filter((c) => c !== o.code))}
                />
                {o.label}
              </label>
            ))}
          </div>
        </section>

        {row && row.payments.length > 0 && (
          <section>
            <h3 className={`${title} mb-2`}>Versements retenus</h3>
            <div className="max-h-48 overflow-y-auto">
              <table className="w-full text-xs">
                <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {row.payments.map((p, i) => (
                    <tr key={i}>
                      <td className="py-1.5 pr-3 whitespace-nowrap">{frDay(p.date, { day: '2-digit', month: '2-digit', year: 'numeric' })}</td>
                      <td className="py-1.5 pr-3 whitespace-nowrap">{p.piece_ref}</td>
                      <td className="py-1.5 pr-3 w-full">{p.label}</td>
                      <td className="py-1.5 text-right num whitespace-nowrap">{fmtEur(p.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        <section className="grid sm:grid-cols-2 gap-3 items-end">
          <div>
            <label className={label} htmlFor="fiche-note">Note</label>
            <input id="fiche-note" className={input} value={note} onChange={(e) => setNote(e.target.value)} />
          </div>
          <label className="flex items-center gap-1.5 text-xs cursor-pointer sm:pb-2">
            <input type="checkbox" checked={excluded} onChange={(e) => setExcluded(e.target.checked)} /> Ne pas déclarer ce bénéficiaire
          </label>
          {row && data.rows.length > 1 && (
            <div className="sm:col-span-2 flex flex-wrap items-end gap-2">
              <div className="flex-1 min-w-48">
                <label className={label} htmlFor="fiche-regrouper">C'est le même bénéficiaire que</label>
                <select id="fiche-regrouper" className={input} value={into} onChange={(e) => setInto(e.target.value)}>
                  <option value="">À choisir</option>
                  {data.rows.filter((r) => r.key !== row.key).map((r) => <option key={r.key} value={r.key}>{r.name}, {fmtEur(r.total)}</option>)}
                </select>
              </div>
              <button type="button" className={secondary} disabled={busy || !into} onClick={() => run(() => api.mergeReturnRows(company.id, data.kind, data.year, row.key, into))}>
                Regrouper
              </button>
            </div>
          )}
        </section>

        {error && <p role="alert" className={errorBox}>{error}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          {row?.id && (
            <button type="button" className={`${secondary} mr-auto`} disabled={busy} onClick={() => run(() => api.resetReturnRow(company.id, data.kind, data.year, row.key))}>
              Revenir au calcul
            </button>
          )}
          <button type="button" className={secondary} onClick={onClose}>Annuler</button>
          <button type="submit" className={primary} disabled={busy}>Enregistrer</button>
        </div>
      </form>
    </div>
  )
}
