import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  FolderArchive,
  Upload,
  Search,
  Link2,
  FileText,
  Archive,
  Trash2,
  Plus,
  CheckCircle2,
  Sparkles,
  BookmarkCheck,
  X,
  AlertCircle,
  AlertTriangle,
  Layers,
  CheckSquare,
  Square,
  RefreshCw,
  RotateCcw,
  Lock,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { SaisieGuideeModal } from '../components/saisie/SaisieGuideeModal'
import { Account, Company, FiscalYear, SupplierOcrRule, UsualAccounts } from '../types'
import { FRENCH_TVA_RATES, formatTvaRate, parseTvaRate } from '../utils/tvaRates'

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

type GedStatus = 'A_VALIDER' | 'A_TRAITER' | 'RATTACHEE' | 'ARCHIVEE'

function normalizeStatus(d: any): GedStatus {
  const s = String(d.status || '').toUpperCase()
  if (s === 'ARCHIVEE') return 'ARCHIVEE'
  if (d.linked_entry_id || s === 'RATTACHEE' || s === 'COMPTABILISE') return 'RATTACHEE'
  const o = d.ocr_data || {}
  const hasAmounts = Number(o.amount_ttc || 0) > 0 || Number(o.amount_ht || 0) > 0
  const hasRef = Boolean(o.supplier_name || o.siren || o.invoice_number || o.suggested_account)
  if (s === 'A_VALIDER' || (hasAmounts && hasRef)) return 'A_VALIDER'
  return 'A_TRAITER'
}

// « none » : aucun texte n'a pu être tiré de la pièce, tout reste à saisir
const wasRead = (d: any) => Boolean(d?.ocr_data?.ocr_engine) && d.ocr_data.ocr_engine !== 'none'

const isPendingStatus = (st: GedStatus) => st === 'A_VALIDER' || st === 'A_TRAITER'

const STATUS_META: Record<GedStatus, { label: string; cls: string }> = {
  A_VALIDER: { label: 'À valider', cls: 'bg-sky-100 text-sky-900 border-sky-300' },
  A_TRAITER: { label: 'À traiter', cls: 'bg-amber-100 text-amber-900 border-amber-300' },
  RATTACHEE: { label: 'Rattachée', cls: 'bg-pistache-100 text-pistache-900 border-pistache-300' },
  ARCHIVEE: { label: 'Archivée', cls: 'bg-slate-100 text-slate-600 border-slate-300' },
}

