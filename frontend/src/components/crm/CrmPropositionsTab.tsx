import React, { useEffect, useState } from 'react'
import { Check, Download, FileCheck2, Plus, Send, Trash2, X } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, FiscalYear, LocalUser } from '../../types'
import { ESignaturePanel } from './ESignaturePanel'

interface Props {
  company: Company
  fy: FiscalYear
  users: LocalUser[]
  onNotify: (msg: string) => void
  onError: (msg: string) => void
}

const MISSIONS: Record<string, string> = {
  tenue: 'Tenue comptable',
  presentation: 'Présentation des comptes',
  examen: 'Examen limité',
  fiscal: 'Fiscal & liasses',
  social: 'Social & paie',
  juridique: 'Juridique annuel',
  conseil: 'Conseil & pilotage',
}

const PERIODICITES: Record<string, string> = {
  mensuelle: 'Mensuelle',
  trimestrielle: 'Trimestrielle',
  annuelle: 'Annuelle',
  ponctuelle: 'Ponctuelle',
}

const STATUT_BADGE: Record<string, { label: string; cls: string }> = {
  brouillon: { label: 'Brouillon', cls: 'bg-slate-100 text-slate-700' },
  envoyee: { label: 'Envoyée', cls: 'bg-sky-100 text-sky-800' },
  expiree: { label: 'Expirée', cls: 'bg-amber-100 text-amber-800' },
  acceptee: { label: 'Acceptée', cls: 'bg-emerald-100 text-emerald-800' },
  refusee: { label: 'Refusée', cls: 'bg-red-100 text-red-700' },
}

