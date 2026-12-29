import React, { useState } from 'react'
import { Search } from 'lucide-react'
import { api } from '../../api/client'
import { Client, ClientInput, crm } from '../../api/entreprise'
import { Actions, Field, field, Modal, secondary, TextField, useAction } from './ui'

const EMPTY: ClientInput = {
  name: '', siren: '', tva_intracom: '', address: '', postal_code: '', city: '', country: 'France', email: '', phone: '', payment_terms_days: 30, status: 'ACTIF', notes: '',
  consumer: false, electronic_address: '',
}

export const ClientModal: React.FC<{ companyId: number; client?: Client; onClose: () => void; onSaved: (c: Client) => void }> = ({ companyId, client, onClose, onSaved }) => {
  const { busy, run, notices } = useAction()
  const [f, setF] = useState<ClientInput>(() => {
    if (!client) return EMPTY
    const known = Object.keys(EMPTY).map((k) => [k, (client as any)[k] ?? (EMPTY as any)[k]])
    return Object.fromEntries(known) as unknown as ClientInput
  })
  const set = (patch: Partial<ClientInput>) => setF((prev) => ({ ...prev, ...patch }))

  const complete = () =>
    run(async () => {
      const res = await api.inseeLookup(f.siren || f.name)
      if (!res?.found) throw new Error(res?.error || 'Entreprise introuvable dans l’annuaire officiel.')
      set({ name: res.name || f.name, siren: res.siren || f.siren, tva_intracom: res.tva_intracom || '', address: res.address || '', postal_code: res.postal_code || '', city: res.city || '' })
    })

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => onSaved(await crm.saveClient(companyId, f, client?.id)))
  }

  return (
    <Modal title={client ? `Modifier ${client.name}` : 'Nouveau client'} onClose={onClose}>
      <form onSubmit={save} className="space-y-3">
        {notices}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="Nom ou raison sociale" required maxLength={150} value={f.name} onChange={(name) => set({ name })} className="sm:col-span-2" />
          <label className="sm:col-span-2 inline-flex items-center gap-2">
            <input type="checkbox" checked={f.consumer} onChange={(e) => set(e.target.checked ? { consumer: true, siren: '', tva_intracom: '', electronic_address: '' } : { consumer: false })} /> Particulier
          </label>
          {!f.consumer && (
            <>
              <TextField label="SIREN" inputMode="numeric" value={f.siren} onChange={(siren) => set({ siren })} />
              <div className="flex items-end">
                <button type="button" disabled={busy || !(f.siren.trim() || f.name.trim())} onClick={complete} className={secondary}><Search className="w-3.5 h-3.5" /> Compléter avec l’annuaire</button>
              </div>
            </>
          )}
          <TextField label="E-mail" type="email" value={f.email} onChange={(email) => set({ email })} />
          <TextField label="Téléphone" type="tel" value={f.phone} onChange={(phone) => set({ phone })} />
          <TextField label="Adresse" value={f.address} onChange={(address) => set({ address })} className="sm:col-span-2" />
          <TextField label="Code postal" value={f.postal_code} onChange={(postal_code) => set({ postal_code })} />
          <TextField label="Ville" value={f.city} onChange={(city) => set({ city })} />
          <TextField label="Pays (France, ou deux lettres : BE, DE…)" value={f.country} onChange={(country) => set({ country })} />
          <TextField label="Délai de règlement (jours)" type="number" min={0} max={120} value={String(f.payment_terms_days)} onChange={(v) => set({ payment_terms_days: Number(v) })} />
          {!f.consumer && (
            <TextField label="Adresse de facturation électronique (vide : son SIREN)" value={f.electronic_address} onChange={(v) => set({ electronic_address: v.trim() })} pattern="[0-9]{9}(_[A-Za-z0-9_]+)?" title="Le SIREN, suivi au besoin de _ et d’un code" maxLength={110} className="sm:col-span-2" />
          )}
          {client && (
            <Field label="État de la fiche" className="sm:col-span-2">
              {(id) => (
                <select id={id} value={f.status} onChange={(e) => set({ status: e.target.value as Client['status'] })} className={field}>
                  <option value="ACTIF">Actif</option>
                  <option value="BLOQUE">Bloqué</option>
                  <option value="ARCHIVE">Archivé</option>
                </select>
              )}
            </Field>
          )}
          <Field label="Notes" className="sm:col-span-2">{(id) => <textarea id={id} rows={3} maxLength={5000} value={f.notes} onChange={(e) => set({ notes: e.target.value })} className={field} />}</Field>
        </div>
        <Actions busy={busy} submit="Enregistrer" onCancel={onClose} />
      </form>
    </Modal>
  )
}
