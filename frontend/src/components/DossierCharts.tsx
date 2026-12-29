import React, { useState } from 'react'
import { Bar, BarChart, Cell, LabelList, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { fmtEur } from '../api/client'

type Nature = 'produits' | 'charges' | 'resultat' | 'bilan'
type ViewId = 'resultat' | 'actif' | 'passif'

interface Poste {
  label: string
  montant: number
  nature: Nature
}

interface View {
  postes: Poste[]
  total: number
  base: string
}

const VIEWS: { id: ViewId; label: string }[] = [
  { id: 'resultat', label: 'Compte de résultat' },
  { id: 'actif', label: 'Actif' },
  { id: 'passif', label: 'Passif' },
]

// Teintes contrôlées pour le daltonisme, en clair comme en sombre
const COLORS =
  '[--produits:#65a30d] [--charges:#d946a0] [--resultat:#6a4ce2] [--bilan:#65a30d] ' +
  'dark:[--produits:#72b010] dark:[--charges:#e24d8b] dark:[--resultat:#7c6cf0] dark:[--bilan:#72b010]'

const LEGEND: { nature: Nature; label: string }[] = [
  { nature: 'produits', label: 'Produits' },
  { nature: 'charges', label: 'Charges' },
  { nature: 'resultat', label: 'Résultat net' },
]

const EUR_ROUND = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 })
const PERCENT = new Intl.NumberFormat('fr-FR', { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 })

const ROW_HEIGHT = 34
const LABEL_SPACE = 84

function buildView(stmts: any, view: ViewId): View {
  if (view === 'resultat') {
    const cr = stmts.compte_de_resultat
    const poste = (nature: Nature) => (label: string, montant: number): Poste => ({ label, montant, nature })
    const produit = poste('produits')
    const charge = poste('charges')
    return {
      base: 'du total des produits',
      total: cr.total_produits_exploitation + cr.produits_financiers + cr.produits_exceptionnels,
      postes: [
        produit("Chiffre d'affaires", cr.chiffre_affaires),
        produit('Production stockée', cr.production_stockee),
        produit('Production immobilisée', cr.production_immobilisee),
        produit('Subventions', cr.subventions_exploitation),
        produit('Autres produits', cr.autres_produits_exploitation),
        produit('Produits financiers', cr.produits_financiers),
        produit('Produits exceptionnels', cr.produits_exceptionnels),
        charge('Achats consommés', cr.achats_consommes),
        charge('Charges externes', cr.autres_achats_charges_externes),
        charge('Impôts et taxes', cr.impots_taxes),
        charge('Personnel', cr.charges_personnel),
        charge('Autres charges', cr.autres_charges_exploitation),
        charge('Dotations', cr.dotations_amortissements),
        charge('Charges financières', cr.charges_financieres),
        charge('Charges except.', cr.charges_exceptionnelles),
        charge('Impôt sur bénéfices', cr.impot_sur_benefices),
        poste('resultat')('Résultat net', cr.resultat_net),
      ],
    }
  }

  const bilan = (label: string, montant: number): Poste => ({ label, montant, nature: 'bilan' })
  if (view === 'actif') {
    const a = stmts.bilan.actif
    return {
      base: "du total de l'actif",
      total: a.total_actif,
      postes: [
        bilan('Capital non appelé', a.capital_souscrit_non_appele),
        bilan('Immo. incorporelles', a.immobilisations_incorporelles.net),
        bilan('Immo. corporelles', a.immobilisations_corporelles.net),
        bilan('Immo. financières', a.immobilisations_financieres.net),
        bilan('Stocks', a.stocks),
        bilan('Créances clients', a.creances_clients),
        bilan('Autres créances', a.creances_fiscales_sociales),
        bilan("Charges d'avance", a.charges_constatees_avance),
        bilan('Trésorerie', a.disponibilites),
      ],
    }
  }
  const p = stmts.bilan.passif
  return {
    base: 'du total du passif',
    total: p.total_passif,
    postes: [
      bilan('Capital social', p.capital_social),
      bilan('Réserves', p.reserves),
      bilan('Report à nouveau', p.report_a_nouveau),
      bilan("Résultat de l'exercice", p.resultat_exercice),
      bilan('Subventions invest.', p.subventions_investissement),
      bilan('Prov. réglementées', p.provisions_reglementees),
      bilan('Prov. risques', p.provisions_risques_charges),
      bilan('Dettes financières', p.dettes_financieres),
      bilan('Fournisseurs', p.dettes_fournisseurs),
      bilan('Dettes sociales', p.dettes_sociales),
      bilan('Dettes fiscales', p.dettes_fiscales),
      bilan("Produits d'avance", p.produits_constates_avance),
      bilan('Découverts bancaires', p.concours_bancaires),
    ],
  }
}

