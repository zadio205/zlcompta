import React, { useEffect, useState } from 'react'
import {
  Building2,
  CheckCircle2,
  Landmark,
  Plus,
  Save,
  Search,
  ShieldCheck,
  Trash2,
  Users,
  Calendar,
  FileText,
  X,
  AlertTriangle,
} from 'lucide-react'
import { nextPeriod } from '../utils/fiscalYear'
import { api, fmtEur } from '../api/client'
import { Company, CompanyAssociate, FiscalYear } from '../types'
import { SiePicker } from '../components/SiePicker'

interface Props {
  company: Company
  fy: FiscalYear
  onReloadCompanies: () => void
}

export const FicheClientPage: React.FC<Props> = ({ company, fy, onReloadCompanies }) => {
  const [tab, setTab] = useState<'IDENTITE' | 'DIRIGEANT' | 'EXERCICES'>('IDENTITE')
  const [profile, setProfile] = useState<any>(null)
  const [draft, setDraft] = useState<any>(null)
  const [associates, setAssociates] = useState<CompanyAssociate[]>([])
  const [saving, setSaving] = useState(false)
  const [inseeLoading, setInseeLoading] = useState(false)
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')

  // Création d'un nouvel exercice fiscal
  const [newFyYear, setNewFyYear] = useState<string>(String((fy?.millesime || 2025) + 1))
  const [newFyStart, setNewFyStart] = useState<string>(`${(fy?.millesime || 2025) + 1}-01-01`)
  const [newFyEnd, setNewFyEnd] = useState<string>(`${(fy?.millesime || 2025) + 1}-12-31`)

  const load = async () => {
    try {
      const p = await api.getCompanyProfile(company.id)
      setProfile(p)
      setDraft({
        name: p.name || '',
        siren: p.siren || '',
        siret: p.siret || '',
        tva_intracom: p.tva_intracom || '',
        ape_code: p.ape_code || '',
        legal_form: p.legal_form || 'SAS',
        tax_regime: p.tax_regime || 'REEL_NORMAL',
        tax_system: p.tax_system || 'IS',
        tva_regime: p.tva_regime || 'CA3_MENSUEL',
        address: p.address || '',
        postal_code: p.postal_code || '',
        city: p.city || '',
        capital_social: p.capital_social ?? 0,
        reduced_rate_capital: p.reduced_rate_capital !== false,
        iban: p.iban || '',
        bic: p.bic || '',
        rof_is: p.rof_is || 'IS1',
        rof_tva: p.rof_tva || 'TVA1',
        rof_cvae: p.rof_cvae || 'CVAE1',
        rcs_city: p.rcs_city || '',
        creation_date: p.creation_date || '',
        activity_description: p.activity_description || '',
        director_name: p.director_name || '',
        director_email: p.director_email || '',
        director_phone: p.director_phone || '',
        sie_name: p.sie_name || '',
        sie_id: p.sie_id || '',
        tax_file_number: p.tax_file_number || '',
        tax_file_key: p.tax_file_key || '',
        mission_type: p.mission_type || 'PRESENTATION',
        mission_fee_annual: p.mission_fee_annual ?? 0,
        kyc_status: p.kyc_status || 'A_COMPLETER',
        internal_notes: p.internal_notes || '',
      })
      setAssociates(p.associates || [])
      const lastEnd = (p.fiscal_years || []).map((f: FiscalYear) => f.end_date).sort().pop()
      if (lastEnd) {
        const next = nextPeriod(lastEnd)
        setNewFyYear(next.end.slice(0, 4))
        setNewFyStart(next.start)
        setNewFyEnd(next.end)
      }
    } catch (err: any) {
      setErrMsg(err.message)
    }
  }

  useEffect(() => {
    setMsg('')
    setErrMsg('')
    load()
  }, [company.id])

  const totalSharesPct = Math.round(associates.reduce((s, a) => s + (Number(a.shares_pct) || 0), 0) * 100) / 100

  const handleEnrichInsee = async () => {
    if (!draft?.siren) return
    setInseeLoading(true)
    setErrMsg('')
    try {
      const res = await api.inseeLookup(draft.siren)
      if (!res?.found) {
        setErrMsg(res?.error || 'Aucune entreprise officielle trouvée dans la base INSEE / RNE pour ce SIREN.')
        return
      }
      setDraft((prev: any) => ({
        ...prev,
        name: res.name || prev.name,
        siren: res.siren || prev.siren,
        siret: res.siret || prev.siret,
        tva_intracom: res.tva_intracom || prev.tva_intracom,
        legal_form: res.legal_form || prev.legal_form,
        ape_code: res.ape_code || prev.ape_code,
        address: res.address || prev.address,
        postal_code: res.postal_code || prev.postal_code,
        city: res.city || prev.city,
        rcs_city: res.rcs_city || prev.rcs_city,
        director_name: res.director_name || prev.director_name,
      }))
      setMsg(`Données officielles INSEE / RNE appliquées (${res.name} • TVA ${res.tva_intracom}) ✓`)
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setInseeLoading(false)
    }
  }

  const handleSave = async (e?: React.FormEvent) => {
    e?.preventDefault()
    if (!draft) return
    setSaving(true)
    setMsg('')
    setErrMsg('')
    try {
      const payload = {
        ...draft,
        capital_social: Number(draft.capital_social) || 0,
        mission_fee_annual: Number(draft.mission_fee_annual) || 0,
        creation_date: draft.creation_date ? draft.creation_date : null,
        associates,
      }
      const updated = await api.updateCompanyProfile(company.id, payload)
      setProfile(updated)
      setMsg('Fiche client enregistrée & scellée dans la Piste d’Audit Fiable (PAF) ✓')
      onReloadCompanies()
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setSaving(false)
    }
  }

  const handleAddAssociate = () => {
    const remaining = Math.max(0, Math.round((100 - totalSharesPct) * 100) / 100)
    setAssociates((prev) => [
      ...prev,
      {
        name: '',
        role: 'Associé',
        shares_pct: remaining,
        shares_count: Math.round(remaining * 10),
        capital_amount: Math.round(((Number(draft?.capital_social) || 0) * remaining) / 100),
      },
    ])
  }

  const handleUpdateAssociate = (idx: number, patch: Partial<CompanyAssociate>) => {
    setAssociates((prev) =>
      prev.map((a, i) => {
        if (i !== idx) return a
        const next = { ...a, ...patch }
        if (patch.shares_pct !== undefined && draft) {
          next.capital_amount = Math.round(((Number(draft.capital_social) || 0) * Number(patch.shares_pct)) / 100)
        }
        return next
      })
    )
  }

  const handleCreateFiscalYear = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg('')
    setErrMsg('')
    try {
      const yr = parseInt(newFyYear, 10)
      await api.createFiscalYear(company.id, {
        label: `Exercice ${yr}`,
        millesime: yr,
        start_date: newFyStart,
        end_date: newFyEnd,
      })
      setMsg(`Exercice ${yr} ouvert avec succès ✓`)
      await load()
      onReloadCompanies()
    } catch (err: any) {
      setErrMsg(err.message)
    }
  }

  if (!profile || !draft) {
    return <div className="p-6 text-sm text-[#5c7361]">Chargement de la fiche client...</div>
  }

  const regimeBadge =
    draft.tax_regime === 'REEL_NORMAL'
      ? 'Réel Normal (2050)'
      : draft.tax_regime === 'REEL_SIMPLIFIE'
        ? 'Réel Simplifié (2033)'
        : draft.tax_regime === 'BNC'
          ? 'BNC (2035)'
          : 'SCI (2072)'

  return (
    <div className="space-y-4">
      {/* En-tête compact & actions principales */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 flex-wrap">
          <div className="w-10 h-10 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-pistache-300 dark:text-forest-950 flex items-center justify-center font-bold text-sm">
            {draft.name.slice(0, 2).toUpperCase()}
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h1 className="text-lg font-bold text-[#14291a] dark:text-white tracking-tight">
                Fiche Client — {draft.name}
              </h1>
              <span className="px-2 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 text-[11px] font-bold">
                {draft.legal_form} • {regimeBadge} • {draft.tax_system}
              </span>
              <span
                className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                  draft.kyc_status === 'VALIDE'
                    ? 'bg-emerald-100 text-emerald-800'
                    : draft.kyc_status === 'EN_COURS'
                      ? 'bg-amber-100 text-amber-800'
                      : 'bg-red-100 text-red-700'
                }`}
              >
                KYC : {draft.kyc_status}
              </span>
            </div>
            <div className="text-xs text-[#5c7361] num mt-0.5">
              SIREN {draft.siren} • SIRET {draft.siret} • TVA {draft.tva_intracom || '—'} • ROF {draft.rof_is} / {draft.rof_tva}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            onClick={handleEnrichInsee}
            disabled={inseeLoading}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-800 text-xs font-semibold hover:bg-[#f4f7f0] cursor-pointer"
          >
            <Search className="w-3.5 h-3.5 text-pistache-700" />
            {inseeLoading ? 'Recherche...' : 'Enrichir INSEE'}
          </button>
          <button
            type="button"
            onClick={() => handleSave()}
            disabled={saving}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold cursor-pointer hover:opacity-95 disabled:opacity-50"
          >
            <Save className="w-3.5 h-3.5" />
            {saving ? 'Enregistrement...' : 'Enregistrer la fiche'}
          </button>
        </div>
      </div>

      {msg && (
        <div className="px-3.5 py-2.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200 flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4 text-pistache-600" /> {msg}
          </span>
          <button onClick={() => setMsg('')} className="cursor-pointer opacity-70 hover:opacity-100">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
      {errMsg && (
        <div className="px-3.5 py-2.5 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-xs font-semibold text-red-800 dark:text-red-300 flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5">
            <AlertTriangle className="w-4 h-4 text-red-600" /> {errMsg}
          </span>
          <button onClick={() => setErrMsg('')} className="cursor-pointer opacity-70 hover:opacity-100">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* KPIs rapides du dossier */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-3.5">
          <div className="text-[11px] text-[#5c7361]">Capital social</div>
          <div className="num text-base font-extrabold mt-0.5">{fmtEur(Number(draft.capital_social || 0))}</div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-3.5">
          <div className="text-[11px] text-[#5c7361]">Écritures / Tiers CRM</div>
          <div className="num text-base font-extrabold mt-0.5">
            {profile.stats?.entries_count ?? 0} écr. • {profile.stats?.third_parties_count ?? 0} tiers
          </div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-3.5">
          <div className="text-[11px] text-[#5c7361]">Honoraires mission HT / an</div>
          <div className="num text-base font-extrabold text-pistache-700 dark:text-pistache-400 mt-0.5">
            {fmtEur(Number(draft.mission_fee_annual || 0))}
          </div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-3.5">
          <div className="text-[11px] text-[#5c7361]">Dernier fichier EDI</div>
          <div className="num text-sm font-bold mt-1 truncate">
            {profile.stats?.last_edi_status ? `${profile.stats.last_edi_label || profile.stats.last_edi_status} (${profile.stats.last_edi_ref})` : 'Aucun fichier'}
          </div>
        </div>
      </div>

      {/* Onglets de la fiche client */}
      <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-xs">
        {(
          [
            ['IDENTITE', 'Identité & Fiscalité', <Building2 className="w-3.5 h-3.5" />],
            ['DIRIGEANT', `Dirigeant, Associés (${associates.length}) & Banque`, <Users className="w-3.5 h-3.5" />],
            ['EXERCICES', `Exercices (${profile.fiscal_years?.length || 0}) & Mission`, <Calendar className="w-3.5 h-3.5" />],
          ] as const
        ).map(([id, lbl, icon]) => (
          <button
            key={id}
            onClick={() => setTab(id)}
            className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg font-semibold cursor-pointer ${
              tab === id ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            {icon} {lbl}
          </button>
        ))}
      </div>

      {/* === TAB 1 : IDENTITÉ LÉGALE & PARAMÉTRAGE FISCAL === */}
      {tab === 'IDENTITE' && (
        <form onSubmit={handleSave} className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3.5 shadow-xs">
            <h2 className="text-sm font-bold flex items-center gap-2 text-[#14291a] dark:text-white">
              <Building2 className="w-4 h-4 text-pistache-600" />
              Identité Juridique & Coordonnées
            </h2>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div className="sm:col-span-2">
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Raison sociale</label>
                <input
                  required
                  value={draft.name}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Forme juridique</label>
                <select
                  value={draft.legal_form}
                  onChange={(e) => setDraft({ ...draft, legal_form: e.target.value })}
                  className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                >
                  {['SAS', 'SASU', 'SARL', 'EURL', 'SCI', 'EI', 'SELARL', 'SA', 'SNC'].map((lf) => (
                    <option key={lf} value={lf}>
                      {lf}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">SIREN (9 chiffres)</label>
                <input
                  required
                  maxLength={9}
                  value={draft.siren}
                  onChange={(e) => setDraft({ ...draft, siren: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">SIRET (14 chiffres)</label>
                <input
                  required
                  maxLength={14}
                  value={draft.siret}
                  onChange={(e) => setDraft({ ...draft, siret: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">TVA Intracommunautaire</label>
                <input
                  value={draft.tva_intracom}
                  onChange={(e) => setDraft({ ...draft, tva_intracom: e.target.value })}
                  placeholder="Auto si vide"
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Code APE / NAF</label>
                <input
                  value={draft.ape_code}
                  onChange={(e) => setDraft({ ...draft, ape_code: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Greffe / RCS</label>
                <input
                  value={draft.rcs_city}
                  onChange={(e) => setDraft({ ...draft, rcs_city: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date création</label>
                <input
                  type="date"
                  value={draft.creation_date || ''}
                  onChange={(e) => setDraft({ ...draft, creation_date: e.target.value })}
                  className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Capital social (€)</label>
                <input
                  type="number"
                  step="0.01"
                  value={draft.capital_social}
                  onChange={(e) => setDraft({ ...draft, capital_social: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
            </div>

            <div>
              <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Activité principale / Objet social</label>
              <input
                value={draft.activity_description}
                onChange={(e) => setDraft({ ...draft, activity_description: e.target.value })}
                placeholder="Ex: Conseil en ingénierie, prestations informatiques..."
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-6 gap-3">
              <div className="sm:col-span-3">
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Adresse du siège social</label>
                <input
                  value={draft.address}
                  onChange={(e) => setDraft({ ...draft, address: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div className="sm:col-span-1">
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">CP</label>
                <input
                  value={draft.postal_code}
                  onChange={(e) => setDraft({ ...draft, postal_code: e.target.value })}
                  className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Ville</label>
                <input
                  value={draft.city}
                  onChange={(e) => setDraft({ ...draft, city: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
            </div>
          </div>

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3.5 shadow-xs">
            <h2 className="text-sm font-bold flex items-center gap-2 text-[#14291a] dark:text-white">
              <ShieldCheck className="w-4 h-4 text-pistache-600" />
              Paramétrage Fiscal, Liasses & EDI DGFiP
            </h2>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Régime fiscal (Liasse)</label>
                <select
                  value={draft.tax_regime}
                  onChange={(e) => setDraft({ ...draft, tax_regime: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                >
                  <option value="REEL_NORMAL">BIC / IS — Réel Normal (2050–2059)</option>
                  <option value="REEL_SIMPLIFIE">BIC / IS — Réel Simplifié (2033-A..G)</option>
                  <option value="BNC">BNC — Déclaration Contrôlée (2035)</option>
                  <option value="SCI">SCI — Revenus Fonciers (2072-S / 2072-C)</option>
                </select>
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Système d'imposition</label>
                <select
                  value={draft.tax_system}
                  onChange={(e) => setDraft({ ...draft, tax_system: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                >
                  <option value="IS">Impôt sur les Sociétés (IS — 2065-SD)</option>
                  <option value="IR">Impôt sur le Revenu (IR — BIC / BNC / SCI)</option>
                </select>
                {draft.tax_system === 'IS' && (
                  <label className="flex items-start gap-1.5 mt-1.5 text-[11px] cursor-pointer">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={draft.reduced_rate_capital}
                      onChange={(e) => setDraft({ ...draft, reduced_rate_capital: e.target.checked })}
                    />
                    Capital libéré et détenu à 75 % au moins par des personnes physiques (condition du taux réduit de 15 %)
                  </label>
                )}
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
              <div className="sm:col-span-2">
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Régime TVA</label>
                <select
                  value={draft.tva_regime}
                  onChange={(e) => setDraft({ ...draft, tva_regime: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                >
                  <option value="CA3_MENSUEL">Réel Normal — CA3 Mensuelle</option>
                  <option value="CA3_TRIMESTRIEL">Réel Normal — CA3 Trimestrielle</option>
                  <option value="CA12">Réel Simplifié — CA12, puis CA3 trimestrielle dès 2027</option>
                  <option value="CA12_MENSUEL">Réel Simplifié — CA12, puis CA3 mensuelle dès 2027</option>
                  <option value="FRANCHISE">Franchise en base de TVA</option>
                </select>
                {draft.tva_regime.startsWith('CA12') && (
                  <p className="mt-1 text-[10px] text-[#5c7361]">
                    La CA12 reste pour les exercices ouverts avant le 1er janvier 2027, même en retard. Les suivants passent seuls en CA3.
                  </p>
                )}
              </div>
              <div>
                <label htmlFor="tax-file-number" className="block text-[10px] font-semibold text-[#5c7361] mb-1">
                  N° de dossier au SIE
                </label>
                <input
                  id="tax-file-number"
                  maxLength={15}
                  value={draft.tax_file_number}
                  onChange={(e) => setDraft({ ...draft, tax_file_number: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label htmlFor="tax-file-key" className="block text-[10px] font-semibold text-[#5c7361] mb-1">
                  Clé
                </label>
                <input
                  id="tax-file-key"
                  maxLength={3}
                  value={draft.tax_file_key}
                  onChange={(e) => setDraft({ ...draft, tax_file_key: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
            </div>

            <SiePicker
              companyId={company.id}
              postalCode={draft.postal_code}
              sieId={draft.sie_id}
              sieName={draft.sie_name}
              onChange={(o) => setDraft((prev: any) => ({ ...prev, sie_id: o?.id || '', sie_name: o?.name || '' }))}
            />

            <div className="grid grid-cols-3 gap-3">
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">ROF Résultat (TDFC)</label>
                <input
                  value={draft.rof_is}
                  onChange={(e) => setDraft({ ...draft, rof_is: e.target.value })}
                  placeholder="IS1 / BIC1 / BNC1 / RF1"
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">ROF TVA</label>
                <input
                  value={draft.rof_tva}
                  onChange={(e) => setDraft({ ...draft, rof_tva: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">ROF CVAE</label>
                <input
                  value={draft.rof_cvae}
                  onChange={(e) => setDraft({ ...draft, rof_cvae: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
            </div>

            <div className="p-3.5 rounded-xl bg-pistache-50/70 dark:bg-pistache-500/10 border border-pistache-200 dark:border-pistache-500/25 text-[11px] text-[#445949] dark:text-slate-300">
              Le régime fiscal et le ROF renseignés ici pilotent automatiquement le pack de formulaires affiché dans{' '}
              <strong>Plaquette CERFA</strong> et <strong>Liasse & Télétransmission EDI-TDFC</strong>.
            </div>
          </div>
        </form>
      )}

      {/* === TAB 2 : DIRIGEANT, ASSOCIÉS & BANQUE === */}
      {tab === 'DIRIGEANT' && (
        <div className="space-y-4 text-xs">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3 shadow-xs">
              <h2 className="text-sm font-bold flex items-center gap-2">
                <Users className="w-4 h-4 text-pistache-600" /> Dirigeant / Représentant légal
              </h2>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Nom & Prénom</label>
                  <input
                    value={draft.director_name}
                    onChange={(e) => setDraft({ ...draft, director_name: e.target.value })}
                    placeholder="Ex: Jean-Luc Moreau"
                    className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Email dirigeant</label>
                  <input
                    type="email"
                    value={draft.director_email}
                    onChange={(e) => setDraft({ ...draft, director_email: e.target.value })}
                    placeholder="dirigeant@entreprise.fr"
                    className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Téléphone</label>
                  <input
                    value={draft.director_phone}
                    onChange={(e) => setDraft({ ...draft, director_phone: e.target.value })}
                    placeholder="06 12 34 56 78"
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
              </div>
            </div>

            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3 shadow-xs">
              <h2 className="text-sm font-bold flex items-center gap-2">
                <Landmark className="w-4 h-4 text-pistache-600" /> Coordonnées Bancaires (Mandat SEPA B2B / EDI-PAIEMENT)
              </h2>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="sm:col-span-2">
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">IBAN</label>
                  <input
                    value={draft.iban}
                    onChange={(e) => setDraft({ ...draft, iban: e.target.value })}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">BIC</label>
                  <input
                    value={draft.bic}
                    onChange={(e) => setDraft({ ...draft, bic: e.target.value })}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Table de répartition du capital / associés (2059-F, 2033-F, 2072-S-A2) */}
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-bold">Associés / Actionnaires (≥ 10 % — Tableaux 2059-F, 2033-F, 2072-S-A2)</h2>
                <p className="text-[11px] text-[#5c7361]">
                  Total détenu :{' '}
                  <strong className={`num ${totalSharesPct > 100 ? 'text-red-600' : 'text-pistache-700'}`}>
                    {totalSharesPct} %
                  </strong>
                </p>
              </div>
              <button
                type="button"
                onClick={handleAddAssociate}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 font-semibold cursor-pointer hover:bg-pistache-200"
              >
                <Plus className="w-3.5 h-3.5" /> Ajouter un associé
              </button>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                  <tr>
                    <th className="px-3 py-2 text-left">Nom / Raison sociale</th>
                    <th className="px-3 py-2 text-left w-36">Qualité</th>
                    <th className="px-3 py-2 text-right w-28">Détention (%)</th>
                    <th className="px-3 py-2 text-right w-28">Nb Parts</th>
                    <th className="px-3 py-2 text-right w-32">Montant (€)</th>
                    <th className="px-3 py-2 text-right w-14"></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {associates.length === 0 && (
                    <tr>
                      <td colSpan={6} className="px-3 py-3 text-[#5c7361]">
                        Aucun associé renseigné. Ils sont repris dans le tableau 2059-F et l'annexe.
                      </td>
                    </tr>
                  )}
                  {associates.map((a, idx) => (
                    <tr key={idx}>
                      <td className="px-2 py-1.5">
                        <input
                          value={a.name}
                          onChange={(e) => handleUpdateAssociate(idx, { name: e.target.value })}
                          placeholder="Nom de l'associé"
                          className="w-full px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="px-2 py-1.5">
                        <input
                          value={a.role}
                          onChange={(e) => handleUpdateAssociate(idx, { role: e.target.value })}
                          className="w-full px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="px-2 py-1.5">
                        <input
                          type="number"
                          step="0.01"
                          min="0"
                          max="100"
                          value={a.shares_pct}
                          onChange={(e) => handleUpdateAssociate(idx, { shares_pct: parseFloat(e.target.value) || 0 })}
                          className="w-full num text-right px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                        />
                      </td>
                      <td className="px-2 py-1.5">
                        <input
                          type="number"
                          value={a.shares_count}
                          onChange={(e) => handleUpdateAssociate(idx, { shares_count: parseInt(e.target.value, 10) || 0 })}
                          className="w-full num text-right px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="px-3 py-1.5 num text-right font-semibold">{fmtEur(a.capital_amount)}</td>
                      <td className="px-2 py-1.5 text-right">
                        <button
                          type="button"
                          onClick={() => setAssociates((prev) => prev.filter((_, i) => i !== idx))}
                          className="p-1.5 rounded-lg text-red-600 hover:bg-red-50 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* === TAB 3 : EXERCICES FISCAUX, MISSION CABINET & NOTES === */}
      {tab === 'EXERCICES' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 shadow-xs">
            <h2 className="text-sm font-bold flex items-center gap-2">
              <Calendar className="w-4 h-4 text-pistache-600" /> Exercices Fiscaux du Dossier
            </h2>
            <div className="space-y-2">
              {(profile.fiscal_years || []).map((f: FiscalYear) => (
                <div
                  key={f.id}
                  className="p-3 rounded-xl border border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-950/40 flex items-center justify-between gap-2"
                >
                  <div>
                    <div className="font-bold text-[#14291a] dark:text-white">
                      {f.label} <span className="num text-[#5c7361] font-normal">({f.start_date} → {f.end_date})</span>
                    </div>
                    <div className="text-[10px] text-[#5c7361]">Millésime {f.millesime} • {f.pcg_version}</div>
                  </div>
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                      f.is_closed ? 'bg-[#14291a] text-pistache-300' : 'bg-pistache-100 text-pistache-900'
                    }`}
                  >
                    {f.is_closed ? 'Clôturé 🔒' : 'Ouvert'}
                  </span>
                </div>
              ))}
            </div>

            <form onSubmit={handleCreateFiscalYear} className="pt-3 border-t border-[#eef3e8] dark:border-forest-800 space-y-2.5">
              <div className="font-bold text-xs">Ouvrir un nouvel exercice</div>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="block text-[10px] text-[#5c7361] mb-1">Millésime</label>
                  <input
                    type="number"
                    value={newFyYear}
                    onChange={(e) => {
                      setNewFyYear(e.target.value)
                      if (e.target.value.length === 4) {
                        setNewFyStart(`${e.target.value}-01-01`)
                        setNewFyEnd(`${e.target.value}-12-31`)
                      }
                    }}
                    className="w-full num px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block text-[10px] text-[#5c7361] mb-1">Début</label>
                  <input
                    type="date"
                    value={newFyStart}
                    onChange={(e) => setNewFyStart(e.target.value)}
                    className="w-full num px-2 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block text-[10px] text-[#5c7361] mb-1">Clôture</label>
                  <input
                    type="date"
                    value={newFyEnd}
                    onChange={(e) => setNewFyEnd(e.target.value)}
                    className="w-full num px-2 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
              </div>
              <button
                type="submit"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" /> Créer l'exercice {newFyYear}
              </button>
            </form>
          </div>

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3.5 shadow-xs">
            <h2 className="text-sm font-bold flex items-center gap-2">
              <FileText className="w-4 h-4 text-pistache-600" /> Lettre de Mission OEC, KYC & Notes Permanentes
            </h2>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Mission OEC</label>
                <select
                  value={draft.mission_type}
                  onChange={(e) => setDraft({ ...draft, mission_type: e.target.value })}
                  className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                >
                  <option value="PRESENTATION">Présentation (NP 2300)</option>
                  <option value="EXAMEN_LIMITE">Examen limité (NP 2400)</option>
                  <option value="AUDIT">Audit contractuel</option>
                  <option value="SOCIAL_JURIDIQUE">Full Service (Compta + Social)</option>
                </select>
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Honoraires HT / an (€)</label>
                <input
                  type="number"
                  step="50"
                  value={draft.mission_fee_annual}
                  onChange={(e) => setDraft({ ...draft, mission_fee_annual: e.target.value })}
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Statut KYC / LAB-FT</label>
                <select
                  value={draft.kyc_status}
                  onChange={(e) => setDraft({ ...draft, kyc_status: e.target.value })}
                  className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                >
                  <option value="VALIDE">Validé (Conforme)</option>
                  <option value="EN_COURS">En cours de revue</option>
                  <option value="A_COMPLETER">Pièces à compléter</option>
                </select>
              </div>
            </div>

            <div>
              <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Notes permanentes du dossier cabinet</label>
              <textarea
                rows={6}
                value={draft.internal_notes}
                onChange={(e) => setDraft({ ...draft, internal_notes: e.target.value })}
                placeholder="Spécificités comptables, options fiscales, conventions réglementées, contacts..."
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
