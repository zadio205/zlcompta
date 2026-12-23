import React, { useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronRight, Loader2 } from 'lucide-react'

interface MissionLine {
  ligne_id: number
  date: string
  piece: string
  libelle: string
  debit: number
  credit: number
}

interface BankOperation {
  operation_id: number
  date: string
  libelle: string
  montant: number
  compte_suggere?: string
}

interface MissionGroup {
  key: string
  categorie: 'CERTAIN' | 'A_CONFIRMER'
  compte: string
  tiers: string
  motif: string
  montant: number
  lignes: MissionLine[]
  operations?: BankOperation[]
}

interface MissionSignal {
  titre: string
  tiers?: string
  detail: string
  conseil: string
}

export interface MissionAction {
  type: string
  mission?: 'MISSION_LETTRAGE' | 'MISSION_POINTAGE'
  proposal_id?: number
  title?: string
  groupes?: MissionGroup[]
  signalements?: MissionSignal[]
  etat?: Record<string, number>
  en_compta_pas_en_banque?: MissionLine[]
  en_banque_pas_en_compta?: BankOperation[]
}

export interface MissionFormAction {
  comptes?: { compte: string; libelle: string }[]
  compte?: string
  date_arrete?: string
  date_min?: string
  date_max?: string
  solde?: number | null
}

interface CardProps {
  action: MissionAction
  state: { status: string; busy?: boolean; error?: string; result?: any }
  onApply: (keys: string[]) => void
  onReject: () => void
}

const eur = (v: number) => `${v.toLocaleString('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`
const day = (iso: string) => iso.split('-').reverse().join('/')

const ETAT_ROWS: [string, string][] = [
  ['solde_comptable', 'Solde comptable'],
  ['en_compta_pas_en_banque', '− En comptabilité, pas en banque'],
  ['en_banque_pas_en_compta', '+ En banque, pas en comptabilité'],
  ['solde_theorique', '= Solde théorique du relevé'],
  ['solde_releve', 'Solde réel du relevé'],
]

const frame = 'rounded-lg border border-[#e6ece0] dark:border-forest-700'
const muted = 'text-[10px] text-[#5c7361] dark:text-slate-300'

const Lines: React.FC<{ lignes: MissionLine[]; operations?: BankOperation[] }> = ({ lignes, operations = [] }) => (
  <ul className={`${muted} mt-1 space-y-0.5`}>
    {lignes.map((l) => (
      <li key={l.ligne_id} className="flex justify-between gap-2">
        <span className="min-w-0 break-words">
          {day(l.date)} · {l.piece} · {l.libelle}
        </span>
        <span className="num shrink-0">{l.debit ? `D ${eur(l.debit)}` : `C ${eur(l.credit)}`}</span>
      </li>
    ))}
    {operations.map((o) => (
      <li key={`o${o.operation_id}`} className="flex justify-between gap-2">
        <span className="min-w-0 break-words">
          Relevé : {day(o.date)} · {o.libelle}
        </span>
        <span className="num shrink-0">{eur(o.montant)}</span>
      </li>
    ))}
  </ul>
)

const Section: React.FC<{ title: string; count: number; open?: boolean; children: React.ReactNode }> = ({ title, count, open, children }) =>
  count > 0 ? (
    <details open={open} className={`group ${frame}`}>
      <summary className="flex items-center gap-1.5 px-2.5 py-1.5 text-[11px] font-bold cursor-pointer list-none">
        <ChevronRight className="w-3 h-3 shrink-0 transition-transform group-open:rotate-90" />
        {title} ({count})
      </summary>
      <div className="max-h-72 overflow-y-auto divide-y divide-[#eef3e8] dark:divide-forest-800 border-t border-[#e6ece0] dark:border-forest-700">{children}</div>
    </details>
  ) : null

