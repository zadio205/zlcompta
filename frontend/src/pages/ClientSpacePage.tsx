import React, { useCallback, useEffect, useRef, useState } from 'react'
import { AlertTriangle, Camera, CheckCircle2, Clock, Download, FileText, Loader2, LogOut, MessageSquare, Upload } from 'lucide-react'
import { api } from '../api/client'
import type { ServerSession } from '../components/AuthGate'
import { BackToMyFiles } from '../components/JoinCabinet'
import { SharedStatements } from '../components/SharedStatements'
import { ZlLogo } from '../components/ZlLogo'
import { ClientDeposit, ClientSpaceView, DocumentRequest } from '../types'
import { PIECE_TYPES, frDate, isWaiting } from '../utils/collect'

const card = 'rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-800'
const muted = 'text-[#5c7361] dark:text-slate-400'
const primary =
  'inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50'
const field =
  'w-full px-3 py-2.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-base sm:text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500'

const DEPOSIT_STATUS: Record<ClientDeposit['status'], { label: string; tone: string }> = {
  RECUE: { label: 'Reçue, en cours de vérification', tone: 'text-sky-700 dark:text-sky-300' },
  ACCEPTEE: { label: 'Acceptée', tone: 'text-pistache-700 dark:text-pistache-400' },
  REFUSEE: { label: 'À renvoyer', tone: 'text-red-700 dark:text-red-300' },
}

type Send = (label: string, files: File[], data: { requestId?: number; category?: string; comment?: string }) => Promise<boolean>

/** Bouton qui ouvre l'appareil photo, la photothèque ou les fichiers du téléphone. */
const FileButton: React.FC<{ label: string; accept: string; disabled: boolean; onFiles: (files: File[]) => void; icon?: React.ReactNode }> = ({
  label,
  accept,
  disabled,
  onFiles,
  icon,
}) => {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        accept={accept}
        aria-label={label}
        onChange={(e) => {
          const files = Array.from(e.target.files || [])
          e.target.value = '' // le même fichier peut être choisi de nouveau
          if (files.length) onFiles(files)
        }}
      />
      <button type="button" disabled={disabled} onClick={() => input.current?.click()} className={primary}>
        {icon ?? <Camera className="w-4 h-4" />} {label}
      </button>
    </>
  )
}

const RequestCard: React.FC<{ request: DocumentRequest; lastRefusal: string; accept: string; busy: boolean; readOnly: boolean; send: Send }> = ({
  request,
  lastRefusal,
  accept,
  busy,
  readOnly,
  send,
}) => {
  const [answering, setAnswering] = useState(false)
  const [comment, setComment] = useState('')
  return (
    <li className={`${card} p-4 space-y-3`}>
      <div>
        <h3 className="font-semibold break-words">{request.title}</h3>
        {request.detail && <p className={`text-sm whitespace-pre-wrap break-words ${muted}`}>{request.detail}</p>}
        {request.due_on && (
          <p className={`mt-1 text-xs inline-flex items-center gap-1 ${request.late ? 'font-semibold text-amber-700 dark:text-amber-300' : muted}`}>
            <Clock className="w-3.5 h-3.5" /> {request.late ? 'Attendue depuis le' : 'À envoyer avant le'} {frDate(request.due_on)}
          </p>
        )}
      </div>
      {request.state === 'A_RENVOYER' && (
        <p className="p-2.5 rounded-xl text-sm bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300">
          Votre envoi n&apos;a pas pu être utilisé{lastRefusal ? ` : ${lastRefusal}` : '.'}
        </p>
      )}
      {!readOnly && (
        <div className="flex flex-wrap items-center gap-3">
          <FileButton label="Envoyer la pièce" accept={accept} disabled={busy} onFiles={(files) => send(request.title, files, { requestId: request.id })} />
          <button type="button" onClick={() => setAnswering(!answering)} className="text-sm font-semibold underline cursor-pointer">
            Je n&apos;ai pas cette pièce
          </button>
        </div>
      )}
      {answering && (
        <form
          className="space-y-2"
          onSubmit={async (e) => {
            e.preventDefault()
            if (await send(request.title, [], { requestId: request.id, comment })) setAnswering(false)
          }}
        >
          <textarea
            required
            autoFocus
            rows={2}
            maxLength={2000}
            aria-label="Votre explication"
            placeholder="Expliquez en une phrase, par exemple : ticket perdu, facture jamais reçue…"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            className={field}
          />
          <button type="submit" disabled={busy} className={primary}>
            <MessageSquare className="w-4 h-4" /> Répondre au cabinet
          </button>
        </form>
      )}
    </li>
  )
}

