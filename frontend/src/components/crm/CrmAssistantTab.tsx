import React, { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Mail, Send, Sparkles, X } from 'lucide-react'
import { api, fmtEur } from '../../api/client'
import { Company, FiscalYear } from '../../types'

interface Props {
  company: Company
  fy: FiscalYear
  onNotify: (msg: string) => void
  onError: (msg: string) => void
}

export const CrmAssistantTab: React.FC<Props> = ({ company, fy, onNotify, onError }) => {
  const [subTab, setSubTab] = useState<'RISQUES' | 'RELANCES'>('RISQUES')
  const [data, setData] = useState<{ clients_a_risque: any[]; factures_en_souffrance: any[] }>({
    clients_a_risque: [],
    factures_en_souffrance: [],
  })
  const [expanded, setExpanded] = useState<Record<number, boolean>>({})
  const [reminderModal, setReminderModal] = useState<any | null>(null)
  const [remDest, setRemDest] = useState('')
  const [remObj, setRemObj] = useState('')
  const [remMsg, setRemMsg] = useState('')

  const load = () => {
    api
      .getCrmAssistantRisks(company.id, fy.id)
      .then(setData)
      .catch((e) => onError(e.message))
  }

  useEffect(() => {
    load()
  }, [company.id, fy.id])

  const openReminder = (d: any) => {
    setReminderModal(d)
    setRemDest(d.client_email || '')
    setRemObj(d.draft_subject)
    setRemMsg(d.draft_message)
  }

  const handleSendReminder = async () => {
    if (!reminderModal) return
    try {
      const res = await api.sendCrmAssistantReminder(company.id, {
        doc_id: reminderModal.doc_id,
        destinataire: remDest,
        objet: remObj,
        message: remMsg,
      })
      onNotify(res.message)
      setReminderModal(null)
      load()
    } catch (e: any) {
      onError(e.message)
    }
  }

  return (
    <div className="space-y-4">
      <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800">
          <button
            type="button"
            onClick={() => setSubTab('RISQUES')}
            className={`px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
              subTab === 'RISQUES' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            Clients à risque ({data.clients_a_risque.length})
          </button>
          <button
            type="button"
            onClick={() => setSubTab('RELANCES')}
            className={`px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
              subTab === 'RELANCES' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            Factures en souffrance &amp; relances ({data.factures_en_souffrance.length})
          </button>
        </div>
        <div className="text-[11px] text-[#5c7361] flex items-center gap-1.5">
          <Sparkles className="w-3.5 h-3.5 text-pistache-600" />
          Analyse locale souveraine — aucune donnée client transmise hors de votre Mac
        </div>
      </div>

      {subTab === 'RISQUES' && (
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
          {!data.clients_a_risque.length ? (
            <div className="p-8 text-center text-xs text-pistache-700 flex flex-col items-center gap-2">
              <CheckCircle2 className="w-6 h-6" />
              Aucun client à risque : échanges récents, honoraires réglés et aucune réclamation ouverte.
            </div>
          ) : (
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#f6f9f2] dark:bg-forest-800/70 border-b border-[#e6ece0] text-[#5c7361]">
                  <th className="text-left px-4 py-2.5">Client</th>
                  <th className="text-right px-3 py-2.5">Score</th>
                  <th className="text-left px-3 py-2.5">Signaux détectés</th>
                  <th className="text-right px-4 py-2.5">Synthèse</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {data.clients_a_risque.map((c) => (
                  <React.Fragment key={c.client_id}>
                    <tr>
                      <td className="px-4 py-2.5 font-bold text-[#14291a] dark:text-white">{c.raison_sociale}</td>
                      <td className="px-3 py-2.5 text-right">
                        <span
                          className={`px-2 py-0.5 rounded-full font-mono text-[10px] font-bold ${
                            c.niveau === 'ELEVE'
                              ? 'bg-red-100 text-red-700'
                              : c.niveau === 'MODERE'
                                ? 'bg-amber-100 text-amber-800'
                                : 'bg-slate-100 text-slate-700'
                          }`}
                        >
                          {c.score} / 100
                        </span>
                      </td>
                      <td className="px-3 py-2.5 text-[#445949] dark:text-slate-300">{c.motifs.join(' ')}</td>
                      <td className="px-4 py-2.5 text-right">
                        <button
                          type="button"
                          onClick={() => setExpanded((prev) => ({ ...prev, [c.client_id]: !prev[c.client_id] }))}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-pistache-100 text-pistache-800 font-semibold cursor-pointer"
                        >
                          <Sparkles className="w-3 h-3" /> {expanded[c.client_id] ? 'Masquer' : 'Plan d’action'}
                        </button>
                      </td>
                    </tr>
                    {expanded[c.client_id] && (
                      <tr className="bg-[#f9fbf6] dark:bg-forest-800/30">
                        <td colSpan={4} className="px-4 py-3 space-y-1">
                          <div className="text-[#14291a] dark:text-white">{c.synthese}</div>
                          <div className="text-pistache-700 dark:text-pistache-400 font-semibold">
                            → Action recommandée : {c.action_recommandee}
                          </div>
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      {subTab === 'RELANCES' && (
        <div className="rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 overflow-hidden">
          {!data.factures_en_souffrance.length ? (
            <div className="p-8 text-center text-xs text-pistache-700">
              Aucune facture en retard sur l'exercice {fy.millesime}.
            </div>
          ) : (
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#f6f9f2] dark:bg-forest-800/70 border-b border-[#e6ece0] text-[#5c7361]">
                  <th className="text-left px-4 py-2.5">Facture</th>
                  <th className="text-left px-3 py-2.5">Client</th>
                  <th className="text-left px-3 py-2.5">Échéance</th>
                  <th className="text-right px-3 py-2.5">Retard</th>
                  <th className="text-right px-3 py-2.5">Montant TTC</th>
                  <th className="text-right px-3 py-2.5">Relances</th>
                  <th className="text-right px-4 py-2.5">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {data.factures_en_souffrance.map((d) => (
                  <tr key={d.doc_id}>
                    <td className="px-4 py-2.5 font-mono font-bold">{d.doc_number}</td>
                    <td className="px-3 py-2.5 font-semibold">{d.client_name}</td>
                    <td className="px-3 py-2.5 text-[#5c7361]">{d.due_date}</td>
                    <td className="px-3 py-2.5 text-right font-semibold text-red-600">{d.days_late} j</td>
                    <td className="px-3 py-2.5 text-right font-mono font-bold">{fmtEur(d.amount_ttc)}</td>
                    <td className="px-3 py-2.5 text-right">{d.reminder_count}</td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        type="button"
                        onClick={() => openReminder(d)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#14291a] text-white font-semibold cursor-pointer"
                      >
                        <Mail className="w-3 h-3" /> Rédiger la relance
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      {reminderModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4">
          <div className="w-full max-w-xl rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] p-6 space-y-3 text-xs shadow-2xl">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold flex items-center gap-1.5">
                <AlertTriangle className="w-4 h-4 text-amber-600" /> Relance préparée — {reminderModal.doc_number}
              </h3>
              <button type="button" onClick={() => setReminderModal(null)} className="cursor-pointer"><X className="w-4 h-4" /></button>
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Destinataire</label>
              <input value={remDest} onChange={(e) => setRemDest(e.target.value)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Objet</label>
              <input value={remObj} onChange={(e) => setRemObj(e.target.value)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            </div>
            <div>
              <label className="block font-semibold text-[#5c7361] mb-1">Message (modifiable avant validation)</label>
              <textarea rows={7} value={remMsg} onChange={(e) => setRemMsg(e.target.value)} className="w-full px-2.5 py-1.5 rounded-lg border border-[#dfe8d5] bg-[#fafbf8]" />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setReminderModal(null)} className="px-3 py-1.5 rounded-xl border border-[#dfe8d5] cursor-pointer">Annuler</button>
              <button
                type="button"
                onClick={handleSendReminder}
                className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl bg-[#14291a] text-white font-semibold cursor-pointer"
              >
                <Send className="w-3.5 h-3.5" /> Valider &amp; journaliser la relance
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
