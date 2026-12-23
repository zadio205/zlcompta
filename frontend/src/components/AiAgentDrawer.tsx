import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowRight,
  Bot,
  Check,
  CheckCircle2,
  Cloud,
  Copy,
  Cpu,
  Download,
  KeyRound,
  Loader2,
  Mail,
  RefreshCw,
  Save,
  Send,
  Settings2,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import { Company, FiscalYear, PageId } from '../types'
import { MissionAction, MissionCard, MissionFormAction, PointageForm } from './MissionCard'

interface Props {
  open: boolean
  company: Company | null
  fy: FiscalYear | null
  activePage: PageId
  onClose: () => void
  onNavigate: (page: PageId) => void
  onRefreshData: () => void
}

interface WorkflowPreviewItem {
  id: string
  label: string
  detail?: string
  amount?: number
}

interface WorkflowSelectableBlock {
  key: string
  label: string
  detail?: string
  amount?: number
}

interface UiActionItem {
  type: string
  page?: PageId
  reason?: string
  url?: string
  filename?: string
  label?: string
  format?: string
  proposal_id?: number
  workflow_type?: 'GED_BATCH' | 'REVISION_PREP' | string
  status?: 'PENDING' | 'APPLIED' | 'REJECTED' | string
  title?: string
  summary?: Record<string, any>
  preview_items?: WorkflowPreviewItem[]
  selectable_blocks?: WorkflowSelectableBlock[]
  recipient?: string
  subject?: string
  body?: string
  total_points?: number
}

interface ChatItem {
  id: string
  role: 'user' | 'assistant'
  content: string
  modelUsed?: string
  mode?: string
  uiActions?: UiActionItem[]
}

const FORMAT_LABEL: Record<string, string> = { pdf: 'PDF', xlsx: 'Excel', docx: 'Word' }

const fmtEur = (v: number | undefined | null) =>
  `${Number(v || 0).toLocaleString('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`

const QUICK_PROMPTS = [
  { label: 'Lettrer clients et fournisseurs', prompt: 'Lettre les clients et les fournisseurs' },
  { label: 'Pointer la banque', prompt: 'Pointe la banque' },
  { label: 'Vider le 471', prompt: 'Vide le 471' },
  { label: 'Pièces manquantes', prompt: 'Quelles pièces manquent ?' },
  { label: 'Saisir les factures en attente', prompt: 'Saisis les factures en attente' },
  { label: 'Relancer les clients', prompt: 'Prépare les relances' },
  { label: 'Contrôler la TVA', prompt: 'Contrôle la TVA' },
  { label: 'Réviser par cycle', prompt: 'Fais la révision du dossier' },
  { label: 'Écritures d’inventaire', prompt: 'Prépare les écritures d’inventaire' },
  { label: 'Amortissements', prompt: 'Passe les amortissements' },
  { label: 'Emprunts', prompt: 'Contrôle les emprunts' },
  { label: 'Crédit-bail', prompt: 'Contrôle le crédit-bail' },
  { label: 'Prêt à clôturer ?', prompt: 'Le dossier est-il prêt à clôturer ?' },
  { label: 'Contrôler la liasse', prompt: 'Contrôle la liasse' },
  { label: 'Contrôler le FEC', prompt: 'Contrôle le FEC' },
  { label: 'Point commercial', prompt: 'Prépare mon point commercial' },
  { label: 'Simuler saisie lot GED', prompt: 'Simule la saisie en lot de toutes les factures en attente dans la GED sans rien enregistrer.' },
  { label: 'Préparer révision complète', prompt: 'Prépare la révision complète du dossier (lettrage, amortissements, cut-off, créances douteuses, TVA, 471 et banque) en simulation.' },
  { label: 'Points en suspens & mail client', prompt: 'Liste les points en suspens du dossier, rédige un brouillon d’email pour le client et prépare le PDF récapitulatif.' },
  { label: 'Pré-contrôle bilan & liasse', prompt: 'Lance le pré-contrôle complet avant bilan et liasse fiscale et génère le Dossier de Révision PDF.' },
  { label: 'Audit anomalies bloquantes', prompt: 'Fais un audit complet des anomalies bloquantes et alertes de ce dossier.' },
  { label: 'Cadrage TVA & CA3', prompt: 'Analyse mon cadrage TVA (collectée, déductible, écart et solde CA3 à décaisser).' },
]

function sanitizeAgentContent(text: string): string {
  return String(text || '')
    .replace(/<think\b[^>]*>[\s\S]*?<\/think>/gi, '')
    .replace(/<\/?think\b[^>]*>/gi, '')
    .replace(/\r\n/g, '\n')
    .trim()
}

function renderInlineMarkdown(text: string, keyPrefix: string): React.ReactNode[] {
  const tokenRe = /(`[^`]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|(?:^|(?<=[\s(]))_[^_\n]+_(?=$|[\s.,;:!?)]))/g
  const nodes: React.ReactNode[] = []
  let lastIndex = 0
  let match: RegExpExecArray | null
  let idx = 0

  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(<React.Fragment key={`${keyPrefix}_t_${idx++}`}>{text.slice(lastIndex, match.index)}</React.Fragment>)
    }
    const tok = match[0]
    if (tok.startsWith('`') && tok.endsWith('`') && tok.length >= 2) {
      nodes.push(
        <code key={`${keyPrefix}_c_${idx++}`} className="num px-1 py-0.5 rounded bg-black/5 dark:bg-white/10 text-[11px]">
          {tok.slice(1, -1)}
        </code>
      )
    } else if ((tok.startsWith('**') && tok.endsWith('**')) || (tok.startsWith('__') && tok.endsWith('__'))) {
      nodes.push(
        <strong key={`${keyPrefix}_b_${idx++}`} className="font-semibold">
          {tok.slice(2, -2)}
        </strong>
      )
    } else if ((tok.startsWith('*') && tok.endsWith('*')) || (tok.startsWith('_') && tok.endsWith('_'))) {
      nodes.push(
        <em key={`${keyPrefix}_i_${idx++}`} className="italic">
          {tok.slice(1, -1)}
        </em>
      )
    } else {
      nodes.push(<React.Fragment key={`${keyPrefix}_r_${idx++}`}>{tok}</React.Fragment>)
    }
    lastIndex = tokenRe.lastIndex
  }

  if (lastIndex < text.length) {
    nodes.push(<React.Fragment key={`${keyPrefix}_end_${idx}`}>{text.slice(lastIndex)}</React.Fragment>)
  }
  return nodes
}

