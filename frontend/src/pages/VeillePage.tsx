import React, { useEffect, useState } from 'react'
import { ExternalLink, Loader2, Newspaper, RefreshCw, Search } from 'lucide-react'
import { api } from '../api/client'

const DOMAINES: { id: string; label: string }[] = [
  { id: '', label: 'Tous' },
  { id: 'fiscal', label: 'Fiscal' },
  { id: 'social', label: 'Social' },
  { id: 'juridique', label: 'Juridique' },
  { id: 'comptable', label: 'Comptable' },
  { id: 'gestion', label: 'Gestion' },
  { id: 'analytique', label: 'Analytique' },
]

const STATUS_STYLE: Record<string, string> = {
  OK: 'bg-pistache-100 text-pistache-800 dark:bg-forest-800 dark:text-pistache-200',
  ERREUR: 'bg-amber-100 text-amber-800',
  BLOQUEE: 'bg-red-100 text-red-700',
}

export const VeillePage: React.FC = () => {
  const [q, setQ] = useState('')
  const [domaine, setDomaine] = useState('')
  const [results, setResults] = useState<any[]>([])
  const [sources, setSources] = useState<any[]>([])
  const [status, setStatus] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')

  const loadMeta = () => {
    api.getVeilleSources().then((d) => setSources(d.sources || [])).catch(() => {})
    api.getVeilleStatus().then(setStatus).catch(() => {})
  }

  const search = async (query = q, dom = domaine) => {
    setLoading(true)
    setError('')
    try {
      const d = await api.searchVeille({ q: query, domaine: dom, limite: 30 })
      setResults(d.resultats || [])
    } catch (e: any) {
      setError(e.message || 'Recherche impossible')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadMeta()
    search('', '')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const refresh = async () => {
    setRefreshing(true)
    setError('')
    try {
      await api.refreshVeille()
      loadMeta()
      await search()
    } catch (e: any) {
      setError(e.message || 'Collecte impossible')
    } finally {
      setRefreshing(false)
    }
  }

  const toggle = async (id: string, enabled: boolean) => {
    await api.toggleVeilleSource(id, enabled)
    loadMeta()
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white flex items-center gap-2">
            <Newspaper className="w-6 h-6 text-pistache-600" /> Veille réglementaire
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Actualités officielles fiscales, sociales, juridiques, comptables, de gestion et analytiques — consultées
            aussi par l'Agent IA, qui cite ses sources.
          </p>
          {status && (
            <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
              {status.articles} article(s) en base · dernière collecte :{' '}
              {status.derniere_collecte ? new Date(status.derniere_collecte + 'Z').toLocaleString('fr-FR') : 'jamais'}
              {status.collecte_automatique ? ` · collecte automatique toutes les ${status.intervalle_heures} h` : ' · collecte automatique désactivée'}
            </p>
          )}
        </div>
        <button
          onClick={refresh}
          disabled={refreshing}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-sm font-semibold disabled:opacity-60"
        >
          {refreshing ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
          {refreshing ? 'Collecte en cours…' : 'Collecter maintenant'}
        </button>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault()
          search()
        }}
        className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 shadow-xs space-y-3"
      >
        <div className="flex gap-2">
          <div className="relative flex-1">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-[#5c7361]" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Ex. régime simplifié TVA 2027, plafond sécurité sociale, facturation électronique…"
              className="w-full pl-9 pr-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-sm"
            />
          </div>
          <button type="submit" className="px-4 py-2 rounded-xl border border-pistache-500 text-pistache-700 dark:text-pistache-200 text-sm font-semibold">
            Rechercher
          </button>
        </div>
        <div className="flex flex-wrap gap-2">
          {DOMAINES.map((d) => (
            <button
              key={d.id || 'all'}
              type="button"
              onClick={() => {
                setDomaine(d.id)
                search(q, d.id)
              }}
              className={`px-3 py-1 rounded-full text-xs font-semibold border ${
                domaine === d.id
                  ? 'bg-pistache-600 border-pistache-600 text-white'
                  : 'border-[#dce6d2] dark:border-forest-700 text-[#36513d] dark:text-slate-300'
              }`}
            >
              {d.label}
            </button>
          ))}
        </div>
      </form>

      {error && <div className="text-sm text-red-600">{error}</div>}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <div className="xl:col-span-2 space-y-3">
          {loading && <div className="text-sm text-[#5c7361]">Recherche…</div>}
          {!loading && results.length === 0 && (
            <div className="text-sm text-[#5c7361]">Aucune actualité. Lancez une collecte ou élargissez la recherche.</div>
          )}
          {results.map((a) => (
            <article key={a.id} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 shadow-xs">
              <div className="flex items-center gap-2 text-[11px] text-[#5c7361] dark:text-slate-400">
                <span>{a.date_publication ? new Date(a.date_publication).toLocaleDateString('fr-FR') : 's.d.'}</span>
                <span>·</span>
                <span>{a.source}</span>
                {(a.domaines || []).map((d: string) => (
                  <span key={d} className="px-2 py-0.5 rounded-full bg-[#f1f5ec] dark:bg-forest-800 text-[#36513d] dark:text-pistache-200">
                    {d}
                  </span>
                ))}
              </div>
              <a href={a.url} target="_blank" rel="noreferrer" className="mt-1 block font-semibold text-[#14291a] dark:text-white hover:underline">
                {a.titre} <ExternalLink className="inline w-3 h-3" />
              </a>
              {a.extrait && <p className="text-xs text-[#36513d] dark:text-slate-300 mt-1 line-clamp-3">{a.extrait}</p>}
            </article>
          ))}
        </div>

        <aside className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 shadow-xs h-fit">
          <h2 className="text-sm font-bold mb-3">Sources officielles</h2>
          <ul className="space-y-2">
            {sources.map((s) => (
              <li key={s.id} className="flex items-start justify-between gap-2 text-xs">
                <div>
                  <div className="font-semibold">{s.name}</div>
                  <div className="text-[#5c7361]">
                    {s.articles} article(s)
                    {s.last_status && (
                      <span className={`ml-2 px-1.5 py-0.5 rounded ${STATUS_STYLE[s.last_status] || ''}`} title={s.last_error}>
                        {s.last_status}
                      </span>
                    )}
                  </div>
                </div>
                <input type="checkbox" checked={!!s.enabled} onChange={(e) => toggle(s.id, e.target.checked)} title="Activer la source" />
              </li>
            ))}
          </ul>
          <p className="text-[11px] text-[#5c7361] mt-3">
            BOSS, URSSAF et Légifrance refusent la collecte automatique : leurs nouveautés arrivent via Service-public Pro et le
            Ministère du Travail, et l'Agent IA peut les retrouver par la recherche web.
          </p>
        </aside>
      </div>
    </div>
  )
}