const norm = (s: string) =>
  String(s || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')

export const GedOcrPage: React.FC<Props> = ({ company, fy }) => {
  const [viewMode, setViewMode] = useState<'GED' | 'RULES'>('GED')
  const [docs, setDocs] = useState<any[]>([])
  const [usual, setUsual] = useState<UsualAccounts>({})
  const [accounts, setAccounts] = useState<Account[]>([])
  const [thirdParties, setThirdParties] = useState<any[]>([])
  const [rules, setRules] = useState<SupplierOcrRule[]>([])
  const [ocrStatus, setOcrStatus] = useState<any | null>(null)
  const [directionAudit, setDirectionAudit] = useState<any | null>(null)

  // Sidebar tree filters (mzc-expert style)
  const [catFilter, setCatFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState<'' | GedStatus | 'DOUBLONS'>('A_VALIDER')
  const [search, setSearch] = useState('')
  const [checkedIds, setCheckedIds] = useState<number[]>([])
  const [dragOver, setDragOver] = useState(false)

  // Modals
  const [guideeDoc, setGuideeDoc] = useState<any | null>(null)
  const [duplicateQueue, setDuplicateQueue] = useState<any[]>([])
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
    try {
      const [d, habits, a, crm, r, ocr, dirAudit] = await Promise.all([
        api.listGed(company.id),
        api.getUsualAccounts(company.id, fy.id),
        api.listAccounts(company.id),
        api.getCrm(company.id, fy.id).catch(() => ({ third_parties: [] })),
        api.listSupplierOcrRules(company.id),
        api.getOcrStatus().catch(() => null),
        api.auditGedDirections(company.id).catch(() => null),
      ])
      setDocs(d)
      setUsual(habits)
      setAccounts(a)
      setThirdParties(crm.third_parties || [])
      setRules(r)
      if (ocr) setOcrStatus(ocr)
      setDirectionAudit(dirAudit)
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors du chargement de la GED.')
    }
  }

  useEffect(() => {
    setCheckedIds([])
    void loadAll()
  }, [company.id, fy.id])

  const duplicateDocs = useMemo(() => docs.filter((d) => Boolean(d.is_duplicate)), [docs])
  const directionMismatchById = useMemo(() => {
    const m = new Map<number, any>()
    for (const item of directionAudit?.mismatches || []) {
      m.set(item.doc_id, item)
    }
    return m
  }, [directionAudit])
  const directionMismatchCount = useMemo(() => {
    const ids = new Set<number>(directionMismatchById.keys())
    for (const d of docs) {
      if (d.direction_mismatch) ids.add(d.id)
    }
    return ids.size
  }, [docs, directionMismatchById])

  const filteredDocs = useMemo(() => {
    const nq = norm(search)
    return docs.filter((d) => {
      const c = normalizeCat(d.category)
      const st = normalizeStatus(d)
      if (catFilter && c !== catFilter) return false
      if (statusFilter === 'DOUBLONS') {
        if (!d.is_duplicate) return false
      } else if (statusFilter && st !== statusFilter) {
        return false
      }
      if (nq) {
        const hay = norm(
          `${d.filename} ${d.ocr_data?.supplier_name || ''} ${d.ocr_data?.siren || ''} ${d.ocr_data?.invoice_number || ''} ${d.ocr_data?.amount_ttc || ''}`
        )
        if (!hay.includes(nq)) return false
      }
      return true
    })
  }, [docs, catFilter, statusFilter, search])

  const pendingDocs = useMemo(
    () => docs.filter((d) => isPendingStatus(normalizeStatus(d))),
    [docs]
  )
  const matchableCount = useMemo(
    () => pendingDocs.filter((d) => Number(d.ocr_data?.amount_ttc || 0) > 0).length,
    [pendingDocs]
  )

  const filteredPendingIds = useMemo(
    () => filteredDocs.filter((d) => isPendingStatus(normalizeStatus(d))).map((d) => d.id),
    [filteredDocs]
  )
  const allFilteredPendingChecked =
    filteredPendingIds.length > 0 && filteredPendingIds.every((id) => checkedIds.includes(id))

  const handleToggleSelectAll = () => {
    if (allFilteredPendingChecked) {
      setCheckedIds((prev) => prev.filter((id) => !filteredPendingIds.includes(id)))
    } else {
      setCheckedIds((prev) => Array.from(new Set([...prev, ...filteredPendingIds])))
    }
  }

  const handleFilesDrop = async (files: File[]) => {
    if (!files.length || fy.is_closed) return
    setBusy(true)
    setMsg('')
    setErrMsg('')
    try {
      const targetCat = catFilter || 'ACHATS'
      let uploadedDocs: any[] = []
      if (files.length === 1) {
        const uploaded = await api.uploadGed(company.id, fy.id, 'ANNUEL', targetCat, files[0])
        uploadedDocs = [uploaded]
        if (!uploaded.is_duplicate) {
          const ruleHint = uploaded.ocr_data?.rule_matched
            ? ` (règle SIREN ${uploaded.ocr_data.suggested_account} appliquée)`
            : ''
          const reclassHint = uploaded.ocr_data?.auto_reclassified_to
            ? ` — détectée comme ${
                uploaded.ocr_data.detected_direction === 'VENTE' ? 'facture de vente' : "facture d'achat"
              } (${uploaded.ocr_data.supplier_name || 'tiers'}) et reclassée automatiquement dans ${
                CATS[normalizeCat(uploaded.ocr_data.auto_reclassified_to)] || uploaded.ocr_data.auto_reclassified_to
              }`
            : ''
          setMsg(
            !wasRead(uploaded)
              ? `Pièce « ${uploaded.filename} » déposée. ${uploaded.ocr_data?.ocr_warning || 'Elle est à saisir à la main.'}`
              : `Pièce « ${uploaded.filename} » déposée & lue par OCR${reclassHint}${ruleHint} ✓${uploaded.ocr_data?.ocr_warning ? ` ${uploaded.ocr_data.ocr_warning}` : ''}`
          )
        }
      } else {
        const res = await api.uploadGedBatch(company.id, fy.id, 'ANNUEL', targetCat, files)
        uploadedDocs = res.documents || []
        const unread = uploadedDocs.filter((x) => !wasRead(x)).length
        const reclassed = uploadedDocs.filter((x) => Boolean(x?.ocr_data?.auto_reclassified_to)).length
        if (!(res.duplicate_count > 0)) {
          setMsg(
            `${res.uploaded_count} pièce(s) déposée(s)${unread ? `, dont ${unread} non lue(s) : à saisir d'après le document` : ' et lue(s) par OCR'}${
              reclassed > 0 ? ` • ${reclassed} reclassée(s) auto Achat/Vente` : ''
            }${unread ? '' : ' ✓'}`
          )
        }
      }
      // Une pièce qui vient d'être déposée doit se voir, quel que soit le filtre en cours
      if (statusFilter && uploadedDocs.some((d) => normalizeStatus(d) !== statusFilter)) setStatusFilter('')
      if (catFilter && uploadedDocs.some((d) => normalizeCat(d.category) !== catFilter)) setCatFilter('')
      const detectedDups = uploadedDocs.filter((d) => Boolean(d?.is_duplicate))
      if (detectedDups.length > 0) {
        setDuplicateQueue(detectedDups)
        setMsg(`${detectedDups.length} doublon(s) détecté(s) — choisissez de garder ou supprimer.`)
      }
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors du dépôt en GED.')
    } finally {
      setBusy(false)
    }
  }

  const handleFixDirections = async () => {
    setBusy(true)
    setMsg('')
    setErrMsg('')
    try {
      const res = await api.fixGedDirections(company.id)
      setMsg(
        `${res.fixed_count || 0} pièce(s) rectifiée(s) (extournes : ${
          res.extourned_entries?.length || 0
        }, règles auto-référencées supprimées : ${res.rules_removed || 0}) ✓`
      )
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la correction des factures Achat/Vente.')
    } finally {
      setBusy(false)
    }
  }

  const handleResolveDuplicate = async (item: any, decision: 'KEEP' | 'DELETE') => {
    if (!item) return
    setBusy(true)
    setErrMsg('')
    try {
      await api.resolveGedDuplicate(company.id, item.id, decision, Boolean(item.linked_entry_id))
      setDuplicateQueue((prev) => prev.filter((x) => x.id !== item.id))
      setMsg(
        decision === 'DELETE'
          ? `Doublon « ${item.filename} » supprimé ✓`
          : `Pièce « ${item.filename} » conservée malgré la ressemblance ✓`
      )
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la décision sur le doublon.')
    } finally {
      setBusy(false)
    }
  }

  const handleResolveAllDuplicates = async (decision: 'KEEP' | 'DELETE') => {
    if (!duplicateQueue.length) return
    setBusy(true)
    setErrMsg('')
    try {
      const items = [...duplicateQueue]
      for (const item of items) {
        await api.resolveGedDuplicate(company.id, item.id, decision, Boolean(item.linked_entry_id))
      }
      setDuplicateQueue([])
      setMsg(
        decision === 'DELETE'
          ? `${items.length} doublon(s) supprimé(s) ✓`
          : `${items.length} pièce(s) conservée(s) ✓`
      )
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors du traitement des doublons.')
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
      return d && isPendingStatus(normalizeStatus(d))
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
          issue_date: o.issue_date || '',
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
      const resultErrs: string[] = Array.isArray(res.results)
        ? res.results
            .filter((r: any) => String(r?.status || '').toUpperCase() === 'ERROR')
            .map((r: any) => `${r.filename || `Doc #${r.doc_id}`} : ${r.detail || r.error || 'erreur'}`)
        : []
      const legacyErrs: string[] = Array.isArray(res.errors)
        ? res.errors.map((er: any) => (typeof er === 'string' ? er : `${er.doc_id ? `Doc #${er.doc_id}: ` : ''}${er.error || er.detail || JSON.stringify(er)}`))
        : []
      const partialErrs = [...resultErrs, ...legacyErrs]
      if (partialErrs.length > 0) {
        setErrMsg(`Erreurs partielles (${partialErrs.length}) : ${partialErrs.join(' | ')}`)
      }
      if (res.booked_count > 0) setMsg(`${res.booked_count} facture(s) comptabilisée(s) par lot • ${res.rules_updated} règle(s) SIREN mémorisée(s) ✓`)
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setBusy(false)
    }
  }

  const handleReOcr = async (d: any) => {
    if (fy.is_closed || busy) return
    setBusy(true)
    setMsg('')
    setErrMsg('')
    try {
      await api.reOcrGedDocument(company.id, d.id)
      setMsg(`OCR relancé sur « ${d.filename} » ✓`)
      await loadAll()
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors de la relance OCR.')
    } finally {
      setBusy(false)
    }
  }

  const handleSaveRule = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrMsg('')
    try {
      const saved = await api.upsertSupplierOcrRule(company.id, {
        siren: ruleSiren,
        supplier_name: ruleName,
        default_account_num: ruleAcc,
        default_journal_code: ruleJournal,
        default_tva_rate: parseTvaRate(ruleTva, 20),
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
          {ocrStatus?.use_ai_for_ocr && (
            <div className="flex flex-wrap items-center gap-1.5 mt-2">
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 dark:bg-emerald-900/30 text-emerald-800 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-700">
                + Affinage IA ({ocrStatus.ai_model || ocrStatus.ai_provider || 'actif'})
              </span>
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

      {fy.is_closed && (
        <div className="flex items-center gap-2 p-3 rounded-xl bg-amber-50 border border-amber-300 text-xs font-semibold text-amber-900">
          <Lock className="w-4 h-4 shrink-0" />
          Exercice {fy.millesime} clôturé — dépôt, relance OCR, rapprochement, comptabilisation, archivage et suppression sont verrouillés.
        </div>
      )}

      {errMsg && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-300 text-xs font-semibold text-red-800 flex items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{errMsg}</span>
          </span>
          <button
            type="button"
            onClick={() => setErrMsg('')}
            aria-label="Fermer l’erreur"
            className="cursor-pointer opacity-70 hover:opacity-100 shrink-0"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {viewMode === 'GED' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* LEFT: Category & Status Tree (mzc-expert layout) */}
          <aside className="lg:col-span-3 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-3.5 space-y-4 shadow-xs text-xs">
            <div className="space-y-1">
              <div className="px-2 pb-1 flex items-center justify-between text-[10px] font-bold uppercase tracking-wider text-[#7a8f7e]">
                <span>Catégories</span>
                <span className="font-semibold normal-case tracking-normal">en attente</span>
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
                <span className="num text-[11px] opacity-80">{pendingDocs.length}</span>
              </button>
              {Object.entries(CATS).map(([key, label]) => {
                const count = pendingDocs.filter((d) => normalizeCat(d.category) === key).length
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
              {(['A_VALIDER', 'A_TRAITER', 'RATTACHEE', 'ARCHIVEE'] as const).map((st) => {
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
              {duplicateDocs.length > 0 && (
                <button
                  type="button"
                  onClick={() => setStatusFilter('DOUBLONS')}
                  className={`w-full px-2.5 py-1.5 rounded-xl flex items-center justify-between font-semibold cursor-pointer ${
                    statusFilter === 'DOUBLONS'
                      ? 'bg-amber-200 text-amber-950 border border-amber-400'
                      : 'bg-amber-50/80 hover:bg-amber-100 text-amber-900 border border-amber-200'
                  }`}
                >
                  <span className="inline-flex items-center gap-1">
                    <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />
                    Doublons
                  </span>
                  <span className="num text-[11px] font-bold">{duplicateDocs.length}</span>
                </button>
              )}
            </div>
          </aside>

          {/* RIGHT: Dropzone, Actions Toolbar & Pieces Table */}
          <div className="lg:col-span-9 space-y-4">
            {/* Compact Drag-and-Drop Zone */}
            <div
              onClick={() => !fy.is_closed && dropInputRef.current?.click()}
              onDragOver={(e) => {
                if (fy.is_closed) return
                e.preventDefault()
                setDragOver(true)
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                if (fy.is_closed) return
                e.preventDefault()
                setDragOver(false)
                void handleFilesDrop(Array.from(e.dataTransfer.files))
              }}
              className={`p-4 rounded-2xl border-2 border-dashed flex items-center justify-center gap-3 transition text-xs ${
                fy.is_closed
                  ? 'border-[#dce6d2] bg-slate-50 text-slate-400 cursor-not-allowed'
                  : dragOver
                    ? 'border-pistache-600 bg-pistache-50/70 cursor-pointer'
                    : 'border-[#cbd8be] dark:border-forest-700 bg-white dark:bg-forest-900 hover:border-pistache-500 cursor-pointer'
              }`}
            >
              <Upload className="w-5 h-5 text-pistache-600 shrink-0" />
              <span className="font-semibold text-[#14291a] dark:text-white">
                {fy.is_closed
                  ? 'Dépôt désactivé sur un exercice clôturé'
                  : busy
                    ? 'Envoi et lecture OCR des pièces…'
                    : `Déposez des factures, tickets ou relevés (PDF, images, XML) dans « ${
                        catFilter ? CATS[catFilter] : 'Achats'
                      } » ou cliquez pour choisir`}
              </span>
              <input
                ref={dropInputRef}
                type="file"
                multiple
                disabled={fy.is_closed}
                accept="application/pdf,image/*,.txt,.xml"
                className="hidden"
                onChange={(e) => {
                  void handleFilesDrop(Array.from(e.target.files || []))
                  e.target.value = ''
                }}
              />
            </div>

            {/* Direction Mismatch (Achat vs Vente) Alert Banner */}
            {directionMismatchCount > 0 && (
              <div className="p-3.5 rounded-2xl bg-red-50 dark:bg-red-950/30 border border-red-300 dark:border-red-700 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div className="flex items-start gap-2.5 min-w-0">
                  <AlertCircle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
                  <div>
                    <div className="font-bold text-red-950 dark:text-red-200">
                      {directionMismatchCount} pièce{directionMismatchCount > 1 ? 's' : ''} mal orientée
                      {directionMismatchCount > 1 ? 's' : ''} (Achat / Vente ou écriture rattachée incohérente)
                    </div>
                    <div className="text-[11px] text-red-900/90 dark:text-red-300">
                      Des factures émises par {company.name} ont été classées ou comptabilisées en Achats (ou inversement).
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={busy || fy.is_closed}
                  onClick={() => void handleFixDirections()}
                  className="px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-700 text-white font-bold cursor-pointer shrink-0 disabled:opacity-50"
                >
                  Corriger automatiquement ({directionMismatchCount})
                </button>
              </div>
            )}

            {/* Duplicate Alert Banner */}
            {duplicateDocs.length > 0 && (
              <div className="p-3.5 rounded-2xl bg-amber-50 dark:bg-amber-950/30 border border-amber-300 dark:border-amber-700 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div className="flex items-start gap-2.5 min-w-0">
                  <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                  <div>
                    <div className="font-bold text-amber-950 dark:text-amber-200">
                      {duplicateDocs.length} doublon{duplicateDocs.length > 1 ? 's' : ''} détecté{duplicateDocs.length > 1 ? 's' : ''} dans la GED
                    </div>
                    <div className="text-[11px] text-amber-900/90 dark:text-amber-300">
                      Des pièces identiques ou ayant le même fournisseur / n° de facture sont présentes. Choisissez de les garder ou de les supprimer.
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setDuplicateQueue(duplicateDocs)}
                  className="px-3.5 py-2 rounded-xl bg-amber-600 hover:bg-amber-700 text-white font-bold cursor-pointer shrink-0"
                >
                  Examiner et décider ({duplicateDocs.length})
                </button>
              </div>
            )}

            {/* Action & Search Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                {matchableCount > 0 && !fy.is_closed && (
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
                {checkedIds.length > 0 && !fy.is_closed && (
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
                  placeholder="Nom, fournisseur, n° facture, montant ou SIREN…"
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
                      <th className="w-9 px-3 py-2.5 text-center">
                        {filteredPendingIds.length > 0 && !fy.is_closed && (
                          <button
                            type="button"
                            onClick={handleToggleSelectAll}
                            title={allFilteredPendingChecked ? 'Tout désélectionner' : 'Tout sélectionner'}
                            className="cursor-pointer"
                          >
                            {allFilteredPendingChecked ? (
                              <CheckSquare className="w-4 h-4 text-pistache-600 mx-auto" />
                            ) : (
                              <Square className="w-4 h-4 text-slate-400 mx-auto" />
                            )}
                          </button>
                        )}
                      </th>
                      <th className="px-3 py-2.5 text-left">Pièce</th>
                      <th className="px-3 py-2.5 text-left">Tiers lu</th>
                      <th className="px-3 py-2.5 text-right">TTC lu</th>
                      <th className="px-3 py-2.5 text-left">Catégorie</th>
                      <th className="px-3 py-2.5 text-left">Statut</th>
                      <th className="px-3 py-2.5 text-left">Déposée le</th>
                      <th className="px-3 py-2.5 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {filteredDocs.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="px-4 py-10 text-center text-[#5c7361]">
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
                        const pending = isPendingStatus(st)
                        return (
                          <tr
                            key={d.id}
                            onClick={() => {
                              setErrMsg('')
                              setGuideeDoc(d)
                            }}
                            className="cursor-pointer hover:bg-[#f7faf3] dark:hover:bg-forest-800/50 transition-colors"
                          >
                            <td
                              className="px-3 py-2.5 text-center"
                              onClick={(e) => {
                                e.stopPropagation()
                                if (pending) {
                                  setCheckedIds((prev) =>
                                    prev.includes(d.id) ? prev.filter((x) => x !== d.id) : [...prev, d.id]
                                  )
                                }
                              }}
                            >
                              {pending ? (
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
                                {d.is_duplicate && (
                                  <span
                                    title={(d.duplicate_reasons || []).join(' • ')}
                                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-950 border border-amber-300 text-[9px] font-bold shrink-0"
                                  >
                                    Doublon
                                  </span>
                                )}
                                {pending && o.ocr_warning && (
                                  <span
                                    title={o.ocr_warning}
                                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-950 border border-amber-300 text-[9px] font-bold shrink-0"
                                  >
                                    Lecture à vérifier
                                  </span>
                                )}
                                {pending && Number(o.amount_ttc) > 0 && !o.issue_date && (
                                  <span
                                    title="La date de la facture n’a pas été lue : ouvrez la pièce et saisissez-la."
                                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-950 border border-amber-300 text-[9px] font-bold shrink-0"
                                  >
                                    Date à saisir
                                  </span>
                                )}
                                {(d.direction_mismatch || directionMismatchById.has(d.id)) && (
                                  <span
                                    title={
                                      d.direction_mismatch_detail ||
                                      (directionMismatchById.get(d.id)?.reasons || []).join(' • ')
                                    }
                                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-red-100 text-red-900 border border-red-300 text-[9px] font-bold shrink-0"
                                  >
                                    Sens Achat/Vente erroné
                                  </span>
                                )}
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
                            <td
                              className="px-3 py-2.5 text-right whitespace-nowrap"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <div className="inline-flex items-center gap-1">
                                {!fy.is_closed && (
                                  <button
                                    type="button"
                                    title="Relancer l’analyse OCR"
                                    aria-label={`Relancer OCR ${d.filename}`}
                                    disabled={busy}
                                    onClick={() => void handleReOcr(d)}
                                    className="p-1 rounded-lg text-sky-700 hover:bg-sky-50 cursor-pointer disabled:opacity-40"
                                  >
                                    <RefreshCw className="w-3.5 h-3.5" />
                                  </button>
                                )}
                                {d.linked_entry_id ? (
                                  !fy.is_closed && (
                                    <button
                                      type="button"
                                      title="Détacher de l’écriture"
                                      onClick={async () => {
                                        setErrMsg('')
                                        try {
                                          await api.detachGedDoc(company.id, d.id)
                                          setMsg(`Pièce « ${d.filename} » détachée ✓`)
                                          await loadAll()
                                        } catch (err: any) {
                                          setErrMsg(err?.message || 'Erreur lors du détachement.')
                                        }
                                      }}
                                      className="px-2 py-1 rounded-lg border border-[#dce6d2] bg-white hover:bg-[#f5f8f1] text-[10px] font-semibold text-[#445949] cursor-pointer"
                                    >
                                      Détacher
                                    </button>
                                  )
                                ) : (
                                  !fy.is_closed && (
                                    <>
                                      {st !== 'ARCHIVEE' ? (
                                        <button
                                          type="button"
                                          title="Archiver"
                                          aria-label={`Archiver ${d.filename}`}
                                          onClick={async () => {
                                            setErrMsg('')
                                            try {
                                              await api.updateGedDoc(company.id, d.id, { status: 'ARCHIVEE' })
                                              setMsg(`Pièce « ${d.filename} » archivée ✓`)
                                              await loadAll()
                                            } catch (err: any) {
                                              setErrMsg(err?.message || 'Erreur lors de l’archivage.')
                                            }
                                          }}
                                          className="p-1 rounded-lg text-[#5c7361] hover:bg-[#eef3e8] cursor-pointer"
                                        >
                                          <Archive className="w-3.5 h-3.5" />
                                        </button>
                                      ) : (
                                        <button
                                          type="button"
                                          title="Désarchiver"
                                          aria-label={`Désarchiver ${d.filename}`}
                                          onClick={async () => {
                                            setErrMsg('')
                                            try {
                                              await api.updateGedDoc(company.id, d.id, { status: 'A_TRAITER' })
                                              setMsg(`Pièce « ${d.filename} » restaurée ✓`)
                                              await loadAll()
                                            } catch (err: any) {
                                              setErrMsg(err?.message || 'Erreur lors de la restauration.')
                                            }
                                          }}
                                          className="p-1 rounded-lg text-pistache-700 hover:bg-pistache-50 cursor-pointer"
                                        >
                                          <RotateCcw className="w-3.5 h-3.5" />
                                        </button>
                                      )}
                                      <button
                                        type="button"
                                        title="Supprimer"
                                        aria-label={`Supprimer ${d.filename}`}
                                        onClick={() => setDeleteConfirm(d)}
                                        className="p-1 rounded-lg text-red-600 hover:bg-red-50 cursor-pointer"
                                      >
                                        <Trash2 className="w-3.5 h-3.5" />
                                      </button>
                                    </>
                                  )
                                )}
                              </div>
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
                      <td className="px-4 py-2.5 text-right num">{formatTvaRate(r.default_tva_rate)}</td>
                      <td className="px-4 py-2.5 text-right">
                        <button
                          type="button"
                          onClick={async () => {
                            setErrMsg('')
                            try {
                              await api.deleteSupplierOcrRule(company.id, r.id)
                              setMsg(`Règle SIREN ${r.siren} supprimée ✓`)
                              await loadAll()
                            } catch (err: any) {
                              setErrMsg(err?.message || 'Erreur lors de la suppression de la règle.')
                            }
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
              <select
                aria-label="Taux TVA par défaut"
                value={ruleTva}
                onChange={(e) => setRuleTva(e.target.value)}
                className="num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
              >
                {FRENCH_TVA_RATES.map((r) => (
                  <option key={r.value} value={String(r.value)}>
                    {r.label}
                  </option>
                ))}
              </select>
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

      {/* Saisie Guidée launched directly on GED piece click */}
      {guideeDoc && (
        <SaisieGuideeModal
          company={company}
          fy={fy}
          accounts={accounts}
          usual={usual}
          thirdParties={thirdParties}
          gedDocs={docs}
          supplierRules={rules}
          initialDoc={guideeDoc}
          onClose={() => setGuideeDoc(null)}
          onSaved={loadAll}
        />
      )}

      {/* Clean React Duplicate Decision Modal */}
      {duplicateQueue.length > 0 && (
        <div
          className="fixed inset-0 z-[65] flex items-center justify-center bg-black/55 backdrop-blur-xs p-4"
          onClick={() => setDuplicateQueue([])}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-3xl max-h-[88vh] bg-white dark:bg-forest-900 rounded-2xl border border-amber-300 dark:border-amber-700 shadow-2xl flex flex-col overflow-hidden text-xs"
          >
            <div className="px-5 py-4 bg-amber-50 dark:bg-amber-950/40 border-b border-amber-200 dark:border-amber-800 flex items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0" />
                <div>
                  <h3 className="text-sm font-bold text-amber-950 dark:text-amber-100">
                    Doublon{duplicateQueue.length > 1 ? 's' : ''} détecté{duplicateQueue.length > 1 ? 's' : ''} — Votre décision ({duplicateQueue.length})
                  </h3>
                  <p className="text-[11px] text-amber-900/90 dark:text-amber-300">
                    Comparez chaque pièce détectée avec celle déjà enregistrée et choisissez de la garder ou de la supprimer.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setDuplicateQueue([])}
                className="p-1 rounded-lg hover:bg-black/5 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-4">
              {duplicateQueue.map((item) => {
                const orig = item.duplicate_matches?.[0]
                const itemOcr = item.ocr_data || {}
                const itemStatus = STATUS_META[normalizeStatus(item)].label
                const origStatus =
                  orig && STATUS_META[(orig.status as GedStatus) || 'A_TRAITER']?.label
                return (
                  <div
                    key={item.id}
                    className="p-4 rounded-2xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafcf8] dark:bg-forest-950/60 space-y-3"
                  >
                    <div className="flex flex-wrap gap-1.5">
                      {(item.duplicate_reasons || []).map((r: string) => (
                        <span
                          key={r}
                          className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-amber-100 text-amber-950 border border-amber-300 text-[11px] font-semibold"
                        >
                          <AlertTriangle className="w-3 h-3 text-amber-600" />
                          {r}
                        </span>
                      ))}
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      <div className="p-3 rounded-xl bg-white dark:bg-forest-900 border border-amber-200 dark:border-amber-800 space-y-1">
                        <div className="text-[10px] font-bold uppercase tracking-wider text-amber-700">
                          Pièce en double
                        </div>
                        <div className="font-bold text-[#14291a] dark:text-white truncate">{item.filename}</div>
                        <div className="text-[11px] text-[#5c7361]">
                          {itemOcr.supplier_name || '—'} · N° {itemOcr.invoice_number || '—'}
                        </div>
                        <div className="flex items-center justify-between text-[11px] pt-1">
                          <span className="num font-bold text-[#14291a] dark:text-pistache-300">
                            {itemOcr.amount_ttc ? fmtEur(itemOcr.amount_ttc) : '—'}
                          </span>
                          <span className="text-[#5c7361]">
                            {itemStatus} · {String(item.uploaded_at || '').slice(0, 10)}
                          </span>
                        </div>
                      </div>

                      <div className="p-3 rounded-xl bg-white dark:bg-forest-900 border border-pistache-300 dark:border-pistache-700 space-y-1">
                        <div className="text-[10px] font-bold uppercase tracking-wider text-pistache-700">
                          Pièce déjà enregistrée
                        </div>
                        <div className="font-bold text-[#14291a] dark:text-white truncate">
                          {orig?.filename || 'Pièce existante'}
                        </div>
                        <div className="text-[11px] text-[#5c7361]">
                          {orig?.supplier_name || '—'} · N° {orig?.invoice_number || '—'}
                        </div>
                        <div className="flex items-center justify-between text-[11px] pt-1">
                          <span className="num font-bold text-[#14291a] dark:text-pistache-300">
                            {orig?.amount_ttc ? fmtEur(orig.amount_ttc) : '—'}
                          </span>
                          <span className="text-[#5c7361]">
                            {origStatus || orig?.status || '—'}
                            {orig?.linked_entry_id ? ` · écriture #${orig.linked_entry_id}` : ''} ·{' '}
                            {String(orig?.uploaded_at || '').slice(0, 10)}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleResolveDuplicate(item, 'KEEP')}
                        className="px-4 py-2 rounded-xl border border-[#cbd8be] bg-white hover:bg-[#f5f8f1] text-[#14291a] font-bold cursor-pointer disabled:opacity-50"
                      >
                        Garder
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleResolveDuplicate(item, 'DELETE')}
                        className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-red-600 hover:bg-red-700 text-white font-bold cursor-pointer disabled:opacity-50"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                        {item.linked_entry_id ? 'Détacher & Supprimer le doublon' : 'Supprimer le doublon'}
                      </button>
                    </div>
                  </div>
                )
              })}
            </div>

            <div className="px-5 py-3.5 bg-[#fafcf8] dark:bg-forest-950 border-t border-[#e6ece0] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2">
              {duplicateQueue.length > 1 ? (
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleResolveAllDuplicates('KEEP')}
                    className="px-3.5 py-2 rounded-xl border border-[#dce6d2] bg-white font-bold text-[#14291a] hover:bg-[#f5f8f1] cursor-pointer disabled:opacity-50"
                  >
                    Tout garder ({duplicateQueue.length})
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleResolveAllDuplicates('DELETE')}
                    className="px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-700 text-white font-bold cursor-pointer disabled:opacity-50"
                  >
                    Supprimer tous les doublons ({duplicateQueue.length})
                  </button>
                </div>
              ) : (
                <div />
              )}
              <button
                type="button"
                onClick={() => setDuplicateQueue([])}
                className="px-4 py-2 rounded-xl border border-[#dce6d2] font-semibold text-[#5c7361] hover:bg-black/5 cursor-pointer"
              >
                Décider plus tard
              </button>
            </div>
          </div>
        </div>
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
                  setErrMsg('')
                  try {
                    await api.deleteGedDoc(company.id, deleteConfirm.id)
                    setDeleteConfirm(null)
                    setMsg('Pièce supprimée ✓')
                    await loadAll()
                  } catch (err: any) {
                    setDeleteConfirm(null)
                    setErrMsg(err?.message || 'Erreur lors de la suppression de la pièce.')
                  }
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
