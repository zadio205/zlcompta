import React, { useEffect, useState } from 'react'
import { ArrowRightCircle, Plus, Settings2, Trash2, X } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, LocalUser } from '../../types'

interface Props {
  company: Company
  users: LocalUser[]
  onNotify: (msg: string) => void
  onError: (msg: string) => void
  onClientConverted?: () => void
}

const NATURES: Record<string, string> = {
  en_cours: 'En cours',
  gagnee: 'Gagnée',
  perdue: 'Perdue',
}

export const CrmPipelineTab: React.FC<Props> = ({ company, users, onNotify, onError, onClientConverted }) => {
  const [data, setData] = useState<any>(null)
  const [responsableId, setResponsableId] = useState('')
  const [dragOverStage, setDragOverStage] = useState<number | null>(null)
  const [wonBanner, setWonBanner] = useState<any | null>(null)
  const [showStagesModal, setShowStagesModal] = useState(false)
  const [stagesDraft, setStagesDraft] = useState<any[]>([])

  const load = () => {
    api
      .getCrmPipeline(company.id, responsableId ? Number(responsableId) : undefined)
      .then((res) => {
        setData(res)
        setStagesDraft((res.stages || []).map((s: any) => ({ ...s })))
      })
      .catch((e) => onError(e.message))
  }

  useEffect(() => {
    load()
  }, [company.id, responsableId])

  const handleMove = async (opp: any, newStageId: number) => {
    if (opp.stage_id === newStageId) return
    try {
      const moved = await api.moveCrmOpportunity(company.id, opp.id, newStageId)
      onNotify(`Opportunité « ${opp.titre} » déplacée vers « ${moved.stage_nom} »`)
      if (moved.stage_nature === 'gagnee' && opp.prospect_statut === 'actif') {
        setWonBanner(moved)
      }
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleQuickConvert = async (opp: any) => {
    try {
      const res = await api.convertCrmProspect(company.id, opp.prospect_id)
      onNotify(`Prospect converti en client « ${res.name} » ✓`)
      setWonBanner(null)
      load()
      onClientConverted?.()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleSaveStages = async () => {
    try {
      await api.saveCrmStages(company.id, stagesDraft)
      onNotify('Étapes du pipeline enregistrées ✓')
      setShowStagesModal(false)
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  const handleDeleteStage = async (st: any, idx: number) => {
    if (!st.id) {
      setStagesDraft(stagesDraft.filter((_, i) => i !== idx))
      return
    }
    try {
      await api.deleteCrmStage(company.id, st.id)
      setStagesDraft(stagesDraft.filter((x) => x.id !== st.id))
      onNotify('Étape supprimée ✓')
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  if (!data) return <div className="p-6 text-xs text-[#5c7361]">Chargement du pipeline commercial...</div>

  const k = data.kpis

  return (
    <div className="space-y-4">
      {/* KPIs + Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 flex-1">
          {[
            { label: 'En cours', val: fmtEur(k.en_cours_montant), sub: `${k.en_cours_nombre} opportunité(s)` },
            { label: 'Pondéré', val: fmtEur(k.en_cours_pondere), sub: 'Selon probabilité' },
            { label: 'Gagné', val: fmtEur(k.gagnees_montant), sub: `${k.gagnees_nombre} gagnée(s)` },
            { label: 'Taux de conversion', val: k.taux_conversion != null ? `${k.taux_conversion} %` : '—', sub: `${k.perdues_nombre} perdue(s)` },
          ].map((c) => (
            <div key={c.label} className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-3.5">
              <div className="text-[11px] text-[#5c7361]">{c.label}</div>
              <div className="text-lg font-bold text-[#14291a] dark:text-white mt-0.5">{c.val}</div>
              <div className="text-[11px] text-[#7a8f7e]">{c.sub}</div>
            </div>
          ))}
        </div>

        <div className="flex items-center gap-2">
          <select
            value={responsableId}
            onChange={(e) => setResponsableId(e.target.value)}
            className="px-2.5 py-1.5 rounded-xl border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs"
          >
            <option value="">Tous les responsables</option>
            {users.map((u) => (
              <option key={u.id} value={u.id}>{u.full_name}</option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => setShowStagesModal(true)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-900 hover:bg-[#f4f7f0] cursor-pointer"
          >
            <Settings2 className="w-3.5 h-3.5 text-pistache-700" />
            Paramétrer les étapes
          </button>
        </div>
      </div>

      {/* Bandeau conversion sur opportunité gagnée */}
      {wonBanner && (
        <div className="p-4 rounded-2xl bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 dark:border-emerald-800 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="text-emerald-900 dark:text-emerald-200">
            <strong>« {wonBanner.titre} » est gagnée</strong> pour {wonBanner.prospect_name} : convertissez le prospect en client pour ouvrir son suivi comptable.
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => handleQuickConvert(wonBanner)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-700 text-white font-semibold hover:bg-emerald-800 cursor-pointer"
            >
              <ArrowRightCircle className="w-3.5 h-3.5" /> Convertir en client
            </button>
            <button type="button" onClick={() => setWonBanner(null)} className="px-2.5 py-1.5 text-emerald-700 cursor-pointer">
              Plus tard
            </button>
          </div>
        </div>
      )}

      {/* Colonnes Kanban */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3">
        {data.colonnes.map((col: any) => {
          const st = col.stage
          const isOver = dragOverStage === st.id
          const tone =
            st.nature === 'gagnee'
              ? 'border-emerald-300 dark:border-emerald-800 bg-emerald-50/40 dark:bg-emerald-950/20'
              : st.nature === 'perdue'
                ? 'border-slate-200 dark:border-slate-700 bg-slate-50/60 dark:bg-slate-900/40'
                : 'border-[#dfe8d5] dark:border-forest-800 bg-[#f6f9f2]/70 dark:bg-forest-900/50'
          return (
            <div
              key={st.id}
              onDragOver={(e) => {
                e.preventDefault()
                setDragOverStage(st.id)
              }}
              onDragLeave={() => setDragOverStage(null)}
              onDrop={(e) => {
                e.preventDefault()
                setDragOverStage(null)
                const rawId = e.dataTransfer.getData('text/plain')
                const allOpps = data.colonnes.flatMap((c: any) => c.opportunities)
                const found = allOpps.find((x: any) => String(x.id) === rawId)
                if (found) handleMove(found, st.id)
              }}
              className={`rounded-2xl border p-3 min-h-[340px] flex flex-col gap-2.5 transition ${tone} ${
                isOver ? 'ring-2 ring-pistache-500' : ''
              }`}
            >
              <div className="flex items-start justify-between gap-1 pb-2 border-b border-[#e6ece0] dark:border-forest-800">
                <div>
                  <div className="text-xs font-bold text-[#14291a] dark:text-white">{st.nom}</div>
                  <div className="text-[10px] text-[#5c7361]">
                    {col.nombre} • Pondéré {fmtEur(col.pondere)}
                  </div>
                </div>
                <span className="text-[10px] font-mono font-semibold px-1.5 py-0.5 rounded bg-white/80 dark:bg-forest-800 text-[#5c7361]">
                  {st.probabilite}%
                </span>
              </div>

              <div className="space-y-2 flex-1">
                {col.opportunities.map((o: any) => (
                  <div
                    key={o.id}
                    draggable
                    onDragStart={(e) => {
                      e.dataTransfer.setData('text/plain', String(o.id))
                      e.dataTransfer.effectAllowed = 'move'
                    }}
                    className="rounded-xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-700 p-3 shadow-xs cursor-grab active:cursor-grabbing space-y-1.5"
                  >
                    <div className="text-xs font-bold text-[#14291a] dark:text-white leading-snug">{o.prospect_name}</div>
                    <div className="text-[11px] text-[#445949] dark:text-slate-300 leading-snug">{o.titre}</div>
                    <div className="flex items-center justify-between text-[11px] pt-1">
                      <span className="font-mono font-bold text-pistache-700 dark:text-pistache-400">
                        {fmtEur(o.montant_ht)}
                      </span>
                      <span className="text-[#7a8f7e]">{o.probabilite}%</span>
                    </div>
                    <select
                      value={o.stage_id}
                      onChange={(e) => handleMove(o, Number(e.target.value))}
                      className="w-full mt-1 px-2 py-1 rounded-lg border border-[#e6ece0] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-800 text-[11px]"
                    >
                      {data.stages
                        .filter((s: any) => s.active || s.id === o.stage_id)
                        .map((s: any) => (
                          <option key={s.id} value={s.id}>
                            {s.nom}
                          </option>
                        ))}
                    </select>
                  </div>
                ))}
              </div>
            </div>
          )
        })}
      </div>

      {/* Modale Paramétrage des étapes */}
      {showStagesModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <div className="w-full max-w-2xl rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 shadow-2xl overflow-hidden">
            <div className="px-5 py-3.5 border-b border-[#e6ece0] dark:border-forest-800 flex items-center justify-between">
              <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Paramétrage des étapes du pipeline</h3>
              <button type="button" onClick={() => setShowStagesModal(false)} className="p-1 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 max-h-[65vh] overflow-y-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-[#5c7361] border-b border-[#e6ece0]">
                    <th className="text-left pb-2">Nom</th>
                    <th className="text-right pb-2 w-16">Ordre</th>
                    <th className="text-right pb-2 w-20">Proba %</th>
                    <th className="text-left pb-2 pl-2">Nature</th>
                    <th className="text-center pb-2">Active</th>
                    <th />
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef3e8]">
                  {stagesDraft.map((st, idx) => (
                    <tr key={st.id || `new-${idx}`}>
                      <td className="py-1.5 pr-2">
                        <input
                          value={st.nom}
                          onChange={(e) =>
                            setStagesDraft(stagesDraft.map((x, i) => (i === idx ? { ...x, nom: e.target.value } : x)))
                          }
                          className="w-full px-2 py-1 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                        />
                      </td>
                      <td className="py-1.5">
                        <input
                          type="number"
                          value={st.ordre}
                          onChange={(e) =>
                            setStagesDraft(stagesDraft.map((x, i) => (i === idx ? { ...x, ordre: Number(e.target.value) || 0 } : x)))
                          }
                          className="w-16 px-2 py-1 rounded-lg border border-[#dfe8d5] text-right bg-[#fafbf8] dark:bg-forest-800"
                        />
                      </td>
                      <td className="py-1.5 pl-1">
                        <input
                          type="number"
                          min={0}
                          max={100}
                          value={st.probabilite}
                          onChange={(e) =>
                            setStagesDraft(
                              stagesDraft.map((x, i) => (i === idx ? { ...x, probabilite: Math.min(100, Math.max(0, Number(e.target.value) || 0)) } : x))
                            )
                          }
                          className="w-16 px-2 py-1 rounded-lg border border-[#dfe8d5] text-right bg-[#fafbf8] dark:bg-forest-800"
                        />
                      </td>
                      <td className="py-1.5 pl-2">
                        <select
                          value={st.nature}
                          onChange={(e) =>
                            setStagesDraft(stagesDraft.map((x, i) => (i === idx ? { ...x, nature: e.target.value } : x)))
                          }
                          className="px-2 py-1 rounded-lg border border-[#dfe8d5] bg-[#fafbf8] dark:bg-forest-800"
                        >
                          {Object.entries(NATURES).map(([k, v]) => (
                            <option key={k} value={k}>{v}</option>
                          ))}
                        </select>
                      </td>
                      <td className="py-1.5 text-center">
                        <input
                          type="checkbox"
                          checked={st.active}
                          onChange={(e) =>
                            setStagesDraft(stagesDraft.map((x, i) => (i === idx ? { ...x, active: e.target.checked } : x)))
                          }
                        />
                      </td>
                      <td className="py-1.5 text-right">
                        <button
                          type="button"
                          onClick={() => handleDeleteStage(st, idx)}
                          className="p-1 text-red-600 hover:bg-red-50 rounded cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <button
                type="button"
                onClick={() =>
                  setStagesDraft([
                    ...stagesDraft,
                    { nom: '', ordre: Math.max(0, ...stagesDraft.map((s) => s.ordre || 0)) + 10, probabilite: 50, nature: 'en_cours', active: true },
                  ])
                }
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold bg-pistache-100 text-pistache-800 cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" /> Ajouter une étape
              </button>
            </div>
            <div className="px-5 py-3 border-t border-[#e6ece0] flex justify-end gap-2">
              <button type="button" onClick={() => setShowStagesModal(false)} className="px-3.5 py-1.5 rounded-xl text-xs border border-[#dfe8d5] cursor-pointer">
                Annuler
              </button>
              <button type="button" onClick={handleSaveStages} className="px-4 py-1.5 rounded-xl text-xs font-semibold bg-[#14291a] text-white cursor-pointer">
                Enregistrer
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
