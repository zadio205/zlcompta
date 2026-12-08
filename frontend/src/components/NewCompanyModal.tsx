import React, { useState } from 'react'
import { Search, X } from 'lucide-react'
import { api } from '../api/client'
import { Company } from '../types'

interface Props {
  onClose: () => void
  onCreated: (c: Company) => void
}

export const NewCompanyModal: React.FC<Props> = ({ onClose, onCreated }) => {
  const [name, setName] = useState('')
  const [siren, setSiren] = useState('')
  const [siret, setSiret] = useState('')
  const [tvaIntracom, setTvaIntracom] = useState('')
  const [address, setAddress] = useState('')
  const [legalForm, setLegalForm] = useState('SAS')
  const [taxRegime, setTaxRegime] = useState('REEL_NORMAL')
  const [taxSystem, setTaxSystem] = useState('IS')
  const [tvaRegime, setTvaRegime] = useState('CA3_MENSUEL')
  const [millesime, setMillesime] = useState(2026)
  const [directorName, setDirectorName] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [inseeLoading, setInseeLoading] = useState(false)

  const handleInseeLookup = async () => {
    const q = (siren || name).trim()
    if (!q) return
    setInseeLoading(true)
    setError('')
    try {
      const res = await api.inseeLookup(q)
      if (res.name) setName(res.name)
      if (res.siren) setSiren(res.siren)
      if (res.siret) setSiret(res.siret)
      if (res.tva_intracom) setTvaIntracom(res.tva_intracom)
      if (res.address) setAddress(res.address)
    } catch (err: any) {
      setError(err.message)
    } finally {
      setInseeLoading(false)
    }
  }

  const handleRegimeChange = (reg: string) => {
    setTaxRegime(reg)
    if (reg === 'BNC') {
      setTaxSystem('IR')
      setLegalForm('EI')
    } else if (reg === 'SCI') {
      setTaxSystem('IR')
      setLegalForm('SCI')
      setTvaRegime('FRANCHISE')
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    const cleanSiren = siren.replace(/\s/g, '')
    if (cleanSiren.length !== 9) {
      setError('Le SIREN doit contenir exactement 9 chiffres.')
      return
    }
    const cleanSiret = (siret || `${cleanSiren}00015`).replace(/\s/g, '')
    setLoading(true)
    try {
      const rofIs =
        taxRegime === 'BNC' ? 'BNC1' : taxRegime === 'SCI' && taxSystem === 'IR' ? 'RF1' : taxSystem === 'IS' ? 'IS1' : 'BIC1'
      const created = await api.createCompany({
        name,
        siren: cleanSiren,
        siret: cleanSiret,
        tva_intracom: tvaIntracom || undefined,
        address,
        legal_form: legalForm,
        tax_regime: taxRegime,
        tax_system: taxSystem,
        tva_regime: tvaRegime,
        rof_is: rofIs,
        director_name: directorName,
        initial_millesime: millesime,
      })
      onCreated(created)
    } catch (err: any) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 rounded-2xl w-full max-w-xl p-6 shadow-2xl max-h-[90vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-bold text-[#14291a] dark:text-white">Nouvelle Fiche Client / Dossier Comptable</h2>
          <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-forest-800 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        {error && (
          <div className="mb-4 p-3 rounded-xl bg-red-50 dark:bg-red-950/40 text-red-700 dark:text-red-300 text-xs font-medium">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-3.5">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 items-end">
            <div className="sm:col-span-2">
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">
                SIREN (9 chiffres) ou Nom pour enrichissement INSEE
              </label>
              <input
                required
                value={siren}
                onChange={(e) => setSiren(e.target.value)}
                placeholder="912345678"
                maxLength={9}
                className="w-full num px-3.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500"
              />
            </div>
            <button
              type="button"
              onClick={handleInseeLookup}
              disabled={inseeLoading}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#f5f8f1] dark:bg-forest-800 text-xs font-semibold hover:bg-pistache-100 cursor-pointer"
            >
              <Search className="w-3.5 h-3.5 text-pistache-700" />
              {inseeLoading ? 'Recherche...' : 'Auto INSEE'}
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="sm:col-span-2">
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Raison sociale</label>
              <input
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Ex: SAS Maison Pistache ou SCI Les Tilleuls"
                className="w-full px-3.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Forme juridique</label>
              <select
                value={legalForm}
                onChange={(e) => setLegalForm(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm"
              >
                {['SAS', 'SASU', 'SARL', 'EURL', 'SCI', 'EI', 'SELARL'].map((lf) => (
                  <option key={lf} value={lf}>
                    {lf}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Dirigeant / Gérant</label>
              <input
                value={directorName}
                onChange={(e) => setDirectorName(e.target.value)}
                placeholder="Ex: Mme Camille Laurent"
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Adresse siège social</label>
              <input
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                placeholder="10 Rue de la République, 75001 Paris"
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Régime fiscal</label>
              <select
                value={taxRegime}
                onChange={(e) => handleRegimeChange(e.target.value)}
                className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              >
                <option value="REEL_NORMAL">Réel Normal (2050)</option>
                <option value="REEL_SIMPLIFIE">Réel Simplifié (2033)</option>
                <option value="BNC">BNC (2035)</option>
                <option value="SCI">SCI (2072)</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Imposition</label>
              <select
                value={taxSystem}
                onChange={(e) => setTaxSystem(e.target.value)}
                className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              >
                <option value="IS">IS (2065)</option>
                <option value="IR">IR (BIC/BNC/SCI)</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Millésime initial</label>
              <select
                value={millesime}
                onChange={(e) => setMillesime(Number(e.target.value))}
                className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              >
                <option value={2024}>2024</option>
                <option value={2025}>2025 (ANC 2022-06)</option>
                <option value={2026}>2026 (Factur-X)</option>
              </select>
            </div>
          </div>

          <div>
            <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Régime TVA</label>
            <select
              value={tvaRegime}
              onChange={(e) => setTvaRegime(e.target.value)}
              className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm"
            >
              <option value="CA3_MENSUEL">CA3 Mensuelle</option>
              <option value="CA3_TRIMESTRIEL">CA3 Trimestrielle</option>
              <option value="CA12">CA12 Annuelle (Réel Simplifié)</option>
              <option value="FRANCHISE">Franchise en base de TVA</option>
            </select>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl text-xs font-semibold text-[#445949] dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-forest-800 cursor-pointer"
            >
              Annuler
            </button>
            <button
              type="submit"
              disabled={loading}
              className="px-4 py-2 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50"
            >
              {loading ? 'Création...' : 'Créer la Fiche Client & Initialiser PCG'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
