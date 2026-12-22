import React, { useEffect, useState } from 'react'
import {
  X,
  ShieldCheck,
  ShieldAlert,
  AlertTriangle,
  CheckCircle2,
  FileCode2,
  Download,
  Send,
  RefreshCw,
  Settings2,
  History,
  Lock,
  Save,
  Upload,
} from 'lucide-react'
import { api } from '../api/client'
import {
  Company,
  EdiConfigDto,
  EdificasTransmission,
  EdificasValidationReport,
  FiscalYear,
} from '../types'

interface Props {
  open: boolean
  company: Company
  fy: FiscalYear
  flowType: 'TDFC' | 'TVA'
  millesimeOverride?: number
  selectedForms?: string[]
  periodLabel?: string
  onClose: () => void
  onTransmissionSuccess?: (tx: EdificasTransmission) => void
}

function statusPill(status: string, kind?: string) {
  if (kind === 'SIMULATION') {
    return {
      label: "SIMULATION, RIEN N'A ÉTÉ ENVOYÉ",
      cls: 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-forest-800 dark:text-slate-300 dark:border-forest-700',
    }
  }
  if (kind === 'TEST') {
    return {
      label: 'FICHIER DE TEST',
      cls: 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-forest-800 dark:text-slate-300 dark:border-forest-700',
    }
  }
  const s = (status || '').toUpperCase()
  if (s === 'ACCEPTE_ACS') {
    return {
      label: 'ACCEPTÉ (ACS)',
      cls: 'bg-pistache-100 text-pistache-900 border-pistache-300 dark:bg-pistache-500/20 dark:text-pistache-300 dark:border-pistache-500/40',
    }
  }
  if (s === 'REJETE_ARS') {
    return {
      label: 'REJETÉ (ARS)',
      cls: 'bg-red-100 text-red-800 border-red-300 dark:bg-red-950/60 dark:text-red-300 dark:border-red-800',
    }
  }
  if (s === 'ENVOYE_ADS') {
    return {
      label: 'ENVOYÉ (ADS)',
      cls: 'bg-amber-100 text-amber-900 border-amber-300 dark:bg-amber-950/50 dark:text-amber-300 dark:border-amber-800',
    }
  }
  if (s === 'DEPOT_A_VERIFIER') {
    return {
      label: 'DÉPÔT NON CONFIRMÉ',
      cls: 'bg-red-100 text-red-800 border-red-300 dark:bg-red-950/60 dark:text-red-300 dark:border-red-800',
    }
  }
  return {
    label: 'BROUILLON (.EDI)',
    cls: 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-forest-800 dark:text-slate-300 dark:border-forest-700',
  }
}

