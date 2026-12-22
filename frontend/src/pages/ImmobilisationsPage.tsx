import React, { useEffect, useState } from 'react'
import { Download, Plus, CheckCircle2, AlertTriangle, ArrowRightLeft, Upload, Sparkles, X } from 'lucide-react'
import { vatRateFor } from '../utils/tvaRates'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

export const ImmobilisationsPage: React.FC<Props> = ({ company, fy }) => {
  const [data, setData] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const [name, setName] = useState('')
  const [acc, setAcc] = useState('218300')
  const [val, setVal] = useState('')
  const [years, setYears] = useState('5')
  const [method, setMethod] = useState('DEROGATOIRE')

  // Modal de Cession / Mise au rebut (remplace toute boîte native navigateur)
  const [disposeTarget, setDisposeTarget] = useState<any | null>(null)
  const [disposeType, setDisposeType] = useState<'CESSION' | 'REBUT'>('CESSION')
  const [disposeDate, setDisposeDate] = useState(fy.end_date)
  const [disposePrice, setDisposePrice] = useState('5000')
  const localVatRate = vatRateFor(company)
  const [disposeTva, setDisposeTva] = useState(String(localVatRate))
  const [disposing, setDisposing] = useState(false)
  const [suggestions, setSuggestions] = useState<any[]>([])
  const [selectedKeys, setSelectedKeys] = useState<Record<string, boolean>>({})
  const [applyingSuggestions, setApplyingSuggestions] = useState(false)
  const [importingFile, setImportingFile] = useState(false)

  const load = () => {
    Promise.all([
      api.getAssetsFull(company.id, fy.id),
      api.getFecPostImportSuggestions(company.id, fy.id).catch(() => ({ assets: [] })),
    ]).then(([ov, sug]) => {
      setData(ov)
      const list = sug?.assets || []
      setSuggestions(list)
      const nextSel: Record<string, boolean> = {}
      for (const s of list) nextSel[s.key] = true
      setSelectedKeys(nextSel)
    })
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg('')
    await api.createAsset(company.id, {
      name,
      asset_account: acc,
      depreciation_account: acc.replace(/^2/, '28'),
      expense_account: acc.startsWith('20') ? '681110' : '681120',
      acquisition_date: `${fy.millesime}-01-15`,
      acquisition_value: parseFloat(val) || 0,
      useful_life_years: parseInt(years) || 5,
      method,
    })
    setMsg(`Immobilisation « ${name} » ajoutée au registre (${method}) ✓`)
    setName('')
    setVal('')
    load()
  }

  const handleImportTabular = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    setImportingFile(true)
    setMsg('')
    try {
      const res = await api.importAssetsFile(company.id, f)
      setMsg(
        `Import fichier d'immobilisations : ${res.imported_count} bien(s) créé(s), ${res.skipped_count} doublon(s) ignoré(s) ✓`
      )
      load()
    } catch (err: any) {
      setMsg(err.message || 'Erreur import fichier immobilisations.')
    } finally {
      setImportingFile(false)
    }
  }

  const handleApplyAssetSuggestions = async () => {
    const chosen = suggestions.filter((s) => selectedKeys[s.key])
    if (!chosen.length) return
    setApplyingSuggestions(true)
    setMsg('')
    try {
      const res = await api.applyFecPostImportSuggestions(company.id, { assets: chosen })
      setMsg(`${res.assets_created} fiche(s) d'immobilisation générée(s) depuis le FEC en 1 clic ✓`)
      load()
    } catch (err: any) {
      setMsg(err.message || 'Erreur création fiches FEC.')
    } finally {
      setApplyingSuggestions(false)
    }
  }

  const openDisposeModal = (asset: any) => {
    setDisposeTarget(asset)
    setDisposeType('CESSION')
    setDisposeDate(fy.end_date)
    setDisposePrice(String(Math.max(0, Math.round(asset.vnc || 0))))
    setDisposeTva(String(localVatRate))
  }

  const handleConfirmDispose = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!disposeTarget) return
    setDisposing(true)
    setMsg('')
    try {
      const price = disposeType === 'REBUT' ? 0 : parseFloat(disposePrice) || 0
      const res = await api.disposeAsset(company.id, disposeTarget.id, {
        fiscal_year_id: fy.id,
        disposal_date: disposeDate,
        disposal_price: price,
        disposal_type: disposeType,
        tva_rate: parseFloat(disposeTva) || 0,
      })
      setMsg(
        `Sortie de « ${disposeTarget.name} » enregistrée en brouillard (${res.ecriture_num})` +
          (res.dotation_ecriture_num ? `, avec la dotation jusqu'à la date de sortie (${res.dotation_ecriture_num})` : '') +
          `. ${res.plus_moins_value < 0 ? 'Moins-value' : 'Plus-value'} : ${fmtEur(Math.abs(res.plus_moins_value))}.`
      )
      setDisposeTarget(null)
      load()
    } catch (err: any) {
      setMsg(err.message)
    } finally {
      setDisposing(false)
    }
  }

  if (!data) return <div className="p-6 text-sm text-[#5c7361]">Chargement du registre des immobilisations...</div>

  const pdfButtons = [
    { id: 'dotations', label: 'État des Dotations PDF' },
    { id: 'rapprochement', label: 'Rapprochement Immo ↔ Compta PDF' },
    { id: 'inventaire', label: 'Inventaire Détaillé PDF' },
    { id: 'plan', label: 'Plan Pluriannuel PDF' },
    { id: 'cessions', label: 'Tableau Cessions PDF' },
  ]

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
          Immobilisations, Amortissements & 5 Éditions PDF Officielles
        </h1>
        <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
          Linéaire, Dégressif fiscal, Dérogatoire (145/68725), Cessions PCG 2025 (657/757) & Rapprochement Comptabilité Générale
        </p>
      </div>

      {/* 5 PDF Export + Import CSV/Excel Bar */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap gap-2">
          {pdfButtons.map((b) => (
            <a
              key={b.id}
              href={api.getAssetPdfUrl(company.id, fy.id, b.id)}
              download
              className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 hover:bg-pistache-200 transition"
            >
              <Download className="w-3.5 h-3.5" />
              {b.label}
            </a>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <a
            href={api.getAssetImportTemplateUrl(company.id)}
            download
            className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold border border-[#dce6d2] dark:border-forest-700 hover:bg-[#f5f8f1] dark:hover:bg-forest-800 text-[#445949] dark:text-slate-200 transition"
          >
            <Download className="w-3.5 h-3.5" />
            Modèle CSV
          </a>
          <label className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer transition">
            <Upload className="w-3.5 h-3.5" />
            {importingFile ? 'Import...' : 'Importer CSV / Excel (.xlsx)'}
            <input type="file" accept=".csv,.xlsx,.xlsm,.txt" onChange={handleImportTabular} className="hidden" />
          </label>
        </div>
      </div>

      {/* Assistant Reprise FEC : pré-création 1 clic depuis comptes 20x / 21x / 23x */}
      {suggestions.length > 0 && (
        <div className="bg-pistache-50/70 dark:bg-pistache-500/10 rounded-2xl border border-pistache-300 dark:border-pistache-700 p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-pistache-700" />
                {suggestions.length} immobilisation(s) détectée(s) dans le FEC / Comptabilité (20x / 21x / 23x) sans fiche
              </div>
              <div className="text-[11px] text-[#5c7361] dark:text-slate-400">
                Ajustez si besoin la durée ou le mode d'amortissement puis cliquez sur Créer pour résorber les écarts de rapprochement.
              </div>
            </div>
            <button
              type="button"
              disabled={applyingSuggestions || !suggestions.some((s) => selectedKeys[s.key])}
              onClick={handleApplyAssetSuggestions}
              className="px-3.5 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-45"
            >
              {applyingSuggestions ? 'Création...' : `Créer en 1 clic (${suggestions.filter((s) => selectedKeys[s.key]).length})`}
            </button>
          </div>
          <div className="max-h-52 overflow-y-auto rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700">
            <table className="w-full text-[11px]">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                <tr>
                  <th className="px-3 py-2 text-left">Sel.</th>
                  <th className="px-3 py-2 text-left">Libellé</th>
                  <th className="px-3 py-2 text-left">Compte</th>
                  <th className="px-3 py-2 text-left">Origine / Date</th>
                  <th className="px-3 py-2 text-right">Brut (€)</th>
                  <th className="px-3 py-2 text-left">Durée & Mode</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {suggestions.map((s, idx) => (
                  <tr key={s.key}>
                    <td className="px-3 py-1.5">
                      <input
                        type="checkbox"
                        checked={Boolean(selectedKeys[s.key])}
                        onChange={(e) => setSelectedKeys((prev) => ({ ...prev, [s.key]: e.target.checked }))}
                        className="accent-pistache-600"
                      />
                    </td>
                    <td className="px-3 py-1.5 font-semibold truncate max-w-[200px]">{s.name}</td>
                    <td className="px-3 py-1.5 num">{s.asset_account}</td>
                    <td className="px-3 py-1.5 num text-[#5c7361]">
                      {s.origin === 'A_NOUVEAU' ? 'AN' : 'Acq.'} • {s.acquisition_date}
                    </td>
                    <td className="px-3 py-1.5 num text-right font-bold">{fmtEur(s.acquisition_value)}</td>
                    <td className="px-3 py-1.5">
                      <div className="flex items-center gap-1">
                        <input
                          type="number"
                          min={1}
                          max={40}
                          value={s.useful_life_years}
                          onChange={(e) => {
                            const v = Math.max(1, parseInt(e.target.value) || 5)
                            setSuggestions((prev) => prev.map((it, i) => (i === idx ? { ...it, useful_life_years: v } : it)))
                          }}
                          className="w-12 num px-1.5 py-0.5 rounded border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                        <select
                          value={s.method}
                          onChange={(e) => {
                            const m = e.target.value
                            setSuggestions((prev) => prev.map((it, i) => (i === idx ? { ...it, method: m } : it)))
                          }}
                          className="px-1.5 py-0.5 rounded border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        >
                          <option value="LINEAIRE">Linéaire</option>
                          <option value="DEGRESSIF">Dégressif</option>
                          <option value="DEROGATOIRE">Dérog.</option>
                        </select>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {msg && (
        <div className="p-3.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200">
          {msg}
        </div>
      )}

      {/* Summary KPIs */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Total Valeur Brute</div>
          <div className="num text-xl font-bold mt-1">{fmtEur(data.summary.total_brut)}</div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Dotation Éco. ({fy.millesime})</div>
          <div className="num text-xl font-bold text-pistache-700 dark:text-pistache-400 mt-1">{fmtEur(data.summary.total_dotation_eco)}</div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Dotation Dérogatoire (145)</div>
          <div className="num text-xl font-bold mt-1">{fmtEur(data.summary.total_dotation_derog)}</div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Valeur Nette Comptable (VNC)</div>
          <div className="num text-xl font-bold mt-1">{fmtEur(data.summary.total_vnc)}</div>
        </div>
      </div>

      {/* Add Fixed Asset Form */}
      <form
        onSubmit={handleCreate}
        className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 grid grid-cols-1 md:grid-cols-6 gap-3 items-end"
      >
        <div className="md:col-span-2">
          <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Désignation du bien</label>
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Ex: Véhicule utilitaire électrique"
            className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
          />
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Compte PCG</label>
          <select value={acc} onChange={(e) => setAcc(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs">
            <option value="205000">205000 Logiciels</option>
            <option value="215400">215400 Mat. Industriel</option>
            <option value="218200">218200 Transport</option>
            <option value="218300">218300 Informatique</option>
            <option value="218400">218400 Mobilier</option>
          </select>
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Valeur HT (€)</label>
          <input required type="number" step="0.01" value={val} onChange={(e) => setVal(e.target.value)} placeholder="12000" className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs" />
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Mode & Durée</label>
          <div className="flex gap-1">
            <select value={method} onChange={(e) => setMethod(e.target.value)} className="w-full px-1.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-[11px]">
              <option value="LINEAIRE">Linéaire</option>
              <option value="DEGRESSIF">Dégressif</option>
              <option value="DEROGATOIRE">Dérogatoire</option>
            </select>
            <input type="number" min="1" max="30" value={years} onChange={(e) => setYears(e.target.value)} className="w-14 num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs" />
          </div>
        </div>
        <button type="submit" className="flex items-center justify-center gap-1 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer">
          <Plus className="w-3.5 h-3.5" /> Ajouter
        </button>
      </form>

      {/* Inventory Table */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
        <div className="px-5 py-3.5 border-b border-[#eef3e8] dark:border-forest-800 font-bold text-sm">
          Inventaire & État des Dotations ({data.inventory.length} biens)
        </div>
        <table className="w-full text-xs">
          <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
            <tr>
              <th className="px-4 py-2.5 text-left">Désignation</th>
              <th className="px-4 py-2.5 text-left">Compte</th>
              <th className="px-4 py-2.5 text-left">Mode</th>
              <th className="px-4 py-2.5 text-right">Brut</th>
              <th className="px-4 py-2.5 text-right">Dot. Éco.</th>
              <th className="px-4 py-2.5 text-right">Dot. Dérog.</th>
              <th className="px-4 py-2.5 text-right">VNC</th>
              <th className="px-4 py-2.5 text-right">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {data.inventory.map((a: any) => (
              <tr key={a.id}>
                <td className="px-4 py-2.5 font-semibold">
                  {a.name}
                  <div className="text-[10px] text-[#7a8f7e]">{a.serial_number} • {a.location}</div>
                </td>
                <td className="px-4 py-2.5 num text-pistache-800 dark:text-pistache-300">{a.asset_account}</td>
                <td className="px-4 py-2.5">{a.method} ({a.useful_life_years} ans)</td>
                <td className="px-4 py-2.5 num text-right">{fmtEur(a.acquisition_value)}</td>
                <td className="px-4 py-2.5 num text-right">{fmtEur(a.dotation_exercice)}</td>
                <td className="px-4 py-2.5 num text-right">{fmtEur(a.dotation_derogatoire)}</td>
                <td className="px-4 py-2.5 num text-right font-bold">{fmtEur(a.vnc)}</td>
                <td className="px-4 py-2.5 text-right">
                  {a.is_active ? (
                    <button
                      onClick={() => openDisposeModal(a)}
                      className="px-2.5 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 hover:bg-pistache-100 dark:hover:bg-forest-800 text-[11px] font-semibold cursor-pointer"
                    >
                      Céder / Sortir
                    </button>
                  ) : (
                    <span className="text-[11px] text-[#7a8f7e]">Sorti</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Reconciliation Immo <-> Compta */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
        <div className="px-5 py-3.5 border-b border-[#eef3e8] dark:border-forest-800 flex items-center justify-between">
          <span className="font-bold text-sm flex items-center gap-2">
            <ArrowRightLeft className="w-4 h-4 text-pistache-600" />
            État de Rapprochement Immobilisations ↔ Comptabilité Générale
          </span>
          <span className="text-xs font-semibold text-[#5c7361]">
            Écarts détectés : <strong className="num">{data.summary.reconciliation_gaps}</strong>
          </span>
        </div>
        <table className="w-full text-xs">
          <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
            <tr>
              <th className="px-4 py-2.5 text-left">Catégorie</th>
              <th className="px-4 py-2.5 text-left">Compte</th>
              <th className="px-4 py-2.5 text-right">Fichier Immo</th>
              <th className="px-4 py-2.5 text-right">Comptabilité</th>
              <th className="px-4 py-2.5 text-right">Écart</th>
              <th className="px-4 py-2.5 text-right">Contrôle</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {data.reconciliation.map((r: any, idx: number) => (
              <tr key={idx}>
                <td className="px-4 py-2 font-medium">{r.type}</td>
                <td className="px-4 py-2 num font-bold">{r.account_num}</td>
                <td className="px-4 py-2 num text-right">{fmtEur(r.montant_fichier_immo)}</td>
                <td className="px-4 py-2 num text-right">{fmtEur(r.montant_comptabilite)}</td>
                <td className="px-4 py-2 num text-right font-bold">{fmtEur(r.ecart)}</td>
                <td className="px-4 py-2 text-right">
                  {r.status === 'OK' ? (
                    <span className="inline-flex items-center gap-1 text-pistache-700 font-semibold">
                      <CheckCircle2 className="w-3.5 h-3.5" /> Conforme
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 text-amber-600 font-semibold">
                      <AlertTriangle className="w-3.5 h-3.5" /> Écart
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Modal Cession / Mise au Rebut d'Immobilisation (PCG 2025 — 657/757) */}
      {disposeTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4"
          onClick={() => setDisposeTarget(null)}
        >
          <form
            onSubmit={handleConfirmDispose}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl overflow-hidden text-xs"
          >
            <div className="px-5 py-4 bg-[#f5f8f1] dark:bg-forest-800 border-b border-[#e6ece0] dark:border-forest-700 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                  Cession ou Sortie d'Immobilisation
                </h3>
                <p className="text-[11px] text-[#5c7361] mt-0.5">
                  PCG 2025 (ANC 2022-06) — Comptes 657 / 757
                </p>
              </div>
              <button
                type="button"
                onClick={() => setDisposeTarget(null)}
                className="p-1 rounded-lg hover:bg-black/5 text-[#5c7361] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5 space-y-4">
              <div className="p-3 rounded-xl bg-[#fafcf8] dark:bg-forest-950/60 border border-[#eef3e8] dark:border-forest-800 space-y-1">
                <div className="font-bold text-[#14291a] dark:text-white">{disposeTarget.name}</div>
                <div className="text-[11px] text-[#5c7361] num">
                  Compte <strong>{disposeTarget.asset_account}</strong> • Valeur brute :{' '}
                  <strong>{fmtEur(disposeTarget.acquisition_value)}</strong> • VNC actuelle :{' '}
                  <strong className="text-pistache-700">{fmtEur(disposeTarget.vnc)}</strong>
                </div>
              </div>

              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1.5">
                  Nature de la sortie
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setDisposeType('CESSION')}
                    className={`py-2 px-3 rounded-xl border font-semibold cursor-pointer transition ${
                      disposeType === 'CESSION'
                        ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 border-[#14291a]'
                        : 'bg-[#fafbf8] dark:bg-forest-800 border-[#dce6d2] dark:border-forest-700 text-[#445949]'
                    }`}
                  >
                    Cession (Vente)
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setDisposeType('REBUT')
                      setDisposePrice('0')
                    }}
                    className={`py-2 px-3 rounded-xl border font-semibold cursor-pointer transition ${
                      disposeType === 'REBUT'
                        ? 'bg-amber-600 text-white border-amber-600'
                        : 'bg-[#fafbf8] dark:bg-forest-800 border-[#dce6d2] dark:border-forest-700 text-[#445949]'
                    }`}
                  >
                    Mise au rebut (0 €)
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                    Date de sortie
                  </label>
                  <input
                    required
                    type="date"
                    min={fy.start_date}
                    max={fy.end_date}
                    value={disposeDate}
                    onChange={(e) => setDisposeDate(e.target.value)}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                    Prix HT (€)
                  </label>
                  <input
                    required
                    type="number"
                    step="0.01"
                    min="0"
                    disabled={disposeType === 'REBUT'}
                    value={disposeType === 'REBUT' ? '0' : disposePrice}
                    onChange={(e) => setDisposePrice(e.target.value)}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 disabled:opacity-50"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">TVA</label>
                  <select
                    disabled={disposeType === 'REBUT'}
                    value={disposeTva}
                    onChange={(e) => setDisposeTva(e.target.value)}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 disabled:opacity-50"
                  >
                    <option value="20">20 %</option>
                    <option value="8.5">8,5 % (DOM)</option>
                    <option value="0">Sans TVA</option>
                  </select>
                </div>
              </div>

              {(() => {
                const p = disposeType === 'REBUT' ? 0 : parseFloat(disposePrice) || 0
                const pv = Math.round((p - (disposeTarget.vnc || 0)) * 100) / 100
                return (
                  <div className="p-3 rounded-xl bg-pistache-50/70 dark:bg-pistache-500/10 border border-pistache-200 dark:border-pistache-500/30 flex items-center justify-between">
                    <span className="font-semibold text-[#445949] dark:text-slate-300">
                      {pv >= 0 ? 'Plus-value estimée (757 − 657)' : 'Moins-value estimée (757 − 657)'}
                    </span>
                    <span className={`num font-bold ${pv >= 0 ? 'text-pistache-700' : 'text-amber-600'}`}>
                      {pv >= 0 ? '+' : ''}{fmtEur(pv)}
                    </span>
                  </div>
                )
              })()}
            </div>

            <div className="px-5 py-3.5 bg-[#fafcf8] dark:bg-forest-800/60 border-t border-[#eef3e8] dark:border-forest-800 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setDisposeTarget(null)}
                className="px-3.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 font-semibold text-[#5c7361] cursor-pointer hover:bg-white"
              >
                Annuler
              </button>
              <button
                type="submit"
                disabled={disposing}
                className="px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer hover:opacity-90 disabled:opacity-50"
              >
                {disposing ? 'Comptabilisation...' : 'Enregistrer la sortie'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
