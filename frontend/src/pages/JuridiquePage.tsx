import React, { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Download, FolderArchive, Gavel, Info } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { addDays, card, errorBox, input, label, primary, secondary } from '../components/temps/common'
import type { AnnualLegalInput, AnnualLegalState, Company, FiscalYear, LegalCheck, LegalDeadline, LegalOverviewRow, PageId } from '../types'

const frDate = (iso: string) => iso.split('-').reverse().join('/')
const h2 = 'text-sm font-bold text-[#14291a] dark:text-white'
const muted = 'text-[11px] text-[#5c7361] dark:text-slate-400'

const STATE: Record<LegalDeadline['state'], [string, string]> = {
  FAIT: ['Fait', 'bg-pistache-100 text-pistache-900 dark:bg-pistache-500/20 dark:text-pistache-300'],
  RETARD: ['En retard', 'bg-red-100 text-red-800 dark:bg-red-950/50 dark:text-red-300'],
  PROCHE: ['Sous 30 jours', 'bg-amber-100 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200'],
  A_VENIR: ['À venir', 'bg-[#eef3e8] text-[#5c7361] dark:bg-forest-800 dark:text-slate-300'],
  SUIVI: ['À vérifier', 'bg-[#eef3e8] text-[#5c7361] dark:bg-forest-800 dark:text-slate-300'],
}

