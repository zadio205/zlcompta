import React, { useMemo, useRef, useState } from 'react'
import {
  X,
  Plus,
  Check,
  Lock,
  Undo2,
  Paperclip,
  Upload,
  Eye,
  AlertCircle,
} from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Account, Company, FiscalYear, Journal, JournalEntry } from '../../types'
import { createMissingAccounts } from './missingAccounts'
import { GedFilePreview } from '../GedFilePreview'
import { mayValidate } from '../../utils/rights'

interface FLine {
  account_num: string
  comp_aux_num: string
  comp_aux_lib: string
  line_label: string
  debit: string
  credit: string
  tva_rate?: number | null
  montant_devise?: number | null
  idevise?: string | null
}

const blankLine = (): FLine => ({
  account_num: '',
  comp_aux_num: '',
  comp_aux_lib: '',
  line_label: '',
  debit: '',
  credit: '',
})

const round2 = (v: number) => Math.round(v * 100) / 100
const parseAmt = (s: string) => {
  const n = parseFloat(String(s || '').replace(/\s/g, '').replace(',', '.'))
  return Number.isFinite(n) ? round2(n) : 0
}

interface Props {
  company: Company
  fy: FiscalYear
  accounts: Account[]
  journals: Journal[]
  gedDocs: any[]
  entry?: JournalEntry | null
  duplicateFrom?: JournalEntry | null
  onClose: () => void
  onSaved: () => Promise<void> | void
  onDuplicate: (entry: JournalEntry) => void
  onDelete: (entry: JournalEntry) => void
  /** Rouvre l'écriture telle qu'un collègue vient de l'enregistrer. */
  onReopen: (entry: JournalEntry) => void
}

