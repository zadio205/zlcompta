import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  X,
  Check,
  Sparkles,
  Paperclip,
  FolderOpen,
  Upload,
  FileText,
  Lock,
  List,
  Search,
} from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Account, Company, FiscalYear, Journal, JournalEntry } from '../../types'
import { FRENCH_TVA_RATES } from '../../utils/tvaRates'
import { GedFilePreview } from '../GedFilePreview'
import { ZlLogo } from '../ZlLogo'

interface ThirdPartyLite {
  id?: number
  code_aux: string
  name: string
  party_type: 'CLIENT' | 'FOURNISSEUR' | string
}

interface PLigne {
  jour: string
  account_num: string
  comp_aux_num?: string
  comp_aux_lib?: string
  line_label: string
  debit: number
  credit: number
  tva_rate?: number
}

interface Cur {
  jour: string
  compte: string
  lib: string
  db: string
  cr: string
}

type Champ = 'jour' | 'compte' | 'lib' | 'db' | 'cr'
const CHAMPS: Champ[] = ['jour', 'compte', 'lib', 'db', 'cr']

interface Props {
  company: Company
  fy: FiscalYear
  accounts: Account[]
  journals: Journal[]
  entries: JournalEntry[]
  thirdParties: ThirdPartyLite[]
  gedDocs: any[]
  initJournal?: string
  initMonth?: string
  onClose: () => void
  onOpenEntry: (entry: JournalEntry) => void
  onSaved: () => Promise<void> | void
  onFilterJournal?: (code: string) => void
}

