import React, { useEffect, useState } from 'react'
import { Download, FolderArchive, Globe2, FileSpreadsheet, Lock } from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'

interface Props {
  company: Company
  fy: FiscalYear
  onReloadCompanies?: () => void
}

const frDate = (iso: string) => iso.split('-').reverse().join('/')

export const EtatsFinanciersPage: React.FC<Props> = ({ company, fy, onReloadCompanies }) => {
  const [stmts, setStmts] = useState<any>(null)
  const [preClose, setPreClose] = useState<any>(null)
  const [fecInfo, setFecInfo] = useState<any>(null)
  const [standard, setStandard] = useState<'PCG' | 'IFRS'>('PCG')
  const [dividendes, setDividendes] = useState('0')
  const [assemblyDate, setAssemblyDate] = useState('')
  const [closeMsg, setCloseMsg] = useState('')
  const [closing, setClosing] = useState(false)

  const load = () => {
    // Le bilan s'affiche dès qu'il est prêt, sans attendre le contrôle du FEC, plus long sur un gros dossier
    api.getStatements(company.id, fy.id).then(setStmts)
    api.getPreClose(company.id, fy.id).then(setPreClose)
    api.validateFec(company.id, fy.id).then(setFecInfo).catch(() => setFecInfo(null))
  }

  useEffect(() => {
    setStmts(null)
    setPreClose(null)
    setFecInfo(null)
    load()
  }, [company.id, fy.id])

  const handleClose = async () => {
    if (closing) return
    setClosing(true)
    setCloseMsg('')
    try {
      const res = await api.closeFiscalYear(company.id, fy.id)
      setCloseMsg(
        `Exercice clôturé. ${res.next_fiscal_year_label} est ouvert${res.an_ecriture_num ? ` avec ses à-nouveaux, tiers par tiers (${res.an_ecriture_num})` : ''}. Affectez le résultat après l'assemblée.`
      )
      load()
      onReloadCompanies?.()
    } catch (err: any) {
      setCloseMsg(err.message)
    } finally {
      setClosing(false)
    }
  }

  const handleAllocate = async () => {
    setCloseMsg('')
    try {
      const res = await api.allocateResult(company.id, fy.id, {
        assembly_date: assemblyDate,
        dividendes_amount: parseFloat(dividendes) || 0,
      })
      setCloseMsg(
        `Résultat affecté en brouillard (${res.ecriture_num}) : réserve légale ${fmtEur(res.reserve_legale)}, dividendes ${fmtEur(res.dividendes)}, report à nouveau ${fmtEur(res.report_a_nouveau)}.`
      )
      load()
    } catch (err: any) {
      setCloseMsg(err.message)
    }
  }

  if (!stmts) return <div className="p-6 text-sm text-[#5c7361]">Calcul des états financiers...</div>

  const { actif, passif } = stmts.bilan
  const cr = stmts.compte_de_resultat
  const sig = stmts.sig
  const ifrs = stmts.ifrs_dual_ledger

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#14291a] dark:text-white">
            États Financiers, Dual-Ledger IFRS & Export FEC
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-1">
            Bilan avant répartition, Compte de Résultat en liste ({stmts.fiscal_year.pcg_version}), SIG & contrôle DGFiP 18 colonnes
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
            <button
              onClick={() => setStandard('PCG')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                standard === 'PCG' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
              }`}
            >
              <FileSpreadsheet className="w-3.5 h-3.5" /> PCG 2025 (FR)
            </button>
            <button
              onClick={() => setStandard('IFRS')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                standard === 'IFRS' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
              }`}
            >
              <Globe2 className="w-3.5 h-3.5" /> Dual-Ledger IFRS
            </button>
          </div>

          <a
            href={api.getFecDownloadUrl(company.id, fy.id)}
            download
            className="flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white shadow-xs"
          >
            <Download className="w-3.5 h-3.5" />
            Exporter FEC (.txt)
          </a>

          <a
            href={api.getFecDownloadUrl(company.id, fy.id, true)}
            download
            title="Archive ZIP contenant le FEC 18 colonnes, le dossier justificatifs/ renommé par N° de pièce (PieceRef) et index_pieces.csv"
            className="flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold bg-[#14291a] hover:bg-[#1e3a26] dark:bg-forest-800 dark:hover:bg-forest-700 text-white border border-[#284831] shadow-xs"
          >
            <FolderArchive className="w-3.5 h-3.5 text-pistache-400" />
            <span>Exporter FEC + Pièces (.zip)</span>
            <span className="num px-1.5 py-0.5 rounded-md bg-white/15 text-pistache-200 text-[10px] font-bold">
              {fecInfo?.attached_documents_count ?? 0}
            </span>
          </a>
        </div>
      </div>

      {/* Ce qu'il reste à corriger avant de remettre le FEC */}
      {fecInfo && !fecInfo.dgfip_compliant && (
        <div className="p-3.5 rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-xs space-y-1.5">
          <div className="font-bold">Ce FEC n'est pas encore remettable à l'administration.</div>
          <ul className="list-disc pl-4 max-h-32 overflow-y-auto">
            {fecInfo.draft_entries_count > 0 && <li>{fecInfo.draft_entries_count} écriture(s) à valider</li>}
            {[...fecInfo.errors.slice(0, 20), ...fecInfo.warnings.filter((w: string) => !w.includes('en brouillard'))].map(
              (issue: string, i: number) => (
                <li key={i}>{issue}</li>
              )
            )}
          </ul>
        </div>
      )}

      {/* Éditions PDF Officielles */}
      <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-3.5 flex flex-wrap items-center gap-2">
        <span className="text-xs font-bold text-[#5c7361] mr-1">Éditions PDF :</span>
        {[
          { id: 'bilan', label: 'Bilan PDF' },
          { id: 'cr', label: 'Compte de Résultat PDF' },
          { id: 'balance', label: 'Balance Générale PDF' },
          { id: 'grand-livre', label: 'Grand Livre PDF' },
          { id: 'liasse', label: 'Liasse Fiscale PDF' },
          { id: 'tva', label: 'Déclaration TVA PDF' },
        ].map((d) => (
          <a
            key={d.id}
            href={api.getStatementPdfUrl(company.id, fy.id, d.id)}
            download
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 hover:bg-pistache-200"
          >
            <Download className="w-3 h-3" /> {d.label}
          </a>
        ))}
      </div>

      {standard === 'PCG' ? (
        <>
          {/* Bilan Actif / Passif */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
              <h2 className="text-base font-bold text-[#14291a] dark:text-white mb-4">Bilan — Actif (Net)</h2>
              <div className="space-y-2 text-xs">
                {actif.capital_souscrit_non_appele !== 0 && (
                  <Row label="Capital souscrit non appelé" value={actif.capital_souscrit_non_appele} />
                )}
                <Row label="Immobilisations incorporelles" value={actif.immobilisations_incorporelles.net} />
                <Row label="Immobilisations corporelles" value={actif.immobilisations_corporelles.net} />
                <Row label="Immobilisations financières" value={actif.immobilisations_financieres.net} />
                <Row label="Total Actif Immobilisé" value={actif.total_actif_immobilise} bold sub />
                <Row label="Stocks et en-cours" value={actif.stocks} />
                <Row label="Créances clients & FAE" value={actif.creances_clients} />
                <Row label="Créances fiscales et sociales" value={actif.creances_fiscales_sociales} />
                <Row label="Charges constatées d'avance (CCA)" value={actif.charges_constatees_avance} />
                <Row label="Disponibilités (Banque & Caisse)" value={actif.disponibilites} />
                <Row label="Total Actif Circulant" value={actif.total_actif_circulant} bold sub />
                <Row label="TOTAL GÉNÉRAL ACTIF" value={actif.total_actif} total />
              </div>
            </div>

            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
              <h2 className="text-base font-bold text-[#14291a] dark:text-white mb-4">Bilan — Passif avant répartition</h2>
              <div className="space-y-2 text-xs">
                <Row label="Capital social" value={passif.capital_social} />
                <Row label="Réserves" value={passif.reserves} />
                <Row label="Report à nouveau" value={passif.report_a_nouveau} />
                <Row label="Résultat de l'exercice" value={passif.resultat_exercice} />
                {passif.subventions_investissement !== 0 && (
                  <Row label="Subventions d'investissement" value={passif.subventions_investissement} />
                )}
                {passif.provisions_reglementees !== 0 && (
                  <Row label="Provisions réglementées" value={passif.provisions_reglementees} />
                )}
                <Row label="Total Capitaux Propres" value={passif.total_capitaux_propres} bold sub />
                <Row label="Provisions pour risques et charges" value={passif.provisions_risques_charges} />
                <Row label="Emprunts et dettes financières" value={passif.dettes_financieres} />
                <Row label="Dettes fournisseurs & FNP" value={passif.dettes_fournisseurs} />
                <Row label="Dettes sociales" value={passif.dettes_sociales} />
                <Row label="Dettes fiscales (TVA, IS)" value={passif.dettes_fiscales} />
                {passif.concours_bancaires !== 0 && <Row label="Découverts bancaires" value={passif.concours_bancaires} />}
                <Row label="Produits constatés d'avance (PCA)" value={passif.produits_constates_avance} />
                <Row label="TOTAL GÉNÉRAL PASSIF" value={passif.total_passif} total />
              </div>
            </div>
          </div>

          {/* Compte de résultat + SIG */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            <div className="lg:col-span-2 bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
              <h2 className="text-base font-bold text-[#14291a] dark:text-white mb-4">
                Compte de Résultat en liste (PCG 2025 ANC 2022-06)
              </h2>
              <div className="space-y-2 text-xs">
                <Row label="Chiffre d'affaires net (Ventes & Prestations)" value={cr.chiffre_affaires} bold />
                {(cr.production_stockee !== 0 || cr.production_immobilisee !== 0) && (
                  <Row label="Production stockée et immobilisée" value={cr.production_stockee + cr.production_immobilisee} />
                )}
                <Row label="Subventions & autres produits d'exploitation" value={cr.subventions_exploitation + cr.autres_produits_exploitation} />
                <Row label="Achats consommés" value={-cr.achats_consommes} />
                <Row label="Autres achats et charges externes" value={-cr.autres_achats_charges_externes} />
                <Row label="Impôts, taxes et versements assimilés" value={-cr.impots_taxes} />
                <Row label="Charges de personnel" value={-cr.charges_personnel} />
                <Row label="Dotations aux amortissements et provisions" value={-cr.dotations_amortissements} />
                <Row label="RÉSULTAT D'EXPLOITATION" value={cr.resultat_exploitation} bold sub />
                <Row label="Résultat financier" value={cr.resultat_financier} />
                <Row label="Résultat courant avant impôts (RCAI)" value={cr.resultat_courant_avant_impots} bold />
                <Row label="Résultat exceptionnel (événements majeurs & inhabituels)" value={cr.resultat_exceptionnel} />
                <Row label="Impôt sur les bénéfices (IS)" value={-cr.impot_sur_benefices} />
                <Row label="RÉSULTAT NET COMPTABLE" value={cr.resultat_net} total />
              </div>
            </div>

            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs">
              <h2 className="text-base font-bold text-[#14291a] dark:text-white mb-4">
                Soldes Intermédiaires de Gestion (SIG)
              </h2>
              <div className="space-y-3 text-xs">
                <Row label="Chiffre d'affaires" value={sig.chiffre_affaires} />
                <Row label="Valeur Ajoutée (VA)" value={sig.valeur_ajoutee} bold />
                <Row label="Excédent Brut d'Exploitation (EBE)" value={sig.ebe} bold sub />
                <Row label="Résultat d'Exploitation (REX)" value={sig.resultat_exploitation} />
                <Row label="Capacité d'Autofinancement (CAF)" value={sig.caf} bold />
                <Row label="Résultat Net" value={sig.resultat_net} total />
                <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/10 border border-pistache-200 dark:border-pistache-500/20 mt-3">
                  <div className="text-[11px] font-semibold text-pistache-900 dark:text-pistache-300">
                    Taux de marge EBE : <span className="num font-bold">{sig.taux_marge_ebe} %</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </>
      ) : (
        /* Dual-Ledger IFRS View */
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-6 shadow-xs space-y-5">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-lg font-bold text-[#14291a] dark:text-white">{ifrs.standard}</h2>
              <p className="text-xs text-[#5c7361] dark:text-slate-400">
                Retraitements parallèles automatiques sans double saisie — idéal pour investisseurs internationaux
              </p>
            </div>
            <span className="px-3 py-1 rounded-full text-xs font-semibold bg-pistache-100 dark:bg-pistache-500/20 text-pistache-800 dark:text-pistache-300">
              Temps réel
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
            <div className="p-4 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#e6ece0] dark:border-forest-700">
              <div className="text-[11px] text-[#5c7361]">Revenue (IFRS 15)</div>
              <div className="num text-xl font-bold mt-1">{fmtEur(ifrs.revenue_ifrs15)}</div>
            </div>
            <div className="p-4 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#e6ece0] dark:border-forest-700">
              <div className="text-[11px] text-[#5c7361]">EBITDA (Post-IFRS 16)</div>
              <div className="num text-xl font-bold text-pistache-700 dark:text-pistache-400 mt-1">{fmtEur(ifrs.ebitda_ifrs16)}</div>
            </div>
            <div className="p-4 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#e6ece0] dark:border-forest-700">
              <div className="text-[11px] text-[#5c7361]">Right-of-Use Asset (IFRS 16)</div>
              <div className="num text-xl font-bold mt-1">{fmtEur(ifrs.right_of_use_asset_ifrs16)}</div>
            </div>
            <div className="p-4 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#e6ece0] dark:border-forest-700">
              <div className="text-[11px] text-[#5c7361]">Total Assets (IFRS)</div>
              <div className="num text-xl font-bold mt-1">{fmtEur(ifrs.total_assets_ifrs)}</div>
            </div>
          </div>

          <div className="space-y-2">
            <h3 className="text-xs font-bold uppercase tracking-wider text-[#5c7361]">Table de passage PCG 2025 → IFRS</h3>
            {ifrs.reclassifications.map((rec: any, idx: number) => (
              <div
                key={idx}
                className="flex items-center justify-between p-3.5 rounded-xl border border-[#e6ece0] dark:border-forest-800 text-xs"
              >
                <div>
                  <div className="font-semibold text-[#14291a] dark:text-white">{rec.rule}</div>
                  <div className="text-[#5c7361] dark:text-slate-400 mt-0.5">{rec.detail}</div>
                </div>
                <div className="num font-bold text-pistache-700 dark:text-pistache-400">{fmtEur(rec.impact)}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Clôture d'exercice réelle, Affectation du Résultat & À-Nouveaux N+1 */}
      {preClose && (
        <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 shadow-xs space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-bold flex items-center gap-2">
                <Lock className="w-4 h-4 text-pistache-600" />
                Clôture d'Exercice, Affectation du Résultat & À-Nouveaux N+1
              </h2>
              <p className="text-xs text-[#5c7361]">
                Verrouillage définitif PAF (réservé au rôle Expert-Comptable) + ouverture de l'exercice suivant ({frDate(preClose.next_start_date)} au {frDate(preClose.next_end_date)}) avec ses à-nouveaux
              </p>
            </div>
            {preClose.is_closed ? (
              <span className="px-3 py-1 rounded-full text-xs font-bold bg-[#14291a] text-pistache-300">Exercice clôturé 🔒</span>
            ) : (
              <button
                onClick={handleClose}
                disabled={closing || !preClose.can_close}
                className="px-4 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-semibold hover:opacity-90 cursor-pointer disabled:opacity-40"
              >
                Clôturer et ouvrir l'exercice suivant
              </button>
            )}
          </div>
          {preClose.is_closed && !preClose.result_allocated && Math.abs(preClose.resultat_net) >= 0.01 && (
            <div className="flex flex-wrap items-end gap-3 p-3 rounded-xl border border-[#dce6d2] dark:border-forest-700 text-xs">
              <div className="basis-full">
                Résultat à affecter : <strong className="num">{fmtEur(preClose.resultat_net)}</strong>
              </div>
              <label className="font-semibold">
                <span className="block mb-1">Date de l'assemblée</span>
                <input
                  type="date"
                  min={preClose.next_start_date}
                  value={assemblyDate}
                  onChange={(e) => setAssemblyDate(e.target.value)}
                  className="num px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                />
              </label>
              {preClose.resultat_net > 0 && (
                <label className="font-semibold">
                  <span className="block mb-1">Dividendes (€)</span>
                  <input
                    type="number"
                    min="0"
                    step="0.01"
                    value={dividendes}
                    onChange={(e) => setDividendes(e.target.value)}
                    className="w-32 num px-2.5 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  />
                </label>
              )}
              <button
                onClick={handleAllocate}
                disabled={!assemblyDate}
                className="px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer disabled:opacity-40"
              >
                Affecter le résultat
              </button>
            </div>
          )}
          {closeMsg && (
            <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200">
              {closeMsg}
            </div>
          )}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
            {preClose.checks.map((c: any) => (
              <div key={c.code} className="p-3 rounded-xl bg-[#fafbf8] dark:bg-forest-800 border border-[#eef3e8] dark:border-forest-700 flex items-center justify-between">
                <span>{c.label}</span>
                <span className={c.ok ? 'text-pistache-700 font-bold' : 'text-red-600 font-bold'}>
                  {c.ok ? 'OK ✓' : 'Bloquant'}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

const Row: React.FC<{ label: string; value: number; bold?: boolean; sub?: boolean; total?: boolean }> = ({
  label,
  value,
  bold,
  sub,
  total,
}) => (
  <div
    className={`flex items-center justify-between py-1.5 px-2.5 rounded-lg ${
      total
        ? 'bg-[#14291a] dark:bg-pistache-500/20 text-white dark:text-pistache-200 font-bold text-sm mt-2'
        : sub
          ? 'bg-[#f4f8ef] dark:bg-forest-800/80 font-bold'
          : ''
    }`}
  >
    <span className={bold ? 'font-semibold' : ''}>{label}</span>
    <span className="num font-semibold">{fmtEur(value)}</span>
  </div>
)
