import React, { useEffect, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  FileSignature,
  Kanban,
  Sparkles,
  Users,
  X,
  Zap,
} from 'lucide-react'
import { api } from '../api/client'
import { Company, FiscalYear, LocalUser } from '../types'
import { CrmDashboardTab } from '../components/crm/CrmDashboardTab'
import { CrmProspectsTab } from '../components/crm/CrmProspectsTab'
import { CrmPipelineTab } from '../components/crm/CrmPipelineTab'
import { CrmPropositionsTab } from '../components/crm/CrmPropositionsTab'
import { CrmActivitesTab } from '../components/crm/CrmActivitesTab'
import { CrmAutomatisationsTab } from '../components/crm/CrmAutomatisationsTab'
import { CrmAssistantTab } from '../components/crm/CrmAssistantTab'

interface Props {
  company: Company
  fy: FiscalYear
}

type CrmTabId =
  | 'DASHBOARD'
  | 'PROSPECTS'
  | 'PIPELINE'
  | 'PROPOSITIONS'
  | 'ACTIVITES'
  | 'AUTOMATISATIONS'
  | 'ASSISTANT'

const TABS: { id: CrmTabId; label: string; icon: React.ReactNode }[] = [
  { id: 'DASHBOARD', label: 'Tableau de bord', icon: <BarChart3 className="w-3.5 h-3.5" /> },
  { id: 'PROSPECTS', label: 'Prospects', icon: <Users className="w-3.5 h-3.5" /> },
  { id: 'PIPELINE', label: 'Pipeline commercial', icon: <Kanban className="w-3.5 h-3.5" /> },
  { id: 'PROPOSITIONS', label: 'Propositions', icon: <FileSignature className="w-3.5 h-3.5" /> },
  { id: 'ACTIVITES', label: 'Activités & Agenda', icon: <Activity className="w-3.5 h-3.5" /> },
  { id: 'AUTOMATISATIONS', label: 'Automatisations', icon: <Zap className="w-3.5 h-3.5" /> },
  { id: 'ASSISTANT', label: 'Assistant & Risques', icon: <Sparkles className="w-3.5 h-3.5" /> },
]

export const CrmFacturationPage: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<CrmTabId>('DASHBOARD')
  const [users, setUsers] = useState<LocalUser[]>([])
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')

  useEffect(() => {
    api.listUsers().then(setUsers).catch(() => {})
  }, [])

  const notify = (text: string) => {
    setErrMsg('')
    setMsg(text)
  }

  const notifyErr = (text: string) => {
    setMsg('')
    setErrMsg(text)
  }

  return (
    <div className="space-y-5">
      {/* En-tête CRM Cabinet */}
      <div className="flex flex-col gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[#14291a] dark:text-white">
            CRM Cabinet &amp; Relation Client
          </h1>
          <p className="text-xs text-[#5c7361] dark:text-slate-400 mt-0.5">
            Pilotage direction, prospects (INSEE &amp; import CSV/Excel), pipeline Kanban, propositions PDF, agenda &amp; réclamations, automatisations et détection clients à risque
          </p>
        </div>

        {/* Navigation 7 onglets MZC CRM */}
        <div className="flex flex-wrap items-center gap-1 p-1 rounded-2xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 w-fit">
          {TABS.map((t) => {
            const active = tab === t.id
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold transition cursor-pointer ${
                  active
                    ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                    : 'text-[#5c7361] dark:text-slate-300 hover:text-[#14291a] dark:hover:text-white'
                }`}
              >
                <span className={active ? 'text-pistache-700 dark:text-pistache-400' : ''}>{t.icon}</span>
                {t.label}
              </button>
            )
          })}
        </div>
      </div>

      {/* Bannières notification / erreur */}
      {msg && (
        <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-700 text-xs font-semibold text-pistache-900 dark:text-pistache-200 flex items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0" />
            {msg}
          </span>
          <button type="button" onClick={() => setMsg('')} className="p-0.5 cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {errMsg && (
        <div className="p-3 rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-800 text-xs font-semibold text-red-700 dark:text-red-300 flex items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            {errMsg}
          </span>
          <button type="button" onClick={() => setErrMsg('')} className="p-0.5 cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Contenu actif */}
      {tab === 'DASHBOARD' && (
        <CrmDashboardTab
          company={company}
          fy={fy}
          users={users}
          onGoToTab={(next) => setTab(next as CrmTabId)}
        />
      )}
      {tab === 'PROSPECTS' && (
        <CrmProspectsTab company={company} users={users} onNotify={notify} onError={notifyErr} />
      )}
      {tab === 'PIPELINE' && (
        <CrmPipelineTab company={company} users={users} onNotify={notify} onError={notifyErr} />
      )}
      {tab === 'PROPOSITIONS' && (
        <CrmPropositionsTab company={company} fy={fy} users={users} onNotify={notify} onError={notifyErr} />
      )}
      {tab === 'ACTIVITES' && (
        <CrmActivitesTab company={company} fy={fy} users={users} onNotify={notify} onError={notifyErr} />
      )}
      {tab === 'AUTOMATISATIONS' && (
        <CrmAutomatisationsTab company={company} users={users} onNotify={notify} onError={notifyErr} />
      )}
      {tab === 'ASSISTANT' && (
        <CrmAssistantTab company={company} fy={fy} onNotify={notify} onError={notifyErr} />
      )}
    </div>
  )
}
