import React, { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Download, FileText, Plus, XCircle } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { FicheBeneficiaire } from '../components/declarations/FicheBeneficiaire'
import { card, errorBox, frDay, input, label, primary, secondary } from '../components/temps/common'
import type { Company, FiscalYear, ReturnContact, ReturnKind, ReturnRow, ThirdPartyReturn } from '../types'

const STATES: Record<ReturnRow['state'], { label: string; tone: string }> = {
  PRET: { label: 'Prêt', tone: 'bg-pistache-100 text-pistache-900 dark:bg-pistache-500/20 dark:text-pistache-200' },
  A_COMPLETER: { label: 'À compléter', tone: 'bg-amber-100 text-amber-900 dark:bg-amber-500/20 dark:text-amber-200' },
  SOUS_SEUIL: { label: 'Non déclaré', tone: 'bg-slate-100 text-slate-700 dark:bg-slate-500/20 dark:text-slate-300' },
  ECARTE: { label: 'Écarté', tone: 'bg-slate-100 text-slate-700 dark:bg-slate-500/20 dark:text-slate-300' },
}
const KINDS: { id: ReturnKind; name: string; intro: string }[] = [
  { id: 'DAS2', name: 'DAS2, honoraires', intro: 'Honoraires, commissions et droits d’auteur payés dans l’année civile, TTC. À déclarer au-dessus de 2 400 € par bénéficiaire.' },
  { id: 'IFU', name: 'IFU, dividendes et intérêts', intro: 'Dividendes et intérêts de comptes courants versés aux associés dans l’année civile (formulaire 2561), dès le premier euro.' },
]
const muted = 'text-[#5c7361] dark:text-slate-400'
const plural = (n: number, one: string, many: string) => `${n} ${n > 1 ? many : one}`

