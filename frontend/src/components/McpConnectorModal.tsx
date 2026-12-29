import React, { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Copy, Download, KeyRound, Laptop, Plug, RefreshCw, ShieldOff, Terminal, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import { Company } from '../types'

interface McpConnectorModalProps {
  companies: Company[]
  /** Version entreprise : la clé vaut pour cette seule entreprise, en lecture ou en lecture et écriture. */
  business: Company | null
  onClose: () => void
}

const SCOPE_LABELS: Record<string, string> = {
  'zlcompta:lecture': 'Lecture',
  'zlcompta:revision': 'Révision & notes',
  'zlcompta:saisie': 'Saisie, lettrage, banque',
}

const ALL_SCOPES = Object.keys(SCOPE_LABELS)

function fmtDate(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
}

export const McpConnectorModal: React.FC<McpConnectorModalProps> = ({ companies, business, onClose }) => {
  const [info, setInfo] = useState<any>(null)
  const [tokens, setTokens] = useState<any[]>([])
  const [logs, setLogs] = useState<any[]>([])
  const [name, setName] = useState('')
  const [scopes, setScopes] = useState<string[]>(['zlcompta:lecture'])
  const [companyIds, setCompanyIds] = useState<number[]>(business ? [business.id] : [])
  const [days, setDays] = useState<string>('90')
  const [created, setCreated] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState<string | null>(null)
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null)
  const [busyTokenId, setBusyTokenId] = useState<number | null>(null)
  const [desktopClient, setDesktopClient] = useState<'claude' | 'antigravity' | 'cursor' | 'gemini_cli' | 'chatgpt'>('claude')
  const [installMode, setInstallMode] = useState<'dmg' | 'local'>('dmg')
  const [desktopClients, setDesktopClients] = useState<any[]>([])
  const [dmgBinaryExists, setDmgBinaryExists] = useState<boolean | null>(null)
  const [installBusy, setInstallBusy] = useState(false)
  const [installSuccess, setInstallSuccess] = useState<{
    message: string
    restartHint: string
    binaryWarning?: string
  } | null>(null)

  const refresh = async () => {
    try {
      const [i, t, l, dc] = await Promise.all([
        api.getMcpInfo(),
        api.listMcpTokens(),
        api.listMcpLogs(30),
        api.getMcpDesktopClients().catch(() => null),
      ])
      setInfo(i)
      if (i?.is_packaged_macos || i?.is_packaged_windows) {
        setInstallMode('dmg')
      }
      setTokens(t)
      setLogs(l)
      if (dc?.clients) {
        setDesktopClients(dc.clients)
        setDmgBinaryExists(Boolean(dc.dmg_binary_exists))
      }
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
      setError('Donnez un nom à la clé (ex. « Claude »).')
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
    setError(null)
    setBusyTokenId(id)
    try {
      await api.revokeMcpToken(id)
      await refresh()
    } catch (e: any) {
      setError(e.message || 'Échec de la révocation de la clé.')
    } finally {
      setBusyTokenId(null)
    }
  }

  const handleDelete = async (id: number) => {
    setError(null)
    setBusyTokenId(id)
    try {
      await api.deleteMcpToken(id)
      setConfirmDeleteId(null)
      await refresh()
    } catch (e: any) {
      setError(e.message || 'Échec de la suppression de la clé.')
    } finally {
      setBusyTokenId(null)
    }
  }

  const isWindows = info?.platform === 'windows'
  const mcpUrl = info?.mcp_url || 'http://localhost:8765/mcp'
  const tokenValue = created || 'zlc_pat_COLLEZ_VOTRE_CLE'
  const dmgCommand = info?.dmg_command || '/Applications/ZLCompta.app/Contents/Resources/backend/zlcompta-backend'
  const dmgDataDir = info?.dmg_data_dir || '/Users/VOTRE_NOM/Library/Application Support/ZLCompta'
  const localCommand = info?.local_command || '/chemin/zlcompta/backend/.venv/bin/python'
  const localArgs: string[] = Array.isArray(info?.local_args) ? info.local_args : ['-m', 'app.mcp_server', 'stdio']
  const localDataDir = info?.data_dir || ''
  const mcpPort = info?.mcp_port || 8765

  const stdioConfigObj =
    installMode === 'dmg'
      ? {
          mcpServers: {
            zlcompta: {
              command: dmgCommand,
              args: info?.dmg_args || ['mcp', 'stdio'],
              env: {
                ZLCOMPTA_DATA_DIR: dmgDataDir,
                ZLCOMPTA_MCP_TOKEN: tokenValue,
              },
            },
          },
        }
      : {
          mcpServers: {
            zlcompta: {
              command: localCommand,
              args: localArgs,
              ...(info?.local_cwd ? { cwd: info.local_cwd } : {}),
              env: {
                ...(localDataDir ? { ZLCOMPTA_DATA_DIR: localDataDir } : {}),
                ZLCOMPTA_MCP_TOKEN: tokenValue,
              },
            },
          },
        }
  const stdioJsonSnippet = JSON.stringify(stdioConfigObj, null, 2)

  const httpDataDir = installMode === 'dmg' ? dmgDataDir : localDataDir || dmgDataDir
  const httpLauncher =
    installMode === 'dmg'
      ? `"${dmgCommand}" mcp http --host 127.0.0.1 --port ${mcpPort}`
      : `"${localCommand}" -m app.mcp_server http --host 127.0.0.1 --port ${mcpPort}`
  const httpCommandSnippet = `ZLCOMPTA_DATA_DIR="${httpDataDir}" \\\nZLCOMPTA_MCP_PUBLIC_URL="https://votre-tunnel-https" \\\n${httpLauncher}`

  const handleInstallDesktop = async (cid: 'claude' | 'antigravity' | 'cursor' | 'gemini_cli') => {
    setError(null)
    setInstallSuccess(null)
    setInstallBusy(true)
    try {
      const res = await api.installMcpDesktopClient(cid, {
        install_mode: installMode,
        token: created,
        scopes,
        company_ids: companyIds.length ? companyIds : null,
        expires_in_days: days ? Number(days) : null,
      })
      if (Array.isArray(res?.clients)) {
        setDesktopClients(res.clients)
      }
      const keyInfo = res.token_created
        ? `Clé « ${res.token_name} » créée et enregistrée automatiquement.`
        : `Clé existante « ${res.token_name} » réutilisée.`
      const binaryWarning =
        installMode === 'dmg' && res.binary_exists === false
          ? isWindows
            ? "ZLCompta n'est pas encore installé sur ce PC. Lancez l'installeur Windows ou cliquez sur « Source (dev) » puis « Mettre à jour »."
            : "ZLCompta.app n'est pas encore détecté dans /Applications. Installez le .dmg dans /Applications ou cliquez sur « Source (dev) » puis « Mettre à jour »."
          : undefined
      setInstallSuccess({
        message: `Configuration écrite dans ${res.config_path} (${keyInfo})`,
        restartHint: res.restart_hint || '',
        binaryWarning,
      })
      await refresh()
    } catch (e: any) {
      setError(e.message || "Échec de l'installation automatique.")
    } finally {
      setInstallBusy(false)
    }
  }

  const handleUninstallDesktop = async (cid: 'claude' | 'antigravity' | 'cursor' | 'gemini_cli') => {
    setError(null)
    setInstallSuccess(null)
    setInstallBusy(true)
    try {
      const res = await api.uninstallMcpDesktopClient(cid)
      if (Array.isArray(res?.clients)) {
        setDesktopClients(res.clients)
      }
      setInstallSuccess({
        message: res.removed
          ? `ZLCompta retiré de ${res.config_path} (sauvegarde .zlcompta.bak conservée).`
          : `Aucune entrée ZLCompta trouvée dans ${res.config_path}.`,
        restartHint: res.restart_hint || '',
      })
      await refresh()
    } catch (e: any) {
      setError(e.message || 'Échec du retrait de la configuration.')
    } finally {
      setInstallBusy(false)
    }
  }

  const desktopMeta: Record<
    'claude' | 'antigravity' | 'cursor' | 'gemini_cli' | 'chatgpt',
    { label: string; configPath: string; hint: string }
  > = {
    claude: {
      label: 'Claude Desktop',
      configPath: '~/Library/Application Support/Claude/claude_desktop_config.json',
      hint: 'Cliquez sur « Installer dans Claude Desktop » ci-dessus (ou collez le JSON dans claude_desktop_config.json), puis quittez (⌘Q) et relancez Claude.',
    },
    antigravity: {
      label: 'Antigravity Desktop',
      configPath: '~/.gemini/config/mcp_config.json',
      hint: 'Cliquez sur « Installer dans Antigravity Desktop » (ou ajoutez ce bloc dans ~/.gemini/config/mcp_config.json), puis vérifiez dans « … → MCP Servers ».',
    },
    cursor: {
      label: 'Cursor',
      configPath: '~/.cursor/mcp.json',
      hint: 'Compatible Cursor (~/.cursor/mcp.json), Cline, Cherry Studio et tout client MCP stdio.',
    },
    gemini_cli: {
      label: 'Gemini CLI',
      configPath: '~/.gemini/settings.json',
      hint: 'Ajoute automatiquement ZLCompta dans ~/.gemini/settings.json sans modifier vos autres réglages Gemini CLI.',
    },
    chatgpt: {
      label: 'ChatGPT / Web',
      configPath: 'https://votre-tunnel-https/mcp',
      hint: 'ChatGPT Desktop / Web, claude.ai et Mistral Le Chat nécessitent une URL HTTPS publique + OAuth 2.1 (pas de fichier local).',
    },
  }
  const activeStatus = desktopClients.find((c) => c.id === desktopClient)
  const activeMeta = desktopMeta[desktopClient]
  const activeConfigPath = activeStatus?.config_path || activeMeta.configPath
  const activeSnippet = desktopClient === 'chatgpt' ? httpCommandSnippet : stdioJsonSnippet

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4">
      <div role="dialog" aria-modal="true" aria-label="Connecteur IA (MCP)" className="w-full max-w-2xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 shadow-2xl">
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
          <button type="button" onClick={onClose} aria-label="Fermer" className="p-1.5 rounded-lg text-[#5c7361] hover:bg-[#f4f7f0] dark:hover:bg-forest-800 cursor-pointer">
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
              aria-label="Nom de la clé"
              placeholder={business ? 'Nom (ex. Claude)' : 'Nom (ex. Claude — Révision Dupont)'}
              className="w-full px-3 py-2 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-800"
            />
            {business && (
              <div className="space-y-2">
                <label className="flex items-start gap-2 cursor-pointer">
                  <input type="radio" name="acces" className="mt-0.5" checked={scopes.length === 1} onChange={() => setScopes(['zlcompta:lecture'])} />
                  <span><strong>Lire</strong> : l’assistant répond à vos questions sur vos clients, ventes, achats et chiffres.</span>
                </label>
                <label className="flex items-start gap-2 cursor-pointer">
                  <input type="radio" name="acces" className="mt-0.5" checked={scopes.length > 1} onChange={() => setScopes(ALL_SCOPES)} />
                  <span><strong>Lire et écrire</strong> : il peut aussi créer clients, articles, affaires, devis, tâches et factures d’achat, et noter un paiement. Il ne supprime rien, n’envoie rien et n’émet aucune facture.</span>
                </label>
              </div>
            )}
            {!business && <div className="flex flex-wrap gap-3">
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
            </div>}
            {!business && <div>
              <div className="text-[#5c7361] dark:text-slate-400 mb-1">Dossiers autorisés (aucun coché = tous)</div>
              <div className="flex flex-wrap gap-3">
                {companies.map((c) => (
                  <label key={c.id} className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" checked={companyIds.includes(c.id)} onChange={() => setCompanyIds(toggle(companyIds, c.id))} />
                    {c.name}
                  </label>
                ))}
              </div>
            </div>}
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

          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-bold text-sm">
                <Laptop className="w-4 h-4 text-pistache-600" />
                <span>Connexion rapide — Assistants Desktop</span>
                {created && (
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-pistache-100 dark:bg-pistache-500/20 text-pistache-800 dark:text-pistache-300">
                    Clé créée injectée ✓
                  </span>
                )}
              </div>
              <div className="inline-flex p-0.5 rounded-lg bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[11px]">
                <button
                  type="button"
                  onClick={() => setInstallMode('dmg')}
                  className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                    installMode === 'dmg'
                      ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                      : 'text-[#5c7361]'
                  }`}
                >
                  {isWindows ? 'App Windows (installée)' : 'App macOS (.dmg)'}
                </button>
                <button
                  type="button"
                  onClick={() => setInstallMode('local')}
                  className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                    installMode === 'local'
                      ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                      : 'text-[#5c7361]'
                  }`}
                >
                  Source (dev)
                </button>
              </div>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {(['claude', 'antigravity', 'cursor', 'gemini_cli', 'chatgpt'] as const).map((tabKey) => {
                const st = desktopClients.find((c) => c.id === tabKey)
                return (
                  <button
                    key={tabKey}
                    type="button"
                    onClick={() => {
                      setDesktopClient(tabKey)
                      setInstallSuccess(null)
                    }}
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-[11px] font-semibold border cursor-pointer ${
                      desktopClient === tabKey
                        ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 border-transparent'
                        : 'bg-[#fafbf8] dark:bg-forest-800 border-[#dfe8d5] dark:border-forest-700 text-[#445949] dark:text-slate-300 hover:bg-pistache-50 dark:hover:bg-forest-700'
                    }`}
                  >
                    <span>{desktopMeta[tabKey].label}</span>
                    {st?.installed && (
                      <span
                        className={`inline-block w-2 h-2 rounded-full ${
                          desktopClient === tabKey ? 'bg-pistache-300 dark:bg-forest-900' : 'bg-pistache-500'
                        }`}
                        title="Installé"
                      />
                    )}
                  </button>
                )
              })}
            </div>

            {desktopClient !== 'chatgpt' && (
              <div className="rounded-xl border border-pistache-200 dark:border-pistache-800/60 bg-pistache-50/70 dark:bg-pistache-950/25 p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5 font-semibold text-[#14291a] dark:text-white">
                      <span>Installation en 1 clic ({activeMeta.label})</span>
                      {activeStatus?.installed ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-pistache-200/80 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200">
                          Installé ✓ ({activeStatus.installed_mode === 'dmg' ? isWindows ? 'App installée' : 'App .dmg' : activeStatus.installed_mode === 'local' ? 'Source dev' : 'Personnalisé'})
                        </span>
                      ) : (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-white/80 dark:bg-forest-800 text-[#5c7361] dark:text-slate-300 border border-[#dce6d2] dark:border-forest-700">
                          Non configuré
                        </span>
                      )}
                      {activeStatus?.app_detected && (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-white/80 dark:bg-forest-800 text-[#445949] dark:text-slate-300 border border-[#dce6d2] dark:border-forest-700">
                          App détectée
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-[#5c7361] dark:text-slate-400">
                      {created
                        ? 'Utilise la clé créée ci-dessus et fusionne uniquement l’entrée « zlcompta » (avec sauvegarde .bak).'
                        : 'Crée automatiquement une clé dédiée (selon les droits cochés ci-dessus) et fusionne « zlcompta » sans effacer vos autres serveurs MCP.'}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {activeStatus?.installed && (
                      <button
                        type="button"
                        disabled={installBusy}
                        onClick={() => handleUninstallDesktop(desktopClient)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300 bg-white/80 dark:bg-forest-900 hover:bg-red-50 text-[11px] font-semibold cursor-pointer disabled:opacity-50"
                      >
                        <Trash2 className="w-3.5 h-3.5" /> Retirer
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={installBusy}
                      onClick={() => handleInstallDesktop(desktopClient)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-[11px] font-semibold shadow-xs cursor-pointer disabled:opacity-50"
                    >
                      <Download className="w-3.5 h-3.5" />
                      {installBusy
                        ? 'Installation...'
                        : activeStatus?.installed
                          ? `Mettre à jour (${installMode === 'dmg' ? '.dmg' : 'dev'})`
                          : `Installer dans ${activeMeta.label}`}
                    </button>
                  </div>
                </div>

                {installMode === 'dmg' && dmgBinaryExists === false && !installSuccess?.binaryWarning && (
                  <div className="text-[11px] text-amber-800 dark:text-amber-300 bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 rounded-lg px-2.5 py-1.5">
                    {isWindows
                      ? "ZLCompta n'est pas détecté sur ce PC : si vous testez hors installeur, basculez sur « Source (dev) » ci-dessus."
                      : "/Applications/ZLCompta.app n'est pas détecté sur ce Mac : si vous testez hors .dmg, basculez sur « Source (dev) » ci-dessus."}
                  </div>
                )}

                {activeStatus?.config_error && (
                  <div className="text-[11px] text-red-700 dark:text-red-300 bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-800 rounded-lg px-2.5 py-1.5">
                    {activeStatus.config_error}
                  </div>
                )}

                {installSuccess && (
                  <div className="text-[11px] rounded-lg bg-white/90 dark:bg-forest-900 border border-pistache-300 dark:border-pistache-700 px-3 py-2 space-y-1">
                    <div className="font-semibold text-pistache-800 dark:text-pistache-300 flex items-center gap-1.5">
                      <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                      <span>{installSuccess.message}</span>
                    </div>
                    {installSuccess.restartHint && (
                      <div className="text-[#445949] dark:text-slate-300">
                        Étape suivante : <strong>{installSuccess.restartHint}</strong>
                      </div>
                    )}
                    {installSuccess.binaryWarning && (
                      <div className="text-amber-800 dark:text-amber-300">{installSuccess.binaryWarning}</div>
                    )}
                  </div>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 bg-[#f6f9f2] dark:bg-forest-800/70 rounded-xl px-3 py-2 border border-[#e6ece0] dark:border-forest-700">
              <div className="min-w-0 flex-1">
                <span className="text-[10px] font-bold uppercase tracking-wider text-[#5c7361] mr-2">
                  {desktopClient === 'chatgpt' ? 'URL connecteur :' : 'Fichier config :'}
                </span>
                <code className="font-mono text-[11px] break-all">{activeConfigPath}</code>
              </div>
              <button
                type="button"
                onClick={() => copy(activeConfigPath, 'cfg_path')}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-900 text-[10px] font-semibold cursor-pointer shrink-0"
              >
                {copied === 'cfg_path' ? (
                  <>
                    <CheckCircle2 className="w-3 h-3 text-pistache-600" /> Copié
                  </>
                ) : (
                  <>
                    <Copy className="w-3 h-3" /> Copier chemin
                  </>
                )}
              </button>
            </div>

            <p className="text-[#5c7361] dark:text-slate-400">{activeMeta.hint}</p>

            {desktopClient === 'chatgpt' && (
              <ol className="list-decimal list-inside space-y-1 text-[#445949] dark:text-slate-300 bg-[#fafbf8] dark:bg-forest-800/40 rounded-xl p-2.5 border border-[#eef2ea] dark:border-forest-800">
                <li>
                  Ouvrez un tunnel HTTPS vers le port <code className="font-mono">{mcpPort}</code> (ex.{' '}
                  <code className="font-mono">cloudflared tunnel --url http://127.0.0.1:{mcpPort}</code>) — n&apos;exposez jamais le port principal.
                </li>
                <li>Lancez le serveur MCP embarqué dans le Terminal avec la commande ci-dessous.</li>
                <li>
                  Dans ChatGPT : activez <strong>Mode développeur</strong> (<em>Paramètres → Applications / Connecteurs → Avancé</em>), créez une app avec l&apos;URL <code className="font-mono">https://votre-tunnel-https/mcp</code> en <strong>OAuth</strong>, puis collez votre clé <code className="font-mono">zlc_pat_…</code>.
                </li>
              </ol>
            )}

            <div className="relative rounded-xl bg-[#14291a] dark:bg-forest-950 text-pistache-100 border border-[#284831] p-3">
              <div className="flex items-center justify-between gap-2 mb-2 pb-1.5 border-b border-white/10">
                <span className="inline-flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-pistache-300">
                  <Terminal className="w-3.5 h-3.5" />
                  {desktopClient === 'chatgpt' ? 'Commande Terminal (macOS)' : 'Configuration MCP (stdio JSON)'}
                </span>
                <button
                  type="button"
                  onClick={() => copy(activeSnippet, 'desktop_snippet')}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-white text-[11px] font-semibold cursor-pointer"
                >
                  {copied === 'desktop_snippet' ? (
                    <>
                      <CheckCircle2 className="w-3.5 h-3.5 text-pistache-300" /> Copié ✓
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5" /> {desktopClient === 'chatgpt' ? 'Copier la commande' : 'Copier le JSON'}
                    </>
                  )}
                </button>
              </div>
              <pre className="font-mono text-[11px] leading-relaxed overflow-x-auto whitespace-pre">{activeSnippet}</pre>
            </div>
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
              <div key={t.id} className="flex items-start gap-3 py-2 border-t border-[#eef2ea] dark:border-forest-800">
                <div className={`flex-1 min-w-0 ${t.revoked ? 'opacity-50' : ''}`}>
                  <div className="font-semibold">
                    {t.name} <code className="font-mono text-[10px] text-[#5c7361]">{t.prefix}…</code>
                  </div>
                  <div className="text-[#5c7361] dark:text-slate-400">
                    {business
                      ? t.scopes.includes('zlcompta:saisie') ? 'Lecture et écriture' : 'Lecture'
                      : `${t.scopes.map((s: string) => SCOPE_LABELS[s] || s).join(' · ')} — dossiers : ${t.company_ids ? t.company_ids.map((id: number) => companies.find((c) => c.id === id)?.name || `#${id}`).join(', ') : 'tous'}`}
                  </div>
                  <div className="text-[#5c7361] dark:text-slate-400">
                    Dernier usage : {fmtDate(t.last_used_at)} {t.expires_at && `• expire le ${fmtDate(t.expires_at)}`}
                    {t.connected_clients?.length > 0 && ` • connectée à : ${t.connected_clients.join(', ')}`}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {confirmDeleteId === t.id ? (
                    <>
                      <button
                        type="button"
                        disabled={busyTokenId === t.id}
                        onClick={() => handleDelete(t.id)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-red-600 hover:bg-red-700 text-white font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Confirmer
                      </button>
                      <button
                        type="button"
                        disabled={busyTokenId === t.id}
                        onClick={() => setConfirmDeleteId(null)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] dark:border-forest-700 text-[#445949] dark:text-slate-300 cursor-pointer disabled:opacity-50"
                      >
                        Annuler
                      </button>
                    </>
                  ) : (
                    <>
                      {!t.revoked ? (
                        <button
                          type="button"
                          disabled={busyTokenId === t.id}
                          onClick={() => handleRevoke(t.id)}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300 hover:bg-red-50 dark:hover:bg-red-950/30 cursor-pointer disabled:opacity-50"
                        >
                          <ShieldOff className="w-3.5 h-3.5" /> Révoquer
                        </button>
                      ) : (
                        <span className="px-2 py-1 text-[11px] font-medium text-red-600 dark:text-red-400">Révoquée</span>
                      )}
                      <button
                        type="button"
                        disabled={busyTokenId === t.id}
                        onClick={() => setConfirmDeleteId(t.id)}
                        title="Supprimer définitivement cette clé"
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-red-300 dark:border-red-800 text-red-700 dark:text-red-300 hover:bg-red-600 hover:text-white dark:hover:bg-red-700 cursor-pointer disabled:opacity-50"
                      >
                        <Trash2 className="w-3.5 h-3.5" /> Supprimer
                      </button>
                    </>
                  )}
                </div>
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
