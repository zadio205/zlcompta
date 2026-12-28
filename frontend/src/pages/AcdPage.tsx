import React, { useEffect, useState } from 'react'
import { ArrowDownToLine, ArrowLeftRight, ArrowUpFromLine, Paperclip, Pencil, RefreshCw, Unlink } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { card, errorBox, input, label, primary, secondary } from '../components/temps/common'
import type { AcdComparison, AcdConnection, AcdDossier, AcdKind, AcdOutgoingStatus, AcdState, Company, FiscalYear } from '../types'

const frDate = (iso: string) => iso.split('-').reverse().join('/')
const plural = (n: number, word: string) => `${n.toLocaleString('fr-FR')} ${word}${n > 1 ? 's' : ''}`
const h2 = 'text-sm font-bold text-[#14291a] dark:text-white'
const muted = 'text-[11px] text-[#5c7361] dark:text-slate-400'
const th = 'px-3 py-2 text-left font-semibold text-[#5c7361] dark:text-slate-400'
const td = 'px-3 py-2 align-top'
const doneBox = 'p-3 rounded-xl bg-pistache-50 dark:bg-forest-800 border border-pistache-300 font-semibold text-pistache-900 dark:text-pistache-300'
const warnBox = 'p-3 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-amber-900 dark:text-amber-200'

const PACKET = 20 // le serveur envoie au plus vingt écritures par demande
const SHOWN = 200

const STATUS: Record<AcdOutgoingStatus, [string, string]> = {
  A_ENVOYER: ['À envoyer', 'bg-pistache-100 text-pistache-900 dark:bg-pistache-500/20 dark:text-pistache-300'],
  A_RELIER: ['Code à indiquer', 'bg-amber-100 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200'],
  INCERTAINE: ['Sans réponse', 'bg-amber-100 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200'],
  ECART: ['Écart', 'bg-red-100 text-red-800 dark:bg-red-950/50 dark:text-red-300'],
  BLOQUEE: ['Ne part pas', 'bg-[#eef3e8] text-[#5c7361] dark:bg-forest-800 dark:text-slate-300'],
  PRESENTE: ['Dans ACD', 'bg-[#eef3e8] text-[#5c7361] dark:bg-forest-800 dark:text-slate-300'],
  FAITE: ['Échangée', 'bg-[#eef3e8] text-[#5c7361] dark:bg-forest-800 dark:text-slate-300'],
}
const KIND: Record<AcdKind, string> = { JOURNAL: 'Journal', GENERAL: 'Compte', FOURNISSEUR: 'Fournisseur', CLIENT: 'Client' }

type Run = (action: () => Promise<void>) => Promise<void>

const ConnectionForm: React.FC<{ saved: AcdConnection; run: Run; busy: boolean; onSaved: (c: AcdConnection) => void; onCancel?: () => void }> = ({
  saved,
  run,
  busy,
  onSaved,
  onCancel,
}) => {
  const [url, setUrl] = useState(saved.api_url || '')
  const [mode, setMode] = useState(saved.auth_mode || 'LOGIN')
  const [login, setLogin] = useState(saved.login || '')
  const [secret, setSecret] = useState('')
  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    run(async () => onSaved(await api.saveAcdConnection({ api_url: url, auth_mode: mode, login, secret })))
  }
  return (
    <form onSubmit={submit} className="grid grid-cols-1 md:grid-cols-2 gap-3" autoComplete="off">
      <div>
        <label htmlFor="acd-url" className={label}>Adresse du serveur ACD</label>
        <input id="acd-url" className={input} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://acd.moncabinet.fr/cnx" required />
        <p className={`${muted} mt-1`}>Dans ACD : Aide, puis Infrastructure ACD.</p>
      </div>
      <div>
        <label htmlFor="acd-mode" className={label}>Mode de connexion</label>
        <select id="acd-mode" className={input} value={mode} onChange={(e) => setMode(e.target.value as 'LOGIN' | 'API_KEY')}>
          <option value="LOGIN">Identifiant et mot de passe</option>
          <option value="API_KEY">Clé API</option>
        </select>
      </div>
      {mode === 'LOGIN' && (
        <div>
          <label htmlFor="acd-login" className={label}>Identifiant ACD</label>
          <input id="acd-login" className={input} value={login} onChange={(e) => setLogin(e.target.value)} autoComplete="off" required />
          <p className={`${muted} mt-1`}>De préférence un collaborateur réservé à cet usage.</p>
        </div>
      )}
      <div>
        <label htmlFor="acd-secret" className={label}>{mode === 'LOGIN' ? 'Mot de passe ACD' : 'Clé API'}</label>
        <input id="acd-secret" type="password" className={input} value={secret} onChange={(e) => setSecret(e.target.value)} autoComplete="new-password" required />
        <p className={`${muted} mt-1`}>Gardé chiffré par ZLCompta, jamais réaffiché.</p>
      </div>
      <div className="md:col-span-2 flex gap-2">
        <button type="submit" className={primary} disabled={busy}>Se connecter à ACD</button>
        {onCancel && <button type="button" className={secondary} onClick={onCancel}>Annuler</button>}
      </div>
    </form>
  )
}