/** Écran unique du client du cabinet, pensé d'abord pour un téléphone. */
export const ClientSpacePage: React.FC<{ session: ServerSession }> = ({ session }) => {
  const [companies, setCompanies] = useState<{ id: number; name: string }[] | null>(null)
  const [companyId, setCompanyId] = useState<number | null>(null)
  const [view, setView] = useState<ClientSpaceView | null>(null)
  const [category, setCategory] = useState('ACHATS')
  const [note, setNote] = useState('')
  const [sending, setSending] = useState('')
  const [done, setDone] = useState('')
  const [errors, setErrors] = useState<string[]>([])
  const wanted = useRef<number | null>(null)

  useEffect(() => {
    api
      .listMyCompanies()
      .then((list) => {
        setCompanies(list)
        setCompanyId(list[0]?.id ?? null)
      })
      .catch((e) => setErrors([e.message]))
  }, [])

  const load = useCallback(async (id: number) => {
    wanted.current = id
    try {
      const next = await api.getMyClientSpace(id)
      if (wanted.current === id) setView(next)
    } catch (e: any) {
      setErrors((prev) => [...prev, e.message])
    }
  }, [])

  useEffect(() => {
    setView(null)
    if (companyId) load(companyId)
  }, [companyId, load])

  const send: Send = async (label, files, data) => {
    if (!companyId || !view) return false
    setDone('')
    const failed: string[] = []
    let sent = 0
    // Un envoi par fichier : une photo trop lourde n'empêche pas les autres de partir
    for (const [i, file] of (files.length ? files : [undefined]).entries()) {
      setSending(files.length > 1 ? `Envoi ${i + 1} sur ${files.length}…` : 'Envoi en cours…')
      try {
        if (file && file.size > view.max_file_mb * 1024 * 1024) throw new Error(`fichier de plus de ${view.max_file_mb} Mo`)
        await api.sendClientDeposit(companyId, { ...data, file })
        sent += 1
      } catch (e: any) {
        failed.push(file ? `${file.name} : ${e.message}` : e.message)
      }
    }
    setErrors(failed)
    if (sent) setDone(files.length ? `Merci, ${sent > 1 ? `${sent} fichiers reçus` : 'fichier reçu'} : ${label}.` : 'Merci, votre réponse est transmise au cabinet.')
    await load(companyId)
    setSending('')
    window.scrollTo({ top: 0, behavior: 'smooth' })
    return failed.length === 0
  }

  const download = (kind: 'envois' | 'documents', id: number, filename: string) =>
    api.downloadMyFile(companyId!, kind, id, filename).catch((e) => setErrors([e.message]))

  const waiting = view?.requests.filter((r) => isWaiting(r.state)) ?? []
  const accept = view?.accepted_types.join(',') ?? ''
  const refusals = new Map<number, string>()
  view?.deposits.forEach((d) => {
    if (d.request_id && d.status === 'REFUSEE' && !refusals.has(d.request_id)) refusals.set(d.request_id, d.refusal_reason)
  })
  const titles = new Map(view?.requests.map((r) => [r.id, r.title]))

  const width = view?.statements.length ? 'max-w-4xl' : 'max-w-2xl' // place pour les tableaux

  return (
    <div className="min-h-screen bg-[#fafbf8] dark:bg-forest-950 text-[#14291a] dark:text-[#edf5ea]">
      <header className="bg-white dark:bg-forest-900 border-b border-[#dfe8d5] dark:border-forest-800">
        <div className={`${width} mx-auto px-4 py-3 flex items-center gap-3`}>
          <ZlLogo variant="badge" className="w-9 h-9 rounded-xl p-1 shrink-0" />
          <div className="min-w-0 flex-1">
            <h1 className="font-bold leading-tight">Espace client</h1>
            <p className={`text-xs truncate ${muted}`}>{session.user.full_name}</p>
          </div>
          {session.throughApp && <BackToMyFiles className="text-sm font-semibold underline cursor-pointer" />}
          <button type="button" onClick={session.logout} className="inline-flex items-center gap-1.5 text-sm font-semibold cursor-pointer">
            <LogOut className="w-4 h-4" /> Quitter
          </button>
        </div>
      </header>

      <main className={`${width} mx-auto p-4 space-y-6`}>
        {companies && companies.length > 1 ? (
          <select aria-label="Entreprise" value={companyId ?? ''} onChange={(e) => setCompanyId(Number(e.target.value))} className={field}>
            {companies.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        ) : (
          view && <p className="text-lg font-bold">{view.name}</p>
        )}

        <div aria-live="polite" className="space-y-2 empty:hidden">
          {sending && (
            <p className={`${card} p-3 text-sm font-semibold flex items-center gap-2`}>
              <Loader2 className="w-4 h-4 animate-spin" /> {sending}
            </p>
          )}
          {!sending && done && (
            <p className="p-3 rounded-2xl text-sm font-semibold flex items-center gap-2 bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600">
              <CheckCircle2 className="w-4 h-4 shrink-0" /> {done}
            </p>
          )}
          {errors.map((e, i) => (
            <p key={i} role="alert" className="p-3 rounded-2xl text-sm flex items-start gap-2 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" /> <span className="min-w-0 break-words">{e}</span>
            </p>
          ))}
        </div>

        {companies?.length === 0 && (
          <p className={`${card} p-5 text-sm`}>Aucune entreprise n&apos;est encore reliée à votre compte. Contactez votre cabinet.</p>
        )}

        {view && (
          <>
            {view.read_only && <p className={`${card} p-4 text-sm`}>Ce dossier est clos : vous pouvez consulter vos documents, mais plus en envoyer.</p>}

            <section className="space-y-3">
              <h2 className="font-bold">{waiting.length ? `Pièces à envoyer (${waiting.length})` : 'Pièces à envoyer'}</h2>
              {waiting.length === 0 ? (
                <p className={`${card} p-4 text-sm flex items-center gap-2`}>
                  <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0" /> Rien à envoyer pour le moment.
                </p>
              ) : (
                <ul className="space-y-3">
                  {waiting.map((r) => (
                    <RequestCard key={r.id} request={r} lastRefusal={refusals.get(r.id) || ''} accept={accept} busy={!!sending} readOnly={view.read_only} send={send} />
                  ))}
                </ul>
              )}
            </section>

            {!view.read_only && (
              <section className={`${card} p-4 space-y-3`}>
                <h2 className="font-bold">Envoyer un autre document</h2>
                <select aria-label="Type de document" value={category} onChange={(e) => setCategory(e.target.value)} className={field}>
                  {PIECE_TYPES.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.label}
                    </option>
                  ))}
                </select>
                <input aria-label="Message au cabinet" placeholder="Message au cabinet (facultatif)" maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} className={field} />
                <FileButton
                  label="Choisir ou photographier"
                  icon={<Upload className="w-4 h-4" />}
                  accept={accept}
                  disabled={!!sending}
                  onFiles={async (files) => {
                    if (await send(PIECE_TYPES.find((t) => t.id === category)!.label, files, { category, comment: note })) setNote('')
                  }}
                />
                <p className={`text-xs ${muted}`}>PDF, photo, tableur ou document Word, {view.max_file_mb} Mo au maximum par fichier.</p>
              </section>
            )}

            <SharedStatements key={view.company_id} space={view} />

            {view.shared.length > 0 && (
              <section className="space-y-3">
                <h2 className="font-bold">Documents du cabinet</h2>
                <ul className={`${card} divide-y divide-[#eef3e8] dark:divide-forest-800`}>
                  {view.shared.map((s) => (
                    <li key={s.id} className="p-3 flex items-center gap-3">
                      <FileText className="w-5 h-5 text-pistache-600 shrink-0" />
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-semibold break-words">{s.label}</p>
                        <p className={`text-xs ${muted}`}>Mis à disposition le {frDate(s.shared_at)}</p>
                      </div>
                      <button type="button" aria-label={`Télécharger ${s.label}`} onClick={() => download('documents', s.id, s.filename)} className="p-2.5 rounded-xl hover:bg-[#f6f9f2] dark:hover:bg-forest-800 cursor-pointer">
                        <Download className="w-4 h-4" />
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {view.deposits.length > 0 && (
              <section className="space-y-3">
                <h2 className="font-bold">Vos envois</h2>
                <ul className={`${card} divide-y divide-[#eef3e8] dark:divide-forest-800`}>
                  {view.deposits.map((d) => (
                    <li key={d.id} className="p-3 flex items-center gap-3">
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-semibold break-words">{(d.request_id && titles.get(d.request_id)) || d.filename}</p>
                        <p className={`text-xs break-words ${muted}`}>
                          {frDate(d.deposited_at)} • {d.filename || `« ${d.comment} »`}
                        </p>
                        <p className={`text-xs font-semibold ${DEPOSIT_STATUS[d.status].tone}`}>
                          {DEPOSIT_STATUS[d.status].label}
                          {d.refusal_reason && ` : ${d.refusal_reason}`}
                        </p>
                      </div>
                      {d.has_file && (
                        <button type="button" aria-label={`Télécharger ${d.filename}`} onClick={() => download('envois', d.id, d.filename)} className="p-2.5 rounded-xl hover:bg-[#f6f9f2] dark:hover:bg-forest-800 cursor-pointer">
                          <Download className="w-4 h-4" />
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )}
      </main>
    </div>
  )
}
