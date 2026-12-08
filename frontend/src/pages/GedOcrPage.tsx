import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  FolderArchive,
  Upload,
  Search,
  Link2,
  FileText,
  Download,
  Archive,
  Trash2,
  Plus,
  CheckCircle2,
  Sparkles,
  BookmarkCheck,
  X,
  AlertCircle,
  Layers,
  CheckSquare,
  Square,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { SaisieGuideeModal } from '../components/saisie/SaisieGuideeModal'
import { Account, Company, FiscalYear, JournalEntry, SupplierOcrRule } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

const CATS: Record<string, string> = {
  ACHATS: 'Achats',
  VENTES: 'Ventes',
  BANQUE: 'Banque',
  JURIDIQUE: 'Juridique',
  FISCAL: 'Fiscal',
  SOCIAL: 'Social',
  REVISION: 'Révision',
  AUTRE: 'Autre',
}

function normalizeCat(raw: string): string {
  const u = (raw || 'ACHATS').toUpperCase()
  if (u === 'FACTURE') return 'ACHATS'
  if (u === 'KBIS' || u === 'STATUTS' || u === 'BAIL' || u === 'PV_AG') return 'JURIDIQUE'
  if (u === 'EMPRUNT') return 'BANQUE'
  return CATS[u] ? u : 'AUTRE'
}

function normalizeStatus(d: any): 'A_TRAITER' | 'RATTACHEE' | 'ARCHIVEE' {
  const s = String(d.status || '').toUpperCase()
  if (s === 'ARCHIVEE') return 'ARCHIVEE'
  if (d.linked_entry_id || s === 'RATTACHEE' || s === 'COMPTABILISE') return 'RATTACHEE'
  return 'A_TRAITER'
}

const STATUS_META: Record<'A_TRAITER' | 'RATTACHEE' | 'ARCHIVEE', { label: string; cls: string }> = {
  A_TRAITER: { label: 'À traiter', cls: 'bg-amber-100 text-amber-900 border-amber-300' },
  RATTACHEE: { label: 'Rattachée', cls: 'bg-pistache-100 text-pistache-900 border-pistache-300' },
  ARCHIVEE: { label: 'Archivée', cls: 'bg-slate-100 text-slate-600 border-slate-300' },
}

const fmtSize = (n: number) =>
  n > 1048576 ? `${(n / 1048576).toFixed(1).replace('.', ',')} Mo` : `${Math.max(1, Math.round(n / 1024))} Ko`