const DossierChoice: React.FC<{ company: Company; run: Run; busy: boolean; onLinked: (s: AcdState) => void }> = ({ company, run, busy, onLinked }) => {
  const [dossiers, setDossiers] = useState<AcdDossier[] | null>(null)
  const [code, setCode] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const load = () =>
    run(async () => {
      const rows = await api.listAcdDossiers()
      setDossiers(rows)
      setCode(rows.find((d) => d.siren && d.siren === company.siren)?.code || '')
    })
  if (!dossiers)
    return (
      <div className="space-y-2">
        <p>Indiquez à quel dossier d'ACD correspond {company.name}.</p>
        <button type="button" className={primary} onClick={load} disabled={busy}>Afficher les dossiers ACD</button>
      </div>
    )
  if (!dossiers.length) return <p className={warnBox}>Ce compte ACD n'a accès à aucun dossier. Dans ACD, partagez-les en comptabilité : Outils, puis Gestion du partage.</p>
  const chosen = dossiers.find((d) => d.code === code)
  const differs = chosen && chosen.siren !== company.siren
  return (
    <div className="space-y-3">
      <div className="max-w-xl">
        <label htmlFor="acd-dossier" className={label}>Dossier ACD</label>
        <select
          id="acd-dossier"
          className={input}
          value={code}
          onChange={(e) => {
            setCode(e.target.value)
            setConfirmed(false)
          }}
        >
          <option value="">Choisir un dossier</option>
          {dossiers.map((d) => (
            <option key={d.code} value={d.code}>{[d.name, d.code, d.siren].filter(Boolean).join(' · ')}</option>
          ))}
        </select>
      </div>
      {chosen && !differs && <p className={muted}>Même SIREN des deux côtés : {company.siren}.</p>}
      {differs && (
        <label className={`${warnBox} flex gap-2 items-start cursor-pointer`}>
          <input type="checkbox" className="mt-0.5" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
          <span>
            {chosen.siren ? `Le SIREN de ce dossier ACD est ${chosen.siren}, celui de ZLCompta est ${company.siren}.` : "Ce dossier ACD n'a pas de SIRET."} Je confirme
            qu'il s'agit de la même entreprise.
          </span>
        </label>
      )}
      <button
        type="button"
        className={primary}
        disabled={busy || !chosen || (differs && !confirmed)}
        onClick={() => run(async () => onLinked(await api.linkAcdDossier(company.id, code, confirmed)))}
      >
        Relier ce dossier
      </button>
    </div>
  )
}

