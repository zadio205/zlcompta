import React, { useEffect, useState } from 'react'
import { Check, Plus, Send, Trash2, X, Zap } from 'lucide-react'
import { api } from '../../api/client'
import { Company, LocalUser } from '../../types'

interface Props {
  company: Company
  users: LocalUser[]
  onNotify: (msg: string) => void
  onError: (msg: string) => void
}

const DECLENCHEURS: Record<string, string> = {
  prospect_cree: 'Nouveau prospect créé',
  opportunite_gagnee: 'Opportunité gagnée',
  proposition_envoyee: 'Proposition envoyée',
  proposition_acceptee: 'Proposition acceptée',
  facture_en_retard: 'Facture client en retard',
  reclamation_ouverte: 'Réclamation client ouverte',
}

const ACTIONS: Record<string, string> = {
  notifier: 'Notifier le cabinet',
  tache: 'Créer une tâche',
  email: 'Préparer un e-mail (à valider)',
  relance: 'Préparer une relance (à valider)',
}

export const CrmAutomatisationsTab: React.FC<Props> = ({ company, users, onNotify, onError }) => {
  const [data, setData] = useState<{ rules: any[]; executions: any[] }>({ rules: [], executions: [] })
  const [reviewExec, setReviewExec] = useState<any | null>(null)
  const [reviewObj, setReviewObj] = useState('')
  const [reviewTxt, setReviewTxt] = useState('')
  const [ruleModal, setRuleModal] = useState<any | null>(null)

  const load = () => {
    api.getCrmAutomations(company.id).then(setData).catch((e) => onError(e.message))
  }

  useEffect(() => {
    load()
  }, [company.id])

  const openReview = (ex: any) => {
    setReviewExec(ex)
    setReviewObj(ex.resultat?.objet || ex.rule_name || '')
    setReviewTxt(ex.resultat?.texte || '')
  }

  const handleDecideExec = async (accepted: boolean) => {
    if (!reviewExec) return
    try {
      await api.decideCrmAutomationExecution(company.id, reviewExec.id, accepted, reviewObj, reviewTxt)
      onNotify(accepted ? 'Envoi validé et tracé dans le journal client ✓' : 'Proposition refusée')
      setReviewExec(null)
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleSaveRule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ruleModal?.nom?.trim()) return
    const payload = {
      nom: ruleModal.nom.trim(),
      declencheur: ruleModal.declencheur,
      conditions: ruleModal.conditions || [],
      action: ruleModal.action,
      destinataire: ruleModal.action === 'email' || ruleModal.action === 'relance' ? 'client' : ruleModal.destinataire,
      membre_id: ruleModal.membre_id ? Number(ruleModal.membre_id) : null,
      parametres: ruleModal.parametres || {},
      delai_minutes: Math.max(0, Math.round((Number(ruleModal.delai_heures) || 0) * 60)),
      actif: ruleModal.actif ?? true,
    }
    try {
      if (ruleModal.id) {
        await api.updateCrmAutomationRule(company.id, ruleModal.id, payload)
      } else {
        await api.createCrmAutomationRule(company.id, payload)
      }
      onNotify('Règle d’automatisation enregistrée ✓')
      setRuleModal(null)
      load()
    } catch (err: any) {
      onError(err.message)
    }
  }

  const pending = data.executions.filter((x) => x.statut === 'a_valider')

  return (
    <div className="space-y-4">
      {/* File À valider (Human-in-the-loop) */}
      {pending.length > 0 && (
        <div className="rounded-2xl bg-amber-50/70 dark:bg-amber-950/20 border border-amber-200 dark:border-amber-800 p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-amber-950 dark:text-amber-200">
              À valider avant envoi ({pending.length})
            </h3>
            <span className="text-[11px] text-amber-800 dark:text-amber-300">
              Rien n'est envoyé à un client sans votre validation explicite
            </span>
          </div>
          <div className="divide-y divide-amber-200/60">
            {pending.map((x) => (
              <div key={x.id} className="py-2 flex items-center justify-between gap-3 text-xs">
                <div className="min-w-0">
                  <div className="font-bold text-[#14291a] dark:text-white">{x.rule_name}</div>
                  <div className="text-[#5c7361] truncate">
                    {x.resultat?.objet} • destinataire : {x.resultat?.destinataire || '—'}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => openReview(x)}
                  className="px-3 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold shrink-0 cursor-pointer"
                >
                  Examiner &amp; Valider
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Règles */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-sm font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
              <Zap className="w-4 h-4 text-pistache-600" /> Règles d'automatisation ({data.rules.length})
            </h3>
            <p className="text-[11px] text-[#5c7361]">
              Quand un événement survient (opportunité gagnée, proposition envoyée, facture échue…), la règle crée une tâche ou prépare un e-mail à valider.
            </p>
          </div>
          <button
            type="button"
            onClick={() =>
              setRuleModal({
                nom: '',
                declencheur: 'proposition_envoyee',
                action: 'email',
                destinataire: 'responsable',
                delai_heures: 72,
                parametres: { objet: 'Suivi de votre dossier — {nom}', texte: 'Bonjour,\n\nNous revenons vers vous concernant {titre}.' },
                actif: true,
              })
            }
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] text-white cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" /> Nouvelle règle
          </button>
        </div>

        <div className="divide-y divide-[#eef3e8] dark:divide-forest-800">
          {data.rules.map((r) => (
            <div key={r.id} className="py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="min-w-0">
                <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-2">
                  {r.nom}
                  {!r.actif && <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-500 text-[10px]">Désactivée</span>}
                </div>
                <div className="text-[11px] text-[#5c7361]">
                  {DECLENCHEURS[r.declencheur] || r.declencheur} → {ACTIONS[r.action] || r.action}
                  {r.delai_minutes > 0 ? ` • délai ${Math.round(r.delai_minutes / 60)} h` : ' • immédiat'}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <label className="inline-flex items-center gap-1.5 cursor-pointer text-[11px]">
                  <input
                    type="checkbox"
                    checked={r.actif}
                    onChange={async (e) => {
                      await api.toggleCrmAutomationRule(company.id, r.id, e.target.checked)
                      load()
                    }}
                  />
                  Active
                </label>
                <button
                  type="button"
                  onClick={() => setRuleModal({ ...r, delai_heures: Math.round((r.delai_minutes || 0) / 60) })}
                  className="px-2 py-1 rounded-lg border border-[#dfe8d5] text-[11px] cursor-pointer"
                >
                  Modifier
                </button>
                <button
                  type="button"
                  onClick={async () => {
                    await api.deleteCrmAutomationRule(company.id, r.id)
                    onNotify('Règle supprimée ✓')
                    load()
                  }}
                  className="p-1 text-red-600 hover:bg-red-50 rounded cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Historique des exécutions */}
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 space-y-2">
        <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Historique des exécutions</h3>
        {!data.executions.length ? (
          <div className="text-xs text-[#5c7361]">Aucune exécution enregistrée.</div>
        ) : (
          <div className="divide-y divide-[#eef3e8] dark:divide-forest-800 text-xs">
            {data.executions.map((x) => (
              <div key={x.id} className="py-2 flex items-center justify-between gap-2">
                <div>
                  <div className="font-semibold">{x.rule_name}</div>
                  <div className="text-[11px] text-[#5c7361]">
                    {new Date(x.executee_le || x.prevue_le).toLocaleString('fr-FR')}
                    {x.resultat?.destinataire ? ` • ${x.resultat.destinataire}` : ''}
                  </div>
                </div>
                <span
                  className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                    x.statut === 'executee'
                      ? 'bg-emerald-100 text-emerald-800'
                      : x.statut === 'a_valider'
                        ? 'bg-amber-100 text-amber-800'
                        : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {x.statut === 'executee' ? 'Exécutée' : x.statut === 'a_valider' ? 'À valider' : 'Refusée'}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Modale examen avant envoi */}
      {reviewExec && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <div className="w-full max-w-xl rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] p-6 space-y-3 text-xs shadow-2xl">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">À valider : {reviewExec.rule_name}</h3>
              <button type="button" onClick={() => setReviewExec(null)} className="cursor-pointer"><X className="w-4 h-4" /></button>
            </div>
            <div className="text-[#5c7361]">Destinataire : <strong>{reviewExec.resultat?.destinataire || 'Client'}</strong></div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Objet</label>
              <input value={reviewObj} onChange={(e) => setReviewObj(e.target.value)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Message</label>
              <textarea rows={6} value={reviewTxt} onChange={(e) => setReviewTxt(e.target.value)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            </div>
            <div className="flex items-center justify-between pt-2">
              <button type="button" onClick={() => handleDecideExec(false)} className="px-3 py-1.5 rounded-xl text-red-700 hover:bg-red-50 font-semibold cursor-pointer">
                Refuser
              </button>
              <div className="flex gap-2">
                <button type="button" onClick={() => setReviewExec(null)} className="px-3 py-1.5 rounded-xl border border-[#dfe8d5] cursor-pointer">
                  Plus tard
                </button>
                <button
                  type="button"
                  onClick={() => handleDecideExec(true)}
                  className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer"
                >
                  <Send className="w-3.5 h-3.5" /> Valider et envoyer
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Modale éditeur de règle */}
      {ruleModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <form
            onSubmit={handleSaveRule}
            className="w-full max-w-xl rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] p-6 space-y-3 text-xs shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">{ruleModal.id ? 'Modifier la règle' : 'Nouvelle règle d’automatisation'}</h3>
              <button type="button" onClick={() => setRuleModal(null)} className="cursor-pointer"><X className="w-4 h-4" /></button>
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Nom *</label>
              <input required value={ruleModal.nom} onChange={(e) => setRuleModal({ ...ruleModal, nom: e.target.value })} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block font-semibold text-[#5c7361] mb-1">Déclencheur</label>
                <select value={ruleModal.declencheur} onChange={(e) => setRuleModal({ ...ruleModal, declencheur: e.target.value })} className="w-full px-2 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]">
                  {Object.entries(DECLENCHEURS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </div>
              <div>
                <label className="block font-semibold text-[#5c7361] mb-1">Délai (heures)</label>
                <input type="number" min={0} value={ruleModal.delai_heures} onChange={(e) => setRuleModal({ ...ruleModal, delai_heures: Number(e.target.value) || 0 })} className="w-full px-2 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block font-semibold text-[#5c7361] mb-1">Action</label>
                <select value={ruleModal.action} onChange={(e) => setRuleModal({ ...ruleModal, action: e.target.value })} className="w-full px-2 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]">
                  {Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </div>
              {ruleModal.action !== 'email' && ruleModal.action !== 'relance' && (
                <div>
                  <label className="block font-semibold text-[#5c7361] mb-1">Assigner à</label>
                  <select value={ruleModal.membre_id || ''} onChange={(e) => setRuleModal({ ...ruleModal, membre_id: e.target.value || null })} className="w-full px-2 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]">
                    <option value="">Responsable du dossier</option>
                    {users.map((u) => <option key={u.id} value={u.id}>{u.full_name}</option>)}
                  </select>
                </div>
              )}
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">
                {ruleModal.action === 'tache' ? 'Titre de la tâche' : 'Objet du message'}
              </label>
              <input
                value={ruleModal.parametres?.objet || ruleModal.parametres?.titre || ''}
                onChange={(e) =>
                  setRuleModal({
                    ...ruleModal,
                    parametres: {
                      ...ruleModal.parametres,
                      ...(ruleModal.action === 'tache' ? { titre: e.target.value } : { objet: e.target.value }),
                    },
                  })
                }
                className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
              />
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Texte (variables : {'{nom}'}, {'{titre}'}, {'{montant}'})</label>
              <textarea
                rows={4}
                value={ruleModal.parametres?.texte || ''}
                onChange={(e) => setRuleModal({ ...ruleModal, parametres: { ...ruleModal.parametres, texte: e.target.value } })}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setRuleModal(null)} className="px-3 py-1.5 rounded-xl border border-[#dfe8d5] cursor-pointer">Annuler</button>
              <button type="submit" className="inline-flex items-center gap-1 px-4 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer">
                <Check className="w-3.5 h-3.5" /> Enregistrer
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