const norm = (s: string) =>
  String(s || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')

export const GedOcrPage: React.FC<Props> = ({ company, fy }) => {
  const [viewMode, setViewMode] = useState<'GED' | 'RULES'>('GED')
  const [docs, setDocs] = useState<any[]>([])
  const [entries, setEntries] = useState<JournalEntry[]>([])
  const [accounts, setAccounts] = useState<Account[]>([])
  const [thirdParties, setThirdParties] = useState<any[]>([])
  const [rules, setRules] = useState<SupplierOcrRule[]>([])
  const [ocrStatus, setOcrStatus] = useState<any | null>(null)

  // Sidebar tree filters (mzc-expert style)
  const [catFilter, setCatFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState<'' | 'A_TRAITER' | 'RATTACHEE' | 'ARCHIVEE'>('A_TRAITER')
  const [search, setSearch] = useState('')
  const [checkedIds, setCheckedIds] = useState<number[]>([])
  const [dragOver, setDragOver] = useState(false)

  // Modals
  const [selectedDoc, setSelectedDoc] = useState<any | null>(null)
  const [guideeDoc, setGuideeDoc] = useState<any | null>(null)
  const [entrySearch, setEntrySearch] = useState('')
  const [deleteConfirm, setDeleteConfirm] = useState<any | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')
  const dropInputRef = useRef<HTMLInputElement>(null)

  // Supplier rules form
  const [ruleSiren, setRuleSiren] = useState('')
  const [ruleName, setRuleName] = useState('')
  const [ruleAcc, setRuleAcc] = useState('626000')
  const [ruleJournal, setRuleJournal] = useState('AC')
  const [ruleTva, setRuleTva] = useState('20')

  const loadAll = async () => {
    const [d, e, a, crm, r, ocr] = await Promise.all([
      api.listGed(company.id),
      api.listEntries(company.id, fy.id),
      api.listAccounts(company.id),
      api.getCrm(company.id, fy.id).catch(() => ({ third_parties: [] })),
      api.listSupplierOcrRules(company.id),
      api.getOcrStatus().catch(() => null),
    ])
    setDocs(d)
    setEntries(e)
    setAccounts(a)
    setThirdParties(crm.third_parties || [])
    setRules(r)
    if (ocr) setOcrStatus(ocr)
    if (selectedDoc) {
      const updated = d.find((x: any) => x.id === selectedDoc.id)
      setSelectedDoc(updated || null)
    }
  }

  useEffect(() => {
    setCheckedIds([])
    setSelectedDoc(null)
    void loadAll()
  }, [company.id, fy.id])

  const filteredDocs = useMemo(() => {
    const nq = norm(search)
    return docs.filter((d) => {
      const c = normalizeCat(d.category)
      const st = normalizeStatus(d)
      if (catFilter && c !== catFilter) return false
      if (statusFilter && st !== statusFilter) return false
      if (nq) {
        const hay = norm(`${d.filename} ${d.ocr_data?.supplier_name || ''} ${d.ocr_data?.siren || ''}`)
        if (!hay.includes(nq)) return false
      }
      return true
    })
  }, [docs, catFilter, statusFilter, search])

  const pendingDocs = useMemo(
    () => docs.filter((d) => normalizeStatus(d) === 'A_TRAITER'),
    [docs]
  )
  const matchableCount = useMemo(
    () => pendingDocs.filter((d) => Number(d.ocr_data?.amount_ttc || 0) > 0).length,
    [pendingDocs]
  )

  const handleFilesDrop = async (files: File[]) => {
    if (!files.length) return
    setBusy(true)
    setMsg('')
    setErrMsg('')
    try {
      const targetCat = catFilter || 'ACHATS'
      if (files.length === 1) {
        const uploaded = await api.uploadGed(company.id, fy.id, 'ANNUEL', targetCat, files[0])
        const ruleHint = uploaded.ocr_data?.rule_matched
          ? ` (règle SIREN ${uploaded.ocr_data.suggested_account} appliquée)`
          : ''
        setMsg(`Pièce « ${uploaded.filename} » déposée & lue par OCR${ruleHint} ✓`)
      } else {
        const res = await api.uploadGedBatch(company.id, fy.id, 'ANNUEL', targetCat, files)
        setMsg(`${res.uploaded_count} pièce(s) déposée(s) et analysée(s) par OCR ✓`)
      }
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors du dépôt en GED.')
    } finally {
      setBusy(false)
    }
  }

  const handleAutoMatch = async () => {
    setBusy(true)
    setMsg('')
    setErrMsg('')
    try {
      const res = await api.autoMatchGed(company.id, fy.id)
      setMsg(
        res.matched_count > 0
          ? `${res.matched_count} pièce(s) rattachée(s) automatiquement à leur écriture ✓`
          : 'Aucune correspondance unique assez sûre — ouvrez chaque pièce pour rattacher ou créer l’écriture.'
      )
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setBusy(false)
    }
  }

  const handleBookBatch = async () => {
    const eligible = checkedIds.filter((id) => {
      const d = docs.find((x) => x.id === id)
      return d && normalizeStatus(d) === 'A_TRAITER'
    })
    if (!eligible.length) return
    setBusy(true)
    setMsg('')
    setErrMsg('')
    try {
      const items = eligible.map((id) => {
        const d = docs.find((x) => x.id === id)
        const o = d?.ocr_data || {}
        return {
          doc_id: id,
          siren: o.siren || '',
          supplier_name: o.supplier_name || d.filename,
          invoice_number: o.invoice_number || `OCR-${id}`,
          issue_date: o.issue_date || fy.end_date,
          journal_code: o.suggested_journal || 'AC',
          account_num: o.suggested_account || '607000',
          tva_rate: o.tva_rate ?? 20.0,
          amount_ht: o.amount_ht,
          amount_tva: o.amount_tva,
          amount_ttc: o.amount_ttc,
          memorize_rule: true,
        }
      })
      const res = await api.bookGedBatch(company.id, { fiscal_year_id: fy.id, items })
      setCheckedIds([])
      setMsg(`${res.booked_count} facture(s) comptabilisée(s) par lot • ${res.rules_updated} règle(s) SIREN mémorisée(s) ✓`)
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setBusy(false)
    }
  }

  // Candidate entries for attaching to selectedDoc inside PieceModal
  const candidateEntries = useMemo(() => {
    if (!selectedDoc) return []
    const ttc = Number(selectedDoc.ocr_data?.amount_ttc || 0)
    const nq = norm(entrySearch)
    return entries
      .map((e) => {
        const tot = Math.round(e.lines.reduce((s, l) => s + (l.debit || 0), 0) * 100) / 100
        const exactMatch = ttc > 0 && Math.abs(tot - ttc) <= 0.05
        return { entry: e, tot, exactMatch }
      })
      .filter(({ entry }) => {
        if (!nq) return true
        return norm(`${entry.ecriture_num} ${entry.piece_ref} ${entry.label}`).includes(nq)
      })
      .sort((a, b) => Number(b.exactMatch) - Number(a.exactMatch))
      .slice(0, 12)
  }, [selectedDoc, entries, entrySearch])

  const probableMatch = useMemo(
    () => candidateEntries.find((c) => c.exactMatch && selectedDoc?.linked_entry_id !== c.entry.id) || null,
    [candidateEntries, selectedDoc]
  )

  const handleSaveRule = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrMsg('')
    try {
      const saved = await api.upsertSupplierOcrRule(company.id, {
        siren: ruleSiren,
        supplier_name: ruleName,
        default_account_num: ruleAcc,
        default_journal_code: ruleJournal,
        default_tva_rate: parseFloat(ruleTva) || 20,
      })
      setMsg(`Règle SIREN ${saved.siren} enregistrée (${saved.default_account_num} / ${saved.default_journal_code}) ✓`)
      setRuleSiren('')
      setRuleName('')
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message)
    }
  }

  return (
    <div className="space-y-4">
      {/* Compact Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white tracking-tight">
            GED · Pièces justificatives & OCR
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-0.5">
            Classement par catégories, lecture OCR & mémoire SIREN, rapprochement automatique et création d’écriture côte-à-côte
          </p>
          {ocrStatus && (
            <div className="flex flex-wrap items-center gap-1.5 mt-2">
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-pistache-100 text-pistache-900 dark:bg-pistache-500/20 dark:text-pistache-200 border border-pistache-300/80 dark:border-pistache-500/30">
                <Sparkles className="w-3 h-3" />
                OCR Gratuit : {ocrStatus.recommended_label || ocrStatus.active_scan_engine}
              </span>
              <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-[#f3f7ee] dark:bg-forest-800 text-[#4f6755] dark:text-slate-300 border border-[#dce6d2] dark:border-forest-700">
                Factur-X XML + PDF Natif + Scans PNG/JPG/PDF
              </span>
              {ocrStatus.use_ai_for_ocr && (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 dark:bg-emerald-900/30 text-emerald-800 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-700">
                  + Affinage IA ({ocrStatus.ai_model || ocrStatus.ai_provider || 'actif'})
                </span>
              )}
            </div>
          )}
        </div>

        <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-xs">
          <button
            type="button"
            onClick={() => setViewMode('GED')}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
              viewMode === 'GED'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361]'
            }`}
          >
            <FolderArchive className="w-3.5 h-3.5" />
            Pièces GED ({docs.length})
          </button>
          <button
            type="button"
            onClick={() => setViewMode('RULES')}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
              viewMode === 'RULES'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361]'
            }`}
          >
            <BookmarkCheck className="w-3.5 h-3.5" />
            Règles Fournisseurs ({rules.length})
          </button>
        </div>
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200 flex items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0" />
            {msg}
          </span>
          <button type="button" onClick={() => setMsg('')} className="cursor-pointer opacity-70 hover:opacity-100">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {errMsg && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-300 text-xs font-semibold text-red-800 flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{errMsg}</span>
        </div>
      )}

      {viewMode === 'GED' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* LEFT: Category & Status Tree (mzc-expert layout) */}
          <aside className="lg:col-span-3 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-3.5 space-y-4 shadow-xs text-xs">
            <div className="space-y-1">
              <div className="px-2 pb-1 text-[10px] font-bold uppercase tracking-wider text-[#7a8f7e]">
                Catégories
              </div>
              <button
                type="button"
                onClick={() => setCatFilter('')}
                className={`w-full px-2.5 py-1.5 rounded-xl flex items-center justify-between font-semibold cursor-pointer transition ${
                  !catFilter
                    ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950'
                    : 'hover:bg-[#f5f8f1] dark:hover:bg-forest-800 text-[#445949] dark:text-slate-200'
                }`}
              >
                <span>Toutes</span>
                <span className="num text-[11px] opacity-80">{docs.length}</span>
              </button>
              {Object.entries(CATS).map(([key, label]) => {
                const count = docs.filter((d) => normalizeCat(d.category) === key).length
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setCatFilter(key)}
                    className={`w-full px-2.5 py-1.5 rounded-xl flex items-center justify-between font-semibold cursor-pointer transition ${
                      catFilter === key
                        ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950'
                        : 'hover:bg-[#f5f8f1] dark:hover:bg-forest-800 text-[#445949] dark:text-slate-200'
                    }`}
                  >
                    <span>{label}</span>
                    <span className="num text-[11px] opacity-80">{count}</span>
                  </button>
                )
              })}
            </div>

            <div className="space-y-1 pt-3 border-t border-[#eef3e8] dark:border-forest-800">
              <div className="px-2 pb-1 text-[10px] font-bold uppercase tracking-wider text-[#7a8f7e]">
                Statut
              </div>
              <button
                type="button"
                onClick={() => setStatusFilter('')}
                className={`w-full px-2.5 py-1.5 rounded-xl flex items-center justify-between font-semibold cursor-pointer ${
                  !statusFilter
                    ? 'bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300'
                    : 'hover:bg-[#f5f8f1] dark:hover:bg-forest-800 text-[#5c7361]'
                }`}
              >
                <span>Tous</span>
                <span className="num text-[11px]">{docs.length}</span>
              </button>
              {(['A_TRAITER', 'RATTACHEE', 'ARCHIVEE'] as const).map((st) => {
                const count = docs.filter((d) => normalizeStatus(d) === st).length
                return (
                  <button
                    key={st}
                    type="button"
                    onClick={() => setStatusFilter(st)}
                    className={`w-full px-2.5 py-1.5 rounded-xl flex items-center justify-between font-semibold cursor-pointer ${
                      statusFilter === st
                        ? 'bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300'
                        : 'hover:bg-[#f5f8f1] dark:hover:bg-forest-800 text-[#5c7361]'
                    }`}
                  >
                    <span>{STATUS_META[st].label}</span>
                    <span className="num text-[11px]">{count}</span>
                  </button>
                )
              })}
            </div>
          </aside>

          {/* RIGHT: Dropzone, Actions Toolbar & Pieces Table */}
          <div className="lg:col-span-9 space-y-4">
            {/* Compact Drag-and-Drop Zone */}
            <div
              onClick={() => dropInputRef.current?.click()}
              onDragOver={(e) => {
                e.preventDefault()
                setDragOver(true)
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault()
                setDragOver(false)
                void handleFilesDrop(Array.from(e.dataTransfer.files))
              }}
              className={`p-4 rounded-2xl border-2 border-dashed flex items-center justify-center gap-3 cursor-pointer transition text-xs ${
                dragOver
                  ? 'border-pistache-600 bg-pistache-50/70'
                  : 'border-[#cbd8be] dark:border-forest-700 bg-white dark:bg-forest-900 hover:border-pistache-500'
              }`}
            >
              <Upload className="w-5 h-5 text-pistache-600 shrink-0" />
              <span className="font-semibold text-[#14291a] dark:text-white">
                {busy
                  ? 'Envoi et lecture OCR des pièces…'
                  : `Déposez des factures, tickets ou relevés (PDF, images, XML) dans « ${
                      catFilter ? CATS[catFilter] : 'Achats'
                    } » ou cliquez pour choisir`}
              </span>
              <input
                ref={dropInputRef}
                type="file"
                multiple
                accept="application/pdf,image/*,.txt,.xml"
                className="hidden"
                onChange={(e) => {
                  void handleFilesDrop(Array.from(e.target.files || []))
                  e.target.value = ''
                }}
              />
            </div>

            {/* Action & Search Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                {matchableCount > 0 && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleAutoMatch()}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 font-semibold text-[#14291a] dark:text-pistache-300 hover:bg-[#f5f8f1] cursor-pointer"
                  >
                    <Link2 className="w-3.5 h-3.5 text-pistache-600" />
                    Rapprocher automatiquement ({matchableCount})
                  </button>
                )}
                {checkedIds.length > 0 && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleBookBatch()}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer"
                  >
                    <Layers className="w-3.5 h-3.5" />
                    Comptabiliser la sélection ({checkedIds.length})
                  </button>
                )}
              </div>

              <div className="relative min-w-[240px] flex-1 max-w-sm">
                <Search className="w-3.5 h-3.5 text-[#7a8f7e] absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Nom de pièce, fournisseur ou SIREN…"
                  className="w-full pl-8 pr-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900"
                />
              </div>
            </div>

            {/* GED Pieces Table */}
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase tracking-wider text-[#5c7361] border-b border-[#e6ece0] dark:border-forest-700">
                    <tr>
                      <th className="w-9 px-3 py-2.5 text-center" />
                      <th className="px-3 py-2.5 text-left">Pièce</th>
                      <th className="px-3 py-2.5 text-left">Fournisseur lu</th>
                      <th className="px-3 py-2.5 text-right">TTC lu</th>
                      <th className="px-3 py-2.5 text-left">Catégorie</th>
                      <th className="px-3 py-2.5 text-left">Statut</th>
                      <th className="px-3 py-2.5 text-left">Déposée le</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {filteredDocs.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="px-4 py-10 text-center text-[#5c7361]">
                          {docs.length > 0
                            ? 'Aucune pièce ne correspond aux filtres sélectionnés.'
                            : 'Déposez les premières pièces justificatives du dossier dans la zone ci-dessus.'}
                        </td>
                      </tr>
                    ) : (
                      filteredDocs.map((d) => {
                        const st = normalizeStatus(d)
                        const cat = normalizeCat(d.category)
                        const o = d.ocr_data || {}
                        const checked = checkedIds.includes(d.id)
                        return (
                          <tr
                            key={d.id}
                            onClick={() => {
                              setEntrySearch('')
                              setSelectedDoc(d)
                            }}
                            className="cursor-pointer hover:bg-[#f7faf3] dark:hover:bg-forest-800/50 transition-colors"
                          >
                            <td
                              className="px-3 py-2.5 text-center"
                              onClick={(e) => {
                                e.stopPropagation()
                                if (st === 'A_TRAITER') {
                                  setCheckedIds((prev) =>
                                    prev.includes(d.id) ? prev.filter((x) => x !== d.id) : [...prev, d.id]
                                  )
                                }
                              }}
                            >
                              {st === 'A_TRAITER' ? (
                                checked ? (
                                  <CheckSquare className="w-4 h-4 text-pistache-600 mx-auto" />
                                ) : (
                                  <Square className="w-4 h-4 text-slate-400 mx-auto" />
                                )
                              ) : (
                                <CheckCircle2 className="w-4 h-4 text-pistache-600 mx-auto" />
                              )}
                            </td>
                            <td className="px-3 py-2.5 font-semibold text-[#14291a] dark:text-white">
                              <div className="flex items-center gap-2">
                                <FileText className="w-4 h-4 text-pistache-600 shrink-0" />
                                <span className="truncate max-w-[240px]">{d.filename}</span>
                                {o.rule_matched && (
                                  <span className="inline-flex items-center gap-0.5 px-1.5 py-0.2 rounded bg-pistache-100 text-pistache-900 text-[9px] font-bold shrink-0">
                                    <Sparkles className="w-2.5 h-2.5" /> SIREN ✓
                                  </span>
                                )}
                              </div>
                            </td>
                            <td className="px-3 py-2.5 text-[#445949] dark:text-slate-300">
                              {o.supplier_name || <span className="text-[#94a898]">—</span>}
                            </td>
                            <td className="px-3 py-2.5 text-right num font-bold">
                              {o.amount_ttc ? fmtEur(o.amount_ttc) : ''}
                            </td>
                            <td className="px-3 py-2.5 text-[#5c7361]">{CATS[cat]}</td>
                            <td className="px-3 py-2.5">
                              <span className={`px-2 py-0.5 rounded-full border text-[10px] font-bold ${STATUS_META[st].cls}`}>
                                {STATUS_META[st].label}
                              </span>
                            </td>
                            <td className="px-3 py-2.5 num text-[#5c7361] whitespace-nowrap">
                              {String(d.uploaded_at || '').slice(0, 10)}
                            </td>
                          </tr>
                        )
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* SUPPLIER SIREN RULES SUB-VIEW */}
      {viewMode === 'RULES' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-8 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
            <div className="px-5 py-3.5 border-b border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-800/40 flex items-center justify-between text-xs">
              <strong className="text-sm text-[#14291a] dark:text-white">
                Mémoire Fournisseurs OCR par SIREN ({rules.length})
              </strong>
              <span className="text-[#5c7361]">Pré-remplissage auto lors des dépôts GED & Saisie guidée</span>
            </div>
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                <tr>
                  <th className="px-4 py-2 text-left">SIREN</th>
                  <th className="px-4 py-2 text-left">Fournisseur</th>
                  <th className="px-4 py-2 text-left">Journal</th>
                  <th className="px-4 py-2 text-left">Compte PCG</th>
                  <th className="px-4 py-2 text-right">TVA</th>
                  <th className="px-4 py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {rules.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-8 text-center text-[#5c7361]">
                      Aucune règle fournisseur mémorisée pour le moment.
                    </td>
                  </tr>
                ) : (
                  rules.map((r) => (
                    <tr key={r.id}>
                      <td className="px-4 py-2.5 num font-bold text-pistache-800 dark:text-pistache-300">{r.siren}</td>
                      <td className="px-4 py-2.5 font-semibold">{r.supplier_name}</td>
                      <td className="px-4 py-2.5 font-bold">{r.default_journal_code}</td>
                      <td className="px-4 py-2.5 num font-bold">{r.default_account_num}</td>
                      <td className="px-4 py-2.5 text-right num">{r.default_tva_rate.toFixed(1)} %</td>
                      <td className="px-4 py-2.5 text-right">
                        <button
                          type="button"
                          onClick={async () => {
                            await api.deleteSupplierOcrRule(company.id, r.id)
                            await loadAll()
                          }}
                          className="p-1 rounded text-red-600 hover:bg-red-50 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <form
            onSubmit={handleSaveRule}
            className="lg:col-span-4 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-3 text-xs shadow-xs h-fit"
          >
            <h3 className="text-sm font-bold flex items-center gap-1.5">
              <Plus className="w-4 h-4 text-pistache-600" /> Ajouter une règle SIREN
            </h3>
            <input
              required
              value={ruleSiren}
              onChange={(e) => setRuleSiren(e.target.value)}
              placeholder="SIREN (9 chiffres)"
              className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
            />
            <input
              required
              value={ruleName}
              onChange={(e) => setRuleName(e.target.value)}
              placeholder="Raison sociale fournisseur"
              className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
            />
            <div className="grid grid-cols-3 gap-2">
              <select
                value={ruleJournal}
                onChange={(e) => setRuleJournal(e.target.value)}
                className="font-bold px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              >
                <option value="AC">AC</option>
                <option value="OD">OD</option>
                <option value="VE">VE</option>
              </select>
              <input
                required
                value={ruleAcc}
                onChange={(e) => setRuleAcc(e.target.value)}
                placeholder="Compte"
                className="num font-bold px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
              <input
                type="number"
                step="0.1"
                value={ruleTva}
                onChange={(e) => setRuleTva(e.target.value)}
                placeholder="TVA %"
                className="num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              />
            </div>
            <button
              type="submit"
              className="w-full py-2.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer"
            >
              Enregistrer la règle
            </button>
          </form>
        </div>
      )}

      {/* PIECE DETAIL MODAL (mzc-expert 2-column split: Viewer Left + Metadata / OCR / Attach / Create Entry Right) */}
      {selectedDoc && (() => {
        const st = normalizeStatus(selectedDoc)
        const cat = normalizeCat(selectedDoc.category)
        const o = selectedDoc.ocr_data || {}
        return (
          <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-xs p-4"
            onClick={() => setSelectedDoc(null)}
          >
            <div
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-5xl max-h-[90vh] bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl flex flex-col overflow-hidden text-xs"
            >
              <div className="px-5 py-3.5 bg-[#fafcf8] dark:bg-forest-950 border-b border-[#e6ece0] dark:border-forest-800 flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <FileText className="w-4 h-4 text-pistache-600 shrink-0" />
                  <h2 className="text-sm font-bold text-[#14291a] dark:text-white truncate">
                    {selectedDoc.filename}
                  </h2>
                  <span className={`px-2 py-0.5 rounded-full border text-[10px] font-bold ${STATUS_META[st].cls}`}>
                    {STATUS_META[st].label}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setSelectedDoc(null)}
                  className="p-1 rounded-lg hover:bg-black/5 cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
                {/* Left: Preview */}
                <div className="lg:col-span-6 p-4 bg-[#f7faf3] dark:bg-forest-950/60 border-r border-[#e6ece0] dark:border-forest-800">
                  <iframe
                    src={api.getGedFileUrl(company.id, selectedDoc.id)}
                    title={selectedDoc.filename}
                    className="w-full h-[64vh] rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white"
                  />
                </div>

                {/* Right: Metadata, OCR, Attach & Create Entry */}
                <div className="lg:col-span-6 p-5 overflow-y-auto space-y-4">
                  <div className="grid grid-cols-2 gap-2.5 p-3 rounded-xl bg-[#fafcf8] dark:bg-forest-800/50 border border-[#eef3e8] dark:border-forest-700">
                    <div>
                      <div className="text-[10px] text-[#7a8f7e]">Déposée le</div>
                      <div className="num font-semibold mt-0.5">
                        {new Date(selectedDoc.uploaded_at).toLocaleString('fr-FR')}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] text-[#7a8f7e]">Taille</div>
                      <div className="num font-semibold mt-0.5">{fmtSize(selectedDoc.file_size || 0)}</div>
                    </div>
                    <div className="col-span-2">
                      <label className="block text-[10px] text-[#7a8f7e] mb-1">Catégorie GED</label>
                      <select
                        value={cat}
                        onChange={async (e) => {
                          await api.updateGedDoc(company.id, selectedDoc.id, { category: e.target.value })
                          await loadAll()
                        }}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 font-semibold"
                      >
                        {Object.entries(CATS).map(([k, l]) => (
                          <option key={k} value={k}>
                            {l}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  {/* OCR Extracted Summary Card */}
                  {(o.amount_ttc || o.supplier_name || o.siren) && (
                    <div className="p-3.5 rounded-xl bg-pistache-50/70 dark:bg-pistache-500/10 border border-pistache-200 dark:border-pistache-500/30 space-y-1.5">
                      <div className="flex items-center justify-between">
                        <span className="font-bold text-[#14291a] dark:text-pistache-200">
                          Données lues (OCR)
                        </span>
                        {o.rule_matched && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-200 text-pistache-950 text-[10px] font-bold">
                            <Sparkles className="w-3 h-3" /> Règle SIREN mémorisée
                          </span>
                        )}
                      </div>
                      <div className="grid grid-cols-2 gap-1 text-[11px]">
                        <span className="text-[#5c7361]">Fournisseur :</span>
                        <span className="font-semibold">{o.supplier_name || '—'}</span>
                        <span className="text-[#5c7361]">SIREN :</span>
                        <span className="num font-semibold">{o.siren || '—'}</span>
                        <span className="text-[#5c7361]">N° / Date :</span>
                        <span className="num font-semibold">
                          {o.invoice_number || '—'} • {o.issue_date || '—'}
                        </span>
                        <span className="text-[#5c7361]">HT / TVA / TTC :</span>
                        <span className="num font-bold">
                          {fmtEur(o.amount_ht)} / {fmtEur(o.amount_tva)} / {fmtEur(o.amount_ttc)}
                        </span>
                        <span className="text-[#5c7361]">Compte suggéré :</span>
                        <span className="num font-bold text-pistache-800 dark:text-pistache-300">
                          {o.suggested_journal || 'AC'} · {o.suggested_account || '607000'}
                        </span>
                      </div>
                    </div>
                  )}

                  {selectedDoc.linked_entry_id ? (
                    <div className="p-3 rounded-xl bg-pistache-100/80 border border-pistache-300 text-pistache-950 font-semibold flex items-center justify-between gap-2">
                      <span>Rattachée à l’écriture #{selectedDoc.linked_entry_id}</span>
                      <button
                        type="button"
                        onClick={async () => {
                          await api.detachGedDoc(company.id, selectedDoc.id)
                          setMsg('Pièce détachée ✓')
                          await loadAll()
                        }}
                        className="px-2.5 py-1 rounded-lg bg-white text-red-700 font-bold cursor-pointer"
                      >
                        Détacher
                      </button>
                    </div>
                  ) : (
                    <div className="space-y-2.5">
                      <div className="font-bold text-[#14291a] dark:text-white">
                        Rattacher à une écriture existante
                      </div>

                      {probableMatch && (
                        <div className="p-2.5 rounded-xl bg-sky-50 border border-sky-200 flex items-center justify-between gap-2 text-[11px]">
                          <span className="truncate">
                            <strong>Correspondance probable :</strong> {probableMatch.entry.ecriture_date} ·{' '}
                            {probableMatch.entry.label} · <strong className="num">{fmtEur(probableMatch.tot)}</strong>
                          </span>
                          <button
                            type="button"
                            onClick={async () => {
                              await api.attachGedDoc(company.id, selectedDoc.id, probableMatch.entry.id)
                              setMsg('Pièce rattachée à l’écriture ✓')
                              await loadAll()
                            }}
                            className="px-2.5 py-1 rounded-lg bg-[#14291a] text-white font-bold cursor-pointer shrink-0"
                          >
                            Rattacher
                          </button>
                        </div>
                      )}

                      <input
                        value={entrySearch}
                        onChange={(e) => setEntrySearch(e.target.value)}
                        placeholder="Rechercher une écriture (n°, pièce, libellé)…"
                        className="w-full px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                      />

                      <div className="max-h-40 overflow-y-auto rounded-xl border border-[#e6ece0] dark:border-forest-800 divide-y divide-[#eef3e8] dark:divide-forest-800">
                        {candidateEntries.map(({ entry, tot }) => (
                          <div
                            key={entry.id}
                            className="px-3 py-1.5 flex items-center justify-between gap-2 hover:bg-[#fafcf8]"
                          >
                            <div className="truncate">
                              <span className="num text-[#7a8f7e] mr-1.5">{entry.ecriture_date}</span>
                              <span className="font-medium">{entry.label}</span>
                            </div>
                            <div className="flex items-center gap-2 shrink-0">
                              <span className="num font-bold">{fmtEur(tot)}</span>
                              <button
                                type="button"
                                onClick={async () => {
                                  await api.attachGedDoc(company.id, selectedDoc.id, entry.id)
                                  setMsg(`Pièce rattachée à ${entry.ecriture_num} ✓`)
                                  await loadAll()
                                }}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg border border-[#dce6d2] hover:bg-pistache-100 font-semibold cursor-pointer"
                              >
                                <Link2 className="w-3 h-3" /> Rattacher
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>

                      <button
                        type="button"
                        onClick={() => {
                          setGuideeDoc(selectedDoc)
                          setSelectedDoc(null)
                        }}
                        className="w-full inline-flex items-center justify-center gap-1.5 py-2.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95"
                      >
                        <Plus className="w-4 h-4" />
                        Créer l’écriture depuis cette pièce (Saisie guidée)
                      </button>
                    </div>
                  )}
                </div>
              </div>

              {/* Footer */}
              <div className="px-5 py-3 bg-[#fafcf8] dark:bg-forest-950 border-t border-[#e6ece0] dark:border-forest-800 flex items-center justify-between gap-2">
                <div>
                  {!selectedDoc.linked_entry_id && (
                    <button
                      type="button"
                      onClick={() => setDeleteConfirm(selectedDoc)}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-red-300 bg-red-50 text-red-700 font-bold cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" /> Supprimer
                    </button>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <a
                    href={api.getGedFileUrl(company.id, selectedDoc.id)}
                    download={selectedDoc.filename}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-[#dce6d2] bg-white font-semibold hover:bg-[#f5f8f1]"
                  >
                    <Download className="w-3.5 h-3.5" /> Télécharger
                  </a>
                  {st !== 'ARCHIVEE' && (
                    <button
                      type="button"
                      onClick={async () => {
                        await api.updateGedDoc(company.id, selectedDoc.id, { status: 'ARCHIVEE' })
                        setMsg('Pièce archivée ✓')
                        setSelectedDoc(null)
                        await loadAll()
                      }}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-[#dce6d2] bg-white font-semibold hover:bg-[#f5f8f1] cursor-pointer"
                    >
                      <Archive className="w-3.5 h-3.5" /> Archiver
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setSelectedDoc(null)}
                    className="px-4 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer"
                  >
                    Fermer
                  </button>
                </div>
              </div>
            </div>
          </div>
        )
      })()}

      {/* Saisie Guidée launched directly from a GED piece */}
      {guideeDoc && (
        <SaisieGuideeModal
          company={company}
          fy={fy}
          accounts={accounts}
          entries={entries}
          thirdParties={thirdParties}
          gedDocs={docs}
          supplierRules={rules}
          initialDoc={guideeDoc}
          onClose={() => setGuideeDoc(null)}
          onSaved={loadAll}
        />
      )}

      {/* Clean React Delete Piece Confirmation Modal */}
      {deleteConfirm && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/50 p-4"
          onClick={() => setDeleteConfirm(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-sm bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] p-5 space-y-4 text-xs shadow-2xl"
          >
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Supprimer la pièce GED ?</h3>
            <p className="text-[#5c7361]">
              Supprimer définitivement <strong>{deleteConfirm.filename}</strong> du stockage local ?
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteConfirm(null)}
                className="px-3 py-1.5 rounded-xl border border-[#dce6d2] font-semibold cursor-pointer"
              >
                Annuler
              </button>
              <button
                type="button"
                onClick={async () => {
                  await api.deleteGedDoc(company.id, deleteConfirm.id)
                  setDeleteConfirm(null)
                  setSelectedDoc(null)
                  setMsg('Pièce supprimée ✓')
                  await loadAll()
                }}
                className="px-4 py-1.5 rounded-xl bg-red-600 text-white font-bold cursor-pointer"
              >
                Supprimer
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
