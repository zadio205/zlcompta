import React, { useCallback, useEffect, useState } from 'react'
import { Check, Copy, Eye, FileSearch, Inbox, KeyRound, RotateCcw, Send, Share2, UserPlus, X } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { GedFilePreview } from '../components/GedFilePreview'
import { CabinetClientSpace, CollectOverviewRow, CollectState, Company, FiscalYear, MissingInvoice } from '../types'
import { PIECE_TYPES, frDate, isWaiting } from '../utils/collect'

interface Props {
  company: Company
  fy: FiscalYear
  onOpenAccounts?: () => void
  /** Application de bureau : donner un code au client. */
  onOpenClientCodes?: () => void
  onOpenDossier: (companyId: number) => void
}

const card = 'rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4'
const muted = 'text-[#5c7361] dark:text-slate-400'
const field =
  'w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs focus:outline-none focus:ring-2 focus:ring-pistache-500'
const primary =
  'inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50'
const secondary =
  'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border border-[#dce6d2] dark:border-forest-700 hover:bg-[#f6f9f2] dark:hover:bg-forest-800 cursor-pointer disabled:opacity-50'

const STATES: Record<CollectState, { label: string; tone: string }> = {
  A_FOURNIR: { label: 'Attendue', tone: 'bg-amber-100 text-amber-900 dark:bg-amber-500/20 dark:text-amber-200' },
  A_RENVOYER: { label: 'À renvoyer', tone: 'bg-red-100 text-red-800 dark:bg-red-500/20 dark:text-red-200' },
  A_VERIFIER: { label: 'À vérifier', tone: 'bg-sky-100 text-sky-900 dark:bg-sky-500/20 dark:text-sky-200' },
  ACCEPTEE: { label: 'Reçue', tone: 'bg-pistache-100 text-pistache-900 dark:bg-pistache-500/20 dark:text-pistache-200' },
  ANNULEE: { label: 'Annulée', tone: 'bg-slate-100 text-slate-700 dark:bg-slate-500/20 dark:text-slate-300' },
}

const EMPTY = { title: '', detail: '', category: 'ACHATS', due_on: '', monthly: false, first_month: '', last_month: '', due_day: 10 }

