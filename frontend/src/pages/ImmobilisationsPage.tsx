import React, { useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowRightLeft,
  Calculator,
  CalendarRange,
  CheckCircle2,
  Download,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { vatRateFor } from '../utils/tvaRates'
import { api, fmtEur } from '../api/client'
import { FileImportPanel } from '../components/imports/FileImportPanel'
import { Company, FileImportOptions, FileImportPreview, FiscalYear } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

const NON_DEP_PREFIXES = ['211', '207', '23', '26', '27']

function deriveDepAccount(assetAcc: string, method: string): string {
  const acc = (assetAcc || '').trim()
  if (method === 'NON_AMORTISSABLE' || NON_DEP_PREFIXES.some((p) => acc.startsWith(p))) return ''
  if (!acc.startsWith('2') || acc.length < 2) return '281830'
  const cand = `28${acc.slice(1)}`
  return cand.length > 6 ? cand.slice(0, 6) : cand
}

export const ImmobilisationsPage: React.FC<Props> = ({ company, fy }) => {
  const [data, setData] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const [msgType, setMsgType] = useState<'ok' | 'err'>('ok')
  const [name, setName] = useState('')
  const [acc, setAcc] = useState('218300')
  const [acqDate, setAcqDate] = useState(fy.start_date)
  const [val, setVal] = useState('')
  const [residualVal, setResidualVal] = useState('0')
  const [location, setLocation] = useState('Siège social')
  const [years, setYears] = useState('5')
  const [method, setMethod] = useState('DEROGATOIRE')

  // Modal de Cession / Mise au rebut
  const [disposeTarget, setDisposeTarget] = useState<any | null>(null)
  const [disposeType, setDisposeType] = useState<'CESSION' | 'REBUT'>('CESSION')
  const [disposeDate, setDisposeDate] = useState(fy.end_date)
  const [disposePrice, setDisposePrice] = useState('5000')
  const localVatRate = vatRateFor(company)
  const [disposeTvaRate, setDisposeTvaRate] = useState(String(localVatRate))
  const [disposing, setDisposing] = useState(false)

  // Modal Plan pluriannuel
  const [planTarget, setPlanTarget] = useState<any | null>(null)

  // Modal Modification
  const [editTarget, setEditTarget] = useState<any | null>(null)
  const [editName, setEditName] = useState('')
  const [editAcc, setEditAcc] = useState('218300')
  const [editDate, setEditDate] = useState('')
  const [editVal, setEditVal] = useState('')
  const [editResidual, setEditResidual] = useState('0')
  const [editYears, setEditYears] = useState('5')
  const [editMethod, setEditMethod] = useState('LINEAIRE')
  const [editLocation, setEditLocation] = useState('')
  const [savingEdit, setSavingEdit] = useState(false)

  // Confirmation suppression inline
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null)

  // Booking & PDF states
  const [bookingDeps, setBookingDeps] = useState(false)
  const [downloadingPdf, setDownloadingPdf] = useState<string | null>(null)

  const [suggestions, setSuggestions] = useState<any[]>([])
  const [selectedKeys, setSelectedKeys] = useState<Record<string, boolean>>({})
  const [applyingSuggestions, setApplyingSuggestions] = useState(false)
  const [importFile, setImportFile] = useState<{ file: File; key: number } | null>(null)

  const notify = (text: string, type: 'ok' | 'err' = 'ok') => {
    setMsgType(type)
    setMsg(text)
  }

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
    }).catch((err: any) => notify(err.message || 'Erreur chargement immobilisations.', 'err'))
  }

  useEffect(() => {
    setAcqDate(fy.start_date)
    setDisposeDate(fy.end_date)
    load()
  }, [company.id, fy.id])

  const handleDownloadPdf = async (reportType: string) => {
    setDownloadingPdf(reportType)
    try {
      await api.downloadAssetPdf(company.id, fy.id, reportType, `immo-${reportType}-${fy.millesime}.pdf`)
    } catch (err: any) {
      notify(err.message || 'Erreur téléchargement PDF.', 'err')
    } finally {
      setDownloadingPdf(null)
    }
  }

  const handleDownloadTemplate = async () => {
    try {
      await api.downloadAssetImportTemplate(company.id)
    } catch (err: any) {
      notify(err.message || 'Erreur téléchargement modèle CSV.', 'err')
    }
  }

  const handleBookDepreciations = async () => {
    setBookingDeps(true)
    setMsg('')
    try {
      const res = await api.bookAssetDepreciations(company.id, fy.id)
      if (!res.created) {
        notify(res.message || 'Aucune dotation à comptabiliser.', 'err')
      } else {
        notify(
          `Dotations ${fy.millesime} comptabilisées (${res.ecriture_num}) : Éco ${fmtEur(res.total_depreciation)} • Dérogatoire ${fmtEur(res.total_derogatoire || 0)} • Reprise 145 ${fmtEur(res.total_reprise_derogatoire || 0)} ✓`
        )
      }
      load()
    } catch (err: any) {
      notify(err.message || 'Erreur comptabilisation des dotations.', 'err')
    } finally {
      setBookingDeps(false)
    }
  }

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg('')
    try {
      const effectiveMethod = NON_DEP_PREFIXES.some((p) => acc.startsWith(p)) ? 'NON_AMORTISSABLE' : method
      await api.createAsset(company.id, {
        name,
        location: location.trim() || 'Siège social',
        asset_account: acc,
        depreciation_account: deriveDepAccount(acc, effectiveMethod),
        expense_account: acc.startsWith('20') ? '681110' : '681120',
        acquisition_date: acqDate || `${fy.millesime}-01-15`,
        acquisition_value: parseFloat(val) || 0,
        residual_value: parseFloat(residualVal) || 0,
        useful_life_years: parseInt(years, 10) || 5,
        method: effectiveMethod,
      })
      notify(`Immobilisation « ${name} » ajoutée au registre (${effectiveMethod}) ✓`)
      setName('')
      setVal('')
      setResidualVal('0')
      load()
    } catch (err: any) {
      notify(err.message || 'Erreur création immobilisation.', 'err')
    }
  }

  const openEditModal = (a: any) => {
    setEditTarget(a)
    setEditName(a.name)
    setEditAcc(a.asset_account)
    setEditDate(a.acquisition_date)
    setEditVal(String(a.acquisition_value))
    setEditResidual(String(a.residual_value || 0))
    setEditYears(String(a.useful_life_years))
    setEditMethod(a.method)
    setEditLocation(a.location || 'Siège social')
  }

  const handleConfirmEdit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editTarget) return
    setSavingEdit(true)
    try {
      const effMethod = NON_DEP_PREFIXES.some((p) => editAcc.startsWith(p)) ? 'NON_AMORTISSABLE' : editMethod
      await api.updateAsset(company.id, editTarget.id, {
        name: editName.trim(),
        location: editLocation.trim() || 'Siège social',
        asset_account: editAcc,
        depreciation_account: deriveDepAccount(editAcc, effMethod),
        expense_account: editAcc.startsWith('20') ? '681110' : '681120',
        acquisition_date: editDate,
        acquisition_value: parseFloat(editVal) || 0,
        residual_value: parseFloat(editResidual) || 0,
        useful_life_years: parseInt(editYears, 10) || 5,
        method: effMethod,
      })
      notify(`Immobilisation « ${editName} » mise à jour ✓`)
      setEditTarget(null)
      load()
    } catch (err: any) {
      notify(err.message || 'Erreur modification immobilisation.', 'err')
    } finally {
      setSavingEdit(false)
    }
  }

  const handleDeleteAsset = async (assetId: number, assetName: string) => {
    try {
      await api.deleteAsset(company.id, assetId, fy.id)
      setConfirmDeleteId(null)
      notify(`Immobilisation « ${assetName} » supprimée ✓`)
      load()
    } catch (err: any) {
      notify(err.message || 'Erreur suppression immobilisation.', 'err')
    }
  }

  const chooseImportFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = '' // le même fichier corrigé peut être choisi à nouveau
    if (!f) return
    setMsg('')
    setImportFile({ file: f, key: Date.now() })
  }

  const importAssets = async (file: File, options: FileImportOptions) => {
    const res = await api.assetsFile<{ imported_count: number; skipped_count: number }>('import', company.id, file, options)
    notify(`Import fichier d'immobilisations : ${res.imported_count} bien(s) créé(s), ${res.skipped_count} doublon(s) ignoré(s) ✓`)
    load()
  }

  const handleApplyAssetSuggestions = async () => {
    const chosen = suggestions.filter((s) => selectedKeys[s.key])
    if (!chosen.length) return
    setApplyingSuggestions(true)
    setMsg('')
    try {
      const res = await api.applyFecPostImportSuggestions(company.id, { assets: chosen })
      notify(`${res.assets_created} fiche(s) d'immobilisation générée(s) depuis le FEC en 1 clic ✓`)
      load()
    } catch (err: any) {
      notify(err.message || 'Erreur création fiches FEC.', 'err')
    } finally {
      setApplyingSuggestions(false)
    }
  }

  const openDisposeModal = (asset: any) => {
    setDisposeTarget(asset)
    setDisposeType('CESSION')
    setDisposeDate(fy.end_date)
    setDisposePrice(String(Math.max(0, Math.round(asset.vnc || 0))))
    setDisposeTvaRate(String(localVatRate))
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
        tva_rate: disposeType === 'REBUT' ? 0 : parseFloat(disposeTvaRate) || 0,
      })
      notify(
        `Sortie de « ${disposeTarget.name} » enregistrée en brouillard (${res.ecriture_num})` +
          (res.dotation_ecriture_num ? `, avec dotation jusqu'à la sortie (${res.dotation_ecriture_num})` : '') +
          `. ${res.plus_moins_value < 0 ? 'Moins-value' : 'Plus-value'} : ${fmtEur(Math.abs(res.plus_moins_value))}` +
          (res.qualification_2059a ? ` (${res.qualification_2059a})` : '') +
          '.'
      )
      setDisposeTarget(null)
      load()
    } catch (err: any) {
      notify(err.message, 'err')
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
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Immobilisations, Amortissements &amp; 5 Éditions PDF Officielles
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Linéaire (PCG 214-13), Dégressif fiscal (CGI 39 A), Dérogatoire (145/68725/78725), Cessions PCG 2025 (462/657/757) &amp; Rapprochement 20/21/28/681/145
          </p>
        </div>
        {data.summary.depreciation_already_booked ? (
          <span className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-emerald-50 dark:bg-emerald-900/25 border border-emerald-300 text-emerald-800 dark:text-emerald-200">
            <CheckCircle2 className="w-4 h-4" />
            Dotations {fy.millesime} comptabilisées ({data.summary.depreciation_entry_num})
          </span>
        ) : (
          <button
            type="button"
            disabled={bookingDeps || fy.is_closed}
            onClick={handleBookDepreciations}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer disabled:opacity-45"
          >
            <Calculator className="w-4 h-4" />
            {bookingDeps ? 'Comptabilisation...' : `Comptabiliser les dotations (${fy.millesime})`}
          </button>
        )}
      </div>

      {/* 5 PDF Export (Blob) + Import CSV/Excel Bar */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap gap-2">
          {pdfButtons.map((b) => (
            <button
              key={b.id}
              type="button"
              disabled={downloadingPdf === b.id}
              onClick={() => handleDownloadPdf(b.id)}
              className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 hover:bg-pistache-200 transition cursor-pointer disabled:opacity-50"
            >
              <Download className="w-3.5 h-3.5" />
              {downloadingPdf === b.id ? 'PDF...' : b.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleDownloadTemplate}
            className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold border border-[#dce6d2] dark:border-forest-700 hover:bg-[#f5f8f1] dark:hover:bg-forest-800 text-[#445949] dark:text-slate-200 transition cursor-pointer"
          >
            <Download className="w-3.5 h-3.5" />
            Modèle CSV
          </button>
          <label className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer transition">
            <Upload className="w-3.5 h-3.5" />
            Importer TXT / CSV / Excel
            <input type="file" accept=".txt,.csv,.xlsx,.xls,.xlsm" onChange={chooseImportFile} className="sr-only" />
          </label>
        </div>
      </div>

      {importFile && (
        <FileImportPanel
          key={importFile.key}
          title="Import des immobilisations"
          file={importFile.file}
          memory="zl-immos-colonnes"
          noun={['fiche', 'fiches']}
          onPreview={(options) => api.assetsFile<FileImportPreview>('preview', company.id, importFile.file, options)}
          onImport={(options) => importAssets(importFile.file, options)}
          onClose={() => setImportFile(null)}
        />
      )}

      {/* Assistant Reprise FEC */}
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
                  <th className="px-3 py-2 text-left">Durée &amp; Mode</th>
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
                            const v = Math.max(1, parseInt(e.target.value, 10) || 5)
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
                          <option value="NON_AMORTISSABLE">Non amort.</option>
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
        <div
          className={`p-3.5 rounded-xl border text-xs font-semibold ${
            msgType === 'err'
              ? 'bg-red-50 dark:bg-red-900/20 border-red-300 text-red-800 dark:text-red-200'
              : 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-300 text-pistache-900 dark:text-pistache-200'
          }`}
        >
          {msg}
        </div>
      )}

      {/* Summary KPIs */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Total Valeur Brute</div>
          <div className="num text-xl font-bold mt-1">{fmtEur(data.summary.total_brut)}</div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Dotation Éco. ({fy.millesime})</div>
          <div className="num text-xl font-bold text-pistache-700 dark:text-pistache-400 mt-1">{fmtEur(data.summary.total_dotation_eco)}</div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Dot. Dérogatoire / Solde 145</div>
          <div className="num text-xl font-bold mt-1">
            {fmtEur(data.summary.total_dotation_derog)}
            <span className="block text-[11px] font-medium text-[#7a8f7e]">Solde 145000 : {fmtEur(data.summary.total_cumul_derog || 0)}</span>
          </div>
        </div>
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4">
          <div className="text-xs text-[#5c7361]">Valeur Nette Comptable (VNC)</div>
          <div className="num text-xl font-bold mt-1">{fmtEur(data.summary.total_vnc)}</div>
        </div>
      </div>

      {/* Add Fixed Asset Form */}
      <form
        onSubmit={handleCreate}
        className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 grid grid-cols-1 md:grid-cols-4 gap-3 items-end"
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
            <option value="207000">207000 Fonds com.</option>
            <option value="211000">211000 Terrains</option>
            <option value="215400">215400 Mat. Ind.</option>
            <option value="218200">218200 Transport</option>
            <option value="218300">218300 Informatique</option>
            <option value="218400">218400 Mobilier</option>
          </select>
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Date acq.</label>
          <input type="date" required value={acqDate} onChange={(e) => setAcqDate(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs" />
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Valeur HT (€)</label>
          <input required type="number" step="0.01" min="0.01" value={val} onChange={(e) => setVal(e.target.value)} placeholder="12000" className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs" />
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Résiduelle / Lieu</label>
          <div className="flex gap-1.5">
            <input type="number" step="0.01" min="0" value={residualVal} onChange={(e) => setResidualVal(e.target.value)} title="Valeur résiduelle" className="w-20 shrink-0 num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs" />
            <input value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Lieu" className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs" />
          </div>
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Mode &amp; Durée</label>
          <div className="flex gap-1.5">
            <select value={method} onChange={(e) => setMethod(e.target.value)} className="w-full px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs">
              <option value="LINEAIRE">Linéaire</option>
              <option value="DEGRESSIF">Dégressif</option>
              <option value="DEROGATOIRE">Dérogatoire</option>
              <option value="NON_AMORTISSABLE">Non amort.</option>
            </select>
            <input type="number" min="1" max="50" value={years} onChange={(e) => setYears(e.target.value)} className="w-16 shrink-0 num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs" />
          </div>
        </div>
        <button type="submit" className="flex items-center justify-center gap-1.5 py-2.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer">
          <Plus className="w-3.5 h-3.5" /> Ajouter
        </button>
      </form>

      {/* Inventory Table */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
        <div className="px-5 py-3.5 border-b border-[#eef3e8] dark:border-forest-800 font-bold text-sm">
          Inventaire &amp; État des Dotations ({data.inventory.length} biens)
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
              <tr>
                <th className="px-4 py-2.5 text-left">Désignation</th>
                <th className="px-4 py-2.5 text-left">Compte / Amort.</th>
                <th className="px-4 py-2.5 text-left">Mode</th>
                <th className="px-4 py-2.5 text-right">Brut</th>
                <th className="px-4 py-2.5 text-right">Dot. Éco.</th>
                <th className="px-4 py-2.5 text-right">Dérog. / Rep.</th>
                <th className="px-4 py-2.5 text-right">VNC</th>
                <th className="px-4 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {data.inventory.map((a: any) => (
                <tr key={a.id}>
                  <td className="px-4 py-2.5 font-semibold">
                    {a.name}
                    <div className="text-[10px] text-[#7a8f7e]">{a.serial_number} • {a.location} • Acq. {a.acquisition_date}</div>
                  </td>
                  <td className="px-4 py-2.5 num text-pistache-800 dark:text-pistache-300">
                    {a.asset_account}
                    <div className="text-[10px] text-[#7a8f7e]">{a.depreciation_account || 'Non amort.'}</div>
                  </td>
                  <td className="px-4 py-2.5">{a.method} ({a.useful_life_years} ans)</td>
                  <td className="px-4 py-2.5 num text-right">{fmtEur(a.acquisition_value)}</td>
                  <td className="px-4 py-2.5 num text-right">{fmtEur(a.dotation_exercice)}</td>
                  <td className="px-4 py-2.5 num text-right">
                    {a.dotation_derogatoire > 0 ? `+${fmtEur(a.dotation_derogatoire)}` : a.reprise_derogatoire > 0 ? `-${fmtEur(a.reprise_derogatoire)}` : '0,00 €'}
                  </td>
                  <td className="px-4 py-2.5 num text-right font-bold">{fmtEur(a.vnc)}</td>
                  <td className="px-4 py-2.5 text-right whitespace-nowrap">
                    <div className="inline-flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setPlanTarget(a)}
                        title="Voir le plan d'amortissement pluriannuel"
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 hover:bg-[#f4f7f0] text-[11px] font-semibold cursor-pointer"
                      >
                        <CalendarRange className="w-3 h-3 text-pistache-700" /> Plan
                      </button>
                      {a.is_active ? (
                        <>
                          <button
                            type="button"
                            onClick={() => openEditModal(a)}
                            title="Modifier"
                            className="p-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 hover:bg-[#f4f7f0] cursor-pointer"
                          >
                            <Pencil className="w-3 h-3" />
                          </button>
                          <button
                            type="button"
                            onClick={() => openDisposeModal(a)}
                            className="px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 hover:bg-pistache-100 dark:hover:bg-forest-800 text-[11px] font-semibold cursor-pointer"
                          >
                            Céder
                          </button>
                          {confirmDeleteId === a.id ? (
                            <span className="inline-flex items-center gap-1 ml-1">
                              <button
                                type="button"
                                onClick={() => handleDeleteAsset(a.id, a.name)}
                                className="px-2 py-1 rounded-lg bg-red-600 text-white text-[10px] font-semibold cursor-pointer"
                              >
                                Confirmer
                              </button>
                              <button
                                type="button"
                                onClick={() => setConfirmDeleteId(null)}
                                className="px-1.5 py-1 rounded-lg border text-[10px] cursor-pointer"
                              >
                                Non
                              </button>
                            </span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteId(a.id)}
                              title="Supprimer"
                              className="p-1.5 rounded-lg border border-red-200 text-red-600 hover:bg-red-50 cursor-pointer"
                            >
                              <Trash2 className="w-3 h-3" />
                            </button>
                          )}
                        </>
                      ) : (
                        <span className="text-[11px] text-[#7a8f7e] ml-1">Sorti</span>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Tableau des Cessions & Sorties (PCG 2025 / 2059-A) */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
        <div className="px-5 py-3.5 border-b border-[#eef3e8] dark:border-forest-800 font-bold text-sm">
          Tableau des Cessions &amp; Sorties — PCG 2025 (462 / 657 / 757) &amp; 2059-A ({data.disposals?.length || 0})
        </div>
        {(!data.disposals || data.disposals.length === 0) ? (
          <div className="px-5 py-4 text-xs text-[#7a8f7e]">Aucune cession ou mise au rebut enregistrée.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                <tr>
                  <th className="px-4 py-2.5 text-left">Bien</th>
                  <th className="px-4 py-2.5 text-left">Type / Date</th>
                  <th className="px-4 py-2.5 text-right">Brut</th>
                  <th className="px-4 py-2.5 text-right">Cumul Amort.</th>
                  <th className="px-4 py-2.5 text-right">VNC (657)</th>
                  <th className="px-4 py-2.5 text-right">Prix HT (757)</th>
                  <th className="px-4 py-2.5 text-right">PV / MV</th>
                  <th className="px-4 py-2.5 text-right">2059-A</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {data.disposals.map((d: any) => (
                  <tr key={d.id}>
                    <td className="px-4 py-2 font-semibold">{d.name}</td>
                    <td className="px-4 py-2 num">{d.disposal_type} • {d.disposal_date}</td>
                    <td className="px-4 py-2 num text-right">{fmtEur(d.acquisition_value)}</td>
                    <td className="px-4 py-2 num text-right">{fmtEur(d.cumul_amortissements)}</td>
                    <td className="px-4 py-2 num text-right">{fmtEur(d.vnc_cession)}</td>
                    <td className="px-4 py-2 num text-right">{fmtEur(d.disposal_price)}</td>
                    <td className={`px-4 py-2 num text-right font-bold ${d.plus_moins_value >= 0 ? 'text-pistache-700' : 'text-amber-600'}`}>
                      {d.plus_moins_value >= 0 ? '+' : ''}{fmtEur(d.plus_moins_value)}
                    </td>
                    <td className="px-4 py-2 text-right font-semibold">{d.qualification_2059a}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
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

      {/* Modal Plan d'Amortissement Pluriannuel */}
      {planTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4"
          onClick={() => setPlanTarget(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-3xl bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] shadow-2xl overflow-hidden text-xs"
          >
            <div className="px-5 py-4 bg-[#f5f8f1] dark:bg-forest-800 border-b border-[#e6ece0] flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                  Plan d'amortissement pluriannuel — {planTarget.name}
                </h3>
                <p className="text-[11px] text-[#5c7361] mt-0.5 num">
                  Compte {planTarget.asset_account} • {planTarget.method} ({planTarget.useful_life_years} ans) • Acquis le {planTarget.acquisition_date} • Brut {fmtEur(planTarget.acquisition_value)}
                </p>
              </div>
              <button type="button" onClick={() => setPlanTarget(null)} className="p-1 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 overflow-x-auto max-h-[65vh]">
              {!planTarget.plan?.length ? (
                <div className="text-[#7a8f7e] py-4 text-center">Bien non amortissable (VNC constante = {fmtEur(planTarget.acquisition_value)}).</div>
              ) : (
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                    <tr>
                      <th className="px-3 py-2 text-left">Année</th>
                      <th className="px-3 py-2 text-right">Dot. Éco.</th>
                      <th className="px-3 py-2 text-right">Dot. Fiscale</th>
                      <th className="px-3 py-2 text-right">Dot. Dérog.</th>
                      <th className="px-3 py-2 text-right">Rep. Dérog.</th>
                      <th className="px-3 py-2 text-right">Solde 145</th>
                      <th className="px-3 py-2 text-right">Cumul Éco.</th>
                      <th className="px-3 py-2 text-right">VNC Fin</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {planTarget.plan.map((p: any) => (
                      <tr key={p.year} className={p.year === fy.millesime ? 'bg-pistache-50/70 dark:bg-pistache-500/10 font-semibold' : ''}>
                        <td className="px-3 py-2 num">{p.year}</td>
                        <td className="px-3 py-2 num text-right">{fmtEur(p.dotation_economique)}</td>
                        <td className="px-3 py-2 num text-right">{fmtEur(p.dotation_fiscale)}</td>
                        <td className="px-3 py-2 num text-right text-pistache-700">{fmtEur(p.dotation_derogatoire)}</td>
                        <td className="px-3 py-2 num text-right text-amber-600">{fmtEur(p.reprise_derogatoire)}</td>
                        <td className="px-3 py-2 num text-right font-semibold">{fmtEur(p.cumul_derogatoire || 0)}</td>
                        <td className="px-3 py-2 num text-right">{fmtEur(p.cumul_economique)}</td>
                        <td className="px-3 py-2 num text-right font-bold">{fmtEur(p.vnc_fin)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Modal Modification d'Immobilisation */}
      {editTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4"
          onClick={() => setEditTarget(null)}
        >
          <form
            onSubmit={handleConfirmEdit}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] shadow-2xl overflow-hidden text-xs"
          >
            <div className="px-5 py-4 bg-[#f5f8f1] dark:bg-forest-800 border-b border-[#e6ece0] flex items-center justify-between">
              <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Modifier l'immobilisation</h3>
              <button type="button" onClick={() => setEditTarget(null)} className="p-1 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3">
              <div>
                <label className="block font-semibold text-[#5c7361] mb-1">Désignation</label>
                <input required value={editName} onChange={(e) => setEditName(e.target.value)} className="w-full px-3 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Compte PCG</label>
                  <input required value={editAcc} onChange={(e) => setEditAcc(e.target.value)} className="w-full num px-3 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Localisation</label>
                  <input value={editLocation} onChange={(e) => setEditLocation(e.target.value)} className="w-full px-3 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Date acq.</label>
                  <input required type="date" value={editDate} onChange={(e) => setEditDate(e.target.value)} className="w-full num px-2 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Brut HT (€)</label>
                  <input required type="number" step="0.01" value={editVal} onChange={(e) => setEditVal(e.target.value)} className="w-full num px-2 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Résiduelle</label>
                  <input type="number" step="0.01" min="0" value={editResidual} onChange={(e) => setEditResidual(e.target.value)} className="w-full num px-2 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Mode</label>
                  <select value={editMethod} onChange={(e) => setEditMethod(e.target.value)} className="w-full px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]">
                    <option value="LINEAIRE">Linéaire</option>
                    <option value="DEGRESSIF">Dégressif</option>
                    <option value="DEROGATOIRE">Dérogatoire</option>
                    <option value="NON_AMORTISSABLE">Non amortissable</option>
                  </select>
                </div>
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Durée (ans)</label>
                  <input type="number" min="1" max="50" value={editYears} onChange={(e) => setEditYears(e.target.value)} className="w-full num px-2.5 py-2 rounded-lg border border-[#dce6d2] bg-[#fafbf8]" />
                </div>
              </div>
            </div>
            <div className="px-5 py-3.5 bg-[#fafcf8] border-t border-[#eef3e8] flex justify-end gap-2">
              <button type="button" onClick={() => setEditTarget(null)} className="px-3.5 py-2 rounded-xl border border-[#dce6d2] font-semibold cursor-pointer">Annuler</button>
              <button type="submit" disabled={savingEdit} className="px-4 py-2 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer">
                {savingEdit ? 'Enregistrement...' : 'Enregistrer'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Modal Cession / Mise au Rebut (PCG 2025 — 462 / 657 / 757) */}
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
                  PCG 2025 (ANC 2022-06) — Comptes 462 / 657 / 757 (+ reprise 145)
                </p>
              </div>
              <button type="button" onClick={() => setDisposeTarget(null)} className="p-1 rounded-lg hover:bg-black/5 text-[#5c7361] cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5 space-y-4">
              <div className="p-3 rounded-xl bg-[#fafcf8] dark:bg-forest-950/60 border border-[#eef3e8] dark:border-forest-800 space-y-1">
                <div className="font-bold text-[#14291a] dark:text-white">{disposeTarget.name}</div>
                <div className="text-[11px] text-[#5c7361] num">
                  Compte <strong>{disposeTarget.asset_account}</strong> • Valeur brute :{' '}
                  <strong>{fmtEur(disposeTarget.acquisition_value)}</strong> • VNC estimée :{' '}
                  <strong className="text-pistache-700">{fmtEur(disposeTarget.vnc)}</strong>
                </div>
              </div>

              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1.5">Nature de la sortie</label>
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
                  <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">TVA cession</label>
                  <select
                    disabled={disposeType === 'REBUT'}
                    value={disposeType === 'REBUT' ? '0' : disposeTvaRate}
                    onChange={(e) => setDisposeTvaRate(e.target.value)}
                    className="w-full num px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 disabled:opacity-50"
                  >
                    <option value="20">20 %</option>
                    <option value="10">10 %</option>
                    <option value="8.5">8,5 % DOM</option>
                    <option value="2.1">2,1 %</option>
                    <option value="0">0 % Exonéré</option>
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
              <button type="button" onClick={() => setDisposeTarget(null)} className="px-3.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 font-semibold text-[#5c7361] cursor-pointer hover:bg-white">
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