export const MissionCard: React.FC<CardProps> = ({ action, state, onApply, onReject }) => {
  const groups = action.groupes || []
  const sure = groups.filter((g) => g.categorie === 'CERTAIN')
  const doubtful = groups.filter((g) => g.categorie === 'A_CONFIRMER')
  const [selected, setSelected] = useState<string[]>(() => sure.map((g) => g.key))
  const isPointage = action.mission === 'MISSION_POINTAGE'
  const pending = state.status === 'PENDING' && Boolean(action.proposal_id)
  const locked = !pending || state.busy
  const allSure = sure.every((g) => selected.includes(g.key))

  const toggle = (key: string) => setSelected((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]))
  const toggleSure = () => {
    const keys = sure.map((g) => g.key)
    setSelected((prev) => (allSure ? prev.filter((k) => !keys.includes(k)) : [...new Set([...prev, ...keys])]))
  }

  const row = (g: MissionGroup) => (
    <label key={g.key} className="flex items-start gap-2 px-2.5 py-1.5 text-[10.5px] cursor-pointer">
      <input
        type="checkbox"
        className="accent-pistache-600 mt-0.5 shrink-0"
        checked={selected.includes(g.key)}
        disabled={locked}
        onChange={() => toggle(g.key)}
      />
      <span className="min-w-0 flex-1">
        <span className="flex justify-between gap-2 font-semibold">
          <span className="min-w-0 break-words">{g.tiers}</span>
          <span className="num shrink-0">{eur(g.montant)}</span>
        </span>
        <span className="block break-words">{g.motif}</span>
        <Lines lignes={g.lignes} operations={g.operations} />
      </span>
    </label>
  )

  return (
    <section
      aria-label={action.title}
      className="mt-2.5 p-3 rounded-xl border border-[#c9dbb6] dark:border-forest-600 bg-white dark:bg-forest-900 space-y-2"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="text-[11px] font-bold leading-snug">{action.title}</div>
        {action.proposal_id && (
          <span className="shrink-0 px-2 py-0.5 rounded-full text-[9.5px] font-bold bg-pistache-100 text-pistache-800 dark:bg-forest-700 dark:text-pistache-200">
            {state.status === 'APPLIED' ? 'Validé' : state.status === 'REJECTED' ? 'Annulé' : 'À valider'}
          </span>
        )}
      </div>

      {action.etat && (
        <table className="w-full text-[10.5px]">
          <tbody>
            {ETAT_ROWS.map(([key, label]) => (
              <tr key={key}>
                <td className="py-0.5">{label}</td>
                <td className="num text-right">{eur(action.etat![key])}</td>
              </tr>
            ))}
            <tr className={`font-bold border-t border-[#e6ece0] dark:border-forest-700 ${action.etat.ecart ? 'text-red-600 dark:text-red-400' : 'text-emerald-700 dark:text-emerald-300'}`}>
              <td className="py-1">Écart</td>
              <td className="num text-right">{eur(action.etat.ecart)}</td>
            </tr>
          </tbody>
        </table>
      )}

      <Section title="Certains" count={sure.length} open={sure.length <= 10}>
        <label className="flex items-center gap-2 px-2.5 py-1.5 text-[10.5px] font-semibold cursor-pointer">
          <input type="checkbox" className="accent-pistache-600" checked={allSure} disabled={locked} onChange={toggleSure} />
          Tout sélectionner
        </label>
        {sure.map(row)}
      </Section>
      <Section title="À confirmer : cochez ceux qui sont justes" count={doubtful.length} open>
        {doubtful.map(row)}
      </Section>
      <Section title="À vérifier" count={(action.signalements || []).length} open>
        {(action.signalements || []).map((s, i) => (
          <div key={i} className="flex gap-2 px-2.5 py-1.5 text-[10.5px]">
            <AlertTriangle className="w-3 h-3 mt-0.5 shrink-0 text-amber-600" />
            <div className="min-w-0 break-words">
              <strong>{s.tiers ? `${s.titre}, ${s.tiers}` : s.titre}</strong>
              <div>{s.detail}</div>
              <div className={muted}>{s.conseil}</div>
            </div>
          </div>
        ))}
      </Section>
      <Section title="En comptabilité, pas en banque" count={(action.en_compta_pas_en_banque || []).length}>
        <div className="px-2.5 py-1.5">
          <Lines lignes={action.en_compta_pas_en_banque || []} />
        </div>
      </Section>
      <Section title="En banque, pas en comptabilité" count={(action.en_banque_pas_en_compta || []).length} open>
        {(action.en_banque_pas_en_compta || []).map((o) => (
          <div key={o.operation_id} className="flex justify-between gap-2 px-2.5 py-1.5 text-[10.5px]">
            <span className="min-w-0 break-words">
              {day(o.date)} · {o.libelle}
              {o.compte_suggere && <span className={`${muted} block`}>Compte suggéré, à vérifier : {o.compte_suggere}</span>}
            </span>
            <span className="num font-bold shrink-0">{eur(o.montant)}</span>
          </div>
        ))}
      </Section>

      {state.error && <div role="alert" className="text-[10.5px] text-red-600 dark:text-red-400 font-medium">{state.error}</div>}
      {state.status === 'APPLIED' && state.result && (
        <div role="status" className="text-[10.5px] text-emerald-800 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/40 rounded-lg px-2.5 py-1.5">
          {state.result.compte_rendu}
          {state.result.refus_total > 0 && (
            <div className="text-amber-800 dark:text-amber-300">
              {state.result.refus_total} refus : {[...new Set<string>(state.result.refus)].join(' ')}
            </div>
          )}
        </div>
      )}

      {pending && (
        <div className="flex items-center gap-2 pt-0.5">
          <button
            type="button"
            disabled={state.busy || selected.length === 0}
            onClick={() => onApply(selected)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-[11px] font-bold hover:opacity-90 cursor-pointer disabled:opacity-50"
          >
            {state.busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
            {isPointage ? 'Pointer' : 'Lettrer'} la sélection ({selected.length})
          </button>
          <button
            type="button"
            disabled={state.busy}
            onClick={onReject}
            className="px-2.5 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 text-[11px] font-semibold text-[#5c7361] dark:text-slate-300 hover:text-red-600 cursor-pointer disabled:opacity-50"
          >
            Annuler
          </button>
        </div>
      )}
    </section>
  )
}

export const PointageForm: React.FC<{ form: MissionFormAction; disabled: boolean; onSend: (message: string) => void }> = ({ form, disabled, onSend }) => {
  const [compte, setCompte] = useState(form.compte || '')
  const [arrete, setArrete] = useState(form.date_arrete || '')
  const [solde, setSolde] = useState(form.solde == null ? '' : String(form.solde).replace('.', ','))
  const valid = /^[-−]?\s?\d[\d\s.]*([.,]\d{1,2})?$/.test(solde.trim())
  const field = 'mt-0.5 w-full px-2 py-1.5 rounded-lg border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-950 text-xs'
  return (
    <form
      className="mt-2.5 p-3 rounded-xl border border-[#c9dbb6] dark:border-forest-600 bg-white dark:bg-forest-900 grid grid-cols-1 sm:grid-cols-3 gap-2 text-[10.5px] font-semibold"
      onSubmit={(e) => {
        e.preventDefault()
        onSend(`Pointe le compte ${compte} au ${day(arrete)}, solde du relevé : ${solde.trim()} €`)
      }}
    >
      <label>
        Compte de banque
        <select className={field} value={compte} onChange={(e) => setCompte(e.target.value)}>
          {(form.comptes || []).map((c) => (
            <option key={c.compte} value={c.compte}>
              {c.compte} {c.libelle}
            </option>
          ))}
        </select>
      </label>
      <label>
        Date du relevé
        <input type="date" required className={field} value={arrete} min={form.date_min} max={form.date_max} onChange={(e) => setArrete(e.target.value)} />
      </label>
      <label>
        Solde du relevé
        <input required inputMode="decimal" placeholder="12 345,67" className={field} value={solde} onChange={(e) => setSolde(e.target.value)} />
      </label>
      <button
        type="submit"
        disabled={disabled || !valid || !arrete}
        className="sm:col-span-3 justify-self-start px-3 py-1.5 rounded-lg bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-[11px] font-bold cursor-pointer disabled:opacity-50"
      >
        Analyser le pointage
      </button>
    </form>
  )
}
