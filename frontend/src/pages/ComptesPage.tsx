import React, { useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, Download, FileText, Link2, Lock, Plus, Search, Sparkles, Unlink, X } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { GedFilePreview } from '../components/GedFilePreview'
import { Account, Company, FiscalYear, TrialBalanceRow } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
}

function escapeCsvCell(val: unknown): string {
  let s = String(val ?? '').replace(/\r?\n/g, ' ')
  // Un tableur exécuterait un libellé qui commence comme une formule ; les montants négatifs restent des nombres
  if (/^[=+\-@\t]/.test(s) && !/^[-+]?[\d\s.,]+$/.test(s)) s = `'${s}`
  return /[;"\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}

/** Mouvements affichés par compte avant de demander la suite. */
const GL_ROWS = 100

export const ComptesPage: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<'BALANCE' | 'GL' | 'AUX' | 'PCG'>('BALANCE')
  const [balance, setBalance] = useState<{
    rows: TrialBalanceRow[]
    total_debit: number
    total_credit: number
    anomalies_count?: number
  }>({
    rows: [],
    total_debit: 0,
    total_credit: 0,
    anomalies_count: 0,
  })
  const [gl, setGl] = useState<any[] | null>(null)
  const [glFilters, setGlFilters] = useState('')
  const glRequest = useRef(0)
  const seenLines = useRef(new Map<number, { debit: number; credit: number }>())
  const [auxData, setAuxData] = useState<any>(null)
  const [accounts, setAccounts] = useState<Account[]>([])
  const [search, setSearch] = useState('')
  const [classFilter, setClassFilter] = useState<number | 'ALL'>('ALL')
  const [onlyAnomalies, setOnlyAnomalies] = useState(false)
  const [onlyUnmatchedGl, setOnlyUnmatchedGl] = useState(false)
  const [onlyNonZeroAux, setOnlyNonZeroAux] = useState(false)
  const [selectedLines, setSelectedLines] = useState<number[]>([])
  const [previewDoc, setPreviewDoc] = useState<{ docId: number; filename: string } | null>(null)
  const [downloadingPdf, setDownloadingPdf] = useState(false)
  const [showNewAccount, setShowNewAccount] = useState(false)
  const [newAcc, setNewAcc] = useState({ number: '', label: '', category: 'CHARGE', tva_default_rate: 20 })
  const [creatingAcc, setCreatingAcc] = useState(false)
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')

  const load = async () => {
    try {
      const [b, aux, a] = await Promise.all([
        api.getTrialBalance(company.id, fy.id),
        api.getAuxiliaryBalance(company.id, fy.id),
        api.listAccounts(company.id),
      ])
      setBalance(b)
      setAuxData(aux)
      setAccounts(a)
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors du chargement des comptes.')
    }
  }

  // Lu à l'ouverture de son onglet, et seulement les premiers mouvements de chaque compte
  const glOptions = { search: search.trim(), unmatched_only: onlyUnmatchedGl }
  const remember = (rows: any[]) => {
    for (const acc of rows) for (const m of acc.movements) seenLines.current.set(m.line_id, { debit: Number(m.debit || 0), credit: Number(m.credit || 0) })
  }

  const loadGl = async () => {
    const request = ++glRequest.current
    try {
      const rows = await api.getGeneralLedger(company.id, fy.id, { ...glOptions, rows_per_account: GL_ROWS })
      if (request !== glRequest.current) return
      remember(rows)
      setGl(rows)
    } catch (err: any) {
      if (request === glRequest.current) setErrMsg(err?.message || 'Erreur lors de la lecture du grand livre.')
    }
  }

  const loadMoreGl = async (accountNum: string, rows: number) => {
    const request = glRequest.current
    try {
      const more = await api.getGeneralLedger(company.id, fy.id, { ...glOptions, account_prefix: accountNum, rows_per_account: rows })
      const account = more.find((a) => a.account_num === accountNum)
      if (!account || request !== glRequest.current) return
      remember([account])
      setGl((prev) => prev && prev.map((a) => (a.account_num === accountNum ? account : a)))
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors de la lecture du grand livre.')
    }
  }

  useEffect(() => {
    setGl(null)
    seenLines.current = new Map()
    setSelectedLines([])
    setErrMsg('')
    load()
  }, [company.id, fy.id])

  useEffect(() => {
    if (tab !== 'GL') return
    const filters = JSON.stringify(glOptions)
    if (gl !== null && filters === glFilters) return
    // La recherche attend la fin de la frappe
    const timer = window.setTimeout(() => {
      setGlFilters(filters)
      void loadGl()
    }, gl === null ? 0 : 250)
    return () => window.clearTimeout(timer)
  }, [tab, gl, search, onlyUnmatchedGl, company.id, fy.id])

  const handleLettrage = async () => {
    if (fy.is_closed) return
    setMsg('')
    setErrMsg('')
    try {
      const res = await api.applyLettrage(company.id, selectedLines)
      setMsg(`Lettrage ${res.letter_code} appliqué sur ${res.matched_lines} lignes (${fmtEur(res.amount)}) ✓`)
      setSelectedLines([])
      await load()
      setGl(null)
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors du lettrage.')
    }
  }

  const handleUnlettrageCode = async (letterCode: string) => {
    if (fy.is_closed) return
    setMsg('')
    setErrMsg('')
    try {
      const res = await api.applyUnlettrage(company.id, { letter_code: letterCode })
      setMsg(`Code ${letterCode} délettré (${res.unmatched_lines} lignes libérées) ✓`)
      await load()
      setGl(null)
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors du délettrage.')
    }
  }

  const handleAutoLettrage = async () => {
    if (fy.is_closed) return
    setMsg('')
    setErrMsg('')
    try {
      const res = await api.autoLettrage(company.id, fy.id)
      setMsg(`Lettrage automatique terminé : ${res.groups_matched ?? res.matched_groups ?? 0} groupe(s) lettré(s) ✓`)
      await load()
      setGl(null)
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors du lettrage automatique.')
    }
  }

  const handleDownloadPdf = async (docType: 'balance' | 'grand-livre') => {
    setDownloadingPdf(true)
    setErrMsg('')
    try {
      const fname = `${docType === 'balance' ? 'balance' : 'grand-livre'}-${company.siren || company.id}-${fy.millesime}.pdf`
      await api.downloadStatementPdf(company.id, fy.id, docType, fname)
    } catch (err: any) {
      setErrMsg(err?.message || 'Impossible de télécharger le PDF.')
    } finally {
      setDownloadingPdf(false)
    }
  }

  const handleCreateAccount = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newAcc.number.trim() || !newAcc.label.trim()) {
      setErrMsg('Numéro et libellé du compte obligatoires.')
      return
    }
    setCreatingAcc(true)
    setErrMsg('')
    setMsg('')
    try {
      await api.createAccount(company.id, {
        number: newAcc.number.trim(),
        label: newAcc.label.trim(),
        category: newAcc.category,
        tva_default_rate: Number(newAcc.tva_default_rate) || 0,
      })
      setMsg(`Compte ${newAcc.number.trim()} créé dans le PCG ✓`)
      setNewAcc({ number: '', label: '', category: 'CHARGE', tva_default_rate: 20 })
      setShowNewAccount(false)
      await load()
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors de la création du compte.')
    } finally {
      setCreatingAcc(false)
    }
  }

  const toggleLine = (id: number) => {
    if (fy.is_closed) return
    setSelectedLines((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const selectedTotals = useMemo(() => {
    let debit = 0
    let credit = 0
    for (const id of selectedLines) {
      const l = seenLines.current.get(id)
      if (l) {
        debit += l.debit
        credit += l.credit
      }
    }
    return {
      debit: Math.round(debit * 100) / 100,
      credit: Math.round(credit * 100) / 100,
      ecart: Math.round((debit - credit) * 100) / 100,
    }
  }, [selectedLines])

  const filteredBalance = useMemo(() => {
    const q = search.trim().toLowerCase()
    return balance.rows.filter((r) => {
      if (classFilter !== 'ALL' && r.account_class !== classFilter) return false
      if (onlyAnomalies && !r.anomaly) return false
      if (q && !r.account_num.toLowerCase().includes(q) && !r.account_label.toLowerCase().includes(q)) {
        return false
      }
      return true
    })
  }, [balance.rows, classFilter, onlyAnomalies, search])

  const isBalanceFiltered = classFilter !== 'ALL' || onlyAnomalies || Boolean(search.trim())

  const filteredDebit = useMemo(
    () => Math.round(filteredBalance.reduce((acc, r) => acc + Number(r.debit || 0), 0) * 100) / 100,
    [filteredBalance]
  )
  const filteredCredit = useMemo(
    () => Math.round(filteredBalance.reduce((acc, r) => acc + Number(r.credit || 0), 0) * 100) / 100,
    [filteredBalance]
  )
  const globalEcart = Math.round((Number(balance.total_debit || 0) - Number(balance.total_credit || 0)) * 100) / 100
  const balanceBalanced = Math.abs(globalEcart) <= 0.01

  const handleExportBalanceCsv = () => {
    const headers = ['Compte', 'Libellé', 'Débit N', 'Crédit N', 'Solde N', 'Solde N-1', 'Var. €', 'Var. %', 'Anomalie']
    const lines = [
      headers.map(escapeCsvCell).join(';'),
      ...filteredBalance.map((r) =>
        [
          r.account_num,
          r.account_label,
          Number(r.debit || 0).toFixed(2).replace('.', ','),
          Number(r.credit || 0).toFixed(2).replace('.', ','),
          Number(r.solde_net || 0).toFixed(2).replace('.', ','),
          Number(r.solde_n1 ?? 0).toFixed(2).replace('.', ','),
          Number(r.variation_eur ?? 0).toFixed(2).replace('.', ','),
          r.variation_pct != null ? `${r.variation_pct}` : '',
          r.anomaly || '',
        ]
          .map(escapeCsvCell)
          .join(';')
      ),
    ]
    const blob = new Blob(['\uFEFF' + lines.join('\n')], { type: 'text/csv;charset=utf-8;' })
    const blobUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = `balance-${company.siren || company.id}-${fy.millesime}.csv`
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  }

  const handleExportGlCsv = async () => {
    // Le fichier contient tous les mouvements, pas seulement ceux affichés
    let ledger: any[]
    try {
      ledger = await api.getGeneralLedger(company.id, fy.id, glOptions)
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors de la lecture du grand livre.')
      return
    }
    const headers = ['Compte', 'Libellé compte', 'Date', 'Journal', 'Pièce', 'Libellé', 'Débit', 'Crédit', 'Cumulé', 'Lettrage']
    const rows: string[] = [headers.map(escapeCsvCell).join(';')]
    for (const acc of ledger) {
      for (const m of acc.movements) {
        rows.push(
          [
            acc.account_num,
            acc.account_label,
            m.ecriture_date,
            m.journal_code,
            m.piece_ref || '',
            m.line_label || '',
            Number(m.debit || 0).toFixed(2).replace('.', ','),
            Number(m.credit || 0).toFixed(2).replace('.', ','),
            Number(m.solde_cumule || 0).toFixed(2).replace('.', ','),
            m.ecriture_let || '',
          ]
            .map(escapeCsvCell)
            .join(';')
        )
      }
    }
    const blob = new Blob(['\uFEFF' + rows.join('\n')], { type: 'text/csv;charset=utf-8;' })
    const blobUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = `grand-livre-${company.siren || company.id}-${fy.millesime}.csv`
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            Balance Comparative N / N-1, Grand Livre &amp; Auxiliaires
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Revue analytique N vs N-1, détection des soldes anormaux, lettrage/délettrage, justificatifs GED 1 clic et Balance Âgée
          </p>
        </div>

        <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
          {([
            ['BALANCE', 'Balance N / N-1'],
            ['GL', 'Grand Livre & Lettrage'],
            ['AUX', 'Auxiliaire & Âgée'],
            ['PCG', 'PCG 2025'],
          ] as const).map(([t, lbl]) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${
                tab === t
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                  : 'text-[#5c7361] dark:text-slate-400'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      {fy.is_closed && (
        <div className="flex items-center gap-2 p-3 rounded-xl bg-amber-50 border border-amber-300 text-xs font-semibold text-amber-900">
          <Lock className="w-4 h-4 shrink-0" />
          Exercice {fy.millesime} clôturé — le lettrage et le délettrage sont verrouillés (consultation et exports uniquement).
        </div>
      )}

      {/* Barre de recherche & actions */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative w-full max-w-sm">
          <Search className="w-4 h-4 absolute left-3 top-2.5 text-[#7a8f7e]" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={
              tab === 'GL'
                ? 'Filtrer par compte, libellé ou n° de pièce...'
                : tab === 'AUX'
                  ? 'Filtrer par tiers ou code auxiliaire...'
                  : 'Filtrer par numéro ou libellé de compte...'
            }
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500"
          />
        </div>

        {tab === 'BALANCE' && (
          <div className="flex flex-wrap items-center gap-1.5">
            {(['ALL', 1, 2, 3, 4, 5, 6, 7] as const).map((cls) => (
              <button
                key={String(cls)}
                type="button"
                onClick={() => setClassFilter(cls)}
                className={`px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                  classFilter === cls ? 'bg-[#14291a] text-white' : 'bg-white border border-[#dfe8d5] text-[#5c7361]'
                }`}
              >
                {cls === 'ALL' ? 'Toutes' : `Cl. ${cls}`}
              </button>
            ))}
            <button
              type="button"
              onClick={() => setOnlyAnomalies((v) => !v)}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                onlyAnomalies
                  ? 'bg-amber-600 text-white'
                  : 'bg-amber-50 border border-amber-300 text-amber-900'
              }`}
            >
              <AlertTriangle className="w-3.5 h-3.5" />
              Anomalies ({balance.anomalies_count || 0})
            </button>
            <button
              type="button"
              onClick={() => handleDownloadPdf('balance')}
              disabled={downloadingPdf}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold bg-white border border-[#dfe8d5] text-[#14291a] hover:bg-pistache-50 cursor-pointer disabled:opacity-50"
            >
              <Download className="w-3.5 h-3.5" /> Balance PDF
            </button>
            <button
              type="button"
              onClick={handleExportBalanceCsv}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold bg-white border border-[#dfe8d5] text-[#14291a] hover:bg-pistache-50 cursor-pointer"
            >
              <Download className="w-3.5 h-3.5" /> CSV
            </button>
          </div>
        )}

        {tab === 'GL' && (
          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#5c7361] cursor-pointer">
              <input
                type="checkbox"
                checked={onlyUnmatchedGl}
                onChange={(e) => setOnlyUnmatchedGl(e.target.checked)}
              />
              Non lettrées uniquement
            </label>
            <button
              type="button"
              onClick={handleAutoLettrage}
              disabled={fy.is_closed}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-pistache-100 text-pistache-900 hover:bg-pistache-200 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <Sparkles className="w-3.5 h-3.5" /> Lettrage automatique
            </button>
            <button
              type="button"
              onClick={() => handleDownloadPdf('grand-livre')}
              disabled={downloadingPdf}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl text-xs font-semibold bg-white border border-[#dfe8d5] text-[#14291a] hover:bg-pistache-50 cursor-pointer disabled:opacity-50"
            >
              <Download className="w-3.5 h-3.5" /> GL PDF
            </button>
            <button
              type="button"
              onClick={handleExportGlCsv}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl text-xs font-semibold bg-white border border-[#dfe8d5] text-[#14291a] hover:bg-pistache-50 cursor-pointer"
            >
              <Download className="w-3.5 h-3.5" /> CSV
            </button>
          </div>
        )}

        {tab === 'AUX' && (
          <div className="flex flex-wrap items-center gap-3">
            {auxData?.ref_date && (
              <span className="text-xs font-semibold text-[#5c7361] bg-[#f5f8f1] border border-[#dce6d2] px-2.5 py-1 rounded-lg">
                Date de référence : <span className="font-mono text-[#14291a]">{auxData.ref_date}</span>
              </span>
            )}
            <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#5c7361] cursor-pointer">
              <input
                type="checkbox"
                checked={onlyNonZeroAux}
                onChange={(e) => setOnlyNonZeroAux(e.target.checked)}
              />
              Soldes non nuls uniquement
            </label>
          </div>
        )}

        {tab === 'PCG' && (
          <button
            type="button"
            onClick={() => setShowNewAccount((v) => !v)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" /> Nouveau compte PCG
          </button>
        )}
      </div>

      {/* Barre de sélection lettrage en direct */}
      {tab === 'GL' && selectedLines.length > 0 && !fy.is_closed && (
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 rounded-xl bg-white dark:bg-forest-900 border border-pistache-300 shadow-xs text-xs">
          <div className="flex flex-wrap items-center gap-4">
            <span className="font-bold text-[#14291a] dark:text-white">
              {selectedLines.length} ligne(s) sélectionnée(s)
            </span>
            <span className="font-mono">Débit : <strong>{fmtEur(selectedTotals.debit)}</strong></span>
            <span className="font-mono">Crédit : <strong>{fmtEur(selectedTotals.credit)}</strong></span>
            <span
              className={`font-mono font-bold px-2 py-0.5 rounded-full ${
                Math.abs(selectedTotals.ecart) <= 0.01
                  ? 'bg-pistache-100 text-pistache-800'
                  : 'bg-red-100 text-red-700'
              }`}
            >
              Écart : {fmtEur(selectedTotals.ecart)}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setSelectedLines([])}
              className="px-2.5 py-1 rounded-lg border border-[#dce6d2] text-[#5c7361] font-semibold cursor-pointer"
            >
              Vider
            </button>
            <button
              type="button"
              onClick={handleLettrage}
              disabled={selectedLines.length < 2 || Math.abs(selectedTotals.ecart) > 0.01}
              className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <Link2 className="w-3.5 h-3.5" />
              Lettrer ({selectedLines.length})
            </button>
          </div>
        </div>
      )}

      {errMsg && (
        <div className="flex items-center justify-between gap-2 p-3 rounded-xl bg-red-50 border border-red-300 text-xs font-semibold text-red-800">
          <span>{errMsg}</span>
          <button type="button" onClick={() => setErrMsg('')} className="p-0.5 hover:bg-red-100 rounded cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {msg && (
        <div className="flex items-center justify-between gap-2 p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200">
          <span>{msg}</span>
          <button type="button" onClick={() => setMsg('')} className="p-0.5 hover:bg-pistache-100 rounded cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* TAB 1 : BALANCE COMPARATIVE N / N-1 */}
      {tab === 'BALANCE' && (
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-x-auto shadow-xs">
          <table className="w-full text-xs">
            <thead className="bg-[#f5f8f1] dark:bg-forest-800/80 text-[11px] uppercase tracking-wider text-[#5c7361]">
              <tr>
                <th className="text-left px-4 py-3">Compte</th>
                <th className="text-left px-3 py-3">Libellé</th>
                <th className="hidden md:table-cell text-right px-3 py-3">Débit N</th>
                <th className="hidden md:table-cell text-right px-3 py-3">Crédit N</th>
                <th className="text-right px-3 py-3">Solde N</th>
                <th className="hidden md:table-cell text-right px-3 py-3">Solde N-1</th>
                <th className="hidden md:table-cell text-right px-3 py-3">Var. €</th>
                <th className="hidden md:table-cell text-right px-4 py-3">Var. %</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {filteredBalance.map((r) => (
                <tr key={r.account_num} className="hover:bg-[#fafcf8] dark:hover:bg-forest-800/40">
                  <td className="px-4 py-2.5 font-mono font-bold text-pistache-800 dark:text-pistache-300">
                    {r.account_num}
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="font-medium">{r.account_label}</div>
                    {r.anomaly && (
                      <div className="inline-flex items-center gap-1 mt-0.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 text-[10px] font-semibold">
                        <AlertTriangle className="w-3 h-3" /> {r.anomaly}
                      </div>
                    )}
                  </td>
                  <td className="hidden md:table-cell px-3 py-2.5 font-mono text-right">{fmtEur(r.debit)}</td>
                  <td className="hidden md:table-cell px-3 py-2.5 font-mono text-right">{fmtEur(r.credit)}</td>
                  <td className="px-3 py-2.5 font-mono text-right font-bold">{fmtEur(r.solde_net)}</td>
                  <td className="hidden md:table-cell px-3 py-2.5 font-mono text-right text-[#5c7361]">{fmtEur(r.solde_n1 ?? 0)}</td>
                  <td
                    className={`hidden md:table-cell px-3 py-2.5 font-mono text-right font-semibold ${
                      (r.variation_eur || 0) > 0 ? 'text-pistache-700' : (r.variation_eur || 0) < 0 ? 'text-red-600' : 'text-[#7a8f7e]'
                    }`}
                  >
                    {(r.variation_eur || 0) > 0 ? '+' : ''}
                    {fmtEur(r.variation_eur ?? 0)}
                  </td>
                  <td className="hidden md:table-cell px-4 py-2.5 font-mono text-right text-[#5c7361]">
                    {r.variation_pct != null ? `${r.variation_pct > 0 ? '+' : ''}${r.variation_pct} %` : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot className="bg-[#f5f8f1] dark:bg-forest-800 font-bold text-xs">
              {isBalanceFiltered && (
                <tr className="border-b border-[#dce6d2] text-[#5c7361]">
                  <td colSpan={2} className="px-4 py-2">
                    SOUS-TOTAL FILTRÉ ({filteredBalance.length} compte{filteredBalance.length > 1 ? 's' : ''})
                  </td>
                  <td className="px-3 py-2 font-mono text-right">{fmtEur(filteredDebit)}</td>
                  <td className="px-3 py-2 font-mono text-right">{fmtEur(filteredCredit)}</td>
                  <td colSpan={4} className="px-4 py-2 font-mono text-right">
                    Solde filtré : {fmtEur(filteredDebit - filteredCredit)}
                  </td>
                </tr>
              )}
              <tr>
                <td colSpan={2} className="px-4 py-3">
                  TOTAUX BALANCE GÉNÉRALE ({balance.rows.length} comptes)
                </td>
                <td className="hidden md:table-cell px-3 py-3 font-mono text-right">{fmtEur(balance.total_debit)}</td>
                <td className="hidden md:table-cell px-3 py-3 font-mono text-right">{fmtEur(balance.total_credit)}</td>
                <td
                  colSpan={4}
                  className={`px-4 py-3 text-right ${balanceBalanced ? 'text-pistache-700' : 'text-red-600'}`}
                >
                  {balanceBalanced
                    ? 'Équilibrée ✓'
                    : `Déséquilibre : ${fmtEur(globalEcart)}`}
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      )}

      {/* TAB 2 : GRAND LIVRE, LETTRAGE, DÉLETTRAGE & JUSTIFICATIFS GED */}
      {tab === 'GL' && (
        <div className="space-y-4">
          {gl === null && <div className="p-6 text-sm text-[#5c7361]">Lecture du grand livre...</div>}
          {gl?.length === 0 && <div className="p-6 text-sm text-[#5c7361]">Aucun mouvement ne correspond.</div>}
          {(gl || []).map((acc) => {
            const shown = acc.movements
            return (
              <div
                key={acc.account_num}
                className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs"
              >
                <div className="px-4 py-2.5 bg-[#f5f8f1] dark:bg-forest-800/80 flex items-center justify-between text-xs">
                  <div>
                    <span className="font-mono font-bold text-pistache-800 dark:text-pistache-300 mr-2">
                      {acc.account_num}
                    </span>
                    <span className="font-bold">{acc.account_label}</span>
                  </div>
                  <div className="font-mono font-bold">Solde : {fmtEur(acc.solde_final)}</div>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-[#eef3e8] text-[10px] uppercase text-[#5c7361]">
                        <th className="w-8 px-3 py-1.5" />
                        <th className="text-left px-2 py-1.5">Date</th>
                        <th className="hidden md:table-cell text-left px-2 py-1.5">Jnl / Pièce</th>
                        <th className="text-left px-2 py-1.5">Libellé</th>
                        <th className="text-right px-2 py-1.5">Débit</th>
                        <th className="text-right px-2 py-1.5">Crédit</th>
                        <th className="hidden md:table-cell text-right px-2 py-1.5">Cumulé</th>
                        <th className="text-center px-2 py-1.5">Lettrage</th>
                        <th className="hidden md:table-cell text-right px-3 py-1.5">Pièce</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                      {shown.map((m: any) => (
                        <tr key={m.line_id} className="hover:bg-[#fafcf8]">
                          <td className="px-3 py-1.5 text-center">
                            {!m.ecriture_let && !fy.is_closed && (
                              <input
                                type="checkbox"
                                checked={selectedLines.includes(m.line_id)}
                                onChange={() => toggleLine(m.line_id)}
                              />
                            )}
                          </td>
                          <td className="px-2 py-1.5 font-mono text-[#5c7361] whitespace-nowrap">{m.ecriture_date}</td>
                          <td className="hidden md:table-cell px-2 py-1.5 font-mono text-[11px] whitespace-nowrap">
                            {m.journal_code} · {m.piece_ref}
                          </td>
                          <td className="px-2 py-1.5">
                            {m.line_label}
                            <div className="md:hidden font-mono text-[10px] text-[#5c7361]">
                              {m.journal_code} • {m.piece_ref}
                            </div>
                          </td>
                          <td className="px-2 py-1.5 font-mono text-right">{m.debit > 0 ? fmtEur(m.debit) : ''}</td>
                          <td className="px-2 py-1.5 font-mono text-right">{m.credit > 0 ? fmtEur(m.credit) : ''}</td>
                          <td className="hidden md:table-cell px-2 py-1.5 font-mono text-right font-semibold">{fmtEur(m.solde_cumule)}</td>
                          <td className="px-2 py-1.5 text-center">
                            {m.ecriture_let ? (
                              <button
                                type="button"
                                disabled={fy.is_closed}
                                title={fy.is_closed ? 'Exercice clôturé' : `Délettrer le groupe ${m.ecriture_let}`}
                                onClick={() => handleUnlettrageCode(m.ecriture_let)}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-800 hover:bg-red-100 hover:text-red-700 font-mono font-bold text-[10px] cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
                              >
                                {m.ecriture_let} {!fy.is_closed && <Unlink className="w-2.5 h-2.5" />}
                              </button>
                            ) : (
                              <span className="text-[#94a3b8]">—</span>
                            )}
                          </td>
                          <td className="hidden md:table-cell px-3 py-1.5 text-right">
                            {m.ged_doc_id ? (
                              <button
                                type="button"
                                onClick={() =>
                                  setPreviewDoc({
                                    docId: m.ged_doc_id,
                                    filename: m.ged_filename || `piece-${m.ged_doc_id}.pdf`,
                                  })
                                }
                                title={m.ged_filename || 'Aperçu du justificatif GED'}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-sky-50 text-sky-700 hover:bg-sky-100 text-[10px] font-semibold cursor-pointer"
                              >
                                <FileText className="w-3 h-3" /> Aperçu
                              </button>
                            ) : (
                              <span className="text-[#cbd5e1]">—</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {shown.length < acc.movement_count && (
                  <button
                    type="button"
                    onClick={() => loadMoreGl(acc.account_num, shown.length + GL_ROWS)}
                    className="w-full px-4 py-2 text-xs font-semibold text-pistache-800 dark:text-pistache-300 border-t border-[#eef3e8] dark:border-forest-800 hover:bg-[#fafcf8] cursor-pointer"
                  >
                    Afficher la suite ({shown.length} sur {acc.movement_count})
                  </button>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* TAB 3 : BALANCE AUXILIAIRE & BALANCE ÂGÉE */}
      {tab === 'AUX' && auxData && (
        <div className="space-y-4">
          {[
            { title: 'Balance Auxiliaire & Âgée Clients (411)', rows: auxData.clients || [] },
            { title: 'Balance Auxiliaire & Âgée Fournisseurs (401)', rows: auxData.suppliers || [] },
          ].map((sec) => {
            const q = search.trim().toLowerCase()
            const filteredRows = sec.rows.filter((r: any) => {
              if (onlyNonZeroAux && Math.abs(Number(r.solde || 0)) < 0.01) return false
              if (
                q &&
                !String(r.label || '').toLowerCase().includes(q) &&
                !String(r.code_aux || '').toLowerCase().includes(q)
              ) {
                return false
              }
              return true
            })
            const sum = (key: string) =>
              filteredRows.reduce((acc: number, r: any) => acc + Number(r[key] || 0), 0)
            return (
              <div key={sec.title} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] overflow-hidden">
                <div className="px-4 py-3 border-b border-[#e6ece0] font-bold text-sm flex items-center justify-between">
                  <span>{sec.title}</span>
                  <span className="text-[11px] font-normal text-[#5c7361]">{filteredRows.length} tiers</span>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="bg-[#f5f8f1] text-[#5c7361] border-b border-[#e6ece0]">
                        <th className="text-left px-4 py-2">Tiers</th>
                        <th className="text-right px-3 py-2">Solde</th>
                        <th className="text-right px-3 py-2">Non échu</th>
                        <th className="text-right px-3 py-2">0 - 30 j</th>
                        <th className="text-right px-3 py-2">31 - 60 j</th>
                        <th className="text-right px-3 py-2">61 - 90 j</th>
                        <th className="text-right px-4 py-2 text-red-700">&gt; 90 j</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#eef3e8]">
                      {filteredRows.map((r: any) => (
                        <tr key={r.code_aux}>
                          <td className="px-4 py-2 font-semibold">
                            {r.label} <span className="font-mono text-[10px] text-[#7a8f7e]">({r.code_aux})</span>
                          </td>
                          <td className="px-3 py-2 text-right font-mono font-bold">{fmtEur(r.solde)}</td>
                          <td className="px-3 py-2 text-right font-mono">{fmtEur(r.non_echu)}</td>
                          <td className="px-3 py-2 text-right font-mono">{fmtEur(r.d0_30)}</td>
                          <td className="px-3 py-2 text-right font-mono">{fmtEur(r.d31_60)}</td>
                          <td className="px-3 py-2 text-right font-mono text-amber-700">{fmtEur(r.d61_90)}</td>
                          <td className="px-4 py-2 text-right font-mono font-bold text-red-600">{fmtEur(r.d90_plus)}</td>
                        </tr>
                      ))}
                      {filteredRows.length === 0 && (
                        <tr>
                          <td colSpan={7} className="px-4 py-6 text-center text-[#7a8f7e]">
                            Aucun tiers correspondant aux filtres.
                          </td>
                        </tr>
                      )}
                    </tbody>
                    <tfoot className="bg-[#f5f8f1] font-bold text-xs border-t border-[#e6ece0]">
                      <tr>
                        <td className="px-4 py-2.5">TOTAL</td>
                        <td className="px-3 py-2.5 text-right font-mono">{fmtEur(sum('solde'))}</td>
                        <td className="px-3 py-2.5 text-right font-mono">{fmtEur(sum('non_echu'))}</td>
                        <td className="px-3 py-2.5 text-right font-mono">{fmtEur(sum('d0_30'))}</td>
                        <td className="px-3 py-2.5 text-right font-mono">{fmtEur(sum('d31_60'))}</td>
                        <td className="px-3 py-2.5 text-right font-mono text-amber-700">{fmtEur(sum('d61_90'))}</td>
                        <td className="px-4 py-2.5 text-right font-mono text-red-700">{fmtEur(sum('d90_plus'))}</td>
                      </tr>
                    </tfoot>
                  </table>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* TAB 4 : PLAN COMPTABLE PCG 2025 */}
      {tab === 'PCG' && (
        <div className="space-y-4">
          {showNewAccount && (
            <form
              onSubmit={handleCreateAccount}
              className="p-4 rounded-2xl bg-white dark:bg-forest-900 border border-pistache-300 shadow-xs grid grid-cols-1 md:grid-cols-5 gap-3 items-end"
            >
              <div>
                <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Numéro de compte</label>
                <input
                  required
                  value={newAcc.number}
                  onChange={(e) => setNewAcc((p) => ({ ...p, number: e.target.value }))}
                  placeholder="ex. 615210"
                  className="w-full px-3 py-1.5 rounded-lg border border-[#dce6d2] text-xs font-mono"
                />
              </div>
              <div className="md:col-span-2">
                <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Libellé</label>
                <input
                  required
                  value={newAcc.label}
                  onChange={(e) => setNewAcc((p) => ({ ...p, label: e.target.value }))}
                  placeholder="Entretien locaux"
                  className="w-full px-3 py-1.5 rounded-lg border border-[#dce6d2] text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Catégorie / TVA %</label>
                <div className="flex gap-1.5">
                  <select
                    value={newAcc.category}
                    onChange={(e) => setNewAcc((p) => ({ ...p, category: e.target.value }))}
                    className="flex-1 px-2 py-1.5 rounded-lg border border-[#dce6d2] text-xs bg-white"
                  >
                    <option value="ACTIF">ACTIF</option>
                    <option value="PASSIF">PASSIF</option>
                    <option value="CHARGE">CHARGE</option>
                    <option value="PRODUIT">PRODUIT</option>
                  </select>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    max="30"
                    value={newAcc.tva_default_rate}
                    onChange={(e) => setNewAcc((p) => ({ ...p, tva_default_rate: Number(e.target.value) }))}
                    className="w-16 px-2 py-1.5 rounded-lg border border-[#dce6d2] text-xs font-mono text-right"
                  />
                </div>
              </div>
              <div className="flex gap-1.5 justify-end">
                <button
                  type="button"
                  onClick={() => setShowNewAccount(false)}
                  className="px-3 py-1.5 rounded-lg border border-[#dce6d2] text-xs font-semibold text-[#5c7361] cursor-pointer"
                >
                  Annuler
                </button>
                <button
                  type="submit"
                  disabled={creatingAcc}
                  className="px-3 py-1.5 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                >
                  {creatingAcc ? 'Création…' : 'Créer'}
                </button>
              </div>
            </form>
          )}

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] overflow-hidden shadow-xs">
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] text-[11px] uppercase text-[#5c7361]">
                <tr>
                  <th className="text-left px-4 py-2.5">Numéro</th>
                  <th className="text-left px-3 py-2.5">Libellé PCG 2025</th>
                  <th className="text-left px-3 py-2.5">Statut ANC 2022-06</th>
                  <th className="text-left px-3 py-2.5">Mapping IFRS</th>
                  <th className="text-right px-4 py-2.5">Facteur CO2</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8]">
                {accounts
                  .filter(
                    (a) =>
                      !search.trim() ||
                      a.number.includes(search) ||
                      a.label.toLowerCase().includes(search.toLowerCase())
                  )
                  .map((a) => (
                    <tr key={a.id}>
                      <td className="px-4 py-2 font-mono font-bold text-pistache-800">{a.number}</td>
                      <td className="px-3 py-2 font-medium">{a.label}</td>
                      <td className="px-3 py-2">
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-pistache-100 text-pistache-800">
                          {a.pcg_2025_status}
                        </span>
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-[#5c7361]">{a.ifrs_code || '—'}</td>
                      <td className="px-4 py-2 text-right font-mono">{a.co2_factor_kg_per_eur} kg/€</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Modale d'aperçu GED en ligne */}
      {previewDoc && (
        <div
          className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setPreviewDoc(null)}
        >
          <div
            className="bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] shadow-2xl w-full max-w-4xl h-[85vh] flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-3 border-b border-[#dce6d2] flex items-center justify-between">
              <div className="font-bold text-sm text-[#14291a] dark:text-white truncate pr-4">
                Justificatif GED : {previewDoc.filename}
              </div>
              <button
                type="button"
                onClick={() => setPreviewDoc(null)}
                className="p-1.5 rounded-lg hover:bg-[#eef3e8] text-[#5c7361] cursor-pointer"
                aria-label="Fermer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex-1 p-3 overflow-hidden">
              <GedFilePreview
                url={api.getGedFileUrl(company.id, previewDoc.docId)}
                filename={previewDoc.filename}
                className="w-full h-full"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