export const EdiTransmitModal: React.FC<Props> = ({
  open,
  company,
  fy,
  flowType,
  millesimeOverride,
  selectedForms,
  periodLabel,
  onClose,
  onTransmissionSuccess,
}) => {
  const effectiveMillesime = millesimeOverride ?? fy.millesime
  const [modalTab, setModalTab] = useState<'VALIDATE' | 'EDI_FILE' | 'HISTORY' | 'CONFIG'>('VALIDATE')
  const [report, setReport] = useState<EdificasValidationReport | null>(null)
  const [config, setConfig] = useState<EdiConfigDto | null>(null)
  const [transmissions, setTransmissions] = useState<EdificasTransmission[]>([])
  const [activeDraft, setActiveDraft] = useState<EdificasTransmission | null>(null)
  const [simOutcome, setSimOutcome] = useState<'ACS' | 'ARS'>('ACS')
  const [busy, setBusy] = useState<string>('')
  const [syncingId, setSyncingId] = useState<number | null>(null)
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')

  // Config form state
  const [cfgScope, setCfgScope] = useState<'CABINET' | 'DOSSIER'>('CABINET')
  const [cfgPartner, setCfgPartner] = useState<'JEDECLARE' | 'NET_DECLARATION'>('JEDECLARE')
  const [cfgEnv, setCfgEnv] = useState<'SANDBOX' | 'PRODUCTION'>('SANDBOX')
  const [cfgUrl, setCfgUrl] = useState('')
  const [cfgLogin, setCfgLogin] = useState('')
  const [cfgPassword, setCfgPassword] = useState('')
  const [cfgSenderSiret, setCfgSenderSiret] = useState('')
  const [cfgPartnerNum, setCfgPartnerNum] = useState('')
  const [cfgRofTdfc, setCfgRofTdfc] = useState('IS1')
  const [cfgRofTva, setCfgRofTva] = useState('TVA1')
  const [cfgEditorName, setCfgEditorName] = useState('ZLCOMPTA SAS')
  const [cfgSoftwareName, setCfgSoftwareName] = useState('ZLCompta')
  const [cfgSoftwareVersion, setCfgSoftwareVersion] = useState('300')
  const [cfgSoftwareRevision, setCfgSoftwareRevision] = useState('01')
  const [cfgAttestTdfc, setCfgAttestTdfc] = useState('EN-COURS-TDFC-2027')
  const [cfgAttestTva, setCfgAttestTva] = useState('EN-COURS-TVA-2027')
  const [cfgTestIndicator, setCfgTestIndicator] = useState(true)
  const [returnVerifyResult, setReturnVerifyResult] = useState<any>(null)

  const syncConfigForm = (c: EdiConfigDto) => {
    setConfig(c)
    setCfgScope(c.company_id ? 'DOSSIER' : 'CABINET')
    setCfgPartner(c.partner)
    setCfgEnv(c.environment)
    setCfgUrl(c.endpoint_url || '')
    setCfgLogin(c.login || '')
    setCfgPassword('')
    setCfgSenderSiret(c.sender_siret || '')
    setCfgPartnerNum(c.partner_number || '')
    setCfgRofTdfc(c.default_rof_tdfc || 'IS1')
    setCfgRofTva(c.default_rof_tva || 'TVA1')
    setCfgEditorName(c.editor_name || 'ZLCOMPTA SAS')
    setCfgSoftwareName(c.software_name || 'ZLCompta')
    setCfgSoftwareVersion(c.software_version || '300')
    setCfgSoftwareRevision(c.software_revision || '01')
    setCfgAttestTdfc(c.attestation_tdfc || 'EN-COURS-TDFC-2027')
    setCfgAttestTva(c.attestation_tva || 'EN-COURS-TVA-2027')
    setCfgTestIndicator(c.test_indicator ?? true)
  }

  const refreshAll = async () => {
    if (!open) return
    setBusy('loading')
    setErrMsg('')
    try {
      const [valRes, txs] = await Promise.all([
        api.validateEdificas({
          company_id: company.id,
          fiscal_year_id: fy.id,
          flow_type: flowType,
          millesime: effectiveMillesime,
          selected_forms: flowType === 'TDFC' && selectedForms?.length ? selectedForms : undefined,
          period_label: periodLabel,
        }),
        api.listEdificasTransmissions(company.id, flowType),
      ])
      setReport(valRes)
      if (valRes.config) syncConfigForm(valRes.config)
      setTransmissions(txs)
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors du contrôle pré-envoi EDIFICAS.')
    } finally {
      setBusy('')
    }
  }

  useEffect(() => {
    if (open) {
      setModalTab('VALIDATE')
      setActiveDraft(null)
      setMsg('')
      setErrMsg('')
      refreshAll()
    }
  }, [open, company.id, fy.id, flowType, effectiveMillesime])

  if (!open) return null

  const handleBuildDraft = async () => {
    setBusy('build')
    setErrMsg('')
    setMsg('')
    try {
      const res = await api.buildEdificas({
        company_id: company.id,
        fiscal_year_id: fy.id,
        flow_type: flowType,
        millesime: effectiveMillesime,
        selected_forms: flowType === 'TDFC' && selectedForms?.length ? selectedForms : undefined,
        period_label: periodLabel,
      })
      setActiveDraft(res.transmission)
      setModalTab('EDI_FILE')
      setMsg(
        `Fichier ${res.transmission.edi_filename} généré (${res.segment_count} segments EDIFACT/EDIFICAS) en statut BROUILLON ✓`
      )
      const txs = await api.listEdificasTransmissions(company.id, flowType)
      setTransmissions(txs)
    } catch (err: any) {
      setErrMsg(err.message || 'Génération du fichier .edi bloquée.')
    } finally {
      setBusy('')
    }
  }

  const handleSend = async (draftId?: number) => {
    setBusy('send')
    setErrMsg('')
    setMsg('')
    try {
      const res = await api.sendEdificas({
        company_id: company.id,
        fiscal_year_id: fy.id,
        flow_type: flowType,
        millesime: effectiveMillesime,
        selected_forms: flowType === 'TDFC' && selectedForms?.length ? selectedForms : undefined,
        period_label: periodLabel,
        transmission_id: draftId,
      })
      const tx: EdificasTransmission = res.transmission
      setActiveDraft(tx)
      setModalTab('HISTORY')
      setMsg(
        tx.transmission_kind === 'SIMULATION'
          ? `Simulation ${tx.partner} terminée : rien n'a été envoyé à la DGFiP. Suivi ${tx.external_tracking_id}.`
          : `Dépôt ${tx.partner} : ${tx.status_label || tx.status}. Suivi ${tx.external_tracking_id}.`
      )
      const txs = await api.listEdificasTransmissions(company.id, flowType)
      setTransmissions(txs)
      onTransmissionSuccess?.(tx)
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la télétransmission EDI.')
      // Un dépôt non confirmé reste dans l'historique, avec son statut
      api.listEdificasTransmissions(company.id, flowType).then(setTransmissions).catch(() => {})
    } finally {
      setBusy('')
    }
  }

  const handleSyncAck = async (txId: number) => {
    setSyncingId(txId)
    setErrMsg('')
    setMsg('')
    try {
      const res = await api.syncEdificasAck(
        txId,
        config?.environment === 'SANDBOX' ? simOutcome : undefined
      )
      const updated: EdificasTransmission = res.transmission
      setTransmissions((prev) => prev.map((t) => (t.id === txId ? updated : t)))
      setMsg(
        `Compte rendu ${res.ack.type} reçu (${updated.status})${
          res.ack.dgfip_ref ? ` — Réf. DGFiP ${res.ack.dgfip_ref}` : ''
        }`
      )
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la récupération du compte rendu DGFiP.')
    } finally {
      setSyncingId(null)
    }
  }

  const handleVerifyReturnFile = async (e: React.ChangeEvent<HTMLInputElement>, txId?: number) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    setBusy('verify_return')
    setErrMsg('')
    setMsg('')
    try {
      const res = await api.verifyEdificasReturn(f, txId)
      setReturnVerifyResult(res.parsed)
      const autackLabel = res.parsed.autack?.has_autack
        ? res.parsed.autack.valid
          ? 'AUTACK RSA-SHA256 VALIDE ✓'
          : 'AUTACK INVALIDE ✗'
        : 'Sans signature AUTACK'
      setMsg(`Retour ${res.parsed.return_type} analysé (${res.parsed.status}) — ${autackLabel}`)
      if (res.transmission) {
        setTransmissions((prev) => prev.map((t) => (t.id === res.transmission.id ? res.transmission : t)))
      }
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la vérification du fichier retour .edi.')
    } finally {
      setBusy('')
    }
  }

  const handleSaveConfig = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy('config')
    setErrMsg('')
    setMsg('')
    try {
      const saved = await api.saveEdificasConfig({
        company_id: cfgScope === 'DOSSIER' ? company.id : null,
        partner: cfgPartner,
        environment: cfgEnv,
        endpoint_url: cfgUrl,
        login: cfgLogin,
        password: cfgPassword || undefined,
        sender_siret: cfgSenderSiret,
        partner_number: cfgPartnerNum,
        default_rof_tdfc: cfgRofTdfc,
        default_rof_tva: cfgRofTva,
        editor_name: cfgEditorName,
        software_name: cfgSoftwareName,
        software_version: cfgSoftwareVersion,
        software_revision: cfgSoftwareRevision,
        attestation_tdfc: cfgAttestTdfc,
        attestation_tva: cfgAttestTva,
        test_indicator: cfgTestIndicator,
      })
      syncConfigForm(saved)
      setMsg(
        `Configuration ${saved.partner} (${saved.environment}) enregistrée avec mot de passe chiffré (${saved.scope}) ✓`
      )
      await refreshAll()
    } catch (err: any) {
      setErrMsg(err.message || 'Erreur lors de la sauvegarde de la configuration EDI.')
    } finally {
      setBusy('')
    }
  }

  const isValid = Boolean(report?.is_valid)
  const partnerLabel =
    (config?.partner || 'JEDECLARE') === 'NET_DECLARATION' ? 'Net-Déclaration' : 'jedeclare.com'

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-4xl max-h-[90vh] bg-white dark:bg-forest-900 rounded-2xl border border-[#dce6d2] dark:border-forest-700 shadow-2xl flex flex-col overflow-hidden"
      >
        {/* Header */}
        <div className="px-6 py-4 bg-[#fafcf8] dark:bg-forest-950 border-b border-[#e6ece0] dark:border-forest-800 flex items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <span className="px-2.5 py-0.5 rounded-lg bg-[#14291a] text-pistache-300 text-xs font-extrabold">
                EDI-{flowType}
              </span>
              <h2 className="text-base font-bold text-[#14291a] dark:text-white">
                Contrôle & Télétransmission EDIFICAS — {company.name}
              </h2>
              <span className="px-2 py-0.5 rounded-full bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-300 text-[11px] font-bold">
                {partnerLabel} • {config?.environment || 'SANDBOX'}
              </span>
            </div>
            <p className="text-xs text-[#5c7361] mt-1">
              Norme EDIFACT UNOL:3 (ISO-8859-15) / INFENT TD2701 (ET27V05 v26.00) • Millésime {effectiveMillesime} • SIREN{' '}
              <span className="num font-semibold">{company.siren}</span>
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-xl hover:bg-black/5 dark:hover:bg-white/10 text-[#5c7361] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Navigation Tabs */}
        <div className="px-6 pt-3 pb-2 border-b border-[#eef3e8] dark:border-forest-800 bg-white dark:bg-forest-900 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
            <button
              type="button"
              onClick={() => setModalTab('VALIDATE')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                modalTab === 'VALIDATE'
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                  : 'text-[#5c7361]'
              }`}
            >
              {isValid ? (
                <ShieldCheck className="w-3.5 h-3.5 text-pistache-600" />
              ) : (
                <ShieldAlert className="w-3.5 h-3.5 text-red-600" />
              )}
              1. Contrôle pré-envoi
              {report && report.blocking_errors.length > 0 && (
                <span className="px-1.5 py-0.2 rounded-full bg-red-600 text-white text-[10px] font-bold">
                  {report.blocking_errors.length}
                </span>
              )}
            </button>
            <button
              type="button"
              onClick={() => setModalTab('EDI_FILE')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                modalTab === 'EDI_FILE'
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                  : 'text-[#5c7361]'
              }`}
            >
              <FileCode2 className="w-3.5 h-3.5" />
              2. Fichier .edi brut
            </button>
            <button
              type="button"
              onClick={() => setModalTab('HISTORY')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                modalTab === 'HISTORY'
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                  : 'text-[#5c7361]'
              }`}
            >
              <History className="w-3.5 h-3.5" />
              3. Historique & CR ({transmissions.length})
            </button>
            <button
              type="button"
              onClick={() => setModalTab('CONFIG')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                modalTab === 'CONFIG'
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                  : 'text-[#5c7361]'
              }`}
            >
              <Settings2 className="w-3.5 h-3.5" />
              Configuration Partenaire
            </button>
          </div>

          <button
            type="button"
            onClick={refreshAll}
            disabled={busy === 'loading'}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 text-[11px] font-semibold text-[#445949] dark:text-slate-200 hover:bg-[#f4f7f0] cursor-pointer"
          >
            <RefreshCw className={`w-3 h-3 ${busy === 'loading' ? 'animate-spin' : ''}`} />
            Recontrôler
          </button>
        </div>

        {/* Alerts */}
        {(msg || errMsg) && (
          <div className="px-6 pt-3 space-y-2 text-xs">
            {msg && (
              <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-pistache-900 dark:text-pistache-200 font-semibold flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0" />
                <span>{msg}</span>
              </div>
            )}
            {errMsg && (
              <div className="p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-300 text-red-800 dark:text-red-200 font-semibold flex items-center gap-2">
                <ShieldAlert className="w-4 h-4 text-red-600 shrink-0" />
                <span>{errMsg}</span>
              </div>
            )}
          </div>
        )}

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-4 text-xs">
          {/* TAB 1: VALIDATION REPORT */}
          {modalTab === 'VALIDATE' && (
            <>
              {!report ? (
                <div className="py-12 text-center text-[#5c7361]">
                  Exécution des contrôles DGFiP pré-envoi (EdiValidatorService)...
                </div>
              ) : (
                <>
                  <div
                    className={`p-4 rounded-2xl border flex flex-wrap items-center justify-between gap-3 ${
                      report.is_valid
                        ? 'bg-pistache-50/80 dark:bg-pistache-500/10 border-pistache-300'
                        : 'bg-red-50/80 dark:bg-red-950/30 border-red-300'
                    }`}
                  >
                    <div className="flex items-center gap-3">
                      {report.is_valid ? (
                        <ShieldCheck className="w-6 h-6 text-pistache-700 shrink-0" />
                      ) : (
                        <ShieldAlert className="w-6 h-6 text-red-600 shrink-0" />
                      )}
                      <div>
                        <div className="text-sm font-bold text-[#14291a] dark:text-white">
                          {report.is_valid
                            ? 'Dossier recevable — Prêt pour génération .edi et télétransmission'
                            : `${report.blocking_errors.length} erreur(s) bloquante(s) — Génération et envoi bloqués`}
                        </div>
                        <div className="text-[11px] text-[#5c7361] mt-0.5">
                          {report.summary.passed_checks}/{report.summary.total_checks} contrôles réussis •{' '}
                          {report.warnings.length} avertissement(s)
                          {report.summary.forms_count ? ` • ${report.summary.forms_count} formulaires` : ''}
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={!report.is_valid || busy !== ''}
                        onClick={handleBuildDraft}
                        className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#14291a] dark:border-pistache-400 text-[#14291a] dark:text-pistache-300 bg-white dark:bg-forest-900 font-bold cursor-pointer hover:bg-[#f4f7f0] disabled:opacity-40 disabled:cursor-not-allowed"
                      >
                        <FileCode2 className="w-3.5 h-3.5" />
                        {busy === 'build' ? 'Génération...' : 'Générer .edi (Brouillon)'}
                      </button>
                      <button
                        type="button"
                        disabled={!report.is_valid || busy !== ''}
                        onClick={() => handleSend()}
                        className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95 disabled:opacity-40 disabled:cursor-not-allowed"
                      >
                        <Send className="w-3.5 h-3.5" />
                        {busy === 'send' ? 'Envoi...' : `Télétransmettre via ${partnerLabel}`}
                      </button>
                    </div>
                  </div>

                  {/* Detailed checks table */}
                  <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
                    <table className="w-full text-xs">
                      <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                        <tr>
                          <th className="px-3 py-2.5 text-left w-28">Code</th>
                          <th className="px-3 py-2.5 text-left">Contrôle DGFiP / EDIFICAS</th>
                          <th className="px-3 py-2.5 text-left">Détail</th>
                          <th className="px-3 py-2.5 text-right w-28">Statut</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                        {report.checks.map((chk) => (
                          <tr
                            key={chk.code}
                            className={
                              !chk.ok && chk.blocking
                                ? 'bg-red-50/70 dark:bg-red-950/30'
                                : !chk.ok
                                  ? 'bg-amber-50/60 dark:bg-amber-950/20'
                                  : ''
                            }
                          >
                            <td className="px-3 py-2 num font-bold text-[#14291a] dark:text-pistache-300 whitespace-nowrap">
                              {chk.code}
                            </td>
                            <td className="px-3 py-2 font-semibold text-[#14291a] dark:text-white">
                              {chk.label}
                              {chk.form && (
                                <span className="ml-1.5 px-1.5 py-0.2 rounded bg-[#eef3e8] dark:bg-forest-800 text-[9px] font-bold text-[#5c7361]">
                                  {chk.form}
                                  {chk.zone ? `:${chk.zone}` : ''}
                                </span>
                              )}
                            </td>
                            <td className="px-3 py-2 text-[#5c7361] dark:text-slate-300">{chk.detail}</td>
                            <td className="px-3 py-2 text-right whitespace-nowrap">
                              {chk.ok ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-900 text-[10px] font-bold">
                                  <CheckCircle2 className="w-3 h-3" /> Conforme
                                </span>
                              ) : chk.blocking ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-red-100 text-red-800 text-[10px] font-bold">
                                  <ShieldAlert className="w-3 h-3" /> Bloquant
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-bold">
                                  <AlertTriangle className="w-3 h-3" /> Alerte
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </>
          )}

          {/* TAB 2: RAW .EDI FILE */}
          {modalTab === 'EDI_FILE' && (
            <div className="space-y-4">
              {!activeDraft ? (
                <div className="p-8 rounded-2xl border border-dashed border-[#dce6d2] dark:border-forest-700 text-center space-y-3">
                  <FileCode2 className="w-8 h-8 text-pistache-600 mx-auto" />
                  <div className="font-bold text-sm text-[#14291a] dark:text-white">
                    Aucun fichier `.edi` généré dans cette session
                  </div>
                  <p className="text-[#5c7361] max-w-md mx-auto">
                    Générez le fichier plat EDIFACT/EDIFICAS (`UNA` / `UNB` / `INFENT` / `MOA` / `UNT` / `UNZ`) pour l’inspecter, le télécharger ou le transmettre.
                  </p>
                  <button
                    type="button"
                    disabled={!isValid || busy !== ''}
                    onClick={handleBuildDraft}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer disabled:opacity-40"
                  >
                    <FileCode2 className="w-4 h-4" />
                    Générer le fichier .edi maintenant
                  </button>
                </div>
              ) : (
                <>
                  <div className="p-4 rounded-2xl bg-[#fafcf8] dark:bg-forest-800/60 border border-[#e6ece0] dark:border-forest-700 flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="font-bold text-sm text-[#14291a] dark:text-white num">
                        {activeDraft.edi_filename}
                      </div>
                      <div className="text-[11px] text-[#5c7361] num mt-0.5">
                        SHA-256 : {activeDraft.edi_sha256?.slice(0, 24)}… • {activeDraft.edi_size_bytes} octets •{' '}
                        {activeDraft.form_code}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <a
                        href={api.getEdificasDownloadUrl(activeDraft.id)}
                        download={activeDraft.edi_filename}
                        className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 font-bold hover:bg-pistache-200"
                      >
                        <Download className="w-3.5 h-3.5" />
                        Télécharger .edi brut
                      </a>
                      {activeDraft.status === 'BROUILLON' && (
                        <button
                          type="button"
                          disabled={busy !== ''}
                          onClick={() => handleSend(activeDraft.id)}
                          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer disabled:opacity-40"
                        >
                          <Send className="w-3.5 h-3.5" />
                          {busy === 'send' ? 'Envoi...' : `Envoyer via ${partnerLabel}`}
                        </button>
                      )}
                    </div>
                  </div>

                  <pre className="p-4 rounded-2xl bg-[#14291a] text-pistache-200 font-mono text-[11px] leading-relaxed overflow-x-auto max-h-[380px] overflow-y-auto border border-forest-800">
                    {activeDraft.edi_content || 'Contenu EDIFICAS indisponible.'}
                  </pre>
                </>
              )}
            </div>
          )}

          {/* TAB 3: HISTORY & ADS / ACS / ARS */}
          {modalTab === 'HISTORY' && (
            <div className="space-y-3">
              {/* Vérificateur de fichier retour .edi (CONTRL / INFENT CR / AUTACK RSA-SHA256) */}
              <div className="p-3.5 rounded-xl bg-[#f4f8ef] dark:bg-forest-800/60 border border-[#dce6d2] dark:border-forest-700 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                      <ShieldCheck className="w-4 h-4 text-pistache-600" />
                      Importer &amp; Vérifier un fichier retour DGFiP / Partenaire (.edi — CONTRL / INFENT CR / AUTACK)
                    </div>
                    <div className="text-[11px] text-[#5c7361]">
                      Décode les rejets CONTRL/CR et vérifie cryptographiquement la signature AUTACK RSA-2048/SHA-256 (clé DGFiP PEDI).
                    </div>
                  </div>
                  <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95 text-[11px]">
                    <Upload className="w-3.5 h-3.5" />
                    {busy === 'verify_return' ? 'Vérification...' : 'Vérifier un retour .edi'}
                    <input
                      type="file"
                      onChange={(e) => handleVerifyReturnFile(e, transmissions[0]?.id)}
                      className="hidden"
                    />
                  </label>
                </div>

                {returnVerifyResult && (
                  <div className="p-2.5 rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 text-[11px] space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-bold text-[#14291a] dark:text-white">
                        Type : {returnVerifyResult.return_type} • Statut : {returnVerifyResult.status}
                      </span>
                      {returnVerifyResult.autack?.has_autack && (
                        <span
                          className={`px-2 py-0.5 rounded-full font-bold text-[10px] ${
                            returnVerifyResult.autack.valid
                              ? 'bg-pistache-100 text-pistache-900'
                              : 'bg-red-100 text-red-800'
                          }`}
                        >
                          {returnVerifyResult.autack.valid
                            ? `AUTACK RSA-SHA256 VALIDE ✓ (${returnVerifyResult.autack.signature_timestamp})`
                            : 'AUTACK INVALIDE ✗'}
                        </span>
                      )}
                    </div>
                    <div className="text-[#5c7361]">{returnVerifyResult.summary}</div>
                    {returnVerifyResult.autack?.detail && (
                      <div className="text-[10px] text-[#5c7361] num">{returnVerifyResult.autack.detail}</div>
                    )}
                  </div>
                )}
              </div>

              {config?.environment === 'SANDBOX' && (
                <div className="p-3 rounded-xl bg-[#fafcf8] dark:bg-forest-800/50 border border-[#dce6d2] dark:border-forest-700 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span className="text-[#445949] dark:text-slate-300 font-medium">
                    Mode <strong>SANDBOX</strong> actif — choisissez le compte rendu DGFiP simulé lors du clic sur « Récupérer CR » :
                  </span>
                  <div className="inline-flex gap-1">
                    <button
                      type="button"
                      onClick={() => setSimOutcome('ACS')}
                      className={`px-2.5 py-1 rounded-lg font-bold cursor-pointer ${
                        simOutcome === 'ACS' ? 'bg-pistache-600 text-white' : 'bg-[#eef3e8] text-[#5c7361]'
                      }`}
                    >
                      ACS (Accepté DGFiP)
                    </button>
                    <button
                      type="button"
                      onClick={() => setSimOutcome('ARS')}
                      className={`px-2.5 py-1 rounded-lg font-bold cursor-pointer ${
                        simOutcome === 'ARS' ? 'bg-red-600 text-white' : 'bg-[#eef3e8] text-[#5c7361]'
                      }`}
                    >
                      ARS (Rejet DGFiP)
                    </button>
                  </div>
                </div>
              )}

              {transmissions.length === 0 ? (
                <div className="py-10 text-center text-[#5c7361]">
                  Aucune transmission EDIFICAS ({flowType}) enregistrée pour ce dossier.
                </div>
              ) : (
                <div className="space-y-3">
                  {transmissions.map((tx) => {
                    const pill = statusPill(tx.status, tx.transmission_kind)
                    return (
                      <div
                        key={tx.id}
                        className="p-4 rounded-2xl border border-[#e6ece0] dark:border-forest-800 bg-white dark:bg-forest-900 space-y-3"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div>
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className={`px-2.5 py-0.5 rounded-full border text-[10px] font-extrabold ${pill.cls}`}>
                                {pill.label}
                              </span>
                              <span className="num font-bold text-[#14291a] dark:text-white">
                                {tx.edi_filename}
                              </span>
                              <span className="px-2 py-0.5 rounded bg-[#eef3e8] dark:bg-forest-800 text-[10px] font-bold text-[#445949] dark:text-slate-300">
                                {tx.partner}
                              </span>
                            </div>
                            <div className="text-[11px] text-[#5c7361] mt-1 num">
                              Suivi : <strong>{tx.external_tracking_id || 'Brouillon local'}</strong> •{' '}
                              {tx.form_code} • {tx.created_at ? new Date(tx.created_at).toLocaleString('fr-FR') : ''}
                            </div>
                            {tx.dgfip_message && (
                              <div className="text-[11px] text-[#14291a] dark:text-slate-200 mt-1">
                                {tx.dgfip_message}
                              </div>
                            )}
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                            <a
                              href={api.getEdificasDownloadUrl(tx.id)}
                              download={tx.edi_filename}
                              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-[#f5f8f1] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 font-semibold hover:bg-pistache-100"
                            >
                              <Download className="w-3.5 h-3.5 text-pistache-700" /> .edi
                            </a>
                            {tx.status === 'BROUILLON' || tx.status === 'DEPOT_A_VERIFIER' ? (
                              <button
                                type="button"
                                disabled={busy !== ''}
                                onClick={() => {
                                  if (
                                    tx.status === 'BROUILLON' ||
                                    window.confirm("Avez-vous vérifié sur le portail du partenaire que cette déclaration n'y figure pas ? La renvoyer pourrait déclarer deux fois.")
                                  )
                                    handleSend(tx.id)
                                }}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-[#14291a] text-white font-bold cursor-pointer"
                              >
                                <Send className="w-3 h-3" /> {tx.status === 'BROUILLON' ? 'Envoyer' : 'Renvoyer'}
                              </button>
                            ) : (
                              <button
                                type="button"
                                disabled={syncingId === tx.id}
                                onClick={() => handleSyncAck(tx.id)}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white font-bold cursor-pointer disabled:opacity-50"
                              >
                                <RefreshCw className={`w-3 h-3 ${syncingId === tx.id ? 'animate-spin' : ''}`} />
                                Récupérer CR (ADS/ACS/ARS)
                              </button>
                            )}
                          </div>
                        </div>

                        {/* Timeline des CR reçus */}
                        {tx.ack_history && tx.ack_history.length > 0 && (
                          <div className="pt-2 border-t border-[#eef3e8] dark:border-forest-800 space-y-1.5">
                            <div className="text-[10px] font-bold uppercase tracking-wider text-[#7a8f7e]">
                              Historique des comptes rendus partenaires & DGFiP
                            </div>
                            {tx.ack_history.map((ack, idx) => (
                              <div
                                key={idx}
                                className="flex flex-wrap items-start justify-between gap-2 p-2 rounded-xl bg-[#fafcf8] dark:bg-forest-950/50 text-[11px]"
                              >
                                <div className="flex items-start gap-2">
                                  <span
                                    className={`px-1.5 py-0.5 rounded font-extrabold text-[10px] ${
                                      ack.type === 'ACS'
                                        ? 'bg-pistache-100 text-pistache-900'
                                        : ack.type === 'ARS'
                                          ? 'bg-red-100 text-red-800'
                                          : 'bg-amber-100 text-amber-900'
                                    }`}
                                  >
                                    {ack.type}
                                  </span>
                                  <div>
                                    <span className="font-semibold text-[#14291a] dark:text-white">{ack.code}</span>{' '}
                                    <span className="text-[#5c7361] dark:text-slate-300">— {ack.message}</span>
                                    {ack.dgfip_ref && (
                                      <span className="ml-1.5 num text-[10px] font-bold text-pistache-700">
                                        ({ack.dgfip_ref})
                                      </span>
                                    )}
                                  </div>
                                </div>
                                <span className="num text-[10px] text-[#7a8f7e] shrink-0">
                                  {new Date(ack.timestamp).toLocaleString('fr-FR')}
                                </span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </div>
          )}

          {/* TAB 4: PARTNER CONFIG */}
          {modalTab === 'CONFIG' && (
            <form onSubmit={handleSaveConfig} className="space-y-4">
              <div className="p-3.5 rounded-xl bg-[#fafcf8] dark:bg-forest-800/50 border border-[#e6ece0] dark:border-forest-700 flex items-center justify-between flex-wrap gap-2">
                <div className="flex items-center gap-2">
                  <Lock className="w-4 h-4 text-pistache-600" />
                  <span className="font-semibold text-[#14291a] dark:text-white">
                    Chiffrement au repos des mots de passe & clés WebService activé
                  </span>
                </div>
                <div className="inline-flex gap-1 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setCfgScope('CABINET')}
                    className={`px-2.5 py-1 rounded-lg font-bold cursor-pointer ${
                      cfgScope === 'CABINET' ? 'bg-[#14291a] text-pistache-300' : 'bg-[#eef3e8] text-[#5c7361]'
                    }`}
                  >
                    Config Cabinet (globale)
                  </button>
                  <button
                    type="button"
                    onClick={() => setCfgScope('DOSSIER')}
                    className={`px-2.5 py-1 rounded-lg font-bold cursor-pointer ${
                      cfgScope === 'DOSSIER' ? 'bg-[#14291a] text-pistache-300' : 'bg-[#eef3e8] text-[#5c7361]'
                    }`}
                  >
                    Spécifique à {company.name}
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                    Partenaire EDI agréé DGFiP
                  </label>
                  <select
                    value={cfgPartner}
                    onChange={(e) => {
                      const p = e.target.value as 'JEDECLARE' | 'NET_DECLARATION'
                      setCfgPartner(p)
                      setCfgUrl(
                        p === 'JEDECLARE'
                          ? 'https://ws.jedeclare.com/v2'
                          : 'https://api.net-declaration.fr/v1'
                      )
                    }}
                    className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-bold"
                  >
                    <option value="JEDECLARE">jedeclare.com (OEC / Infogreffe)</option>
                    <option value="NET_DECLARATION">Net-Déclaration</option>
                  </select>
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Environnement</label>
                  <select
                    value={cfgEnv}
                    onChange={(e) => setCfgEnv(e.target.value as 'SANDBOX' | 'PRODUCTION')}
                    className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 font-bold"
                  >
                    <option value="SANDBOX">SANDBOX (Test local / Recette)</option>
                    <option value="PRODUCTION">PRODUCTION (WebService réel)</option>
                  </select>
                </div>

                <div className="md:col-span-2">
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                    URL Endpoint WebService
                  </label>
                  <input
                    value={cfgUrl}
                    onChange={(e) => setCfgUrl(e.target.value)}
                    placeholder="https://ws.jedeclare.com/v2"
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                    Identifiant / Compte abonné
                  </label>
                  <input
                    value={cfgLogin}
                    onChange={(e) => setCfgLogin(e.target.value)}
                    placeholder="CABINET-ZL-001"
                    className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                    Mot de passe / Clé API {config?.has_password && <span className="text-pistache-700">(déjà enregistré & chiffré)</span>}
                  </label>
                  <input
                    type="password"
                    value={cfgPassword}
                    onChange={(e) => setCfgPassword(e.target.value)}
                    placeholder={config?.has_password ? '•••••••• (laisser vide pour conserver)' : 'Saisir le mot de passe partenaire'}
                    className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                    SIRET Émetteur Cabinet (14 chiffres)
                  </label>
                  <input
                    value={cfgSenderSiret}
                    onChange={(e) => setCfgSenderSiret(e.target.value)}
                    placeholder="89245120300018"
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                    N° Partenaire / Abonné EDI
                  </label>
                  <input
                    value={cfgPartnerNum}
                    onChange={(e) => setCfgPartnerNum(e.target.value)}
                    placeholder="EDI-FR-9901"
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">ROF TDFC par défaut</label>
                  <input
                    value={cfgRofTdfc}
                    onChange={(e) => setCfgRofTdfc(e.target.value)}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">ROF TVA par défaut</label>
                  <input
                    value={cfgRofTva}
                    onChange={(e) => setCfgRofTva(e.target.value)}
                    className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </div>
              </div>

              {/* Cartouche officiel Logiciel & Attestation EDIFICAS (RFF+AUM / RFF+AUN / RFF+AUO) */}
              <div className="p-4 rounded-xl bg-[#f4f8ef] dark:bg-forest-800/50 border border-[#dce6d2] dark:border-forest-700 space-y-3">
                <div className="font-bold text-[#14291a] dark:text-white flex items-center justify-between flex-wrap gap-2">
                  <span>Cartouche Éditeur &amp; Attestation EDIFICAS (segments RFF+AUM / AUN / AUO)</span>
                  <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-white dark:bg-forest-900 border border-[#dce6d2] text-[#445949]">
                    UNOL:3 / INFENT TD2701
                  </span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-4 gap-2.5">
                  <div className="md:col-span-2">
                    <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                      Nom éditeur (RFF+AUM)
                    </label>
                    <input
                      value={cfgEditorName}
                      onChange={(e) => setCfgEditorName(e.target.value)}
                      className="w-full px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                      Logiciel (RFF+AUN)
                    </label>
                    <input
                      value={cfgSoftwareName}
                      onChange={(e) => setCfgSoftwareName(e.target.value)}
                      className="w-full px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950"
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    <div>
                      <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Version</label>
                      <input
                        value={cfgSoftwareVersion}
                        onChange={(e) => setCfgSoftwareVersion(e.target.value)}
                        className="w-full num px-2 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">Rév.</label>
                      <input
                        value={cfgSoftwareRevision}
                        onChange={(e) => setCfgSoftwareRevision(e.target.value)}
                        className="w-full num px-2 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950"
                      />
                    </div>
                  </div>
                  <div className="md:col-span-2">
                    <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                      N° Attestation EDIFICAS TDFC (RFF+AUO)
                    </label>
                    <input
                      value={cfgAttestTdfc}
                      onChange={(e) => setCfgAttestTdfc(e.target.value)}
                      placeholder="Ex: 2027.01.XXXX"
                      className="w-full num px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950"
                    />
                  </div>
                  <div className="md:col-span-2">
                    <label className="block text-[11px] font-semibold text-[#5c7361] mb-1">
                      N° Attestation EDIFICAS TVA (RFF+AUO)
                    </label>
                    <input
                      value={cfgAttestTva}
                      onChange={(e) => setCfgAttestTva(e.target.value)}
                      placeholder="Ex: 2027.01.YYYY"
                      className="w-full num px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950"
                    />
                  </div>
                </div>
                <label className="flex items-center gap-2 text-[11px] font-semibold text-[#14291a] dark:text-slate-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={cfgTestIndicator}
                    onChange={(e) => setCfgTestIndicator(e.target.checked)}
                    className="rounded border-[#dce6d2] text-pistache-600"
                  />
                  <span>Activer l’indicateur de test EDIFICAS (UNB donnée 0035 = 1 — campagne d’homologation)</span>
                </label>
              </div>

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={busy === 'config'}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-bold cursor-pointer hover:opacity-95 disabled:opacity-50"
                >
                  <Save className="w-3.5 h-3.5" />
                  {busy === 'config' ? 'Enregistrement...' : 'Enregistrer la configuration EDI'}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  )
}
