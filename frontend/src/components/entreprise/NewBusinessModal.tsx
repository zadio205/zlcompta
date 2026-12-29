import React, { useState } from 'react'
import { Search } from 'lucide-react'
import { api } from '../../api/client'
import { crm } from '../../api/entreprise'
import { Company } from '../../types'
import { Actions, Field, field, Modal, muted, secondary, TextField, toNumber, useAction } from './ui'

const FORMS = ['SAS', 'SASU', 'SARL', 'EURL', 'EI', 'SCI', 'SA', 'SNC', 'ASSOCIATION']

/** Première entreprise d'une installation sans cabinet : seulement ce qu'il faut pour vendre et facturer. */
export const NewBusinessModal: React.FC<{ onClose: () => void; onCreated: (c: Company) => void }> = ({ onClose, onCreated }) => {
  const { busy, run, notices } = useAction()
  const [f, setF] = useState({ name: '', siren: '', address: '', postal_code: '', city: '', legal_form: 'SAS', capital: '', tva_regime: 'CA3_MENSUEL' })
  const [found, setFound] = useState<any>(null)
  const set = (patch: Partial<typeof f>) => setF((prev) => ({ ...prev, ...patch }))

  const complete = () =>
    run(async () => {
      const res = await api.inseeLookup(f.siren || f.name)
      if (!res?.found) throw new Error(res?.error || 'Entreprise introuvable dans l’annuaire officiel. Complétez la fiche à la main.')
      setFound(res)
      set({
        name: res.name || f.name, siren: res.siren || f.siren, address: res.address || '', postal_code: res.postal_code || '', city: res.city || '',
        legal_form: FORMS.includes(res.legal_form) ? res.legal_form : f.legal_form,
      })
      return 'Fiche complétée avec l’annuaire officiel : vérifiez-la.'
    })

  const create = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => {
      const incomeTax = f.legal_form === 'EI'
      // Avant le dossier : ses étapes de vente dépendent de la version
      await crm.setUsage('ENTREPRISE')
      const created = await api.createCompany({
        name: f.name.trim(), siren: f.siren.replace(/\D/g, ''), siret: found?.siren === f.siren ? found.siret || '' : '', ape_code: found?.ape_code || '',
        address: f.address, postal_code: f.postal_code, city: f.city, rcs_city: f.city, legal_form: f.legal_form, capital_social: toNumber(f.capital),
        tva_regime: f.tva_regime, tax_regime: 'REEL_SIMPLIFIE', tax_system: incomeTax ? 'IR' : 'IS', rof_is: incomeTax ? 'BIC1' : 'IS1',
        director_name: found?.director_name || '', initial_millesime: new Date().getFullYear(),
      })
      onCreated(created)
    })
  }

  return (
    <Modal title="Mon entreprise" onClose={onClose}>
      <form onSubmit={create} className="space-y-3">
        <p className={muted}>Ces informations figurent sur vos devis et vos factures. Vous pourrez les modifier dans « Mon entreprise ».</p>
        {notices}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="Nom de l’entreprise" required maxLength={150} value={f.name} onChange={(name) => set({ name })} className="sm:col-span-2" />
          <TextField label="SIREN" required inputMode="numeric" maxLength={11} value={f.siren} onChange={(siren) => set({ siren })} />
          <div className="flex items-end">
            <button type="button" disabled={busy || !(f.siren.trim() || f.name.trim())} onClick={complete} className={secondary}><Search className="w-3.5 h-3.5" /> Compléter avec l’annuaire</button>
          </div>
          <TextField label="Adresse" required value={f.address} onChange={(address) => set({ address })} className="sm:col-span-2" />
          <TextField label="Code postal" required value={f.postal_code} onChange={(postal_code) => set({ postal_code })} />
          <TextField label="Ville" required value={f.city} onChange={(city) => set({ city })} />
          <Field label="Forme juridique">
            {(id) => <select id={id} value={f.legal_form} onChange={(e) => set({ legal_form: e.target.value })} className={field}>{FORMS.map((v) => <option key={v} value={v}>{v === 'EI' ? 'Entreprise individuelle' : v === 'ASSOCIATION' ? 'Association' : v}</option>)}</select>}
          </Field>
          <TextField label="Capital social (€)" inputMode="decimal" value={f.capital} onChange={(capital) => set({ capital })} />
          <Field label="TVA" className="sm:col-span-2">
            {(id) => (
              <select id={id} value={f.tva_regime} onChange={(e) => set({ tva_regime: e.target.value })} className={field}>
                <option value="CA3_MENSUEL">Je facture la TVA et la déclare chaque mois</option>
                <option value="CA12">Je facture la TVA et la déclare une fois par an (chaque trimestre dès 2027)</option>
                <option value="FRANCHISE">Je suis en franchise : je ne facture pas la TVA</option>
              </select>
            )}
          </Field>
        </div>
        <Actions busy={busy} submit="Créer mon entreprise" onCancel={onClose} />
      </form>
    </Modal>
  )
}
