import React, { useEffect, useState } from 'react'
import { ArrowLeft, Mail, Pencil, Phone, Plus, Search, Star, Trash2 } from 'lucide-react'
import { fmtEur } from '../../api/client'
import { Client, ClientFile, Contact, ContactInput, crm } from '../../api/entreprise'
import { ClientModal } from '../../components/entreprise/ClientModal'
import { ClaimModal, ExchangeModal, TaskModal } from '../../components/entreprise/FollowUpModals'
import { DOC_STATUSES, DOC_TYPES } from '../../components/facturation/DocumentsTab'
import { Actions, card, danger, Empty, field, frDate, Modal, muted, PageTitle, plural, primary, secondary, TextField, useAction } from '../../components/entreprise/ui'
import { Company } from '../../types'

const CLAIMS: Record<string, string> = { ouverte: 'Ouverte', en_cours: 'En cours', resolue: 'Résolue', close: 'Close' }
const STATES: Record<Client['status'], string> = { ACTIF: 'Actif', BLOQUE: 'Bloqué', ARCHIVE: 'Archivé' }

const ContactModal: React.FC<{ companyId: number; clientId: number; contact?: Contact; first: boolean; onClose: () => void; onSaved: () => void }> = ({ companyId, clientId, contact, first, onClose, onSaved }) => {
  const { busy, run, notices } = useAction()
  const [f, setF] = useState<ContactInput>(contact ? { name: contact.name, role: contact.role, email: contact.email, phone: contact.phone, main: contact.main } : { name: '', role: '', email: '', phone: '', main: first })
  return (
    <Modal title={contact ? `Modifier ${contact.name}` : 'Nouveau contact'} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); run(async () => { await crm.saveContact(companyId, clientId, f, contact?.id); onSaved() }) }} className="space-y-3">
        {notices}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <TextField label="Nom" required maxLength={150} value={f.name} onChange={(name) => setF({ ...f, name })} />
          <TextField label="Fonction" maxLength={100} value={f.role} onChange={(role) => setF({ ...f, role })} />
          <TextField label="E-mail" type="email" value={f.email} onChange={(email) => setF({ ...f, email })} />
          <TextField label="Téléphone" type="tel" value={f.phone} onChange={(phone) => setF({ ...f, phone })} />
        </div>
        <label className="flex items-center gap-2"><input type="checkbox" checked={f.main} onChange={(e) => setF({ ...f, main: e.target.checked })} /> Contact principal</label>
        <Actions busy={busy} submit="Enregistrer" onCancel={onClose} />
      </form>
    </Modal>
  )
}

const Section: React.FC<{ title: string; action?: React.ReactNode; children: React.ReactNode }> = ({ title, action, children }) => (
  <section className={`${card} p-4 min-w-0`}>
    <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
      <h2 className="text-sm font-bold">{title}</h2>
      {action}
    </div>
    {children}
  </section>
)