function isTableSeparatorLine(line: string): boolean {
  const trimmed = line.trim()
  return trimmed.includes('|') && /^\|?[\s:-]+(\|[\s:-]+)+\|?$/.test(trimmed)
}

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((c) => c.trim())
}

function renderFormattedText(text: string): React.ReactNode {
  const cleaned = sanitizeAgentContent(text)
  if (!cleaned) return null

  const lines = cleaned.split('\n')
  const blocks: React.ReactNode[] = []
  let i = 0
  let keyIdx = 0

  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()

    if (!trimmed) {
      i += 1
      continue
    }

    // Bloc de code ```
    if (trimmed.startsWith('```')) {
      const codeLines: string[] = []
      i += 1
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i])
        i += 1
      }
      if (i < lines.length) i += 1
      blocks.push(
        <pre
          key={`b_${keyIdx++}`}
          className="p-2.5 rounded-lg bg-black/5 dark:bg-white/5 border border-[#dce6d2] dark:border-forest-700 text-[11px] overflow-x-auto font-mono leading-snug"
        >
          <code>{codeLines.join('\n')}</code>
        </pre>
      )
      continue
    }

    // Tableau Markdown
    if (trimmed.includes('|') && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1])) {
      const headers = splitTableRow(trimmed)
      i += 2
      const rows: string[][] = []
      while (i < lines.length && lines[i].trim().includes('|') && lines[i].trim() !== '') {
        rows.push(splitTableRow(lines[i]))
        i += 1
      }
      const k = keyIdx++
      blocks.push(
        <div key={`b_${k}`} className="overflow-x-auto rounded-lg border border-[#dce6d2] dark:border-forest-700 my-1">
          <table className="w-full text-[11px] border-collapse">
            <thead>
              <tr className="bg-pistache-100/70 dark:bg-forest-700/60 border-b border-[#dce6d2] dark:border-forest-700">
                {headers.map((h, hi) => (
                  <th key={hi} className="px-2 py-1 text-left font-bold whitespace-nowrap">
                    {renderInlineMarkdown(h, `th_${k}_${hi}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri} className="border-t border-[#e6ece0] dark:border-forest-700/70">
                  {headers.map((_, ci) => (
                    <td key={ci} className="px-2 py-1 align-top">
                      {renderInlineMarkdown(r[ci] ?? '', `td_${k}_${ri}_${ci}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )
      continue
    }

    // Séparateur horizontal --- / ***
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(<hr key={`b_${keyIdx++}`} className="my-2 border-[#dce6d2] dark:border-forest-700" />)
      i += 1
      continue
    }

    // Titres # ## ### ####
    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/)
    if (headingMatch) {
      const level = headingMatch[1].length
      const sizeClass = level === 1 ? 'text-[13px]' : level === 2 ? 'text-xs' : 'text-[11.5px]'
      const k = keyIdx++
      blocks.push(
        <div key={`b_${k}`} className={`${sizeClass} font-bold pt-1 text-[#14291a] dark:text-pistache-200`}>
          {renderInlineMarkdown(headingMatch[2], `h_${k}`)}
        </div>
      )
      i += 1
      continue
    }

    // Citations > ...
    if (trimmed.startsWith('>')) {
      const quoteLines: string[] = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''))
        i += 1
      }
      const k = keyIdx++
      blocks.push(
        <blockquote
          key={`b_${k}`}
          className="pl-2.5 border-l-2 border-pistache-500 text-[#445949] dark:text-slate-300 italic space-y-0.5"
        >
          {quoteLines.map((ql, qi) => (
            <div key={qi}>{renderInlineMarkdown(ql, `q_${k}_${qi}`)}</div>
          ))}
        </blockquote>
      )
      continue
    }

    // Liste à puces (- / * / •)
    if (/^[-*•]\s+/.test(trimmed)) {
      const items: string[] = []
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*•]\s+/, ''))
        i += 1
      }
      const k = keyIdx++
      blocks.push(
        <ul key={`b_${k}`} className="list-disc pl-4 space-y-0.5 leading-relaxed">
          {items.map((it, ii) => (
            <li key={ii}>{renderInlineMarkdown(it, `ul_${k}_${ii}`)}</li>
          ))}
        </ul>
      )
      continue
    }

    // Liste numérotée (1. / 2. ...)
    if (/^\d+\.\s+/.test(trimmed)) {
      const items: string[] = []
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+\.\s+/, ''))
        i += 1
      }
      const k = keyIdx++
      blocks.push(
        <ol key={`b_${k}`} className="list-decimal pl-4 space-y-0.5 leading-relaxed">
          {items.map((it, ii) => (
            <li key={ii}>{renderInlineMarkdown(it, `ol_${k}_${ii}`)}</li>
          ))}
        </ol>
      )
      continue
    }

    // Paragraphe normal (regroupe lignes continues non structurées)
    const paraLines: string[] = []
    while (
      i < lines.length &&
      lines[i].trim() !== '' &&
      !lines[i].trim().startsWith('```') &&
      !/^(#{1,4})\s+/.test(lines[i].trim()) &&
      !/^(-{3,}|\*{3,}|_{3,})$/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith('>') &&
      !/^[-*•]\s+/.test(lines[i].trim()) &&
      !/^\d+\.\s+/.test(lines[i].trim()) &&
      !(lines[i].trim().includes('|') && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1]))
    ) {
      paraLines.push(lines[i].trim())
      i += 1
    }
    const k = keyIdx++
    blocks.push(
      <p key={`b_${k}`} className="leading-relaxed">
        {paraLines.map((pl, pi) => (
          <React.Fragment key={pi}>
            {pi > 0 && <br />}
            {renderInlineMarkdown(pl, `p_${k}_${pi}`)}
          </React.Fragment>
        ))}
      </p>
    )
  }

  return blocks
}

