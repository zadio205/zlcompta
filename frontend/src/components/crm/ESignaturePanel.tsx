import React, { useEffect, useState } from 'react'
import { Ban, Download, ExternalLink, PenLine, RefreshCw } from 'lucide-react'
import { api } from '../../api/client'

interface Props {
  companyId: number
  sourceType: 'PROPOSITION' | 'GED_DOCUMENT'
  sourceId: number
  /** Signataire proposé par défaut (contact du client / prospect). */
  defaultSigner?: { name?: string; email?: string }
  /** Autorise un nouvel envoi (ex. proposition brouillon ou envoyée). */
  canSend: boolean
  onChanged?: () => void
  onNotify: (msg: string) => void
  onError: (msg: string) => void
}

const STATUS: Record<string, { label: string; cls: string }> = {
  BROUILLON: { label: 'Brouillon', cls: 'bg-slate-100 text-slate-700' },
  ENVOYE: { label: 'Envoyé pour signature', cls: 'bg-sky-100 text-sky-800' },
  VU: { label: 'Consulté', cls: 'bg-indigo-100 text-indigo-800' },
  SIGNE_PARTIEL: { label: 'Partiellement signé', cls: 'bg-amber-100 text-amber-800' },
  SIGNE: { label: 'Signé', cls: 'bg-emerald-100 text-emerald-800' },
  REFUSE: { label: 'Refusé', cls: 'bg-red-100 text-red-700' },
  EXPIRE: { label: 'Expiré', cls: 'bg-amber-100 text-amber-800' },
  ANNULE: { label: 'Révoqué', cls: 'bg-slate-200 text-slate-700' },
  ERREUR: { label: 'Erreur', cls: 'bg-red-100 text-red-700' },
}

const ACTIVE = ['ENVOYE', 'VU', 'SIGNE_PARTIEL']

export const ESignaturePanel: React.FC<Props> = ({
  companyId,
  sourceType,
  sourceId,
  defaultSigner,
  canSend,
  onChanged,
  onNotify,
  onError,
}) => {
  const [config, setConfig] = useState<any | null>(null)
  const [requests, setRequests] = useState<any[]>([])
  const [name, setName] = useState(defaultSigner?.name || '')
  const [email, setEmail] = useState(defaultSigner?.email || '')
  const [cosign, setCosign] = useState(false)
  const [busy, setBusy] = useState(false)

  const load = () => {
    api.listSignatureRequests(companyId, { source_type: sourceType, source_id: sourceId })
      .then(setRequests)
      .catch((e) => onError(e.message))
  }

  useEffect(() => {
    api.getESignatureStatus().then(setConfig).catch(() => setConfig({ configured: false }))
    load()
  }, [companyId, sourceType, sourceId])

  const current = requests[0]
  const active = current && ACTIVE.includes(current.status)

  const run = async (fn: () => Promise<any>, msg: string) => {
    setBusy(true)
    try {
      await fn()
      onNotify(msg)
      load()
      onChanged?.()
    } catch (e: any) {
      onError(e.message)
      load()
    } finally {
      setBusy(false)
    }
  }

  const handleSend = () => {
    const signers = email.trim() ? [{ name: name.trim(), email: email.trim(), role: 'Client' }] : []
    if (sourceType === 'PROPOSITION') {
      return run(
        () => api.sendPropositionForSignature(companyId, sourceId, { signers, cosign_cabinet: cosign }),
        'Document envoyé pour signature électronique via OpenSign ✓'
      )
    }
    return run(() => api.sendGedForSignature(companyId, sourceId, { signers }), 'Document envoyé pour signature électronique via OpenSign ✓')
  }

  const st = current ? STATUS[current.status] || STATUS.BROUILLON : null

  return (
    <div className="rounded-xl border border-[#dfe8d5] dark:border-forest-700 p-4 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="font-bold text-[#14291a] dark:text-white inline-flex items-center gap-1.5">
          <PenLine className="w-3.5 h-3.5" /> Signature électronique (OpenSign)
        </div>
        {st && <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${st.cls}`}>{st.label}</span>}
      </div>

      {config && !config.configured && (
        <div className="text-[11px] text-amber-800 bg-amber-50 rounded-lg px-3 py-2">
          OpenSign n'est pas configuré. Lancez l'instance auto-hébergée (<code>deploy/opensign</code>, voir
          docs/opensign.md), générez un jeton API dans OpenSign puis renseignez <code>OPENSIGN_API_TOKEN</code> dans{' '}
          <code>backend/.env</code> et redémarrez le serveur.
        </div>
      )}

      {current && (
        <div className="space-y-1.5 text-[11px] text-[#5c7361]">
          <div>
            Signataires : {(current.signers || []).map((s: any) => `${s.name} <${s.email}>`).join(', ') || '—'}
          </div>
          {current.error_message && <div className="text-red-700">{current.error_message}</div>}
          <div className="flex flex-wrap gap-1.5 pt-1">
            {active && (
              <>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => run(() => api.syncSignatureRequest(companyId, current.id), 'Statut de signature actualisé ✓')}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#dfe8d5] font-semibold hover:bg-[#f4f7f0] cursor-pointer disabled:opacity-50"
                >
                  <RefreshCw className="w-3 h-3" /> Actualiser le statut
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => run(() => api.revokeSignatureRequest(companyId, current.id), 'Demande de signature révoquée')}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-red-200 text-red-700 font-semibold hover:bg-red-50 cursor-pointer disabled:opacity-50"
                >
                  <Ban className="w-3 h-3" /> Révoquer
                </button>
              </>
            )}
            {current.signing_url && active && (
              <a
                href={current.signing_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#dfe8d5] font-semibold hover:bg-[#f4f7f0]"
              >
                <ExternalLink className="w-3 h-3" /> Ouvrir dans OpenSign
              </a>
            )}
            {current.signed_ged_document_id && (
              <a
                href={api.getSignedPdfUrl(companyId, current.id)}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-700 text-white font-semibold hover:bg-emerald-800"
              >
                <Download className="w-3 h-3" /> PDF signé
              </a>
            )}
            {current.certificate_url && (
              <a
                href={current.certificate_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#dfe8d5] font-semibold hover:bg-[#f4f7f0]"
              >
                <ExternalLink className="w-3 h-3" /> Certificat de signature
              </a>
            )}
          </div>
        </div>
      )}

      {canSend && !active && current?.status !== 'SIGNE' && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2 items-end">
          <div>
            <label className="block font-semibold text-[#5c7361] mb-1">Nom du signataire</label>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Contact du client"
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
            />
          </div>
          <div>
            <label className="block font-semibold text-[#5c7361] mb-1">E-mail du signataire</label>
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder={sourceType === 'PROPOSITION' ? 'Par défaut : e-mail du client' : 'signataire@exemple.fr'}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
            />
          </div>
          <button
            type="button"
            disabled={busy || (config && !config.configured) || (sourceType === 'GED_DOCUMENT' && !email.trim())}
            onClick={handleSend}
            className="inline-flex items-center justify-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer disabled:opacity-50"
          >
            <PenLine className="w-3.5 h-3.5" /> Envoyer en signature
          </button>
          {sourceType === 'PROPOSITION' && (
            <label className="md:col-span-3 inline-flex items-center gap-1.5 text-[#5c7361]">
              <input type="checkbox" checked={cosign} onChange={(e) => setCosign(e.target.checked)} />
              Contre-signature du cabinet (dirigeant du dossier)
            </label>
          )}
        </div>
      )}
    </div>
  )
}
