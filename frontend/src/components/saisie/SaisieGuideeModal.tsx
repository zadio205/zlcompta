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
  AlertTriangle,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Account, Company, FiscalYear, SupplierOcrRule, UsualAccounts } from '../../types'
import { FRENCH_TVA_RATES, formatTvaRate } from '../../utils/tvaRates'
import { GedFilePreview } from '../GedFilePreview'
import { mayValidate } from '../../utils/rights'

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
  usual: UsualAccounts
  thirdParties: any[]
  gedDocs: any[]
  supplierRules: SupplierOcrRule[]
  initialDoc?: any | null
  onClose: () => void
  onLibre?: () => void
  onSaved: () => Promise<void> | void
}

export const SaisieGuideeModal: React.FC<Props> = ({
  company,
  fy,
  accounts,
  usual,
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
  const [date, setDate] = useState(initialDoc ? '' : defaultDate)
  const [ech, setEch] = useState(initialDoc ? '' : addDays(defaultDate, 30))
  const [echTouched, setEchTouched] = useState(false)
  const [total, setTotal] = useState('')
  const [lines, setLines] = useState<LigneVentilation[]>(() => [newVentLine({ c: '607000', taux: 20 })])
  const [memo, setMemo] = useState(true)
  const [tried, setTried] = useState(false)
  const [busy, setBusy] = useState('')
  const [errMsg, setErrMsg] = useState('')
  const [showEcr, setShowEcr] = useState(false)
  const [ocrAutofilled, setOcrAutofilled] = useState('') // ce que la lecture a rempli
  const [dragOver, setDragOver] = useState(false)
  const tRef = useRef<HTMLInputElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const planMap = useMemo(() => new Map(accounts.map((a) => [a.number, a.label])), [accounts])
  const filteredAccounts = useMemo(
    () => accounts.filter((a) => T.pfx.test(a.number) && !a.number.startsWith('79')),
    [accounts, T.pfx]
  )

  const orderedPendingDocs = useMemo(
    () =>
      gedDocs.filter(
        (d) =>
          !d.linked_entry_id &&
          d.status !== 'COMPTABILISE' &&
          d.status !== 'RATTACHEE' &&
          d.status !== 'ARCHIVEE'
      ),
    [gedDocs]
  )

  const queue = useMemo(
    () => orderedPendingDocs.filter((d) => d.id !== doc?.id),
    [orderedPendingDocs, doc?.id]
  )

  const nextPendingDoc = useMemo(() => {
    if (!queue.length) return null
    if (!doc) return queue[0]
    const idx = orderedPendingDocs.findIndex((d) => d.id === doc.id)
    if (idx >= 0) {
      for (let offset = 1; offset < orderedPendingDocs.length; offset += 1) {
        const cand = orderedPendingDocs[(idx + offset) % orderedPendingDocs.length]
        if (cand && cand.id !== doc.id) return cand
      }
    }
    return queue[0]
  }, [orderedPendingDocs, queue, doc])

  const findImputation = (code: string, nom: string, siren: string, ty: TypeFacture = type) => {
    const TT = TYPES[ty]
    if (siren) {
      const rule = supplierRules.find((r) => r.siren === siren)
      if (rule) {
        return { compte: rule.default_account_num, taux: rule.default_tva_rate, src: 'règle SIREN mémorisée' }
      }
    }
    const known = usual[code.toUpperCase()]?.find((u) => TT.pfx.test(u.account_num))
    if (known) return { compte: known.account_num, taux: known.tva_rate ?? 20, src: `historique (${known.piece_ref})` }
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

  const applyDocOcr = (d0: any | null, forceEch = false) => {
    if (!d0) return
    // Pièce non lue : les anciennes versions gardaient un fournisseur tiré du nom du fichier et un numéro inventé
    const unread = d0.ocr_data?.ocr_engine === 'none' && !Number(d0.ocr_data.amount_ttc || 0)
    const o = unread ? {} : d0.ocr_data || {}
    const isSaleDoc =
      String(o.detected_direction || '').toUpperCase() === 'VENTE' ||
      String(o.suggested_journal || '').toUpperCase() === 'VE' ||
      String(d0.category || '').toUpperCase() === 'VENTES'
    const nextType: TypeFacture = isSaleDoc
      ? o.is_credit_note
        ? 'avoir_vente'
        : 'vente'
      : o.is_credit_note
      ? 'avoir_achat'
      : 'achat'
    const targetT = TYPES[nextType]
    setType(nextType)

    if (o.invoice_number && String(o.invoice_number).trim().toUpperCase() !== 'FACTURE') {
      setNumero(String(o.invoice_number).trim().slice(0, 40))
    } else {
      setNumero('')
    }
    // date non lue : le champ reste vide, à saisir d'après la pièce
    const effectiveDate = !o.issue_date
      ? ''
      : o.issue_date >= fy.start_date && o.issue_date <= fy.end_date
      ? o.issue_date
      : defaultDate
    setDate(effectiveDate)
    let resolvedTerms = 30

    if (o.siren) {
      setTiersSiren(String(o.siren))
    } else {
      setTiersSiren('')
    }
    let matchedCode = ''
    let matchedName = ''
    if (o.supplier_name || o.siren) {
      const known = thirdParties.find(
        (t) =>
          t.party_type === targetT.partyType &&
          ((o.siren && t.siren === o.siren) ||
            (o.supplier_name && norm(t.name) === norm(o.supplier_name)))
      )
      if (known) {
        matchedCode = known.code_aux
        matchedName = known.name
        resolvedTerms = known.payment_terms_days || 30
        setTiersCode(known.code_aux)
        setTq(known.name)
        setTiersSiren(known.siren || String(o.siren || ''))
        setNewTiers(null)
        setTOpen(false)
      } else {
        const nom = String(o.supplier_name || `Fournisseur ${o.siren}`).trim()
        const prefix = targetT.partyType === 'CLIENT' ? 'C-' : 'F-'
        const base = `${prefix}${codeFrom(nom) || 'TIERS'}`
        let code = base
        let n = 2
        while (thirdParties.some((t) => t.code_aux.toUpperCase() === code.toUpperCase())) {
          code = `${base.slice(0, 10)}${n++}`
        }
        matchedCode = code
        matchedName = nom
        setTiersCode(code)
        setNewTiers({ code, nom })
        setTq(nom)
        setTOpen(false)
      }
    } else {
      setTiersCode('')
      setTq('')
      setNewTiers(null)
      setTOpen(false)
    }
    if (forceEch || !echTouched) {
      setEch(addDays(effectiveDate, resolvedTerms))
      setEchTouched(false)
    }

    const imp = matchedCode || matchedName ? findImputation(matchedCode, matchedName, String(o.siren || ''), nextType) : null
    const defaultFallback = nextType === 'vente' || nextType === 'avoir_vente' ? '706000' : imp?.compte || '607000'
    const acc = o.rule_matched && imp ? imp.compte : (o.suggested_account || defaultFallback)
    const rate = o.tva_rate !== undefined && o.tva_rate !== null ? Number(o.tva_rate) : (imp?.taux ?? 20)
    const rawHt = Number(o.amount_ht || 0)
    const rawTva = Number(o.amount_tva || 0)
    const rawTtc = Number(o.amount_ttc || 0)

    if (rawTtc > 0 && rawHt > 0) {
      const ttcStr = fmtIn(rawTtc)
      setTotal(ttcStr)
      setLines([
        newVentLine({
          c: acc,
          taux: rate,
          ht: fmtIn(rawHt),
          tva: rawTva > 0 ? fmtIn(rawTva) : fmtIn(round2(rawTtc - rawHt)),
          ttc: ttcStr,
          src: 'ttc',
        }),
      ])
    } else if (rawTtc > 0) {
      const ttcStr = fmtIn(rawTtc)
      setTotal(ttcStr)
      setLines([recalcVent(newVentLine({ c: acc, taux: rate }), 'ttc', ttcStr)])
    } else if (rawHt > 0) {
      const htStr = fmtIn(rawHt)
      const calc = recalcVent(newVentLine({ c: acc, taux: rate }), 'ht', htStr)
      setTotal(calc.ttc)
      setLines([calc])
    } else {
      setTotal('')
      setLines([newVentLine({ c: acc, taux: rate })])
    }
    setTried(false)
    setErrMsg('')
    setOcrAutofilled(
      [
        (o.supplier_name || o.siren) && 'tiers',
        o.issue_date && effectiveDate === o.issue_date && 'date',
        o.invoice_number && 'n° pièce',
        rawTtc + rawHt > 0 && 'montants, compte et TVA',
      ]
        .filter(Boolean)
        .join(', ')
    )
  }

  const openDocInForm = (nextDoc: any) => {
    if (!nextDoc) return
    setDoc(nextDoc)
    applyDocOcr(nextDoc, true)
  }

  useEffect(() => {
    if (initialDoc) {
      openDocInForm(initialDoc)
    } else {
      setTimeout(() => tRef.current?.focus(), 40)
    }
  }, [initialDoc?.id])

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
    const isImmoPurchase =
      T.partyType === 'FOURNISSEUR' && lines.some((l) => l.c.trim().startsWith('2') && (pa(l.ht) > 0 || pa(l.ttc) > 0))
    const collectif = isImmoPurchase ? '404000' : T.collectif
    if (sum.ttc > 0) {
      out.push({
        account_num: collectif,
        comp_aux_num: tiersCode || '',
        comp_aux_lib: nomTiers,
        line_label: libelle,
        ...side(sum.ttc, T.tiersCredit),
      })
    }
    const byTva = new Map<string, { acc: string; rate: number; amt: number }>()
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
        const key = `${tvaAcc}|${l.taux}`
        const prev = byTva.get(key)
        if (prev) prev.amt = round2(prev.amt + tvaVal)
        else byTva.set(key, { acc: tvaAcc, rate: l.taux, amt: tvaVal })
      }
    }
    for (const item of byTva.values()) {
      out.push({
        account_num: item.acc,
        line_label: `TVA ${item.rate}% — ${libelle}`,
        ...side(item.amt, !T.tiersCredit),
        tva_rate: item.rate,
      })
    }
    return out
  }, [lines, sum.ttc, T, tiersCode, nomTiers, libelle])

  const errors: string[] = []
  if (!nomTiers) errors.push(`Choisissez ou créez un ${T.partyType === 'FOURNISSEUR' ? 'fournisseur' : 'client'}.`)
  if (!date) {
    errors.push('Saisissez la date de la facture.')
  } else if (date < fy.start_date || date > fy.end_date) {
    errors.push(`La date de la facture doit être dans l’exercice (${fy.start_date} → ${fy.end_date}).`)
  }
  if (!ttc || ttc <= 0) errors.push('Saisissez le montant TTC positif de la facture.')
  if (ttc > 0 && Math.abs(reste) > 0.01) {
    errors.push(`Ventilation incomplète : ${fmtEur(Math.abs(reste))} ${reste > 0 ? 'restent à ventiler' : 'ventilés en trop'}.`)
  }
  lines.forEach((l, i) => {
    if (pa(l.ht) < 0 || pa(l.tva) < 0 || pa(l.ttc) < 0) {
      errors.push(`Ligne ${i + 1} : montants négatifs interdits (utilisez « Avoir »).`)
    }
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

  const handleResolveDocDuplicate = async (decision: 'KEEP' | 'DELETE') => {
    if (!doc || busy) return
    setBusy(decision === 'DELETE' ? 'Suppression du doublon…' : 'Validation du maintien…')
    setErrMsg('')
    try {
      await api.resolveGedDuplicate(company.id, doc.id, decision, Boolean(doc.linked_entry_id))
      await onSaved()
      if (decision === 'KEEP') {
        setDoc({ ...doc, is_duplicate: false, duplicate_decision: 'KEEP', duplicate_reasons: [], duplicate_matches: [] })
      } else if (nextPendingDoc) {
        openDocInForm(nextPendingDoc)
      } else if (initialDoc && initialDoc.id === doc.id) {
        onClose()
      } else {
        setDoc(null)
        resetForm()
      }
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors du traitement du doublon.')
    } finally {
      setBusy('')
    }
  }

  const handleDetachDoc = async () => {
    if (!doc || !doc.linked_entry_id || busy) return
    setBusy('Détachement…')
    setErrMsg('')
    try {
      const detached = await api.detachGedDoc(company.id, doc.id)
      setDoc(detached)
      await onSaved()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors du détachement de la pièce.')
    } finally {
      setBusy('')
    }
  }

  const handleSave = async (validateNow: boolean, openNext = false) => {
    if (doc?.linked_entry_id) return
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
        setNewTiers(null)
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

      const normTiersSiren = tiersSiren.replace(/\D/g, '').slice(0, 9)
      const normCompanySiren = (company.siren || '').replace(/\D/g, '').slice(0, 9)
      let ruleWarning = ''
      if (memo && normTiersSiren.length === 9 && normTiersSiren !== normCompanySiren && lines[0]?.c.trim()) {
        try {
          await api.upsertSupplierOcrRule(company.id, {
            siren: tiersSiren,
            supplier_name: nomTiers,
            default_account_num: lines[0].c.trim(),
            default_journal_code: T.journal,
            default_tva_rate: lines[0].taux,
          })
        } catch (ruleErr: any) {
          ruleWarning = `Écriture créée, mais la mémorisation de la règle OCR a échoué : ${ruleErr?.message || 'erreur'}`
        }
      }

      await onSaved()
      if (ruleWarning) {
        setErrMsg(ruleWarning)
        return
      }
      if (openNext && nextPendingDoc) {
        openDocInForm(nextPendingDoc)
        return
      }
      onClose()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la comptabilisation.')
    } finally {
      setBusy('')
    }
  }

  const saveHandlerRef = useRef(handleSave)
  saveHandlerRef.current = handleSave
  const tOpenRef = useRef(tOpen)
  tOpenRef.current = tOpen
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault()
        void saveHandlerRef.current(false, false)
      }
      if (e.key === 'Escape' && !tOpenRef.current) {
        e.preventDefault()
        onCloseRef.current()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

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
                  {nextPendingDoc && (
                    <button
                      type="button"
                      onClick={() => openDocInForm(nextPendingDoc)}
                      className="inline-flex items-center gap-0.5 px-2.5 py-1 rounded-lg bg-pistache-100 hover:bg-pistache-200 text-[11px] font-bold text-pistache-950 cursor-pointer shrink-0"
                    >
                      Suivante <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setDoc(null)
                      setOcrAutofilled('')
                    }}
                    className="px-2 py-1 rounded-lg hover:bg-[#eef3e8] text-[11px] font-semibold text-[#5c7361] cursor-pointer shrink-0"
                  >
                    Changer
                  </button>
                </div>
                <div className="flex-1 p-3 overflow-hidden">
                  <GedFilePreview
                    url={api.getGedFileUrl(company.id, doc.id)}
                    filename={doc.filename}
                    mimeType={doc.mime_type}
                    className="w-full h-full"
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
            {doc?.ocr_data?.auto_reclassified_to && (
              <div className="p-3 rounded-xl bg-sky-50 dark:bg-sky-950/30 border border-sky-300 text-sky-950 dark:text-sky-200 font-semibold flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-sky-600 shrink-0" />
                <span>
                  Pièce détectée automatiquement en{' '}
                  <strong>{doc.ocr_data.detected_direction === 'VENTE' ? 'Facture client (Vente)' : 'Facture fournisseur (Achat)'}</strong>{' '}
                  {doc.ocr_data.direction_reason ? `— ${doc.ocr_data.direction_reason}` : ''}.
                </span>
              </div>
            )}
            {doc?.ocr_data?.ocr_warning && !doc.linked_entry_id && (
              <div role="status" className="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-300 text-amber-950 dark:text-amber-200 font-semibold flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
                <span>{doc.ocr_data.ocr_warning}</span>
              </div>
            )}
            {doc?.linked_entry_id && (
              <div className="p-3.5 rounded-xl bg-pistache-100/80 dark:bg-pistache-500/15 border border-pistache-300 text-pistache-950 dark:text-pistache-200 flex flex-wrap items-center justify-between gap-2">
                <span className="font-bold">
                  Pièce déjà validée et rattachée à l’écriture #{doc.linked_entry_id}.
                </span>
                <div className="flex items-center gap-2">
                  {nextPendingDoc && (
                    <button
                      type="button"
                      onClick={() => openDocInForm(nextPendingDoc)}
                      className="inline-flex items-center gap-1 px-3 py-1 rounded-lg bg-[#14291a] text-white font-bold cursor-pointer"
                    >
                      Pièce suivante à valider <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={Boolean(busy)}
                    onClick={() => void handleDetachDoc()}
                    className="px-2.5 py-1 rounded-lg bg-white border border-red-200 text-red-700 font-bold cursor-pointer disabled:opacity-50"
                  >
                    Détacher
                  </button>
                </div>
              </div>
            )}
            {doc?.is_duplicate && (
              <div className="p-3.5 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-300 dark:border-amber-700 space-y-2.5">
                <div className="flex items-start gap-2">
                  <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                  <div className="space-y-1 min-w-0">
                    <div className="font-bold text-amber-950 dark:text-amber-200">
                      Doublon détecté — Garder ou supprimer ?
                    </div>
                    <ul className="list-disc pl-4 text-[11px] text-amber-900 dark:text-amber-300 space-y-0.5">
                      {(doc.duplicate_reasons || []).map((reason: string) => (
                        <li key={reason}>{reason}</li>
                      ))}
                    </ul>
                    {doc.duplicate_matches?.[0] && (
                      <div className="text-[11px] text-amber-950 dark:text-amber-200">
                        Pièce déjà existante : <strong>{doc.duplicate_matches[0].filename}</strong> (
                        {doc.duplicate_matches[0].status} · {String(doc.duplicate_matches[0].uploaded_at || '').slice(0, 10)})
                      </div>
                    )}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={Boolean(busy)}
                    onClick={() => void handleResolveDocDuplicate('KEEP')}
                    className="px-3.5 py-1.5 rounded-lg border border-amber-400 bg-white hover:bg-amber-100 text-amber-950 font-bold cursor-pointer disabled:opacity-50"
                  >
                    Garder quand même
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(busy)}
                    onClick={() => void handleResolveDocDuplicate('DELETE')}
                    className="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-lg bg-red-600 hover:bg-red-700 text-white font-bold cursor-pointer disabled:opacity-50"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    Supprimer le doublon
                  </button>
                </div>
              </div>
            )}
            {ocrAutofilled && doc && (
              <div className="p-2.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-pistache-950 dark:text-pistache-200 font-semibold flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-pistache-600 shrink-0" />
                <span>
                  Pré-rempli automatiquement par OCR ({ocrAutofilled}).
                  {doc.ocr_data?.issue_date && (doc.ocr_data.issue_date < fy.start_date || doc.ocr_data.issue_date > fy.end_date) && (
                    <>
                      {' '}
                      La pièce est datée du {String(doc.ocr_data.issue_date).slice(0, 10).split('-').reverse().join('/')}, hors de l’exercice : vérifiez la date et l’exercice choisis.
                    </>
                  )}
                </span>
              </div>
            )}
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
                  <label htmlFor="guidee-date" className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date</label>
                  <input
                    id="guidee-date"
                    type="date"
                    aria-describedby={doc && !date ? 'guidee-date-aide' : undefined}
                    value={date}
                    onChange={(e) => {
                      setDate(e.target.value)
                      if (!echTouched && e.target.value) setEch(addDays(e.target.value, 30))
                    }}
                    className={`w-full num px-2.5 py-2 rounded-xl border bg-[#fafbf8] dark:bg-forest-950 ${
                      doc && !date ? 'border-amber-500' : 'border-[#dce6d2] dark:border-forest-700'
                    }`}
                  />
                  {doc && !date && (
                    <p id="guidee-date-aide" className="mt-1 text-[10px] font-semibold text-amber-800 dark:text-amber-300">
                      Saisissez la date écrite sur la pièce.
                    </p>
                  )}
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
                            {!FRENCH_TVA_RATES.some((r) => Math.abs(r.value - l.taux) < 0.001) && (
                              <option value={l.taux}>{formatTvaRate(l.taux)}</option>
                            )}
                            {FRENCH_TVA_RATES.map((r) => (
                              <option key={r.value} value={r.value} title={r.label}>
                                {r.shortLabel}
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

                {tiersSiren &&
                  tiersSiren.replace(/\D/g, '').slice(0, 9) !==
                    (company.siren || '').replace(/\D/g, '').slice(0, 9) && (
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
              <span className="text-[#5c7361]">Ctrl + Entrée : brouillard • Échap : fermer</span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 font-semibold text-[#5c7361] cursor-pointer"
            >
              {doc?.linked_entry_id ? 'Fermer' : 'Annuler'}
            </button>
            {doc?.linked_entry_id ? (
              nextPendingDoc && (
                <button
                  type="button"
                  onClick={() => openDocInForm(nextPendingDoc)}
                  className="inline-flex items-center gap-1 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95"
                >
                  Passer au document suivant ({queue.length}) <ChevronRight className="w-3.5 h-3.5" />
                </button>
              )
            ) : (
              <>
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void handleSave(false, false)}
                  className="px-3.5 py-2 rounded-xl border border-[#14291a] dark:border-pistache-400 text-[#14291a] dark:text-pistache-300 font-bold cursor-pointer hover:bg-[#f5f8f1] disabled:opacity-40"
                >
                  Enregistrer en brouillard
                </button>
                {nextPendingDoc && (
                  <button
                    type="button"
                    disabled={Boolean(busy)}
                    onClick={() => void handleSave(mayValidate(), true)}
                    className="inline-flex items-center gap-1 px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-bold cursor-pointer disabled:opacity-40"
                  >
                    {mayValidate() ? 'Valider' : 'Enregistrer'} & pièce suivante ({queue.length}) <ChevronRight className="w-3.5 h-3.5" />
                  </button>
                )}
                <button
                  type="button"
                  disabled={Boolean(busy) || !mayValidate()}
                  title={mayValidate() ? undefined : "Votre compte n'a pas ce droit : enregistrez en brouillard"}
                  onClick={() => void handleSave(true, false)}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95 disabled:opacity-40"
                >
                  <Check className="w-3.5 h-3.5" />
                  Valider & Sceller PAF
                </button>
              </>
            )}
          </div>
        </footer>
      </div>
    </div>
  )
}