const pad2 = (n: number | string) => String(n).padStart(2, '0')
const round2 = (v: number) => Math.round(v * 100) / 100
const parseAmt = (s: string) => {
  const clean = String(s || '').replace(/\s/g, '').replace(',', '.')
  const v = parseFloat(clean)
  return Number.isFinite(v) ? round2(v) : 0
}
const fmtInput = (v: number) => (v ? v.toFixed(2).replace('.', ',') : '')
const daysInMonth = (ym: string) => {
  const y = parseInt(ym.slice(0, 4), 10)
  const m = parseInt(ym.slice(5, 7), 10)
  return new Date(y, m, 0).getDate()
}
const padAccount = (raw: string) => {
  const digits = raw.replace(/\D/g, '')
  if (digits.length >= 6) return digits.slice(0, 8)
  return digits.padEnd(6, '0')
}
const norm = (s: string) =>
  String(s || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')

const blank = (jour = '', lib = ''): Cur => ({ jour, compte: '', lib, db: '', cr: '' })

export const SaisiePieceModal: React.FC<Props> = ({
  company,
  fy,
  accounts,
  journals,
  entries,
  thirdParties,
  gedDocs,
  initJournal,
  initMonth,
  onClose,
  onOpenEntry,
  onSaved,
  onFilterJournal,
}) => {
  const activeJournals = useMemo(
    () => journals.filter((j) => j.code !== 'AN'),
    [journals]
  )
  const defaultMonth = useMemo(() => {
    if (initMonth) return initMonth
    const today = new Date().toISOString().slice(0, 7)
    if (today >= fy.start_date.slice(0, 7) && today <= fy.end_date.slice(0, 7)) return today
    return fy.end_date.slice(0, 7)
  }, [initMonth, fy.start_date, fy.end_date])

  const [j, setJ] = useState<string>(() => {
    if (initJournal && activeJournals.some((x) => x.code === initJournal)) return initJournal
    return activeJournals.find((x) => x.code === 'AC')?.code || activeJournals[0]?.code || 'AC'
  })
  const [jIn, setJIn] = useState(j)
  const [ym, setYm] = useState(defaultMonth)
  const [taux, setTaux] = useState<number>(20)
  const [lines, setLines] = useState<PLigne[]>([])
  const [cur, setCur] = useState<Cur>(() => blank('15'))
  const [pieceRef, setPieceRef] = useState('')
  const [attachedDocs, setAttachedDocs] = useState<any[]>([])
  const [field, setField] = useState<Champ>('jour')
  const [sug, setSug] = useState<{ list: Array<{ k: string; l: string; kind: string }>; i: number }>({
    list: [],
    i: 0,
  })
  const [msg, setMsg] = useState<{ kind: 'ok' | 'warn' | 'err'; text: string } | null>(null)
  const [localTiers, setLocalTiers] = useState<ThirdPartyLite[]>([])
  const [newT, setNewT] = useState<{ code: string; nom: string; type: 'FOURNISSEUR' | 'CLIENT' } | null>(null)
  const [jPick, setJPick] = useState(false)
  const [docPick, setDocPick] = useState(false)
  const [attachTargetEntry, setAttachTargetEntry] = useState<JournalEntry | null>(null)
  const [docDragOver, setDocDragOver] = useState(false)
  const [uploadingDoc, setUploadingDoc] = useState(false)
  const [gedSearch, setGedSearch] = useState('')
  const [quitConfirm, setQuitConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [lastFailedLines, setLastFailedLines] = useState<PLigne[] | null>(null)
  const [previewDoc, setPreviewDoc] = useState<any | null>(null)

  const refs = {
    jour: useRef<HTMLInputElement>(null),
    compte: useRef<HTMLInputElement>(null),
    lib: useRef<HTMLInputElement>(null),
    db: useRef<HTMLInputElement>(null),
    cr: useRef<HTMLInputElement>(null),
  }
  const bodyRef = useRef<HTMLDivElement>(null)
  const ntRef = useRef<HTMLInputElement>(null)
  const externalFileInputRef = useRef<HTMLInputElement>(null)

  const allTiers = useMemo(() => [...thirdParties, ...localTiers], [thirdParties, localTiers])
  const tiersMap = useMemo(
    () => new Map(allTiers.map((t) => [t.code_aux.toUpperCase(), t])),
    [allTiers]
  )
  const planMap = useMemo(
    () => new Map(accounts.map((a) => [a.number, a.label])),
    [accounts]
  )

  const jr = activeJournals.find((x) => x.code === j) || { code: j, label: j, journal_type: 'OD' }
  const isAchat = jr.code === 'AC' || jr.journal_type === 'ACHAT'
  const isVente = jr.code === 'VE' || jr.code === 'VT' || jr.journal_type === 'VENTE'

  const monthEntries = useMemo(
    () =>
      entries
        .filter((e) => e.journal_code === j && e.ecriture_date.slice(0, 7) === ym)
        .sort((a, b) => a.ecriture_date.localeCompare(b.ecriture_date) || a.id - b.id),
    [entries, j, ym]
  )

  const docsByEntryId = useMemo(() => {
    const m = new Map<number, any>()
    for (const d of gedDocs) {
      if (d.linked_entry_id) m.set(d.linked_entry_id, d)
    }
    return m
  }, [gedDocs])

  const gedTodo = useMemo(
    () =>
      gedDocs.filter(
        (d) =>
          !d.linked_entry_id &&
          d.status !== 'ARCHIVEE' &&
          d.status !== 'COMPTABILISE' &&
          d.status !== 'RATTACHEE' &&
          !attachedDocs.some((x) => x.id === d.id)
      ),
    [gedDocs, attachedDocs]
  )

  const filteredGedTodo = useMemo(() => {
    const q = gedSearch.trim().toLowerCase()
    if (!q) return gedTodo
    return gedTodo.filter((d) => {
      const o = d.ocr_data || {}
      return `${d.filename || ''} ${o.supplier_name || ''} ${o.invoice_number || ''} ${o.siren || ''}`
        .toLowerCase()
        .includes(q)
    })
  }, [gedTodo, gedSearch])

  const pieceAuto = useMemo(() => {
    const sameJ = entries.filter((e) => e.journal_code === j)
    const seq = sameJ.length + 1
    return `${j}-${ym.slice(0, 4)}-${String(seq).padStart(4, '0')}`
  }, [entries, j, ym])
  const effectivePiece = pieceRef.trim() || pieceAuto

  const totCur = useMemo(
    () => ({
      db: round2(lines.reduce((s, l) => s + l.debit, 0)),
      cr: round2(lines.reduce((s, l) => s + l.credit, 0)),
    }),
    [lines]
  )
  const solde = round2(totCur.db - totCur.cr)

  const totMonth = useMemo(
    () =>
      monthEntries.reduce(
        (acc, e) => {
          for (const l of e.lines) {
            acc.db = round2(acc.db + (l.debit || 0))
            acc.cr = round2(acc.cr + (l.credit || 0))
          }
          return acc
        },
        { db: 0, cr: 0 }
      ),
    [monthEntries]
  )

  const years = useMemo(() => {
    const startY = parseInt(fy.start_date.slice(0, 4), 10)
    const endY = parseInt(fy.end_date.slice(0, 4), 10)
    const out: string[] = []
    if (Number.isFinite(startY) && Number.isFinite(endY) && endY >= startY) {
      for (let y = startY; y <= endY; y += 1) out.push(String(y))
    } else {
      out.push(fy.start_date.slice(0, 4), fy.end_date.slice(0, 4))
    }
    return Array.from(new Set(out)).sort()
  }, [fy.start_date, fy.end_date])

  const focus = (f: Champ) => {
    setField(f)
    setTimeout(() => {
      const el = refs[f].current
      if (el) {
        el.focus()
        el.select()
      }
    }, 0)
  }

  useEffect(() => {
    focus(lines.length ? 'compte' : 'jour')
  }, [j, ym])

  useEffect(() => {
    if (bodyRef.current) bodyRef.current.scrollTop = bodyRef.current.scrollHeight
  }, [monthEntries.length, lines.length, j, ym])

  useEffect(() => {
    if (newT) setTimeout(() => ntRef.current?.focus(), 0)
  }, [Boolean(newT)])

  const resolveCompte = (txt: string) => {
    const t = String(txt || '').trim().toUpperCase()
    if (!t) return null
    const ti = tiersMap.get(t)
    if (ti) {
      return {
        kind: 'compte' as const,
        account_num: ti.party_type === 'CLIENT' ? '411000' : '401000',
        comp_aux_num: ti.code_aux,
        comp_aux_lib: ti.name,
        label: ti.name,
        tiers: ti,
      }
    }
    if (/^\d+$/.test(t)) {
      if (t.length < 3) return { kind: 'erreur' as const, err: 'Numéro de compte trop court (minimum 3 chiffres).' }
      const c = padAccount(t)
      if (c.startsWith('79')) {
        return { kind: 'erreur' as const, err: 'Compte 79x supprimé en PCG 2025 (ANC 2022-06).' }
      }
      return {
        kind: 'compte' as const,
        account_num: c,
        label: planMap.get(c) || null,
        nouveau: !planMap.has(c),
      }
    }
    if (!/^[A-Z0-9][A-Z0-9._-]{1,16}$/.test(t)) {
      return { kind: 'erreur' as const, err: 'Code tiers invalide (lettres/chiffres, 17 car. max).' }
    }
    return { kind: 'inconnu' as const, unknownTiers: t }
  }

  const buildSuggestions = (q: string) => {
    const raw = String(q || '').trim()
    const n = norm(raw)
    if (!n) return []
    const out: Array<{ k: string; l: string; kind: string }> = []
    for (const t of allTiers) {
      if (norm(t.code_aux).startsWith(n) || (n.length >= 2 && norm(t.name).includes(n))) {
        out.push({ k: t.code_aux, l: t.name, kind: t.party_type === 'CLIENT' ? 'Client' : 'Fournisseur' })
      }
    }
    for (const a of accounts) {
      if (a.number.startsWith('79')) continue
      if (a.number.startsWith(raw) || (n.length >= 3 && !/^\d+$/.test(raw) && norm(a.label).includes(n))) {
        out.push({ k: a.number, l: a.label, kind: 'Compte' })
      }
    }
    return out.slice(0, 8)
  }

  const findHabitualAccount = (auxCode: string) => {
    for (const e of entries) {
      if (e.lines.some((l) => (l.comp_aux_num || '').toUpperCase() === auxCode.toUpperCase())) {
        const hit = e.lines.find((l) => /^[267]/.test(l.account_num))
        if (hit) return hit.account_num
      }
    }
    return ''
  }

  const nextBlank = (ls: PLigne[]): Cur => {
    const db = round2(ls.reduce((s, l) => s + l.debit, 0))
    const cr = round2(ls.reduce((s, l) => s + l.credit, 0))
    const s = round2(db - cr)
    const b = blank(ls[0]?.jour || cur.jour, ls[ls.length - 1]?.line_label || '')
    if (s > 0) b.cr = fmtInput(s)
    if (s < 0) b.db = fmtInput(-s)
    const tl = ls.find((l) => l.comp_aux_num)
    if (tl && ls.length === 1) {
      b.compte = findHabitualAccount(tl.comp_aux_num!)
    }
    return b
  }

  const resetPiece = (jour: string) => {
    setLines([])
    setAttachedDocs([])
    setPieceRef('')
    setCur(blank(jour))
    setMsg((m) => (m && m.kind === 'ok' ? m : null))
    focus('jour')
  }

  const savePiece = async (ls: PLigne[]) => {
    const dt = `${ym}-${pad2(ls[0].jour)}`
    if (dt < fy.start_date || dt > fy.end_date) {
      setLastFailedLines(ls)
      setMsg({ kind: 'err', text: `Date hors exercice (${dt} non comprise entre ${fy.start_date} et ${fy.end_date}).` })
      focus('jour')
      return
    }
    const mainLib = ls.find((l) => l.comp_aux_num)?.line_label || ls[0].line_label || 'Écriture comptable'
    setLines(ls)
    setLastFailedLines(null)
    setBusy(true)
    try {
      // Auto-create any unknown PCG account cleanly with accurate category
      const missingAccounts = Array.from(new Set(ls.map((l) => l.account_num).filter((c) => !planMap.has(c))))
      const inferCategory = (accNum: string) => {
        if (accNum.startsWith('6')) return 'CHARGE'
        if (accNum.startsWith('7')) return 'PRODUIT'
        if (accNum.startsWith('1')) return 'PASSIF'
        if (accNum.startsWith('2') || accNum.startsWith('3') || accNum.startsWith('5')) return 'ACTIF'
        if (accNum.startsWith('41') || accNum.startsWith('4456') || accNum.startsWith('486')) return 'ACTIF'
        return 'PASSIF'
      }
      for (const accNum of missingAccounts) {
        await api.createAccount(company.id, {
          number: accNum,
          label: `Compte ${accNum}`,
          category: inferCategory(accNum),
        })
      }

      const created = await api.createEntry(company.id, {
        fiscal_year_id: fy.id,
        journal_code: j,
        ecriture_date: dt,
        piece_ref: effectivePiece,
        piece_date: dt,
        label: mainLib,
        validate_immediately: false,
        source: 'MODE_PIECE',
        lines: ls.map((l) => ({
          account_num: l.account_num,
          comp_aux_num: l.comp_aux_num || '',
          comp_aux_lib: l.comp_aux_lib || '',
          line_label: l.line_label || mainLib,
          debit: l.debit,
          credit: l.credit,
          tva_rate: l.tva_rate,
        })),
      })

      for (const d of attachedDocs) {
        await api.attachGedDoc(company.id, d.id, created.id)
      }

      await onSaved()
      const totalAmt = round2(ls.reduce((s, l) => s + l.debit, 0))
      setMsg({
        kind: 'ok',
        text: `Pièce ${created.ecriture_num} enregistrée en brouillard (${fmtEur(totalAmt)})${
          attachedDocs.length ? ` • ${attachedDocs.length} pièce(s) GED rattachée(s)` : ''
        } ✓`,
      })
      setLines([])
      setAttachedDocs([])
      setPieceRef('')
      setLastFailedLines(null)
      setCur(blank(ls[0].jour))
      focus('jour')
    } catch (err: any) {
      setLastFailedLines(ls)
      setMsg({ kind: 'err', text: err.message || 'Erreur lors de l’enregistrement de la pièce.' })
      focus('compte')
    } finally {
      setBusy(false)
    }
  }

  // Ventilation TVA automatique en mode pièce (factures ET avoirs)
  const ventilerTva = (
    base: Omit<PLigne, 'debit' | 'credit'>,
    montant: number,
    reste: number,
    isCreditSide: boolean,
    isSaleJournal: boolean
  ): PLigne[] => {
    const cTva = isSaleJournal ? '445710' : base.account_num.startsWith('2') ? '445620' : '445660'
    const side = (v: number) => (isCreditSide ? { debit: 0, credit: v } : { debit: v, credit: 0 })
    if (!taux || reste <= 0) return [{ ...base, ...side(montant) }]
    if (Math.abs(montant - reste) <= 0.02) {
      const ht = round2(reste / (1 + taux / 100))
      const tva = round2(reste - ht)
      return [
        { ...base, ...side(ht), tva_rate: taux },
        { jour: base.jour, account_num: cTva, line_label: `TVA ${taux}% — ${base.line_label}`, ...side(tva), tva_rate: taux },
      ]
    }
    if (montant < reste && Math.abs(round2(montant * (1 + taux / 100)) - reste) <= 0.05) {
      const tva = round2(reste - montant)
      return [
        { ...base, ...side(montant), tva_rate: taux },
        { jour: base.jour, account_num: cTva, line_label: `TVA ${taux}% — ${base.line_label}`, ...side(tva), tva_rate: taux },
      ]
    }
    return [{ ...base, ...side(montant) }]
  }

  const commit = () => {
    if (busy) return
    const r = resolveCompte(cur.compte)
    if (!r || r.kind !== 'compte') {
      setMsg({ kind: 'err', text: r?.kind === 'erreur' ? r.err : 'Compte ou code tiers manquant.' })
      focus('compte')
      return
    }
    const db = parseAmt(cur.db)
    const cr = parseAmt(cur.cr)
    if (db > 0 && cr > 0) {
      setMsg({ kind: 'err', text: 'Saisissez un débit ou un crédit, pas les deux.' })
      focus('db')
      return
    }
    if (!db && !cr) {
      setMsg({ kind: 'err', text: 'Montant manquant.' })
      focus('db')
      return
    }
    if (db < 0 || cr < 0) {
      setMsg({ kind: 'err', text: 'Montant négatif : saisissez-le dans l’autre colonne.' })
      focus('db')
      return
    }
    const jour = lines[0]?.jour || cur.jour || '01'
    const base = {
      jour,
      account_num: r.account_num,
      comp_aux_num: r.comp_aux_num,
      comp_aux_lib: r.comp_aux_lib,
      line_label: cur.lib.trim() || r.label || r.account_num,
    }
    const achatDebit = isAchat && db > 0 && /^[26]/.test(r.account_num)
    const achatAvoirCredit = isAchat && cr > 0 && /^[26]/.test(r.account_num)
    const venteCredit = isVente && cr > 0 && /^7/.test(r.account_num)
    const venteAvoirDebit = isVente && db > 0 && /^7/.test(r.account_num)
    const autoTva = achatDebit || achatAvoirCredit || venteCredit || venteAvoirDebit
    const isCreditSide = venteCredit || achatAvoirCredit
    const resteToVent = isCreditSide ? solde : -solde
    const added =
      taux > 0 && autoTva
        ? ventilerTva(base, db || cr, resteToVent, isCreditSide, isVente)
        : [{ ...base, debit: db, credit: cr }]

    const nextLines = [...lines, ...added]
    const nDb = round2(nextLines.reduce((s, l) => s + l.debit, 0))
    const nCr = round2(nextLines.reduce((s, l) => s + l.credit, 0))
    setMsg(null)
    if (nextLines.length >= 2 && Math.abs(nDb - nCr) <= 0.005) {
      void savePiece(nextLines)
      return
    }
    setLines(nextLines)
    setCur(nextBlank(nextLines))
    focus('compte')
  }

  const nextField = (f: Champ) => {
    if (f === 'jour') {
      const n = parseInt(cur.jour, 10)
      const maxD = daysInMonth(ym)
      if (!/^\d{1,2}$/.test(cur.jour) || n < 1 || n > maxD) {
        setMsg({ kind: 'err', text: `Jour invalide : de 1 à ${maxD}.` })
        focus('jour')
        return
      }
      setCur({ ...cur, jour: pad2(n) })
      setMsg(null)
      focus('compte')
      return
    }
    if (f === 'compte') {
      const r = resolveCompte(cur.compte)
      if (!r) {
        setMsg({ kind: 'err', text: 'Saisissez un numéro de compte (ex. 6064) ou un code tiers.' })
        focus('compte')
        return
      }
      if (r.kind === 'erreur') {
        setMsg({ kind: 'err', text: r.err })
        focus('compte')
        return
      }
      if (r.kind === 'inconnu') {
        setNewT({ code: r.unknownTiers, nom: '', type: isVente ? 'CLIENT' : 'FOURNISSEUR' })
        return
      }
      const nextCur = { ...cur, compte: r.comp_aux_num || r.account_num }
      if (!nextCur.lib && r.tiers) nextCur.lib = r.tiers.name
      setCur(nextCur)
      setMsg(
        r.nouveau
          ? { kind: 'warn', text: `Le compte ${r.account_num} sera créé automatiquement dans le plan du dossier.` }
          : null
      )
      focus('lib')
      return
    }
    if (f === 'lib') {
      if (!cur.lib.trim()) {
        setMsg({ kind: 'err', text: 'Le libellé est obligatoire.' })
        focus('lib')
        return
      }
      focus(cur.cr && !cur.db ? 'cr' : 'db')
      return
    }
    if (f === 'db') {
      if (parseAmt(cur.db)) commit()
      else focus('cr')
      return
    }
    commit()
  }

  const prevField = (f: Champ) => {
    const i = CHAMPS.indexOf(f)
    if (i > (lines.length ? 1 : 0)) focus(CHAMPS[i - 1])
  }

  const isEmptyCur = () => !cur.compte.trim() && (lines.length > 0 || (!parseAmt(cur.db) && !parseAmt(cur.cr)))

  const pickSuggestion = (k: string) => {
    setSug({ list: [], i: 0 })
    const r = resolveCompte(k)
    setCur((c) => ({
      ...c,
      compte: k,
      lib: c.lib || (r?.kind === 'compte' && r.tiers ? r.tiers.name : ''),
    }))
    setMsg(null)
    focus('lib')
  }

  const onKey = (f: Champ) => (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (sug.list.length > 0 && f === 'compte') {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setSug({ ...sug, i: (sug.i + 1) % sug.list.length })
        return
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault()
        setSug({ ...sug, i: (sug.i - 1 + sug.list.length) % sug.list.length })
        return
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault()
        pickSuggestion(sug.list[sug.i].k)
        return
      }
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        setSug({ list: [], i: 0 })
        return
      }
    }
    if (e.key === 'Enter' || (e.key === 'Tab' && !e.shiftKey)) {
      e.preventDefault()
      nextField(f)
      return
    }
    if (e.key === 'Tab' && e.shiftKey) {
      e.preventDefault()
      prevField(f)
      return
    }
    if (e.key === 'ArrowUp' && f === 'compte' && isEmptyCur() && lines.length > 0) {
      e.preventDefault()
      const last = lines[lines.length - 1]
      setLines(lines.slice(0, -1))
      setCur({
        jour: last.jour,
        compte: last.comp_aux_num || last.account_num,
        lib: last.line_label,
        db: last.debit ? fmtInput(last.debit) : '',
        cr: last.credit ? fmtInput(last.credit) : '',
      })
      focus('compte')
      return
    }
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      if (!isEmptyCur()) {
        setCur(lines.length ? nextBlank(lines) : blank(cur.jour))
        setMsg(null)
        focus(lines.length ? 'compte' : 'jour')
      } else if (lines.length) {
        setQuitConfirm(true)
      } else {
        onClose()
      }
    }
    if (e.key === 'F4' && f === 'compte') {
      e.preventDefault()
      setSug({ list: buildSuggestions(cur.compte || (isVente ? '7' : '6')), i: 0 })
    }
  }

  const handleCreateInlineTiers = async () => {
    if (!newT || !newT.nom.trim()) return
    try {
      const created = await api.createThirdParty(company.id, {
        party_type: newT.type,
        code_aux: newT.code,
        name: newT.nom.trim(),
      })
      setLocalTiers((prev) => [...prev, { id: created.id, code_aux: newT.code, name: newT.nom.trim(), party_type: newT.type }])
      setCur({ ...cur, compte: newT.code, lib: cur.lib || newT.nom.trim() })
      setNewT(null)
      setMsg({ kind: 'ok', text: `${newT.type === 'CLIENT' ? 'Client' : 'Fournisseur'} ${newT.code} créé ✓` })
      focus('lib')
    } catch (err: any) {
      setMsg({ kind: 'err', text: err.message })
    }
  }

  const changeJournal = (code: string) => {
    const c = code.trim().toUpperCase()
    if (!activeJournals.some((x) => x.code === c)) {
      setMsg({ kind: 'err', text: `Journal ${c || '?'} inconnu. Disponibles : ${activeJournals.map((x) => x.code).join(', ')}` })
      setJIn(j)
      return
    }
    if (lines.length > 0) {
      setMsg({ kind: 'err', text: 'Terminez ou abandonnez la pièce en cours avant de changer de journal.' })
      setJIn(j)
      return
    }
    setJ(c)
    setJIn(c)
    setJPick(false)
    setMsg(null)
  }

  const changeMonth = (nextYm: string) => {
    if (lines.length > 0) {
      setMsg({ kind: 'err', text: 'Terminez ou abandonnez la pièce en cours avant de changer de mois.' })
      return
    }
    setYm(nextYm)
    setCur(blank('01'))
    setMsg(null)
  }

  const openDocPicker = (targetEntry: JournalEntry | null = null) => {
    setAttachTargetEntry(targetEntry)
    setGedSearch('')
    setDocPick(true)
  }

  const pickGedDoc = async (d: any) => {
    const o = d.ocr_data || {}
    if (attachTargetEntry) {
      try {
        await api.attachGedDoc(company.id, d.id, attachTargetEntry.id)
        setDocPick(false)
        setAttachTargetEntry(null)
        setMsg({
          kind: 'ok',
          text: `Document « ${d.filename} » rattaché à ${attachTargetEntry.ecriture_num} ✓`,
        })
        await onSaved()
      } catch (err: any) {
        setMsg({ kind: 'err', text: err?.message || 'Erreur lors du rattachement du document.' })
      }
      return
    }
    setAttachedDocs((prev) => (prev.some((x) => x.id === d.id) ? prev : [...prev, d]))
    setDocPick(false)
    if (!lines.length) {
      if (o.invoice_number && !pieceRef) setPieceRef(String(o.invoice_number).slice(0, 20))
      if (o.issue_date && String(o.issue_date).slice(0, 7) === ym) {
        setCur((c) => ({ ...c, jour: String(o.issue_date).slice(8, 10) }))
      }
      if (o.supplier_name) setCur((c) => ({ ...c, lib: c.lib || o.supplier_name }))
    }
    setMsg({
      kind: 'ok',
      text: `Pièce jointe : ${d.filename}${o.amount_ttc ? ` (TTC lu : ${fmtEur(o.amount_ttc)})` : ''}`,
    })
  }

  const handleUploadDoc = async (files: File[]) => {
    if (!files.length || uploadingDoc) return
    setUploadingDoc(true)
    try {
      const targetJrn = attachTargetEntry?.journal_code || j
      const cat =
        targetJrn === 'VE' || targetJrn === 'VT' || isVente
          ? 'VENTES'
          : targetJrn === 'BQ'
            ? 'BANQUE'
            : 'ACHATS'
      for (const file of files) {
        const uploaded = await api.uploadGed(company.id, fy.id, 'ANNUEL', cat, file)
        await pickGedDoc(uploaded)
      }
      await onSaved()
    } catch (err: any) {
      setMsg({ kind: 'err', text: err.message || 'Erreur lors de l’envoi du document externe.' })
    } finally {
      setUploadingDoc(false)
    }
  }

  const res = resolveCompte(cur.compte)
  const curLib =
    res?.kind === 'compte'
      ? res.comp_aux_num
        ? `${res.comp_aux_num} — ${res.label} (collectif ${res.account_num})`
        : `${res.account_num} — ${res.label || 'nouveau compte'}`
      : ''

  const aideText = msg
    ? msg.text
    : busy
      ? 'Enregistrement de la pièce…'
      : field === 'compte' && curLib
        ? curLib
        : field === 'compte'
          ? 'Compte (ex. 6064) ou code tiers — F4 : liste · ↑ : reprendre la ligne précédente'
          : field === 'db' || field === 'cr'
            ? lines.length
              ? `Solde proposé : validez avec Entrée${
                  taux > 0 && (isAchat || isVente)
                    ? ` — ventilation auto HT + TVA ${taux}% sur ligne de charge/produit`
                    : ''
                }`
              : 'Montant de la ligne (Entrée pour valider)'
            : 'Entrée : champ suivant · Maj+Tab : précédent · Échap : effacer la ligne'

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 backdrop-blur-xs p-3"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && lines.length === 0) onClose()
      }}
    >
      <div className="w-full max-w-[1220px] h-[88vh] bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl flex flex-col overflow-hidden">
        {/* Window Title Bar */}
        <div className="px-4 py-2.5 bg-[#14291a] text-white flex items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2.5 min-w-0">
            <ZlLogo variant="badge" className="w-7 h-7 rounded-lg p-0.5" />
            <span className="font-bold truncate">
              Saisie en mode pièce — {company.name} — Exercice {fy.label} ({fy.start_date} → {fy.end_date})
            </span>
          </div>
          <button
            type="button"
            onClick={() => (lines.length ? setQuitConfirm(true) : onClose())}
            className="p-1 rounded-lg hover:bg-white/10 text-pistache-200 cursor-pointer"
            aria-label="Fermer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Journal / Month / TVA Header Bar */}
        <div className="px-4 py-2.5 bg-[#f5f8f1] dark:bg-forest-950 border-b border-[#dce6d2] dark:border-forest-800 flex flex-wrap items-center gap-2 text-xs">
          <span className="font-bold text-[#5c7361]">Journal</span>
          <input
            value={jIn}
            maxLength={6}
            onChange={(e) => setJIn(e.target.value.toUpperCase())}
            onBlur={() => {
              if (jIn !== j) changeJournal(jIn)
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                changeJournal(jIn)
                focus('jour')
              }
            }}
            className="w-16 num font-extrabold uppercase px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-center"
          />
          <div className="relative">
            <button
              type="button"
              onClick={() => setJPick((v) => !v)}
              className="px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 font-bold cursor-pointer hover:bg-pistache-50"
              title="Choisir un journal"
            >
              …
            </button>
            {jPick && (
              <div className="absolute left-0 top-full mt-1 z-30 w-56 bg-white dark:bg-forest-900 rounded-xl border border-[#dce6d2] dark:border-forest-700 shadow-xl py-1">
                {activeJournals.map((x) => (
                  <button
                    key={x.code}
                    type="button"
                    onClick={() => changeJournal(x.code)}
                    className="w-full px-3 py-1.5 text-left hover:bg-pistache-50 dark:hover:bg-forest-800 flex items-center gap-2 cursor-pointer"
                  >
                    <strong className="num w-9 text-pistache-800 dark:text-pistache-300">{x.code}</strong>
                    <span className="truncate">{x.label}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          {onFilterJournal && (
            <button
              type="button"
              onClick={() => {
                onClose()
                onFilterJournal(j)
              }}
              title="Filtrer le registre sur ce journal"
              className="p-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 hover:bg-pistache-50 cursor-pointer"
            >
              <List className="w-3.5 h-3.5 text-[#5c7361]" />
            </button>
          )}

          <div className="flex-1 min-w-[160px] px-2.5 py-1 rounded-lg bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 font-bold text-[#14291a] dark:text-pistache-200 truncate">
            {jr.code} — {jr.label.toUpperCase()}
          </div>

          <span className="font-bold text-[#5c7361]">Mois</span>
          <select
            value={parseInt(ym.slice(5, 7), 10)}
            onChange={(e) => changeMonth(`${ym.slice(0, 4)}-${pad2(e.target.value)}`)}
            className="num font-bold px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900"
          >
            {Array.from({ length: 12 }, (_, i) => (
              <option key={i} value={i + 1}>
                {pad2(i + 1)}
              </option>
            ))}
          </select>
          <select
            value={ym.slice(0, 4)}
            onChange={(e) => changeMonth(`${e.target.value}-${ym.slice(5, 7)}`)}
            className="num font-bold px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900"
          >
            {years.map((y) => (
              <option key={y} value={y}>
                {y}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => focus(lines.length ? 'compte' : 'jour')}
            className="p-1.5 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer"
            title="Aller à la ligne de saisie"
          >
            <Check className="w-3.5 h-3.5" />
          </button>

          {(isAchat || isVente) && (
            <label className="inline-flex items-center gap-1.5 pl-2 border-l border-[#dce6d2] dark:border-forest-700 font-semibold text-[#445949] dark:text-slate-300">
              TVA auto
              <select
                value={taux}
                onChange={(e) => setTaux(parseFloat(e.target.value))}
                className="num font-bold px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900"
              >
                {FRENCH_TVA_RATES.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.value === 0 ? '0 % (Aucune)' : r.label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button
            type="button"
            onClick={() => openDocPicker(null)}
            title="Joindre un document externe ou une pièce GED à la saisie en cours"
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border font-bold cursor-pointer transition ${
              attachedDocs.length > 0
                ? 'border-pistache-400 bg-pistache-100 text-pistache-900'
                : 'border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-[#14291a] dark:text-slate-200 hover:bg-pistache-50'
            }`}
          >
            <Paperclip className="w-3.5 h-3.5" />
            Joindre fichier{attachedDocs.length > 0 ? ` (${attachedDocs.length})` : ''}
          </button>
        </div>

        {/* High-Density Accounting Grid */}
        <div ref={bodyRef} className="flex-1 overflow-y-auto bg-white dark:bg-forest-900">
          <table className="w-full text-xs border-collapse">
            <thead className="sticky top-0 z-10 bg-[#eef3e8] dark:bg-forest-800 text-[10px] uppercase tracking-wider text-[#5c7361] border-b border-[#dce6d2] dark:border-forest-700">
              <tr>
                <th className="w-8 px-1.5 py-2 text-center" />
                <th className="w-14 px-2 py-2 text-left">Jour</th>
                <th className="w-32 px-2 py-2 text-left">Compte / Tiers</th>
                <th className="px-2 py-2 text-left">Libellé</th>
                <th className="w-32 px-2 py-2 text-right">Débit</th>
                <th className="w-32 px-2 py-2 text-right">Crédit</th>
                <th className="w-32 px-2 py-2 text-left">Pièce</th>
                <th className="w-10 px-1.5 py-2 text-center" title="Pièce justificative GED">
                  G.
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {/* Existing entries of selected (journal, month) */}
              {monthEntries.map((e) => {
                const pj = docsByEntryId.get(e.id)
                return e.lines.map((l, idx) => (
                  <tr
                    key={`${e.id}-${l.id}`}
                    onDoubleClick={() => onOpenEntry(e)}
                    title="Double-clic pour ouvrir l'écriture"
                    className={`cursor-pointer hover:bg-[#f7faf3] dark:hover:bg-forest-800/50 ${
                      idx === 0 ? 'border-t-2 border-t-[#dce6d2] dark:border-t-forest-700' : ''
                    } ${e.status === 'VALIDE' ? 'text-[#5c7361]' : 'text-[#14291a] dark:text-slate-100'}`}
                  >
                    <td className="px-1.5 py-1.5 text-center">
                      {idx === 0 && e.status === 'VALIDE' && <Lock className="w-3 h-3 text-pistache-600 mx-auto" />}
                    </td>
                    <td className="px-2 py-1.5 num">{e.ecriture_date.slice(8, 10)}</td>
                    <td className="px-2 py-1.5 num font-bold text-pistache-800 dark:text-pistache-300">
                      {l.comp_aux_num || l.account_num}
                    </td>
                    <td className="px-2 py-1.5 truncate max-w-[360px]">{l.line_label || e.label}</td>
                    <td className="px-2 py-1.5 text-right num font-medium">
                      {l.debit ? fmtEur(l.debit) : ''}
                    </td>
                    <td className="px-2 py-1.5 text-right num font-medium">
                      {l.credit ? fmtEur(l.credit) : ''}
                    </td>
                    <td className="px-2 py-1.5 num text-[11px] text-[#5c7361]">{idx === 0 ? e.piece_ref : ''}</td>
                    <td className="px-1.5 py-1.5 text-center">
                      {idx === 0 && pj && (
                        <button
                          type="button"
                          onClick={(ev) => {
                            ev.stopPropagation()
                            setPreviewDoc(pj)
                          }}
                          title={`Aperçu : ${pj.filename}`}
                          className="p-1 rounded hover:bg-pistache-100 text-pistache-700 cursor-pointer"
                        >
                          <FolderOpen className="w-3.5 h-3.5" />
                        </button>
                      )}
                      {idx === 0 && !pj && (
                        <button
                          type="button"
                          onClick={(ev) => {
                            ev.stopPropagation()
                            openDocPicker(e)
                          }}
                          title={`Joindre un document externe ou GED à ${e.ecriture_num}`}
                          className="p-1 rounded hover:bg-[#eef3e8] text-[#7a8f7e] hover:text-pistache-700 cursor-pointer"
                        >
                          <Paperclip className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </td>
                  </tr>
                ))
              })}

              {/* Committed lines of current unbalanced piece */}
              {lines.map((l, idx) => (
                <tr
                  key={`cur-${idx}`}
                  className={`bg-pistache-50/70 dark:bg-pistache-500/10 ${
                    idx === 0 ? 'border-t-2 border-t-pistache-500' : ''
                  }`}
                >
                  <td className="px-1.5 py-1.5 text-center">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        const next = lines.filter((_, k) => k !== idx)
                        setLines(next)
                        setCur(next.length ? nextBlank(next) : blank(l.jour))
                        focus(next.length ? 'compte' : 'jour')
                      }}
                      title="Supprimer cette ligne"
                      className="p-0.5 rounded hover:bg-red-100 text-red-600 cursor-pointer"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </td>
                  <td className="px-2 py-1.5 num font-semibold">{l.jour}</td>
                  <td className="px-2 py-1.5 num font-bold text-[#14291a] dark:text-pistache-300">
                    {l.comp_aux_num || l.account_num}
                  </td>
                  <td className="px-2 py-1.5">{l.line_label}</td>
                  <td className="px-2 py-1.5 text-right num font-bold">{l.debit ? fmtEur(l.debit) : ''}</td>
                  <td className="px-2 py-1.5 text-right num font-bold">{l.credit ? fmtEur(l.credit) : ''}</td>
                  <td className="px-2 py-1.5 num text-[11px]">{idx === 0 ? effectivePiece : ''}</td>
                  <td className="px-1.5 py-1.5 text-center">
                    {idx === 0 && attachedDocs.length > 0 && <FolderOpen className="w-3.5 h-3.5 text-pistache-700 mx-auto" />}
                  </td>
                </tr>
              ))}

              {/* Active Keyboard Input Row */}
              <tr
                className={`bg-[#fafdf6] dark:bg-forest-800/70 ${
                  lines.length === 0 ? 'border-t-2 border-t-pistache-500' : ''
                }`}
              >
                <td className="px-1.5 py-1.5 text-center">
                  <Sparkles className="w-3.5 h-3.5 text-pistache-600 mx-auto" />
                </td>
                <td className="p-1">
                  {lines.length > 0 ? (
                    <span className="num px-2 font-semibold text-[#5c7361]">{lines[0].jour}</span>
                  ) : (
                    <input
                      ref={refs.jour}
                      value={cur.jour}
                      inputMode="numeric"
                      maxLength={2}
                      onFocus={(e) => {
                        setField('jour')
                        e.target.select()
                      }}
                      onKeyDown={onKey('jour')}
                      onChange={(e) => setCur({ ...cur, jour: e.target.value.replace(/\D/g, '').slice(0, 2) })}
                      className="w-full num px-2 py-1 rounded-md border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 font-bold focus:ring-2 focus:ring-pistache-500 outline-none"
                    />
                  )}
                </td>
                <td className="p-1 relative">
                  <input
                    ref={refs.compte}
                    value={cur.compte}
                    placeholder="6064 / F-..."
                    onFocus={(e) => {
                      setField('compte')
                      e.target.select()
                    }}
                    onBlur={() => setTimeout(() => setSug({ list: [], i: 0 }), 160)}
                    onKeyDown={onKey('compte')}
                    onChange={(e) => {
                      const v = e.target.value
                      setCur({ ...cur, compte: v })
                      setSug({ list: v.trim().length >= 1 ? buildSuggestions(v) : [], i: 0 })
                    }}
                    className="w-full num px-2 py-1 rounded-md border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 font-bold focus:ring-2 focus:ring-pistache-500 outline-none"
                  />
                  {sug.list.length > 0 && field === 'compte' && (
                    <div className="absolute left-1 top-full mt-1 z-30 w-80 bg-white dark:bg-forest-900 rounded-xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl overflow-hidden">
                      {sug.list.map((s, idx) => (
                        <button
                          key={s.k}
                          type="button"
                          onMouseDown={(ev) => {
                            ev.preventDefault()
                            pickSuggestion(s.k)
                          }}
                          className={`w-full px-3 py-1.5 text-left flex items-center justify-between gap-2 text-xs cursor-pointer ${
                            idx === sug.i
                              ? 'bg-pistache-100 dark:bg-pistache-500/20 text-[#14291a] dark:text-white font-bold'
                              : 'hover:bg-[#f5f8f1] dark:hover:bg-forest-800'
                          }`}
                        >
                          <span className="truncate">
                            <strong className="num mr-2 text-pistache-800 dark:text-pistache-300">{s.k}</strong>
                            {s.l}
                          </span>
                          <span className="text-[10px] text-[#7a8f7e] shrink-0">{s.kind}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </td>
                <td className="p-1">
                  <input
                    ref={refs.lib}
                    value={cur.lib}
                    placeholder="Libellé de la ligne"
                    onFocus={(e) => {
                      setField('lib')
                      e.target.select()
                    }}
                    onKeyDown={onKey('lib')}
                    onChange={(e) => setCur({ ...cur, lib: e.target.value })}
                    className="w-full px-2 py-1 rounded-md border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 focus:ring-2 focus:ring-pistache-500 outline-none"
                  />
                </td>
                <td className="p-1">
                  <input
                    ref={refs.db}
                    value={cur.db}
                    inputMode="decimal"
                    placeholder="0,00"
                    onFocus={(e) => {
                      setField('db')
                      e.target.select()
                    }}
                    onKeyDown={onKey('db')}
                    onChange={(e) => setCur({ ...cur, db: e.target.value })}
                    className="w-full num text-right px-2 py-1 rounded-md border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 font-semibold focus:ring-2 focus:ring-pistache-500 outline-none"
                  />
                </td>
                <td className="p-1">
                  <input
                    ref={refs.cr}
                    value={cur.cr}
                    inputMode="decimal"
                    placeholder="0,00"
                    onFocus={(e) => {
                      setField('cr')
                      e.target.select()
                    }}
                    onKeyDown={onKey('cr')}
                    onChange={(e) => setCur({ ...cur, cr: e.target.value })}
                    className="w-full num text-right px-2 py-1 rounded-md border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 font-semibold focus:ring-2 focus:ring-pistache-500 outline-none"
                  />
                </td>
                <td className="p-1">
                  <input
                    value={lines.length ? effectivePiece : pieceRef}
                    placeholder={pieceAuto}
                    disabled={lines.length > 0}
                    onChange={(e) => setPieceRef(e.target.value.slice(0, 24))}
                    className="w-full num px-2 py-1 rounded-md border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-[11px] disabled:opacity-60"
                  />
                </td>
                <td className="p-1 text-center">
                  <button
                    type="button"
                    onClick={() => openDocPicker(null)}
                    title={
                      attachedDocs.length
                        ? attachedDocs.map((d) => d.filename).join(', ')
                        : 'Joindre un document externe ou une pièce GED'
                    }
                    className={`p-1.5 rounded-lg cursor-pointer ${
                      attachedDocs.length
                        ? 'bg-pistache-100 text-pistache-800'
                        : 'hover:bg-[#eef3e8] text-[#5c7361]'
                    }`}
                  >
                    {attachedDocs.length ? <FolderOpen className="w-3.5 h-3.5" /> : <Paperclip className="w-3.5 h-3.5" />}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        {/* Inline New Tiers Bar */}
        {newT && (
          <div className="px-4 py-2.5 bg-amber-50 dark:bg-amber-950/40 border-t border-amber-300 flex flex-wrap items-center gap-2 text-xs">
            <strong className="text-amber-950 dark:text-amber-200">Tiers {newT.code} inconnu :</strong>
            <input
              ref={ntRef}
              value={newT.nom}
              onChange={(e) => setNewT({ ...newT, nom: e.target.value })}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  void handleCreateInlineTiers()
                }
                if (e.key === 'Escape') {
                  e.preventDefault()
                  setNewT(null)
                  focus('compte')
                }
              }}
              placeholder="Nom ou raison sociale"
              className="w-60 px-2.5 py-1 rounded-lg border border-amber-300 bg-white dark:bg-forest-900"
            />
            <div className="inline-flex rounded-lg border border-amber-300 overflow-hidden">
              <button
                type="button"
                onClick={() => setNewT({ ...newT, type: 'FOURNISSEUR' })}
                className={`px-2.5 py-1 font-bold cursor-pointer ${
                  newT.type === 'FOURNISSEUR' ? 'bg-[#14291a] text-white' : 'bg-white text-[#5c7361]'
                }`}
              >
                Fournisseur (401)
              </button>
              <button
                type="button"
                onClick={() => setNewT({ ...newT, type: 'CLIENT' })}
                className={`px-2.5 py-1 font-bold cursor-pointer ${
                  newT.type === 'CLIENT' ? 'bg-[#14291a] text-white' : 'bg-white text-[#5c7361]'
                }`}
              >
                Client (411)
              </button>
            </div>
            <button
              type="button"
              disabled={!newT.nom.trim()}
              onClick={() => void handleCreateInlineTiers()}
              className="px-3 py-1 rounded-lg bg-pistache-600 text-white font-bold cursor-pointer disabled:opacity-40"
            >
              Créer
            </button>
            <button
              type="button"
              onClick={() => {
                setNewT(null)
                focus('compte')
              }}
              className="px-2.5 py-1 rounded-lg text-[#5c7361] hover:bg-black/5 cursor-pointer"
            >
              Annuler
            </button>
          </div>
        )}

        {/* Abandon unbalanced piece confirmation bar */}
        {quitConfirm && (
          <div className="px-4 py-2.5 bg-red-50 dark:bg-red-950/40 border-t border-red-300 flex flex-wrap items-center gap-3 text-xs">
            <strong className="text-red-800 dark:text-red-200">
              Abandonner la pièce {effectivePiece} non équilibrée (écart {fmtEur(Math.abs(solde))}) ?
            </strong>
            <button
              type="button"
              onClick={() => {
                setQuitConfirm(false)
                resetPiece(lines[0]?.jour || cur.jour)
              }}
              className="px-3 py-1 rounded-lg bg-red-600 text-white font-bold cursor-pointer"
            >
              Abandonner la pièce
            </button>
            <button
              type="button"
              onClick={() => {
                setQuitConfirm(false)
                focus('compte')
              }}
              className="px-3 py-1 rounded-lg border border-[#dce6d2] bg-white font-semibold cursor-pointer"
            >
              Continuer la saisie
            </button>
          </div>
        )}

        {/* Footer Status & Totals Bar */}
        <div className="px-4 py-2.5 bg-[#fafcf8] dark:bg-forest-950 border-t border-[#dce6d2] dark:border-forest-800 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div
            className={`font-semibold truncate max-w-md ${
              msg?.kind === 'err'
                ? 'text-red-700 dark:text-red-300'
                : msg?.kind === 'ok'
                  ? 'text-pistache-800 dark:text-pistache-300'
                  : msg?.kind === 'warn'
                    ? 'text-amber-800 dark:text-amber-300'
                    : 'text-[#5c7361]'
            }`}
          >
            {aideText}
          </div>

          <div className="flex flex-wrap items-center gap-3 num text-[11px]">
            <span className="text-[#5c7361]">
              Pièce : <strong>D {fmtEur(totCur.db)}</strong> / <strong>C {fmtEur(totCur.cr)}</strong>{' '}
              <span className={Math.abs(solde) > 0.005 ? 'text-red-600 font-bold' : 'text-pistache-700 font-bold'}>
                ({Math.abs(solde) > 0.005 ? `Écart ${fmtEur(Math.abs(solde))}` : 'Équilibrée'})
              </span>
            </span>
            <span className="text-[#dce6d2]">|</span>
            <span className="text-[#5c7361]">
              Total {jr.code} {ym.slice(5, 7)}/{ym.slice(0, 4)} : <strong>{fmtEur(totMonth.db)}</strong>
            </span>
          </div>

          <div className="flex items-center gap-2">
            {lastFailedLines && !busy && (
              <button
                type="button"
                onClick={() => void savePiece(lastFailedLines)}
                className="px-3 py-1.5 rounded-lg bg-pistache-600 text-white font-bold cursor-pointer hover:bg-pistache-700"
              >
                Réessayer l’enregistrement
              </button>
            )}
            {lines.length > 0 && (
              <button
                type="button"
                disabled={busy}
                onClick={() => setQuitConfirm(true)}
                className="px-3 py-1.5 rounded-lg border border-amber-300 bg-amber-50 text-amber-900 font-semibold cursor-pointer"
              >
                Abandonner
              </button>
            )}
            <button
              type="button"
              onClick={() => (lines.length ? setQuitConfirm(true) : onClose())}
              className="px-3 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 font-semibold cursor-pointer"
            >
              Fermer
            </button>
          </div>
        </div>
      </div>

      {/* External Document / GED Attachment Modal (never clipped by table scroll container) */}
      {docPick && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/50 backdrop-blur-xs p-4"
          onClick={() => {
            setDocPick(false)
            setAttachTargetEntry(null)
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-xl max-h-[85vh] bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl flex flex-col overflow-hidden text-xs"
          >
            <div className="px-5 py-3.5 bg-[#fafcf8] dark:bg-forest-950 border-b border-[#e6ece0] dark:border-forest-800 flex items-center justify-between gap-2">
              <div className="min-w-0">
                <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                  Joindre un document externe ou une pièce GED
                </h3>
                <p className="text-[11px] text-[#5c7361] truncate">
                  {attachTargetEntry
                    ? `Rattachement à l’écriture ${attachTargetEntry.ecriture_num} (${attachTargetEntry.label})`
                    : `Rattachement à la pièce en cours de saisie (${effectivePiece})`}
                </p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setDocPick(false)
                  setAttachTargetEntry(null)
                }}
                className="p-1 rounded-lg hover:bg-black/5 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5 overflow-y-auto space-y-4">
              {/* Block 1: External file upload from computer */}
              <div
                onClick={() => externalFileInputRef.current?.click()}
                onDragOver={(e) => {
                  e.preventDefault()
                  setDocDragOver(true)
                }}
                onDragLeave={() => setDocDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault()
                  setDocDragOver(false)
                  void handleUploadDoc(Array.from(e.dataTransfer.files || []))
                }}
                className={`p-5 rounded-2xl border-2 border-dashed text-center cursor-pointer transition space-y-2 ${
                  docDragOver
                    ? 'border-pistache-600 bg-pistache-50/70'
                    : 'border-[#cbd8be] dark:border-forest-700 bg-[#fafcf8] dark:bg-forest-950/60 hover:border-pistache-500'
                }`}
              >
                <Upload className="w-6 h-6 text-pistache-600 mx-auto" />
                <div className="font-bold text-[#14291a] dark:text-white">
                  {uploadingDoc
                    ? 'Envoi et lecture OCR du document externe…'
                    : 'Attacher un document externe depuis votre ordinateur'}
                </div>
                <p className="text-[11px] text-[#5c7361]">
                  Glissez-déposez un fichier (PDF, PNG, JPG, XML, TXT) ou cliquez sur le bouton ci-dessous
                </p>
                <button
                  type="button"
                  disabled={uploadingDoc}
                  onClick={(e) => {
                    e.stopPropagation()
                    externalFileInputRef.current?.click()
                  }}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-bold cursor-pointer disabled:opacity-50"
                >
                  <Upload className="w-3.5 h-3.5" />
                  Choisir un fichier externe (PDF, image, XML…)
                </button>
                <input
                  ref={externalFileInputRef}
                  type="file"
                  multiple={!attachTargetEntry}
                  accept="application/pdf,image/*,.txt,.xml"
                  className="hidden"
                  onChange={(ev) => {
                    void handleUploadDoc(Array.from(ev.target.files || []))
                    ev.target.value = ''
                  }}
                />
              </div>

              {/* Block 2: Currently attached docs on the active draft piece */}
              {!attachTargetEntry && attachedDocs.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[#5c7361]">
                    Documents joints à cette pièce ({attachedDocs.length})
                  </div>
                  <div className="space-y-1.5">
                    {attachedDocs.map((d) => (
                      <div
                        key={d.id}
                        className="px-3 py-2 rounded-xl bg-pistache-50 dark:bg-pistache-500/10 border border-pistache-300 flex items-center justify-between gap-2"
                      >
                        <button
                          type="button"
                          onClick={() => setPreviewDoc(d)}
                          className="flex items-center gap-2 min-w-0 text-left font-semibold text-pistache-950 dark:text-pistache-200 hover:underline cursor-pointer"
                        >
                          <FolderOpen className="w-3.5 h-3.5 text-pistache-700 shrink-0" />
                          <span className="truncate">{d.filename}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => setAttachedDocs((prev) => prev.filter((x) => x.id !== d.id))}
                          title="Retirer de cette saisie"
                          className="p-1 rounded hover:bg-red-100 text-red-600 cursor-pointer shrink-0"
                        >
                          <X className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Block 3: Existing GED pieces */}
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-bold uppercase tracking-wider text-[#5c7361]">
                    Ou choisir une pièce déjà présente dans la GED ({gedTodo.length})
                  </span>
                </div>
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-[#7a8f7e] absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="search"
                    value={gedSearch}
                    onChange={(e) => setGedSearch(e.target.value)}
                    placeholder="Rechercher dans la GED (nom, tiers, n° facture)…"
                    className="w-full pl-8 pr-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div className="max-h-48 overflow-y-auto rounded-xl border border-[#e6ece0] dark:border-forest-800 divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {filteredGedTodo.length === 0 ? (
                    <div className="px-3 py-4 text-center text-[11px] text-[#7a8f7e]">
                      Aucune pièce GED en attente correspondante.
                    </div>
                  ) : (
                    filteredGedTodo.map((d) => (
                      <button
                        key={d.id}
                        type="button"
                        onClick={() => void pickGedDoc(d)}
                        className="w-full px-3 py-2 hover:bg-[#f5f8f1] dark:hover:bg-forest-800 flex items-center gap-2 text-left cursor-pointer"
                      >
                        <FileText className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
                        <div className="flex-1 min-w-0">
                          <div className="truncate font-semibold text-[#14291a] dark:text-white">{d.filename}</div>
                          {d.ocr_data?.supplier_name && (
                            <div className="text-[10px] text-[#5c7361] truncate">
                              {d.ocr_data.supplier_name}
                              {d.ocr_data.invoice_number ? ` · ${d.ocr_data.invoice_number}` : ''}
                            </div>
                          )}
                        </div>
                        {d.ocr_data?.amount_ttc ? (
                          <span className="num font-bold text-[11px] text-pistache-800 dark:text-pistache-300 shrink-0">
                            {fmtEur(d.ocr_data.amount_ttc)}
                          </span>
                        ) : null}
                      </button>
                    ))
                  )}
                </div>
              </div>
            </div>

            <div className="px-5 py-3 bg-[#fafcf8] dark:bg-forest-950 border-t border-[#e6ece0] dark:border-forest-800 flex justify-end">
              <button
                type="button"
                onClick={() => {
                  setDocPick(false)
                  setAttachTargetEntry(null)
                }}
                className="px-4 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer"
              >
                Fermer
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Inline GED Preview Overlay */}
      {previewDoc && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/50 p-6"
          onClick={() => setPreviewDoc(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-3xl bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] overflow-hidden shadow-2xl"
          >
            <div className="px-4 py-3 border-b border-[#eef3e8] flex items-center justify-between text-xs font-bold">
              <span>{previewDoc.filename}</span>
              <button type="button" onClick={() => setPreviewDoc(null)} className="cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <GedFilePreview
              url={api.getGedFileUrl(company.id, previewDoc.id)}
              filename={previewDoc.filename}
              mimeType={previewDoc.mime_type}
              className="w-full h-[70vh]"
            />
          </div>
        </div>
      )}
    </div>
  )
}