export const AiAgentDrawer: React.FC<Props> = ({
  open,
  company,
  fy,
  activePage,
  onClose,
  onNavigate,
  onRefreshData,
}) => {
  const [tab, setTab] = useState<'CHAT' | 'CONFIG'>('CHAT')
  const [providers, setProviders] = useState<any[]>([])
  const [toolsCount, setToolsCount] = useState<number>(18)
  const [config, setConfig] = useState<any>(null)

  // Config form state
  const [catFilter, setCatFilter] = useState<'ALL' | 'LOCAL' | 'CLOUD'>('ALL')
  const [providerType, setProviderType] = useState<string>('ollama')
  const [baseUrl, setBaseUrl] = useState<string>('http://127.0.0.1:11434')
  const [apiKeyInput, setApiKeyInput] = useState<string>('')
  const [modelName, setModelName] = useState<string>('llama3.2')
  const [temperature, setTemperature] = useState<number>(0.2)
  const [useAiForOcr, setUseAiForOcr] = useState<boolean>(false)
  const [acceptedHost, setAcceptedHost] = useState('') // l'accord vaut pour ce service, pas pour un autre

  // Live discovered models for dropdown
  const [models, setModels] = useState<{ id: string; label: string }[]>([])
  const [modelSearch, setModelSearch] = useState<string>('')
  const [discoverInfo, setDiscoverInfo] = useState<{ connected: boolean; message: string; source: string } | null>(null)
  const [discovering, setDiscovering] = useState<boolean>(false)
  const [savingCfg, setSavingCfg] = useState<boolean>(false)
  const [cfgMsg, setCfgMsg] = useState<string>('')

  // Chat state
  const [messages, setMessages] = useState<ChatItem[]>([])
  const [input, setInput] = useState<string>('')
  const [sending, setSending] = useState<boolean>(false)
  const [proposalStates, setProposalStates] = useState<
    Record<number, { status: 'PENDING' | 'APPLIED' | 'REJECTED'; busy?: boolean; error?: string; result?: any }>
  >({})
  const [proposalSelections, setProposalSelections] = useState<Record<number, string[]>>({})
  const [copiedDraftKey, setCopiedDraftKey] = useState<string | null>(null)
  const [expandedDrafts, setExpandedDrafts] = useState<Record<string, boolean>>({})
  const chatEndRef = useRef<HTMLDivElement | null>(null)

  const toggleBlockSelection = (proposalId: number, key: string, allKeys: string[]) => {
    setProposalSelections((prev) => {
      const current = prev[proposalId] ?? allKeys
      const next = current.includes(key) ? current.filter((k) => k !== key) : [...current, key]
      return { ...prev, [proposalId]: next }
    })
  }

  const applyMission = async (pid: number, keys: string[]) => {
    setProposalStates((prev) => ({ ...prev, [pid]: { status: 'PENDING', busy: true } }))
    try {
      const res = await api.applyAiWorkflowProposal(pid, keys)
      setProposalStates((prev) => ({ ...prev, [pid]: { status: 'APPLIED', result: res.result } }))
      onRefreshData()
    } catch (err: any) {
      setProposalStates((prev) => ({ ...prev, [pid]: { status: 'PENDING', error: err?.message || 'Erreur lors de la validation.' } }))
    }
  }

  const handleApplyProposal = async (act: UiActionItem) => {
    if (!act.proposal_id) return
    const pid = act.proposal_id
    const allBlockKeys = (act.selectable_blocks || []).map((b) => b.key)
    const selected = act.workflow_type === 'REVISION_PREP' ? (proposalSelections[pid] ?? allBlockKeys) : undefined
    if (act.workflow_type === 'REVISION_PREP' && (!selected || selected.length === 0)) {
      setProposalStates((prev) => ({
        ...prev,
        [pid]: { ...(prev[pid] || { status: 'PENDING' }), error: 'Sélectionnez au moins un bloc à appliquer.' },
      }))
      return
    }
    setProposalStates((prev) => ({ ...prev, [pid]: { status: 'PENDING', busy: true } }))
    try {
      const res = await api.applyAiWorkflowProposal(pid, selected)
      setProposalStates((prev) => ({ ...prev, [pid]: { status: 'APPLIED', busy: false, result: res.result } }))
      onRefreshData()
    } catch (err: any) {
      setProposalStates((prev) => ({
        ...prev,
        [pid]: { status: 'PENDING', busy: false, error: err?.message || 'Erreur lors de la validation.' },
      }))
    }
  }

  const handleRejectProposal = async (proposalId: number) => {
    setProposalStates((prev) => ({ ...prev, [proposalId]: { status: 'PENDING', busy: true } }))
    try {
      await api.rejectAiWorkflowProposal(proposalId)
      setProposalStates((prev) => ({ ...prev, [proposalId]: { status: 'REJECTED', busy: false } }))
    } catch (err: any) {
      setProposalStates((prev) => ({
        ...prev,
        [proposalId]: { status: 'PENDING', busy: false, error: err?.message || 'Erreur lors de l’annulation.' },
      }))
    }
  }

  const handleCopyEmailDraft = async (draftKey: string, subject: string, body: string) => {
    try {
      await navigator.clipboard.writeText(`Objet : ${subject}\n\n${body}`)
      setCopiedDraftKey(draftKey)
      setTimeout(() => setCopiedDraftKey((k) => (k === draftKey ? null : k)), 2000)
    } catch {
      // ignore clipboard errors on restricted contexts
    }
  }

  // Même règle que le serveur : une adresse qui n'est pas ce poste reçoit les données du dossier
  const externalHost = useMemo(() => {
    let host = ''
    try {
      host = new URL(baseUrl).hostname.toLowerCase()
    } catch {
      return ''
    }
    const local = ['127.0.0.1', 'localhost', '[::1]', '0.0.0.0'].includes(host) || host.endsWith('.local')
    if (!local) return host
    return /[-:]cloud$/i.test(modelName) ? 'ollama.com' : ''
  }, [baseUrl, modelName])

  const acceptExternal = externalHost !== '' && acceptedHost === externalHost

  useEffect(() => {
    setAcceptedHost(config && !config.consent_missing ? config.external_host : '')
  }, [config])

  const selectedProviderMeta = useMemo(
    () => providers.find((p) => p.id === providerType) || null,
    [providers, providerType]
  )

  const filteredModels = useMemo(() => {
    const q = modelSearch.trim().toLowerCase()
    const list = q ? models.filter((m) => `${m.id} ${m.label}`.toLowerCase().includes(q)) : models
    if (modelName && !list.some((m) => m.id === modelName)) {
      return [{ id: modelName, label: `${modelName} (actif)` }, ...list]
    }
    return list
  }, [models, modelSearch, modelName])

  const runDiscover = async (pType: string, urlVal: string, keyVal = '') => {
    setDiscovering(true)
    try {
      const res = await api.discoverAiModels({
        provider_type: pType,
        base_url: urlVal,
        api_key: keyVal,
      })
      setModels(res.models || [])
      setDiscoverInfo({ connected: Boolean(res.connected), message: res.message || '', source: res.source || 'FALLBACK' })
      if (res.models?.length > 0 && !res.models.some((m: any) => m.id === modelName)) {
        setModelName(res.models[0].id)
      }
    } catch (err: any) {
      setDiscoverInfo({ connected: false, message: err.message || 'Erreur découverte modèles.', source: 'FALLBACK' })
    } finally {
      setDiscovering(false)
    }
  }

  useEffect(() => {
    if (!open) return
    let mounted = true
    ;(async () => {
      try {
        const [provRes, cfgRes] = await Promise.all([api.getAiProviders(), api.getAiConfig()])
        if (!mounted) return
        setProviders(provRes.providers || [])
        setToolsCount(provRes.tools_count || 18)
        setConfig(cfgRes)
        setProviderType(cfgRes.provider_type)
        setBaseUrl(cfgRes.base_url)
        setModelName(cfgRes.model_name)
        setTemperature(cfgRes.temperature ?? 0.2)
        setUseAiForOcr(Boolean(cfgRes.use_ai_for_ocr))
        setApiKeyInput('')
        const disc = await api.discoverAiModels({
          provider_type: cfgRes.provider_type,
          base_url: cfgRes.base_url,
        })
        if (!mounted) return
        const foundModels = disc.models || []
        setModels(foundModels)
        setDiscoverInfo({ connected: Boolean(disc.connected), message: disc.message || '', source: disc.source || 'FALLBACK' })
        if (disc.connected && foundModels.length > 0 && !foundModels.some((m: any) => m.id === cfgRes.model_name)) {
          setModelName(foundModels[0].id)
        }
      } catch {
        // ignore initial load error
      }
    })()
    return () => {
      mounted = false
    }
  }, [open])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, sending])

  if (!open) return null

  const handleSelectProviderCard = (p: any) => {
    setProviderType(p.id)
    setBaseUrl(p.default_base_url)
    setApiKeyInput('')
    setModelSearch('')
    setCfgMsg('')
    const fallback = (p.fallback_models || []).map((m: string) => ({ id: m, label: m }))
    setModels(fallback)
    if (fallback.length > 0) setModelName(fallback[0].id)
    setDiscoverInfo(null)
    if (!p.requires_api_key) {
      runDiscover(p.id, p.default_base_url, '')
    }
  }

  const handleSaveConfig = async (e?: React.FormEvent) => {
    e?.preventDefault()
    setSavingCfg(true)
    setCfgMsg('')
    try {
      const saved = await api.saveAiConfig({
        provider_type: providerType,
        base_url: baseUrl,
        api_key: apiKeyInput.trim() ? apiKeyInput.trim() : undefined,
        model_name: modelName,
        temperature,
        use_ai_for_ocr: useAiForOcr,
        accept_external: acceptExternal,
      })
      setConfig(saved)
      setApiKeyInput('')
      setCfgMsg(`Configuration enregistrée (${saved.provider_name} • ${saved.model_name}) ✓`)
      await runDiscover(saved.provider_type, saved.base_url, '')
    } catch (err: any) {
      setCfgMsg(`Erreur : ${err.message}`)
    } finally {
      setSavingCfg(false)
    }
  }

  const handleQuickModelChange = async (nextModel: string) => {
    setModelName(nextModel)
    if (!config) return
    try {
      const saved = await api.saveAiConfig({
        provider_type: config.provider_type,
        base_url: config.base_url,
        model_name: nextModel,
        temperature: config.temperature,
        use_ai_for_ocr: config.use_ai_for_ocr,
      })
      setConfig(saved)
    } catch {
      // keep local override even if save fails
    }
  }

  const sendMessage = async (textOverride?: string) => {
    const prompt = (textOverride ?? input).trim()
    if (!prompt || sending) return
    const userItem: ChatItem = { id: `u_${Date.now()}`, role: 'user', content: prompt }
    const nextHistory = [...messages, userItem]
    setMessages(nextHistory)
    if (!textOverride) setInput('')
    setSending(true)
    try {
      const res = await api.aiChat({
        company_id: company?.id ?? null,
        fiscal_year_id: fy?.id ?? null,
        message: prompt,
        history: nextHistory.slice(-10).map((m) => ({ role: m.role, content: m.content })),
        active_page: activePage,
        model_override: modelName || undefined,
      })
      const assistantItem: ChatItem = {
        id: `a_${Date.now()}`,
        role: 'assistant',
        content: res.reply || 'Aucune réponse générée.',
        modelUsed: res.model_used,
        mode: res.mode,
        uiActions: res.ui_actions || [],
      }
      setMessages((prev) => [...prev, assistantItem])

      // Exécution automatique des actions UI (rafraîchissement / navigation demandée)
      for (const act of res.ui_actions || []) {
        if (act.type === 'REFRESH_DATA') {
          onRefreshData()
        } else if (act.type === 'NAVIGATE' && act.page) {
          onNavigate(act.page)
        }
      }
    } catch (err: any) {
      setMessages((prev) => [
        ...prev,
        {
          id: `e_${Date.now()}`,
          role: 'assistant',
          content: `Erreur lors de l'appel à l'Agent IA : ${err.message}`,
        },
      ])
    } finally {
      setSending(false)
    }
  }

  const visibleProviders = providers.filter((p) => catFilter === 'ALL' || p.category === catFilter)

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/35 backdrop-blur-[1px]" onClick={onClose}>
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xl bg-white dark:bg-forest-900 border-l border-[#dce6d2] dark:border-forest-700 shadow-2xl h-full flex flex-col"
      >
        {/* Header */}
        <div className="px-5 py-3.5 bg-[#14291a] text-white flex items-center justify-between gap-3 shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-pistache-500/20 border border-pistache-400/40 flex items-center justify-center shrink-0">
              <Bot className="w-5 h-5 text-pistache-300" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-bold tracking-tight truncate">Agent IA ZLCompta</h2>
                <span className="px-1.5 py-0.5 rounded-full bg-pistache-500/25 text-pistache-200 text-[10px] font-bold">
                  {toolsCount} outils
                </span>
              </div>
              <div className="text-[11px] text-pistache-200/80 truncate">
                {config ? `${config.provider_name} • ${modelName || config.model_name}` : 'Multi-modules • Cloud & Local'}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <div className="inline-flex p-0.5 rounded-lg bg-white/10 text-[11px]">
              <button
                type="button"
                onClick={() => setTab('CHAT')}
                className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                  tab === 'CHAT' ? 'bg-pistache-500 text-forest-950' : 'text-pistache-100 hover:bg-white/10'
                }`}
              >
                Assistant
              </button>
              <button
                type="button"
                onClick={() => setTab('CONFIG')}
                className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                  tab === 'CONFIG' ? 'bg-pistache-500 text-forest-950' : 'text-pistache-100 hover:bg-white/10'
                }`}
              >
                <Settings2 className="w-3 h-3" />
                Fournisseurs
              </button>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg hover:bg-white/10 text-pistache-100 cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* TAB 1 : CHAT MULTI-MODULES */}
        {tab === 'CHAT' && (
          <>
            {/* Barre modèle déroulant + statut connexion */}
            <div className="px-4 py-2.5 bg-[#f6f9f2] dark:bg-forest-800/70 border-b border-[#e6ece0] dark:border-forest-800 flex flex-wrap items-center justify-between gap-2 text-xs shrink-0">
              <div className="flex items-center gap-2 flex-1 min-w-[200px]">
                <span
                  className={`w-2 h-2 rounded-full shrink-0 ${
                    discoverInfo?.connected ? 'bg-emerald-500' : 'bg-amber-400'
                  }`}
                  title={discoverInfo?.message || 'Statut connexion fournisseur'}
                />
                <span className="text-[11px] font-semibold text-[#5c7361] shrink-0">Modèle :</span>
                <select
                  aria-label="Modèle IA actif"
                  value={modelName}
                  onChange={(e) => handleQuickModelChange(e.target.value)}
                  className="flex-1 min-w-0 px-2 py-1 rounded-lg bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 text-xs font-semibold text-[#14291a] dark:text-white focus:outline-none cursor-pointer"
                >
                  {filteredModels.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={discovering}
                  onClick={() => runDiscover(providerType, baseUrl, '')}
                  title="Actualiser la liste des modèles du fournisseur connecté"
                  className="p-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 hover:bg-pistache-50 cursor-pointer"
                >
                  <RefreshCw className={`w-3.5 h-3.5 text-pistache-700 ${discovering ? 'animate-spin' : ''}`} />
                </button>
              </div>
              {messages.length > 0 && (
                <button
                  type="button"
                  onClick={() => setMessages([])}
                  title="Effacer la conversation"
                  className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] text-[#5c7361] hover:text-red-600 cursor-pointer"
                >
                  <Trash2 className="w-3 h-3" /> Vider
                </button>
              )}
            </div>

            {/* Fil de discussion */}
            <div className="flex-1 overflow-y-auto p-4 space-y-4">
              {messages.length === 0 ? (
                <div className="space-y-4 py-4">
                  <div className="p-4 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#e3ecd9] dark:border-forest-700 space-y-2">
                    <div className="flex items-center gap-2 font-bold text-sm text-[#14291a] dark:text-white">
                      <Sparkles className="w-4 h-4 text-pistache-600" />
                      Copilote Comptable &amp; Fiscal Multi-Modules
                    </div>
                    <p className="text-xs text-[#445949] dark:text-slate-300 leading-relaxed">
                      Je peux lire et agir sur tous les modules de <strong>{company?.name || 'ZLCompta'}</strong> (Exercice{' '}
                      <strong>{fy?.millesime || '—'}</strong>) : Bilan, SIG, Balance, Grand Livre, Anomalies, TVA, Banque, GED/OCR,
                      Liasse fiscale, Lettrage auto, OD de révision et saisie d&apos;écritures.
                    </p>
                    {!discoverInfo?.connected && (
                      <div className="pt-1 flex items-center justify-between gap-2 text-[11px] text-amber-800 dark:text-amber-300">
                        <span>Mode autonome local actif (sans LLM externe connecté).</span>
                        <button
                          type="button"
                          onClick={() => setTab('CONFIG')}
                          className="font-bold underline cursor-pointer shrink-0"
                        >
                          Connecter Cloud / Local →
                        </button>
                      </div>
                    )}
                  </div>

                  <div>
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[#7a8f7e] mb-2">
                      Actions rapides sur tous les modules
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      {QUICK_PROMPTS.map((qp) => (
                        <button
                          key={qp.label}
                          type="button"
                          onClick={() => sendMessage(qp.prompt)}
                          className="text-left p-2.5 rounded-xl bg-white dark:bg-forest-800/80 border border-[#e3ecd9] dark:border-forest-700 hover:border-pistache-500 hover:bg-pistache-50/50 text-xs font-semibold text-[#14291a] dark:text-slate-100 cursor-pointer transition flex items-center justify-between gap-2"
                        >
                          <span>{qp.label}</span>
                          <ArrowRight className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                messages.map((m) => (
                  <div key={m.id} className={`flex flex-col ${m.role === 'user' ? 'items-end' : 'items-start'}`}>
                    <div
                      className={`max-w-[92%] rounded-2xl px-3.5 py-2.5 text-xs shadow-2xs ${
                        m.role === 'user'
                          ? 'bg-[#14291a] text-white'
                          : 'bg-[#f6f9f2] dark:bg-forest-800 border border-[#e3ecd9] dark:border-forest-700 text-[#14291a] dark:text-slate-100'
                      }`}
                    >
                      <div className="space-y-1.5 break-words">{renderFormattedText(m.content)}</div>

                      {(m.uiActions || []).filter((a) => a.type === 'WORKFLOW_PROPOSAL' && a.proposal_id).map((a) => {
                        const pid = a.proposal_id as number
                        const st = proposalStates[pid] || { status: (a.status as 'PENDING' | 'APPLIED' | 'REJECTED') || 'PENDING' }
                        const blockKeys = (a.selectable_blocks || []).map((b) => b.key)
                        const selectedKeys = proposalSelections[pid] ?? blockKeys
                        const sum = a.summary || {}
                        return (
                          <div
                            key={`wp_${pid}`}
                            className="mt-2.5 p-3 rounded-xl border border-[#c9dbb6] dark:border-forest-600 bg-white dark:bg-forest-900 space-y-2"
                          >
                            <div className="flex items-start justify-between gap-2">
                              <div className="min-w-0">
                                <div className="text-[11px] font-bold text-[#14291a] dark:text-white leading-snug">
                                  {a.title || 'Proposition de workflow'}
                                </div>
                                {a.workflow_type === 'GED_BATCH' && (
                                  <div className="text-[10.5px] text-[#5c7361] dark:text-slate-300 mt-0.5">
                                    {sum.ready_count || 0} pièce(s) · {sum.achats_count || 0} achat(s) / {sum.ventes_count || 0} vente(s) · Total TTC{' '}
                                    <strong className="num">{fmtEur(sum.total_ttc)}</strong>
                                    {sum.duplicates_skipped_count ? ` · ${sum.duplicates_skipped_count} doublon(s) écarté(s)` : ''}
                                  </div>
                                )}
                              </div>
                              {st.status === 'PENDING' && (
                                <span className="shrink-0 px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300 text-[9.5px] font-bold">
                                  Simulation (0 écriture)
                                </span>
                              )}
                              {st.status === 'APPLIED' && (
                                <span className="shrink-0 px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300 text-[9.5px] font-bold inline-flex items-center gap-1">
                                  <CheckCircle2 className="w-3 h-3" /> Appliqué en brouillard
                                </span>
                              )}
                              {st.status === 'REJECTED' && (
                                <span className="shrink-0 px-2 py-0.5 rounded-full bg-slate-200 text-slate-700 dark:bg-slate-700 dark:text-slate-200 text-[9.5px] font-bold">
                                  Annulé
                                </span>
                              )}
                            </div>

                            {(a.preview_items || []).length > 0 && (
                              <div className="max-h-36 overflow-y-auto divide-y divide-[#eef3e8] dark:divide-forest-800 border border-[#e6ece0] dark:border-forest-700 rounded-lg">
                                {(a.preview_items || []).map((it) => (
                                  <div key={it.id} className="px-2.5 py-1.5 flex items-center justify-between gap-2 text-[10.5px]">
                                    <div className="min-w-0">
                                      <div className="font-semibold truncate">{it.label}</div>
                                      {it.detail && <div className="text-[10px] text-[#7a8f7e] truncate">{it.detail}</div>}
                                    </div>
                                    {typeof it.amount === 'number' && <span className="num font-bold shrink-0">{fmtEur(it.amount)}</span>}
                                  </div>
                                ))}
                              </div>
                            )}

                            {(a.selectable_blocks || []).length > 0 && (
                              <div className="space-y-1.5">
                                {(a.selectable_blocks || []).map((b) => {
                                  const checked = selectedKeys.includes(b.key)
                                  return (
                                    <label
                                      key={b.key}
                                      className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg border border-[#e6ece0] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800/50 cursor-pointer text-[10.5px]"
                                    >
                                      <span className="flex items-center gap-2 min-w-0">
                                        <input
                                          type="checkbox"
                                          checked={checked}
                                          disabled={st.status !== 'PENDING' || st.busy}
                                          onChange={() => toggleBlockSelection(pid, b.key, blockKeys)}
                                          className="accent-pistache-600 rounded"
                                        />
                                        <span className="min-w-0">
                                          <span className="font-semibold block truncate">{b.label}</span>
                                          {b.detail && <span className="text-[10px] text-[#7a8f7e] block truncate">{b.detail}</span>}
                                        </span>
                                      </span>
                                      {typeof b.amount === 'number' && <span className="num font-bold shrink-0">{fmtEur(b.amount)}</span>}
                                    </label>
                                  )
                                })}
                              </div>
                            )}

                            {st.error && <div className="text-[10.5px] text-red-600 dark:text-red-400 font-medium">{st.error}</div>}

                            {st.status === 'APPLIED' && st.result && (
                              <div className="text-[10.5px] text-emerald-800 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/40 rounded-lg px-2.5 py-1.5">
                                {a.workflow_type === 'GED_BATCH'
                                  ? `${st.result.booked_count || 0} écriture(s) créée(s) en brouillard (${st.result.skipped_count || 0} ignorée(s)).`
                                  : `Blocs appliqués : ${(st.result.applied_blocks || []).join(', ')} ✓`}
                              </div>
                            )}

                            {st.status === 'PENDING' && (
                              <div className="flex items-center gap-2 pt-0.5">
                                <button
                                  type="button"
                                  disabled={st.busy}
                                  onClick={() => handleApplyProposal(a)}
                                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-[11px] font-bold hover:opacity-90 cursor-pointer disabled:opacity-50"
                                >
                                  {st.busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
                                  Valider et appliquer en brouillard
                                </button>
                                <button
                                  type="button"
                                  disabled={st.busy}
                                  onClick={() => handleRejectProposal(pid)}
                                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 text-[11px] font-semibold text-[#5c7361] dark:text-slate-300 hover:text-red-600 cursor-pointer disabled:opacity-50"
                                >
                                  Annuler
                                </button>
                              </div>
                            )}
                          </div>
                        )
                      })}

                      {(m.uiActions || []).map((a, i) => {
                        const pid = a.proposal_id || 0
                        if (a.type === 'MISSION')
                          return (
                            <MissionCard
                              key={`mission_${i}`}
                              action={a as unknown as MissionAction}
                              state={proposalStates[pid] || { status: 'PENDING' }}
                              onApply={(keys) => applyMission(pid, keys)}
                              onReject={() => handleRejectProposal(pid)}
                              onSend={sendMessage}
                              sending={sending}
                            />
                          )
                        if (a.type === 'MISSION_FORM')
                          return <PointageForm key={`form_${i}`} form={a as unknown as MissionFormAction} disabled={sending} onSend={sendMessage} />
                        return null
                      })}

                      {(m.uiActions || []).filter((a) => a.type === 'EMAIL_DRAFT' && a.body).map((a, idx) => {
                        const draftKey = `${m.id}_em_${idx}`
                        const isExpanded = Boolean(expandedDrafts[draftKey])
                        const subject = a.subject || 'Points en suspens'
                        const body = a.body || ''
                        const mailtoHref = `mailto:?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`
                        return (
                          <div
                            key={draftKey}
                            className="mt-2.5 p-3 rounded-xl border border-[#c9dbb6] dark:border-forest-600 bg-white dark:bg-forest-900 space-y-2"
                          >
                            <div className="flex items-start justify-between gap-2">
                              <div className="min-w-0">
                                <div className="inline-flex items-center gap-1.5 text-[11px] font-bold text-[#14291a] dark:text-white">
                                  <Mail className="w-3.5 h-3.5 text-pistache-600 shrink-0" />
                                  Brouillon d&apos;email client ({a.total_points || 0} point(s))
                                </div>
                                <div className="text-[10.5px] text-[#5c7361] dark:text-slate-300 truncate mt-0.5">
                                  Objet : <strong>{subject}</strong>
                                </div>
                              </div>
                              <span className="shrink-0 px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-800 dark:bg-forest-700 dark:text-pistache-200 text-[9.5px] font-bold">
                                Non envoyé
                              </span>
                            </div>
                            <pre
                              className={`text-[10.5px] whitespace-pre-wrap font-sans bg-[#fafbf8] dark:bg-forest-800/60 border border-[#e6ece0] dark:border-forest-700 rounded-lg p-2.5 text-[#2d4032] dark:text-slate-200 ${
                                isExpanded ? '' : 'max-h-28 overflow-hidden'
                              }`}
                            >
                              {body}
                            </pre>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => handleCopyEmailDraft(draftKey, subject, body)}
                                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-[11px] font-semibold cursor-pointer hover:opacity-90"
                              >
                                {copiedDraftKey === draftKey ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                                {copiedDraftKey === draftKey ? 'Copié ✓' : "Copier l'email"}
                              </button>
                              <a
                                href={mailtoHref}
                                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-pistache-600/40 bg-white dark:bg-forest-900 text-[11px] font-semibold text-[#14291a] dark:text-slate-100 hover:bg-pistache-50 dark:hover:bg-forest-700"
                              >
                                <Mail className="w-3.5 h-3.5 text-pistache-600" />
                                Ouvrir dans Mail
                              </a>
                              <button
                                type="button"
                                onClick={() => setExpandedDrafts((prev) => ({ ...prev, [draftKey]: !prev[draftKey] }))}
                                className="px-2 py-1.5 text-[10.5px] font-semibold text-[#5c7361] dark:text-slate-300 hover:underline cursor-pointer"
                              >
                                {isExpanded ? 'Réduire' : 'Tout afficher'}
                              </button>
                            </div>
                          </div>
                        )
                      })}

                      {(m.uiActions || []).filter((a) => a.type === 'DOWNLOAD' && a.url).length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {(m.uiActions || [])
                            .filter((a) => a.type === 'DOWNLOAD' && a.url)
                            .map((a) => (
                              <button
                                key={a.url}
                                type="button"
                                onClick={() =>
                                  api.downloadAiDocument(a.url as string, a.filename || 'document').catch((err: any) =>
                                    alert(err?.message || 'Téléchargement impossible.')
                                  )
                                }
                                className="inline-flex items-center gap-1.5 rounded-lg border border-pistache-600/40 bg-white dark:bg-forest-900 px-2.5 py-1.5 text-[11px] font-semibold text-[#14291a] dark:text-slate-100 hover:bg-pistache-50 dark:hover:bg-forest-700"
                                title={a.filename}
                              >
                                <Download className="w-3.5 h-3.5 text-pistache-600" />
                                {a.label || a.filename} ({FORMAT_LABEL[a.format || ''] || (a.format || '').toUpperCase()})
                              </button>
                            ))}
                        </div>
                      )}

                      {m.modelUsed && (
                        <div className="mt-1.5 text-[10px] text-[#7a8f7e] flex items-center justify-between gap-2">
                          <span>
                            {m.mode === 'LIVE_LLM' ? `Modèle : ${m.modelUsed}` : 'Agent autonome local ZLCompta'}
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                ))
              )}

              {sending && (
                <div className="flex items-center gap-2 text-xs text-[#5c7361]">
                  <Loader2 className="w-4 h-4 animate-spin text-pistache-600" />
                  L&apos;Agent IA interroge les modules comptables...
                </div>
              )}
              <div ref={chatEndRef} />
            </div>

            {/* Zone de saisie */}
            <form
              onSubmit={(e) => {
                e.preventDefault()
                sendMessage()
              }}
              className="p-3 border-t border-[#e6ece0] dark:border-forest-800 bg-white dark:bg-forest-900 flex items-center gap-2 shrink-0"
            >
              <input
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Demandez une analyse, une OD, un lettrage, un cadrage TVA..."
                className="flex-1 px-3.5 py-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500"
              />
              <button
                type="submit"
                disabled={sending || !input.trim()}
                className="inline-flex items-center justify-center p-2.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 cursor-pointer disabled:opacity-40"
              >
                <Send className="w-4 h-4" />
              </button>
            </form>
          </>
        )}

        {/* TAB 2 : CONNEXION FOURNISSEURS CLOUD & LOCAL + MODÈLES DÉROULANTS */}
        {tab === 'CONFIG' && (
          <form onSubmit={handleSaveConfig} className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                Fournisseur IA (Cloud ou Local)
              </h3>
              <div className="inline-flex p-0.5 rounded-lg bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[11px]">
                {(['ALL', 'LOCAL', 'CLOUD'] as const).map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => setCatFilter(cat)}
                    className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                      catFilter === cat
                        ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-2xs'
                        : 'text-[#5c7361]'
                    }`}
                  >
                    {cat === 'ALL' ? 'Tous' : cat === 'LOCAL' ? 'Local (Gratuit)' : 'Cloud'}
                  </button>
                ))}
              </div>
            </div>

            {/* Cartes des fournisseurs */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {visibleProviders.map((p) => {
                const active = providerType === p.id
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => handleSelectProviderCard(p)}
                    className={`text-left p-2.5 rounded-xl border transition cursor-pointer ${
                      active
                        ? 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-500 shadow-2xs'
                        : 'bg-[#fafbf8] dark:bg-forest-800/50 border-[#e3ecd9] dark:border-forest-700 hover:border-pistache-400'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5 truncate">
                        {p.category === 'LOCAL' ? (
                          <Cpu className="w-3.5 h-3.5 text-pistache-700 shrink-0" />
                        ) : (
                          <Cloud className="w-3.5 h-3.5 text-sky-600 shrink-0" />
                        )}
                        <span className="truncate">{p.name}</span>
                      </span>
                      <span
                        className={`px-1.5 py-0.2 rounded text-[9px] font-bold shrink-0 ${
                          p.category === 'LOCAL'
                            ? 'bg-emerald-100 text-emerald-900'
                            : 'bg-sky-100 text-sky-900'
                        }`}
                      >
                        {p.category}
                      </span>
                    </div>
                    <p className="text-[10px] text-[#5c7361] dark:text-slate-400 mt-1 line-clamp-2">
                      {p.description}
                    </p>
                  </button>
                )
              })}
            </div>

            {/* URL & Clé API */}
            <div className="p-4 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#e3ecd9] dark:border-forest-700 space-y-3">
              <div>
                <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                  URL du serveur / API
                </label>
                <input
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="http://127.0.0.1:11434"
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-xs"
                />
              </div>

              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="font-semibold text-[#445949] dark:text-slate-300 flex items-center gap-1">
                    <KeyRound className="w-3.5 h-3.5 text-pistache-700" />
                    Clé API {selectedProviderMeta?.requires_api_key ? '(chiffrée localement)' : '(optionnelle en local)'}
                  </label>
                  {config?.provider_type === providerType && config?.has_api_key && (
                    <span className="text-[10px] font-bold text-pistache-700 dark:text-pistache-400">
                      ✓ Clé enregistrée
                    </span>
                  )}
                </div>
                <input
                  type="password"
                  value={apiKeyInput}
                  onChange={(e) => setApiKeyInput(e.target.value)}
                  placeholder={
                    config?.provider_type === providerType && config?.has_api_key
                      ? '•••••••••••••••• (laisser vide pour conserver la clé actuelle)'
                      : selectedProviderMeta?.requires_api_key
                        ? 'sk-... / AIza... / clé API'
                        : 'Non requise pour Ollama / LM Studio'
                  }
                  className="w-full num px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-xs"
                />
              </div>

              {/* Bouton Découverte live + Menu Déroulant des Modèles */}
              <div className="pt-1 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <label className="font-semibold text-[#445949] dark:text-slate-300">
                    Modèle disponible ({models.length})
                  </label>
                  <button
                    type="button"
                    disabled={discovering}
                    onClick={() => runDiscover(providerType, baseUrl, apiKeyInput)}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-[11px] font-semibold cursor-pointer hover:opacity-90 disabled:opacity-50"
                  >
                    <RefreshCw className={`w-3 h-3 ${discovering ? 'animate-spin' : ''}`} />
                    {discovering ? 'Chargement...' : 'Connecter & Charger les modèles'}
                  </button>
                </div>

                {discoverInfo && (
                  <div
                    className={`p-2 rounded-xl text-[11px] font-medium border ${
                      discoverInfo.connected
                        ? 'bg-pistache-50 dark:bg-pistache-500/15 border-pistache-300 text-pistache-900 dark:text-pistache-200'
                        : 'bg-amber-50 dark:bg-amber-950/30 border-amber-200 text-amber-900 dark:text-amber-300'
                    }`}
                  >
                    {discoverInfo.message}
                  </div>
                )}

                {models.length > 12 && (
                  <input
                    value={modelSearch}
                    onChange={(e) => setModelSearch(e.target.value)}
                    placeholder="Filtrer les modèles (ex: flash, sonnet, llama, mistral, free)..."
                    className="w-full px-3 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-[11px]"
                  />
                )}

                <select
                  aria-label="Sélectionner un modèle du fournisseur"
                  value={modelName}
                  onChange={(e) => setModelName(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-xs font-semibold cursor-pointer"
                >
                  {filteredModels.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="grid grid-cols-2 gap-3 pt-1">
                <div>
                  <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">
                    Température ({temperature.toFixed(1)})
                  </label>
                  <input
                    type="range"
                    min={0}
                    max={1}
                    step={0.1}
                    value={temperature}
                    onChange={(e) => setTemperature(parseFloat(e.target.value))}
                    className="w-full accent-pistache-600"
                  />
                </div>
                <label className="flex items-start gap-2 pt-3 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={useAiForOcr}
                    onChange={(e) => setUseAiForOcr(e.target.checked)}
                    className="mt-0.5 accent-pistache-600"
                  />
                  <span className="text-[11px] leading-snug text-[#445949] dark:text-slate-300">
                    <strong>Affiner l&apos;OCR GED via l&apos;IA</strong> (extraction JSON structurée après Apple Vision)
                  </span>
                </label>
              </div>
            </div>

            {externalHost && (
              <label className="flex items-start gap-2 p-3 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 text-[11px] text-amber-900 dark:text-amber-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={acceptExternal}
                  onChange={(e) => setAcceptedHost(e.target.checked ? externalHost : '')}
                  className="mt-0.5"
                />
                <span>
                  <strong>J’accepte d’envoyer des données à {externalHost}.</strong> Vos questions, les chiffres et noms de tiers
                  que l’assistant consulte et, si l’option est cochée, le texte des factures quittent ce poste. Vérifiez que
                  votre lettre de mission et votre contrat avec ce fournisseur le permettent. Sans cet accord, l’assistant
                  répond avec le moteur local.
                </span>
              </label>
            )}

            {cfgMsg && (
              <div className="p-2.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-pistache-900 dark:text-pistache-200 font-semibold flex items-center gap-1.5">
                <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0" />
                {cfgMsg}
              </div>
            )}

            <button
              type="submit"
              disabled={savingCfg}
              className="w-full inline-flex items-center justify-center gap-1.5 py-2.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-bold cursor-pointer disabled:opacity-50"
            >
              {savingCfg ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
              Enregistrer la configuration IA
            </button>
          </form>
        )}
      </div>
    </div>
  )
}