export const DeclarationsTiersPage: React.FC<{ company: Company; fy: FiscalYear }> = ({ company, fy }) => {
  const [kind, setKind] = useState<ReturnKind>('DAS2')
  const [year, setYear] = useState(() => Math.min(Number(fy.end_date.slice(0, 4)), new Date().getFullYear()))
  const [data, setData] = useState<ThirdPartyReturn | null>(null)
  const [contact, setContact] = useState<ReturnContact | null>(null)
  const [opened, setOpened] = useState<ReturnRow | 'NEW' | null>(null)
  const [showAll, setShowAll] = useState(false)
  const [corrective, setCorrective] = useState(false)
  const [only, setOnly] = useState<string[]>([])
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const request = useRef(0)

  useEffect(() => {
    const id = ++request.current
    setData(null)
    setError('')
    setMessage('')
    setCorrective(false)
    setOnly([])
    api
      .getThirdPartyReturn(company.id, kind, year)
      .then((d) => {
        if (id !== request.current) return
        setData(d)
        setContact((c) => c || d.contact)
      })
      .catch((e) => id === request.current && setError(e.message))
  }, [company.id, kind, year])

  const download = async (format: 'txt' | 'gz' | 'csv') => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      if (format === 'csv') await api.downloadReturnSummary(company.id, kind, year)
      else if (contact) {
        await api.downloadReturnFile(company.id, kind, year, { contact, format, corrective, only: corrective ? only : [] })
        setMessage('Fichier généré, non déposé. Le dépôt se fait sur impots.gouv.fr.')
      }
    } catch (e: any) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const declared = data?.rows.filter((r) => r.state === 'PRET' || r.state === 'A_COMPLETER') || []
  const others = data?.rows.filter((r) => r.state === 'SOUS_SEUIL' || r.state === 'ECARTE') || []
  const shown = showAll ? [...declared, ...others] : declared
  const total = declared.reduce((sum, r) => sum + r.total, 0)

  return (
    <div className="space-y-4">
      <div className={`${card} p-4 space-y-3`}>
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Déclaration">
            {KINDS.map((k) => (
              <button
                key={k.id}
                type="button"
                role="tab"
                aria-selected={kind === k.id}
                onClick={() => setKind(k.id)}
                className={`px-3.5 py-2 rounded-xl text-xs font-semibold cursor-pointer ${
                  kind === k.id ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950' : `${muted} hover:bg-[#eef3e8] dark:hover:bg-forest-800`
                }`}
              >
                {k.name}
              </button>
            ))}
          </div>
          <div className="ml-auto">
            <label className={label} htmlFor="annee-versement">Année de versement</label>
            <select id="annee-versement" className={input} value={year} onChange={(e) => setYear(Number(e.target.value))}>
              {(data?.years || [year]).map((y) => <option key={y} value={y}>{y}</option>)}
            </select>
          </div>
        </div>
        <p className={`text-xs ${muted}`}>
          {KINDS.find((k) => k.id === kind)?.intro}
          {data?.deadline && (
            <strong className="text-[#14291a] dark:text-white">
              {' '}À déposer au plus tard le {frDay(data.deadline, { day: 'numeric', month: 'long', year: 'numeric' })}
              {kind === 'DAS2' && ' si l’exercice suit l’année civile, sinon dans les trois mois de la clôture'}.
            </strong>
          )}
        </p>
      </div>

      {error && <p role="alert" className={errorBox}>{error}</p>}
      {!data && !error && <p className={`text-xs ${muted}`}>Lecture des écritures…</p>}

      {data && (
        <>
          {[...data.declarant_errors, ...data.warnings].map((w) => (
            <p key={w} className="flex gap-2 p-3 rounded-xl bg-amber-50 dark:bg-amber-500/10 border border-amber-200 dark:border-amber-500/30 text-xs text-amber-900 dark:text-amber-200">
              <AlertTriangle className="w-4 h-4 shrink-0" /> {w}
            </p>
          ))}

          <div className={`${card} p-4`}>
            <div className="flex flex-wrap items-center gap-3 mb-3">
              <h2 className="text-sm font-bold text-[#14291a] dark:text-white">
                {declared.length ? `${plural(declared.length, 'bénéficiaire', 'bénéficiaires')} à déclarer, ${fmtEur(total)}` : 'Aucun bénéficiaire à déclarer'}
              </h2>
              {data.blocking_count > 0 && (
                <span className="text-xs font-semibold text-amber-800 dark:text-amber-300">
                  {plural(data.blocking_count, 'fiche à compléter', 'fiches à compléter')}
                </span>
              )}
              <button type="button" className={`${secondary} ml-auto`} onClick={() => setOpened('NEW')}>
                <Plus className="w-3.5 h-3.5" /> Ajouter un bénéficiaire
              </button>
            </div>
            {shown.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className={`border-b border-[#e6ece0] dark:border-forest-800 ${muted}`}>
                      <th className="text-left py-2 pr-3">Bénéficiaire</th>
                      <th className="text-left py-2 pr-3">SIRET</th>
                      <th className="text-left py-2 pr-3">Nature</th>
                      <th className="text-right py-2 pr-3">Versé en {year}</th>
                      {kind === 'DAS2' ? <th className="text-right py-2 pr-3">Facturé, non réglé</th> : <th className="text-right py-2 pr-3">Prélèvement 12,8 %</th>}
                      <th className="text-left py-2 pr-3">État</th>
                      <th className="py-2"><span className="sr-only">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {shown.map((r) => {
                      const natures = data.zones.filter((z) => r.amounts[z.code] && !['AD', 'DQ', 'BS', 'RAS', 'TVA'].includes(z.code))
                      return (
                        <tr key={r.key} className="align-top">
                          <td className="py-2.5 pr-3">
                            <div className="font-semibold text-[#14291a] dark:text-white">{r.name}</div>
                            {r.errors.map((e) => <div key={e} className="text-amber-800 dark:text-amber-300 mt-0.5">{e}</div>)}
                            {r.warnings.map((w) => <div key={w} className={`${muted} mt-0.5`}>{w}</div>)}
                          </td>
                          <td className="py-2.5 pr-3 num whitespace-nowrap">{r.identity.siret || '—'}</td>
                          <td className="py-2.5 pr-3">{natures.map((z) => z.label).join(', ') || '—'}</td>
                          <td className="py-2.5 pr-3 text-right num font-semibold whitespace-nowrap">{fmtEur(r.total)}</td>
                          <td className="py-2.5 pr-3 text-right num whitespace-nowrap">
                            {kind === 'DAS2' ? (r.unpaid ? fmtEur(r.unpaid) : '—') : fmtEur(r.amounts.AD)}
                          </td>
                          <td className="py-2.5 pr-3">
                            <span className={`inline-block px-2 py-0.5 rounded-full text-[11px] font-semibold whitespace-nowrap ${STATES[r.state].tone}`}>{STATES[r.state].label}</span>
                          </td>
                          <td className="py-2.5 text-right">
                            <button type="button" className={secondary} aria-label={`Ouvrir la fiche de ${r.name}`} onClick={() => setOpened(r)}>
                              {r.errors.length ? 'Compléter' : 'Ouvrir'}
                            </button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {others.length > 0 && (
              <button type="button" className="mt-3 text-xs font-semibold text-pistache-700 dark:text-pistache-300 underline cursor-pointer" onClick={() => setShowAll(!showAll)}>
                {showAll ? 'Masquer ceux qui ne sont pas déclarés' : `Voir ${plural(others.length, 'bénéficiaire non déclaré', 'bénéficiaires non déclarés')}`}
              </button>
            )}
          </div>

          {contact && declared.length > 0 && (
            <div className={`${card} p-4 space-y-3`}>
              <h2 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-2">
                {data.ready ? <CheckCircle2 className="w-4 h-4 text-pistache-600" /> : <XCircle className="w-4 h-4 text-amber-600" />}
                {data.ready ? 'Fichier prêt à générer' : 'Fichier : complétez d’abord les fiches signalées'}
              </h2>
              <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
                {([['name', 'Personne à contacter'], ['phone', 'Téléphone'], ['email', 'Adresse e-mail'], ['siren', 'SIREN de celui qui dépose']] as const).map(([field, name]) => (
                  <div key={field}>
                    <label className={label} htmlFor={`contact-${field}`}>{name}</label>
                    <input id={`contact-${field}`} className={input} value={contact[field]} onChange={(e) => setContact({ ...contact, [field]: e.target.value })} />
                  </div>
                ))}
              </div>
              {kind === 'IFU' && (
                <div className="text-xs space-y-2">
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" checked={corrective} onChange={(e) => setCorrective(e.target.checked)} />
                    Déclaration rectificative (une seule par an, avec les seuls bénéficiaires modifiés)
                  </label>
                  {corrective && (
                    <div className="flex flex-wrap gap-3 pl-5">
                      {declared.map((r) => (
                        <label key={r.key} className="flex items-center gap-1.5 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={only.includes(r.key)}
                            onChange={(e) => setOnly(e.target.checked ? [...only, r.key] : only.filter((k) => k !== r.key))}
                          />
                          {r.name}
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                <button type="button" className={primary} disabled={busy || !data.ready || (corrective && !only.length)} onClick={() => download('gz')}>
                  <Download className="w-3.5 h-3.5" /> Télécharger le fichier compressé
                </button>
                <button type="button" className={secondary} disabled={busy || !data.ready || (corrective && !only.length)} onClick={() => download('txt')}>
                  <FileText className="w-3.5 h-3.5" /> Fichier texte
                </button>
                <button type="button" className={secondary} disabled={busy} onClick={() => download('csv')}>
                  <Download className="w-3.5 h-3.5" /> Récapitulatif (CSV)
                </button>
              </div>
              {message && <p role="status" className="text-xs font-semibold text-pistache-800 dark:text-pistache-300">{message}</p>}
              <p className={`text-xs ${muted}`}>
                Le fichier compressé doit encore être chiffré avec la clé publique de la DGFiP, puis déposé dans l’espace professionnel d’impots.gouv.fr, service
                « Tiers déclarants ».
                {data.online_limit && declared.length <= data.online_limit && ' Sans fichier : le même service permet la saisie en ligne jusqu’à 50 bénéficiaires, avec le récapitulatif sous les yeux.'}
              </p>
            </div>
          )}
        </>
      )}

      {data && opened && (
        <FicheBeneficiaire
          company={company}
          data={data}
          row={opened === 'NEW' ? null : opened}
          onClose={() => setOpened(null)}
          onSaved={(d) => {
            setData(d)
            setOpened(null)
            setMessage('')
          }}
        />
      )}
    </div>
  )
}
