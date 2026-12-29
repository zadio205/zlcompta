import React, { useEffect, useState } from 'react'
import { ImagePlus, Trash2 } from 'lucide-react'
import { api } from '../../api/client'
import { crm } from '../../api/entreprise'
import { card, danger, Empty, Field, field, muted, PageTitle, primary, secondary, TextField, toNumber, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'

const FIELDS = ['name', 'legal_form', 'siren', 'siret', 'tva_intracom', 'address', 'postal_code', 'city', 'rcs_city', 'director_name', 'director_email', 'director_phone', 'iban', 'bic', 'tva_regime'] as const
type Form = Record<(typeof FIELDS)[number] | 'capital', string>

const REGIMES: Record<string, string> = {
  CA3_MENSUEL: 'TVA déclarée chaque mois', CA3_TRIMESTRIEL: 'TVA déclarée chaque trimestre', CA12: 'TVA déclarée une fois par an (chaque trimestre dès 2027)', FRANCHISE: 'Franchise : TVA non facturée',
}

/** Enregistré dès qu'il est choisi, sans attendre le bouton de la fiche. */
const LogoSection: React.FC<{ company: Company }> = ({ company }) => {
  const [url, setUrl] = useState<string | null>(null)
  const { busy, run, notices, setError } = useAction()
  const load = () => crm.logo(company.id).then((blob) => setUrl(blob && URL.createObjectURL(blob)))
  useEffect(() => { load().catch((e) => setError(e.message)) }, [company.id])
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])

  const choose = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = '' // le même fichier doit pouvoir être choisi de nouveau
    if (file) run(async () => { await crm.saveLogo(company.id, file); await load(); return 'Logo enregistré. Il figure sur vos devis et vos factures.' })
  }
  return (
    <section className={`${card} p-4 space-y-3`}>
      <h2 className="text-sm font-bold">Logo</h2>
      {notices}
      <div className="flex flex-wrap items-center gap-4">
        <div className="w-56 h-24 p-2 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-white flex items-center justify-center">
          {url ? <img src={url} alt={`Logo de ${company.name}`} className="max-w-full max-h-full object-contain" /> : <span className="text-[#5c7361]">Aucun logo</span>}
        </div>
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <label className={`${secondary} relative ${busy ? 'opacity-50' : ''} focus-within:ring-2 focus-within:ring-pistache-500`}>
              <ImagePlus className="w-3.5 h-3.5" /> Choisir un logo
              <input type="file" accept="image/png,image/jpeg" disabled={busy} onChange={choose} className="sr-only" />
            </label>
            {url && <button type="button" disabled={busy} onClick={() => run(async () => { await crm.deleteLogo(company.id); setUrl(null); return 'Logo retiré.' })} className={danger}><Trash2 className="w-3.5 h-3.5" /> Retirer le logo</button>}
          </div>
          <p className={muted}>PNG ou JPEG, 5 Mo au plus.</p>
        </div>
      </div>
    </section>
  )
}

/** Ce qui figure sur les devis et les factures. Le reste du dossier (mission, liasse…) relève de la version cabinet. */
export const MonEntreprisePage: React.FC<{ company: Company; onSaved: () => void }> = ({ company, onSaved }) => {
  const [f, setF] = useState<Form | null>(null)
  const { busy, run, notices } = useAction()
  useEffect(() => {
    const c = company as any
    setF({ ...Object.fromEntries(FIELDS.map((k) => [k, c[k] ?? ''])), capital: String(c.capital_social ?? 0).replace('.', ',') } as Form)
  }, [company.id])
  if (!f) return <Empty>Ouverture de la fiche…</Empty>
  const text = (key: keyof Form, label: string, props: Partial<React.ComponentProps<typeof TextField>> = {}) => <TextField label={label} value={f[key]} onChange={(v) => setF({ ...f, [key]: v })} {...props} />

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      const { capital, ...rest } = f
      await api.updateCompanyProfile(company.id, { ...rest, capital_social: toNumber(capital) })
      onSaved()
      return 'Fiche enregistrée. Les prochains devis et factures la reprendront.'
    })
  }

  return (
    <form onSubmit={save} className="space-y-4 text-xs">
      <PageTitle title="Mon entreprise" text="Ces informations figurent sur vos devis et vos factures.">
        <button type="submit" disabled={busy} className={primary}>Enregistrer</button>
      </PageTitle>
      {notices}
      <LogoSection company={company} />
      <section className={`${card} p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3`}>
        <h2 className="text-sm font-bold col-span-full">Identité</h2>
        {text('name', 'Nom de l’entreprise', { required: true })}
        {text('legal_form', 'Forme juridique', { required: true })}
        {text('capital', 'Capital social (€)', { inputMode: 'decimal' })}
        {text('siren', 'SIREN', { required: true, maxLength: 9, inputMode: 'numeric' })}
        {text('siret', 'SIRET', { maxLength: 14, inputMode: 'numeric' })}
        {text('rcs_city', 'Ville du greffe (RCS)')}
        {text('address', 'Adresse', { required: true })}
        {text('postal_code', 'Code postal', { required: true })}
        {text('city', 'Ville', { required: true })}
      </section>
      <section className={`${card} p-4 grid grid-cols-1 sm:grid-cols-2 gap-3`}>
        <h2 className="text-sm font-bold col-span-full">TVA et banque</h2>
        <Field label="Régime de TVA">
          {(id) => (
            <select id={id} value={f.tva_regime} onChange={(e) => setF({ ...f, tva_regime: e.target.value })} className={field}>
              {!REGIMES[f.tva_regime] && <option value={f.tva_regime}>{f.tva_regime}</option>}
              {Object.entries(REGIMES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          )}
        </Field>
        {text('tva_intracom', 'Numéro de TVA intracommunautaire')}
        {text('iban', 'IBAN')}
        {text('bic', 'BIC')}
      </section>
      <section className={`${card} p-4 grid grid-cols-1 sm:grid-cols-3 gap-3`}>
        <h2 className="text-sm font-bold col-span-full">Dirigeant</h2>
        {text('director_name', 'Nom')}
        {text('director_email', 'E-mail', { type: 'email' })}
        {text('director_phone', 'Téléphone', { type: 'tel' })}
      </section>
    </form>
  )
}
