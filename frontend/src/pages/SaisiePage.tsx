import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  Plus,
  Search,
  CheckCircle2,
  Lock,
  Receipt,
  Copy,
  Undo2,
  Trash2,
  Paperclip,
  FileEdit,
  Eye,
  X,
  BookOpen,
  Pencil,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { EcritureEditorModal } from '../components/saisie/EcritureEditorModal'
import { SaisieGuideeModal } from '../components/saisie/SaisieGuideeModal'
import { SaisiePieceModal } from '../components/saisie/SaisiePieceModal'
import { Account, Company, EntriesPage, FiscalYear, Journal, JournalEntry, SupplierOcrRule, UsualAccounts } from '../types'
import { mayValidate } from '../utils/rights'

interface Props {
  company: Company
  fy: FiscalYear
}

const monthLabel = (ym: string) => {
  const [y, m] = ym.split('-')
  const months = [
    'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin',
    'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre',
  ]
  const idx = parseInt(m || '1', 10) - 1
  return `${months[idx] || m} ${y}`
}

const PAGE_ROWS = 100
const EMPTY_PAGE: EntriesPage = { entries: [], total: 0, open_ids: [], months: [], by_journal: {}, year_total: 0, year_open: 0 }

export const SaisiePage: React.FC<Props> = ({ company, fy }) => {
  const [accounts, setAccounts] = useState<Account[]>([])
  const [journals, setJournals] = useState<Journal[]>([])
  // Seules les écritures affichées sont lues ; la recherche et les totaux viennent du serveur
  const [page, setPage] = useState<EntriesPage>(EMPTY_PAGE)
  const [usual, setUsual] = useState<UsualAccounts>({})
  const [visible, setVisible] = useState(PAGE_ROWS)
  const [version, setVersion] = useState(0)
  const shownFor = useRef('') // société, exercice et filtres des écritures affichées
  const [thirdParties, setThirdParties] = useState<any[]>([])
  const [gedDocs, setGedDocs] = useState<any[]>([])
  const [supplierRules, setSupplierRules] = useState<SupplierOcrRule[]>([])

  // Filters
  const [journal, setJournal] = useState('')
  const [statut, setStatut] = useState<'' | 'OUVERTE' | 'VALIDE'>('')
  const [mois, setMois] = useState('')
  const [search, setSearch] = useState('')
  const [selectedIds, setSelectedIds] = useState<number[]>([])

  // Modals (exact 3 modes from mzc-expert: Mode Pièce, Saisie Guidée, Saisie Libre/Éditeur)
  const [pieceWin, setPieceWin] = useState<{ journal?: string; month?: string } | null>(null)
  const [guideeOpen, setGuideeOpen] = useState(false)
  const [editorState, setEditorState] = useState<{
    entry?: JournalEntry | null
    duplicateFrom?: JournalEntry | null
  } | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<JournalEntry | null>(null)
  const [journalsModalOpen, setJournalsModalOpen] = useState(false)
  const [journalForm, setJournalForm] = useState<{ code: string; label: string; journal_type: string; editingCode?: string }>({
    code: '',
    label: '',
    journal_type: 'OD',
  })
  const [journalErr, setJournalErr] = useState('')
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')
  const [busy, setBusy] = useState(false)

  const loadAll = async () => {
    try {
      const [a, j, habits, crm, ged, rules] = await Promise.all([
        api.listAccounts(company.id),
        api.listJournals(company.id),
        api.getUsualAccounts(company.id, fy.id),
        api.getCrm(company.id, fy.id).catch(() => ({ third_parties: [] })),
        api.listGed(company.id).catch(() => []),
        api.listSupplierOcrRules(company.id).catch(() => []),
      ])
      setAccounts(a)
      setJournals(j)
      setUsual(habits)
      setThirdParties(crm.third_parties || [])
      setGedDocs(ged)
      setSupplierRules(rules)
      setSelectedIds([])
      setVersion((v) => v + 1)
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors du chargement des écritures.')
    }
  }

  useEffect(() => {
    setMois('')
    setPage(EMPTY_PAGE)
    shownFor.current = ''
    void loadAll()
  }, [company.id, fy.id])

  useEffect(() => {
    // Un changement de filtre repart de la première page, après la frappe
    const wanted = JSON.stringify([company.id, fy.id, journal, statut, mois, search])
    const sameFilters = shownFor.current === wanted
    if (!sameFilters && visible !== PAGE_ROWS) {
      setVisible(PAGE_ROWS)
      return
    }
    let stale = false
    const timer = window.setTimeout(
      () =>
        api
          .getEntriesPage(company.id, fy.id, { journal_code: journal, status: statut, month: mois, search, limit: visible })
          .then((res) => {
            if (stale) return
            shownFor.current = wanted
            setPage(res)
          })
          .catch((err) => !stale && setErrMsg(err?.message || 'Erreur lors du chargement des écritures.')),
      sameFilters || !shownFor.current ? 0 : 200
    )
    return () => {
      stale = true
      window.clearTimeout(timer)
    }
  }, [company.id, fy.id, journal, statut, mois, search, visible, version])

  // Raccourci Alt + N : ouvre directement la Saisie en Mode Pièce au clavier
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.code !== 'KeyN') return
      if (fy.is_closed || pieceWin || guideeOpen || editorState || journalsModalOpen || deleteTarget) return
      const target = e.target as HTMLElement | null
      const tag = target?.tagName?.toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) return
      e.preventDefault()
      setPieceWin({ journal: journal || undefined, month: mois || undefined })
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [fy.is_closed, pieceWin, guideeOpen, editorState, journalsModalOpen, deleteTarget, journal, mois])

  const linkedDocsByEntry = useMemo(() => {
    const m = new Map<number, any[]>()
    for (const d of gedDocs) {
      if (d.linked_entry_id) {
        const list = m.get(d.linked_entry_id) || []
        list.push(d)
        m.set(d.linked_entry_id, list)
      }
    }
    return m
  }, [gedDocs])

  const selectedOpenIds = useMemo(() => {
    const open = new Set(page.open_ids)
    return selectedIds.filter((id) => open.has(id))
  }, [selectedIds, page.open_ids])

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const handleValidateBatch = async (ids: number[]) => {
    if (!ids.length) return
    setBusy(true)
    setErrMsg('')
    try {
      const versions = Object.fromEntries(page.entries.filter((e) => ids.includes(e.id)).map((e) => [e.id, e.version]))
      const res = await api.validateEntriesBatch(company.id, ids, versions)
      setMsg(`${res.validated_count} écriture(s) validée(s) et scellée(s).` +
          (res.errors?.length ? ` ${res.errors.length} refusée(s) : ${res.errors[0].detail}` : ''))
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message)
    } finally {
      setBusy(false)
    }
  }

  const handleConfirmDelete = async () => {
    if (!deleteTarget || fy.is_closed) return
    setBusy(true)
    setErrMsg('')
    try {
      await api.deleteEntry(company.id, deleteTarget.id, deleteTarget.version)
      setMsg(`Écriture ${deleteTarget.ecriture_num} supprimée ✓`)
      setDeleteTarget(null)
      await loadAll()
    } catch (err: any) {
      setErrMsg(err.message)
      if (err.status === 409) {
        // Montrer d'abord ce que le collègue a enregistré
        setDeleteTarget(null)
        await loadAll()
      }
    } finally {
      setBusy(false)
    }
  }

  const handleSaveJournal = async (e: React.FormEvent) => {
    e.preventDefault()
    setJournalErr('')
    const code = journalForm.code.trim().toUpperCase()
    const label = journalForm.label.trim()
    if (!code || !label) {
      setJournalErr('Code et libellé obligatoires.')
      return
    }
    setBusy(true)
    try {
      if (journalForm.editingCode) {
        await api.updateJournal(company.id, journalForm.editingCode, {
          code,
          label,
          journal_type: journalForm.journal_type,
        })
        setMsg(`Journal ${code} mis à jour ✓`)
      } else {
        await api.createJournal(company.id, {
          code,
          label,
          journal_type: journalForm.journal_type,
        })
        setMsg(`Journal ${code} créé ✓`)
      }
      setJournalForm({ code: '', label: '', journal_type: 'OD' })
      await loadAll()
    } catch (err: any) {
      setJournalErr(err?.message || 'Erreur lors de l’enregistrement du journal.')
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteJournal = async (code: string) => {
    setJournalErr('')
    setBusy(true)
    try {
      await api.deleteJournal(company.id, code)
      setMsg(`Journal ${code} supprimé ✓`)
      await loadAll()
    } catch (err: any) {
      setJournalErr(err?.message || 'Impossible de supprimer ce journal.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white tracking-tight">
            Saisie des écritures
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-0.5">
            Mode pièce au clavier (<kbd className="px-1.5 py-0.5 rounded bg-[#eef3e8] dark:bg-forest-800 font-mono text-[10px]">Alt + N</kbd>), saisie guidée à côté de la pièce, validation PAF et extourne
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => {
              setJournalErr('')
              setJournalForm({ code: '', label: '', journal_type: 'OD' })
              setJournalsModalOpen(true)
            }}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs font-semibold text-[#445949] dark:text-slate-200 hover:bg-[#f5f8f1] cursor-pointer"
          >
            <BookOpen className="w-3.5 h-3.5 text-pistache-700" />
            Journaux ({journals.length})
          </button>
          <button
            type="button"
            disabled={fy.is_closed}
            onClick={() => setEditorState({})}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs font-semibold text-[#445949] dark:text-slate-200 hover:bg-[#f5f8f1] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <FileEdit className="w-3.5 h-3.5 text-pistache-700" />
            Saisie libre
          </button>
          <button
            type="button"
            disabled={fy.is_closed}
            onClick={() => setGuideeOpen(true)}
            title="Facture ou avoir à côté de sa pièce : ventilation HT / TVA et mémorisation fournisseur"
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-[#14291a] dark:border-pistache-400 bg-white dark:bg-forest-900 text-xs font-bold text-[#14291a] dark:text-pistache-300 hover:bg-[#f5f8f1] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Receipt className="w-3.5 h-3.5" />
            Saisie guidée
          </button>
          <button
            type="button"
            disabled={fy.is_closed}
            onClick={() => setPieceWin({ journal: journal || undefined, month: mois || undefined })}
            title="Saisie en mode pièce, au clavier (Alt + N)"
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold hover:opacity-95 cursor-pointer shadow-xs disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Plus className="w-4 h-4" />
            Saisie pièce
          </button>
        </div>
      </div>

      {fy.is_closed && (
        <div className="flex items-center gap-2 p-3 rounded-xl bg-amber-50 border border-amber-300 text-xs font-semibold text-amber-900">
          <Lock className="w-4 h-4 shrink-0" />
          Exercice {fy.millesime} clôturé — consultation uniquement (saisie, validation, extourne et suppression désactivées).
        </div>
      )}

      {/* Filters Toolbar */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-3 flex flex-wrap items-center gap-2.5 text-xs shadow-xs">
        <select
          value={journal}
          onChange={(e) => setJournal(e.target.value)}
          className="px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
        >
          <option value="">Tous les journaux</option>
          {journals.map((j) => (
            <option key={j.code} value={j.code}>
              {j.code} — {j.label}
            </option>
          ))}
        </select>

        <select
          value={statut}
          onChange={(e) => setStatut(e.target.value as any)}
          className="px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
        >
          <option value="">Tous les statuts</option>
          <option value="OUVERTE">À valider</option>
          <option value="VALIDE">Validées PAF</option>
        </select>

        <select
          value={mois}
          onChange={(e) => setMois(e.target.value)}
          className="px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
        >
          <option value="">Tous les mois</option>
          {page.months.map((m) => (
            <option key={m} value={m}>
              {monthLabel(m)}
            </option>
          ))}
        </select>

        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-3.5 h-3.5 text-[#7a8f7e] absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Pièce, libellé, compte, montant…"
            className="w-full pl-8 pr-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
          />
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
        <div className="p-3 rounded-xl bg-red-50 border border-red-300 text-xs font-semibold text-red-800">
          {errMsg}
        </div>
      )}

      {/* Entries Table */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase tracking-wider text-[#5c7361] border-b border-[#e6ece0] dark:border-forest-700">
              <tr>
                <th className="w-9 px-3 py-2.5 text-center">
                  {page.open_ids.length > 0 && !fy.is_closed && (
                    <input
                      type="checkbox"
                      checked={selectedOpenIds.length === page.open_ids.length}
                      onChange={(e) =>
                        setSelectedIds(e.target.checked ? page.open_ids : [])
                      }
                      aria-label="Sélectionner les écritures à valider"
                      className="accent-pistache-600"
                    />
                  )}
                </th>
                <th className="hidden md:table-cell px-3 py-2.5 text-left">N°</th>
                <th className="hidden md:table-cell px-3 py-2.5 text-left">Date</th>
                <th className="hidden md:table-cell px-3 py-2.5 text-left">Journal</th>
                <th className="hidden md:table-cell px-3 py-2.5 text-left">Pièce</th>
                <th className="px-3 py-2.5 text-left">Libellé</th>
                <th className="px-3 py-2.5 text-right">Montant</th>
                <th className="hidden md:table-cell px-3 py-2.5 text-left">Statut</th>
                <th className="hidden md:table-cell px-3 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {page.entries.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-10 text-center text-[#5c7361]">
                    {page === EMPTY_PAGE
                      ? 'Lecture des écritures…'
                      : page.year_total > 0
                      ? 'Aucune écriture ne correspond aux filtres sélectionnés.'
                      : 'Aucune écriture sur cet exercice — cliquez sur « Saisie pièce » ou « Saisie guidée ».'}
                  </td>
                </tr>
              ) : (
                page.entries.map((e) => {
                  const totalAmt = e.lines.reduce((s, l) => s + (l.debit || 0), 0)
                  const isValide = e.status === 'VALIDE'
                  const attachedList = linkedDocsByEntry.get(e.id) || []
                  const hasPj = attachedList.length > 0
                  const checked = selectedIds.includes(e.id)
                  return (
                    <tr
                      key={e.id}
                      onClick={() => setEditorState({ entry: e })}
                      className={`cursor-pointer transition-colors ${
                        checked
                          ? 'bg-pistache-50/80 dark:bg-pistache-500/15'
                          : isValide
                            ? 'hover:bg-[#fafcf8] dark:hover:bg-forest-800/40'
                            : 'bg-amber-50/20 hover:bg-[#f4f8ee]/80 dark:hover:bg-forest-800/50'
                      }`}
                    >
                      <td
                        className="px-3 py-2 text-center"
                        onClick={(ev) => ev.stopPropagation()}
                      >
                        {!isValide && !fy.is_closed && mayValidate() && (
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleSelect(e.id)}
                            className="accent-pistache-600"
                          />
                        )}
                      </td>
                      <td className="hidden md:table-cell px-3 py-2 num text-[#7a8f7e] whitespace-nowrap">{e.ecriture_num}</td>
                      <td className="hidden md:table-cell px-3 py-2 num whitespace-nowrap">{e.ecriture_date}</td>
                      <td className="hidden md:table-cell px-3 py-2">
                        <span className="num px-1.5 py-0.5 rounded bg-[#eef3e8] dark:bg-forest-800 font-bold text-[10px]">
                          {e.journal_code}
                        </span>
                      </td>
                      <td className="hidden md:table-cell px-3 py-2 num text-[#5c7361] whitespace-nowrap">{e.piece_ref}</td>
                      <td className="px-3 py-2 font-medium text-[#14291a] dark:text-slate-100 max-w-0 w-full md:w-auto md:max-w-md truncate">
                        <span>{e.label}</span>
                        {hasPj && (
                          <span
                            title={`Pièce(s) jointe(s) : ${attachedList.map((d) => d.filename).join(', ')}`}
                            className="inline-flex items-center gap-0.5 ml-1.5 text-pistache-700 font-bold text-[10px]"
                          >
                            <Paperclip className="w-3 h-3" />
                            {attachedList.length > 1 ? attachedList.length : null}
                          </span>
                        )}
                        <div className="md:hidden num text-[11px] font-normal text-[#5c7361] dark:text-slate-400 truncate">
                          {e.ecriture_date.slice(8)}/{e.ecriture_date.slice(5, 7)} • {e.journal_code} • {isValide ? 'validée' : 'à valider'} • {e.piece_ref}
                        </div>
                      </td>
                      <td className="px-3 py-2 text-right num font-bold whitespace-nowrap">
                        {fmtEur(totalAmt)}
                      </td>
                      <td className="hidden md:table-cell px-3 py-2 whitespace-nowrap">
                        {isValide ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-900 text-[10px] font-bold">
                            <Lock className="w-2.5 h-2.5" /> Validée
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-bold">
                            À valider
                          </span>
                        )}
                      </td>
                      <td
                        className="hidden md:table-cell px-3 py-2 text-right whitespace-nowrap"
                        onClick={(ev) => ev.stopPropagation()}
                      >
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => setEditorState({ entry: e })}
                            title="Ouvrir"
                            className="p-1 rounded hover:bg-[#eef3e8] text-[#445949] cursor-pointer"
                          >
                            <Eye className="w-3.5 h-3.5" />
                          </button>
                          {!isValide && !fy.is_closed && mayValidate() && (
                            <button
                              type="button"
                              onClick={() => void handleValidateBatch([e.id])}
                              title="Valider & Sceller PAF"
                              className="p-1 rounded hover:bg-pistache-100 text-pistache-700 cursor-pointer"
                            >
                              <CheckCircle2 className="w-3.5 h-3.5" />
                            </button>
                          )}
                          {!fy.is_closed && (
                            <button
                              type="button"
                              onClick={() => setEditorState({ duplicateFrom: e })}
                              title="Dupliquer"
                              className="p-1 rounded hover:bg-[#eef3e8] text-[#5c7361] cursor-pointer"
                            >
                              <Copy className="w-3.5 h-3.5" />
                            </button>
                          )}
                          {isValide ? (
                            !fy.is_closed && (
                              <button
                                type="button"
                                onClick={() => setEditorState({ entry: e })}
                                title="Extourner"
                                className="p-1 rounded hover:bg-amber-100 text-amber-800 cursor-pointer"
                              >
                                <Undo2 className="w-3.5 h-3.5" />
                              </button>
                            )
                          ) : (
                            !fy.is_closed && (
                              <button
                                type="button"
                                onClick={() => setDeleteTarget(e)}
                                title="Supprimer"
                                className="p-1 rounded hover:bg-red-50 text-red-600 cursor-pointer"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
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

        {page.total > page.entries.length && (
          <button
            type="button"
            onClick={() => setVisible(page.entries.length + PAGE_ROWS)}
            className="w-full px-4 py-2.5 text-xs font-semibold text-pistache-800 dark:text-pistache-300 border-t border-[#eef3e8] dark:border-forest-800 hover:bg-[#fafcf8] cursor-pointer"
          >
            Afficher la suite ({page.entries.length} sur {page.total})
          </button>
        )}

        {/* Batch Validation Bar */}
        {selectedOpenIds.length > 0 && (
          <div className="px-4 py-2.5 bg-[#14291a] text-white flex flex-wrap items-center justify-between gap-2 text-xs">
            <span>
              <strong>{selectedOpenIds.length}</strong> écriture(s) à valider sélectionnée(s)
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setSelectedIds([])}
                className="px-3 py-1 rounded-lg bg-white/10 hover:bg-white/20 font-semibold cursor-pointer"
              >
                Désélectionner
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleValidateBatch(selectedOpenIds)}
                className="inline-flex items-center gap-1.5 px-3.5 py-1 rounded-lg bg-pistache-500 text-[#14291a] font-bold cursor-pointer hover:bg-pistache-400"
              >
                <CheckCircle2 className="w-3.5 h-3.5" />
                Valider ({selectedOpenIds.length})
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="text-[11px] text-[#7a8f7e]">
        {page.year_total} écriture(s) sur l’exercice • {page.year_open} à valider
      </div>

      {/* Mode 1: Saisie en Mode Pièce (clavier) */}
      {pieceWin && (
        <SaisiePieceModal
          company={company}
          fy={fy}
          accounts={accounts}
          journals={journals}
          usual={usual}
          version={version}
          thirdParties={thirdParties}
          gedDocs={gedDocs}
          initJournal={pieceWin.journal}
          initMonth={pieceWin.month}
          onClose={() => setPieceWin(null)}
          onOpenEntry={(entry) => setEditorState({ entry })}
          onSaved={loadAll}
          onFilterJournal={(code) => {
            setJournal(code)
            setMois('')
          }}
        />
      )}

      {/* Mode 2: Saisie Guidée (à côté de la pièce) */}
      {guideeOpen && (
        <SaisieGuideeModal
          company={company}
          fy={fy}
          accounts={accounts}
          usual={usual}
          thirdParties={thirdParties}
          gedDocs={gedDocs}
          supplierRules={supplierRules}
          onClose={() => setGuideeOpen(false)}
          onLibre={() => {
            setGuideeOpen(false)
            setEditorState({})
          }}
          onSaved={loadAll}
        />
      )}

      {/* Mode 3: Éditeur d'écriture libre & Extourne */}
      {editorState && (
        <EcritureEditorModal
          key={`${editorState.entry?.id ?? ''}-${editorState.duplicateFrom?.id ?? ''}-${editorState.entry?.version ?? ''}`}
          company={company}
          fy={fy}
          accounts={accounts}
          journals={journals}
          gedDocs={gedDocs}
          entry={editorState.entry}
          duplicateFrom={editorState.duplicateFrom}
          onClose={() => setEditorState(null)}
          onSaved={loadAll}
          onDuplicate={(entry) => setEditorState({ duplicateFrom: entry })}
          onDelete={(entry) => {
            setEditorState(null)
            setDeleteTarget(entry)
          }}
          onReopen={(entry) => {
            setEditorState({ entry })
            void loadAll()
          }}
        />
      )}

      {/* Modale de gestion des journaux (CRUD) */}
      {journalsModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
          onClick={() => setJournalsModalOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-xl bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 p-5 space-y-4 text-xs shadow-2xl max-h-[85vh] flex flex-col"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Journaux comptables</h3>
              <button
                type="button"
                onClick={() => setJournalsModalOpen(false)}
                className="p-1 rounded hover:bg-black/5 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {journalErr && (
              <div className="p-2.5 rounded-lg bg-red-50 border border-red-300 text-red-800 font-semibold">
                {journalErr}
              </div>
            )}

            <form onSubmit={handleSaveJournal} className="grid grid-cols-12 gap-2 items-end bg-[#f5f8f1] p-3 rounded-xl border border-[#dce6d2]">
              <div className="col-span-3">
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Code</label>
                <input
                  required
                  maxLength={10}
                  disabled={Boolean(journalForm.editingCode)}
                  value={journalForm.code}
                  onChange={(e) => setJournalForm((p) => ({ ...p, code: e.target.value.toUpperCase() }))}
                  placeholder="EX: OD2"
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white font-mono disabled:opacity-60"
                />
              </div>
              <div className="col-span-4">
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Libellé</label>
                <input
                  required
                  value={journalForm.label}
                  onChange={(e) => setJournalForm((p) => ({ ...p, label: e.target.value }))}
                  placeholder="Libellé du journal"
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white"
                />
              </div>
              <div className="col-span-3">
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Type</label>
                <select
                  value={journalForm.journal_type}
                  onChange={(e) => setJournalForm((p) => ({ ...p, journal_type: e.target.value }))}
                  className="w-full px-2 py-1.5 rounded-lg border border-[#dce6d2] bg-white"
                >
                  <option value="ACHAT">ACHAT</option>
                  <option value="VENTE">VENTE</option>
                  <option value="TRESORERIE">TRESORERIE</option>
                  <option value="OD">OD</option>
                  <option value="AN">AN</option>
                </select>
              </div>
              <div className="col-span-2 flex gap-1">
                <button
                  type="submit"
                  disabled={busy}
                  className="w-full px-2.5 py-1.5 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white font-bold cursor-pointer"
                >
                  {journalForm.editingCode ? 'Maj' : 'Créer'}
                </button>
              </div>
              {journalForm.editingCode && (
                <div className="col-span-12 flex justify-end">
                  <button
                    type="button"
                    onClick={() => setJournalForm({ code: '', label: '', journal_type: 'OD' })}
                    className="text-[11px] font-semibold text-[#5c7361] hover:underline cursor-pointer"
                  >
                    Annuler la modification
                  </button>
                </div>
              )}
            </form>

            <div className="flex-1 overflow-y-auto rounded-xl border border-[#e6ece0] divide-y divide-[#eef3e8]">
              {journals.map((j) => (
                <div key={j.code} className="px-3 py-2 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="font-mono font-bold px-2 py-0.5 rounded bg-[#eef3e8]">{j.code}</span>
                    <span className="font-medium truncate">{j.label}</span>
                    <span className="text-[10px] text-[#7a8f7e] uppercase">{j.journal_type}</span>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      onClick={() =>
                        setJournalForm({
                          code: j.code,
                          label: j.label,
                          journal_type: j.journal_type,
                          editingCode: j.code,
                        })
                      }
                      title="Modifier"
                      className="p-1 rounded hover:bg-[#eef3e8] text-[#445949] cursor-pointer"
                    >
                      <Pencil className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDeleteJournal(j.code)}
                      disabled={busy}
                      title="Supprimer (si aucune écriture)"
                      className="p-1 rounded hover:bg-red-50 text-red-600 cursor-pointer disabled:opacity-40"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Clean React Delete Confirmation Modal */}
      {deleteTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
          onClick={() => setDeleteTarget(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-sm bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 p-5 space-y-4 text-xs shadow-2xl"
          >
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Supprimer l’écriture ?</h3>
            <p className="text-[#5c7361]">
              Supprimer définitivement l’écriture <strong className="num">{deleteTarget.ecriture_num}</strong> « {deleteTarget.label} » ?
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                className="px-3 py-1.5 rounded-xl border border-[#dce6d2] font-semibold cursor-pointer"
              >
                Annuler
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleConfirmDelete()}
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
