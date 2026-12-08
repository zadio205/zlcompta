import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  X,
  Plus,
  Check,
  FileText,
  Upload,
  ChevronRight,
  ChevronDown,
  AlertCircle,
  Sparkles,
} from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Account, Company, FiscalYear, JournalEntry, SupplierOcrRule } from '../../types'

type TypeFacture = 'achat' | 'vente' | 'avoir_achat' | 'avoir_vente'

const TYPES: Record<
  TypeFacture,
  {
    label: string
    short: string
    partyType: 'FOURNISSEUR' | 'CLIENT'
    journal: string
    collectif: string
    tiersCredit: boolean
    tvaAccount: string
    pfx: RegExp
  }
> = {
  achat: {
    label: 'Facture fournisseur',
    short: 'Achat',
    partyType: 'FOURNISSEUR',
    journal: 'AC',
    collectif: '401000',
    tiersCredit: true,
    tvaAccount: '445660',
    pfx: /^[26]/,
  },
  vente: {
    label: 'Facture client',
    short: 'Vente',
    partyType: 'CLIENT',
    journal: 'VE',
    collectif: '411000',
    tiersCredit: false,
    tvaAccount: '445710',
    pfx: /^7/,
  },
  avoir_achat: {
    label: 'Avoir fournisseur',
    short: 'Avoir achat',
    partyType: 'FOURNISSEUR',
    journal: 'AC',
    collectif: '401000',
    tiersCredit: false,
    tvaAccount: '445660',
    pfx: /^[26]/,
  },
  avoir_vente: {
    label: 'Avoir client',
    short: 'Avoir vente',
    partyType: 'CLIENT',
    journal: 'VE',
    collectif: '411000',
    tiersCredit: true,
    tvaAccount: '445710',
    pfx: /^7/,
  },
}

interface LigneVentilation {
  k: string
  lib: string
  c: string
  taux: number
  ht: string
  tva: string
  ttc: string
  src: 'ttc' | 'ht'
  touched: boolean
  touchedCompte?: boolean
}

let lineSeq = 0
const newVentLine = (o: Partial<LigneVentilation> = {}): LigneVentilation => ({
  k: `v${++lineSeq}`,
  lib: '',
  c: '',
  taux: 20,
  ht: '',
  tva: '',
  ttc: '',
  src: 'ttc',
  touched: false,
  ...o,
})