export const CollectePage: React.FC<Props> = ({ company, fy, onOpenAccounts, onOpenClientCodes, onOpenDossier }) => {
  const [space, setSpace] = useState<CabinetClientSpace | null>(null)
  const [overview, setOverview] = useState<CollectOverviewRow[]>([])
  const [missing, setMissing] = useState<MissingInvoice[] | null>(null)
  const [chosen, setChosen] = useState<Set<number>>(new Set())
  const [missingDue, setMissingDue] = useState('')
  const [form, setForm] = useState(EMPTY)
  const [showClosed, setShowClosed] = useState(false)
  const [refusing, setRefusing] = useState<{ id: number; reason: string } | null>(null)
  const [preview, setPreview] = useState<{ id: number; filename: string } | null>(null)
  const [ged, setGed] = useState<any[] | null>(null)
  const [share, setShare] = useState({ id: '', label: '' })
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    const [next, rows] = await Promise.all([api.getCabinetClientSpace(company.id), api.getCollectOverview()])
    setSpace(next)
    setOverview(rows)
  }, [company.id])

  useEffect(() => {
    load().catch((e) => setError(e.message))
  }, [load])

  // Les écritures sans facture dépendent de l'exercice affiché
  useEffect(() => {
    setMissing(null)
  }, [fy.id])

  const run = async (action: () => Promise<string | void>) => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      setMessage((await action()) || '')
      await load()
      return true
    } catch (e: any) {
      setError(e.message)
      return false
    } finally {
      setBusy(false)
    }
  }

  const findMissing = () =>
    run(async () => {
      const list = await api.listMissingInvoices(company.id, fy.id)
      setMissing(list)
      setChosen(new Set(list.map((m) => m.entry_id)))
    })

  const askMissing = () =>
    run(async () => {
      const { created } = await api.askMissingInvoices(company.id, { fiscal_year_id: fy.id, entry_ids: [...chosen], due_on: missingDue || null })
      setMissing(null)
      return `${created} facture(s) demandée(s) au client.`
    })

  const addRequest = async (e: React.FormEvent) => {
    e.preventDefault()
    const { title, detail, category, due_on, monthly, first_month, last_month, due_day } = form
    const ok = await run(async () => {
      if (!monthly) {
        await api.addDocumentRequest(company.id, { title, detail, category, fiscal_year_id: fy.id, due_on: due_on || null })
        return 'Demande ajoutée.'
      }
      const { created } = await api.addMonthlyDocumentRequests(company.id, {
        title, detail, category, due_day, first_month: `${first_month}-01`, last_month: `${last_month}-01`,
      })
      return created ? `${created} demande(s) mensuelle(s) ajoutée(s). Chacune apparaît chez le client à la fin de son mois.` : 'Ces mois sont déjà demandés.'
    })
    if (ok) setForm(EMPTY)
  }

  if (!space) return <div className="p-6 text-sm text-[#5c7361]">{error || 'Chargement de la collecte...'}</div>

  const requests = new Map(space.requests.map((r) => [r.id, r]))
  const toCheck = space.deposits.filter((d) => d.status === 'RECUE')
  const open = space.requests.filter((r) => isWaiting(r.state) || r.state === 'A_VERIFIER')
  const listed = showClosed ? space.requests : open
  const visible = open.filter((r) => !r.upcoming)
  const others = overview.filter((o) => o.company_id !== company.id)

  return (
    <div className="space-y-5 text-xs">
      <div>
        <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">Espace client et collecte des pièces</h1>
        <p className={`mt-0.5 ${muted}`}>
          {company.name} • Demandez les pièces, vérifiez les envois du client, partagez vos documents. Chaque envoi arrive dans la GED.
        </p>
      </div>

      {error && <div role="alert" className="p-3 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300">{error}</div>}
      {message && <div role="status" className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600">{message}</div>}

      <div className="grid grid-cols-3 gap-3">
        {[
          ['Pièces attendues', visible.filter((r) => isWaiting(r.state)).length],
          ['En retard', visible.filter((r) => r.late).length],
          ['Envois à vérifier', toCheck.length],
        ].map(([label, value]) => (
          <div key={label} className={card}>
            <div className={muted}>{label}</div>
            <div className="text-xl font-bold mt-1">{value}</div>
          </div>
        ))}
      </div>

      <div className={`${card} flex flex-wrap items-center justify-between gap-3`}>
        <p className="min-w-0">
          {space.clients.length
            ? `Accès client : ${space.clients.join(', ')}.`
            : onOpenClientCodes
              ? "Aucun client n'a encore accès à ce dossier. Donnez-lui un code : il ouvrira son espace depuis ZLCompta sur Mac ou Windows."
              : onOpenAccounts
                ? "Aucun client n'a encore accès à ce dossier. Créez son compte avec le rôle « Client »."
                : "Aucun client n'a encore accès à ce dossier. L'expert-comptable peut créer son compte."}
        </p>
        <div className="flex flex-wrap gap-2">
          {onOpenClientCodes && (
            <button type="button" onClick={onOpenClientCodes} className={secondary}>
              <KeyRound className="w-3.5 h-3.5" /> Donner un code d&apos;accès
            </button>
          )}
          {onOpenAccounts && (
            <button type="button" onClick={onOpenAccounts} className={secondary}>
              <UserPlus className="w-3.5 h-3.5" /> Comptes du cabinet
            </button>
          )}
          {space.reminder && (
            <button
              type="button"
              className={secondary}
              onClick={() =>
                navigator.clipboard
                  .writeText(space.reminder)
                  .then(() => setMessage('Relance copiée : collez-la dans votre e-mail ou votre SMS.'))
                  .catch(() => setError('Copie impossible dans ce navigateur.'))
              }
            >
              <Copy className="w-3.5 h-3.5" /> Copier la relance
            </button>
          )}
        </div>
      </div>

      <section className={`${card} space-y-3`}>
        <h2 className="font-bold text-sm">Envois à vérifier</h2>
        {toCheck.length === 0 && <p className={muted}>Aucun envoi en attente.</p>}
        <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
          {toCheck.map((d) => {
            const request = d.request_id ? requests.get(d.request_id) : undefined
            return (
              <li key={d.id} className="py-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <p className="font-semibold break-words">{d.filename || 'Réponse sans pièce'}</p>
                    <p className={muted}>
                      {request ? `Pour : ${request.title}` : 'Envoi libre'} • {d.deposited_by}, {frDate(d.deposited_at)}
                    </p>
                    {d.comment && <p className="mt-1 whitespace-pre-wrap break-words">« {d.comment} »</p>}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {d.ged_document_id && (
                      <button type="button" className={secondary} onClick={() => setPreview({ id: d.ged_document_id!, filename: d.filename })}>
                        <Eye className="w-3.5 h-3.5" /> Voir
                      </button>
                    )}
                    <button type="button" disabled={busy} className={secondary} onClick={() => setRefusing({ id: d.id, reason: '' })}>
                      <X className="w-3.5 h-3.5" /> Refuser
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      className={primary}
                      onClick={() => run(async () => ((await api.acceptDeposit(company.id, d.id)).attached ? "Pièce acceptée et rattachée à son écriture." : 'Envoi accepté.'))}
                    >
                      <Check className="w-3.5 h-3.5" /> Accepter
                    </button>
                  </div>
                </div>
                {refusing?.id === d.id && (
                  <form
                    className="flex flex-wrap gap-2"
                    onSubmit={async (e) => {
                      e.preventDefault()
                      if (await run(async () => void (await api.refuseDeposit(company.id, d.id, refusing.reason)))) setRefusing(null)
                    }}
                  >
                    <input
                      required
                      autoFocus
                      maxLength={1000}
                      aria-label="Motif du refus"
                      placeholder="Motif lu par le client, par exemple : photo illisible"
                      value={refusing.reason}
                      onChange={(e) => setRefusing({ id: d.id, reason: e.target.value })}
                      className={`${field} flex-1 min-w-52`}
                    />
                    <button type="submit" disabled={busy} className={primary}>
                      {d.ged_document_id ? 'Refuser et retirer de la GED' : 'Refuser'}
                    </button>
                    <button type="button" className={secondary} onClick={() => setRefusing(null)}>
                      Annuler
                    </button>
                  </form>
                )}
              </li>
            )
          })}
        </ul>
      </section>

      <section className={`${card} space-y-3`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-bold text-sm">Pièces demandées</h2>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} /> Afficher les demandes closes
          </label>
        </div>
        {listed.length === 0 && <p className={muted}>Aucune demande en cours.</p>}
        <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
          {listed.map((r) => (
            <li key={r.id} className="py-2.5 flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="font-semibold break-words">{r.title}</p>
                <p className={muted}>
                  {[
                    r.detail,
                    r.due_on && `échéance ${frDate(r.due_on)}`,
                    r.upcoming && r.available_on && `visible par le client le ${frDate(r.available_on)}`,
                  ]
                    .filter(Boolean)
                    .join(' • ')}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className={`px-2 py-0.5 rounded-full font-semibold ${STATES[r.state].tone}`}>{r.late ? 'En retard' : r.upcoming && r.state === 'A_FOURNIR' ? 'À venir' : STATES[r.state].label}</span>
                {isWaiting(r.state) && (
                  <>
                    <button type="button" disabled={busy} className={secondary} onClick={() => run(async () => void (await api.closeDocumentRequest(company.id, r.id, 'ACCEPTEE')))}>
                      Reçue autrement
                    </button>
                    <button type="button" disabled={busy} className={secondary} onClick={() => run(async () => void (await api.closeDocumentRequest(company.id, r.id, 'ANNULEE')))}>
                      Annuler la demande
                    </button>
                  </>
                )}
                {(r.state === 'ACCEPTEE' || r.state === 'ANNULEE') && (
                  <button type="button" disabled={busy} className={secondary} onClick={() => run(async () => void (await api.closeDocumentRequest(company.id, r.id, '')))}>
                    <RotateCcw className="w-3.5 h-3.5" /> Rouvrir
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </section>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 items-start">
        <section className={`${card} space-y-3`}>
          <h2 className="font-bold text-sm">Factures manquantes, exercice {fy.millesime}</h2>
          <p className={muted}>ZLCompta cherche les achats comptabilisés sans facture, écarte ceux dont la pièce est déjà dans la GED, et prépare les demandes.</p>
          {!missing ? (
            <button type="button" disabled={busy} onClick={findMissing} className={secondary}>
              <FileSearch className="w-3.5 h-3.5" /> Chercher les factures manquantes
            </button>
          ) : missing.length === 0 ? (
            <p>Aucune nouvelle facture à demander.</p>
          ) : (
            <>
              <label className="flex items-center gap-2 font-semibold cursor-pointer">
                <input
                  type="checkbox"
                  checked={chosen.size === missing.length}
                  onChange={(e) => setChosen(new Set(e.target.checked ? missing.map((m) => m.entry_id) : []))}
                />
                Tout sélectionner ({missing.length})
              </label>
              <ul className="max-h-72 overflow-y-auto divide-y divide-[#eef3e8] dark:divide-forest-800">
                {missing.map((m) => (
                  <li key={m.entry_id}>
                    <label className="py-1.5 flex items-center gap-2 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={chosen.has(m.entry_id)}
                        onChange={() => {
                          const next = new Set(chosen)
                          if (!next.delete(m.entry_id)) next.add(m.entry_id)
                          setChosen(next)
                        }}
                      />
                      <span className="flex-1 min-w-0 truncate">
                        {frDate(m.date)} • {m.party}
                      </span>
                      <span className="font-mono whitespace-nowrap">{fmtEur(m.amount)}</span>
                    </label>
                  </li>
                ))}
              </ul>
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-2">
                  Échéance
                  <input type="date" value={missingDue} onChange={(e) => setMissingDue(e.target.value)} className={`${field} w-auto`} />
                </label>
                <button type="button" disabled={busy || chosen.size === 0} onClick={askMissing} className={primary}>
                  <Send className="w-3.5 h-3.5" /> Demander {chosen.size} facture(s)
                </button>
              </div>
            </>
          )}
        </section>

        <form onSubmit={addRequest} className={`${card} space-y-3`}>
          <h2 className="font-bold text-sm">Demander une autre pièce</h2>
          <input required maxLength={170} aria-label="Pièce demandée" placeholder="Pièce demandée, par exemple : Relevé bancaire" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} className={field} />
          <input maxLength={2000} aria-label="Précision" placeholder="Précision pour le client (facultatif)" value={form.detail} onChange={(e) => setForm({ ...form, detail: e.target.value })} className={field} />
          <select aria-label="Type de pièce" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} className={field}>
            {PIECE_TYPES.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label}
              </option>
            ))}
          </select>
          <label className="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" checked={form.monthly} onChange={(e) => setForm({ ...form, monthly: e.target.checked })} /> Demander chaque mois
          </label>
          {form.monthly ? (
            <div className="grid grid-cols-3 gap-2">
              <label>
                Du mois
                <input required type="month" pattern="\d{4}-\d{2}" placeholder="2026-01" value={form.first_month} onChange={(e) => setForm({ ...form, first_month: e.target.value })} className={field} />
              </label>
              <label>
                Au mois
                <input required type="month" pattern="\d{4}-\d{2}" placeholder="2026-12" value={form.last_month} onChange={(e) => setForm({ ...form, last_month: e.target.value })} className={field} />
              </label>
              <label>
                Le (mois suivant)
                <input required type="number" min={1} max={31} value={form.due_day} onChange={(e) => setForm({ ...form, due_day: Number(e.target.value) })} className={field} />
              </label>
            </div>
          ) : (
            <label className="block">
              Échéance (facultatif)
              <input type="date" value={form.due_on} onChange={(e) => setForm({ ...form, due_on: e.target.value })} className={field} />
            </label>
          )}
          <button type="submit" disabled={busy} className={primary}>
            <Send className="w-3.5 h-3.5" /> Demander
          </button>
        </form>

        <section className={`${card} space-y-3`}>
          <h2 className="font-bold text-sm">Documents partagés avec le client</h2>
          {space.shared.length === 0 && <p className={muted}>Aucun document partagé. Le client ne voit rien d&apos;autre de la GED que ses propres envois.</p>}
          <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
            {space.shared.map((s) => (
              <li key={s.id} className="py-2 flex items-center justify-between gap-3">
                <span className="min-w-0 break-words">
                  <strong>{s.label}</strong> <span className={muted}>• depuis le {frDate(s.shared_at)}</span>
                </span>
                <button type="button" disabled={busy} className={secondary} onClick={() => run(async () => void (await api.unshareDocument(company.id, s.id)))}>
                  Ne plus partager
                </button>
              </li>
            ))}
          </ul>
          {ged === null ? (
            <button type="button" disabled={busy} className={secondary} onClick={() => run(async () => setGed(await api.listGed(company.id)))}>
              <Share2 className="w-3.5 h-3.5" /> Partager une pièce de la GED
            </button>
          ) : (
            <form
              className="space-y-2"
              onSubmit={async (e) => {
                e.preventDefault()
                const ok = await run(async () => {
                  await api.shareGedDocument(company.id, Number(share.id), share.label)
                  return 'Document partagé avec le client.'
                })
                if (ok) {
                  setGed(null)
                  setShare({ id: '', label: '' })
                }
              }}
            >
              <select required aria-label="Pièce de la GED" value={share.id} onChange={(e) => setShare({ ...share, id: e.target.value })} className={field}>
                <option value="">{ged.length ? 'Choisir une pièce' : 'La GED de ce dossier est vide'}</option>
                {ged.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.filename}
                  </option>
                ))}
              </select>
              <input maxLength={200} aria-label="Nom affiché au client" placeholder="Nom affiché au client, par exemple : Bilan 2025" value={share.label} onChange={(e) => setShare({ ...share, label: e.target.value })} className={field} />
              <button type="submit" disabled={busy} className={primary}>
                Partager
              </button>
            </form>
          )}
        </section>

        {others.length > 0 && (
          <section className={`${card} space-y-3`}>
            <h2 className="font-bold text-sm">Collecte dans les autres dossiers</h2>
            <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
              {others.map((o) => (
                <li key={o.company_id} className="py-2 flex items-center justify-between gap-3">
                  <button type="button" onClick={() => onOpenDossier(o.company_id)} className="min-w-0 truncate font-semibold underline cursor-pointer">
                    {o.name}
                  </button>
                  <span className="whitespace-nowrap">
                    {[o.to_check > 0 && `${o.to_check} à vérifier`, o.waiting > 0 && `${o.waiting} attendue(s)`, o.late > 0 && `${o.late} en retard`].filter(Boolean).join(' • ')}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>

      {preview && (
        <div className="fixed inset-0 z-50 bg-black/45 flex items-center justify-center p-4" onClick={() => setPreview(null)}>
          <div role="dialog" aria-label={preview.filename} onClick={(e) => e.stopPropagation()} className="bg-white dark:bg-forest-900 rounded-2xl w-full max-w-3xl h-[85vh] flex flex-col p-4 gap-3">
            <div className="flex items-center justify-between gap-3">
              <h2 className="font-bold text-sm truncate flex items-center gap-2">
                <Inbox className="w-4 h-4 shrink-0" /> {preview.filename}
              </h2>
              <button type="button" aria-label="Fermer" onClick={() => setPreview(null)} className="p-1.5 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex-1 min-h-0">
              <GedFilePreview url={api.getGedFileUrl(company.id, preview.id)} filename={preview.filename} />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
