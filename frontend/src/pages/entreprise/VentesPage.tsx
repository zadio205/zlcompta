import React, { useEffect, useState } from 'react'
import { api } from '../../api/client'
import { CatalogItem, crm } from '../../api/entreprise'
import { DocumentsTab } from '../../components/facturation/DocumentsTab'
import { SubscriptionsTab } from '../../components/facturation/SubscriptionsTab'
import { Empty, PageTitle, useAction } from '../../components/entreprise/ui'
import { Company, FiscalYear } from '../../types'

const TABS = [['documents', 'Devis et factures'], ['abonnements', 'Abonnements']] as const

export const VentesPage: React.FC<{ company: Company; fy: FiscalYear; onRemind: () => void }> = ({ company, fy, onRemind }) => {
  const [tab, setTab] = useState<'documents' | 'abonnements'>('documents')
  const [data, setData] = useState<any>(null)
  const [catalogue, setCatalogue] = useState<CatalogItem[]>([])
  const { run, notices, setError } = useAction()
  const load = () =>
    Promise.all([api.getCrm(company.id, fy.id), crm.catalogue(company.id, true)])
      .then(([sales, items]) => { setData(sales); setCatalogue(items) })
      .catch((e) => setError(e.message))
  useEffect(() => { load() }, [company.id, fy.id])
  const done = (message: string) => { run(async () => { await load(); return message }) }

  return (
    <div className="space-y-4">
      <PageTitle title="Devis et factures" text={`Vos documents de l’exercice ${fy.millesime}. Une facture émise porte son numéro définitif et son Factur-X. Pour l’envoyer au client, ouvrez « Facture électronique ».`}>
        <div role="tablist" className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 text-xs">
          {TABS.map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)} className={`px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${tab === id ? 'bg-white dark:bg-forest-950 shadow-2xs' : 'text-[#5c7361] dark:text-slate-400'}`}>{label}</button>
          ))}
        </div>
      </PageTitle>
      {notices}
      {!data ? (
        <Empty>Chargement des documents…</Empty>
      ) : tab === 'documents' ? (
        <DocumentsTab key={fy.id} company={company} fy={fy} parties={data.third_parties || []} documents={data.documents || []} catalogue={catalogue} onRemind={onRemind} onDone={done} onError={setError} />
      ) : (
        <SubscriptionsTab company={company} parties={data.third_parties || []} onDone={done} onError={setError} />
      )}
    </div>
  )
}