const FileView: React.FC<{ company: Company; clientId: number; onBack: () => void }> = ({ company, clientId, onBack }) => {
  const [file, setFile] = useState<ClientFile | null>(null)
  const [modal, setModal] = useState<'client' | 'contact' | 'task' | 'exchange' | 'claim' | null>(null)
  const [contact, setContact] = useState<Contact | undefined>()
  const { run, notices, setError } = useAction()
  const load = () => crm.client(company.id, clientId).then(setFile).catch((e) => setError(e.message))
  useEffect(() => { load() }, [company.id, clientId])
  if (!file) return <>{notices}<Empty>Ouverture de la fiche…</Empty></>

  const saved = (message = 'Enregistré.') => {
    setModal(null)
    run(async () => { await load(); return message })
  }
  const list = 'divide-y divide-[#eef3e8] dark:divide-forest-800'

  return (
    <div className="space-y-4 text-xs">
      <button type="button" onClick={onBack} className={`${secondary}`}><ArrowLeft className="w-3.5 h-3.5" /> Tous les clients</button>
      <PageTitle title={file.name} text={[[file.address, [file.postal_code, file.city].filter(Boolean).join(' ')].filter(Boolean).join(', '), file.siren && `SIREN ${file.siren}`].filter(Boolean).join(' · ') || 'Adresse à compléter'}>
        {file.status !== 'ACTIF' && <span className="px-2 py-1 rounded-full bg-amber-100 text-amber-900 text-[11px] font-semibold">{STATES[file.status]}</span>}
        <button type="button" onClick={() => setModal('client')} className={secondary}><Pencil className="w-3.5 h-3.5" /> Modifier</button>
        <button
          type="button"
          onClick={() => window.confirm(`Supprimer la fiche de ${file.name}, avec ses contacts, tâches et échanges ?`) && run(async () => { await crm.deleteClient(company.id, clientId); onBack() })}
          className={danger}
        >
          <Trash2 className="w-3.5 h-3.5" /> Supprimer
        </button>
      </PageTitle>
      {notices}
      <div className="flex flex-wrap gap-4">
        {file.email && <a href={`mailto:${file.email}`} className="inline-flex items-center gap-1.5 hover:underline"><Mail className="w-3.5 h-3.5" /> {file.email}</a>}
        {file.phone && <a href={`tel:${file.phone.replace(/\s/g, '')}`} className="inline-flex items-center gap-1.5 hover:underline"><Phone className="w-3.5 h-3.5" /> {file.phone}</a>}
      </div>

      <dl className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        {([['Facturé HT', file.totals.billed_ht, false], ['Reste à payer TTC', file.totals.unpaid_ttc, false], ['Dont en retard', file.totals.late_ttc, file.totals.late_ttc > 0]] as const).map(([label, value, alert]) => (
          <div key={label} className={`${card} p-4`}>
            <dt className={muted}>{label}</dt>
            <dd className={`text-lg font-bold num mt-0.5 ${alert ? 'text-red-700 dark:text-red-300' : ''}`}>{fmtEur(value)}</dd>
          </div>
        ))}
      </dl>
      {file.notes && <p className={`${card} p-4 whitespace-pre-wrap`}>{file.notes}</p>}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Section title="Contacts" action={<button type="button" onClick={() => { setContact(undefined); setModal('contact') }} className={secondary}><Plus className="w-3.5 h-3.5" /> Ajouter un contact</button>}>
          {file.contacts.length === 0 && <Empty>Aucun contact.</Empty>}
          <ul className={list}>
            {file.contacts.map((c) => (
              <li key={c.id} className="py-2 flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-semibold flex items-center gap-1.5"><span>{c.name}</span>{c.main && <Star aria-label="Contact principal" className="w-3 h-3 text-pistache-600 fill-current" />}</div>
                  <div className={`${muted} break-words`}>{[c.role, c.email, c.phone].filter(Boolean).join(' · ')}</div>
                </div>
                <div className="flex shrink-0">
                  <button type="button" aria-label={`Modifier ${c.name}`} onClick={() => { setContact(c); setModal('contact') }} className="p-1.5 cursor-pointer"><Pencil className="w-3.5 h-3.5" /></button>
                  <button type="button" aria-label={`Supprimer ${c.name}`} onClick={() => window.confirm(`Supprimer le contact ${c.name} ?`) && run(async () => { await crm.deleteContact(company.id, clientId, c.id); await load(); return 'Contact supprimé.' })} className="p-1.5 cursor-pointer text-red-700 dark:text-red-300"><Trash2 className="w-3.5 h-3.5" /></button>
                </div>
              </li>
            ))}
          </ul>
        </Section>

        <Section title="Affaires">
          {file.deals.length === 0 && <Empty>Aucune affaire.</Empty>}
          <ul className={list}>
            {file.deals.map((d) => (
              <li key={d.id} className="py-2 flex justify-between gap-2"><span className="font-semibold">{d.title}</span><span className="num whitespace-nowrap">{fmtEur(d.amount_ht)} HT</span></li>
            ))}
          </ul>
        </Section>

        <Section title="Devis et factures">
          {file.documents.length === 0 && <Empty>Aucun document.</Empty>}
          <ul className={list}>
            {file.documents.map((d) => (
              <li key={d.id} className="py-2 flex justify-between gap-2">
                <div className="min-w-0"><span className="num font-semibold">{d.doc_number}</span><div className={muted}>{DOC_TYPES[d.doc_type] || d.doc_type} du {frDate(d.issue_date)} · {DOC_STATUSES[d.status] || d.status}</div></div>
                <span className="num whitespace-nowrap">{fmtEur(d.amount_ttc)} TTC</span>
              </li>
            ))}
          </ul>
        </Section>

        <Section title="Échanges" action={<button type="button" onClick={() => setModal('exchange')} className={secondary}><Plus className="w-3.5 h-3.5" /> Noter un échange</button>}>
          {file.exchanges.length === 0 && <Empty>Aucun échange noté.</Empty>}
          <ul className={list}>
            {file.exchanges.map((x) => (
              <li key={x.id} className="py-2">
                <div className="flex justify-between gap-2"><span className="font-semibold">{x.subject}</span><span className={`num whitespace-nowrap ${muted}`}>{frDate(x.at)}</span></div>
                {x.content && <p className={`whitespace-pre-wrap mt-0.5 ${muted}`}>{x.content}</p>}
              </li>
            ))}
          </ul>
        </Section>

        <Section title="Tâches" action={<button type="button" onClick={() => setModal('task')} className={secondary}><Plus className="w-3.5 h-3.5" /> Nouvelle tâche</button>}>
          {file.tasks.length === 0 && <Empty>Aucune tâche.</Empty>}
          <ul className={list}>
            {file.tasks.map((t) => (
              <li key={t.id} className="py-2 flex justify-between gap-2"><span className={t.done ? `line-through ${muted}` : 'font-semibold'}>{t.title}</span>{t.due && <span className={`num ${muted}`}>{frDate(t.due)}</span>}</li>
            ))}
          </ul>
        </Section>

        <Section title="Service après-vente" action={<button type="button" onClick={() => setModal('claim')} className={secondary}><Plus className="w-3.5 h-3.5" /> Nouvelle demande</button>}>
          {file.claims.length === 0 && <Empty>Aucune demande.</Empty>}
          <ul className={list}>
            {file.claims.map((c) => (
              <li key={c.id} className="py-2 flex justify-between gap-2"><span className="font-semibold">{c.subject}</span><span className={muted}>{CLAIMS[c.status] || c.status}</span></li>
            ))}
          </ul>
        </Section>
      </div>

      {modal === 'client' && <ClientModal companyId={company.id} client={file} onClose={() => setModal(null)} onSaved={() => saved('Fiche mise à jour.')} />}
      {modal === 'contact' && <ContactModal companyId={company.id} clientId={clientId} contact={contact} first={file.contacts.length === 0} onClose={() => setModal(null)} onSaved={() => saved('Contact enregistré.')} />}
      {modal === 'task' && <TaskModal companyId={company.id} clientId={clientId} onClose={() => setModal(null)} onSaved={saved} />}
      {modal === 'exchange' && <ExchangeModal companyId={company.id} clientId={clientId} onClose={() => setModal(null)} onSaved={saved} />}
      {modal === 'claim' && <ClaimModal companyId={company.id} clientId={clientId} onClose={() => setModal(null)} onSaved={saved} />}
    </div>
  )
}