export const CrmPropositionsTab: React.FC<Props> = ({ company, fy, users, onNotify, onError }) => {
  const [rows, setRows] = useState<any[]>([])
  const [prospects, setProspects] = useState<any[]>([])
  const [clients, setClients] = useState<any[]>([])
  const [opps, setOpps] = useState<any[]>([])
  const [statutFilter, setStatutFilter] = useState('')
  const [search, setSearch] = useState('')
  const [editing, setEditing] = useState<any | null>(null)
  const [refusMode, setRefusMode] = useState(false)
  const [motifRefus, setMotifRefus] = useState('')

  const load = () => {
    Promise.all([
      api.listCrmPropositions(company.id),
      api.listCrmProspects(company.id),
      api.getCrm(company.id, fy.id),
      api.listCrmOpportunities(company.id),
    ])
      .then(([props, pr, crmLegacy, op]) => {
        setRows(props)
        setProspects(pr)
        setClients((crmLegacy.third_parties || []).filter((t: any) => t.party_type === 'CLIENT'))
        setOpps(op)
      })
      .catch((e) => onError(e.message))
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const openNew = () => {
    const today = new Date().toISOString().slice(0, 10)
    const valid = new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10)
    setRefusMode(false)
    setMotifRefus('')
    setEditing({
      prospect_id: prospects[0]?.id || null,
      third_party_id: null,
      opportunity_id: null,
      titre: '',
      date_proposition: today,
      validite: valid,
      lignes: [{ type: 'tenue', libelle: 'Tenue comptable & révision', honoraires: 4800 }],
      periodicite: 'mensuelle',
      taux_horaire: 150,
      statut: 'brouillon',
      responsable_id: users[0]?.id || null,
      notes: '',
    })
  }

  const openEdit = (p: any) => {
    setRefusMode(false)
    setMotifRefus('')
    setEditing({
      ...p,
      lignes: p.lignes?.length ? p.lignes.map((l: any) => ({ ...l })) : [{ type: 'tenue', libelle: '', honoraires: 0 }],
    })
  }

  const totalDraft = (editing?.lignes || []).reduce((acc: number, l: any) => acc + (Number(l.honoraires) || 0), 0)

  const handleSave = async (sendNow = false) => {
    if (!editing?.titre?.trim()) return
    const payload = {
      prospect_id: editing.prospect_id ? Number(editing.prospect_id) : null,
      third_party_id: editing.third_party_id ? Number(editing.third_party_id) : null,
      opportunity_id: editing.opportunity_id ? Number(editing.opportunity_id) : null,
      titre: editing.titre.trim(),
      date_proposition: editing.date_proposition,
      validite: editing.validite || null,
      lignes: editing.lignes.map((l: any) => ({
        type: l.type,
        libelle: l.libelle || '',
        honoraires: Number(l.honoraires) || 0,
      })),
      periodicite: editing.periodicite,
      taux_horaire: editing.taux_horaire ? Number(editing.taux_horaire) : null,
      statut: sendNow ? 'envoyee' : editing.statut,
      responsable_id: editing.responsable_id ? Number(editing.responsable_id) : null,
      notes: editing.notes || '',
    }
    try {
      const saved = editing.id
        ? await api.updateCrmProposition(company.id, editing.id, payload)
        : await api.createCrmProposition(company.id, payload)
      setEditing(saved)
      onNotify(sendNow ? 'Proposition marquée envoyée ✓' : 'Proposition enregistrée ✓')
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleDecide = async (accepted: boolean) => {
    if (!editing?.id) return
    try {
      const updated = await api.decideCrmProposition(company.id, editing.id, accepted, accepted ? '' : motifRefus)
      setEditing(updated)
      setRefusMode(false)
      onNotify(
        accepted
          ? 'Proposition acceptée (opportunité liée passée en Gagnée) ✓'
          : 'Proposition refusée (opportunité liée passée en Perdue)'
      )
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleToDoc = async (docType: 'DEVIS' | 'FACTURE') => {
    if (!editing?.id) return
    try {
      const res = await api.convertCrmPropositionToDoc(company.id, editing.id, fy.id, docType)
      onNotify(`${docType === 'DEVIS' ? 'Devis' : 'Facture'} ${res.doc_number} généré(e) (${fmtEur(res.amount_ttc)} TTC) ✓`)
      setEditing({ ...editing, linked_doc_id: res.doc_id })
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleDelete = async (id: number) => {
    try {
      await api.deleteCrmProposition(company.id, id)
      onNotify('Brouillon supprimé ✓')
      if (editing?.id === id) setEditing(null)
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const filtered = rows.filter((p) => {
    if (statutFilter && p.statut_affiche !== statutFilter) return false
    if (search.trim()) {
      const q = search.toLowerCase()
      if (!`${p.titre} ${p.destinataire_nom}`.toLowerCase().includes(q)) return false
    }
    return true
  })

  const modifiable = editing && (editing.statut === 'brouillon' || editing.statut === 'envoyee')

  return (
    <div className="space-y-4">
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center gap-2.5">
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Rechercher une proposition ou un destinataire..."
          className="flex-1 min-w-[200px] px-3 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
        />
        <select
          value={statutFilter}
          onChange={(e) => setStatutFilter(e.target.value)}
          className="px-2.5 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
        >
          <option value="">Tous les statuts</option>
          {Object.entries(STATUT_BADGE).map(([k, v]) => (
            <option key={k} value={k}>{v.label}</option>
          ))}
        </select>
        <button
          type="button"
          onClick={openNew}
          className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer"
        >
          <Plus className="w-3.5 h-3.5" /> Nouvelle proposition
        </button>
      </div>

      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
        {!filtered.length ? (
          <div className="p-8 text-center text-xs text-[#5c7361]">Aucune proposition commerciale.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#f6f9f2] dark:bg-forest-800/70 border-b border-[#e6ece0] text-[#5c7361]">
                  <th className="text-left px-4 py-2.5">Destinataire</th>
                  <th className="text-left px-3 py-2.5">Proposition</th>
                  <th className="text-left px-3 py-2.5">Date</th>
                  <th className="text-right px-3 py-2.5">Total HT / an</th>
                  <th className="text-left px-3 py-2.5">Statut</th>
                  <th className="text-left px-3 py-2.5">Validité</th>
                  <th className="text-right px-4 py-2.5">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {filtered.map((p) => {
                  const st = STATUT_BADGE[p.statut_affiche] || STATUT_BADGE.brouillon
                  return (
                    <tr
                      key={p.id}
                      onClick={() => openEdit(p)}
                      className="hover:bg-[#f9fbf6] dark:hover:bg-forest-800/40 cursor-pointer"
                    >
                      <td className="px-4 py-2.5 font-semibold">
                        {p.destinataire_nom}
                        {p.destinataire_type === 'prospect' && (
                          <span className="ml-1 text-[10px] font-normal text-[#7a8f7e]">(prospect)</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5">{p.titre}</td>
                      <td className="px-3 py-2.5 text-[#5c7361]">{p.date_proposition}</td>
                      <td className="px-3 py-2.5 text-right font-mono font-bold">{fmtEur(p.total_ht)}</td>
                      <td className="px-3 py-2.5">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${st.cls}`}>{st.label}</span>
                      </td>
                      <td className="px-3 py-2.5 text-[#5c7361]">{p.validite || '—'}</td>
                      <td className="px-4 py-2.5 text-right" onClick={(e) => e.stopPropagation()}>
                        <div className="inline-flex items-center gap-1.5">
                          <a
                            href={api.getCrmPropositionPdfUrl(company.id, p.id)}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-[#dfe8d5] text-[11px] font-semibold hover:bg-[#f4f7f0]"
                          >
                            <Download className="w-3 h-3" /> PDF
                          </a>
                          {p.statut === 'brouillon' && (
                            <button
                              type="button"
                              onClick={() => handleDelete(p.id)}
                              className="p-1 text-red-600 hover:bg-red-50 rounded cursor-pointer"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Modale Proposition */}
      {editing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <div className="w-full max-w-4xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 shadow-2xl">
            <div className="px-6 py-4 border-b border-[#e6ece0] flex items-center justify-between sticky top-0 bg-white dark:bg-forest-900 z-10">
              <h3 className="text-base font-bold text-[#14291a] dark:text-white">
                {editing.id ? `Proposition — ${editing.titre}` : 'Nouvelle proposition commerciale'}
              </h3>
              <button type="button" onClick={() => setEditing(null)} className="p-1 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-5 text-xs">
              <fieldset disabled={!modifiable} className="space-y-4">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div className="md:col-span-2">
                    <label className="block font-semibold text-[#5c7361] mb-1">Destinataire</label>
                    <select
                      value={editing.third_party_id ? `c:${editing.third_party_id}` : editing.prospect_id ? `p:${editing.prospect_id}` : ''}
                      onChange={(e) => {
                        const [k, id] = e.target.value.split(':')
                        setEditing({
                          ...editing,
                          third_party_id: k === 'c' ? Number(id) : null,
                          prospect_id: k === 'p' ? Number(id) : null,
                          opportunity_id: null,
                        })
                      }}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                    >
                      <option value="">— Choisir —</option>
                      <optgroup label="Prospects">
                        {prospects.map((p) => (
                          <option key={`p-${p.id}`} value={`p:${p.id}`}>
                            {p.raison_sociale}
                          </option>
                        ))}
                      </optgroup>
                      <optgroup label="Clients">
                        {clients.map((c) => (
                          <option key={`c-${c.id}`} value={`c:${c.id}`}>
                            {c.name}
                          </option>
                        ))}
                      </optgroup>
                    </select>
                  </div>

                  <div className="md:col-span-2">
                    <label className="block font-semibold text-[#5c7361] mb-1">Titre de la proposition *</label>
                    <input
                      value={editing.titre || ''}
                      onChange={(e) => setEditing({ ...editing, titre: e.target.value })}
                      placeholder="Ex. Accompagnement Comptable, Fiscal & Juridique 2026"
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                    />
                  </div>
                  <div>
                    <label className="block font-semibold text-[#5c7361] mb-1">Date</label>
                    <input
                      type="date"
                      value={editing.date_proposition || ''}
                      onChange={(e) => setEditing({ ...editing, date_proposition: e.target.value })}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                    />
                  </div>
                  <div>
                    <label className="block font-semibold text-[#5c7361] mb-1">Valable jusqu'au</label>
                    <input
                      type="date"
                      value={editing.validite || ''}
                      onChange={(e) => setEditing({ ...editing, validite: e.target.value })}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                    />
                  </div>
                </div>

                {/* Lignes de missions */}
                <div className="rounded-xl border border-[#e6ece0] p-3.5 space-y-2.5">
                  <div className="font-bold text-[#14291a] dark:text-white">Missions et honoraires annuels HT</div>
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="text-[#5c7361] border-b border-[#e6ece0]">
                        <th className="text-left pb-1.5">Mission</th>
                        <th className="text-left pb-1.5">Détail</th>
                        <th className="text-right pb-1.5 w-32">Honoraires HT/an</th>
                        <th className="w-8" />
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#eef3e8]">
                      {(editing.lignes || []).map((l: any, idx: number) => (
                        <tr key={idx}>
                          <td className="py-1.5 pr-2">
                            <select
                              value={l.type}
                              onChange={(e) =>
                                setEditing({
                                  ...editing,
                                  lignes: editing.lignes.map((x: any, i: number) => (i === idx ? { ...x, type: e.target.value } : x)),
                                })
                              }
                              className="w-full px-2 py-1 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                            >
                              {Object.entries(MISSIONS).map(([k, v]) => (
                                <option key={k} value={k}>{v}</option>
                              ))}
                            </select>
                          </td>
                          <td className="py-1.5 pr-2">
                            <input
                              value={l.libelle}
                              onChange={(e) =>
                                setEditing({
                                  ...editing,
                                  lignes: editing.lignes.map((x: any, i: number) => (i === idx ? { ...x, libelle: e.target.value } : x)),
                                })
                              }
                              className="w-full px-2 py-1 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                            />
                          </td>
                          <td className="py-1.5">
                            <input
                              type="number"
                              value={l.honoraires}
                              onChange={(e) =>
                                setEditing({
                                  ...editing,
                                  lignes: editing.lignes.map((x: any, i: number) => (i === idx ? { ...x, honoraires: Number(e.target.value) || 0 } : x)),
                                })
                              }
                              className="w-full px-2 py-1 rounded-lg border border-[#dfe8d5] text-right font-mono bg-[#fafbf8] dark:bg-forest-800"
                            />
                          </td>
                          <td className="py-1.5 text-right">
                            {editing.lignes.length > 1 && (
                              <button
                                type="button"
                                onClick={() =>
                                  setEditing({ ...editing, lignes: editing.lignes.filter((_: any, i: number) => i !== idx) })
                                }
                                className="p-1 text-red-600 cursor-pointer"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot>
                      <tr className="border-t border-[#dfe8d5] font-bold">
                        <td colSpan={2} className="pt-2">Total des honoraires annuels HT</td>
                        <td className="pt-2 text-right font-mono text-pistache-700">{fmtEur(totalDraft)}</td>
                        <td />
                      </tr>
                    </tfoot>
                  </table>
                  <button
                    type="button"
                    onClick={() =>
                      setEditing({ ...editing, lignes: [...editing.lignes, { type: 'conseil', libelle: '', honoraires: 0 }] })
                    }
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-pistache-100 text-pistache-800 font-semibold cursor-pointer"
                  >
                    <Plus className="w-3 h-3" /> Ajouter une ligne
                  </button>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div>
                    <label className="block font-semibold text-[#5c7361] mb-1">Périodicité</label>
                    <select
                      value={editing.periodicite || 'mensuelle'}
                      onChange={(e) => setEditing({ ...editing, periodicite: e.target.value })}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                    >
                      {Object.entries(PERIODICITES).map(([k, v]) => (
                        <option key={k} value={k}>{v}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block font-semibold text-[#5c7361] mb-1">Taux horaire hors forfait (€ HT)</label>
                    <input
                      type="number"
                      value={editing.taux_horaire ?? ''}
                      onChange={(e) => setEditing({ ...editing, taux_horaire: e.target.value ? Number(e.target.value) : null })}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                    />
                  </div>
                  {editing.prospect_id && (
                    <div>
                      <label className="block font-semibold text-[#5c7361] mb-1">Opportunité liée</label>
                      <select
                        value={editing.opportunity_id || ''}
                        onChange={(e) => setEditing({ ...editing, opportunity_id: e.target.value ? Number(e.target.value) : null })}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                      >
                        <option value="">—</option>
                        {opps
                          .filter((o) => o.prospect_id === Number(editing.prospect_id))
                          .map((o) => (
                            <option key={o.id} value={o.id}>{o.titre}</option>
                          ))}
                      </select>
                    </div>
                  )}
                </div>
              </fieldset>

              {/* Signature électronique OpenSign */}
              {editing.id && (
                <ESignaturePanel
                  key={editing.id}
                  companyId={company.id}
                  sourceType="PROPOSITION"
                  sourceId={editing.id}
                  defaultSigner={(() => {
                    if (editing.third_party_id) {
                      const c = clients.find((x) => x.id === Number(editing.third_party_id))
                      return c ? { name: c.contact_name || c.name, email: c.email || '' } : undefined
                    }
                    const p = prospects.find((x) => x.id === Number(editing.prospect_id))
                    return p ? { name: p.contact_nom || p.raison_sociale, email: p.contact_email || p.email || '' } : undefined
                  })()}
                  canSend={editing.statut === 'brouillon' || editing.statut === 'envoyee'}
                  onChanged={() => {
                    load()
                    api.listCrmPropositions(company.id).then((all) => {
                      const fresh = all.find((x: any) => x.id === editing.id)
                      if (fresh) setEditing((cur: any) => (cur && cur.id === fresh.id ? { ...cur, statut: fresh.statut, statut_affiche: fresh.statut_affiche } : cur))
                    }).catch(() => undefined)
                  }}
                  onNotify={onNotify}
                  onError={onError}
                />
              )}

              {/* Réponse du client */}
              {editing.id && editing.statut === 'envoyee' && (
                <div className="rounded-xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#dfe8d5] p-4 space-y-3">
                  <div className="font-bold text-[#14291a] dark:text-white">Décision du client</div>
                  {!refusMode ? (
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => handleDecide(true)}
                        className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-emerald-600 text-white font-semibold hover:bg-emerald-700 cursor-pointer"
                      >
                        <Check className="w-3.5 h-3.5" /> Acceptée
                      </button>
                      <button
                        type="button"
                        onClick={() => setRefusMode(true)}
                        className="px-3.5 py-1.5 rounded-xl border border-red-300 text-red-700 font-semibold hover:bg-red-50 cursor-pointer"
                      >
                        Refusée…
                      </button>
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        placeholder="Motif du refus..."
                        value={motifRefus}
                        onChange={(e) => setMotifRefus(e.target.value)}
                        className="flex-1 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-white"
                      />
                      <button
                        type="button"
                        onClick={() => handleDecide(false)}
                        className="px-3 py-1.5 rounded-lg bg-red-600 text-white font-semibold cursor-pointer"
                      >
                        Confirmer le refus
                      </button>
                      <button type="button" onClick={() => setRefusMode(false)} className="px-2.5 py-1.5 text-[#5c7361] cursor-pointer">
                        Annuler
                      </button>
                    </div>
                  )}
                </div>
              )}

              {/* Conversion proposition acceptée en Facture / Devis */}
              {editing.id && editing.statut === 'acceptee' && (
                <div className="rounded-xl bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 p-4 flex flex-wrap items-center justify-between gap-3">
                  <div className="text-emerald-900 dark:text-emerald-200">
                    <strong>Proposition acceptée</strong> —{' '}
                    {editing.linked_doc_id
                      ? 'Document commercial déjà émis.'
                      : 'Générez la facture d’honoraires ou le devis directement dans le suivi commercial.'}
                  </div>
                  {!editing.linked_doc_id && (
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={() => handleToDoc('FACTURE')}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-700 text-white font-semibold hover:bg-emerald-800 cursor-pointer"
                      >
                        <FileCheck2 className="w-3.5 h-3.5" /> Émettre la facture
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="px-6 py-3.5 border-t border-[#e6ece0] flex flex-wrap items-center justify-end gap-2 bg-[#fafbf8] dark:bg-forest-950/40">
              <button type="button" onClick={() => setEditing(null)} className="px-3.5 py-1.5 rounded-xl text-xs border border-[#dfe8d5] cursor-pointer">
                Fermer
              </button>
              {editing.id && (
                <a
                  href={api.getCrmPropositionPdfUrl(company.id, editing.id)}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold border border-[#dfe8d5] bg-white hover:bg-[#f4f7f0]"
                >
                  <Download className="w-3.5 h-3.5" /> Télécharger PDF
                </a>
              )}
              {modifiable && (
                <button
                  type="button"
                  disabled={!editing.titre?.trim()}
                  onClick={() => handleSave(false)}
                  className="px-3.5 py-1.5 rounded-xl text-xs font-semibold border border-[#dfe8d5] bg-white cursor-pointer disabled:opacity-50"
                >
                  Enregistrer
                </button>
              )}
              {modifiable && editing.statut === 'brouillon' && (
                <button
                  type="button"
                  disabled={!editing.titre?.trim()}
                  onClick={() => handleSave(true)}
                  className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] text-white cursor-pointer disabled:opacity-50"
                >
                  <Send className="w-3.5 h-3.5" /> Marquer envoyée
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