const MissingCodes: React.FC<{ company: Company; data: AcdComparison; run: Run; busy: boolean; onSaved: () => Promise<void> }> = ({ company, data, run, busy, onSaved }) => {
  const [codes, setCodes] = useState<Record<string, string>>({})
  const [creating, setCreating] = useState<{ key: string; code: string; name: string } | null>(null)
  const keyOf = (m: { kind: string; zl_code: string }) => `${m.kind}|${m.zl_code}`
  const known = (kind: AcdKind, code: string) => data.choices[kind].some((c) => c.code === code)
  const ready = data.missing.filter((m) => known(m.kind, codes[keyOf(m)] || ''))
  const kinds = [...new Set(data.missing.map((m) => m.kind))]
  return (
    <section className={`${card} p-4 space-y-3`} aria-label="Codes ACD à indiquer">
      <div>
        <h2 className={h2}>Codes ACD à indiquer</h2>
        <p className={muted}>ZLCompta n'a pas trouvé leur équivalent dans ACD. Votre choix est retenu pour ce dossier.</p>
      </div>
      {kinds.map((kind) => (
        <datalist key={kind} id={`acd-codes-${kind}`}>
          {data.choices[kind].map((c) => (
            <option key={c.code} value={c.code}>{c.label}</option>
          ))}
        </datalist>
      ))}
      <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800 max-h-96 overflow-y-auto pr-2">
        {data.missing.slice(0, SHOWN).map((m) => {
          const key = keyOf(m)
          const typed = codes[key] || ''
          const found = data.choices[m.kind].find((c) => c.code === typed)
          return (
            <li key={key} className="py-2.5 space-y-2">
              <div className="flex flex-wrap items-center gap-3">
                <div className="min-w-[220px] flex-1">
                  <span className="font-semibold">{KIND[m.kind]} {m.zl_code}</span> {m.label !== m.zl_code && m.label}
                  <span className={`${muted} block`}>{plural(m.count, 'écriture')}</span>
                </div>
                <div className="w-64">
                  <input
                    className={input}
                    list={`acd-codes-${m.kind}`}
                    aria-label={`Code ACD pour ${m.zl_code}`}
                    placeholder="Code ou début du nom"
                    value={typed}
                    onChange={(e) => setCodes({ ...codes, [key]: e.target.value.trim() })}
                  />
                  {typed && <span className={muted}>{found ? found.label : 'Code absent de ce dossier ACD.'}</span>}
                </div>
                {(m.kind === 'FOURNISSEUR' || m.kind === 'CLIENT') && (
                  <button type="button" className={secondary} onClick={() => setCreating({ key, code: m.suggested_code, name: m.label })}>Créer dans ACD</button>
                )}
              </div>
              {creating?.key === key && (
                <div className="flex flex-wrap items-end gap-2 p-3 rounded-xl bg-[#f4f7f0] dark:bg-forest-800">
                  <div className="w-40">
                    <label htmlFor="acd-new-code" className={label}>Code du tiers</label>
                    <input id="acd-new-code" className={input} value={creating.code} onChange={(e) => setCreating({ ...creating, code: e.target.value })} />
                  </div>
                  <div className="flex-1 min-w-[200px]">
                    <label htmlFor="acd-new-name" className={label}>Nom</label>
                    <input id="acd-new-name" className={input} maxLength={50} value={creating.name} onChange={(e) => setCreating({ ...creating, name: e.target.value })} />
                  </div>
                  <button
                    type="button"
                    className={primary}
                    disabled={busy || !creating.code.trim() || !creating.name.trim()}
                    onClick={() =>
                      run(async () => {
                        await api.createAcdParty(company.id, { kind: m.kind, zl_code: m.zl_code, code: creating.code, label: creating.name })
                        setCreating(null)
                        await onSaved()
                      })
                    }
                  >
                    Créer ce tiers dans ACD
                  </button>
                  <button type="button" className={secondary} onClick={() => setCreating(null)}>Annuler</button>
                </div>
              )}
            </li>
          )
        })}
      </ul>
      <button
        type="button"
        className={primary}
        disabled={busy || !ready.length}
        onClick={() =>
          run(async () => {
            await api.saveAcdMappings(company.id, ready.map((m) => ({ kind: m.kind, zl_code: m.zl_code, acd_code: codes[keyOf(m)] })))
            await onSaved()
          })
        }
      >
        Enregistrer {ready.length > 0 && plural(ready.length, 'code')}
      </button>
    </section>
  )
}

