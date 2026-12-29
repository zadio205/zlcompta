import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  Eye,
  Printer,
  Send,
  Download,
  CheckCircle2,
  SlidersHorizontal,
  CheckSquare,
  Square,
  ShieldCheck,
  ArrowRight,
  X,
  Search,
  Table2,
  Sparkles,
  Calendar,
} from 'lucide-react'
import { api } from '../api/client'
import { EdiTransmitModal } from '../components/EdiTransmitModal'
import { LiasseZoneDrawer } from '../components/LiasseZoneDrawer'
import { Company, FiscalYear } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
  onGoToEdi: () => void
}

const CATEGORY_LABELS: Record<string, string> = {
  PLAQUETTE: 'Plaquette Comptable Annuelle',
  LIASSE_OBLIGATOIRE: 'Liasse Fiscale du Régime (CERFA DGFiP)',
  ANNEXE_FISCALE: "Annexes Fiscales & Crédits d'Impôt",
  IMPOT_PAIEMENT: 'Liquidation IS, CVAE & Taxes Assises',
}

export const PlaquettePage: React.FC<Props> = ({ company, fy, onGoToEdi }) => {
  const [catalog, setCatalog] = useState<any>(null)
  const [selectedMillesime, setSelectedMillesime] = useState<number>(fy.millesime)
  const [selectedCodes, setSelectedCodes] = useState<string[]>([])
  const [activeFormCode, setActiveFormCode] = useState<string>('')
  const [rightTab, setRightTab] = useState<'PDF' | 'CASES' | 'RETRAITEMENTS'>('PDF')
  const [drawerTarget, setDrawerTarget] = useState<{ formCode: string; zoneCode: string } | null>(null)
  const [ediModalOpen, setEdiModalOpen] = useState(false)
  const [pdfBlobUrl, setPdfBlobUrl] = useState<string>('')
  const [pdfCode, setPdfCode] = useState<string>('')
  const [formPages, setFormPages] = useState<Record<string, number>>({})
  const pdfPageNum = formPages[pdfCode] || 1
  const [pdfLoading, setPdfLoading] = useState(false)
  const [sendingEdi, setSendingEdi] = useState(false)
  const [ediReceipt, setEdiReceipt] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const iframeRef = useRef<HTMLIFrameElement | null>(null)

  // Retraitements extracomptables (2058-A, 2572-SD, 2069, 2067-SD)
  const [adjForm, setAdjForm] = useState<any>(null)

  const load = async (preserveSelection = false, millOverride?: number) => {
    const targetMill = millOverride ?? selectedMillesime
    const [cat, tf] = await Promise.all([
      api.getPlaquetteCatalog(company.id, fy.id, targetMill),
      api.getTaxForms(company.id, fy.id),
    ])
    setCatalog(cat)
    setAdjForm(tf.adjustments)
    if (!preserveSelection) {
      const defaults = cat.forms.filter((f: any) => f.default_selected).map((f: any) => f.code)
      setSelectedCodes(defaults)
      const firstCerfa = cat.forms.find((f: any) => f.category === 'LIASSE_OBLIGATOIRE') || cat.forms[0]
      if (firstCerfa) setActiveFormCode(firstCerfa.code)
    } else {
      const validSet = new Set(cat.forms.map((f: any) => f.code))
      setSelectedCodes((prev) => {
        const kept = prev.filter((c) => validSet.has(c))
        return kept.length > 0 ? kept : cat.forms.filter((f: any) => f.default_selected).map((f: any) => f.code)
      })
      setActiveFormCode((prev) => (validSet.has(prev) ? prev : (cat.forms.find((f: any) => f.category === 'LIASSE_OBLIGATOIRE') || cat.forms[0])?.code || ''))
    }
  }

  useEffect(() => {
    setEdiReceipt(null)
    setMsg('')
    setSelectedMillesime(fy.millesime)
    load(false, fy.millesime)
  }, [company.id, fy.id])

  const handleDropSetAside = async (o: any) => {
    await api.deleteEdiOverride({
      company_id: company.id,
      fiscal_year_id: fy.id,
      form_code: o.form_code,
      zone_code: o.zone_code,
      millesime: o.millesime,
    })
    await load(true)
  }

  const handleChangeMillesime = async (newMill: number) => {
    setSelectedMillesime(newMill)
    await load(true, newMill)
    setMsg(
      newMill >= 2027
        ? `Millésime TDFC ${newMill} activé — nouveaux imprimés (2069-FA, 2079-BIO, 2076) et cases 2027 affichés ✓`
        : `Affichage des formulaires CERFA sur le millésime ${newMill} ✓`
    )
  }

  const formsByCategory = useMemo(() => {
    if (!catalog) return []
    const order = ['PLAQUETTE', 'LIASSE_OBLIGATOIRE', 'ANNEXE_FISCALE', 'IMPOT_PAIEMENT']
    return order
      .map((cat) => ({
        category: cat,
        label: CATEGORY_LABELS[cat],
        items: catalog.forms.filter((f: any) => f.category === cat),
      }))
      .filter((g) => g.items.length > 0)
  }, [catalog])

  const toggleCode = (code: string) => {
    setSelectedCodes((prev) => (prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]))
  }

  const selectAll = () => setSelectedCodes(catalog.forms.map((f: any) => f.code))
  const selectMandatory = () =>
    setSelectedCodes(catalog.forms.filter((f: any) => f.mandatory).map((f: any) => f.code))
  const selectNone = () => setSelectedCodes([])

  const selectedEdiCodes = useMemo(() => {
    if (!catalog) return []
    const s = new Set(selectedCodes)
    return catalog.forms.filter((f: any) => s.has(f.code) && f.edi_tdfc_eligible).map((f: any) => f.code)
  }, [catalog, selectedCodes])

  const selectedEdiCount = selectedEdiCodes.length

  const effectiveMillesime: number = catalog?.effective_millesime ?? selectedMillesime
  const availableMillesimes: number[] = catalog?.available_millesimes ?? [2024, 2025, 2026, 2027]

  const new2027Forms = useMemo(() => {
    if (!catalog) return []
    return catalog.forms.filter((f: any) => f.is_new_2027)
  }, [catalog])

  const modified2027Count = useMemo(() => {
    if (!catalog) return 0
    return catalog.forms.filter((f: any) => f.is_modified_2027 && !f.is_new_2027).length
  }, [catalog])

  const pdfDownloadUrl = useMemo(() => {
    if (!selectedCodes.length) return ''
    return api.getPlaquettePdfUrl(company.id, fy.id, selectedCodes, 'attachment', effectiveMillesime)
  }, [company.id, fy.id, selectedCodes, effectiveMillesime])

  const buildPdfPreviewBlob = async (codesOverride?: string[]): Promise<string> => {
    const targetCodes = codesOverride || selectedCodes
    if (!targetCodes.length) {
      setPdfBlobUrl('')
      return ''
    }
    setPdfLoading(true)
    try {
      const url = api.getPlaquettePdfUrl(company.id, fy.id, targetCodes, 'inline', effectiveMillesime)
      const res = await fetch(url)
      if (!res.ok) throw new Error('Erreur génération PDF CERFA')
      const blob = await res.blob()
      setFormPages(JSON.parse(res.headers.get('X-Form-Pages') || '{}'))
      const objectUrl = URL.createObjectURL(blob)
      setPdfBlobUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev)
        return objectUrl
      })
      return objectUrl
    } finally {
      setPdfLoading(false)
    }
  }

  useEffect(() => {
    if (!catalog) return
    if (!selectedCodes.length) {
      setPdfBlobUrl('')
      return
    }
    const timer = setTimeout(() => {
      buildPdfPreviewBlob(selectedCodes)
    }, 150)
    return () => clearTimeout(timer)
  }, [company.id, fy.id, selectedCodes, catalog, effectiveMillesime])

  useEffect(() => {
    return () => {
      if (pdfBlobUrl) URL.revokeObjectURL(pdfBlobUrl)
    }
  }, [pdfBlobUrl])

  const handleOpenPreview = async () => {
    if (!selectedCodes.length) {
      setMsg('Sélectionnez au moins un formulaire pour afficher l’aperçu CERFA.')
      return
    }
    setRightTab('PDF')
    await buildPdfPreviewBlob()
  }

  const handleJumpToFormPage = (code: string) => {
    setActiveFormCode(code)
    if (rightTab === 'RETRAITEMENTS') setRightTab('PDF')
    setPdfCode(code)
    if (!selectedCodes.includes(code)) setSelectedCodes([...selectedCodes, code])
  }

  const activeFormObj = useMemo(() => {
    if (!catalog) return null
    return catalog.forms.find((f: any) => f.code === activeFormCode) || catalog.forms[0] || null
  }, [catalog, activeFormCode])

  const handlePrintPdf = async () => {
    if (!selectedCodes.length) {
      setMsg('Sélectionnez au moins un formulaire à imprimer.')
      return
    }
    const url = pdfBlobUrl && rightTab === 'PDF' ? pdfBlobUrl : await buildPdfPreviewBlob()
    setRightTab('PDF')
    setTimeout(() => {
      if (iframeRef.current?.contentWindow) {
        iframeRef.current.contentWindow.focus()
        iframeRef.current.contentWindow.print()
      } else {
        window.open(url, '_blank', 'noopener')
      }
    }, 250)
  }

  const handleSendEdiTdfc = async () => {
    if (selectedEdiCount === 0) {
      setMsg('Cochez au moins un formulaire fiscal éligible EDI-TDFC (2065, 2050-2059, 2033, 2067, 2069).')
      return
    }
    setSendingEdi(true)
    setMsg('')
    try {
      const tx = await api.sendPlaquetteEdiTdfc(company.id, fy.id, selectedCodes)
      setEdiReceipt(tx)
      setMsg(`Fichier EDI-TDFC généré, non transmis à la DGFiP. Réf. ${tx.interchange_ref} (${tx.form_code}).`)
    } catch (err: any) {
      setMsg(err.message)
    } finally {
      setSendingEdi(false)
    }
  }

  const handleSaveAdj = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!adjForm) return
    await api.updateTaxAdjustments(company.id, fy.id, adjForm)
    await load(true)
    setMsg('Retraitements fiscaux enregistrés — tous les formulaires CERFA ont été recalculés ✓')
  }

  if (!catalog) return <div className="p-6 text-sm text-[#5c7361]">Chargement de la Plaquette & des formulaires CERFA...</div>

  const regimeLabel = `${catalog.company.tax_system} • ${
    catalog.company.tax_regime === 'REEL_NORMAL' ? 'Réel Normal (Cerfa 15949)' : 'Réel Simplifié (Cerfa 15948)'
  }`

  return (
    <div className="space-y-4">
      {/* Compact Airy Single-Line Action Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 flex-wrap">
          <h1 className="text-lg font-bold text-[#14291a] dark:text-white tracking-tight">
            Plaquette & Liasse CERFA
          </h1>
          <span className="px-2.5 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 text-xs font-semibold">
            {regimeLabel}
          </span>
          <div className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[#445949] dark:text-slate-300 text-[11px] font-semibold">
            <Calendar className="w-3 h-3 text-pistache-700 dark:text-pistache-400" />
            <span>Millésime</span>
            <select
              aria-label="Millésime CERFA"
              value={effectiveMillesime}
              onChange={(e) => handleChangeMillesime(Number(e.target.value))}
              className="num bg-transparent font-bold text-[#14291a] dark:text-pistache-300 focus:outline-none cursor-pointer"
            >
              {availableMillesimes.map((yr) => (
                <option key={yr} value={yr} className="text-[#14291a] bg-white">
                  {yr}{yr === 2027 ? ' (TDFC 2027)' : ''}
                </option>
              ))}
            </select>
            <span className="opacity-60">•</span>
            <span className="num">ROF {catalog.company.rof_is}</span>
          </div>
          {catalog.form_edition && (
            <span
              className={`px-2.5 py-0.5 rounded-full border text-[11px] font-semibold ${
                catalog.form_edition.status === 'OFFICIELLE'
                  ? 'bg-pistache-50 dark:bg-pistache-500/10 border-pistache-300 dark:border-forest-700 text-pistache-900 dark:text-pistache-300'
                  : 'bg-amber-50 dark:bg-amber-950/40 border-amber-300 dark:border-amber-800 text-amber-900 dark:text-amber-200'
              }`}
              title="Édition des imprimés officiels de la DGFiP utilisée pour cet exercice"
            >
              Imprimés DGFiP : {catalog.form_edition.label}
            </span>
          )}
          {effectiveMillesime < 2027 && availableMillesimes.includes(2027) && (
            <button
              type="button"
              onClick={() => handleChangeMillesime(2027)}
              className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-bold cursor-pointer shadow-xs transition"
              title="Basculer l'aperçu des formulaires sur le millésime TDFC 2027 (3e épreuve DGFiP)"
            >
              <Sparkles className="w-3 h-3" />
              Voir TDFC 2027
            </button>
          )}
          {msg && (
            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-pistache-50 border border-pistache-300 text-[11px] font-medium text-pistache-900 max-w-md truncate">
              <CheckCircle2 className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
              <span className="truncate">{msg}</span>
              <button onClick={() => setMsg('')} className="cursor-pointer opacity-60 hover:opacity-100">
                <X className="w-3 h-3" />
              </button>
            </span>
          )}
        </div>

        {/* Requested Primary Actions: Aperçu, Imprimer, Envoyer EDI-TDFC */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handleOpenPreview}
            disabled={selectedCodes.length === 0}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 hover:bg-[#f5f8f1] text-xs font-semibold cursor-pointer disabled:opacity-40"
          >
            <Eye className="w-3.5 h-3.5 text-pistache-700" />
            Aperçu ({selectedCodes.length})
          </button>
          <button
            onClick={handlePrintPdf}
            disabled={selectedCodes.length === 0}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 hover:bg-pistache-100 text-xs font-semibold cursor-pointer disabled:opacity-40"
          >
            <Printer className="w-3.5 h-3.5 text-pistache-700" />
            Imprimer
          </button>
          {selectedCodes.length > 0 && (
            <a
              href={pdfDownloadUrl}
              download
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 text-xs font-semibold hover:bg-pistache-200"
            >
              <Download className="w-3.5 h-3.5" />
              PDF
            </a>
          )}
          <button
            onClick={() => setEdiModalOpen(true)}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-semibold hover:opacity-90 cursor-pointer shadow-xs"
          >
            <ShieldCheck className="w-3.5 h-3.5" />
            Contrôler & Télétransmettre (EDI)
          </button>
          <button
            onClick={handleSendEdiTdfc}
            disabled={sendingEdi || selectedEdiCount === 0}
            title="Génère le fichier EDIFACT sur ce poste, sans l'envoyer"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white dark:bg-forest-900 border border-[#14291a] dark:border-pistache-400 text-[#14291a] dark:text-pistache-300 text-xs font-semibold hover:bg-[#f5f8f1] cursor-pointer disabled:opacity-40"
          >
            <Send className="w-3.5 h-3.5" />
            {sendingEdi ? 'Génération...' : `Générer le fichier EDI (${selectedEdiCount})`}
          </button>
        </div>
      </div>

      {/* TDFC 2027 Evolution Banner */}
      {effectiveMillesime >= 2027 && (
        <div className="px-4 py-2.5 rounded-2xl bg-emerald-50/90 dark:bg-emerald-950/35 border border-emerald-200 dark:border-emerald-800/70 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-600 text-white text-[10px] font-extrabold tracking-wide">
              <Sparkles className="w-3 h-3" />
              TDFC 2027 • 3e ÉPREUVE
            </span>
            <span className="font-semibold text-[#14291a] dark:text-emerald-100">
              {new2027Forms.length} nouveaux imprimés ({new2027Forms.map((f: any) => f.code).join(', ')}) •{' '}
              {modified2027Count} liasses mises à jour (ET27V05 v26.00)
            </span>
            {fy.millesime !== effectiveMillesime && (
              <span className="text-[11px] text-emerald-800 dark:text-emerald-300">
                (simulation sur les comptes de l'exercice {fy.millesime})
              </span>
            )}
          </div>
          {new2027Forms.length > 0 && (
            <div className="flex items-center gap-1.5 flex-wrap">
              {new2027Forms.map((nf: any) => (
                <button
                  key={nf.code}
                  type="button"
                  onClick={() => {
                    handleJumpToFormPage(nf.code)
                    setRightTab('CASES')
                  }}
                  className="num px-2 py-0.5 rounded-lg bg-white dark:bg-forest-900 border border-emerald-300 dark:border-emerald-700 text-emerald-800 dark:text-emerald-300 hover:bg-emerald-100 text-[11px] font-bold cursor-pointer"
                >
                  + {nf.code}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {catalog.set_aside_overrides?.length > 0 && (
        <div className="px-4 py-2.5 rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-300 dark:border-amber-800 text-xs text-amber-900 dark:text-amber-200 space-y-1">
          <div className="font-semibold">
            Corrections manuelles non appliquées : ces cases désignent autre chose sur les imprimés officiels. Saisissez-les de nouveau si elles restent utiles.
          </div>
          {catalog.set_aside_overrides.map((o: any) => (
            <div key={`${o.form_code}-${o.zone_code}-${o.millesime}`} className="flex flex-wrap items-center gap-2">
              <span className="num">
                {o.form_code}, ancienne case {o.former_zone} ({o.millesime}) : {o.value}
                {o.reason && ` — ${o.reason}`}
              </span>
              <button type="button" onClick={() => handleDropSetAside(o)} className="underline font-semibold cursor-pointer">
                Retirer
              </button>
            </div>
          ))}
        </div>
      )}

      {/* EDI-TDFC Receipt Banner if just sent */}
      {ediReceipt && (
        <div className="p-3.5 rounded-2xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-400 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2.5">
            <ShieldCheck className="w-5 h-5 text-pistache-700 shrink-0" />
            <div>
              <div className="font-bold text-[#14291a] dark:text-white">
                Fichier EDI-TDFC généré, non transmis. Réf. <span className="num">{ediReceipt.interchange_ref}</span>
              </div>
              <div className="text-[11px] text-[#5c7361] dark:text-slate-300">
                {ediReceipt.form_code}. Le dépôt se fait par votre partenaire EDI.
              </div>
              {ediReceipt.warnings?.length > 0 && (
                <ul className="mt-1.5 list-disc pl-4 text-[11px] text-amber-800 dark:text-amber-300">
                  {ediReceipt.warnings.map((w: string) => <li key={w}>{w}</li>)}
                </ul>
              )}
            </div>
          </div>
          <button
            onClick={onGoToEdi}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer"
          >
            Suivre dans Télétransmission EDI <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* 2-Column Split: Left = Regime-Filtered Form Selector Checklist, Right = Real CERFA Preview / Multi-Page PDF / Retraitements */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
        {/* LEFT: Selectable CERFA Forms List for Active Tax Regime */}
        <div className="xl:col-span-5 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
          <div className="px-4 py-3 border-b border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-800/50 flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-bold text-[#14291a] dark:text-white">
              Formulaires du dossier ({selectedCodes.length}/{catalog.forms.length})
            </span>
            <div className="flex items-center gap-1 text-[11px]">
              <button onClick={selectMandatory} className="px-2 py-0.5 rounded-lg bg-pistache-100 text-pistache-900 font-semibold cursor-pointer">
                Obligatoires
              </button>
              <button onClick={selectAll} className="px-2 py-0.5 rounded-lg bg-[#eef3e8] text-[#445949] font-semibold cursor-pointer">
                Tout
              </button>
              <button onClick={selectNone} className="px-2 py-0.5 rounded-lg bg-slate-100 text-slate-600 font-semibold cursor-pointer">
                Aucun
              </button>
            </div>
          </div>

          <div className="max-h-[680px] overflow-y-auto divide-y divide-[#eef3e8] dark:divide-forest-800">
            {formsByCategory.map((group) => (
              <div key={group.category} className="p-2.5 space-y-1">
                <div className="px-2 py-1 text-[10px] font-bold uppercase tracking-wider text-[#7a8f7e]">
                  {group.label} ({group.items.length})
                </div>
                {group.items.map((f: any) => {
                  const checked = selectedCodes.includes(f.code)
                  const isActive = activeFormCode === f.code && (rightTab === 'PDF' || rightTab === 'CASES')
                  return (
                    <div
                      key={f.code}
                      className={`flex items-center gap-2 px-2.5 py-2 rounded-xl border transition ${
                        isActive
                          ? 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-500'
                          : 'border-transparent hover:bg-[#f7faf3] dark:hover:bg-forest-800/60'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => toggleCode(f.code)}
                        aria-label={`Sélectionner ${f.code}`}
                        className="text-pistache-700 dark:text-pistache-400 cursor-pointer shrink-0"
                      >
                        {checked ? <CheckSquare className="w-4 h-4" /> : <Square className="w-4 h-4 text-slate-400" />}
                      </button>

                      <button
                        type="button"
                        onClick={() => handleJumpToFormPage(f.code)}
                        className="flex-1 text-left min-w-0 cursor-pointer"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="truncate">
                            <span className="num font-bold text-xs text-pistache-800 dark:text-pistache-300 mr-1.5">
                              {f.code}
                            </span>
                            <span className="text-xs font-medium text-[#14291a] dark:text-slate-100">
                              {f.title}
                            </span>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            {f.is_new_2027 && (
                              <span
                                title="Nouveau formulaire introduit au millésime TDFC 2027 (3e épreuve DGFiP)"
                                className="px-1.5 py-0.5 rounded bg-emerald-600 text-white text-[9px] font-bold"
                              >
                                Nouveau 2027
                              </span>
                            )}
                            {!f.is_new_2027 && f.is_modified_2027 && (
                              <span
                                title="Formulaire mis à jour pour le millésime TDFC 2027 (nouvelles cases ou suppressions)"
                                className="px-1.5 py-0.5 rounded bg-sky-100 dark:bg-sky-900/40 text-sky-800 dark:text-sky-300 text-[9px] font-bold"
                              >
                                Maj 2027
                              </span>
                            )}
                            {f.overrides_count > 0 && (
                              <span
                                title={`${f.overrides_count} case(s) surchargée(s) manuellement`}
                                className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 text-[9px] font-bold"
                              >
                                {f.overrides_count} mod.
                              </span>
                            )}
                            {f.mandatory && (
                              <span className="px-1.5 py-0.5 rounded bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 text-[9px] font-bold">
                                Oblig.
                              </span>
                            )}
                            {f.edi_tdfc_eligible && (
                              <span className="px-1.5 py-0.5 rounded bg-[#14291a] text-pistache-300 text-[9px] font-bold">
                                EDI
                              </span>
                            )}
                          </div>
                        </div>
                        <div className="flex items-center justify-between text-[10px] text-[#7a8f7e] mt-0.5">
                          <span>{f.cerfa_full}</span>
                          <span className="num font-semibold text-[#445949] dark:text-slate-300">{f.summary_value}</span>
                        </div>
                      </button>
                    </div>
                  )
                })}
              </div>
            ))}
          </div>
        </div>

        {/* RIGHT: Multi-Page Print PDF Preview (no left thumbnails sidebar) / Extracomptable Adjustments */}
        <div className="xl:col-span-7 space-y-3">
          <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-xs">
            <button
              onClick={handleOpenPreview}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                rightTab === 'PDF' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
              }`}
            >
              <Eye className="w-3.5 h-3.5" /> Aperçu PDF Multi-Pages ({selectedCodes.length})
            </button>
            <button
              onClick={() => setRightTab('CASES')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                rightTab === 'CASES' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
              }`}
            >
              <Table2 className="w-3.5 h-3.5" /> Cases & Drill-down ({activeFormObj?.code || 'CERFA'})
            </button>
            <button
              onClick={() => setRightTab('RETRAITEMENTS')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                rightTab === 'RETRAITEMENTS' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
              }`}
            >
              <SlidersHorizontal className="w-3.5 h-3.5" /> Retraitements 2058-A / 2069
            </button>
          </div>

          {rightTab === 'PDF' && (
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
              <div className="px-4 py-2.5 border-b border-[#eef3e8] dark:border-forest-800 flex items-center justify-between text-xs">
                <span className="font-bold">
                  Aperçu PDF CERFA officiel — {selectedCodes.length} formulaire(s) sélectionné(s)
                </span>
                <div className="flex items-center gap-2">
                  <button
                    onClick={handlePrintPdf}
                    className="inline-flex items-center gap-1 px-3 py-1 rounded-lg bg-[#14291a] text-white font-semibold cursor-pointer"
                  >
                    <Printer className="w-3.5 h-3.5" /> Imprimer la liasse
                  </button>
                  <a
                    href={pdfDownloadUrl}
                    download
                    className="inline-flex items-center gap-1 px-3 py-1 rounded-lg bg-pistache-600 text-white font-semibold"
                  >
                    <Download className="w-3.5 h-3.5" /> Télécharger PDF
                  </a>
                </div>
              </div>
              {pdfLoading ? (
                <div className="p-10 text-center text-xs text-[#5c7361]">Génération du PDF CERFA officiel ({selectedCodes.length} formulaires)...</div>
              ) : pdfBlobUrl ? (
                <iframe
                  key={`${pdfBlobUrl}-${pdfPageNum}`}
                  ref={iframeRef}
                  src={`${pdfBlobUrl}#page=${pdfPageNum}&navpanes=0&toolbar=1&view=FitH`}
                  title="Aperçu Plaquette & Liasse CERFA PDF"
                  className="w-full h-[680px] bg-slate-100"
                />
              ) : (
                <div className="p-10 text-center text-xs text-[#5c7361]">
                  Cochez au moins un formulaire à gauche pour afficher l'aperçu des pages.
                </div>
              )}
            </div>
          )}

          {rightTab === 'CASES' && activeFormObj && (
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden shadow-xs">
              <div className="px-4 py-3 border-b border-[#eef3e8] dark:border-forest-800 bg-[#fafcf8] dark:bg-forest-800/50 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="num px-2 py-0.5 rounded-lg bg-[#14291a] text-pistache-300 font-bold">
                      {activeFormObj.code}
                    </span>
                    <span className="font-bold text-[#14291a] dark:text-white">{activeFormObj.title}</span>
                    {activeFormObj.is_new_2027 && (
                      <span className="px-2 py-0.5 rounded-full bg-emerald-600 text-white text-[10px] font-bold">
                        Nouveau 2027
                      </span>
                    )}
                    {!activeFormObj.is_new_2027 && activeFormObj.is_modified_2027 && (
                      <span className="px-2 py-0.5 rounded-full bg-sky-100 dark:bg-sky-900/40 text-sky-800 dark:text-sky-300 text-[10px] font-bold">
                        Mis à jour 2027
                      </span>
                    )}
                    {activeFormObj.overrides_count > 0 && (
                      <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-bold">
                        {activeFormObj.overrides_count} surcharge(s)
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-[#5c7361] mt-0.5">
                    {activeFormObj.drilldown_supported
                      ? 'Cliquez sur une ligne pour consulter le détail des comptes PCG et saisir une surcharge manuelle (mise à jour auto du PDF).'
                      : `${activeFormObj.cerfa_full} — Formulaire de synthèse (sélectionnez un tableau 2050–2053, 2033-A..G, 2065, 2035 ou 2072 pour le drill-down PCG).`}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {activeFormObj.category === 'PLAQUETTE' && (
                    <button
                      type="button"
                      onClick={() => {
                        handleJumpToFormPage(activeFormObj.code)
                        setRightTab('PDF')
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-[11px] font-semibold cursor-pointer hover:opacity-90"
                    >
                      <Eye className="w-3 h-3" /> Aperçu PDF mis en page
                    </button>
                  )}
                  <span className="num font-bold text-pistache-800 dark:text-pistache-300">{activeFormObj.summary_value}</span>
                </div>
              </div>

              <div className="overflow-x-auto max-h-[640px] overflow-y-auto">
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase tracking-wider text-[#5c7361] sticky top-0">
                    <tr>
                      {(() => {
                        const rawCols: string[] = activeFormObj.columns || ['Case', 'Libellé', 'Montant']
                        const firstRowColsLen = activeFormObj.rows?.[0]?.cols?.length ?? 1
                        const displayCols =
                          rawCols.length < firstRowColsLen + 2
                            ? [activeFormObj.category === 'PLAQUETTE' ? 'Réf.' : 'Case', ...rawCols]
                            : rawCols
                        return displayCols.map((col: string, i: number) => (
                          <th
                            key={i}
                            className={`px-3 py-2.5 ${
                              i >= 2 && activeFormObj.category !== 'PLAQUETTE' ? 'text-right' : 'text-left'
                            }`}
                          >
                            {col}
                          </th>
                        ))
                      })()}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {(activeFormObj.rows || []).map((row: any, idx: number) => {
                      const clickable = Boolean(activeFormObj.drilldown_supported && row.code)
                      return (
                        <tr
                          key={`${row.code}-${idx}`}
                          onClick={() => clickable && setDrawerTarget({ formCode: activeFormObj.code, zoneCode: String(row.code) })}
                          className={`transition-colors group ${
                            clickable ? 'cursor-pointer' : ''
                          } ${
                            row.is_overridden
                              ? 'bg-amber-50/70 dark:bg-amber-950/20 hover:bg-amber-100/70'
                              : row.tag_2027 === 'NOUVEAU_2027'
                                ? 'bg-emerald-50/60 dark:bg-emerald-950/20 hover:bg-emerald-100/60'
                                : row.is_total
                                  ? 'bg-[#f4f8ee] dark:bg-forest-800/50 font-bold hover:bg-pistache-100/60'
                                  : clickable
                                    ? 'hover:bg-[#f4f8ee]/60 dark:hover:bg-forest-800/40'
                                    : ''
                          }`}
                        >
                          <td className="px-3 py-2 num font-bold text-pistache-800 dark:text-pistache-300 whitespace-nowrap">
                            <span className="inline-flex items-center gap-1.5">
                              <span className="px-1.5 py-0.5 rounded bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[11px]">
                                {row.code}
                              </span>
                            </span>
                          </td>
                          <td className="px-3 py-2 text-[#14291a] dark:text-slate-100">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span>{row.label}</span>
                              {row.tag_2027 === 'NOUVEAU_2027' && (
                                <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-emerald-600 text-white text-[9px] font-bold">
                                  Nouveau 2027
                                </span>
                              )}
                              {row.is_overridden && (
                                <span
                                  title={row.override_reason || 'Surcharge manuelle'}
                                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-200/80 text-amber-950 text-[9px] font-bold"
                                >
                                  <SlidersHorizontal className="w-2.5 h-2.5" />
                                  {row.override_reason ? row.override_reason : 'Surchargée'}
                                </span>
                              )}
                              {clickable && (
                                <span className="inline-flex items-center gap-0.5 text-[10px] text-pistache-700 dark:text-pistache-400 opacity-0 group-hover:opacity-100 font-semibold">
                                  <Search className="w-3 h-3" /> Détail PCG
                                </span>
                              )}
                            </div>
                          </td>
                          {(row.cols || []).map((cVal: string, ci: number) => {
                            const strVal = String(cVal ?? '')
                            const isNumeric = /(?:€|%|ETP)$/.test(strVal.trim()) && strVal.trim().length <= 24
                            return (
                              <td
                                key={ci}
                                className={`px-3 py-2 align-top ${
                                  isNumeric
                                    ? 'text-right num whitespace-nowrap'
                                    : 'text-left whitespace-normal leading-relaxed text-[#2c3e30] dark:text-slate-200'
                                }`}
                              >
                                {strVal}
                              </td>
                            )
                          })}
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {rightTab === 'RETRAITEMENTS' && adjForm && (
            <form
              onSubmit={handleSaveAdj}
              className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4 text-xs shadow-xs"
            >
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-sm font-bold">Retraitements Extracomptables (2058-A, 2572-SD, 2069-A/M, 2067-SD)</h2>
                  <p className="text-[11px] text-[#5c7361]">
                    Toute modification recalcule instantanément les formulaires CERFA, le PDF et le flux EDI-TDFC.
                  </p>
                </div>
                <button
                  type="submit"
                  className="px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer"
                >
                  Enregistrer & Recalculer
                </button>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
                {[
                  ['reintegrations_fiscales', 'Réintégrations 2058-A (€)'],
                  ['deductions_fiscales', 'Déductions 2058-A (€)'],
                  ['deficits_anterieurs', 'Déficits antérieurs imputés (€)'],
                  ['acomptes_is_verses', 'Acomptes IS versés 2571 (€)'],
                  ['depenses_cir_personnel', 'Dépenses CIR Personnel 2069-A (€)'],
                  ['depenses_cii_pme', 'Dépenses CII PME 2069-A (€)'],
                  ['dons_mecenat', 'Dons Mécénat 2069-M (€)'],
                  ['frais_reception', 'Frais réception 2067-SD (€)'],
                  ['cadeaux_clients', 'Cadeaux clients 2067-SD (€)'],
                  ['effectif_moyen', 'Effectif moyen (annexe, liasse)'],
                ].map(([key, label]) => (
                  <div key={key}>
                    <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">{label}</label>
                    <input
                      type="number"
                      step={key === 'effectif_moyen' ? '1' : '0.01'}
                      value={adjForm[key] ?? 0}
                      onChange={(e) => setAdjForm({ ...adjForm, [key]: (key === 'effectif_moyen' ? parseInt(e.target.value, 10) : parseFloat(e.target.value)) || 0 })}
                      className="w-full num px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                    />
                  </div>
                ))}
              </div>
            </form>
          )}
        </div>
      </div>
      <LiasseZoneDrawer
        open={Boolean(drawerTarget)}
        companyId={company.id}
        fiscalYearId={fy.id}
        millesime={effectiveMillesime}
        formCode={drawerTarget?.formCode || ''}
        zoneCode={drawerTarget?.zoneCode || ''}
        regime={company.tax_regime}
        taxSystem={company.tax_system}
        onClose={() => setDrawerTarget(null)}
        onNavigateZone={(fc, zc) => {
          setActiveFormCode(fc)
          setDrawerTarget({ formCode: fc, zoneCode: zc })
        }}
        onOverrideChanged={async (_res, action) => {
          await load(true)
          setMsg(
            action === 'SAVED'
              ? `Surcharge enregistrée sur ${drawerTarget?.formCode} case ${drawerTarget?.zoneCode} — CERFA & PDF recalculés ✓`
              : `Surcharge réinitialisée sur ${drawerTarget?.formCode} case ${drawerTarget?.zoneCode} ✓`
          )
        }}
      />
      <EdiTransmitModal
        open={ediModalOpen}
        company={company}
        fy={fy}
        flowType="TDFC"
        millesimeOverride={effectiveMillesime}
        selectedForms={selectedEdiCodes.length > 0 ? selectedEdiCodes : undefined}
        onClose={() => setEdiModalOpen(false)}
        onTransmissionSuccess={(tx) => {
          setMsg(`Télétransmission ${tx.partner} (${tx.status}) enregistrée — Suivi ${tx.external_tracking_id} ✓`)
        }}
      />
    </div>
  )
}