const round2 = (v: number) => Math.round(v * 100) / 100
const pa = (s: string) => {
  const n = parseFloat(String(s || '').replace(/\s/g, '').replace(',', '.'))
  return Number.isFinite(n) ? round2(n) : 0
}
const fmtIn = (v: number) => (v ? v.toFixed(2) : '')
const addDays = (iso: string, days: number) => {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  d.setDate(d.getDate() + days)
  return d.toISOString().slice(0, 10)
}
const norm = (s: string) =>
  String(s || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
const codeFrom = (nom: string) =>
  String(nom || '')
    .toUpperCase()
    .normalize('NFD')
    .replace(/[^A-Z0-9]/g, '')
    .slice(0, 10)

const recalcVent = (l: LigneVentilation, field: keyof LigneVentilation, v: string | number): LigneVentilation => {
  const n = { ...l, [field]: v } as LigneVentilation
  const t = Number(n.taux) || 0
  if (field === 'ttc' || (field === 'taux' && l.src === 'ttc')) {
    if (n.ttc === '') return { ...n, ht: '', tva: '', src: 'ttc' }
    const ttc = pa(n.ttc)
    const ht = round2(ttc / (1 + t / 100))
    return { ...n, ht: fmtIn(ht), tva: fmtIn(round2(ttc - ht)), src: 'ttc' }
  }
  if (field === 'ht' || (field === 'taux' && l.src === 'ht')) {
    if (n.ht === '') return { ...n, tva: '', ttc: '', src: 'ht' }
    const ht = pa(n.ht)
    const tva = round2((ht * t) / 100)
    return { ...n, tva: fmtIn(tva), ttc: fmtIn(round2(ht + tva)), src: 'ht' }
  }
  if (field === 'tva') {
    return { ...n, ttc: fmtIn(round2(pa(n.ht) + pa(n.tva))) }
  }
  return n
}

interface Props {
  company: Company
  fy: FiscalYear
  accounts: Account[]
  entries: JournalEntry[]
  thirdParties: any[]
  gedDocs: any[]
  supplierRules: SupplierOcrRule[]
  initialDoc?: any | null
  onClose: () => void
  onLibre?: () => void
  onSaved: () => Promise<void> | void
}

const RATES = [20, 10, 5.5, 2.1, 0]

export const SaisieGuideeModal: React.FC<Props> = ({
  company,
  fy,
  accounts,
  entries,
  thirdParties,
  gedDocs,
  supplierRules,
  initialDoc = null,
  onClose,
  onLibre,
  onSaved,
}) => {
  const defaultDate = useMemo(() => {
    const today = new Date().toISOString().slice(0, 10)
    if (today >= fy.start_date && today <= fy.end_date) return today
    return fy.end_date
  }, [fy.start_date, fy.end_date])

  const [type, setType] = useState<TypeFacture>(
    initialDoc?.category?.toUpperCase() === 'VENTES' ? 'vente' : 'achat'
  )
  const T = TYPES[type]

  const [doc, setDoc] = useState<any | null>(initialDoc)
  const [tq, setTq] = useState('')
  const [tiersCode, setTiersCode] = useState('')
  const [tiersSiren, setTiersSiren] = useState('')
  const [newTiers, setNewTiers] = useState<{ code: string; nom: string } | null>(null)
  const [tOpen, setTOpen] = useState(false)
  const [numero, setNumero] = useState('')
  const [date, setDate] = useState(defaultDate)
  const [ech, setEch] = useState(addDays(defaultDate, 30))
  const [echTouched, setEchTouched] = useState(false)
  const [total, setTotal] = useState('')
  const [lines, setLines] = useState<LigneVentilation[]>(() => [newVentLine({ c: '607000', taux: 20 })])
  const [memo, setMemo] = useState(true)
  const [tried, setTried] = useState(false)
  const [busy, setBusy] = useState('')
  const [errMsg, setErrMsg] = useState('')
  const [showEcr, setShowEcr] = useState(false)
  const [dragOver, setDragOver] = useState(false)
  const tRef = useRef<HTMLInputElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const planMap = useMemo(() => new Map(accounts.map((a) => [a.number, a.label])), [accounts])
  const filteredAccounts = useMemo(
    () => accounts.filter((a) => T.pfx.test(a.number) && !a.number.startsWith('79')),
    [accounts, T.pfx]
  )

  const queue = useMemo(
    () =>
      gedDocs.filter(
        (d) =>
          d.id !== doc?.id &&
          !d.linked_entry_id &&
          d.status !== 'COMPTABILISE' &&
          d.status !== 'RATTACHEE' &&
          d.status !== 'ARCHIVEE'
      ),
    [gedDocs, doc?.id]
  )

  const findImputation = (code: string, nom: string, siren: string, ty: TypeFacture = type) => {
    const TT = TYPES[ty]
    if (siren) {
      const rule = supplierRules.find((r) => r.siren === siren)
      if (rule) {
        return { compte: rule.default_account_num, taux: rule.default_tva_rate, src: 'règle SIREN mémorisée' }
      }
    }
    for (const e of entries) {
      if (e.lines.some((l) => (l.comp_aux_num || '').toUpperCase() === code.toUpperCase())) {
        const g = e.lines.find((l) => TT.pfx.test(l.account_num))
        if (g) {
          return { compte: g.account_num, taux: g.tva_rate ?? 20, src: `historique (${e.piece_ref})` }
        }
      }
    }
    const low = nom.toLowerCase()
    if (TT.partyType === 'FOURNISSEUR') {
      if (low.includes('ovh') || low.includes('cloud') || low.includes('telecom')) return { compte: '626000', taux: 20, src: 'suggestion' }
      if (low.includes('edf') || low.includes('energie')) return { compte: '606100', taux: 20, src: 'suggestion' }
      if (low.includes('loyer') || low.includes('sci')) return { compte: '613200', taux: 20, src: 'suggestion' }
      if (low.includes('avocat') || low.includes('conseil') || low.includes('audit')) return { compte: '622600', taux: 20, src: 'suggestion' }
      return { compte: '607000', taux: 20, src: 'suggestion' }
    }
    return { compte: '706000', taux: 20, src: 'suggestion' }
  }

  const applyTiers = (code: string, nom: string, siren = '', termsDays = 30) => {
    const im = findImputation(code, nom, siren)
    setLines((ls) =>
      ls.map((l, i) => (i === 0 && !l.touchedCompte ? recalcVent({ ...l, c: im.compte }, 'taux', im.taux) : l))
    )
    if (!echTouched) setEch(addDays(date, termsDays))
  }

  const pickTiers = (tp: any) => {
    setTiersCode(tp.code_aux)
    setTq(tp.name)
    setTiersSiren(tp.siren || '')
    setNewTiers(null)
    setTOpen(false)
    applyTiers(tp.code_aux, tp.name, tp.siren || '', tp.payment_terms_days || 30)
  }

  const createInlineTiers = (nom: string) => {
    const prefix = T.partyType === 'CLIENT' ? 'C-' : 'F-'
    const base = `${prefix}${codeFrom(nom) || 'TIERS'}`
    let code = base
    let n = 2
    while (thirdParties.some((t) => t.code_aux.toUpperCase() === code.toUpperCase())) {
      code = `${base.slice(0, 10)}${n++}`
    }
    setTiersCode(code)
    setNewTiers({ code, nom: nom.trim() })
    setTq(nom.trim())
    setTOpen(false)
    applyTiers(code, nom.trim(), tiersSiren)
  }

  const applyDocOcr = (d0: any | null) => {
    if (!d0) return
    const o = d0.ocr_data || {}
    if (o.invoice_number) setNumero(String(o.invoice_number).slice(0, 40))
    if (o.issue_date && o.issue_date >= fy.start_date && o.issue_date <= fy.end_date) {
      setDate(o.issue_date)
      if (!echTouched) setEch(addDays(o.issue_date, 30))
    }
    if (o.siren) setTiersSiren(String(o.siren))
    if (o.supplier_name || o.siren) {
      const known = thirdParties.find(
        (t) =>
          (o.siren && t.siren === o.siren) ||
          (o.supplier_name && norm(t.name) === norm(o.supplier_name))
      )
      if (known) {
        pickTiers(known)
      } else {
        const nom = o.supplier_name || `Fournisseur ${o.siren}`
        setTq(nom)
        createInlineTiers(nom)
      }
    }
    const acc = o.suggested_account || (type === 'vente' ? '706000' : '607000')
    const rate = o.tva_rate !== undefined && o.tva_rate !== null ? Number(o.tva_rate) : 20
    if (o.amount_ttc) {
      const ttcStr = fmtIn(Number(o.amount_ttc))
      setTotal(ttcStr)
      setLines([recalcVent(newVentLine({ c: acc, taux: rate }), 'ttc', ttcStr)])
    } else {
      setLines([newVentLine({ c: acc, taux: rate })])
    }
  }

  useEffect(() => {
    if (initialDoc) applyDocOcr(initialDoc)
    else setTimeout(() => tRef.current?.focus(), 40)
  }, [])

  const tSug = useMemo(() => {
    const n = norm(tq)
    return thirdParties
      .filter(
        (t) =>
          t.party_type === T.partyType &&
          (!n || norm(t.name).includes(n) || norm(t.code_aux).includes(n) || (t.siren || '').includes(n))
      )
      .slice(0, 8)
  }, [tq, thirdParties, T.partyType])

  const setTotalSync = (v: string) => {
    setTotal(v)
    setLines((ls) => (ls.length === 1 && !ls[0].touched ? [recalcVent(ls[0], 'ttc', v)] : ls))
  }

  const setLine = (i: number, field: keyof LigneVentilation, v: string | number) => {
    setLines((ls) =>
      ls.map((l, j) =>
        j === i
          ? {
              ...recalcVent(l, field, v),
              touched: l.touched || ['ht', 'ttc', 'tva'].includes(field),
              touchedCompte: l.touchedCompte || field === 'c',
            }
          : l
      )
    )
  }

  const sum = useMemo(
    () =>
      lines.reduce(
        (s, l) => ({
          ht: round2(s.ht + pa(l.ht)),
          tva: round2(s.tva + pa(l.tva)),
          ttc: round2(s.ttc + pa(l.ttc)),
        }),
        { ht: 0, tva: 0, ttc: 0 }
      ),
    [lines]
  )
  const ttc = pa(total)
  const reste = round2(ttc - sum.ttc)

  const nomTiers = thirdParties.find((t) => t.code_aux === tiersCode)?.name || newTiers?.nom || tq.trim()
  const libelle = `${type.startsWith('avoir') ? 'Avoir' : 'Facture'} ${nomTiers}${
    numero.trim() ? ` n° ${numero.trim()}` : ''
  }`
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 200)

  // Build generated accounting entry lines
  const generatedLines = useMemo(() => {
    const out: Array<{
      account_num: string
      comp_aux_num?: string
      comp_aux_lib?: string
      line_label: string
      debit: number
      credit: number
      tva_rate?: number
    }> = []
    const side = (v: number, credit: boolean) => (credit ? { debit: 0, credit: v } : { debit: v, credit: 0 })
    if (sum.ttc > 0) {
      out.push({
        account_num: T.collectif,
        comp_aux_num: tiersCode || '',
        comp_aux_lib: nomTiers,
        line_label: libelle,
        ...side(sum.ttc, T.tiersCredit),
      })
    }
    const byTva = new Map<string, number>()
    for (const l of lines) {
      const c = l.c.trim()
      const htVal = pa(l.ht)
      const tvaVal = pa(l.tva)
      if (htVal > 0 && c) {
        out.push({
          account_num: c,
          line_label: l.lib.trim() || libelle,
          ...side(htVal, !T.tiersCredit),
          tva_rate: l.taux,
        })
      }
      if (tvaVal > 0) {
        const tvaAcc = T.partyType === 'FOURNISSEUR' && c.startsWith('2') ? '445620' : T.tvaAccount
        byTva.set(tvaAcc, round2((byTva.get(tvaAcc) || 0) + tvaVal))
      }
    }
    for (const [acc, amt] of byTva.entries()) {
      out.push({
        account_num: acc,
        line_label: `TVA — ${libelle}`,
        ...side(amt, !T.tiersCredit),
      })
    }
    return out
  }, [lines, sum.ttc, T, tiersCode, nomTiers, libelle])

  const errors: string[] = []
  if (!nomTiers) errors.push(`Choisissez ou créez un ${T.partyType === 'FOURNISSEUR' ? 'fournisseur' : 'client'}.`)
  if (!ttc || ttc <= 0) errors.push('Saisissez le montant TTC de la facture.')
  if (ttc > 0 && Math.abs(reste) > 0.01) {
    errors.push(`Ventilation incomplète : ${fmtEur(Math.abs(reste))} ${reste > 0 ? 'restent à ventiler' : 'ventilés en trop'}.`)
  }
  lines.forEach((l, i) => {
    if ((pa(l.ht) || pa(l.tva)) && !/^\d{6,10}$/.test(l.c.trim())) {
      errors.push(`Ligne ${i + 1} : numéro de compte PCG invalide (6 chiffres min).`)
    }
    if (l.c.trim().startsWith('79')) {
      errors.push(`Ligne ${i + 1} : compte 79x interdit en PCG 2025 (ANC 2022-06).`)
    }
  })

  const handleUploadFile = async (files: File[]) => {
    if (!files.length) return
    setBusy('Lecture OCR de la pièce…')
    setErrMsg('')
    try {
      const cat = T.partyType === 'CLIENT' ? 'VENTES' : 'ACHATS'
      const uploaded = await api.uploadGed(company.id, fy.id, 'ANNUEL', cat, files[0])
      setDoc(uploaded)
      applyDocOcr(uploaded)
      await onSaved()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors du dépôt de la pièce.')
    } finally {
      setBusy('')
    }
  }

  const resetForm = () => {
    setTiersCode('')
    setTq('')
    setTiersSiren('')
    setNewTiers(null)
    setNumero('')
    setTotal('')
    setTried(false)
    setEchTouched(false)
    setErrMsg('')
    setLines([newVentLine({ c: T.partyType === 'CLIENT' ? '706000' : '607000', taux: 20 })])
  }

  const handleSave = async (validateNow: boolean, openNext = false) => {
    setTried(true)
    setErrMsg('')
    if (errors.length > 0 || busy) return
    setBusy('Enregistrement…')
    try {
      if (newTiers) {
        await api.createThirdParty(company.id, {
          party_type: T.partyType,
          code_aux: newTiers.code,
          name: newTiers.nom,
          siren: tiersSiren,
        })
      }

      const pieceRefVal = numero.trim() || `${T.journal}-${Date.now().toString().slice(-4)}`
      const created = await api.createEntry(company.id, {
        fiscal_year_id: fy.id,
        journal_code: T.journal,
        ecriture_date: date,
        piece_ref: pieceRefVal,
        piece_date: date,
        label: libelle,
        validate_immediately: validateNow,
        source: doc ? 'OCR_GUIDEE' : 'SAISIE_GUIDEE',
        lines: generatedLines,
      })

      if (doc) {
        await api.attachGedDoc(company.id, doc.id, created.id)
      }

      if (memo && tiersSiren && tiersSiren.replace(/\D/g, '').length === 9 && lines[0]?.c.trim()) {
        try {
          await api.upsertSupplierOcrRule(company.id, {
            siren: tiersSiren,
            supplier_name: nomTiers,
            default_account_num: lines[0].c.trim(),
            default_journal_code: T.journal,
            default_tva_rate: lines[0].taux,
          })
        } catch {
          // Non-bloquant
        }
      }

      await onSaved()
      if (openNext && queue.length > 0) {
        const nextDoc = queue[0]
        resetForm()
        setDoc(nextDoc)
        setTimeout(() => applyDocOcr(nextDoc), 0)
        return
      }
      onClose()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la comptabilisation.')
    } finally {
      setBusy('')
    }
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault()
        void handleSave(true, false)
      }
      if (e.key === 'Escape' && !tOpen) {
        e.preventDefault()
        onClose()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  const lab = T.partyType === 'FOURNISSEUR' ? 'Fournisseur' : 'Client'
  const impInfo = tiersCode ? findImputation(tiersCode, nomTiers, tiersSiren) : null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 backdrop-blur-xs p-3">
      <div className="w-full max-w-[1320px] h-[90vh] bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl flex flex-col overflow-hidden">
        {/* Header */}
        <header className="px-5 py-3.5 bg-[#fafcf8] dark:bg-forest-950 border-b border-[#e6ece0] dark:border-forest-800 flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="text-[11px] text-[#5c7361] font-semibold">
              {company.name} • Exercice {fy.label}
            </div>
            <h2 className="text-base font-bold text-[#14291a] dark:text-white">{T.label}</h2>
          </div>

          <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-xs">
            {(Object.keys(TYPES) as TypeFacture[]).map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => {
                  setType(k)
                  setTiersCode('')
                  setTq('')
                  setNewTiers(null)
                  setLines([newVentLine({ c: TYPES[k].partyType === 'CLIENT' ? '706000' : '607000', taux: 20 })])
                }}
                className={`px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                  type === k
                    ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                    : 'text-[#5c7361]'
                }`}
              >
                {TYPES[k].short}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2">
            {onLibre && (
              <button
                type="button"
                onClick={onLibre}
                className="px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 text-xs font-semibold text-[#445949] dark:text-slate-200 hover:bg-[#f5f8f1] cursor-pointer"
              >
                Saisie libre
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-xl hover:bg-black/5 text-[#5c7361] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </header>

        {/* Split Body: Left = Document Viewer / Dropzone, Right = 4-Step Guided Form */}
        <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
          {/* LEFT: Document Preview & Queue */}
          <section className="lg:col-span-5 border-r border-[#e6ece0] dark:border-forest-800 bg-[#f7faf3] dark:bg-forest-950/60 flex flex-col overflow-hidden">
            {doc ? (
              <>
                <div className="px-4 py-2.5 bg-white dark:bg-forest-900 border-b border-[#e6ece0] dark:border-forest-800 flex items-center gap-2 text-xs">
                  <FileText className="w-4 h-4 text-pistache-600 shrink-0" />
                  <strong className="truncate flex-1" title={doc.filename}>
                    {doc.filename}
                  </strong>
                  {doc.ocr_data?.amount_ttc ? (
                    <span className="px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-900 text-[10px] font-bold num shrink-0">
                      Lue · {fmtEur(doc.ocr_data.amount_ttc)}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => setDoc(null)}
                    className="px-2 py-1 rounded-lg hover:bg-[#eef3e8] text-[11px] font-semibold text-[#5c7361] cursor-pointer"
                  >
                    Changer
                  </button>
                </div>
                <div className="flex-1 p-3 overflow-hidden">
                  <iframe
                    src={api.getGedFileUrl(company.id, doc.id)}
                    title={doc.filename}
                    className="w-full h-full rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white"
                  />
                </div>
              </>
            ) : (
              <div className="flex-1 p-5 overflow-y-auto space-y-4">
                <div
                  onClick={() => fileRef.current?.click()}
                  onDragOver={(e) => {
                    e.preventDefault()
                    setDragOver(true)
                  }}
                  onDragLeave={() => setDragOver(false)}
                  onDrop={(e) => {
                    e.preventDefault()
                    setDragOver(false)
                    void handleUploadFile(Array.from(e.dataTransfer.files))
                  }}
                  className={`p-8 rounded-2xl border-2 border-dashed text-center cursor-pointer transition ${
                    dragOver
                      ? 'border-pistache-600 bg-pistache-50/70'
                      : 'border-[#cbd8be] dark:border-forest-700 bg-white dark:bg-forest-900 hover:border-pistache-500'
                  }`}
                >
                  <Upload className="w-7 h-7 text-pistache-600 mx-auto mb-2" />
                  <div className="text-xs font-bold text-[#14291a] dark:text-white">
                    {busy || 'Déposez la facture (PDF, image ou texte) : OCR auto & pré-remplissage'}
                  </div>
                  <p className="text-[11px] text-[#5c7361] mt-1">ou cliquez pour parcourir vos fichiers</p>
                  <input
                    ref={fileRef}
                    type="file"
                    accept="application/pdf,image/*,.txt,.xml"
                    className="hidden"
                    onChange={(e) => {
                      void handleUploadFile(Array.from(e.target.files || []))
                      e.target.value = ''
                    }}
                  />
                </div>

                {queue.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-[11px] font-bold uppercase tracking-wider text-[#5c7361]">
                      Pièces à traiter dans la GED ({queue.length})
                    </div>
                    <div className="space-y-1.5">
                      {queue.slice(0, 10).map((x) => (
                        <button
                          key={x.id}
                          type="button"
                          onClick={() => {
                            setDoc(x)
                            applyDocOcr(x)
                          }}
                          className="w-full p-2.5 rounded-xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 hover:border-pistache-400 flex items-center gap-2 text-xs text-left cursor-pointer"
                        >
                          <FileText className="w-4 h-4 text-pistache-600 shrink-0" />
                          <span className="truncate flex-1 font-semibold">{x.filename}</span>
                          {x.ocr_data?.amount_ttc ? (
                            <span className="num font-bold text-pistache-800 dark:text-pistache-300">
                              {fmtEur(x.ocr_data.amount_ttc)}
                            </span>
                          ) : null}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>

          {/* RIGHT: 4-Step Guided Form */}
          <section className="lg:col-span-7 overflow-y-auto p-5 space-y-5 text-xs">
            {errMsg && (
              <div className="p-3 rounded-xl bg-red-50 border border-red-300 text-red-800 font-semibold flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{errMsg}</span>
              </div>
            )}

            {/* Step 1: Tiers */}
            <div className="space-y-2.5">
              <div className="flex items-center gap-2">
                <span className="w-5 h-5 rounded-full bg-[#14291a] text-pistache-300 font-bold flex items-center justify-center text-[11px]">
                  1
                </span>
                <h3 className="text-sm font-bold text-[#14291a] dark:text-white">{lab}</h3>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                <div className="md:col-span-2 relative">
                  <input
                    ref={tRef}
                    value={tq}
                    placeholder={`Rechercher ou créer un ${lab.toLowerCase()}…`}
                    onFocus={() => setTOpen(true)}
                    onBlur={() => setTimeout(() => setTOpen(false), 160)}
                    onChange={(e) => {
                      setTq(e.target.value)
                      setTiersCode('')
                      setNewTiers(null)
                      setTOpen(true)
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault()
                        if (tSug[0]) pickTiers(tSug[0])
                        else if (tq.trim()) createInlineTiers(tq)
                      }
                    }}
                    className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                  />
                  {tOpen && (tSug.length > 0 || tq.trim()) && (
                    <div className="absolute left-0 right-0 top-full mt-1 z-20 bg-white dark:bg-forest-900 rounded-xl border border-[#dce6d2] dark:border-forest-700 shadow-xl overflow-hidden">
                      {tSug.map((tp) => (
                        <button
                          key={tp.id}
                          type="button"
                          onMouseDown={(e) => {
                            e.preventDefault()
                            pickTiers(tp)
                          }}
                          className="w-full px-3 py-2 text-left hover:bg-pistache-50 dark:hover:bg-forest-800 flex items-center justify-between gap-2 cursor-pointer"
                        >
                          <span className="font-semibold">{tp.name}</span>
                          <span className="num text-[11px] text-[#5c7361]">{tp.code_aux}</span>
                        </button>
                      ))}
                      {tq.trim() && !tSug.some((t) => norm(t.name) === norm(tq)) && (
                        <button
                          type="button"
                          onMouseDown={(e) => {
                            e.preventDefault()
                            createInlineTiers(tq)
                          }}
                          className="w-full px-3 py-2 text-left bg-pistache-50/70 hover:bg-pistache-100 text-pistache-900 font-bold flex items-center gap-1.5 cursor-pointer"
                        >
                          <Plus className="w-3.5 h-3.5" /> Créer le {lab.toLowerCase()} « {tq.trim()} »
                        </button>
                      )}
                    </div>
                  )}
                </div>
                <input
                  value={tiersSiren}
                  onChange={(e) => setTiersSiren(e.target.value)}
                  placeholder="SIREN (9 ch. pour mémoire)"
                  className="num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>

              {tiersCode && (
                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-900 font-bold num">
                    {newTiers ? `Nouveau ${lab.toLowerCase()} • ${tiersCode}` : `${tiersCode} • collectif ${T.collectif.slice(0, 3)}`}
                  </span>
                  {impInfo && (
                    <span className="text-[#5c7361] inline-flex items-center gap-1">
                      <Sparkles className="w-3 h-3 text-pistache-600" />
                      Imputation ({impInfo.src}) : <strong className="num">{impInfo.compte}</strong> • TVA {impInfo.taux} %
                    </span>
                  )}
                </div>
              )}
            </div>

            {/* Step 2: Facture / Avoir */}
            <div className="space-y-2.5 pt-3 border-t border-[#eef3e8] dark:border-forest-800">
              <div className="flex items-center gap-2">
                <span className="w-5 h-5 rounded-full bg-[#14291a] text-pistache-300 font-bold flex items-center justify-center text-[11px]">
                  2
                </span>
                <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                  {type.startsWith('avoir') ? 'Avoir' : 'Facture'}
                </h3>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">N° de facture</label>
                  <input
                    value={numero}
                    onChange={(e) => setNumero(e.target.value)}
                    placeholder="FA-2025-104"
                    className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date</label>
                  <input
                    type="date"
                    value={date}
                    onChange={(e) => {
                      setDate(e.target.value)
                      if (!echTouched && e.target.value) setEch(addDays(e.target.value, 30))
                    }}
                    className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Échéance</label>
                  <input
                    type="date"
                    value={ech}
                    onChange={(e) => {
                      setEch(e.target.value)
                      setEchTouched(true)
                    }}
                    className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Montant TTC (€)</label>
                  <input
                    inputMode="decimal"
                    value={total}
                    onChange={(e) => setTotalSync(e.target.value)}
                    placeholder="0,00"
                    className="w-full num text-right font-extrabold text-sm px-2.5 py-1.5 rounded-xl border-2 border-pistache-400 bg-pistache-50/40 dark:bg-forest-950"
                  />
                </div>
              </div>
            </div>

            {/* Step 3: Multi-Line HT / TVA / TTC Ventilation */}
            <div className="space-y-2.5 pt-3 border-t border-[#eef3e8] dark:border-forest-800">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="w-5 h-5 rounded-full bg-[#14291a] text-pistache-300 font-bold flex items-center justify-center text-[11px]">
                    3
                  </span>
                  <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Ventilation HT / TVA</h3>
                </div>
                <span
                  className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold num ${
                    ttc > 0 && Math.abs(reste) <= 0.01
                      ? 'bg-pistache-100 text-pistache-900'
                      : Math.abs(reste) > 0.01
                        ? 'bg-red-100 text-red-800'
                        : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {!ttc
                    ? 'Saisissez le TTC'
                    : Math.abs(reste) <= 0.01
                      ? 'Ventilée ✓'
                      : `${reste > 0 ? 'Reste' : 'Excédent'} : ${fmtEur(Math.abs(reste))}`}
                </span>
              </div>

              <datalist id="guidee-acc-list">
                {filteredAccounts.map((a) => (
                  <option key={a.id} value={a.number}>
                    {a.number} — {a.label}
                  </option>
                ))}
              </datalist>

              <div className="rounded-xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                    <tr>
                      <th className="px-2 py-2 text-left w-28">Compte</th>
                      <th className="px-2 py-2 text-left">Libellé</th>
                      <th className="px-2 py-2 text-left w-20">TVA</th>
                      <th className="px-2 py-2 text-right w-24">HT</th>
                      <th className="px-2 py-2 text-right w-20">TVA €</th>
                      <th className="px-2 py-2 text-right w-24">TTC</th>
                      <th className="w-8" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {lines.map((l, i) => (
                      <tr key={l.k}>
                        <td className="p-1.5">
                          <input
                            list="guidee-acc-list"
                            value={l.c}
                            onChange={(e) => setLine(i, 'c', e.target.value.trim())}
                            placeholder={T.partyType === 'CLIENT' ? '706000' : '607000'}
                            className="w-full num font-bold px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                          />
                          <div className="text-[9px] text-[#7a8f7e] truncate mt-0.5">
                            {planMap.get(l.c.trim()) || ''}
                          </div>
                        </td>
                        <td className="p-1.5">
                          <input
                            value={l.lib}
                            onChange={(e) => setLine(i, 'lib', e.target.value)}
                            placeholder={libelle || 'Libellé'}
                            className="w-full px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                          />
                        </td>
                        <td className="p-1.5">
                          <select
                            value={l.taux}
                            onChange={(e) => setLine(i, 'taux', parseFloat(e.target.value))}
                            className="w-full num px-1.5 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                          >
                            {RATES.map((r) => (
                              <option key={r} value={r}>
                                {r} %
                              </option>
                            ))}
                          </select>
                        </td>
                        <td className="p-1.5">
                          <input
                            inputMode="decimal"
                            value={l.ht}
                            onChange={(e) => setLine(i, 'ht', e.target.value)}
                            className="w-full num text-right px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                          />
                        </td>
                        <td className="p-1.5">
                          <input
                            inputMode="decimal"
                            value={l.tva}
                            disabled={!l.taux}
                            onChange={(e) => setLine(i, 'tva', e.target.value)}
                            className="w-full num text-right px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 disabled:opacity-40"
                          />
                        </td>
                        <td className="p-1.5">
                          <input
                            inputMode="decimal"
                            value={l.ttc}
                            onChange={(e) => setLine(i, 'ttc', e.target.value)}
                            className="w-full num text-right font-bold px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                          />
                        </td>
                        <td className="p-1 text-center">
                          {lines.length > 1 && (
                            <button
                              type="button"
                              onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}
                              className="p-1 text-red-500 hover:bg-red-50 rounded cursor-pointer"
                            >
                              <X className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot className="bg-[#f4f8ee] dark:bg-forest-800/80 font-bold border-t border-[#dce6d2] dark:border-forest-700">
                    <tr>
                      <td colSpan={3} className="px-2 py-2 text-[#5c7361]">
                        Total ventilé
                      </td>
                      <td className="px-2 py-2 text-right num">{fmtEur(sum.ht)}</td>
                      <td className="px-2 py-2 text-right num">{fmtEur(sum.tva)}</td>
                      <td className="px-2 py-2 text-right num text-[#14291a] dark:text-pistache-300">
                        {fmtEur(sum.ttc)}
                      </td>
                      <td />
                    </tr>
                  </tfoot>
                </table>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      setLines((ls) => [
                        ...ls,
                        newVentLine({ c: ls[ls.length - 1]?.c || '', taux: ls[ls.length - 1]?.taux ?? 20, touched: true }),
                      ])
                    }
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white dark:bg-forest-900 font-semibold hover:bg-[#f5f8f1] cursor-pointer"
                  >
                    <Plus className="w-3.5 h-3.5" /> Ajouter une ligne
                  </button>
                  {ttc > 0 && Math.abs(reste) > 0.01 && (
                    <button
                      type="button"
                      onClick={() =>
                        setLines((ls) => {
                          const lastIdx = ls.length - 1
                          return ls.map((l, idx) =>
                            idx === lastIdx
                              ? { ...recalcVent(l, 'ttc', fmtIn(round2(pa(l.ttc) + reste))), touched: true }
                              : l
                          )
                        })
                      }
                      className="px-2.5 py-1.5 rounded-lg bg-amber-100 text-amber-950 font-semibold cursor-pointer"
                    >
                      Ventiler le reste ({fmtEur(reste)})
                    </button>
                  )}
                </div>

                {tiersSiren && (
                  <label className="inline-flex items-center gap-1.5 text-[11px] text-[#445949] dark:text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={memo}
                      onChange={(e) => setMemo(e.target.checked)}
                      className="accent-pistache-600 rounded"
                    />
                    Mémoriser <strong className="num">{lines[0]?.c || 'compte'}</strong> • TVA {lines[0]?.taux ?? 20}% pour SIREN{' '}
                    <span className="num">{tiersSiren}</span>
                  </label>
                )}
              </div>
            </div>

            {/* Step 4: Collapsible Generated Entry Preview */}
            <div className="pt-3 border-t border-[#eef3e8] dark:border-forest-800">
              <button
                type="button"
                onClick={() => setShowEcr((v) => !v)}
                className="inline-flex items-center gap-1.5 font-bold text-[#14291a] dark:text-pistache-300 cursor-pointer"
              >
                {showEcr ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                Aperçu de l’écriture générée • Journal {T.journal} ({generatedLines.length} lignes)
              </button>
              {showEcr && (
                <div className="mt-2 rounded-xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
                  <table className="w-full text-[11px]">
                    <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                      <tr>
                        <th className="px-2.5 py-1.5 text-left">Compte</th>
                        <th className="px-2.5 py-1.5 text-left">Libellé</th>
                        <th className="px-2.5 py-1.5 text-right">Débit</th>
                        <th className="px-2.5 py-1.5 text-right">Crédit</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                      {generatedLines.map((gl, idx) => (
                        <tr key={idx}>
                          <td className="px-2.5 py-1.5 num font-bold">
                            {gl.account_num}
                            {gl.comp_aux_num ? ` · ${gl.comp_aux_num}` : ''}
                          </td>
                          <td className="px-2.5 py-1.5">{gl.line_label}</td>
                          <td className="px-2.5 py-1.5 text-right num">{gl.debit ? fmtEur(gl.debit) : ''}</td>
                          <td className="px-2.5 py-1.5 text-right num">{gl.credit ? fmtEur(gl.credit) : ''}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>
        </div>

        {/* Footer */}
        <footer className="px-5 py-3 bg-[#fafcf8] dark:bg-forest-950 border-t border-[#e6ece0] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="text-[11px]">
            {busy ? (
              <span className="text-[#5c7361] font-semibold">{busy}</span>
            ) : tried && errors.length > 0 ? (
              <span className="text-red-700 font-bold">
                {errors[0]} {errors.length > 1 ? `(+${errors.length - 1})` : ''}
              </span>
            ) : (
              <span className="text-[#5c7361]">Ctrl + Entrée : valider • Échap : fermer</span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 font-semibold text-[#5c7361] cursor-pointer"
            >
              Annuler
            </button>
            {queue.length > 0 && (
              <button
                type="button"
                disabled={Boolean(busy)}
                onClick={() => void handleSave(true, true)}
                className="inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-pistache-400 bg-pistache-50 text-pistache-900 font-bold cursor-pointer hover:bg-pistache-100 disabled:opacity-40"
              >
                Valider et pièce suivante <ChevronRight className="w-3.5 h-3.5" />
              </button>
            )}
            <button
              type="button"
              disabled={Boolean(busy)}
              onClick={() => void handleSave(false, false)}
              className="px-3.5 py-2 rounded-xl border border-[#14291a] dark:border-pistache-400 text-[#14291a] dark:text-pistache-300 font-bold cursor-pointer hover:bg-[#f5f8f1] disabled:opacity-40"
            >
              Enregistrer en brouillard
            </button>
            <button
              type="button"
              disabled={Boolean(busy)}
              onClick={() => void handleSave(true, false)}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95 disabled:opacity-40"
            >
              <Check className="w-3.5 h-3.5" />
              Valider & Sceller PAF
            </button>
          </div>
        </footer>
      </div>
    </div>
  )
}