const Badge: React.FC<{ step: LegalDeadline }> = ({ step }) => (
  <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold whitespace-nowrap ${STATE[step.state][1]}`}>
    {step.done && step.late ? 'Fait en retard' : STATE[step.state][0]}
  </span>
)

const Checks: React.FC<{ items: LegalCheck[] }> = ({ items }) => (
  <ul className="space-y-1.5">
    {items.map((c) => (
      <li key={c.text} className="flex gap-2 text-xs text-[#14291a] dark:text-slate-200">
        {c.level === 'INFO' ? (
          <Info className="w-4 h-4 shrink-0 text-[#5c7361]" aria-label="Information" />
        ) : (
          <AlertTriangle
            className={`w-4 h-4 shrink-0 ${c.level === 'BLOQUANT' ? 'text-red-600' : 'text-amber-600'}`}
            aria-label={c.level === 'BLOQUANT' ? 'Bloquant' : 'À vérifier'}
          />
        )}
        <span>{c.text}</span>
      </li>
    ))}
  </ul>
)

/** Montant tapé au clavier : « 1 234,50 ». Vide : pas de réponse. */
const amount = (text: string): number | null => (text.trim() ? Number(text.replace(/\s/g, '').replace(',', '.')) : null)
const shown = (value: number | null | undefined) => (value == null ? '' : String(value).replace('.', ','))

type Amounts = Record<string, string>
const amountsOf = (s: AnnualLegalState): Amounts => ({
  dividends: shown(s.file.dividends),
  other_reserves: shown(s.file.other_reserves),
  non_deductible_expenses: shown(s.file.non_deductible_expenses),
  non_deductible_tax: shown(s.file.non_deductible_tax),
  headcount: shown(s.file.headcount),
  ...Object.fromEntries(s.dividend_years.map((y) => [y, shown(s.file.prior_dividends[y])])),
})

const Overview: React.FC<{ onOpen: (companyId: number, fyId: number) => void }> = ({ onOpen }) => {
  const [rows, setRows] = useState<LegalOverviewRow[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    api.getLegalOverview().then(setRows).catch((e) => setError(e.message))
  }, [])
  if (error) return <p role="alert" className={errorBox}>{error}</p>
  if (!rows) return <p className={muted}>Lecture des dossiers…</p>
  return (
    <div className={`${card} overflow-x-auto`}>
      <table className="w-full text-xs">
        <thead className="text-left text-[#5c7361] dark:text-slate-400">
          <tr>
            {['Dossier', 'Exercice', 'Prochaine étape', 'Date limite', ''].map((t) => (
              <th key={t} className="px-4 py-2.5 font-semibold">{t}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
          {rows.map((r) => (
            <tr key={r.company_id}>
              <td className="px-4 py-2.5">
                <button type="button" onClick={() => onOpen(r.company_id, r.fiscal_year_id)} className="font-semibold hover:underline cursor-pointer text-left">
                  {r.name}
                </button>
                <span className={`${muted} ml-1.5`}>{r.legal_form}</span>
              </td>
              <td className="px-4 py-2.5">clos le {frDate(r.end_date)}</td>
              <td className="px-4 py-2.5">{r.next ? r.next.label : 'Terminé'}</td>
              <td className="px-4 py-2.5 num">{r.next ? frDate(r.next.due) : ''}</td>
              <td className="px-4 py-2.5 text-right">{r.next && <Badge step={r.next} />}</td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={5} className="px-4 py-6 text-center text-[#5c7361]">Aucune société n'a d'exercice terminé.</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

interface Props {
  company: Company
  fy: FiscalYear
  role?: string
  onNavigate: (page: PageId) => void
  onOpenDossier: (companyId: number, fyId: number) => void
}

export const JuridiquePage: React.FC<Props> = ({ company, fy, role, onNavigate, onOpenDossier }) => {
  const [tab, setTab] = useState<'DOSSIER' | 'CABINET'>('DOSSIER')
  const [data, setData] = useState<AnnualLegalState | null>(null)
  const [draft, setDraft] = useState<AnnualLegalInput | null>(null)
  const [amounts, setAmounts] = useState<Amounts>({})
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const show = (s: AnnualLegalState) => {
    setData(s)
    setDraft(s.file)
    setAmounts(amountsOf(s))
    setDirty(false)
  }
  useEffect(() => {
    api.getAnnualLegal(company.id, fy.id).then(show).catch((e) => setError(e.message))
  }, [company.id, fy.id])

  const run = async (action: () => Promise<void>) => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await action()
    } catch (e: any) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const edit = (change: Partial<AnnualLegalInput>) => {
    setDraft((d) => d && { ...d, ...change })
    setDirty(true)
    setMessage('')
  }
  const editAmount = (key: string, text: string) => {
    setAmounts((a) => ({ ...a, [key]: text }))
    setDirty(true)
    setMessage('')
  }

  const save = () =>
    run(async () => {
      if (!draft || !data) return
      const values = Object.fromEntries(Object.entries(amounts).map(([k, t]) => [k, amount(t)]))
      if (Object.values(values).some((v) => v !== null && !(v >= 0))) throw new Error('Un montant est illisible. Exemple : 1 234,50.')
      if (values.headcount !== null && !Number.isInteger(values.headcount)) throw new Error("L'effectif est un nombre entier.")
      const { approved_at, approved_by, ...fields } = draft as AnnualLegalState['file']
      const years = Object.fromEntries(data.dividend_years.filter((y) => values[y] !== null).map((y) => [y, values[y] as number]))
      show(
        await api.saveAnnualLegal(company.id, fy.id, {
          ...fields,
          dividends: values.dividends ?? 0,
          other_reserves: values.other_reserves ?? 0,
          non_deductible_expenses: values.non_deductible_expenses,
          non_deductible_tax: values.non_deductible_tax,
          headcount: values.headcount,
          prior_dividends: years,
        })
      )
      setMessage('Enregistré.')
    })

  const canDecide = role === 'EXPERT_COMPTABLE'
  const locked = !!data?.approved
  const blocked = data?.checks.some((c) => c.level === 'BLOQUANT')
  const readOnly = !!company.archived_at

  const field = (id: string, text: string, control: React.ReactNode, hint?: string) => (
    <div>
      <label htmlFor={`jur-${id}`} className={label}>{text}</label>
      {control}
      {hint && <p className={`${muted} mt-1`}>{hint}</p>}
    </div>
  )
  const textField = (key: 'meeting_time' | 'meeting_place' | 'chair_name' | 'auditor_name' | 'filing_reference', text: string, placeholder = '', type = 'text') =>
    field(key, text, <input id={`jur-${key}`} type={type} className={input} value={draft![key]} placeholder={placeholder} onChange={(e) => edit({ [key]: e.target.value })} />)
  const dateField = (key: 'convocation_date' | 'meeting_date' | 'dividends_paid_on' | 'filed_on', text: string, hint?: string) =>
    field(key, text, <input id={`jur-${key}`} type="date" className={input} value={draft![key] || ''} onChange={(e) => edit({ [key]: e.target.value || null })} />, hint)
  const amountField = (key: string, text: string, hint?: string) =>
    field(key, text, <input id={`jur-${key}`} inputMode="decimal" className={`${input} num`} value={amounts[key] ?? ''} onChange={(e) => editAmount(key, e.target.value)} />, hint)
  const longField = (key: 'report_activity' | 'report_events' | 'report_outlook' | 'report_research' | 'debates' | 'agreements_text', text: string, hint?: string) =>
    field(key, text, <textarea id={`jur-${key}`} rows={3} className={input} value={draft![key]} onChange={(e) => edit({ [key]: e.target.value })} />, hint)
  const checkbox = (key: 'second_consultation' | 'relief_excluded' | 'in_group', text: string) => (
    <label className="flex items-start gap-2 text-xs">
      <input type="checkbox" className="mt-0.5" checked={draft![key]} onChange={(e) => edit({ [key]: e.target.checked })} />
      <span>{text}</span>
    </label>
  )

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold text-[#14291a] dark:text-white flex items-center gap-2">
          <Gavel className="w-5 h-5 text-pistache-600" /> Juridique annuel
        </h1>
        <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-0.5">
          Approbation des comptes, affectation du résultat et dépôt au greffe. {company.name}, exercice clos le {frDate(fy.end_date)}.
        </p>
      </div>
      <div className="flex flex-wrap gap-1.5" role="tablist">
        {([['DOSSIER', 'Ce dossier'], ['CABINET', 'Tous les dossiers']] as const).map(([id, name]) => (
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
            {name}
          </button>
        ))}
      </div>

      {tab === 'CABINET' && (
        <Overview
          onOpen={(companyId, fyId) => {
            setTab('DOSSIER')
            onOpenDossier(companyId, fyId)
          }}
        />
      )}
      {tab === 'DOSSIER' && !data && (error ? <p role="alert" className={errorBox}>{error}</p> : <p className={muted}>Lecture du dossier…</p>)}

      {tab === 'DOSSIER' && data && draft && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-start">
          <div className="lg:col-span-2 space-y-4">
            <fieldset disabled={locked || readOnly} className="space-y-4 min-w-0">
              <section className={`${card} p-5 space-y-4`}>
                <h2 className={h2}>{data.sole ? "Décisions de l'associé unique" : 'Assemblée'}</h2>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {dateField('meeting_date', 'Date de la décision')}
                  {!data.sole &&
                    dateField('convocation_date', "Date d'envoi de la convocation", draft.meeting_date ? `Au plus tard le ${frDate(addDays(draft.meeting_date, -15))}` : undefined)}
                  {textField('meeting_time', 'Heure (facultatif)', '', 'time')}
                  {textField('meeting_place', 'Lieu', data.seat)}
                  {!data.sole && textField('chair_name', 'Présidence de séance', data.director)}
                  {textField('auditor_name', "Commissaire aux comptes, s'il y en a un")}
                </div>
                {!data.sole && ['SARL', 'SELARL', 'EURL', 'SA', 'SCA'].includes(data.legal_form) && checkbox('second_consultation', 'Seconde convocation, faute de majorité ou de quorum à la première')}
              </section>

              <section className={`${card} p-5 space-y-4`}>
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h2 className={h2}>Affectation du résultat</h2>
                  <span className="text-xs">
                    {data.figures.resultat_net < 0 ? 'Perte' : 'Bénéfice'} de l'exercice : <strong className="num">{fmtEur(Math.abs(data.figures.resultat_net))}</strong>
                  </span>
                </div>
                {data.figures.resultat_net > 0 && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {amountField('dividends', 'Dividendes (€)', data.plan ? `Distribuable : ${fmtEur(data.plan.distribuable)}` : undefined)}
                    {amountField('other_reserves', 'Autres réserves (€)')}
                  </div>
                )}
                {data.plan && (
                  <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                    {([
                      ['Pertes antérieures', data.plan.pertes_imputees],
                      ['Réserve légale', data.plan.reserve_legale],
                      ['Dividendes', data.plan.dividendes],
                      ['Report à nouveau', data.plan.amounts['110000'] ?? (data.figures.resultat_net < 0 ? data.plan.report_a_nouveau : 0)],
                    ] as [string, number][]).map(([name, value]) => (
                      <div key={name}>
                        <dt className={muted}>{name}</dt>
                        <dd className="num font-semibold">{fmtEur(value)}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              </section>

              <section className={`${card} p-5 space-y-4`}>
                <h2 className={h2}>Mentions du procès-verbal</h2>
                {data.has_agreements &&
                  field(
                    'agreements_status',
                    'Conventions avec les dirigeants ou associés',
                    <select id="jur-agreements_status" className={input} value={draft.agreements_status} onChange={(e) => edit({ agreements_status: e.target.value as AnnualLegalInput['agreements_status'] })}>
                      <option value="">À renseigner</option>
                      <option value="NEANT">Aucune, hors opérations courantes</option>
                      <option value="EXISTE">Il y en a</option>
                    </select>
                  )}
                {draft.agreements_status === 'EXISTE' && longField('agreements_text', 'Description des conventions', 'Une convention par ligne : personne concernée, objet, montant.')}
                {data.is_tax && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {amountField('non_deductible_expenses', 'Dépenses somptuaires, art. 39-4 du CGI (€)', "0 s'il n'y en a pas")}
                    {!!amount(amounts.non_deductible_expenses || '') && amountField('non_deductible_tax', 'Impôt supporté sur ces dépenses (€)')}
                  </div>
                )}
                {data.dividend_years.length > 0 && (
                  <div>
                    <p className={label}>Dividendes distribués au titre des exercices précédents (€, 0 s'il n'y en a pas eu)</p>
                    <div className="grid grid-cols-3 gap-3">{data.dividend_years.map((y) => <React.Fragment key={y}>{amountField(y, y)}</React.Fragment>)}</div>
                  </div>
                )}
                {!data.sole && longField('debates', 'Résumé des débats', 'Par exemple : aucune observation.')}
              </section>

              {!data.sole && data.associates.length > 0 && (
                <section className={`${card} p-5 space-y-4`}>
                  <h2 className={h2}>Présence et vote</h2>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead className="text-left text-[#5c7361] dark:text-slate-400">
                        <tr><th className="py-1.5 pr-3">Associé</th><th className="py-1.5 pr-3 text-right">Parts</th><th className="py-1.5 pr-3">Présence</th><th className="py-1.5">Représenté par</th></tr>
                      </thead>
                      <tbody>
                        {data.associates.map((a) => {
                          const seen = draft.attendance[a.name] ?? { status: 'PRESENT', proxy: '' }
                          const set = (change: Partial<typeof seen>) => edit({ attendance: { ...draft.attendance, [a.name]: { ...seen, ...change } } })
                          return (
                            <tr key={a.name}>
                              <td className="py-1.5 pr-3 font-semibold">{a.name}</td>
                              <td className="py-1.5 pr-3 text-right num">{a.shares}</td>
                              <td className="py-1.5 pr-3">
                                <select aria-label={`Présence de ${a.name}`} className={input} value={seen.status} onChange={(e) => set({ status: e.target.value })}>
                                  <option value="PRESENT">Présent</option>
                                  <option value="REPRESENTE">Représenté</option>
                                  <option value="ABSENT">Absent</option>
                                </select>
                              </td>
                              <td className="py-1.5">
                                {seen.status === 'REPRESENTE' && (
                                  <input aria-label={`Mandataire de ${a.name}`} className={input} value={seen.proxy} onChange={(e) => set({ proxy: e.target.value })} />
                                )}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead className="text-left text-[#5c7361] dark:text-slate-400">
                        <tr><th className="py-1.5 pr-3">Résolution</th><th className="py-1.5 pr-3 w-24">Contre</th><th className="py-1.5 pr-3 w-24">Abstention</th><th className="py-1.5 w-28">Ne vote pas</th></tr>
                      </thead>
                      <tbody>
                        {data.resolutions.map((r) => {
                          const vote = draft.votes[r.code] ?? { against: 0, abstain: 0, excluded: 0 }
                          return (
                            <tr key={r.code}>
                              <td className="py-1.5 pr-3">{r.title}</td>
                              {(['against', 'abstain', 'excluded'] as const).map((k) => (
                                <td key={k} className="py-1.5 pr-3">
                                  {(k !== 'excluded' || r.code === 'CONVENTIONS') && (
                                    <input
                                      type="number"
                                      min={0}
                                      aria-label={`${r.title} : ${{ against: 'contre', abstain: 'abstention', excluded: 'ne vote pas' }[k]}`}
                                      className={`${input} num`}
                                      value={vote[k]}
                                      onChange={(e) => edit({ votes: { ...draft.votes, [r.code]: { ...vote, [k]: Math.max(0, parseInt(e.target.value, 10) || 0) } } })}
                                    />
                                  )}
                                </td>
                              ))}
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                  <p className={muted}>En nombre de parts. Toutes les autres parts présentes votent pour.</p>
                </section>
              )}

              <details className={`${card} p-5`}>
                <summary className={`${h2} cursor-pointer`}>
                  Rapport de gestion : {data.report_required === null ? 'à déterminer' : data.report_required ? 'obligatoire' : 'facultatif'}
                </summary>
                <div className="space-y-3 mt-4">
                  {longField('report_activity', "Activité de l'exercice")}
                  {longField('report_events', 'Événements importants depuis la clôture')}
                  {longField('report_outlook', 'Évolution prévisible et perspectives')}
                  {longField('report_research', 'Recherche et développement')}
                </div>
              </details>
            </fieldset>

            <fieldset disabled={readOnly} className={`${card} p-5 space-y-4 min-w-0`}>
              <h2 className={h2}>{data.files_accounts === false ? "Taille de l'entreprise" : 'Dépôt au greffe'}</h2>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {amountField('headcount', 'Effectif moyen', `Taille : ${data.size_label.toLowerCase()}`)}
                {data.legal_form === 'SNC' &&
                  field(
                    'filing_required',
                    'Tous les associés sont des SARL ou des sociétés par actions',
                    <select
                      id="jur-filing_required"
                      className={input}
                      value={draft.filing_required === null ? '' : String(draft.filing_required)}
                      onChange={(e) => edit({ filing_required: e.target.value === '' ? null : e.target.value === 'true' })}
                    >
                      <option value="">À renseigner</option>
                      <option value="true">Oui : dépôt obligatoire</option>
                      <option value="false">Non : pas de dépôt</option>
                    </select>
                  )}
                {data.files_accounts !== false &&
                  field(
                    'publication',
                    'Publicité des comptes',
                    <select id="jur-publication" className={input} value={draft.publication} onChange={(e) => edit({ publication: e.target.value })}>
                      {data.publications.map((p) => <option key={p.code} value={p.code}>{p.label}</option>)}
                      {!data.publications.some((p) => p.code === draft.publication) && <option value={draft.publication}>Choix devenu impossible</option>}
                    </select>
                  )}
                {locked && data.files_accounts !== false && dateField('filed_on', 'Déposé le')}
                {locked && data.files_accounts !== false && textField('filing_reference', 'Référence du dépôt')}
                {locked && data.file.dividends > 0 && dateField('dividends_paid_on', 'Dividendes payés le')}
              </div>
              {checkbox('relief_excluded', "La société gère des titres de participation, ou c'est une société cotée, une banque ou une assurance")}
              {checkbox('in_group', 'La société appartient à un groupe')}
            </fieldset>

            {error && <p role="alert" className={errorBox}>{error}</p>}
            <div className="flex items-center gap-3">
              <button type="button" className={primary} disabled={busy || readOnly} onClick={save}>Enregistrer</button>
              {message && <span role="status" className="text-xs text-pistache-800 dark:text-pistache-300">{message}</span>}
              {dirty && <span className={muted}>Modifications non enregistrées</span>}
            </div>
          </div>

          <div className="space-y-4">
            <section className={`${card} p-5 space-y-3`}>
              <h2 className={h2}>Échéances</h2>
              <ul className="space-y-3">
                {data.deadlines.map((d) => (
                  <li key={d.code} className="text-xs">
                    <div className="flex items-start justify-between gap-2">
                      <span className="font-semibold">{d.label}</span>
                      <Badge step={d} />
                    </div>
                    <div className="num">{d.done ? `Fait le ${frDate(d.done)}` : `Avant le ${frDate(d.due)}`}</div>
                    <p className={muted}>{d.basis}</p>
                  </li>
                ))}
              </ul>
            </section>

            <section className={`${card} p-5 space-y-3`}>
              <h2 className={h2}>Approbation</h2>
              {data.checks.length > 0 && <Checks items={data.checks} />}
              {!data.is_closed && (
                <button type="button" className={secondary} onClick={() => onNavigate('etats')}>Aller à la clôture</button>
              )}
              {locked ? (
                <>
                  <p className="flex gap-2 text-xs">
                    <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0" />
                    <span>Comptes approuvés le {frDate(data.file.meeting_date!)}. Enregistré par {data.file.approved_by}.</span>
                  </p>
                  {data.booked ? (
                    <p className={data.booked.matches ? 'text-xs' : errorBox}>
                      {data.booked.matches
                        ? `Résultat affecté par l'écriture ${data.booked.ecriture_num || 'en brouillard'}.`
                        : `L'écriture d'affectation du ${frDate(data.booked.date)} ne correspond pas au procès-verbal : corrigez l'une ou l'autre.`}
                    </p>
                  ) : (
                    Math.abs(data.figures.resultat_net) >= 0.01 && (
                      <button type="button" className={primary} disabled={busy || !canDecide || dirty || readOnly} onClick={() => run(async () => show(await api.bookLegalAllocation(company.id, fy.id)))}>
                        Passer l'écriture d'affectation
                      </button>
                    )
                  )}
                  {!data.booked && !data.file.filed_on && (
                    <button type="button" className={secondary} disabled={busy || !canDecide || readOnly} onClick={() => run(async () => show(await api.approveAnnualAccounts(company.id, fy.id, false)))}>
                      Annuler l'approbation
                    </button>
                  )}
                </>
              ) : (
                <button type="button" className={primary} disabled={busy || blocked || !canDecide || dirty || readOnly} onClick={() => run(async () => show(await api.approveAnnualAccounts(company.id, fy.id, true)))}>
                  Enregistrer l'approbation
                </button>
              )}
              {!canDecide && <p className={muted}>Réservé à l'expert-comptable.</p>}
            </section>

            <section className={`${card} p-5 space-y-3`}>
              <h2 className={h2}>Documents</h2>
              <p className={muted}>
                {locked ? 'Relisez-les et adaptez-les aux statuts avant signature.' : "Projets : la mention disparaît une fois l'approbation enregistrée."}
              </p>
              <ul className="space-y-2.5">
                {data.documents.map((d) => (
                  <li key={d.code} className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span>
                      {d.label}
                      {d.note && <span className={`block ${muted}`}>{d.note}</span>}
                    </span>
                    <span className="flex gap-1.5 shrink-0">
                      {(['pdf', 'docx'] as const).map((format) => (
                        <button
                          key={format}
                          type="button"
                          className={secondary}
                          disabled={busy || dirty}
                          aria-label={`${format === 'pdf' ? 'PDF' : 'Word'} : ${d.label}`}
                          onClick={() => run(() => api.downloadLegalDocument(company.id, fy.id, d.code, format))}
                        >
                          <Download className="w-3.5 h-3.5" /> {format === 'pdf' ? 'PDF' : 'Word'}
                        </button>
                      ))}
                    </span>
                  </li>
                ))}
              </ul>
              {data.files_accounts !== false && (
                <div className="pt-3 border-t border-[#eef3e8] dark:border-forest-800 space-y-3">
                  <Checks items={data.filing_checks} />
                  <button
                    type="button"
                    className={primary}
                    disabled={busy || dirty || data.filing_checks.some((c) => c.level === 'BLOQUANT')}
                    onClick={() => run(() => api.downloadFilingPackage(company.id, fy.id))}
                  >
                    <FolderArchive className="w-3.5 h-3.5" /> Dossier de dépôt (.zip)
                  </button>
                  <p className={muted}>À signer, puis à déposer sur le guichet unique (procedures.inpi.fr) ou au greffe. ZLCompta n'envoie rien.</p>
                </div>
              )}
            </section>
          </div>
        </div>
      )}
    </div>
  )
}
