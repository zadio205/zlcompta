import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  BookOpen,
  Building2,
  CheckCircle2,
  Copy,
  FileSpreadsheet,
  FileText,
  Loader2,
  Paperclip,
  Search,
  Sparkles,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import { Company } from '../types'
import {
  DEFAULT_FEC_THIRD_PARTY_OPTIONS,
  FecThirdPartyOptions,
  FecThirdPartyRootsPanel,
} from './FecThirdPartyRootsPanel'

interface Props {
  initialMode?: 'MANUAL' | 'FEC'
  companies?: Company[]
  onClose: () => void
  onCreated: (c: Company) => void
}

function normPieceKey(raw: string): string {
  return raw.replace(/\s+/g, ' ').trim().toLowerCase()
}

function fileStem(filename: string): string {
  const base = filename.split('/').pop() || filename
  const idx = base.lastIndexOf('.')
  return idx > 0 ? base.slice(0, idx) : base
}

export const NewCompanyModal: React.FC<Props> = ({ initialMode = 'MANUAL', companies = [], onClose, onCreated }) => {
  const [mode, setMode] = useState<'MANUAL' | 'FEC'>(initialMode)

  // Fiche entreprise (partagée entre Création manuelle & Reprise FEC)
  const [name, setName] = useState('')
  const [siren, setSiren] = useState('')
  const [siret, setSiret] = useState('')
  const [tvaIntracom, setTvaIntracom] = useState('')
  const [apeCode, setApeCode] = useState('')
  const [address, setAddress] = useState('')
  const [postalCode, setPostalCode] = useState('')
  const [city, setCity] = useState('')
  const [legalForm, setLegalForm] = useState('SAS')
  const [taxRegime, setTaxRegime] = useState('REEL_NORMAL')
  const [taxSystem, setTaxSystem] = useState('IS')
  const [tvaRegime, setTvaRegime] = useState('CA3_MENSUEL')
  const [millesime, setMillesime] = useState(new Date().getFullYear())
  const [directorName, setDirectorName] = useState('')

  const [error, setError] = useState('')
  const [infoBanner, setInfoBanner] = useState('')
  const [loading, setLoading] = useState(false)
  const [inseeLoading, setInseeLoading] = useState(false)
  const lastFetchedSiren = useRef<string>('')

  // Initialisation comptable : PCG par défaut ou copie depuis un dossier existant (modèle)
  const [defaultsSummary, setDefaultsSummary] = useState<{
    pcg_version: string
    accounts_count: number
    journals_count: number
    journals: { code: string; label: string; journal_type: string }[]
  }>({
    pcg_version: 'PCG 2025 (ANC 2022-06)',
    accounts_count: 85,
    journals_count: 5,
    journals: [
      { code: 'AC', label: 'Journal des Achats', journal_type: 'ACHATS' },
      { code: 'VE', label: 'Journal des Ventes', journal_type: 'VENTES' },
      { code: 'BQ', label: 'Journal de Banque', journal_type: 'TRESORERIE' },
      { code: 'OD', label: 'Opérations Diverses', journal_type: 'OD' },
      { code: 'AN', label: 'À-Nouveaux', journal_type: 'AN' },
    ],
  })
  const [initSource, setInitSource] = useState<'DEFAULT' | 'TEMPLATE'>('DEFAULT')
  const [templateCompanyId, setTemplateCompanyId] = useState<number | ''>(companies[0]?.id ?? '')
  const [templateSummary, setTemplateSummary] = useState<any>(null)
  const [templateLoading, setTemplateLoading] = useState(false)
  const [copyAccounts, setCopyAccounts] = useState(true)
  const [copyJournals, setCopyJournals] = useState(true)
  const [copyBankRules, setCopyBankRules] = useState(true)
  const [copyOcrRules, setCopyOcrRules] = useState(true)
  const [copyRevisionSettings, setCopyRevisionSettings] = useState(true)
  const [copyThirdParties, setCopyThirdParties] = useState(false)

  useEffect(() => {
    let active = true
    api
      .getCompanyDefaultsSummary()
      .then((res) => {
        if (active && res && Array.isArray(res.journals)) setDefaultsSummary(res)
      })
      .catch(() => {
        // Fallback déjà initialisé
      })
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    if (templateCompanyId === '' && companies.length > 0) {
      setTemplateCompanyId(companies[0].id)
    }
  }, [companies, templateCompanyId])

  useEffect(() => {
    if (initSource !== 'TEMPLATE' || !templateCompanyId) {
      setTemplateSummary(null)
      return
    }
    let active = true
    setTemplateLoading(true)
    api
      .getCompanyTemplateSummary(Number(templateCompanyId))
      .then((res) => {
        if (active) setTemplateSummary(res)
      })
      .catch(() => {
        if (active) setTemplateSummary(null)
      })
      .finally(() => {
        if (active) setTemplateLoading(false)
      })
    return () => {
      active = false
    }
  }, [initSource, templateCompanyId])

  // Reprise FEC + Documents attachés par PieceRef
  const [fecFile, setFecFile] = useState<File | null>(null)
  const [fecPreview, setFecPreview] = useState<any>(null)
  const [fecLoading, setFecLoading] = useState(false)
  const [reuseExisting, setReuseExisting] = useState(false)
  const [attachDocs, setAttachDocs] = useState(true)
  const [keepValidated, setKeepValidated] = useState(false)
  const [attachedFiles, setAttachedFiles] = useState<File[]>([])
  const [tpOptions, setTpOptions] = useState<FecThirdPartyOptions>(DEFAULT_FEC_THIRD_PARTY_OPTIONS)

  const applyInseeResult = (res: any) => {
    if (!res) return
    if (!res.found) {
      // Ne jamais inventer de fausses données : on garde uniquement la TVA mathématique si 9 chiffres valides
      if (res.tva_intracom) setTvaIntracom(res.tva_intracom)
      setInfoBanner('')
      setError(
        res.error ||
          `Aucune entreprise officielle trouvée dans la base INSEE / RNE pour ce SIREN. Vérifiez le numéro ou saisissez les informations manuellement.`
      )
      return
    }
    setError('')
    if (res.name) setName(res.name)
    if (res.siren) setSiren(res.siren)
    if (res.siret) setSiret(res.siret)
    if (res.tva_intracom) setTvaIntracom(res.tva_intracom)
    if (res.address) setAddress(res.address)
    if (res.postal_code) setPostalCode(res.postal_code)
    if (res.city) setCity(res.city)
    if (res.ape_code) setApeCode(res.ape_code)
    if (res.director_name) setDirectorName(res.director_name)
    if (
      res.legal_form &&
      ['SAS', 'SASU', 'SARL', 'EURL', 'SCI', 'EI', 'SELARL', 'SA', 'SNC', 'ASSOCIATION'].includes(res.legal_form)
    ) {
      setLegalForm(res.legal_form)
    }
    if (res.tax_regime) setTaxRegime(res.tax_regime)
    if (res.tax_system) setTaxSystem(res.tax_system)
    if (res.tva_regime) setTvaRegime(res.tva_regime)
    const closedNote = res.etat_administratif === 'C' ? ' • ⚠️ Entreprise cessée / radiée' : ''
    setInfoBanner(
      `Données officielles INSEE / RNE chargées : ${res.name} (${res.legal_form}${res.city ? ` • ${res.postal_code} ${res.city}` : ''})${closedNote} ✓`
    )
  }

  const runInseeLookup = async (queryOverride?: string) => {
    const q = (queryOverride ?? (siren || name)).trim()
    if (!q) return
    setInseeLoading(true)
    setError('')
    try {
      const res = await api.inseeLookup(q)
      if (res.siren) lastFetchedSiren.current = res.siren
      applyInseeResult(res)
    } catch (err: any) {
      setError(err.message || 'Erreur lors de la recherche INSEE.')
    } finally {
      setInseeLoading(false)
    }
  }

  // Remplissage automatique dès que l'utilisateur saisit 9 chiffres dans le champ SIREN
  useEffect(() => {
    const clean = siren.replace(/\D/g, '')
    if (clean.length === 9 && clean !== lastFetchedSiren.current) {
      const timer = setTimeout(() => {
        lastFetchedSiren.current = clean
        runInseeLookup(clean)
      }, 220)
      return () => clearTimeout(timer)
    }
  }, [siren])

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

  const runFecPreview = async (fileToRead: File, opts: FecThirdPartyOptions, skipInsee = false) => {
    setError('')
    setFecLoading(true)
    try {
      const prev = await api.previewFec(fileToRead, opts)
      setFecPreview(prev)
      if (!skipInsee) {
        if (prev.millesime) setMillesime(prev.millesime)
        if (prev.detected_siren && prev.detected_siren.length === 9) {
          lastFetchedSiren.current = prev.detected_siren
          setSiren(prev.detected_siren)
        }
        if (prev.insee && prev.insee.found) {
          applyInseeResult(prev.insee)
        } else if (prev.detected_siren && prev.detected_siren.length === 9) {
          await runInseeLookup(prev.detected_siren)
        }
      }
    } catch (err: any) {
      setError(err.message || 'Impossible de lire ce fichier FEC.')
      if (!skipInsee) setFecFile(null)
    } finally {
      setFecLoading(false)
    }
  }

  const handleSelectFecFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    setFecFile(f)
    setFecPreview(null)
    await runFecPreview(f, tpOptions, false)
  }

  const handleAddAttachedFiles = (e: React.ChangeEvent<HTMLInputElement>) => {
    const list = Array.from(e.target.files || [])
    e.target.value = ''
    if (!list.length) return
    setAttachDocs(true)
    setAttachedFiles((prev) => {
      const existingNames = new Set(prev.map((x) => x.name))
      return [...prev, ...list.filter((f) => !existingNames.has(f.name))]
    })
  }

  const removeAttachedFile = (fname: string) => {
    setAttachedFiles((prev) => prev.filter((f) => f.name !== fname))
  }

  const fecPieceRefSet = useMemo(() => {
    const s = new Set<string>()
    for (const ref of fecPreview?.piece_refs || []) {
      s.add(normPieceKey(String(ref)))
    }
    return s
  }, [fecPreview])

  const docsMatchPreview = useMemo(() => {
    return attachedFiles.map((f) => {
      const isZip = f.name.toLowerCase().endsWith('.zip')
      const stem = normPieceKey(fileStem(f.name))
      const full = normPieceKey(f.name)
      const matched = !isZip && (fecPieceRefSet.has(stem) || fecPieceRefSet.has(full))
      return { file: f, isZip, matched }
    })
  }, [attachedFiles, fecPieceRefSet])

  const handleSubmitManual = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    const cleanSiren = siren.replace(/\D/g, '')
    if (cleanSiren.length !== 9) {
      setError('Le SIREN doit contenir exactement 9 chiffres.')
      return
    }
    const cleanSiret = siret.replace(/\D/g, '').slice(0, 14)
    if (cleanSiret && cleanSiret.length !== 14) {
      setError('Le SIRET doit contenir exactement 14 chiffres. Laissez-le vide si vous ne le connaissez pas.')
      return
    }
    setLoading(true)
    try {
      const rofIs =
        taxRegime === 'BNC'
          ? 'BNC1'
          : taxRegime === 'SCI' && taxSystem === 'IR'
            ? 'RF1'
            : taxSystem === 'IS'
              ? 'IS1'
              : 'BIC1'
      const created = await api.createCompany({
        name,
        siren: cleanSiren,
        siret: cleanSiret,
        tva_intracom: tvaIntracom || undefined,
        ape_code: apeCode || '6201Z',
        address,
        postal_code: postalCode,
        city,
        rcs_city: city,
        legal_form: legalForm,
        tax_regime: taxRegime,
        tax_system: taxSystem,
        tva_regime: tvaRegime,
        rof_is: rofIs,
        director_name: directorName,
        initial_millesime: millesime,
        ...(initSource === 'TEMPLATE' && templateCompanyId
          ? {
              template_company_id: Number(templateCompanyId),
              copy_accounts: copyAccounts,
              copy_journals: copyJournals,
              copy_bank_rules: copyBankRules,
              copy_ocr_rules: copyOcrRules,
              copy_revision_settings: copyRevisionSettings,
              copy_third_parties: copyThirdParties,
            }
          : {}),
      })
      onCreated(created)
    } catch (err: any) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  const handleSubmitFecReprise = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    if (!fecFile) {
      setError('Veuillez sélectionner un fichier FEC (.txt ou .csv) à reprendre.')
      return
    }
    const cleanSiren = siren.replace(/\D/g, '')
    if (cleanSiren.length !== 9) {
      setError('Saisissez un SIREN à 9 chiffres (ou utilisez un nom de fichier DGFiP 123456789FEC20251231.txt).')
      return
    }
    setLoading(true)
    try {
      const res = await api.repriseDossierFec({
        fecFile,
        documents: attachDocs ? attachedFiles : [],
        attachDocuments: attachDocs && attachedFiles.length > 0,
        reuseExistingCompany: reuseExisting,
        keepValidated,
        thirdPartyMode: tpOptions.thirdPartyMode,
        supplierRoots: tpOptions.supplierRoots,
        clientRoots: tpOptions.clientRoots,
        targetSupplierPrefix: tpOptions.targetSupplierPrefix,
        targetClientPrefix: tpOptions.targetClientPrefix,
        siren: cleanSiren,
        name,
        legalForm,
        taxRegime,
        taxSystem,
        tvaRegime,
        address,
        postalCode,
        city,
        apeCode,
        directorName,
      })
      onCreated(res.company)
    } catch (err: any) {
      setError(err.message || 'Erreur lors de la reprise du dossier par FEC.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 rounded-2xl w-full max-w-2xl p-6 shadow-2xl max-h-[92vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-lg font-bold text-[#14291a] dark:text-white">
              {mode === 'FEC' ? 'Reprise de Dossier Comptable par FEC' : 'Nouvelle Fiche Client / Dossier Comptable'}
            </h2>
            <p className="text-[11px] text-[#5c7361] dark:text-slate-400">
              {mode === 'FEC'
                ? 'Créez automatiquement le dossier, le PCG, les journaux et les écritures depuis un FEC (+ justificatifs GED par N° de pièce)'
                : 'Saisissez simplement le SIREN (9 chiffres) : tous les champs sont pré-remplis automatiquement via INSEE / RNE'}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-forest-800 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Sélecteur de mode : Création manuelle / Auto SIREN vs Reprise par FEC */}
        <div className="grid grid-cols-2 p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 mb-4 text-xs">
          <button
            type="button"
            onClick={() => {
              setMode('MANUAL')
              setError('')
            }}
            className={`inline-flex items-center justify-center gap-1.5 py-2 rounded-lg font-semibold cursor-pointer transition ${
              mode === 'MANUAL'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361] hover:text-[#14291a]'
            }`}
          >
            <Building2 className="w-3.5 h-3.5" />
            Création / Auto-remplissage SIREN
          </button>
          <button
            type="button"
            onClick={() => {
              setMode('FEC')
              setError('')
            }}
            className={`inline-flex items-center justify-center gap-1.5 py-2 rounded-lg font-semibold cursor-pointer transition ${
              mode === 'FEC'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361] hover:text-[#14291a]'
            }`}
          >
            <FileSpreadsheet className="w-3.5 h-3.5" />
            Reprise complète par FEC (+ Documents)
          </button>
        </div>

        {error && (
          <div className="mb-3 p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300 text-xs font-medium">
            {error}
          </div>
        )}

        {infoBanner && (
          <div className="mb-3 p-2.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 text-pistache-900 dark:text-pistache-200 text-xs font-medium flex items-center gap-2">
            <Sparkles className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
            <span>{infoBanner}</span>
          </div>
        )}

        <form onSubmit={mode === 'FEC' ? handleSubmitFecReprise : handleSubmitManual} className="space-y-3.5">
          {/* ZONE UPLOAD FEC (uniquement en mode Reprise FEC) */}
          {mode === 'FEC' && (
            <div className="p-4 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#dce6d2] dark:border-forest-700 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-xs font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                    <Upload className="w-3.5 h-3.5 text-pistache-700" />
                    1. Fichier FEC 18 colonnes DGFiP (TAB, | ou ;)
                  </div>
                  <div className="text-[11px] text-[#5c7361]">
                    Astuce : un fichier normé <span className="num font-semibold">123456789FEC20251231.txt</span> détecte automatiquement le SIREN et pré-remplit la fiche.
                  </div>
                </div>
                <label className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-semibold cursor-pointer hover:opacity-90">
                  {fecLoading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FileSpreadsheet className="w-3.5 h-3.5" />}
                  {fecFile ? 'Changer le FEC' : 'Choisir un fichier FEC'}
                  <input type="file" accept=".txt,.csv,.fec" onChange={handleSelectFecFile} className="hidden" />
                </label>
              </div>

              {fecPreview && (
                <div className="p-3 rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 text-xs space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-bold text-[#14291a] dark:text-white truncate">{fecPreview.filename}</span>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        fecPreview.is_balanced
                          ? 'bg-pistache-100 text-pistache-900'
                          : 'bg-amber-100 text-amber-900'
                      }`}
                    >
                      {fecPreview.is_balanced ? 'Équilibré D = C ✓' : 'Écart D/C détecté'}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] text-[#445949] dark:text-slate-300 num">
                    <div>
                      Exercice : <strong>{fecPreview.millesime}</strong>
                    </div>
                    <div>
                      Écritures : <strong>{fecPreview.entries_count}</strong> ({fecPreview.lines_count} lignes)
                    </div>
                    <div>
                      Journaux / Comptes : <strong>{fecPreview.journals_count}</strong> / <strong>{fecPreview.accounts_count}</strong>
                    </div>
                    <div>
                      Pièces (PieceRef) : <strong>{fecPreview.piece_refs_count}</strong>
                    </div>
                  </div>
                  <div className="text-[10px] text-[#5c7361]">
                    Période détectée : du <strong>{fecPreview.start_date}</strong> au <strong>{fecPreview.end_date}</strong> • Séparateur :{' '}
                    <strong>{fecPreview.separator}</strong>
                  </div>
                  <FecThirdPartyRootsPanel
                    analysis={fecPreview.third_party_analysis}
                    postImportHints={fecPreview.post_import_hints}
                    options={tpOptions}
                    loading={fecLoading}
                    onChange={(next, refreshNow) => {
                      setTpOptions(next)
                      if (refreshNow && fecFile) {
                        void runFecPreview(fecFile, next, true)
                      }
                    }}
                    onRefreshPreview={() => {
                      if (fecFile) void runFecPreview(fecFile, tpOptions, true)
                    }}
                  />
                </div>
              )}

              <label className="flex items-start gap-2 text-xs cursor-pointer">
                <input
                  type="checkbox"
                  checked={keepValidated}
                  onChange={(e) => setKeepValidated(e.target.checked)}
                  className="mt-0.5 accent-pistache-600"
                />
                <span>
                  <strong className="text-[#14291a] dark:text-white">Garder validées les écritures déjà validées</strong>
                  <span className="block text-[11px] text-[#5c7361]">
                    Celles qui portent une date de validation dans le FEC ne seront plus modifiables. Sinon, tout arrive en brouillard.
                  </span>
                </span>
              </label>

              {/* Option Attachement Documents GED par correspondance PieceRef == nom du fichier */}
              <div className="pt-2 border-t border-[#e3ecd9] dark:border-forest-700 space-y-2">
                <label className="flex items-start gap-2 text-xs cursor-pointer">
                  <input
                    type="checkbox"
                    checked={attachDocs}
                    onChange={(e) => setAttachDocs(e.target.checked)}
                    className="mt-0.5 accent-pistache-600"
                  />
                  <span>
                    <strong className="text-[#14291a] dark:text-white">
                      Attacher automatiquement les pièces justificatives (GED)
                    </strong>
                    <span className="block text-[11px] text-[#5c7361]">
                      Condition stricte : le nom du document (sans extension) doit être identique au numéro de pièce (<span className="num font-semibold">PieceRef</span>) dans le FEC (ex. <span className="num">FA-2025-001.pdf</span> ↔ <span className="num">FA-2025-001</span>). Archives <span className="num">.zip</span> supportées.
                    </span>
                  </span>
                </label>

                {attachDocs && (
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 hover:bg-pistache-50 text-xs font-semibold cursor-pointer">
                        <Paperclip className="w-3.5 h-3.5 text-pistache-700" />
                        Sélectionner des documents (PDF, images ou .zip)
                        <input
                          type="file"
                          multiple
                          accept=".pdf,.png,.jpg,.jpeg,.webp,.zip,.xml,.txt"
                          onChange={handleAddAttachedFiles}
                          className="hidden"
                        />
                      </label>
                      {attachedFiles.length > 0 && (
                        <span className="text-[11px] font-semibold text-[#445949]">
                          {attachedFiles.length} fichier(s) sélectionné(s)
                        </span>
                      )}
                    </div>

                    {docsMatchPreview.length > 0 && (
                      <div className="max-h-32 overflow-y-auto rounded-xl bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 divide-y divide-[#eef3e8] dark:divide-forest-800 text-[11px]">
                        {docsMatchPreview.map(({ file, isZip, matched }) => (
                          <div key={file.name} className="px-2.5 py-1.5 flex items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 truncate">
                              <FileText className="w-3 h-3 text-[#5c7361] shrink-0" />
                              <span className="num truncate">{file.name}</span>
                            </span>
                            <div className="flex items-center gap-1.5 shrink-0">
                              {isZip ? (
                                <span className="px-1.5 py-0.5 rounded bg-sky-100 text-sky-900 text-[10px] font-bold">
                                  Archive ZIP
                                </span>
                              ) : !fecPreview ? (
                                <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px] font-semibold">
                                  En attente FEC
                                </span>
                              ) : matched ? (
                                <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-pistache-100 text-pistache-900 text-[10px] font-bold">
                                  <CheckCircle2 className="w-3 h-3 text-pistache-700" /> Match PieceRef ✓
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 text-[10px] font-bold">
                                  <AlertTriangle className="w-3 h-3" /> Aucun PieceRef
                                </span>
                              )}
                              <button
                                type="button"
                                onClick={() => removeAttachedFile(file.name)}
                                className="p-0.5 text-slate-400 hover:text-red-600 cursor-pointer"
                              >
                                <X className="w-3 h-3" />
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* CHAMP SIREN AVEC AUTO-REMPLISSAGE AUTOMATIQUE */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 items-end">
            <div className="sm:col-span-2">
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">
                SIREN (9 chiffres) — remplissage automatique dès le 9e chiffre
              </label>
              <div className="relative">
                <input
                  required
                  value={siren}
                  onChange={(e) => {
                    const digits = e.target.value.replace(/[^\d\s]/g, '')
                    setSiren(digits)
                  }}
                  placeholder="Ex: 552100554"
                  maxLength={11}
                  className="w-full num px-3.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500"
                />
                {inseeLoading && (
                  <Loader2 className="w-4 h-4 animate-spin text-pistache-600 absolute right-3 top-1/2 -translate-y-1/2" />
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={() => runInseeLookup()}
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
                {['SAS', 'SASU', 'SARL', 'EURL', 'SCI', 'EI', 'SELARL', 'SA', 'SNC', 'ASSOCIATION'].map((lf) => (
                  <option key={lf} value={lf}>
                    {lf === 'ASSOCIATION' ? 'Association (Loi 1901)' : lf}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">SIRET (14 chiffres)</label>
              <input
                value={siret}
                onChange={(e) => setSiret(e.target.value)}
                placeholder="Auto-calculé si vide"
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">N° TVA Intracom</label>
              <input
                value={tvaIntracom}
                onChange={(e) => setTvaIntracom(e.target.value)}
                placeholder="FR..."
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Code APE / NAF</label>
              <input
                value={apeCode}
                onChange={(e) => setApeCode(e.target.value)}
                placeholder="6201Z"
                className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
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

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Code postal</label>
              <input
                value={postalCode}
                onChange={(e) => setPostalCode(e.target.value)}
                placeholder="75008"
                className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Ville / RCS</label>
              <input
                value={city}
                onChange={(e) => setCity(e.target.value)}
                placeholder="Paris"
                className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              />
            </div>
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
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Régime TVA</label>
              <select
                value={tvaRegime}
                onChange={(e) => setTvaRegime(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
              >
                <option value="CA3_MENSUEL">CA3 Mensuelle</option>
                <option value="CA3_TRIMESTRIEL">CA3 Trimestrielle</option>
                <option value="CA12">CA12, puis CA3 trimestrielle dès 2027</option>
                <option value="CA12_MENSUEL">CA12, puis CA3 mensuelle dès 2027</option>
                <option value="FRANCHISE">Franchise en base de TVA</option>
              </select>
            </div>
            {mode === 'MANUAL' ? (
              <div>
                <label className="block text-xs font-semibold text-[#445949] dark:text-slate-300 mb-1">Millésime initial</label>
                <select
                  value={millesime}
                  onChange={(e) => setMillesime(Number(e.target.value))}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
                >
                  <option value={2024}>2024</option>
                  <option value={2025}>2025 (ANC 2022-06)</option>
                  <option value={2026}>2026 (Factur-X)</option>
                  <option value={2027}>2027 (TDFC 2027)</option>
                </select>
              </div>
            ) : (
              <div className="flex items-end pb-1">
                <label className="flex items-center gap-2 text-xs text-[#445949] dark:text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={reuseExisting}
                    onChange={(e) => setReuseExisting(e.target.checked)}
                    className="accent-pistache-600"
                  />
                  Reprendre dans le dossier existant si le SIREN existe déjà
                </label>
              </div>
            )}
          </div>

          {mode === 'MANUAL' && (
            <div className="p-3.5 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#dce6d2] dark:border-forest-700 space-y-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                  <BookOpen className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400" />
                  Plan comptable, journaux &amp; modèle d’initialisation
                </div>
                <span className="text-[10px] font-semibold text-[#5c7361] dark:text-slate-400">
                  Créé automatiquement à l’ouverture du dossier
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setInitSource('DEFAULT')}
                  className={`text-left p-2.5 rounded-xl border transition cursor-pointer ${
                    initSource === 'DEFAULT'
                      ? 'bg-white dark:bg-forest-900 border-pistache-500 ring-1 ring-pistache-500/40'
                      : 'bg-white/60 dark:bg-forest-900/40 border-[#dce6d2] dark:border-forest-700 hover:bg-white'
                  }`}
                >
                  <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                    <BookOpen className="w-3.5 h-3.5 text-pistache-600" />
                    Modèle standard par défaut
                  </div>
                  <div className="text-[11px] text-[#5c7361] dark:text-slate-400 mt-0.5">
                    <strong className="num">{defaultsSummary.accounts_count}</strong> comptes {defaultsSummary.pcg_version} +{' '}
                    <strong className="num">{defaultsSummary.journals_count}</strong> journaux
                  </div>
                </button>

                <button
                  type="button"
                  disabled={companies.length === 0}
                  onClick={() => setInitSource('TEMPLATE')}
                  className={`text-left p-2.5 rounded-xl border transition ${
                    companies.length === 0
                      ? 'opacity-50 cursor-not-allowed bg-white/40 dark:bg-forest-900/30 border-[#dce6d2] dark:border-forest-700'
                      : initSource === 'TEMPLATE'
                        ? 'bg-white dark:bg-forest-900 border-pistache-500 ring-1 ring-pistache-500/40 cursor-pointer'
                        : 'bg-white/60 dark:bg-forest-900/40 border-[#dce6d2] dark:border-forest-700 hover:bg-white cursor-pointer'
                  }`}
                >
                  <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                    <Copy className="w-3.5 h-3.5 text-pistache-600" />
                    Prendre modèle sur un dossier existant
                  </div>
                  <div className="text-[11px] text-[#5c7361] dark:text-slate-400 mt-0.5">
                    {companies.length > 0
                      ? `${companies.length} dossier(s) disponible(s) comme modèle`
                      : 'Aucun dossier existant disponible'}
                  </div>
                </button>
              </div>

              {initSource === 'DEFAULT' ? (
                <div className="p-2.5 rounded-xl bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 space-y-2">
                  <div className="text-[11px] text-[#445949] dark:text-slate-300">
                    Un dossier vide est automatiquement initialisé avec{' '}
                    <strong className="text-[#14291a] dark:text-white num">
                      {defaultsSummary.accounts_count} comptes ({defaultsSummary.pcg_version})
                    </strong>{' '}
                    (classes 1 à 7, mapping IFRS et facteurs carbone EEIO) et{' '}
                    <strong className="text-[#14291a] dark:text-white num">
                      {defaultsSummary.journals_count} journaux comptables
                    </strong>{' '}
                    :
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {defaultsSummary.journals.map((j) => (
                      <span
                        key={j.code}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg bg-[#eef4e7] dark:bg-forest-800 border border-[#d6e2ca] dark:border-forest-700 text-[10px] font-semibold text-[#14291a] dark:text-pistache-300"
                      >
                        <span className="num font-bold text-pistache-700 dark:text-pistache-400">{j.code}</span>
                        <span>{j.label}</span>
                      </span>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="p-3 rounded-xl bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label className="text-[11px] font-semibold text-[#445949] dark:text-slate-300">
                      Dossier modèle source
                    </label>
                    {templateSummary && (
                      <button
                        type="button"
                        onClick={() => {
                          if (templateSummary.tax_regime) setTaxRegime(templateSummary.tax_regime)
                          if (templateSummary.tax_system) setTaxSystem(templateSummary.tax_system)
                          if (templateSummary.tva_regime) setTvaRegime(templateSummary.tva_regime)
                          setInfoBanner(
                            `Régimes fiscal (${templateSummary.tax_regime}), imposition (${templateSummary.tax_system}) et TVA (${templateSummary.tva_regime}) repris depuis « ${templateSummary.company_name} ».`
                          )
                        }}
                        className="inline-flex items-center gap-1 text-[10px] font-bold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer"
                      >
                        <Sparkles className="w-3 h-3" />
                        Reprendre régimes fiscaux &amp; TVA du modèle
                      </button>
                    )}
                  </div>

                  <select
                    value={templateCompanyId}
                    onChange={(e) => setTemplateCompanyId(e.target.value ? Number(e.target.value) : '')}
                    className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs font-semibold"
                  >
                    {companies.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name} — SIREN {c.siren} ({c.legal_form})
                      </option>
                    ))}
                  </select>

                  {templateLoading ? (
                    <div className="flex items-center gap-1.5 text-[11px] text-[#5c7361] py-1">
                      <Loader2 className="w-3.5 h-3.5 animate-spin text-pistache-600" />
                      Analyse de la structure du dossier modèle...
                    </div>
                  ) : templateSummary ? (
                    <div className="space-y-2">
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[11px]">
                        <label className="flex items-start gap-2 p-1.5 rounded-lg hover:bg-[#f6f9f2] dark:hover:bg-forest-800/60 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={copyAccounts}
                            onChange={(e) => setCopyAccounts(e.target.checked)}
                            className="mt-0.5 accent-pistache-600"
                          />
                          <span>
                            <strong className="text-[#14291a] dark:text-white">Plan comptable général</strong>
                            <span className="block text-[10px] text-[#5c7361] num">
                              {templateSummary.general_accounts_count} compte(s) généraux
                              {!copyAccounts ? ' (repli PCG 2025 par défaut)' : ''}
                            </span>
                          </span>
                        </label>

                        <label className="flex items-start gap-2 p-1.5 rounded-lg hover:bg-[#f6f9f2] dark:hover:bg-forest-800/60 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={copyJournals}
                            onChange={(e) => setCopyJournals(e.target.checked)}
                            className="mt-0.5 accent-pistache-600"
                          />
                          <span>
                            <strong className="text-[#14291a] dark:text-white">Journaux comptables</strong>
                            <span className="block text-[10px] text-[#5c7361] num">
                              {templateSummary.journals_count} journal(aux) (
                              {templateSummary.journals.slice(0, 6).map((j: any) => j.code).join(', ')}
                              {templateSummary.journals.length > 6 ? '…' : ''})
                            </span>
                          </span>
                        </label>

                        <label className="flex items-start gap-2 p-1.5 rounded-lg hover:bg-[#f6f9f2] dark:hover:bg-forest-800/60 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={copyBankRules}
                            onChange={(e) => setCopyBankRules(e.target.checked)}
                            className="mt-0.5 accent-pistache-600"
                          />
                          <span>
                            <strong className="text-[#14291a] dark:text-white">Règles bancaires</strong>
                            <span className="block text-[10px] text-[#5c7361] num">
                              {templateSummary.bank_rules_count} règle(s) d’imputation auto
                            </span>
                          </span>
                        </label>

                        <label className="flex items-start gap-2 p-1.5 rounded-lg hover:bg-[#f6f9f2] dark:hover:bg-forest-800/60 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={copyOcrRules}
                            onChange={(e) => setCopyOcrRules(e.target.checked)}
                            className="mt-0.5 accent-pistache-600"
                          />
                          <span>
                            <strong className="text-[#14291a] dark:text-white">Règles OCR fournisseurs</strong>
                            <span className="block text-[10px] text-[#5c7361] num">
                              {templateSummary.ocr_rules_count} règle(s) d’imputation OCR
                            </span>
                          </span>
                        </label>

                        <label className="flex items-start gap-2 p-1.5 rounded-lg hover:bg-[#f6f9f2] dark:hover:bg-forest-800/60 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={copyRevisionSettings}
                            onChange={(e) => setCopyRevisionSettings(e.target.checked)}
                            className="mt-0.5 accent-pistache-600"
                          />
                          <span>
                            <strong className="text-[#14291a] dark:text-white">Seuil de révision</strong>
                            <span className="block text-[10px] text-[#5c7361] num">
                              {templateSummary.has_revision_settings
                                ? `${templateSummary.materiality_amount} € / ${templateSummary.materiality_pct_ca} % CA`
                                : 'Paramètres standard (500 €)'}
                            </span>
                          </span>
                        </label>

                        <label className="flex items-start gap-2 p-1.5 rounded-lg hover:bg-[#f6f9f2] dark:hover:bg-forest-800/60 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={copyThirdParties}
                            onChange={(e) => setCopyThirdParties(e.target.checked)}
                            className="mt-0.5 accent-pistache-600"
                          />
                          <span>
                            <strong className="text-[#14291a] dark:text-white">Tiers &amp; auxiliaires</strong>
                            <span className="block text-[10px] text-[#5c7361] num">
                              {templateSummary.third_parties_count} tiers · {templateSummary.auxiliary_accounts_count} aux.
                            </span>
                          </span>
                        </label>
                      </div>

                      <div className="text-[10px] text-[#5c7361] dark:text-slate-400 pt-1 border-t border-[#eef3e8] dark:border-forest-800">
                        Aucune écriture comptable, pièce GED ni mouvement bancaire n’est copié : le nouveau dossier démarre vierge.
                      </div>
                    </div>
                  ) : null}
                </div>
              )}
            </div>
          )}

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
              disabled={loading || (mode === 'FEC' && !fecFile)}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50"
            >
              {loading && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              {loading
                ? mode === 'FEC'
                  ? 'Reprise FEC en cours...'
                  : 'Création...'
                : mode === 'FEC'
                  ? `Reprendre le dossier FEC${attachDocs && attachedFiles.length > 0 ? ` (+ ${attachedFiles.length} doc.)` : ''}`
                  : initSource === 'TEMPLATE' && templateCompanyId
                    ? 'Créer le Dossier à partir du modèle'
                    : 'Créer la Fiche Client & Initialiser PCG'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