/** Détail du dossier : les mêmes postes en montants, puis en pourcentages. */
export const DossierCharts: React.FC<{ stmts: any }> = ({ stmts }) => {
  const [view, setView] = useState<ViewId>('resultat')
  const { postes, total, base } = buildView(stmts, view)
  // Sous le demi-centime, un poste est un reste d'arrondi
  const visibles = postes.filter((p) => Math.abs(p.montant) >= 0.005)
  const hasBase = total >= 0.005
  const rows: Row[] = visibles.map((p) => ({ ...p, part: hasBase ? p.montant / total : null }))

  return (
    <section aria-label="Détail du dossier" className={`space-y-4 ${COLORS}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {VIEWS.map((v) => (
            <button
              key={v.id}
              type="button"
              aria-pressed={view === v.id}
              onClick={() => setView(v.id)}
              className={`px-3 py-1.5 rounded-xl text-xs font-semibold border cursor-pointer transition ${
                view === v.id
                  ? 'bg-pistache-700 border-pistache-700 text-white'
                  : 'bg-white dark:bg-forest-900 border-[#dce6d2] dark:border-forest-700 text-[#14291a] dark:text-white hover:border-pistache-400'
              }`}
            >
              {v.label}
            </button>
          ))}
        </div>
        {view === 'resultat' && rows.length > 0 && (
          <ul className="flex flex-wrap gap-4 text-xs text-[#5c7361] dark:text-slate-400">
            {LEGEND.map((l) => (
              <li key={l.nature} className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-sm" style={{ background: `var(--${l.nature})` }} />
                {l.label}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        <ChartCard title="Détail du dossier en montants" subtitle="En euros, arrondis à l'unité">
          {rows.length ? (
            <PosteChart rows={rows} dataKey="montant" format={(v) => EUR_ROUND.format(v || 0)} />
          ) : (
            <Empty>Aucun montant sur cet exercice.</Empty>
          )}
        </ChartCard>
        <ChartCard title="Détail du dossier en pourcentages" subtitle={`En % ${base}`}>
          {!rows.length ? (
            <Empty>Aucun montant sur cet exercice.</Empty>
          ) : hasBase ? (
            <PosteChart rows={rows} dataKey="part" format={(v) => PERCENT.format(v || 0)} />
          ) : (
            <Empty>Pourcentages non calculables : le total de référence est nul ou négatif.</Empty>
          )}
        </ChartCard>
      </div>
    </section>
  )
}

interface Row extends Poste {
  part: number | null
}

const PosteChart: React.FC<{ rows: Row[]; dataKey: 'montant' | 'part'; format: (v: number) => string }> = ({
  rows,
  dataKey,
  format,
}) => {
  const hasNegative = rows.some((r) => r.montant < 0)
  const hasPositive = rows.some((r) => r.montant > 0)

  // La valeur se place au bout de la barre : à droite, ou à gauche quand elle est négative
  const renderValue = ({ x, y, width, height, value }: any) => {
    const negative = value < 0
    const start = Number(x)
    const end = start + Number(width)
    return (
      <text
        x={negative ? Math.min(start, end) - 6 : Math.max(start, end) + 6}
        y={Number(y) + Number(height) / 2}
        dy="0.35em"
        textAnchor={negative ? 'end' : 'start'}
        className="num fill-[#14291a] dark:fill-white"
        fontSize={11}
      >
        {format(value)}
      </text>
    )
  }

  // Libellé sur une seule ligne : celui de Recharts passe à la ligne même quand la place suffit
  const renderLabel = ({ x, y, payload }: any) => (
    <text x={x} y={y} dy="0.35em" textAnchor="end" fontSize={11} className="fill-[#5c7361] dark:fill-slate-400">
      {payload.value}
    </text>
  )

  return (
    <div style={{ height: rows.length * ROW_HEIGHT + 10 }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} layout="vertical" margin={{ top: 5, right: 0, bottom: 5, left: 0 }}>
          <XAxis
            type="number"
            hide
            domain={[(min: number) => Math.min(0, min), (max: number) => Math.max(0, max)]}
            padding={{ left: hasNegative ? LABEL_SPACE : 0, right: hasPositive ? LABEL_SPACE : 0 }}
          />
          <YAxis
            type="category"
            dataKey="label"
            width={132}
            interval={0}
            axisLine={false}
            tickLine={false}
            tick={renderLabel}
          />
          <Tooltip cursor={{ fill: 'currentColor', opacity: 0.05 }} content={<PosteTooltip />} />
          <ReferenceLine x={0} stroke="currentColor" strokeOpacity={0.25} />
          <Bar dataKey={dataKey} barSize={16} radius={[0, 4, 4, 0]} isAnimationActive={false}>
            {rows.map((r) => (
              <Cell key={r.label} fill={`var(--${r.nature})`} />
            ))}
            <LabelList dataKey={dataKey} content={renderValue} />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

const PosteTooltip: React.FC<{ active?: boolean; payload?: { payload: Row }[] }> = ({ active, payload }) => {
  const row = payload?.[0]?.payload
  if (!active || !row) return null
  return (
    <div className="rounded-xl border border-[#e6ece0] dark:border-forest-700 bg-white dark:bg-forest-800 px-3 py-2 text-xs shadow-sm text-[#14291a] dark:text-white">
      <div className="font-semibold">{row.label}</div>
      <div className="num mt-0.5">
        {fmtEur(row.montant)}
        {row.part !== null && ` • ${PERCENT.format(row.part)}`}
      </div>
    </div>
  )
}

const ChartCard: React.FC<{ title: string; subtitle: string; children: React.ReactNode }> = ({ title, subtitle, children }) => (
  <div className="min-w-0 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
    <h2 className="text-base font-bold text-[#14291a] dark:text-white">{title}</h2>
    <p className="text-xs text-[#5c7361] dark:text-slate-400 mb-3">{subtitle}</p>
    {children}
  </div>
)

const Empty: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <p className="py-8 text-center text-sm text-[#5c7361] dark:text-slate-400">{children}</p>
)