export const ClientsPage: React.FC<{ company: Company }> = ({ company }) => {
  const [clients, setClients] = useState<Client[] | null>(null)
  const [search, setSearch] = useState('')
  const [archived, setArchived] = useState(false)
  const [opened, setOpened] = useState<number | null>(null)
  const [creating, setCreating] = useState(false)
  const { notices, setError } = useAction()

  useEffect(() => {
    if (opened) return
    let current = true // une réponse en retard ne remplace pas la recherche suivante
    const timer = setTimeout(() => crm.clients(company.id, search).then((c) => current && setClients(c)).catch((e) => setError(e.message)), search ? 200 : 0)
    return () => { current = false; clearTimeout(timer) }
  }, [company.id, search, opened])

  if (opened) return <FileView key={opened} company={company} clientId={opened} onBack={() => setOpened(null)} />
  const shown = (clients || []).filter((c) => archived || c.status !== 'ARCHIVE')

  return (
    <div className="space-y-4">
      <PageTitle title="Clients" text="Une fiche par client : contacts, affaires, documents, échanges et demandes.">
        <button type="button" onClick={() => setCreating(true)} className={primary}><Plus className="w-3.5 h-3.5" /> Nouveau client</button>
      </PageTitle>
      {notices}
      <div className={`${card} p-4 space-y-3 text-xs`}>
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[180px]">
            <Search className="w-3.5 h-3.5 text-[#7a8f7e] absolute left-3 top-1/2 -translate-y-1/2" />
            <input aria-label="Rechercher un client" placeholder="Nom, ville, SIREN ou e-mail" value={search} onChange={(e) => setSearch(e.target.value)} className={`${field} pl-8`} />
          </div>
          <label className="flex items-center gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Voir les archivés</label>
        </div>
        {clients && shown.length === 0 && <Empty>{search ? 'Aucun client ne correspond.' : 'Aucun client. Ajoutez le premier.'}</Empty>}
        <ul className="divide-y divide-[#eef3e8] dark:divide-forest-800">
          {shown.map((c) => (
            <li key={c.id}>
              <button type="button" onClick={() => setOpened(c.id)} className="w-full text-left py-2.5 px-2 rounded-lg flex flex-wrap justify-between gap-x-4 gap-y-0.5 hover:bg-[#f9fbf6] dark:hover:bg-forest-800/50 cursor-pointer">
                <span className="font-semibold">{c.name}{c.status !== 'ACTIF' && <span className={`ml-2 font-normal ${muted}`}>({STATES[c.status].toLowerCase()})</span>}</span>
                <span className={`${muted} break-all`}>{[c.city, c.phone, c.email].filter(Boolean).join(' · ')}</span>
              </button>
            </li>
          ))}
        </ul>
        {shown.length > 0 && <p className={muted}>{plural(shown.length, 'client')}</p>}
      </div>
      {creating && <ClientModal companyId={company.id} onClose={() => setCreating(false)} onSaved={(c) => { setCreating(false); setOpened(c.id) }} />}
    </div>
  )
}
