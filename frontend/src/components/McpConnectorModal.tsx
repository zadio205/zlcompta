import React, { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Copy, KeyRound, Plug, RefreshCw, ShieldOff, X } from 'lucide-react'
import { api } from '../api/client'
import { Company } from '../types'

interface McpConnectorModalProps {
  companies: Company[]
  onClose: () => void
}

const SCOPE_LABELS: Record<string, string> = {
  'zlcompta:lecture': 'Lecture',
  'zlcompta:revision': 'Révision & notes',
  'zlcompta:saisie': 'Saisie, lettrage, banque',
}

function fmtDate(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
}

export const McpConnectorModal: React.FC<McpConnectorModalProps> = ({ companies, onClose }) => {
  const [info, setInfo] = useState<any>(null)
  const [tokens, setTokens] = useState<any[]>([])
  const [logs, setLogs] = useState<any[]>([])
  const [name, setName] = useState('')
  const [scopes, setScopes] = useState<string[]>(['zlcompta:lecture'])
  const [companyIds, setCompanyIds] = useState<number[]>([])
  const [days, setDays] = useState<string>('90')
  const [created, setCreated] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState<string | null>(null)

  const refresh = async () => {
    try {
      const [i, t, l] = await Promise.all([api.getMcpInfo(), api.listMcpTokens(), api.listMcpLogs(30)])
      setInfo(i)
      setTokens(t)
      setLogs(l)
    } catch (e: any) {
      setError(e.message || 'Impossible de charger la configuration MCP.')
    }
  }

  useEffect(() => {
    refresh()
  }, [])

  const copy = async (text: string, key: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(key)
      setTimeout(() => setCopied(null), 1500)
    } catch {
      /* presse-papiers indisponible */
    }
  }

  const toggle = <T,>(list: T[], v: T) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v])

  const handleCreate = async () => {
    setError(null)
    if (!name.trim()) {
      setError('Donnez un nom à la clé (ex. « Claude — Cabinet »).')
      return
    }
    try {
      const res = await api.createMcpToken({
        name: name.trim(),
        scopes,
        company_ids: companyIds.length ? companyIds : null,
        expires_in_days: days ? Number(days) : null,
      })
      setCreated(res.token)
      setName('')
      await refresh()
    } catch (e: any) {
      setError(e.message || 'Échec de la création de la clé.')
    }
  }

  const handleRevoke = async (id: number) => {
    await api.revokeMcpToken(id)
    await refresh()
  }

  const mcpUrl = info?.mcp_url || 'http://localhost:8765/mcp'

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4">
      <div className="w-full max-w-2xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 shadow-2xl">
        <div className="px-6 py-4 border-b border-[#e6ece0] dark:border-forest-800 flex items-center justify-between sticky top-0 bg-white dark:bg-forest-900 z-10">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-pistache-100 dark:bg-pistache-500/15 text-pistache-700 dark:text-pistache-400 flex items-center justify-center">
              <Plug className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-base font-bold text-[#14291a] dark:text-white">Connecteur IA (MCP)</h2>
              <p className="text-xs text-[#5c7361] dark:text-slate-400">
                Claude, ChatGPT, Mistral Le Chat, Gemini, GLM et tout assistant compatible MCP
              </p>
            </div>
          </div>
          <button type="button" onClick={onClose} className="p-1.5 rounded-lg text-[#5c7361] hover:bg-[#f4f7f0] dark:hover:bg-forest-800 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-6 space-y-5 text-xs text-[#14291a] dark:text-slate-200">
          {error && (
            <div className="p-3 rounded-xl flex items-start gap-2 border bg-red-50 dark:bg-red-950/30 border-red-200 dark:border-red-800 text-red-700 dark:text-red-300">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-2">
            <div className="font-bold text-sm">Adresse du serveur MCP</div>
            <div className="flex items-center gap-2">
              <code className="flex-1 font-mono text-[11px] bg-[#f6f9f2] dark:bg-forest-800 rounded-lg px-3 py-2 truncate">{mcpUrl}</code>
              <button type="button" onClick={() => copy(mcpUrl, 'url')} className="p-2 rounded-lg border border-[#dfe8d5] dark:border-forest-700 cursor-pointer">
                {copied === 'url' ? <CheckCircle2 className="w-3.5 h-3.5 text-pistache-600" /> : <Copy className="w-3.5 h-3.5" />}
              </button>
            </div>
            <p className="text-[#5c7361] dark:text-slate-400">
              Claude, ChatGPT et Gemini : collez cette adresse comme connecteur personnalisé, puis collez votre clé sur la page
              d'autorisation ZLCompta. Mistral Le Chat, GLM (API Z.ai), Claude Code, Cursor : en-tête
              <code className="font-mono"> Authorization: Bearer &lt;clé&gt;</code>. Les assistants en ligne exigent une adresse
              HTTPS publique (voir docs/MCP.md).
            </p>
          </div>

          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
            <div className="flex items-center gap-2 font-bold text-sm">
              <KeyRound className="w-4 h-4 text-pistache-600" /> Nouvelle clé d'accès
            </div>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Nom (ex. Claude — Révision Dupont)"
              className="w-full px-3 py-2 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-800"
            />
            <div className="flex flex-wrap gap-3">
              {Object.entries(SCOPE_LABELS).map(([s, label]) => (
                <label key={s} className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={scopes.includes(s)}
                    disabled={s === 'zlcompta:lecture'}
                    onChange={() => setScopes(toggle(scopes, s))}
                  />
                  {label}
                </label>
              ))}
            </div>
            <div>
              <div className="text-[#5c7361] dark:text-slate-400 mb-1">Dossiers autorisés (aucun coché = tous)</div>
              <div className="flex flex-wrap gap-3">
                {companies.map((c) => (
                  <label key={c.id} className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" checked={companyIds.includes(c.id)} onChange={() => setCompanyIds(toggle(companyIds, c.id))} />
                    {c.name}
                  </label>
                ))}
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span className="text-[#5c7361] dark:text-slate-400">Validité (jours, vide = illimitée)</span>
              <input
                value={days}
                onChange={(e) => setDays(e.target.value.replace(/\D/g, ''))}
                className="w-20 px-2 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-800"
              />
              <button
                type="button"
                onClick={handleCreate}
                className="ml-auto px-3.5 py-2 rounded-xl font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer"
              >
                Créer la clé
              </button>
            </div>
            {created && (
              <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-950/30 border border-pistache-200 dark:border-pistache-800 space-y-2">
                <div className="font-semibold">Copiez cette clé maintenant : elle ne sera plus affichée.</div>
                <div className="flex items-center gap-2">
                  <code className="flex-1 font-mono text-[11px] break-all">{created}</code>
                  <button type="button" onClick={() => copy(created, 'tok')} className="p-2 rounded-lg border border-[#dfe8d5] dark:border-forest-700 cursor-pointer">
                    {copied === 'tok' ? <CheckCircle2 className="w-3.5 h-3.5 text-pistache-600" /> : <Copy className="w-3.5 h-3.5" />}
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-2">
            <div className="flex items-center justify-between font-bold text-sm">
              <span>Clés existantes</span>
              <button type="button" onClick={refresh} className="p-1 rounded cursor-pointer" title="Actualiser">
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            </div>
            {tokens.length === 0 && <div className="text-[#5c7361]">Aucune clé pour l'instant.</div>}
            {tokens.map((t) => (
              <div key={t.id} className={`flex items-start gap-3 py-2 border-t border-[#eef2ea] dark:border-forest-800 ${t.revoked ? 'opacity-50' : ''}`}>
                <div className="flex-1 min-w-0">
                  <div className="font-semibold">
                    {t.name} <code className="font-mono text-[10px] text-[#5c7361]">{t.prefix}…</code>
                  </div>
                  <div className="text-[#5c7361] dark:text-slate-400">
                    {t.scopes.map((s: string) => SCOPE_LABELS[s] || s).join(' · ')} — dossiers :{' '}
                    {t.company_ids ? t.company_ids.map((id: number) => companies.find((c) => c.id === id)?.name || `#${id}`).join(', ') : 'tous'}
                  </div>
                  <div className="text-[#5c7361] dark:text-slate-400">
                    Dernier usage : {fmtDate(t.last_used_at)} {t.expires_at && `• expire le ${fmtDate(t.expires_at)}`}
                    {t.connected_clients?.length > 0 && ` • connectée à : ${t.connected_clients.join(', ')}`}
                  </div>
                </div>
                {!t.revoked && (
                  <button
                    type="button"
                    onClick={() => handleRevoke(t.id)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300 cursor-pointer"
                  >
                    <ShieldOff className="w-3.5 h-3.5" /> Révoquer
                  </button>
                )}
                {t.revoked && <span className="text-red-600">Révoquée</span>}
              </div>
            ))}
          </div>

          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-1">
            <div className="font-bold text-sm mb-1">Dernières actions des assistants IA</div>
            {logs.length === 0 && <div className="text-[#5c7361]">Aucun appel enregistré.</div>}
            {logs.map((l) => (
              <div key={l.id} className="flex gap-2 py-1 border-t border-[#eef2ea] dark:border-forest-800">
                <span className="text-[#5c7361] w-28 shrink-0">{fmtDate(l.created_at)}</span>
                <span className="font-mono w-44 shrink-0 truncate">{l.tool_name}</span>
                <span className={l.status === 'OK' ? 'text-pistache-700' : 'text-red-600'}>{l.status}</span>
                <span className="truncate text-[#5c7361]">{l.actor_name}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