export const EcritureEditorModal: React.FC<Props> = ({
  company,
  fy,
  accounts,
  journals,
  gedDocs,
  entry = null,
  duplicateFrom = null,
  onClose,
  onSaved,
  onDuplicate,
  onDelete,
  onReopen,
}) => {
  const source = entry || duplicateFrom
  const isEditing = Boolean(entry)
  const readOnly = fy.is_closed || Boolean(entry && entry.status === 'VALIDE')

  const [journalCode, setJournalCode] = useState(
    source?.journal_code || journals.find((j) => j.code === 'AC')?.code || journals[0]?.code || 'OD'
  )
  const [ecritureDate, setEcritureDate] = useState(
    source?.ecriture_date || fy.end_date
  )
  const [pieceRef, setPieceRef] = useState(
    entry ? entry.piece_ref : duplicateFrom ? `${duplicateFrom.piece_ref}-DUP` : `P-${Date.now().toString().slice(-4)}`
  )
  const [label, setLabel] = useState(source?.label || '')
  const [lines, setLines] = useState<FLine[]>(() => {
    if (source?.lines?.length) {
      return source.lines.map((l) => ({
        account_num: l.account_num,
        comp_aux_num: l.comp_aux_num || '',
        comp_aux_lib: l.comp_aux_lib || '',
        line_label: l.line_label || '',
        debit: l.debit ? String(l.debit) : '',
        credit: l.credit ? String(l.credit) : '',
        tva_rate: (l as any).tva_rate ?? null,
        montant_devise: (l as any).montant_devise ?? null,
        idevise: (l as any).idevise ?? null,
      }))
    }
    return [blankLine(), blankLine()]
  })

  // Extourne state
  const [extDate, setExtDate] = useState(fy.end_date)
  const [extValider, setExtValider] = useState(mayValidate())

  // Attached GED docs
  const [attachDocId, setAttachDocId] = useState('')
  const [previewDoc, setPreviewDoc] = useState<any | null>(null)
  const [busy, setBusy] = useState(false)
  const [errMsg, setErrMsg] = useState('')
  // Version sur laquelle porte la saisie : celle lue à l'ouverture, puis celle de notre dernier enregistrement
  const version = useRef(entry?.version || '')
  const [outdated, setOutdated] = useState(false)

  const attachedDocs = useMemo(
    () => (entry ? gedDocs.filter((d) => d.linked_entry_id === entry.id) : []),
    [gedDocs, entry]
  )
  const availableDocs = useMemo(
    () => gedDocs.filter((d) => !d.linked_entry_id && d.status !== 'ARCHIVEE'),
    [gedDocs]
  )

  const validLines = useMemo(
    () => lines.filter((l) => l.account_num.trim() && (parseAmt(l.debit) !== 0 || parseAmt(l.credit) !== 0)),
    [lines]
  )
  const totDebit = round2(validLines.reduce((s, l) => s + parseAmt(l.debit), 0))
  const totCredit = round2(validLines.reduce((s, l) => s + parseAmt(l.credit), 0))
  const ecart = round2(totDebit - totCredit)

  const setLineField = (i: number, k: keyof FLine, v: string) => {
    setLines((prev) => {
      const next = prev.map((l, idx) => (idx === i ? { ...l, [k]: v } : l))
      if ((k === 'debit' || k === 'credit') && v) {
        next[i][k === 'debit' ? 'credit' : 'debit'] = ''
      }
      if (i === prev.length - 1 && (k === 'account_num' || k === 'debit' || k === 'credit') && v) {
        next.push(blankLine())
      }
      return next
    })
  }

  const equilibrer = () => {
    const idx = lines.findIndex((l, i) => i > 0 && !l.debit && !l.credit && l.account_num)
    const targetIdx = idx >= 0 ? idx : lines.length - 1
    const otherDb = round2(lines.reduce((s, l, i) => (i === targetIdx ? s : s + parseAmt(l.debit)), 0))
    const otherCr = round2(lines.reduce((s, l, i) => (i === targetIdx ? s : s + parseAmt(l.credit)), 0))
    const delta = round2(otherDb - otherCr)
    setLines((prev) =>
      prev.map((l, i) =>
        i === targetIdx
          ? {
              ...l,
              debit: delta < 0 ? Math.abs(delta).toFixed(2) : '',
              credit: delta > 0 ? delta.toFixed(2) : '',
            }
          : l
      )
    )
  }

  const handleSave = async (validateImmediately: boolean) => {
    if (readOnly || busy) return
    setErrMsg('')
    setOutdated(false)
    if (ecritureDate < fy.start_date || ecritureDate > fy.end_date) {
      setErrMsg(`La date doit être comprise dans l’exercice (${fy.start_date} → ${fy.end_date}).`)
      return
    }
    const orphanAmt = lines.some((l) => !l.account_num.trim() && (parseAmt(l.debit) !== 0 || parseAmt(l.credit) !== 0))
    if (orphanAmt) {
      setErrMsg('Une ligne contient un montant sans numéro de compte.')
      return
    }
    const hasNegative = lines.some((l) => parseAmt(l.debit) < 0 || parseAmt(l.credit) < 0)
    if (hasNegative) {
      setErrMsg('Les montants négatifs ne sont pas autorisés (utilisez la colonne inverse).')
      return
    }
    const cleanLines = validLines.map((l) => ({
      account_num: l.account_num.trim(),
      comp_aux_num: l.comp_aux_num.trim(),
      comp_aux_lib: l.comp_aux_lib.trim(),
      line_label: l.line_label.trim() || label.trim(),
      debit: parseAmt(l.debit),
      credit: parseAmt(l.credit),
      tva_rate: l.tva_rate ?? undefined,
      montant_devise: l.montant_devise ?? undefined,
      idevise: l.idevise ?? undefined,
    }))
    if (cleanLines.length < 2) {
      setErrMsg('Au moins 2 lignes comptables équilibrées sont requises.')
      return
    }
    if (Math.abs(ecart) > 0.01) {
      setErrMsg(`Écriture déséquilibrée (écart ${fmtEur(Math.abs(ecart))}).`)
      return
    }
    setBusy(true)
    try {
      if (!(await createMissingAccounts(company.id, accounts, cleanLines.map((l) => l.account_num)))) {
        setErrMsg('Corrigez le numéro du compte absent du plan comptable.')
        return
      }
      const payload = {
        fiscal_year_id: fy.id,
        journal_code: journalCode,
        ecriture_date: ecritureDate,
        piece_ref: pieceRef.trim() || `P-${Date.now().toString().slice(-4)}`,
        piece_date: ecritureDate,
        label: label.trim() || 'Écriture comptable',
        validate_immediately: validateImmediately,
        lines: cleanLines,
      }
      if (isEditing && entry) {
        const saved = await api.updateEntry(company.id, entry.id, { ...payload, expected_version: version.current })
        version.current = saved.version
        if (validateImmediately) {
          await api.validateEntry(company.id, entry.id, version.current)
        }
      } else {
        await api.createEntry(company.id, payload)
      }
      await onSaved()
      onClose()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de l’enregistrement.')
      setOutdated(err.status === 409)
    } finally {
      setBusy(false)
    }
  }

  const handleReopen = async () => {
    if (!entry) return
    setBusy(true)
    try {
      onReopen(await api.getEntry(company.id, entry.id))
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la lecture de l’écriture.')
      setOutdated(false)
    } finally {
      setBusy(false)
    }
  }

  const handleExtourne = async () => {
    if (!entry) return
    setBusy(true)
    setErrMsg('')
    try {
      await api.extourneEntry(company.id, entry.id, extDate, extValider)
      await onSaved()
      onClose()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de l’extourne.')
    } finally {
      setBusy(false)
    }
  }

  const handleAttachExisting = async () => {
    if (!entry || !attachDocId || fy.is_closed) return
    setErrMsg('')
    try {
      await api.attachGedDoc(company.id, parseInt(attachDocId, 10), entry.id)
      setAttachDocId('')
      await onSaved()
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors du rattachement de la pièce.')
    }
  }

  const handleUploadAndAttach = async (file?: File) => {
    if (!entry || !file || fy.is_closed) return
    setErrMsg('')
    try {
      const cat = journalCode === 'VE' || journalCode === 'VT' ? 'VENTES' : journalCode === 'BQ' ? 'BANQUE' : 'ACHATS'
      const uploaded = await api.uploadGed(company.id, fy.id, 'ANNUEL', cat, file)
      await api.attachGedDoc(company.id, uploaded.id, entry.id)
      await onSaved()
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors de l’envoi de la pièce.')
    }
  }

  const handleDetach = async (docId: number) => {
    if (fy.is_closed) return
    setErrMsg('')
    try {
      await api.detachGedDoc(company.id, docId)
      await onSaved()
    } catch (err: any) {
      setErrMsg(err?.message || 'Erreur lors du détachement de la pièce.')
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-xs p-4"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault()
            if (previewDoc) setPreviewDoc(null)
            else onClose()
            return
          }
          if (!readOnly && !busy && (e.ctrlKey || e.metaKey) && e.key === 'Enter') {
            e.preventDefault()
            void handleSave(false)
          }
        }}
        className="w-full max-w-4xl max-h-[90vh] bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl flex flex-col overflow-hidden text-xs"
      >
        <div className="px-5 py-3.5 bg-[#fafcf8] dark:bg-forest-950 border-b border-[#e6ece0] dark:border-forest-800 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-bold text-[#14291a] dark:text-white">
              {entry ? `Écriture ${entry.ecriture_num} • ${entry.piece_ref}` : 'Saisie libre'}
            </h2>
            {entry && (
              <span
                className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                  entry.status === 'VALIDE'
                    ? 'bg-pistache-100 text-pistache-900'
                    : 'bg-amber-100 text-amber-900'
                }`}
              >
                {entry.status === 'VALIDE' ? 'Validée PAF' : 'À valider'}
              </span>
            )}
          </div>
          <button type="button" onClick={onClose} className="p-1 rounded-lg hover:bg-black/5 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {errMsg && (
            <div className="p-3 rounded-xl bg-red-50 border border-red-300 text-red-800 font-semibold flex items-center gap-2">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span className="flex-1">
                {errMsg}
                {outdated && ' Votre saisie reste affichée ici : notez-la si besoin, puis ouvrez la version actuelle.'}
              </span>
              {outdated && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleReopen()}
                  className="shrink-0 px-2.5 py-1.5 rounded-lg border border-red-300 bg-white hover:bg-red-100 cursor-pointer disabled:opacity-50"
                >
                  Ouvrir la version actuelle
                </button>
              )}
            </div>
          )}

          <datalist id="editor-pcg-list">
            {accounts.map((a) => (
              <option key={a.id} value={a.number}>
                {a.number} — {a.label}
              </option>
            ))}
          </datalist>

          <fieldset disabled={readOnly} className="min-w-0 space-y-3">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Journal</label>
                <select
                  value={journalCode}
                  onChange={(e) => setJournalCode(e.target.value)}
                  className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-semibold"
                >
                  {journals.map((j) => (
                    <option key={j.code} value={j.code}>
                      {j.code} — {j.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date</label>
                <input
                  type="date"
                  min={fy.start_date}
                  max={fy.end_date}
                  value={ecritureDate}
                  onChange={(e) => setEcritureDate(e.target.value)}
                  className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Référence pièce</label>
                <input
                  value={pieceRef}
                  onChange={(e) => setPieceRef(e.target.value)}
                  className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Libellé général</label>
                <input
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  placeholder="Libellé de l'écriture"
                  className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </div>
            </div>

            <div className="rounded-xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
              <table className="w-full min-w-[620px] md:min-w-0 text-xs">
                <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                  <tr>
                    <th className="px-2 py-2 text-left w-28">Compte</th>
                    <th className="px-2 py-2 text-left w-24">Code aux.</th>
                    <th className="px-2 py-2 text-left w-32">Nom tiers</th>
                    <th className="px-2 py-2 text-left">Libellé ligne</th>
                    <th className="px-2 py-2 text-right w-28">Débit</th>
                    <th className="px-2 py-2 text-right w-28">Crédit</th>
                    <th className="w-8" />
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                  {lines.map((l, i) => (
                    <tr key={i}>
                      <td className="p-1.5">
                        <input
                          list="editor-pcg-list"
                          value={l.account_num}
                          onChange={(e) => setLineField(i, 'account_num', e.target.value.replace(/\D/g, ''))}
                          className="w-full num font-bold px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="p-1.5">
                        <input
                          value={l.comp_aux_num}
                          onChange={(e) => setLineField(i, 'comp_aux_num', e.target.value.toUpperCase())}
                          placeholder="Code aux."
                          className="w-full num px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="p-1.5">
                        <input
                          value={l.comp_aux_lib}
                          onChange={(e) => setLineField(i, 'comp_aux_lib', e.target.value)}
                          placeholder="Libellé tiers"
                          className="w-full px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="p-1.5">
                        <input
                          value={l.line_label}
                          onChange={(e) => setLineField(i, 'line_label', e.target.value)}
                          placeholder={label || 'Libellé'}
                          className="w-full px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="p-1.5">
                        <input
                          inputMode="decimal"
                          value={l.debit}
                          onChange={(e) => setLineField(i, 'debit', e.target.value)}
                          className="w-full num text-right px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="p-1.5">
                        <input
                          inputMode="decimal"
                          value={l.credit}
                          onChange={(e) => setLineField(i, 'credit', e.target.value)}
                          className="w-full num text-right px-2 py-1 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                        />
                      </td>
                      <td className="p-1 text-center">
                        {!readOnly && lines.length > 2 && (
                          <button
                            type="button"
                            onClick={() => setLines((prev) => prev.filter((_, idx) => idx !== i))}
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
                    <td colSpan={4} className="px-2.5 py-2">
                      <div className="flex items-center gap-2">
                        {!readOnly && (
                          <button
                            type="button"
                            onClick={() => setLines((prev) => [...prev, blankLine()])}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-white border border-[#dce6d2] font-semibold cursor-pointer"
                          >
                            <Plus className="w-3 h-3" /> Ligne
                          </button>
                        )}
                        {!readOnly && Math.abs(ecart) > 0.005 && (
                          <button
                            type="button"
                            onClick={equilibrer}
                            className="px-2 py-1 rounded-lg bg-amber-100 text-amber-950 font-semibold cursor-pointer"
                          >
                            Équilibrer
                          </button>
                        )}
                        <span className={Math.abs(ecart) > 0.005 ? 'text-red-600' : 'text-pistache-700'}>
                          {Math.abs(ecart) > 0.005 ? `Écart : ${fmtEur(Math.abs(ecart))}` : 'Écriture équilibrée ✓'}
                        </span>
                      </div>
                    </td>
                    <td className="px-2 py-2 text-right num">{fmtEur(totDebit)}</td>
                    <td className="px-2 py-2 text-right num">{fmtEur(totCredit)}</td>
                    <td />
                  </tr>
                </tfoot>
              </table>
            </div>
          </fieldset>

          {/* Attached GED Documents */}
          {entry && (
            <div className="p-3.5 rounded-xl bg-[#fafcf8] dark:bg-forest-950/60 border border-[#e6ece0] dark:border-forest-800 space-y-2.5">
              <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                <Paperclip className="w-3.5 h-3.5 text-pistache-600" />
                Pièces justificatives rattachées ({attachedDocs.length})
              </div>
              {attachedDocs.length > 0 ? (
                <div className="space-y-1">
                  {attachedDocs.map((d) => (
                    <div key={d.id} className="flex items-center justify-between gap-2 bg-white dark:bg-forest-900 px-3 py-1.5 rounded-lg border border-[#e6ece0] dark:border-forest-800">
                      <button
                        type="button"
                        onClick={() => setPreviewDoc(d)}
                        className="inline-flex items-center gap-1.5 font-semibold text-pistache-800 hover:underline cursor-pointer truncate"
                      >
                        <Eye className="w-3.5 h-3.5" /> {d.filename}
                      </button>
                      {!fy.is_closed && (
                        <button
                          type="button"
                          onClick={() => void handleDetach(d.id)}
                          className="text-red-600 hover:underline text-[11px] font-semibold cursor-pointer"
                        >
                          Détacher
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <div className="text-[11px] text-[#7a8f7e]">Aucune pièce rattachée à cette écriture.</div>
              )}

              {!fy.is_closed && (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <select
                  value={attachDocId}
                  onChange={(e) => setAttachDocId(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-[11px]"
                >
                  <option value="">Joindre une pièce de la GED…</option>
                  {availableDocs.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.filename}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={!attachDocId}
                  onClick={() => void handleAttachExisting()}
                  className="px-2.5 py-1.5 rounded-lg bg-pistache-100 text-pistache-900 font-bold cursor-pointer disabled:opacity-40"
                >
                  Rattacher
                </button>
                <label className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-[#dce6d2] bg-white font-semibold cursor-pointer hover:bg-[#f5f8f1]">
                  <Upload className="w-3 h-3" /> Déposer & joindre
                  <input
                    type="file"
                    accept="application/pdf,image/*,.txt,.xml"
                    className="hidden"
                    onChange={(e) => {
                      void handleUploadAndAttach(e.target.files?.[0])
                      e.target.value = ''
                    }}
                  />
                </label>
              </div>
              )}
            </div>
          )}

          {/* Extourne Panel for Validated Intangible Entries */}
          {readOnly && entry && entry.status === 'VALIDE' && !fy.is_closed && (
            <div className="p-4 rounded-xl bg-amber-50/80 dark:bg-amber-950/30 border border-amber-300 flex flex-wrap items-end justify-between gap-3">
              <div className="flex flex-wrap items-end gap-3">
                <div>
                  <label className="block text-[10px] font-bold text-amber-900 mb-1">Date de l’extourne</label>
                  <input
                    type="date"
                    min={entry.ecriture_date > fy.start_date ? entry.ecriture_date : fy.start_date}
                    max={fy.end_date}
                    value={extDate}
                    onChange={(e) => setExtDate(e.target.value)}
                    className="num px-2.5 py-1.5 rounded-lg border border-amber-300 bg-white dark:bg-forest-900"
                  />
                </div>
                <label className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-amber-950 pb-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={extValider}
                    disabled={!mayValidate()}
                    onChange={(e) => setExtValider(e.target.checked)}
                    className="accent-pistache-600"
                  />
                  Valider l’extourne immédiatement
                </label>
              </div>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleExtourne()}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] text-white font-bold cursor-pointer hover:opacity-90 disabled:opacity-40"
              >
                <Undo2 className="w-3.5 h-3.5" />
                Extourner cette écriture
              </button>
            </div>
          )}
        </div>

        {/* Sur téléphone, la liste n'a pas de colonne d'actions : elles sont ici */}
        {entry && (
          <div className="md:hidden px-5 py-2.5 border-t border-[#e6ece0] dark:border-forest-800 flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => onDuplicate(entry)}
              className="px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 font-semibold cursor-pointer"
            >
              Dupliquer
            </button>
            {!readOnly && (
              <button
                type="button"
                disabled={busy}
                onClick={() => onDelete(entry)}
                className="px-3 py-1.5 rounded-xl border border-red-200 text-red-600 font-semibold cursor-pointer"
              >
                Supprimer
              </button>
            )}
          </div>
        )}

        {/* Footer */}
        <div className="px-5 py-3 bg-[#fafcf8] dark:bg-forest-950 border-t border-[#e6ece0] dark:border-forest-800 flex items-center justify-between gap-2">
          {readOnly ? (
            <>
              <span className="text-[11px] text-[#5c7361] inline-flex items-center gap-1.5">
                <Lock className="w-3.5 h-3.5 text-pistache-600" />
                {fy.is_closed
                  ? `Exercice ${fy.millesime} clôturé — lecture seule.`
                  : 'Écriture validée & scellée PAF (intangible — correction par extourne uniquement).'}
              </span>
              <button
                type="button"
                onClick={onClose}
                className="px-4 py-1.5 rounded-xl border border-[#dce6d2] font-semibold cursor-pointer"
              >
                Fermer
              </button>
            </>
          ) : (
            <>
              <span className="hidden md:inline text-[11px] text-[#5c7361]">Ctrl + Entrée : enregistrer</span>
              <div className="flex flex-wrap justify-end items-center gap-2 max-md:w-full">
                <button
                  type="button"
                  onClick={onClose}
                  className="px-3 py-1.5 rounded-xl border border-[#dce6d2] text-[#5c7361] font-semibold cursor-pointer"
                >
                  Annuler
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleSave(false)}
                  className="px-3.5 py-1.5 rounded-xl border border-[#14291a] text-[#14291a] dark:text-pistache-300 dark:border-pistache-400 font-bold cursor-pointer"
                >
                  Enregistrer sans valider
                </button>
                <button
                  type="button"
                  disabled={busy || !mayValidate()}
                  title={mayValidate() ? undefined : "Votre compte n'a pas ce droit : enregistrez sans valider"}
                  onClick={() => void handleSave(true)}
                  className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer disabled:opacity-40"
                >
                  <Check className="w-3.5 h-3.5" />
                  Enregistrer et valider
                </button>
              </div>
            </>
          )}
        </div>
      </div>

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