export const AcdPage: React.FC<{ company: Company; fy: FiscalYear; canAdminister: boolean }> = ({ company, fy, canAdminister }) => {
  const [connection, setConnection] = useState<AcdConnection | null>(null)
  const [state, setState] = useState<AcdState | null>(null)
  const [editing, setEditing] = useState(false)
  const [data, setData] = useState<AcdComparison | null>(null)
  const [tab, setTab] = useState<'VERS' | 'DEPUIS'>('VERS')
  const [everything, setEverything] = useState(false)
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [received, setReceived] = useState<Set<string>>(new Set())
  const [withDocuments, setWithDocuments] = useState(true)
  const [progress, setProgress] = useState('')
  const [error, setError] = useState('')
  const [done, setDone] = useState('')
  const [problems, setProblems] = useState<string[]>([])
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let current = true
    Promise.all([api.getAcdConnection(), api.getAcdState(company.id)])
      .then(([c, s]) => {
        if (!current) return
        setConnection(c)
        setState(s)
      })
      .catch((e) => current && setError(e.message))
    return () => {
      current = false
    }
  }, [company.id])

  /** Un seul échange à la fois : deux clics n'envoient pas deux fois. */
  const run: Run = async (action) => {
    if (busy) return
    setBusy(true)
    setError('')
    setDone('')
    setProblems([])
    try {
      await action()
    } catch (e: any) {
      setError(e.message)
    } finally {
      setProgress('')
      setBusy(false)
    }
  }

  const compare = async () => {
    setProgress('Lecture du dossier dans ACD…')
    const res = await api.compareAcd(company.id, fy.id)
    setData(res)
    setState(res)
    const ready = new Set(res.outgoing.filter((e) => e.status === 'A_ENVOYER').map((e) => e.entry_id))
    const waiting = new Set(res.incoming.filter((e) => !e.blocked).map((e) => e.key))
    setPicked((old) => new Set([...old].filter((id) => ready.has(id))))
    setReceived((old) => new Set([...old].filter((key) => waiting.has(key))))
    return res
  }

  const send = () =>
    run(async () => {
      const ids = [...picked]
      const nums = new Map(data!.outgoing.map((e) => [e.entry_id, `${e.journal} ${e.piece || e.num}`]))
      const notes: string[] = []
      let sent = 0
      let left = 0
      for (let i = 0; i < ids.length; i += PACKET) {
        setProgress(`Envoi vers ACD : ${i} sur ${ids.length}…`)
        const res = await api.sendToAcd(company.id, fy.id, ids.slice(i, i + PACKET), withDocuments)
        sent += res.results.filter((r) => r.sent).length
        notes.push(...res.results.filter((r) => r.message).map((r) => `${nums.get(r.entry_id)} : ${r.message}`))
        if (res.stopped) {
          left = ids.length - i - res.results.length
          break
        }
      }
      setProblems(notes)
      if (left) setError(`Envoi arrêté : ${plural(left, 'écriture')} non ${left > 1 ? 'tentées' : 'tentée'}.`)
      if (sent) setDone(`${plural(sent, 'écriture')} dans ACD.`)
      await compare()
    })

  const receive = () =>
    run(async () => {
      setProgress('Réception des écritures…')
      const res = await api.receiveFromAcd(company.id, fy.id, [...received])
      setProblems(res.refused.map((r) => `${r.journal} ${r.num} : ${r.message}`))
      if (res.received) setDone(`${plural(res.received, 'écriture')} en brouillard dans ZLCompta. Relisez puis validez dans Saisie & Journaux.`)
      await compare()
    })

  if (!connection || !state) return error ? <p role="alert" className={errorBox}>{error}</p> : <p className="text-sm text-[#5c7361]">Chargement…</p>

  const showForm = canAdminister && (!connection.connected || editing || connection.readable === false)
  const ready = data?.outgoing.filter((e) => e.status === 'A_ENVOYER') || []
  const outgoing = everything ? data?.outgoing || [] : data?.outgoing.filter((e) => !['FAITE', 'PRESENTE'].includes(e.status)) || []
  const waiting = data?.incoming.filter((e) => !e.blocked) || []
  const toggle = <T,>(set: Set<T>, value: T) => {
    const next = new Set(set)
    if (!next.delete(value)) next.add(value)
    return next
  }

  return (
    <div className="space-y-4 text-xs text-[#14291a] dark:text-slate-100">
      <div>
        <h1 className="text-lg font-bold flex items-center gap-2"><ArrowLeftRight className="w-5 h-5" /> Liaison ACD</h1>
        <p className={muted}>Envoyez les écritures de ZLCompta dans i-Suite Expert, et recevez celles saisies dans ACD. Rien ne part sans votre clic.</p>
      </div>

      {error && <p role="alert" className={errorBox}>{error}</p>}
      {done && <p role="status" className={doneBox}>{done}</p>}
      {problems.length > 0 && (
        <ul className={`${warnBox} space-y-1 max-h-60 overflow-y-auto`} aria-label="Points à lire">
          {problems.map((p, i) => <li key={i}>{p}</li>)}
        </ul>
      )}

      <section className={`${card} p-4 space-y-3`} aria-label="Connexion à ACD">
        <h2 className={h2}>Serveur ACD du cabinet</h2>
        {connection.readable === false && <p className={warnBox}>Le mot de passe ACD n'est plus lisible sur ce poste. {canAdminister ? 'Saisissez-le de nouveau.' : "Demandez à l'expert-comptable de le saisir de nouveau."}</p>}
        {showForm ? (
          <ConnectionForm
            saved={connection}
            run={run}
            busy={busy}
            onSaved={(c) => {
              setConnection(c)
              setState({ ...state, connected: true })
              setEditing(false)
              setDone('ZLCompta est connecté à ACD.')
            }}
            onCancel={editing ? () => setEditing(false) : undefined}
          />
        ) : connection.connected ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="flex-1 min-w-[220px]">
              Connecté{connection.api_url && ` à ${connection.api_url}`}{connection.login && `, compte ${connection.login}`}.
            </span>
            {canAdminister && (
              <>
                <button type="button" className={secondary} onClick={() => setEditing(true)}><Pencil className="w-3.5 h-3.5" /> Modifier</button>
                <button
                  type="button"
                  className={secondary}
                  disabled={busy}
                  onClick={() =>
                    window.confirm('Oublier la connexion à ACD ? Tous les dossiers sont concernés. Les écritures déjà échangées restent en place.') &&
                    run(async () => {
                      setConnection(await api.deleteAcdConnection())
                      setState({ ...state, connected: false })
                      setData(null)
                    })
                  }
                >
                  Oublier
                </button>
              </>
            )}
          </div>
        ) : (
          <p>L'expert-comptable doit d'abord connecter ZLCompta au serveur ACD.</p>
        )}
      </section>

      {connection.connected && (
        <section className={`${card} p-4 space-y-3`} aria-label="Dossier relié">
          <h2 className={h2}>Dossier relié</h2>
          {state.link ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="flex-1 min-w-[220px]">
                {company.name} est relié au dossier ACD <strong>{state.link.name || state.link.code}</strong> ({state.link.code}).
              </span>
              {canAdminister && (
                <button
                  type="button"
                  className={secondary}
                  disabled={busy}
                  onClick={() =>
                    window.confirm('Ne plus relier ce dossier ? Les codes ACD choisis seront oubliés. Les écritures déjà échangées restent en place.') &&
                    run(async () => {
                      setState(await api.unlinkAcdDossier(company.id))
                      setData(null)
                    })
                  }
                >
                  <Unlink className="w-3.5 h-3.5" /> Ne plus relier
                </button>
              )}
              <button type="button" className={primary} disabled={busy} onClick={() => run(async () => void (await compare()))}>
                <RefreshCw className="w-3.5 h-3.5" /> {data ? 'Comparer de nouveau' : `Comparer l'exercice ${fy.millesime}`}
              </button>
            </div>
          ) : canAdminister ? (
            <DossierChoice company={company} run={run} busy={busy} onLinked={setState} />
          ) : (
            <p>L'expert-comptable doit d'abord choisir le dossier ACD.</p>
          )}
          {progress && <p role="status" className={muted}>{progress}</p>}
        </section>
      )}

      {data && state.link && (
        <>
          {data.missing.length > 0 && <MissingCodes company={company} data={data} run={run} busy={busy} onSaved={async () => void (await compare())} />}

          <section className={`${card} p-4 space-y-3`}>
            <div role="tablist" aria-label="Sens de l'échange" className="flex flex-wrap gap-1">
              {([['VERS', 'Vers ACD', ready.length], ['DEPUIS', 'Depuis ACD', waiting.length]] as const).map(([id, name, count]) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={tab === id}
                  onClick={() => setTab(id)}
                  className={`px-3.5 py-2 rounded-xl text-xs font-semibold cursor-pointer ${
                    tab === id ? 'bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950' : 'text-[#5c7361] dark:text-slate-300 hover:bg-[#eef3e8] dark:hover:bg-forest-800'
                  }`}
                >
                  {name} ({count})
                </button>
              ))}
            </div>

            {tab === 'VERS' ? (
              <>
                <div className="flex flex-wrap items-center gap-3">
                  <button type="button" className={secondary} disabled={!ready.length} onClick={() => setPicked(picked.size === ready.length ? new Set() : new Set(ready.map((e) => e.entry_id)))}>
                    {ready.length > 0 && picked.size === ready.length ? 'Tout décocher' : `Cocher tout (${ready.length})`}
                  </button>
                  <label className="flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" checked={withDocuments} onChange={(e) => setWithDocuments(e.target.checked)} /> Joindre la pièce de chaque écriture
                  </label>
                  <label className="flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" checked={everything} onChange={(e) => setEverything(e.target.checked)} /> Montrer aussi celles déjà dans ACD
                  </label>
                  <button type="button" className={`${primary} ml-auto`} disabled={busy || !picked.size} onClick={send}>
                    <ArrowUpFromLine className="w-3.5 h-3.5" /> Envoyer {picked.size > 0 && plural(picked.size, 'écriture')} vers ACD
                  </button>
                </div>
                {outgoing.length ? (
                  <div className="overflow-x-auto">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-[#e6ece0] dark:border-forest-800">
                          <th className={th}><span className="sr-only">Envoyer</span></th>
                          <th className={th}>Date</th><th className={th}>Journal</th><th className={th}>Pièce</th><th className={th}>Libellé</th>
                          <th className={`${th} text-right`}>Montant</th><th className={th}>État</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                        {outgoing.slice(0, SHOWN).map((e) => (
                          <tr key={e.entry_id}>
                            <td className={td}>
                              <input
                                type="checkbox"
                                aria-label={`Envoyer ${e.piece || e.num}`}
                                disabled={e.status !== 'A_ENVOYER'}
                                checked={picked.has(e.entry_id)}
                                onChange={() => setPicked(toggle(picked, e.entry_id))}
                              />
                            </td>
                            <td className={`${td} whitespace-nowrap`}>{frDate(e.date)}</td>
                            <td className={td}>{e.journal}</td>
                            <td className={`${td} whitespace-nowrap`}>
                              {e.piece} {e.documents > 0 && <Paperclip className="inline w-3 h-3" aria-label="Avec pièce jointe" />}
                            </td>
                            <td className={td}>{e.label}{!e.validated && <span className={`${muted} block`}>Brouillard</span>}</td>
                            <td className={`${td} text-right whitespace-nowrap font-mono`}>{fmtEur(e.amount)}</td>
                            <td className={td}>
                              <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold whitespace-nowrap ${STATUS[e.status][1]}`}>{STATUS[e.status][0]}</span>
                              {e.message && <span className={`${muted} block mt-1 max-w-xs`}>{e.message}</span>}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p>Aucune écriture à envoyer : ACD a déjà celles de cet exercice.</p>
                )}
                {outgoing.length > SHOWN && <p className={muted}>{SHOWN} lignes affichées sur {outgoing.length.toLocaleString('fr-FR')}. « Cocher tout » les prend toutes.</p>}
              </>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-3">
                  <button type="button" className={secondary} disabled={!waiting.length} onClick={() => setReceived(received.size === waiting.length ? new Set() : new Set(waiting.map((e) => e.key)))}>
                    {waiting.length > 0 && received.size === waiting.length ? 'Tout décocher' : `Cocher tout (${waiting.length})`}
                  </button>
                  <span className={muted}>Elles arrivent en brouillard. Le lettrage et les pièces restent dans ACD.</span>
                  <button type="button" className={`${primary} ml-auto`} disabled={busy || !received.size || fy.is_closed} onClick={receive}>
                    <ArrowDownToLine className="w-3.5 h-3.5" /> Recevoir {received.size > 0 && plural(received.size, 'écriture')}
                  </button>
                </div>
                {fy.is_closed && <p className={warnBox}>Cet exercice est clôturé dans ZLCompta : il ne reçoit plus d'écriture.</p>}
                {data.incoming.length ? (
                  <div className="overflow-x-auto">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-[#e6ece0] dark:border-forest-800">
                          <th className={th}><span className="sr-only">Recevoir</span></th>
                          <th className={th}>Date</th><th className={th}>Journal</th><th className={th}>N° dans ACD</th><th className={th}>Pièce</th><th className={th}>Libellé</th>
                          <th className={`${th} text-right`}>Montant</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                        {data.incoming.slice(0, SHOWN).map((e) => (
                          <tr key={e.key}>
                            <td className={td}>
                              <input
                                type="checkbox"
                                aria-label={`Recevoir ${e.journal} ${e.num}`}
                                disabled={!!e.blocked}
                                checked={received.has(e.key)}
                                onChange={() => setReceived(toggle(received, e.key))}
                              />
                            </td>
                            <td className={`${td} whitespace-nowrap`}>{frDate(e.date)}</td>
                            <td className={td}>{e.journal}</td>
                            <td className={td}>{e.num}</td>
                            <td className={td}>{e.piece}</td>
                            <td className={td}>{e.label}{e.blocked && <span className="block text-[11px] text-red-700 dark:text-red-300">{e.blocked}</span>}</td>
                            <td className={`${td} text-right whitespace-nowrap font-mono`}>{fmtEur(e.amount)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p>Aucune écriture à recevoir : ZLCompta a déjà celles d'ACD.</p>
                )}
                {data.incoming.length > SHOWN && <p className={muted}>{SHOWN} lignes affichées sur {data.incoming.length.toLocaleString('fr-FR')}. « Cocher tout » les prend toutes.</p>}
              </>
            )}
          </section>
        </>
      )}
    </div>
  )
}
