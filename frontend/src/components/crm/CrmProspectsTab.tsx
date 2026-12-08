import React, { useEffect, useRef, useState } from 'react'
import {
  ArrowRightCircle,
  CheckCircle2,
  Plus,
  Search,
  ShieldAlert,
  Sparkles,
  Upload,
  X,
} from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, LocalUser } from '../../types'

interface Props {
  company: Company
  users: LocalUser[]
  onNotify: (msg: string) => void
  onError: (msg: string) => void
  onClientConverted?: () => void
}

const ORIGINES: Record<string, string> = {
  recommandation: 'Recommandation',
  site_web: 'Site web',
  reseau: 'Réseau / LinkedIn',
  salon: 'Salon / Événement',
  prospection: 'Prospection directe',
  partenaire: 'Partenaire',
  autre: 'Autre',
}

const QUALIFICATIONS: Record<string, { label: string; cls: string }> = {
  froid: { label: 'Froid', cls: 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300' },
  tiede: { label: 'Tiède', cls: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300' },
  chaud: { label: 'Chaud', cls: 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300' },
}

const STATUTS: Record<string, { label: string; cls: string }> = {
  actif: { label: 'Actif', cls: 'bg-pistache-100 text-pistache-800 dark:bg-pistache-500/20 dark:text-pistache-300' },
  converti: { label: 'Converti', cls: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300' },
  abandonne: { label: 'Abandonné', cls: 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400' },
}

const FORMES = ['SAS', 'SASU', 'SARL', 'EURL', 'SA', 'SCI', 'EI', 'SELARL', 'Association']

export const CrmProspectsTab: React.FC<Props> = ({ company, users, onNotify, onError, onClientConverted }) => {
  const [rows, setRows] = useState<any[]>([])
  const [search, setSearch] = useState('')
  const [statut, setStatut] = useState('actif')
  const [qualification, setQualification] = useState('')
  const [responsableId, setResponsableId] = useState('')
  const [editing, setEditing] = useState<any | null>(null)
  const [stages, setStages] = useState<any[]>([])
  const [prospectOpps, setProspectOpps] = useState<any[]>([])
  const [prospectActs, setProspectActs] = useState<any[]>([])
  const [showNewOpp, setShowNewOpp] = useState(false)
  const [oppDraft, setOppDraft] = useState({ titre: '', montant_ht: '4800', probabilite: '25', date_prevue: '', stage_id: '' })
  const [convertModal, setConvertModal] = useState<{ prospect: any; candidates: any[]; selectedId: string } | null>(null)
  const [confirmRgpd, setConfirmRgpd] = useState(false)
  const fileRef = useRef<HTMLInputElement | null>(null)

  const load = () => {
    api
      .listCrmProspects(company.id, {
        search: search || undefined,
        statut: statut || undefined,
        qualification: qualification || undefined,
        responsable_id: responsableId ? Number(responsableId) : undefined,
      })
      .then(setRows)
      .catch((e) => onError(e.message))
  }

  useEffect(() => {
    load()
    api.getCrmPipeline(company.id).then((res) => setStages(res.stages || [])).catch(() => {})
  }, [company.id, search, statut, qualification, responsableId])

  const openFiche = async (p: any) => {
    setConfirmRgpd(false)
    setShowNewOpp(false)
    setEditing({
      raison_sociale: '',
      siren: '',
      siret: '',
      forme_juridique: 'SAS',
      naf: '',
      adresse: '',
      code_postal: '',
      ville: '',
      territoire: 'FRM',
      email: '',
      telephone: '',
      contact_nom: '',
      contact_fonction: '',
      contact_email: '',
      origine: 'autre',
      qualification: 'froid',
      statut: 'actif',
      responsable_id: users[0]?.id || null,
      notes: '',
      ...p,
    })
    if (p.id) {
      const [opps, actRes] = await Promise.all([
        api.listCrmOpportunities(company.id, p.id),
        api.getCrmActivities(company.id, { prospect_id: p.id }),
      ])
      setProspectOpps(opps)
      setProspectActs(actRes.activities || [])
    } else {
      setProspectOpps([])
      setProspectActs([])
    }
  }

  const handleInseeEnrich = async () => {
    if (!editing) return
    const q = (editing.siren || editing.raison_sociale || '').trim()
    if (!q) return
    try {
      const res = await api.inseeLookup(q)
      if (!res?.found) {
        onError(res?.error || 'Aucune entreprise officielle trouvée dans la base INSEE / RNE.')
        return
      }
      setEditing((prev: any) => ({
        ...prev,
        raison_sociale: res.name || prev.raison_sociale,
        siren: res.siren || prev.siren,
        siret: res.siret || prev.siret,
        adresse: res.address || prev.adresse,
        code_postal: res.postal_code || prev.code_postal,
        ville: res.city || prev.ville,
        code_naf: res.ape_code || prev.code_naf,
      }))
      onNotify(`Données officielles INSEE / RNE chargées : ${res.name} ✓`)
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleSave = async () => {
    if (!editing?.raison_sociale?.trim()) return
    try {
      const payload = {
        ...editing,
        responsable_id: editing.responsable_id ? Number(editing.responsable_id) : null,
      }
      const saved = editing.id
        ? await api.updateCrmProspect(company.id, editing.id, payload)
        : await api.createCrmProspect(company.id, payload)
      onNotify(editing.id ? 'Prospect mis à jour ✓' : 'Prospect créé ✓')
      setEditing(saved)
      load()
      if (!editing.id) {
        const opps = await api.listCrmOpportunities(company.id, saved.id)
        setProspectOpps(opps)
      }
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleCreateOpp = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editing?.id || !oppDraft.titre.trim()) return
    const activeStage = oppDraft.stage_id ? Number(oppDraft.stage_id) : stages.find((s) => s.active)?.id
    if (!activeStage) return
    try {
      await api.createCrmOpportunity(company.id, {
        prospect_id: editing.id,
        stage_id: activeStage,
        titre: oppDraft.titre.trim(),
        montant_ht: parseFloat(oppDraft.montant_ht) || 0,
        probabilite: parseInt(oppDraft.probabilite, 10) || 25,
        date_prevue: oppDraft.date_prevue || null,
        responsable_id: editing.responsable_id || users[0]?.id || null,
      })
      setShowNewOpp(false)
      setOppDraft({ titre: '', montant_ht: '4800', probabilite: '25', date_prevue: '', stage_id: '' })
      setProspectOpps(await api.listCrmOpportunities(company.id, editing.id))
      onNotify('Opportunité ajoutée au pipeline ✓')
    } catch (err: any) {
      onError(err.message)
    }
  }

  const openConvert = async (prospect: any) => {
    try {
      const res = await api.getCrmProspectCandidates(company.id, prospect.id)
      const candidates = res.candidates || []
      const sameSiren = candidates.find((c: any) => c.motif === 'siren')
      setConvertModal({ prospect, candidates, selectedId: sameSiren ? String(sameSiren.id) : '' })
    } catch (e: any) {
      onError(e.message)
    }
  }

  const confirmConvert = async () => {
    if (!convertModal) return
    try {
      const res = await api.convertCrmProspect(
        company.id,
        convertModal.prospect.id,
        convertModal.selectedId ? Number(convertModal.selectedId) : null
      )
      onNotify(
        res.created
          ? `Prospect converti : fiche client « ${res.name} » créée ✓`
          : `Prospect rattaché au client existant « ${res.name} » ✓`
      )
      setConvertModal(null)
      setEditing(null)
      load()
      onClientConverted?.()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleAnonymize = async () => {
    if (!editing?.id) return
    try {
      await api.anonymizeCrmProspect(company.id, editing.id)
      onNotify('Fiche prospect anonymisée conformément au RGPD ✓')
      setConfirmRgpd(false)
      setEditing(null)
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleImportFile = async (file: File) => {
    try {
      const res = await api.importCrmProspects(company.id, file, users[0]?.id)
      onNotify(
        `Import terminé : ${res.imported} prospect(s) ajouté(s), ${res.skipped_duplicates} doublon(s) ignoré(s).`
      )
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center gap-2.5">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-3.5 h-3.5 text-[#7a8f7e] absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Rechercher une entreprise, un SIREN, une ville, un contact..."
            className="w-full pl-8 pr-3 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
          />
        </div>
        <select
          value={statut}
          onChange={(e) => setStatut(e.target.value)}
          className="px-2.5 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
        >
          <option value="">Tous les statuts</option>
          {Object.entries(STATUTS).map(([k, v]) => (
            <option key={k} value={k}>
              {v.label}
            </option>
          ))}
        </select>
        <select
          value={qualification}
          onChange={(e) => setQualification(e.target.value)}
          className="px-2.5 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
        >
          <option value="">Toutes qualifications</option>
          {Object.entries(QUALIFICATIONS).map(([k, v]) => (
            <option key={k} value={k}>
              {v.label}
            </option>
          ))}
        </select>
        <select
          value={responsableId}
          onChange={(e) => setResponsableId(e.target.value)}
          className="px-2.5 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-xs"
        >
          <option value="">Tous responsables</option>
          {users.map((u) => (
            <option key={u.id} value={u.id}>
              {u.full_name}
            </option>
          ))}
        </select>

        <input
          ref={fileRef}
          type="file"
          accept=".csv,.txt,.xlsx"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) handleImportFile(f)
            e.target.value = ''
          }}
        />
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border border-[#dfe8d5] dark:border-forest-700 hover:bg-[#f4f7f0] dark:hover:bg-forest-800 cursor-pointer"
        >
          <Upload className="w-3.5 h-3.5 text-pistache-700" />
          Importer CSV/Excel
        </button>
        <button
          type="button"
          onClick={() => openFiche({})}
          className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer"
        >
          <Plus className="w-3.5 h-3.5" />
          Nouveau prospect
        </button>
      </div>

      {/* Tableau prospects */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
        {!rows.length ? (
          <div className="p-8 text-center text-xs text-[#5c7361]">
            Aucun prospect correspondant. Créez un prospect ou importez une liste CSV/Excel.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#f6f9f2] dark:bg-forest-800/70 border-b border-[#e6ece0] dark:border-forest-800 text-[#5c7361]">
                  <th className="text-left px-4 py-2.5">Entreprise</th>
                  <th className="text-left px-3 py-2.5">Contact</th>
                  <th className="text-left px-3 py-2.5">Ville</th>
                  <th className="text-left px-3 py-2.5">Origine</th>
                  <th className="text-left px-3 py-2.5">Qualification</th>
                  <th className="text-left px-3 py-2.5">Statut</th>
                  <th className="text-left px-3 py-2.5">Responsable</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {rows.map((p) => (
                  <tr
                    key={p.id}
                    onClick={() => openFiche(p)}
                    className="hover:bg-[#f9fbf6] dark:hover:bg-forest-800/40 cursor-pointer"
                  >
                    <td className="px-4 py-2.5">
                      <span className="font-semibold text-[#14291a] dark:text-white">{p.raison_sociale}</span>
                      {p.siren && <span className="ml-2 font-mono text-[11px] text-[#7a8f7e]">{p.siren}</span>}
                    </td>
                    <td className="px-3 py-2.5">{p.contact_nom || '—'}</td>
                    <td className="px-3 py-2.5">{p.ville || '—'}</td>
                    <td className="px-3 py-2.5">{ORIGINES[p.origine] || p.origine}</td>
                    <td className="px-3 py-2.5">
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${QUALIFICATIONS[p.qualification]?.cls || ''}`}>
                        {QUALIFICATIONS[p.qualification]?.label || p.qualification}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${STATUTS[p.statut]?.cls || ''}`}>
                        {STATUTS[p.statut]?.label || p.statut}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-[#5c7361]">{p.responsable_name || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Modale Fiche Prospect XL */}
      {editing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4">
          <div className="w-full max-w-4xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 shadow-2xl">
            <div className="px-6 py-4 border-b border-[#e6ece0] dark:border-forest-800 flex items-center justify-between sticky top-0 bg-white dark:bg-forest-900 z-10">
              <div>
                <h2 className="text-base font-bold text-[#14291a] dark:text-white">
                  {editing.id ? `Prospect — ${editing.raison_sociale}` : 'Nouveau prospect'}
                </h2>
                {editing.anonymise_le && (
                  <p className="text-[11px] text-amber-700">Fiche anonymisée (RGPD)</p>
                )}
              </div>
              <button
                type="button"
                onClick={() => setEditing(null)}
                className="p-1.5 rounded-lg hover:bg-[#f4f7f0] dark:hover:bg-forest-800 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-5">
              {editing.statut === 'converti' && (
                <div className="p-3 rounded-xl bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 text-xs text-emerald-800 dark:text-emerald-300 flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4" />
                  Prospect converti en fiche client : les champs d'identité sont figés.
                </div>
              )}

              <fieldset disabled={editing.statut === 'converti'} className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">SIREN</label>
                  <div className="flex gap-1.5">
                    <input
                      value={editing.siren || ''}
                      onChange={(e) => setEditing({ ...editing, siren: e.target.value })}
                      placeholder="9 chiffres"
                      className="flex-1 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 font-mono"
                    />
                    <button
                      type="button"
                      onClick={handleInseeEnrich}
                      title="Enrichir via l'annuaire INSEE"
                      className="px-2.5 py-1.5 rounded-lg bg-pistache-100 text-pistache-800 font-semibold hover:bg-pistache-200 cursor-pointer"
                    >
                      <Sparkles className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
                <div className="md:col-span-2">
                  <label className="block font-semibold text-[#5c7361] mb-1">Raison sociale *</label>
                  <input
                    value={editing.raison_sociale || ''}
                    onChange={(e) => setEditing({ ...editing, raison_sociale: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Forme juridique</label>
                  <select
                    value={editing.forme_juridique || ''}
                    onChange={(e) => setEditing({ ...editing, forme_juridique: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  >
                    <option value="">—</option>
                    {FORMES.map((f) => (
                      <option key={f} value={f}>{f}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Ville</label>
                  <input
                    value={editing.ville || ''}
                    onChange={(e) => setEditing({ ...editing, ville: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Origine</label>
                  <select
                    value={editing.origine || 'autre'}
                    onChange={(e) => setEditing({ ...editing, origine: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  >
                    {Object.entries(ORIGINES).map(([k, v]) => (
                      <option key={k} value={k}>{v}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">E-mail entreprise</label>
                  <input
                    value={editing.email || ''}
                    onChange={(e) => setEditing({ ...editing, email: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Téléphone</label>
                  <input
                    value={editing.telephone || ''}
                    onChange={(e) => setEditing({ ...editing, telephone: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Qualification</label>
                  <select
                    value={editing.qualification || 'froid'}
                    onChange={(e) => setEditing({ ...editing, qualification: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  >
                    {Object.entries(QUALIFICATIONS).map(([k, v]) => (
                      <option key={k} value={k}>{v.label}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Contact principal</label>
                  <input
                    value={editing.contact_nom || ''}
                    onChange={(e) => setEditing({ ...editing, contact_nom: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Fonction</label>
                  <input
                    value={editing.contact_fonction || ''}
                    onChange={(e) => setEditing({ ...editing, contact_fonction: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">E-mail du contact</label>
                  <input
                    value={editing.contact_email || ''}
                    onChange={(e) => setEditing({ ...editing, contact_email: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Responsable</label>
                  <select
                    value={editing.responsable_id || ''}
                    onChange={(e) => setEditing({ ...editing, responsable_id: e.target.value ? Number(e.target.value) : null })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  >
                    <option value="">—</option>
                    {users.map((u) => (
                      <option key={u.id} value={u.id}>{u.full_name}</option>
                    ))}
                  </select>
                </div>
                <div className="md:col-span-2">
                  <label className="block font-semibold text-[#5c7361] mb-1">Notes internes (jamais visibles du prospect)</label>
                  <textarea
                    rows={2}
                    value={editing.notes || ''}
                    onChange={(e) => setEditing({ ...editing, notes: e.target.value })}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800"
                  />
                </div>
              </fieldset>

              {/* Opportunités du prospect */}
              {editing.id && (
                <div className="rounded-xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-[#5c7361]">
                      Opportunités ({prospectOpps.length})
                    </h3>
                    {editing.statut !== 'converti' && !showNewOpp && (
                      <button
                        type="button"
                        onClick={() => setShowNewOpp(true)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold bg-pistache-100 text-pistache-800 hover:bg-pistache-200 cursor-pointer"
                      >
                        <Plus className="w-3 h-3" /> Nouvelle opportunité
                      </button>
                    )}
                  </div>

                  {showNewOpp && (
                    <form onSubmit={handleCreateOpp} className="grid grid-cols-1 sm:grid-cols-4 gap-2 p-3 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/70 text-xs">
                      <input
                        required
                        placeholder="Objet (ex. Tenue comptable et bilan)"
                        value={oppDraft.titre}
                        onChange={(e) => setOppDraft({ ...oppDraft, titre: e.target.value })}
                        className="sm:col-span-2 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-900"
                      />
                      <input
                        type="number"
                        placeholder="Honoraires HT/an"
                        value={oppDraft.montant_ht}
                        onChange={(e) => setOppDraft({ ...oppDraft, montant_ht: e.target.value })}
                        className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-900"
                      />
                      <select
                        value={oppDraft.stage_id}
                        onChange={(e) => {
                          const st = stages.find((s) => String(s.id) === e.target.value)
                          setOppDraft({ ...oppDraft, stage_id: e.target.value, probabilite: String(st?.probabilite ?? 25) })
                        }}
                        className="px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-900"
                      >
                        {stages.filter((s) => s.active).map((s) => (
                          <option key={s.id} value={s.id}>{s.nom} ({s.probabilite}%)</option>
                        ))}
                      </select>
                      <div className="sm:col-span-4 flex justify-end gap-2">
                        <button type="button" onClick={() => setShowNewOpp(false)} className="px-3 py-1 rounded-lg text-xs text-[#5c7361] cursor-pointer">
                          Annuler
                        </button>
                        <button type="submit" className="px-3 py-1 rounded-lg text-xs font-semibold bg-[#14291a] text-white cursor-pointer">
                          Créer l'opportunité
                        </button>
                      </div>
                    </form>
                  )}

                  {prospectOpps.length === 0 ? (
                    <div className="text-xs text-[#7a8f7e]">Aucune opportunité rattachée.</div>
                  ) : (
                    <div className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
                      {prospectOpps.map((o) => (
                        <div key={o.id} className="py-2 flex items-center justify-between gap-2">
                          <div>
                            <span className="font-semibold">{o.titre}</span>
                            <span className="ml-2 px-2 py-0.5 rounded-md bg-pistache-100 text-pistache-800 text-[10px] font-semibold">
                              {o.stage_nom}
                            </span>
                          </div>
                          <span className="font-mono font-semibold">
                            {fmtEur(o.montant_ht)} <span className="text-[#7a8f7e] font-normal">({o.probabilite}%)</span>
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Journal activités récentes du prospect */}
              {editing.id && prospectActs.length > 0 && (
                <div className="rounded-xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-2">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-[#5c7361]">
                    Échanges récents ({prospectActs.length})
                  </h3>
                  <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
                    {prospectActs.slice(0, 5).map((a) => (
                      <li key={a.id} className="py-1.5 flex items-center justify-between gap-2">
                        <span className="font-medium">{a.objet}</span>
                        <span className="text-[#7a8f7e] text-[11px]">
                          {a.type_activite} • {new Date(a.debut).toLocaleDateString('fr-FR')}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Confirmation RGPD inline */}
              {confirmRgpd && (
                <div className="p-3.5 rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-200 text-xs space-y-2">
                  <div className="font-semibold text-red-800 dark:text-red-300">
                    Anonymiser définitivement « {editing.raison_sociale} » (RGPD) ?
                  </div>
                  <p className="text-red-700 dark:text-red-300/90">
                    Les coordonnées, notes et contenus d'échanges seront effacés ; les statistiques commerciales sont conservées. Action irréversible.
                  </p>
                  <div className="flex gap-2">
                    <button type="button" onClick={handleAnonymize} className="px-3 py-1 rounded-lg bg-red-600 text-white font-semibold cursor-pointer">
                      Confirmer l'anonymisation
                    </button>
                    <button type="button" onClick={() => setConfirmRgpd(false)} className="px-3 py-1 rounded-lg text-[#5c7361] cursor-pointer">
                      Annuler
                    </button>
                  </div>
                </div>
              )}
            </div>

            {/* Footer modale */}
            <div className="px-6 py-3.5 border-t border-[#e6ece0] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2 bg-[#fafbf8] dark:bg-forest-950/40">
              <div>
                {editing.id && !editing.anonymise_le && (
                  <button
                    type="button"
                    onClick={() => setConfirmRgpd(true)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold text-red-700 hover:bg-red-50 cursor-pointer"
                  >
                    <ShieldAlert className="w-3.5 h-3.5" /> Anonymiser (RGPD)
                  </button>
                )}
              </div>
              <div className="flex items-center gap-2">
                <button type="button" onClick={() => setEditing(null)} className="px-3.5 py-1.5 rounded-xl text-xs font-semibold border border-[#dfe8d5] cursor-pointer">
                  Fermer
                </button>
                {editing.id && editing.statut === 'actif' && (
                  <button
                    type="button"
                    onClick={() => openConvert(editing)}
                    className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold bg-pistache-600 text-white hover:bg-pistache-700 cursor-pointer"
                  >
                    <ArrowRightCircle className="w-3.5 h-3.5" /> Convertir en client
                  </button>
                )}
                {editing.statut !== 'converti' && (
                  <button
                    type="button"
                    disabled={!editing.raison_sociale?.trim()}
                    onClick={handleSave}
                    className="px-4 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer disabled:opacity-50"
                  >
                    Enregistrer
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Modale Conversion Prospect -> Client avec détection doublons */}
      {convertModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 p-6 space-y-4 shadow-2xl">
            <h3 className="text-base font-bold text-[#14291a] dark:text-white">
              Convertir en client — {convertModal.prospect.raison_sociale}
            </h3>
            {convertModal.candidates.length > 0 ? (
              <div className="space-y-2 text-xs">
                <p className="text-[#5c7361]">
                  Des fiches clients proches existent déjà. Souhaitez-vous rattacher ce prospect à un client existant ou créer une nouvelle fiche ?
                </p>
                <label className="flex items-center gap-2 p-2 rounded-lg border border-[#e6ece0] cursor-pointer">
                  <input
                    type="radio"
                    name="conv_target"
                    checked={!convertModal.selectedId}
                    onChange={() => setConvertModal({ ...convertModal, selectedId: '' })}
                  />
                  <span>Créer une nouvelle fiche client</span>
                </label>
                {convertModal.candidates.map((c: any) => (
                  <label key={c.id} className="flex items-center gap-2 p-2 rounded-lg border border-[#e6ece0] cursor-pointer">
                    <input
                      type="radio"
                      name="conv_target"
                      checked={convertModal.selectedId === String(c.id)}
                      onChange={() => setConvertModal({ ...convertModal, selectedId: String(c.id) })}
                    />
                    <span>
                      Rattacher à <strong>{c.name}</strong> {c.siren ? `(${c.siren})` : ''} —{' '}
                      <span className="text-pistache-700">{c.motif === 'siren' ? 'même SIREN' : 'nom proche'}</span>
                    </span>
                  </label>
                ))}
              </div>
            ) : (
              <p className="text-xs text-[#5c7361]">
                Une nouvelle fiche client sera créée dans vos tiers avec l'identité, le SIREN, la TVA intracommunautaire et l'historique d'échanges du prospect.
              </p>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setConvertModal(null)} className="px-3.5 py-1.5 rounded-xl text-xs border border-[#dfe8d5] cursor-pointer">
                Annuler
              </button>
              <button
                type="button"
                onClick={confirmConvert}
                className="px-4 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] text-white hover:opacity-90 cursor-pointer"
              >
                {convertModal.selectedId ? 'Rattacher et convertir' : 'Créer la fiche client'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
