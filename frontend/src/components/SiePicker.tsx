import React, { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, Landmark, Search, X } from 'lucide-react'
import { api } from '../api/client'
import { TaxOffice, TaxOfficeDirectory } from '../types'

interface Props {
  companyId: number
  postalCode: string
  sieId: string
  /** Nom enregistré : saisi à la main dans une ancienne version, ou service fermé depuis */
  sieName: string
  onChange: (office: TaxOffice | null) => void
}

const plain = (s: string) =>
  s
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[-']/g, ' ')
    .toLowerCase()

const frDate = (iso: string) => iso.split('-').reverse().join('/')

/** Choix du service des impôts des entreprises dans l'annuaire de la DGFiP. */
export const SiePicker: React.FC<Props> = ({ companyId, postalCode, sieId, sieName, onChange }) => {
  const [directory, setDirectory] = useState<TaxOfficeDirectory | null>(null)
  const [error, setError] = useState('')
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')

  const cp = postalCode.trim()
  useEffect(() => {
    let current = true
    api
      .getTaxOffices(companyId, /^\d{5}$/.test(cp) ? cp : '')
      .then((d) => current && (setDirectory(d), setError('')))
      .catch((err: any) => current && setError(err.message))
    return () => {
      current = false
    }
  }, [companyId, cp])

  const offices = directory?.offices || []
  const selected = offices.find((o) => o.id === sieId)
  const suggested = (directory?.suggested || []).map((id) => offices.find((o) => o.id === id)!).filter(Boolean)

  const results = useMemo(() => {
    const words = plain(query).split(/\s+/).filter(Boolean)
    if (!words.length) return offices
    return offices.filter((o) => {
      const text = plain(`${o.code} ${o.name} ${o.address.join(' ')}`)
      return words.every((w) => text.includes(w))
    })
  }, [query, offices])

  const choose = (office: TaxOffice) => {
    onChange(office)
    setOpen(false)
    setQuery('')
  }

  const option = (o: TaxOffice) => (
    <button
      key={o.id}
      type="button"
      onClick={() => choose(o)}
      className="w-full text-left px-3 py-2 rounded-lg hover:bg-pistache-50 dark:hover:bg-forest-800 cursor-pointer"
    >
      <span className="block font-semibold">
        {o.name} <span className="num font-normal text-[#5c7361]">({o.code})</span>
      </span>
      <span className="block text-[11px] text-[#5c7361]">
        {o.address.join(', ')}
        {o.closes_on && ` • ferme le ${frDate(o.closes_on)}`}
      </span>
    </button>
  )

  return (
    <div>
      <div className="text-[10px] font-semibold text-[#5c7361] mb-1">Service des impôts des entreprises (SIE)</div>

      {selected ? (
        <div className="p-3 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 flex items-start gap-2.5">
          <Landmark className="w-4 h-4 mt-0.5 text-pistache-600 shrink-0" />
          <div className="flex-1 min-w-0">
            <div className="font-semibold">
              {selected.name} <span className="num font-normal text-[#5c7361]">(n° {selected.code})</span>
            </div>
            <div className="text-[11px] text-[#5c7361]">{selected.address.join(', ')}</div>
            <div className="text-[11px] text-[#5c7361] break-words">
              {[selected.email, selected.phone.replace(/(\d{2})(?=\d)/g, '$1 ')].filter(Boolean).join(' • ')}
            </div>
            {selected.closes_on && (
              <div className="text-[11px] font-semibold text-amber-700 dark:text-amber-400 mt-1">
                Ce service ferme le {frDate(selected.closes_on)} : choisissez celui qui le remplace.
              </div>
            )}
          </div>
          <button type="button" onClick={() => setOpen(!open)} className="font-semibold text-pistache-700 dark:text-pistache-400 cursor-pointer">
            Changer
          </button>
          <button type="button" aria-label="Retirer le SIE" onClick={() => onChange(null)} className="text-[#5c7361] cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      ) : (
        <>
          {sieName && directory && (
            <div className="mb-1.5 flex items-start gap-1.5 text-[11px] text-amber-700 dark:text-amber-400">
              <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
              <span>
                « {sieName} » ne correspond à aucun service ouvert de l'annuaire : choisissez le bon pour que les imprimés soient remplis.
              </span>
            </div>
          )}
          <button
            type="button"
            onClick={() => setOpen(!open)}
            className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-left font-semibold cursor-pointer"
          >
            Choisir le SIE du dossier…
          </button>
        </>
      )}

      {!selected && !open && suggested.length > 0 && (
        <div className="mt-1.5 rounded-xl border border-pistache-200 dark:border-pistache-500/25 p-1">
          <div className="px-3 pt-1 text-[10px] font-semibold text-[#5c7361]">Compétent pour le {cp}</div>
          {suggested.map(option)}
        </div>
      )}

      {open && (
        <div className="mt-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 p-2 space-y-1.5">
          <div className="relative">
            <Search className="w-3.5 h-3.5 absolute left-3 top-2.5 text-[#5c7361]" />
            <input
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setOpen(false)
                if (e.key === 'Enter') {
                  e.preventDefault() // ne pas enregistrer la fiche
                  if (results.length === 1) choose(results[0])
                }
              }}
              aria-label="Chercher un SIE"
              placeholder="Ville, code postal, nom ou numéro du SIE"
              className="w-full pl-8 pr-3 py-2 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
            />
          </div>
          <div className="max-h-64 overflow-y-auto">
            {!query && suggested.length > 0 && (
              <>
                <div className="px-3 pt-1 text-[10px] font-semibold text-[#5c7361]">Compétent pour le {cp}</div>
                {suggested.map(option)}
                <div className="px-3 pt-2 text-[10px] font-semibold text-[#5c7361]">Tous les SIE</div>
              </>
            )}
            {results.map(option)}
            {directory && !results.length && <div className="px-3 py-2 text-[#5c7361]">Aucun SIE ne correspond.</div>}
          </div>
          {directory && (
            <div className="px-3 text-[10px] text-[#5c7361]">Annuaire de la DGFiP au {frDate(directory.updated)}</div>
          )}
        </div>
      )}
      {error && <div className="mt-1 text-[11px] text-red-700 dark:text-red-400">Annuaire des SIE indisponible : {error}</div>}
    </div>
  )
}
