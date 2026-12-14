import React, { useEffect, useMemo, useState } from 'react'
import {
  Landmark,
  PieChart,
  CheckCircle2,
  FileText,
  Sparkles,
  Trash2,
  Settings2,
  Pencil,
  Plus,
  X,
  AlertTriangle,
  Upload,
  Download,
  Loader2,
  RotateCcw,
} from 'lucide-react'
import { api, fmtEur } from '../api/client'
import { Company, FiscalYear } from '../types'
import { FRENCH_TVA_RATES, formatTvaRate } from '../utils/tvaRates'

interface Props {
  company: Company
  fy: FiscalYear
}

interface AccountLite {
  id: number
  number: string
  label: string
  is_auxiliary?: boolean
}

interface JournalLite {
  id: number
  code: string
  label: string
  journal_type: string
}

const AccountPicker: React.FC<{
  label: string
  value: string
  onChange: (val: string) => void
  accounts: AccountLite[]
  preferredPrefixes?: string[]
  hint?: string
}> = ({ label, value, onChange, accounts, preferredPrefixes = [], hint }) => {
  const [customMode, setCustomMode] = useState(false)

  const { preferred, others, hasValue } = useMemo(() => {
    const clean = accounts.filter((a) => !a.is_auxiliary)
    const pref: AccountLite[] = []
    const rest: AccountLite[] = []
    for (const acc of clean) {
      if (preferredPrefixes.length === 0 || preferredPrefixes.some((p) => acc.number.startsWith(p))) {
        pref.push(acc)
      } else {
        rest.push(acc)
      }
    }
    const found = clean.some((a) => a.number === value)
    return { preferred: pref, others: rest, hasValue: found }
  }, [accounts, preferredPrefixes, value])

  return (
    <div>
      <div className="flex items-center justify-between gap-1 mb-1">
        <label className="block text-[10px] font-semibold text-[#5c7361] dark:text-slate-400 truncate">
          {label}
        </label>
        <button
          type="button"
          onClick={() => setCustomMode((v) => !v)}
          className="text-[10px] font-semibold text-pistache-700 dark:text-pistache-400 hover:underline cursor-pointer shrink-0"
        >
          {customMode ? 'Liste PCG' : 'Saisir'}
        </button>
      </div>
      {customMode ? (
        <input
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder="Ex: 164100"
          className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
        />
      ) : (
        <select
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
        >
          {value && !hasValue && (
            <option value={value}>{value} — Compte personnalisé</option>
          )}
          {preferred.length > 0 && (
            <optgroup label="Comptes recommandés">
              {preferred.map((a) => (
                <option key={a.number} value={a.number}>
                  {a.number} — {a.label}
                </option>
              ))}
            </optgroup>
          )}
          {others.length > 0 && (
            <optgroup label="Autres comptes du plan comptable">
              {others.map((a) => (
                <option key={a.number} value={a.number}>
                  {a.number} — {a.label}
                </option>
              ))}
            </optgroup>
          )}
        </select>
      )}
      {hint && <div className="text-[10px] text-[#5c7361] mt-0.5">{hint}</div>}
    </div>
  )
}

const JournalPicker: React.FC<{
  label: string
  value: string
  onChange: (val: string) => void
  journals: JournalLite[]
}> = ({ label, value, onChange, journals }) => {
  const hasVal = journals.some((j) => j.code === value)
  return (
    <div>
      <label className="block text-[10px] font-semibold text-[#5c7361] dark:text-slate-400 mb-1 truncate">
        {label}
      </label>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs"
      >
        {value && !hasVal && <option value={value}>{value}</option>}
        {journals.map((j) => (
          <option key={j.code} value={j.code}>
            {j.code} — {j.label}
          </option>
        ))}
      </select>
    </div>
  )
}

export const EmpruntsAnalytiquePage: React.FC<Props> = ({ company, fy }) => {
  const [tab, setTab] = useState<'EMPRUNTS' | 'CREDIT_BAIL' | 'ANALYTIQUE'>('EMPRUNTS')
  const [loans, setLoans] = useState<any>(null)
  const [leasings, setLeasings] = useState<any>(null)
  const [accounts, setAccounts] = useState<AccountLite[]>([])
  const [journals, setJournals] = useState<JournalLite[]>([])
  const [fecSug, setFecSug] = useState<any>({ loans: [], leasings: [] })
  const [ana, setAna] = useState<any>(null)
  const [msg, setMsg] = useState('')
  const [errMsg, setErrMsg] = useState('')

  // Sélection d'un contrat unique à afficher par page
  const [selectedLoanId, setSelectedLoanId] = useState<number | null>(null)
  const [selectedCbId, setSelectedCbId] = useState<number | null>(null)

  // Création / Édition / Paramètres comptes — Emprunts
  const [showCreateLoan, setShowCreateLoan] = useState(false)
  const [loanEditMode, setLoanEditMode] = useState<'NONE' | 'EDIT' | 'ACCOUNTS'>('NONE')
  const [loanScheduleFilter, setLoanScheduleFilter] = useState<'FY' | 'FIRST12' | 'ALL'>('FY')

  const [newLoanName, setNewLoanName] = useState('')
  const [newLender, setNewLender] = useState('BNP Paribas')
  const [newPrincipal, setNewPrincipal] = useState('25000')
  const [newRate, setNewRate] = useState('3.9')
  const [newMonths, setNewMonths] = useState('48')
  const [newStartDate, setNewStartDate] = useState(`${fy.millesime}-01-15`)
  const [newInsurance, setNewInsurance] = useState('15')
  const [newLoanAccount, setNewLoanAccount] = useState('164000')
  const [newInterestAccount, setNewInterestAccount] = useState('661100')
  const [newInsuranceAccount, setNewInsuranceAccount] = useState('616000')
  const [newBankAccount, setNewBankAccount] = useState('512000')
  const [newIcneAccount, setNewIcneAccount] = useState('168840')
  const [newLoanJournal, setNewLoanJournal] = useState('BQ')
  const [newIcneJournal, setNewIcneJournal] = useState('OD')

  const [editLoanForm, setEditLoanForm] = useState({
    name: '',
    lender: '',
    principal: '0',
    annual_rate: '0',
    duration_months: '48',
    start_date: `${fy.millesime}-01-15`,
    monthly_insurance: '0',
    account_loan: '164000',
    account_interest: '661100',
    account_insurance: '616000',
    account_bank: '512000',
    account_icne: '168840',
    journal_code: 'BQ',
    icne_journal_code: 'OD',
  })

  // Création / Édition / Paramètres comptes — Crédit-Bail
  const [showCreateCb, setShowCreateCb] = useState(false)
  const [cbEditMode, setCbEditMode] = useState<'NONE' | 'EDIT' | 'ACCOUNTS'>('NONE')
  const [cbScheduleFilter, setCbScheduleFilter] = useState<'FY' | 'FIRST12' | 'ALL'>('FY')

  const [cbName, setCbName] = useState('')
  const [cbLessor, setCbLessor] = useState('BNP Paribas Lease Group')
  const [cbType, setCbType] = useState<'MOBILIER' | 'IMMOBILIER'>('MOBILIER')
  const [cbOrigVal, setCbOrigVal] = useState('32000')
  const [cbRent, setCbRent] = useState('680')
  const [cbMonths, setCbMonths] = useState('48')
  const [cbStartDate, setCbStartDate] = useState(`${fy.millesime}-01-01`)
  const [cbOption, setCbOption] = useState('320')
  const [cbDeposit, setCbDeposit] = useState('0')
  const [cbAccount, setCbAccount] = useState('612200')
  const [cbTvaAccount, setCbTvaAccount] = useState('445660')
  const [cbCounterpartyAccount, setCbCounterpartyAccount] = useState('401000')
  const [cbDepositAccount, setCbDepositAccount] = useState('275000')
  const [cbOptionAccount, setCbOptionAccount] = useState('218200')
  const [cbTvaRate, setCbTvaRate] = useState('20')
  const [cbJournal, setCbJournal] = useState('AC')

  const [editCbForm, setEditCbForm] = useState({
    name: '',
    lessor: '',
    contract_type: 'MOBILIER',
    asset_original_value: '0',
    start_date: `${fy.millesime}-01-01`,
    duration_months: '48',
    monthly_rent_ht: '0',
    residual_purchase_option: '0',
    deposit_amount: '0',
    is_active: true,
    account_num: '612200',
    account_tva: '445660',
    account_counterparty: '401000',
    account_deposit: '275000',
    account_option_asset: '218200',
    tva_rate: '20',
    journal_code: 'AC',
  })

  // Import Excel / PDF — Emprunts
  const [showImportLoan, setShowImportLoan] = useState(false)
  const [importLoanParsing, setImportLoanParsing] = useState(false)
  const [importLoanSaving, setImportLoanSaving] = useState(false)
  const [importLoanParsed, setImportLoanParsed] = useState<any>(null)
  const [importLoanTarget, setImportLoanTarget] = useState<'NEW' | 'UPDATE'>('NEW')
  const [keepLoanSchedule, setKeepLoanSchedule] = useState(true)
  const [importLoanForm, setImportLoanForm] = useState({
    name: '',
    lender: '',
    principal: '0',
    annual_rate: '0',
    duration_months: '48',
    start_date: `${fy.millesime}-01-15`,
    monthly_insurance: '0',
    account_loan: '164000',
    account_interest: '661100',
    account_insurance: '616000',
    account_bank: '512000',
    account_icne: '168840',
    journal_code: 'BQ',
    icne_journal_code: 'OD',
  })

  // Import Excel / PDF — Crédit-Bail
  const [showImportCb, setShowImportCb] = useState(false)
  const [importCbParsing, setImportCbParsing] = useState(false)
  const [importCbSaving, setImportCbSaving] = useState(false)
  const [importCbParsed, setImportCbParsed] = useState<any>(null)
  const [importCbTarget, setImportCbTarget] = useState<'NEW' | 'UPDATE'>('NEW')
  const [keepCbSchedule, setKeepCbSchedule] = useState(true)
  const [importCbForm, setImportCbForm] = useState({
    name: '',
    lessor: '',
    contract_type: 'MOBILIER',
    asset_original_value: '0',
    start_date: `${fy.millesime}-01-01`,
    duration_months: '48',
    monthly_rent_ht: '0',
    residual_purchase_option: '0',
    deposit_amount: '0',
    account_num: '612200',
    account_tva: '445660',
    account_counterparty: '401000',
    account_deposit: '275000',
    account_option_asset: '218200',
    tva_rate: '20',
    journal_code: 'AC',
  })

  // Analytique & Budgets
  const [newBudgetAcc, setNewBudgetAcc] = useState('622600')
  const [newBudgetLbl, setNewBudgetLbl] = useState('Budget Honoraires')
  const [newBudgetAmt, setNewBudgetAmt] = useState('12000')
  const [allocAxis, setAllocAxis] = useState('PROJET')
  const [allocTag, setAllocTag] = useState('PRJ-EXPANSION')
  const [allocAcc, setAllocAcc] = useState('706000')
  const [allocAmt, setAllocAmt] = useState('18500')

  const load = (preferLoanId?: number, preferCbId?: number) => {
    Promise.all([
      api.getLoans(company.id, fy.id),
      api.getAnalytics(company.id, fy.id),
      api.getLeasings(company.id, fy.id).catch(() => null),
      api.getFecPostImportSuggestions(company.id, fy.id).catch(() => ({ loans: [], leasings: [] })),
      api.listAccounts(company.id).catch(() => []),
      api.listJournals(company.id).catch(() => []),
    ]).then(([l, a, ls, sug, accs, jrn]) => {
      setLoans(l)
      setAna(a)
      setLeasings(ls)
      setFecSug(sug || { loans: [], leasings: [] })
      setAccounts(Array.isArray(accs) ? accs : [])
      setJournals(Array.isArray(jrn) ? jrn : [])

      const loanList = l?.loans || []
      setSelectedLoanId((prev) => {
        if (preferLoanId && loanList.some((x: any) => x.id === preferLoanId)) return preferLoanId
        if (prev && loanList.some((x: any) => x.id === prev)) return prev
        return loanList[0]?.id ?? null
      })

      const cbList = ls?.contracts || []
      setSelectedCbId((prev) => {
        if (preferCbId && cbList.some((x: any) => x.id === preferCbId)) return preferCbId
        if (prev && cbList.some((x: any) => x.id === prev)) return prev
        return cbList[0]?.id ?? null
      })
    })
  }

  useEffect(() => {
    setNewStartDate(`${fy.millesime}-01-15`)
    setCbStartDate(`${fy.millesime}-01-01`)
    setLoanEditMode('NONE')
    setCbEditMode('NONE')
    load()
  }, [company.id, fy.id])

  const selectedLoan = useMemo(
    () => (loans?.loans || []).find((x: any) => x.id === selectedLoanId) || loans?.loans?.[0] || null,
    [loans, selectedLoanId]
  )

  const selectedCb = useMemo(
    () => (leasings?.contracts || []).find((x: any) => x.id === selectedCbId) || leasings?.contracts?.[0] || null,
    [leasings, selectedCbId]
  )

  useEffect(() => {
    if (!selectedLoan) return
    setEditLoanForm({
      name: selectedLoan.name || '',
      lender: selectedLoan.lender || '',
      principal: String(selectedLoan.principal ?? 0),
      annual_rate: String(selectedLoan.annual_rate ?? 0),
      duration_months: String(selectedLoan.duration_months ?? 48),
      start_date: selectedLoan.start_date || `${fy.millesime}-01-15`,
      monthly_insurance: String(selectedLoan.monthly_insurance ?? 0),
      account_loan: selectedLoan.account_loan || '164000',
      account_interest: selectedLoan.account_interest || '661100',
      account_insurance: selectedLoan.account_insurance || '616000',
      account_bank: selectedLoan.account_bank || '512000',
      account_icne: selectedLoan.account_icne || '168840',
      journal_code: selectedLoan.journal_code || 'BQ',
      icne_journal_code: selectedLoan.icne_journal_code || 'OD',
    })
  }, [selectedLoan, fy.millesime])

  useEffect(() => {
    if (!selectedCb) return
    setEditCbForm({
      name: selectedCb.name || '',
      lessor: selectedCb.lessor || '',
      contract_type: selectedCb.contract_type || 'MOBILIER',
      asset_original_value: String(selectedCb.asset_original_value ?? 0),
      start_date: selectedCb.start_date || `${fy.millesime}-01-01`,
      duration_months: String(selectedCb.duration_months ?? 48),
      monthly_rent_ht: String(selectedCb.monthly_rent_ht ?? 0),
      residual_purchase_option: String(selectedCb.residual_purchase_option ?? 0),
      deposit_amount: String(selectedCb.deposit_amount ?? 0),
      is_active: selectedCb.is_active !== false,
      account_num: selectedCb.account_num || '612200',
      account_tva: selectedCb.account_tva || '445660',
      account_counterparty: selectedCb.account_counterparty || '401000',
      account_deposit: selectedCb.account_deposit || '275000',
      account_option_asset: selectedCb.account_option_asset || '218200',
      tva_rate: String(selectedCb.tva_rate ?? 20),
      journal_code: selectedCb.journal_code || 'AC',
    })
  }, [selectedCb, fy.millesime])

  const notifyOk = (text: string) => {
    setErrMsg('')
    setMsg(text)
  }

  const notifyErr = (err: any) => {
    setMsg('')
    setErrMsg(err?.message || 'Erreur lors de l’opération.')
  }

  const handleCreateLoan = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const created = await api.createLoan(company.id, {
        name: newLoanName,
        lender: newLender,
        principal: parseFloat(newPrincipal) || 0,
        annual_rate: parseFloat(newRate) || 0,
        duration_months: parseInt(newMonths, 10) || 48,
        start_date: newStartDate || `${fy.millesime}-01-15`,
        monthly_insurance: parseFloat(newInsurance) || 0,
        account_loan: newLoanAccount || '164000',
        account_interest: newInterestAccount || '661100',
        account_insurance: newInsuranceAccount || '616000',
        account_bank: newBankAccount || '512000',
        account_icne: newIcneAccount || '168840',
        journal_code: newLoanJournal || 'BQ',
        icne_journal_code: newIcneJournal || 'OD',
      })
      notifyOk(`Emprunt « ${newLoanName} » ajouté avec échéancier complet ✓`)
      setNewLoanName('')
      setShowCreateLoan(false)
      load(created?.id, undefined)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleSaveLoanEdit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedLoan) return
    try {
      await api.updateLoan(company.id, selectedLoan.id, {
        name: editLoanForm.name,
        lender: editLoanForm.lender,
        principal: parseFloat(editLoanForm.principal) || 0,
        annual_rate: parseFloat(editLoanForm.annual_rate) || 0,
        duration_months: parseInt(editLoanForm.duration_months, 10) || 1,
        start_date: editLoanForm.start_date,
        monthly_insurance: parseFloat(editLoanForm.monthly_insurance) || 0,
        account_loan: editLoanForm.account_loan,
        account_interest: editLoanForm.account_interest,
        account_insurance: editLoanForm.account_insurance,
        account_bank: editLoanForm.account_bank,
        account_icne: editLoanForm.account_icne,
        journal_code: editLoanForm.journal_code,
        icne_journal_code: editLoanForm.icne_journal_code,
      })
      notifyOk(`Emprunt « ${editLoanForm.name} » mis à jour ✓`)
      setLoanEditMode('NONE')
      load(selectedLoan.id, undefined)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleSaveLoanAccounts = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedLoan) return
    try {
      await api.updateLoan(company.id, selectedLoan.id, {
        account_loan: editLoanForm.account_loan,
        account_interest: editLoanForm.account_interest,
        account_insurance: editLoanForm.account_insurance,
        account_bank: editLoanForm.account_bank,
        account_icne: editLoanForm.account_icne,
        journal_code: editLoanForm.journal_code,
        icne_journal_code: editLoanForm.icne_journal_code,
      })
      notifyOk(`Paramètres comptables enregistrés pour « ${selectedLoan.name} » ✓`)
      setLoanEditMode('NONE')
      load(selectedLoan.id, undefined)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleDeleteLoan = async (id: number, name: string) => {
    try {
      await api.deleteLoan(company.id, id)
      notifyOk(`Emprunt « ${name} » supprimé.`)
      setLoanEditMode('NONE')
      load()
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleCreateLeasing = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const created = await api.createLeasing(company.id, {
        name: cbName,
        lessor: cbLessor,
        contract_type: cbType,
        account_num: cbAccount || (cbType === 'IMMOBILIER' ? '612500' : '612200'),
        account_tva: cbTvaAccount || '445660',
        account_counterparty: cbCounterpartyAccount || '401000',
        account_deposit: cbDepositAccount || '275000',
        account_option_asset: cbOptionAccount || '218200',
        tva_rate: parseFloat(cbTvaRate) || 0,
        journal_code: cbJournal || 'AC',
        asset_original_value: parseFloat(cbOrigVal) || 0,
        start_date: cbStartDate || `${fy.millesime}-01-01`,
        duration_months: parseInt(cbMonths, 10) || 48,
        monthly_rent_ht: parseFloat(cbRent) || 0,
        residual_purchase_option: parseFloat(cbOption) || 0,
        deposit_amount: parseFloat(cbDeposit) || 0,
      })
      notifyOk(`Contrat de crédit-bail « ${cbName} » créé (lié à la Note 8 de l'Annexe) ✓`)
      setCbName('')
      setShowCreateCb(false)
      load(undefined, created?.id)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleSaveCbEdit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedCb) return
    try {
      await api.updateLeasing(
        company.id,
        selectedCb.id,
        {
          name: editCbForm.name,
          lessor: editCbForm.lessor,
          contract_type: editCbForm.contract_type,
          asset_original_value: parseFloat(editCbForm.asset_original_value) || 0,
          start_date: editCbForm.start_date,
          duration_months: parseInt(editCbForm.duration_months, 10) || 1,
          monthly_rent_ht: parseFloat(editCbForm.monthly_rent_ht) || 0,
          residual_purchase_option: parseFloat(editCbForm.residual_purchase_option) || 0,
          deposit_amount: parseFloat(editCbForm.deposit_amount) || 0,
          is_active: editCbForm.is_active,
          account_num: editCbForm.account_num,
          account_tva: editCbForm.account_tva,
          account_counterparty: editCbForm.account_counterparty,
          account_deposit: editCbForm.account_deposit,
          account_option_asset: editCbForm.account_option_asset,
          tva_rate: parseFloat(editCbForm.tva_rate) || 0,
          journal_code: editCbForm.journal_code,
        },
        fy.id
      )
      notifyOk(`Contrat « ${editCbForm.name} » mis à jour ✓`)
      setCbEditMode('NONE')
      load(undefined, selectedCb.id)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleSaveCbAccounts = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedCb) return
    try {
      await api.updateLeasing(
        company.id,
        selectedCb.id,
        {
          account_num: editCbForm.account_num,
          account_tva: editCbForm.account_tva,
          account_counterparty: editCbForm.account_counterparty,
          account_deposit: editCbForm.account_deposit,
          account_option_asset: editCbForm.account_option_asset,
          tva_rate: parseFloat(editCbForm.tva_rate) || 0,
          journal_code: editCbForm.journal_code,
        },
        fy.id
      )
      notifyOk(`Paramètres comptables enregistrés pour « ${selectedCb.name} » ✓`)
      setCbEditMode('NONE')
      load(undefined, selectedCb.id)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleDeleteLeasing = async (id: number, name: string) => {
    try {
      await api.deleteLeasing(company.id, id)
      notifyOk(`Contrat de crédit-bail « ${name} » supprimé.`)
      setCbEditMode('NONE')
      load()
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleParseLoanFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setImportLoanParsing(true)
    setErrMsg('')
    try {
      const res = await api.parseLoanFile(company.id, file, fy.id)
      setImportLoanParsed(res)
      setKeepLoanSchedule(Boolean(res?.schedule_detected))
      setImportLoanTarget('NEW')
      const c = res?.contract || {}
      setImportLoanForm({
        name: c.name || 'Emprunt importé',
        lender: c.lender || 'Banque',
        principal: String(c.principal ?? 0),
        annual_rate: String(c.annual_rate ?? 0),
        duration_months: String(c.duration_months ?? 60),
        start_date: c.start_date || `${fy.millesime}-01-15`,
        monthly_insurance: String(c.monthly_insurance ?? 0),
        account_loan: c.account_loan || '164000',
        account_interest: c.account_interest || '661100',
        account_insurance: c.account_insurance || '616000',
        account_bank: c.account_bank || '512000',
        account_icne: c.account_icne || '168840',
        journal_code: c.journal_code || 'BQ',
        icne_journal_code: c.icne_journal_code || 'OD',
      })
    } catch (err) {
      notifyErr(err)
    } finally {
      setImportLoanParsing(false)
    }
  }

  const handleCommitLoanImport = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!importLoanParsed) return
    setImportLoanSaving(true)
    try {
      const customSchedule =
        keepLoanSchedule && Array.isArray(importLoanParsed.schedule_rows) && importLoanParsed.schedule_rows.length > 0
          ? importLoanParsed.schedule_rows
          : undefined
      const payload = {
        name: importLoanForm.name,
        lender: importLoanForm.lender,
        principal: parseFloat(importLoanForm.principal) || 0,
        annual_rate: parseFloat(importLoanForm.annual_rate) || 0,
        duration_months: parseInt(importLoanForm.duration_months, 10) || 1,
        start_date: importLoanForm.start_date,
        monthly_insurance: parseFloat(importLoanForm.monthly_insurance) || 0,
        account_loan: importLoanForm.account_loan,
        account_interest: importLoanForm.account_interest,
        account_insurance: importLoanForm.account_insurance,
        account_bank: importLoanForm.account_bank,
        account_icne: importLoanForm.account_icne,
        journal_code: importLoanForm.journal_code,
        icne_journal_code: importLoanForm.icne_journal_code,
        ...(customSchedule ? { custom_schedule: customSchedule } : {}),
      }
      let targetId: number | undefined
      if (importLoanTarget === 'UPDATE' && selectedLoan) {
        const updated = await api.updateLoan(company.id, selectedLoan.id, payload)
        targetId = updated?.id || selectedLoan.id
        notifyOk(
          `Contrat « ${importLoanForm.name} » mis à jour depuis ${importLoanParsed.source_format}${
            customSchedule ? ` (${customSchedule.length} échéances exactes)` : ''
          } ✓`
        )
      } else {
        const created = await api.createLoan(company.id, payload)
        targetId = created?.id
        notifyOk(
          `Emprunt « ${importLoanForm.name} » importé depuis ${importLoanParsed.source_format}${
            customSchedule ? ` (${customSchedule.length} échéances exactes)` : ''
          } ✓`
        )
      }
      setShowImportLoan(false)
      setImportLoanParsed(null)
      load(targetId, undefined)
    } catch (err) {
      notifyErr(err)
    } finally {
      setImportLoanSaving(false)
    }
  }

  const handleResetLoanSchedule = async (loanId: number, name: string) => {
    try {
      await api.updateLoan(company.id, loanId, { clear_custom_schedule: true })
      notifyOk(`Échéancier de « ${name} » recalculé théoriquement ✓`)
      load(loanId, undefined)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleParseCbFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setImportCbParsing(true)
    setErrMsg('')
    try {
      const res = await api.parseLeasingFile(company.id, file, fy.id)
      setImportCbParsed(res)
      setKeepCbSchedule(Boolean(res?.schedule_detected))
      setImportCbTarget('NEW')
      const c = res?.contract || {}
      setImportCbForm({
        name: c.name || 'Contrat crédit-bail importé',
        lessor: c.lessor || 'Crédit-Bailleur',
        contract_type: c.contract_type || 'MOBILIER',
        asset_original_value: String(c.asset_original_value ?? 0),
        start_date: c.start_date || `${fy.millesime}-01-01`,
        duration_months: String(c.duration_months ?? 48),
        monthly_rent_ht: String(c.monthly_rent_ht ?? 0),
        residual_purchase_option: String(c.residual_purchase_option ?? 0),
        deposit_amount: String(c.deposit_amount ?? 0),
        account_num: c.account_num || '612200',
        account_tva: c.account_tva || '445660',
        account_counterparty: c.account_counterparty || '401000',
        account_deposit: c.account_deposit || '275000',
        account_option_asset: c.account_option_asset || '218200',
        tva_rate: String(c.tva_rate ?? 20),
        journal_code: c.journal_code || 'AC',
      })
    } catch (err) {
      notifyErr(err)
    } finally {
      setImportCbParsing(false)
    }
  }

  const handleCommitCbImport = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!importCbParsed) return
    setImportCbSaving(true)
    try {
      const customSchedule =
        keepCbSchedule && Array.isArray(importCbParsed.schedule_rows) && importCbParsed.schedule_rows.length > 0
          ? importCbParsed.schedule_rows
          : undefined
      const payload = {
        name: importCbForm.name,
        lessor: importCbForm.lessor,
        contract_type: importCbForm.contract_type,
        asset_original_value: parseFloat(importCbForm.asset_original_value) || 0,
        start_date: importCbForm.start_date,
        duration_months: parseInt(importCbForm.duration_months, 10) || 1,
        monthly_rent_ht: parseFloat(importCbForm.monthly_rent_ht) || 0,
        residual_purchase_option: parseFloat(importCbForm.residual_purchase_option) || 0,
        deposit_amount: parseFloat(importCbForm.deposit_amount) || 0,
        account_num: importCbForm.account_num,
        account_tva: importCbForm.account_tva,
        account_counterparty: importCbForm.account_counterparty,
        account_deposit: importCbForm.account_deposit,
        account_option_asset: importCbForm.account_option_asset,
        tva_rate: parseFloat(importCbForm.tva_rate) || 0,
        journal_code: importCbForm.journal_code,
        is_active: true,
        ...(customSchedule ? { custom_schedule: customSchedule } : {}),
      }
      let targetId: number | undefined
      if (importCbTarget === 'UPDATE' && selectedCb) {
        const updated = await api.updateLeasing(company.id, selectedCb.id, payload, fy.id)
        targetId = updated?.id || selectedCb.id
        notifyOk(
          `Contrat CB « ${importCbForm.name} » mis à jour depuis ${importCbParsed.source_format}${
            customSchedule ? ` (${customSchedule.length} loyers exacts)` : ''
          } ✓`
        )
      } else {
        const created = await api.createLeasing(company.id, payload)
        targetId = created?.id
        notifyOk(
          `Contrat CB « ${importCbForm.name} » importé depuis ${importCbParsed.source_format}${
            customSchedule ? ` (${customSchedule.length} loyers exacts)` : ''
          } ✓`
        )
      }
      setShowImportCb(false)
      setImportCbParsed(null)
      load(undefined, targetId)
    } catch (err) {
      notifyErr(err)
    } finally {
      setImportCbSaving(false)
    }
  }

  const handleResetCbSchedule = async (contractId: number, name: string) => {
    try {
      await api.updateLeasing(company.id, contractId, { clear_custom_schedule: true }, fy.id)
      notifyOk(`Échéancier de « ${name} » recalculé théoriquement ✓`)
      load(undefined, contractId)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleApplyLoanSuggestion = async (s: any) => {
    try {
      const res = await api.applyFecPostImportSuggestions(company.id, { loans: [s] })
      notifyOk(`Emprunt « ${s.name} » (${s.account_loan}) créé depuis le FEC (${res.loans_created}) ✓`)
      load()
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleApplyLeasingSuggestion = async (s: any) => {
    try {
      const res = await api.applyFecPostImportSuggestions(company.id, { leasings: [s] })
      notifyOk(`Crédit-bail « ${s.name} » (${s.account_num}) créé depuis le FEC (${res.leasings_created}) ✓`)
      load()
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleBookInstallment = async (loanId: number, inst: number) => {
    try {
      const res = await api.bookLoanInstallment(company.id, loanId, fy.id, inst)
      notifyOk(
        `Échéance #${inst} comptabilisée en journal ${res.journal_code || 'BQ'} (${res.ecriture_num} — ${fmtEur(res.total_payment)}) ✓`
      )
      load(loanId, undefined)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleIcne = async (loanId: number) => {
    try {
      const res = await api.bookLoanIcne(company.id, loanId, fy.id)
      notifyOk(
        `OD d'ICNE (${res.account_icne || '168840'}) générée en ${res.journal_code || 'OD'} : ${res.ecriture_num} (${fmtEur(res.icne)}) ✓`
      )
      load(loanId, undefined)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleBookLeasingRent = async (contractId: number, inst: number) => {
    try {
      const res = await api.bookLeasingRent(company.id, contractId, fy.id, inst)
      notifyOk(
        `Loyer CB #${inst} comptabilisé en journal ${res.journal_code || 'AC'} (${res.ecriture_num} — TTC ${fmtEur(res.rent_ttc)}) ✓`
      )
      load(undefined, contractId)
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleAddBudget = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.addBudget(company.id, {
        fiscal_year_id: fy.id,
        account_num: newBudgetAcc,
        label: newBudgetLbl,
        analytic_tag: 'GLOBAL',
        annual_budget: parseFloat(newBudgetAmt) || 0,
      })
      notifyOk(`Ligne budgétaire ${newBudgetAcc} ajoutée ✓`)
      load()
    } catch (err) {
      notifyErr(err)
    }
  }

  const handleAddAlloc = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.addAnalyticAlloc(company.id, {
        fiscal_year_id: fy.id,
        axis_name: allocAxis,
        tag_code: allocTag,
        account_num: allocAcc,
        amount: parseFloat(allocAmt) || 0,
      })
      notifyOk(`Ventilation analytique ${allocAxis} / ${allocTag} (${fmtEur(parseFloat(allocAmt) || 0)}) enregistrée ✓`)
      load()
    } catch (err) {
      notifyErr(err)
    }
  }

  const filteredLoanSchedule = useMemo(() => {
    const rows = selectedLoan?.schedule || []
    if (loanScheduleFilter === 'FY') {
      const prefix = `${fy.millesime}-`
      const inFy = rows.filter((r: any) => String(r.month).startsWith(prefix))
      return inFy.length > 0 ? inFy : rows.slice(0, 12)
    }
    if (loanScheduleFilter === 'FIRST12') return rows.slice(0, 12)
    return rows
  }, [selectedLoan, loanScheduleFilter, fy.millesime])

  const filteredCbSchedule = useMemo(() => {
    const rows = selectedCb?.schedule || []
    if (cbScheduleFilter === 'FY') {
      const prefix = `${fy.millesime}-`
      const inFy = rows.filter((r: any) => String(r.month).startsWith(prefix))
      return inFy.length > 0 ? inFy : rows.slice(0, 12)
    }
    if (cbScheduleFilter === 'FIRST12') return rows.slice(0, 12)
    return rows
  }, [selectedCb, cbScheduleFilter, fy.millesime])

  if (!loans || !ana) return <div className="p-6 text-sm text-[#5c7361]">Chargement des emprunts & analytique...</div>

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-end gap-4">
        <div className="inline-flex p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
          <button
            onClick={() => setTab('EMPRUNTS')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              tab === 'EMPRUNTS' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            Emprunts &amp; ICNE ({loans.loans.length})
          </button>
          <button
            onClick={() => setTab('CREDIT_BAIL')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              tab === 'CREDIT_BAIL' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            Crédit-Bail (612) ({leasings?.contracts?.length || 0})
          </button>
          <button
            onClick={() => setTab('ANALYTIQUE')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              tab === 'ANALYTIQUE' ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs' : 'text-[#5c7361]'
            }`}
          >
            Analytique &amp; Budgets
          </button>
        </div>
      </div>

      {msg && (
        <div className="p-3.5 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 text-xs font-semibold text-pistache-900 dark:text-pistache-200 flex items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0" />
            {msg}
          </span>
          <button type="button" onClick={() => setMsg('')} className="p-0.5 hover:opacity-70 cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {errMsg && (
        <div className="p-3.5 rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-800 text-xs font-semibold text-red-700 dark:text-red-300 flex items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            {errMsg}
          </span>
          <button type="button" onClick={() => setErrMsg('')} className="p-0.5 hover:opacity-70 cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {tab === 'EMPRUNTS' ? (
        <div className="space-y-4">
          {/* KPIs réels strictement limités au contrat affiché et à son propre compte */}
          {selectedLoan && (() => {
            const crdVal = Number(selectedLoan.crd_fin_exercice ?? 0)
            const comptaAcc = selectedLoan.account_loan || '164000'
            const comptaVal = Number(selectedLoan.solde_comptable_compte ?? 0)
            const ecartVal = Number(selectedLoan.ecart_compte ?? 0)
            const ecartOk = Math.abs(ecartVal) <= 0.05
            return (
              <div className="w-full lg:w-[60%] grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <div className="bg-white dark:bg-forest-900 rounded-xl border border-[#e6ece0] dark:border-forest-800 px-3 py-2.5">
                  <div className="text-[10px] font-medium text-[#5c7361] truncate">
                    CRD fin {fy.millesime} ({selectedLoan.name})
                  </div>
                  <div className="num text-sm font-bold text-[#14291a] dark:text-white mt-0.5">{fmtEur(crdVal)}</div>
                </div>

                <div className="bg-white dark:bg-forest-900 rounded-xl border border-[#e6ece0] dark:border-forest-800 px-3 py-2.5">
                  <div className="text-[10px] font-medium text-[#5c7361] truncate">
                    Solde Compta ({comptaAcc})
                  </div>
                  <div className="num text-sm font-bold text-pistache-700 dark:text-pistache-400 mt-0.5">
                    {fmtEur(comptaVal)}
                  </div>
                </div>

                <div className="bg-white dark:bg-forest-900 rounded-xl border border-[#e6ece0] dark:border-forest-800 px-3 py-2.5">
                  <div className="text-[10px] font-medium text-[#5c7361] truncate">
                    Écart rapprochement ({comptaAcc})
                  </div>
                  <div className={`num text-sm font-bold mt-0.5 ${ecartOk ? 'text-pistache-700 dark:text-pistache-400' : 'text-amber-700 dark:text-amber-400'}`}>
                    {fmtEur(ecartVal)}
                  </div>
                  <div className="text-[10px] text-[#5c7361] num mt-0.5">
                    {selectedLoan.booked_installments_count || 0} échéance(s) comptabilisée(s)
                  </div>
                </div>
              </div>
            )
          })()}

          {fecSug.loans?.length > 0 && (
            <div className="bg-pistache-50/70 dark:bg-pistache-500/10 rounded-2xl border border-pistache-300 dark:border-pistache-700 p-4 space-y-2.5 text-xs">
              <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-pistache-700" />
                {fecSug.loans.length} sous-compte(s) d'emprunt 164* détecté(s) dans le FEC sans fiche
              </div>
              <div className="space-y-1.5">
                {fecSug.loans.map((s: any) => (
                  <div key={s.key} className="p-2.5 rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <strong className="num text-pistache-800 dark:text-pistache-300">{s.account_loan}</strong> • {s.name} — CRD compta :{' '}
                      <strong className="num">{fmtEur(s.crd_comptable)}</strong>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleApplyLoanSuggestion(s)}
                      className="px-3 py-1 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white text-[11px] font-semibold cursor-pointer"
                    >
                      Créer la fiche emprunt en 1 clic
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Barre de sélection du contrat unique + bouton Nouveau */}
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3 flex-1 min-w-[260px]">
              <label className="text-xs font-bold text-[#14291a] dark:text-white shrink-0">
                Contrat sélectionné ({loans.loans.length}) :
              </label>
              {loans.loans.length > 0 ? (
                <select
                  aria-label="Sélectionner un emprunt à afficher"
                  value={selectedLoan?.id ?? ''}
                  onChange={(e) => {
                    setSelectedLoanId(Number(e.target.value))
                    setLoanEditMode('NONE')
                  }}
                  className="flex-1 min-w-[240px] max-w-xl px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs font-semibold"
                >
                  {loans.loans.map((l: any) => (
                    <option key={l.id} value={l.id}>
                      {l.name} — {l.lender} ({l.account_loan || '164000'}) • {fmtEur(l.principal)}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="text-xs text-[#5c7361]">Aucun emprunt enregistré sur ce dossier.</span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  setShowImportLoan((v) => !v)
                  setShowCreateLoan(false)
                }}
                className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border text-xs font-semibold cursor-pointer ${
                  showImportLoan
                    ? 'bg-pistache-100 dark:bg-pistache-500/20 border-pistache-500 text-pistache-900 dark:text-pistache-200'
                    : 'border-[#dce6d2] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[#14291a] dark:text-white hover:bg-pistache-50'
                }`}
              >
                <Upload className="w-3.5 h-3.5 text-pistache-700" />
                Importer Excel / PDF
              </button>
              <button
                type="button"
                onClick={() => {
                  setShowCreateLoan((v) => !v)
                  setShowImportLoan(false)
                }}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold hover:opacity-95 cursor-pointer"
              >
                {showCreateLoan ? <X className="w-3.5 h-3.5" /> : <Plus className="w-3.5 h-3.5" />}
                {showCreateLoan ? 'Fermer le formulaire' : 'Nouvel emprunt'}
              </button>
            </div>
          </div>

          {/* Panneau d'importation Excel / CSV / PDF — Emprunt */}
          {showImportLoan && (
            <div className="bg-white dark:bg-forest-900 rounded-2xl border-2 border-pistache-400/60 dark:border-pistache-600/50 p-5 space-y-4 text-xs shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="font-bold text-sm text-[#14291a] dark:text-white flex items-center gap-2">
                    <Upload className="w-4 h-4 text-pistache-700" />
                    Importer un contrat ou tableau d’amortissement d’emprunt (Excel / CSV / PDF)
                  </h3>
                  <p className="text-[11px] text-[#5c7361] mt-0.5">
                    Les échéances exactes (différé d’amortissement, assurance, arrondis bancaires) sont extraites automatiquement et conservées.
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <a
                    href={api.getLoanImportTemplateUrl(company.id)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[11px] font-semibold hover:bg-pistache-50"
                  >
                    <Download className="w-3.5 h-3.5 text-pistache-700" />
                    Modèle Excel (.xlsx)
                  </a>
                  <button type="button" onClick={() => setShowImportLoan(false)} className="p-1 text-slate-400 hover:text-slate-600 cursor-pointer">
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>

              <div className="p-4 rounded-xl border border-dashed border-pistache-400 dark:border-pistache-700 bg-[#f6f9f2]/70 dark:bg-forest-800/40 flex flex-wrap items-center justify-between gap-3">
                <div className="text-[11px] text-[#445949] dark:text-slate-300">
                  Formats acceptés : <strong>.xlsx</strong>, <strong>.csv</strong>, <strong>.pdf</strong> (natif ou scanné Apple Vision) et images (<strong>.png</strong>, <strong>.jpg</strong>).
                </div>
                <label className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold cursor-pointer hover:opacity-90">
                  {importLoanParsing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
                  {importLoanParsing ? 'Analyse en cours...' : importLoanParsed ? 'Choisir un autre fichier' : 'Sélectionner un fichier'}
                  <input type="file" accept=".xlsx,.xlsm,.csv,.txt,.pdf,.png,.jpg,.jpeg" onChange={handleParseLoanFile} className="hidden" />
                </label>
              </div>

              {importLoanParsed && (
                <form onSubmit={handleCommitLoanImport} className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-xl bg-[#f6f9f2] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-900 font-bold text-[10px]">
                        {importLoanParsed.source_format}
                      </span>
                      <span className="font-semibold text-[#14291a] dark:text-white">{importLoanParsed.filename}</span>
                      <span className="num text-[11px] text-[#5c7361]">
                        • <strong>{importLoanParsed.rows_count}</strong> échéance(s) extraite(s)
                      </span>
                    </div>

                    {selectedLoan && (
                      <div className="inline-flex p-0.5 rounded-lg bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 text-[11px]">
                        <button
                          type="button"
                          onClick={() => setImportLoanTarget('NEW')}
                          className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                            importLoanTarget === 'NEW' ? 'bg-pistache-600 text-white' : 'text-[#5c7361]'
                          }`}
                        >
                          Créer un nouveau contrat
                        </button>
                        <button
                          type="button"
                          onClick={() => setImportLoanTarget('UPDATE')}
                          className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                            importLoanTarget === 'UPDATE' ? 'bg-pistache-600 text-white' : 'text-[#5c7361]'
                          }`}
                        >
                          Remplacer l’échéancier de « {selectedLoan.name} »
                        </button>
                      </div>
                    )}
                  </div>

                  {importLoanParsed.warnings?.length > 0 && (
                    <div className="p-2.5 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 text-amber-800 dark:text-amber-200 text-[11px] space-y-0.5">
                      {importLoanParsed.warnings.map((w: string, idx: number) => (
                        <div key={idx}>• {w}</div>
                      ))}
                    </div>
                  )}

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                    <div className="lg:col-span-2">
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Nom de l'emprunt</label>
                      <input required value={importLoanForm.name} onChange={(e) => setImportLoanForm({ ...importLoanForm, name: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Banque</label>
                      <input required value={importLoanForm.lender} onChange={(e) => setImportLoanForm({ ...importLoanForm, lender: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Capital (€)</label>
                      <input required type="number" step="0.01" value={importLoanForm.principal} onChange={(e) => setImportLoanForm({ ...importLoanForm, principal: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Taux annuel (%)</label>
                      <input required type="number" step="0.001" value={importLoanForm.annual_rate} onChange={(e) => setImportLoanForm({ ...importLoanForm, annual_rate: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Durée (mois)</label>
                      <input required type="number" value={importLoanForm.duration_months} onChange={(e) => setImportLoanForm({ ...importLoanForm, duration_months: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date 1re échéance</label>
                      <input required type="date" value={importLoanForm.start_date} onChange={(e) => setImportLoanForm({ ...importLoanForm, start_date: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Assurance mensuelle (€)</label>
                      <input type="number" step="0.01" value={importLoanForm.monthly_insurance} onChange={(e) => setImportLoanForm({ ...importLoanForm, monthly_insurance: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 p-3 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#dce6d2] dark:border-forest-700">
                    <AccountPicker label="Compte Emprunt (164*)" value={importLoanForm.account_loan} onChange={(v) => setImportLoanForm({ ...importLoanForm, account_loan: v })} accounts={accounts} preferredPrefixes={['164', '16']} />
                    <AccountPicker label="Compte Intérêts (661*)" value={importLoanForm.account_interest} onChange={(v) => setImportLoanForm({ ...importLoanForm, account_interest: v })} accounts={accounts} preferredPrefixes={['661', '66']} />
                    <AccountPicker label="Compte Assurance (616*)" value={importLoanForm.account_insurance} onChange={(v) => setImportLoanForm({ ...importLoanForm, account_insurance: v })} accounts={accounts} preferredPrefixes={['616', '62']} />
                    <AccountPicker label="Compte Banque (512*)" value={importLoanForm.account_bank} onChange={(v) => setImportLoanForm({ ...importLoanForm, account_bank: v })} accounts={accounts} preferredPrefixes={['512', '51']} />
                    <AccountPicker label="Compte ICNE (1688*)" value={importLoanForm.account_icne} onChange={(v) => setImportLoanForm({ ...importLoanForm, account_icne: v })} accounts={accounts} preferredPrefixes={['168', '164']} />
                    <JournalPicker label="Journal Échéances" value={importLoanForm.journal_code} onChange={(v) => setImportLoanForm({ ...importLoanForm, journal_code: v })} journals={journals} />
                    <JournalPicker label="Journal OD ICNE" value={importLoanForm.icne_journal_code} onChange={(v) => setImportLoanForm({ ...importLoanForm, icne_journal_code: v })} journals={journals} />
                  </div>

                  {importLoanParsed.schedule_rows?.length > 0 && (
                    <div className="space-y-2">
                      <label className="inline-flex items-center gap-2 font-semibold cursor-pointer text-[#14291a] dark:text-white">
                        <input
                          type="checkbox"
                          checked={keepLoanSchedule}
                          onChange={(e) => setKeepLoanSchedule(e.target.checked)}
                          className="accent-pistache-600"
                        />
                        Conserver l’échéancier exact importé ({importLoanParsed.schedule_rows.length} échéances)
                      </label>

                      <div className="overflow-x-auto rounded-xl border border-[#e6ece0] dark:border-forest-800">
                        <table className="w-full text-[11px]">
                          <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                            <tr>
                              <th className="px-2.5 py-1.5 text-left">#</th>
                              <th className="px-2.5 py-1.5 text-left">Date / Mois</th>
                              <th className="px-2.5 py-1.5 text-right">Capital</th>
                              <th className="px-2.5 py-1.5 text-right">Intérêts</th>
                              <th className="px-2.5 py-1.5 text-right">Assurance</th>
                              <th className="px-2.5 py-1.5 text-right">Total</th>
                              <th className="px-2.5 py-1.5 text-right">CRD Fin</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                            {importLoanParsed.schedule_rows.slice(0, 5).map((r: any) => (
                              <tr key={r.installment}>
                                <td className="px-2.5 py-1 num font-semibold">#{r.installment}</td>
                                <td className="px-2.5 py-1 num">{r.due_date || r.month}</td>
                                <td className="px-2.5 py-1 num text-right">{fmtEur(r.principal_part)}</td>
                                <td className="px-2.5 py-1 num text-right">{fmtEur(r.interest_part)}</td>
                                <td className="px-2.5 py-1 num text-right">{fmtEur(r.insurance_part)}</td>
                                <td className="px-2.5 py-1 num text-right font-semibold">{fmtEur(r.total_payment)}</td>
                                <td className="px-2.5 py-1 num text-right">{fmtEur(r.remaining_capital)}</td>
                              </tr>
                            ))}
                            {importLoanParsed.schedule_rows.length > 5 && (
                              <tr className="bg-[#fafbf8] dark:bg-forest-950 text-[#5c7361]">
                                <td colSpan={7} className="px-2.5 py-1 text-center">
                                  … {importLoanParsed.schedule_rows.length - 5} autre(s) échéance(s) incluse(s) (dernière : #
                                  {importLoanParsed.schedule_rows[importLoanParsed.schedule_rows.length - 1].installment} le{' '}
                                  {importLoanParsed.schedule_rows[importLoanParsed.schedule_rows.length - 1].due_date ||
                                    importLoanParsed.schedule_rows[importLoanParsed.schedule_rows.length - 1].month}
                                  )
                                </td>
                              </tr>
                            )}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setShowImportLoan(false)
                        setImportLoanParsed(null)
                      }}
                      className="px-4 py-2 rounded-xl font-semibold text-[#5c7361] hover:bg-slate-100 cursor-pointer"
                    >
                      Annuler
                    </button>
                    <button
                      type="submit"
                      disabled={importLoanSaving}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer disabled:opacity-50"
                    >
                      {importLoanSaving && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      {importLoanTarget === 'UPDATE' && selectedLoan
                        ? 'Mettre à jour avec cet import'
                        : 'Importer & Enregistrer l’emprunt'}
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}

          {/* Formulaire de création d'emprunt avec paramètres de comptes */}
          {showCreateLoan && (
            <form
              onSubmit={handleCreateLoan}
              className="bg-white dark:bg-forest-900 rounded-2xl border-2 border-pistache-400/60 dark:border-pistache-600/50 p-5 space-y-4 text-xs shadow-sm"
            >
              <div className="flex items-center justify-between">
                <h3 className="font-bold text-sm text-[#14291a] dark:text-white">Créer un nouveau contrat d’emprunt</h3>
                <button type="button" onClick={() => setShowCreateLoan(false)} className="p-1 text-slate-400 hover:text-slate-600 cursor-pointer">
                  <X className="w-4 h-4" />
                </button>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                <div className="lg:col-span-2">
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Nom de l'emprunt</label>
                  <input required value={newLoanName} onChange={(e) => setNewLoanName(e.target.value)} placeholder="Ex: Prêt Équipement 2026" className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Établissement prêteur</label>
                  <input required value={newLender} onChange={(e) => setNewLender(e.target.value)} className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Capital emprunté (€)</label>
                  <input required type="number" step="0.01" value={newPrincipal} onChange={(e) => setNewPrincipal(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Taux annuel (%)</label>
                  <input required type="number" step="0.05" value={newRate} onChange={(e) => setNewRate(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Durée (mois)</label>
                  <input required type="number" value={newMonths} onChange={(e) => setNewMonths(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date 1re échéance</label>
                  <input required type="date" value={newStartDate} onChange={(e) => setNewStartDate(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Assurance mensuelle (€)</label>
                  <input type="number" step="0.01" value={newInsurance} onChange={(e) => setNewInsurance(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
              </div>

              <div className="p-3.5 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#dce6d2] dark:border-forest-700 space-y-2.5">
                <div className="text-[11px] font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                  <Settings2 className="w-3.5 h-3.5 text-pistache-700" />
                  Paramètres des comptes &amp; journaux d’imputation
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                  <AccountPicker label="Compte Emprunt (Capital)" value={newLoanAccount} onChange={setNewLoanAccount} accounts={accounts} preferredPrefixes={['164', '16']} />
                  <AccountPicker label="Compte Intérêts" value={newInterestAccount} onChange={setNewInterestAccount} accounts={accounts} preferredPrefixes={['661', '66']} />
                  <AccountPicker label="Compte Assurance" value={newInsuranceAccount} onChange={setNewInsuranceAccount} accounts={accounts} preferredPrefixes={['616', '62']} />
                  <AccountPicker label="Compte Banque (Prélèv.)" value={newBankAccount} onChange={setNewBankAccount} accounts={accounts} preferredPrefixes={['512', '51']} />
                  <AccountPicker label="Compte ICNE (Int. courus)" value={newIcneAccount} onChange={setNewIcneAccount} accounts={accounts} preferredPrefixes={['168', '164']} />
                  <JournalPicker label="Journal Échéances" value={newLoanJournal} onChange={setNewLoanJournal} journals={journals} />
                  <JournalPicker label="Journal OD ICNE" value={newIcneJournal} onChange={setNewIcneJournal} journals={journals} />
                </div>
              </div>

              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setShowCreateLoan(false)} className="px-4 py-2 rounded-xl font-semibold text-[#5c7361] hover:bg-slate-100 cursor-pointer">
                  Annuler
                </button>
                <button type="submit" className="px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer">
                  + Créer l'emprunt
                </button>
              </div>
            </form>
          )}

          {/* Vue du contrat d'emprunt sélectionné UNIQUEMENT */}
          {selectedLoan && (
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="font-bold text-base flex items-center gap-2 text-[#14291a] dark:text-white">
                      <Landmark className="w-4 h-4 text-pistache-600" /> {selectedLoan.name} ({selectedLoan.lender})
                    </h2>
                    {selectedLoan.schedule_source === 'IMPORTED' && (
                      <>
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-pistache-100 text-pistache-900">
                          Échéancier importé (exact)
                        </span>
                        <button
                          type="button"
                          onClick={() => handleResetLoanSchedule(selectedLoan.id, selectedLoan.name)}
                          className="inline-flex items-center gap-1 text-[10px] font-semibold text-[#5c7361] hover:text-[#14291a] cursor-pointer"
                          title="Revenir au calcul théorique mensuel"
                        >
                          <RotateCcw className="w-3 h-3" />
                          Recalculer théoriquement
                        </button>
                      </>
                    )}
                  </div>
                  <p className="text-xs text-[#5c7361] mt-0.5">
                    Capital : <strong className="num">{fmtEur(selectedLoan.principal)}</strong> • Taux : <strong className="num">{selectedLoan.annual_rate}%</strong> •{' '}
                    <strong className="num">{selectedLoan.duration_months}</strong> mois (début <span className="num">{selectedLoan.start_date}</span>) • Mensualité hors ass. :{' '}
                    <strong className="num">{fmtEur(selectedLoan.monthly_payment_excl_ins)}</strong> • Assurance :{' '}
                    <strong className="num">{fmtEur(selectedLoan.monthly_insurance)}</strong>/m
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setLoanEditMode((m) => (m === 'EDIT' ? 'NONE' : 'EDIT'))}
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer ${
                      loanEditMode === 'EDIT'
                        ? 'bg-[#14291a] text-white border-[#14291a]'
                        : 'border-[#dce6d2] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[#14291a] dark:text-white hover:bg-pistache-50'
                    }`}
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    Modifier
                  </button>
                  <button
                    type="button"
                    onClick={() => setLoanEditMode((m) => (m === 'ACCOUNTS' ? 'NONE' : 'ACCOUNTS'))}
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer ${
                      loanEditMode === 'ACCOUNTS'
                        ? 'bg-[#14291a] text-white border-[#14291a]'
                        : 'border-[#dce6d2] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[#14291a] dark:text-white hover:bg-pistache-50'
                    }`}
                  >
                    <Settings2 className="w-3.5 h-3.5 text-pistache-700" />
                    Paramètres des comptes
                  </button>
                  <button
                    type="button"
                    onClick={() => handleIcne(selectedLoan.id)}
                    className="px-3.5 py-1.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white text-xs font-semibold cursor-pointer"
                  >
                    Passer OD ICNE {selectedLoan.account_icne || '168840'} ({fmtEur(selectedLoan.icne_estimated)})
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDeleteLoan(selectedLoan.id, selectedLoan.name)}
                    className="p-2 rounded-xl border border-red-200 dark:border-red-900/50 text-red-600 hover:bg-red-50 cursor-pointer"
                    title="Supprimer cet emprunt"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              {/* Bandeau des comptes configurés */}
              <div className="flex flex-wrap gap-1.5 text-[11px]">
                {[
                  ['Capital', selectedLoan.account_loan || '164000'],
                  ['Intérêts', selectedLoan.account_interest || '661100'],
                  ['Assurance', selectedLoan.account_insurance || '616000'],
                  ['Banque', selectedLoan.account_bank || '512000'],
                  ['ICNE', selectedLoan.account_icne || '168840'],
                  ['Journaux', `${selectedLoan.journal_code || 'BQ'} / ${selectedLoan.icne_journal_code || 'OD'}`],
                ].map(([lbl, val]) => (
                  <span
                    key={lbl}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#f6f9f2] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700"
                  >
                    <span className="text-[#5c7361]">{lbl} :</span>
                    <strong className="num text-[#14291a] dark:text-pistache-300">{val}</strong>
                  </span>
                ))}
              </div>

              {/* Panneau Modification Complète Emprunt */}
              {loanEditMode === 'EDIT' && (
                <form
                  onSubmit={handleSaveLoanEdit}
                  className="p-4 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-pistache-300 dark:border-pistache-700 space-y-3 text-xs"
                >
                  <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                    <Pencil className="w-3.5 h-3.5 text-pistache-700" />
                    Modifier l’emprunt &amp; ses comptes
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                    <div className="lg:col-span-2">
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Nom de l'emprunt</label>
                      <input required value={editLoanForm.name} onChange={(e) => setEditLoanForm({ ...editLoanForm, name: e.target.value })} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Banque</label>
                      <input required value={editLoanForm.lender} onChange={(e) => setEditLoanForm({ ...editLoanForm, lender: e.target.value })} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Capital (€)</label>
                      <input required type="number" step="0.01" value={editLoanForm.principal} onChange={(e) => setEditLoanForm({ ...editLoanForm, principal: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Taux annuel (%)</label>
                      <input required type="number" step="0.05" value={editLoanForm.annual_rate} onChange={(e) => setEditLoanForm({ ...editLoanForm, annual_rate: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Durée (mois)</label>
                      <input required type="number" value={editLoanForm.duration_months} onChange={(e) => setEditLoanForm({ ...editLoanForm, duration_months: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date 1re échéance</label>
                      <input required type="date" value={editLoanForm.start_date} onChange={(e) => setEditLoanForm({ ...editLoanForm, start_date: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Assurance mensuelle (€)</label>
                      <input type="number" step="0.01" value={editLoanForm.monthly_insurance} onChange={(e) => setEditLoanForm({ ...editLoanForm, monthly_insurance: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                    <AccountPicker label="Compte Emprunt (164*)" value={editLoanForm.account_loan} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_loan: v })} accounts={accounts} preferredPrefixes={['164', '16']} />
                    <AccountPicker label="Compte Intérêts (661*)" value={editLoanForm.account_interest} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_interest: v })} accounts={accounts} preferredPrefixes={['661', '66']} />
                    <AccountPicker label="Compte Assurance (616*)" value={editLoanForm.account_insurance} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_insurance: v })} accounts={accounts} preferredPrefixes={['616', '62']} />
                    <AccountPicker label="Compte Banque (512*)" value={editLoanForm.account_bank} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_bank: v })} accounts={accounts} preferredPrefixes={['512', '51']} />
                    <AccountPicker label="Compte ICNE (1688*)" value={editLoanForm.account_icne} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_icne: v })} accounts={accounts} preferredPrefixes={['168', '164']} />
                    <JournalPicker label="Journal Échéances" value={editLoanForm.journal_code} onChange={(v) => setEditLoanForm({ ...editLoanForm, journal_code: v })} journals={journals} />
                    <JournalPicker label="Journal OD ICNE" value={editLoanForm.icne_journal_code} onChange={(v) => setEditLoanForm({ ...editLoanForm, icne_journal_code: v })} journals={journals} />
                  </div>
                  <div className="flex justify-end gap-2">
                    <button type="button" onClick={() => setLoanEditMode('NONE')} className="px-3.5 py-1.5 rounded-xl font-semibold text-[#5c7361] hover:bg-white cursor-pointer">
                      Annuler
                    </button>
                    <button type="submit" className="px-4 py-1.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer">
                      Enregistrer les modifications
                    </button>
                  </div>
                </form>
              )}

              {/* Panneau Paramètres des comptes Emprunt */}
              {loanEditMode === 'ACCOUNTS' && (
                <form
                  onSubmit={handleSaveLoanAccounts}
                  className="p-4 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-pistache-300 dark:border-pistache-700 space-y-3 text-xs"
                >
                  <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                    <Settings2 className="w-3.5 h-3.5 text-pistache-700" />
                    Paramètres des comptes et journaux — {selectedLoan.name}
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                    <AccountPicker label="Compte Emprunt (Capital)" value={editLoanForm.account_loan} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_loan: v })} accounts={accounts} preferredPrefixes={['164', '16']} />
                    <AccountPicker label="Compte Intérêts" value={editLoanForm.account_interest} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_interest: v })} accounts={accounts} preferredPrefixes={['661', '66']} />
                    <AccountPicker label="Compte Assurance" value={editLoanForm.account_insurance} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_insurance: v })} accounts={accounts} preferredPrefixes={['616', '62']} />
                    <AccountPicker label="Compte Banque (Prélèv.)" value={editLoanForm.account_bank} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_bank: v })} accounts={accounts} preferredPrefixes={['512', '51']} />
                    <AccountPicker label="Compte ICNE (Clôture)" value={editLoanForm.account_icne} onChange={(v) => setEditLoanForm({ ...editLoanForm, account_icne: v })} accounts={accounts} preferredPrefixes={['168', '164']} />
                    <JournalPicker label="Journal Échéances" value={editLoanForm.journal_code} onChange={(v) => setEditLoanForm({ ...editLoanForm, journal_code: v })} journals={journals} />
                    <JournalPicker label="Journal OD ICNE" value={editLoanForm.icne_journal_code} onChange={(v) => setEditLoanForm({ ...editLoanForm, icne_journal_code: v })} journals={journals} />
                  </div>
                  <div className="flex justify-end gap-2">
                    <button type="button" onClick={() => setLoanEditMode('NONE')} className="px-3.5 py-1.5 rounded-xl font-semibold text-[#5c7361] hover:bg-white cursor-pointer">
                      Annuler
                    </button>
                    <button type="submit" className="px-4 py-1.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer">
                      Enregistrer les comptes
                    </button>
                  </div>
                </form>
              )}

              {/* Filtre d'affichage de l'échéancier */}
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <div className="text-xs font-semibold text-[#5c7361]">
                  Échéancier du contrat ({filteredLoanSchedule.length} / {selectedLoan.schedule.length} échéances affichées)
                </div>
                <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[11px]">
                  {[
                    ['FY', `Exercice ${fy.millesime}`],
                    ['FIRST12', '12 premières'],
                    ['ALL', `Toutes (${selectedLoan.schedule.length})`],
                  ].map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setLoanScheduleFilter(k as any)}
                      className={`px-2.5 py-1 rounded-lg font-semibold cursor-pointer ${
                        loanScheduleFilter === k ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-2xs' : 'text-[#5c7361]'
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                    <tr>
                      <th className="px-3 py-2 text-left">Échéance</th>
                      <th className="px-3 py-2 text-right">Capital ({selectedLoan.account_loan || '164000'})</th>
                      <th className="px-3 py-2 text-right">Intérêts ({selectedLoan.account_interest || '661100'})</th>
                      <th className="px-3 py-2 text-right">Assurance ({selectedLoan.account_insurance || '616000'})</th>
                      <th className="px-3 py-2 text-right">Total Prélevé ({selectedLoan.account_bank || '512000'})</th>
                      <th className="px-3 py-2 text-right">CRD Fin</th>
                      <th className="px-3 py-2 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {filteredLoanSchedule.map((row: any) => (
                      <tr key={row.installment}>
                        <td className="px-3 py-2 num font-semibold">#{row.installment} ({row.month})</td>
                        <td className="px-3 py-2 num text-right">{fmtEur(row.principal_part)}</td>
                        <td className="px-3 py-2 num text-right">{fmtEur(row.interest_part)}</td>
                        <td className="px-3 py-2 num text-right">{fmtEur(row.insurance_part)}</td>
                        <td className="px-3 py-2 num text-right font-semibold">{fmtEur(row.total_payment)}</td>
                        <td className="px-3 py-2 num text-right font-bold">{fmtEur(row.remaining_capital)}</td>
                        <td className="px-3 py-2 text-right">
                          {row.booked ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 text-emerald-800 dark:text-emerald-300 text-[10px] font-semibold num">
                              ✓ {row.booked_ecriture_num}
                            </span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => handleBookInstallment(selectedLoan.id, row.installment)}
                              className="px-2 py-0.5 rounded bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 text-[10px] font-semibold cursor-pointer"
                            >
                              Comptabiliser ({selectedLoan.journal_code || 'BQ'})
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      ) : tab === 'CREDIT_BAIL' ? (
        <div className="space-y-4">
          {leasings && selectedCb && (() => {
            const cbAcc = selectedCb.account_num || '612200'
            const cbTheo = Number(selectedCb.rent_fy ?? 0)
            const cbCompta = Number(selectedCb.solde_comptable_compte ?? 0)
            const cbEcart = Number(selectedCb.ecart_compte ?? 0)
            const cbHorsBilan = Number(selectedCb.total_off_balance_commitment ?? 0)
            return (
              <div className="w-full lg:w-[60%] grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <div className="bg-white dark:bg-forest-900 rounded-xl border border-[#e6ece0] dark:border-forest-800 px-3 py-2.5">
                  <div className="text-[10px] font-medium text-[#5c7361] truncate">
                    Loyers {fy.millesime} / Compta ({cbAcc})
                  </div>
                  <div className="num text-sm font-bold text-[#14291a] dark:text-white mt-0.5">
                    {fmtEur(cbTheo)} / {fmtEur(cbCompta)}
                  </div>
                </div>
                <div className="bg-white dark:bg-forest-900 rounded-xl border border-[#e6ece0] dark:border-forest-800 px-3 py-2.5">
                  <div className="text-[10px] font-medium text-[#5c7361] truncate">
                    Écart ({cbAcc})
                  </div>
                  <div className={`num text-sm font-bold mt-0.5 ${Math.abs(cbEcart) <= 0.05 ? 'text-pistache-700 dark:text-pistache-400' : 'text-amber-700 dark:text-amber-400'}`}>
                    {fmtEur(cbEcart)}
                  </div>
                  <div className="text-[10px] text-[#5c7361] num mt-0.5">
                    {selectedCb.booked_rents_count || 0} loyer(s) comptabilisé(s)
                  </div>
                </div>
                <div className="bg-white dark:bg-forest-900 rounded-xl border border-[#e6ece0] dark:border-forest-800 px-3 py-2.5">
                  <div className="text-[10px] font-medium text-[#5c7361] truncate">
                    Hors-Bilan (Note 8)
                  </div>
                  <div className="num text-sm font-bold text-pistache-700 dark:text-pistache-400 mt-0.5">
                    {fmtEur(cbHorsBilan)}
                  </div>
                </div>
              </div>
            )
          })()}

          {fecSug.leasings?.length > 0 && (
            <div className="bg-pistache-50/70 dark:bg-pistache-500/10 rounded-2xl border border-pistache-300 dark:border-pistache-700 p-4 space-y-2.5 text-xs">
              <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-pistache-700" />
                {fecSug.leasings.length} compte(s) de crédit-bail 612* détecté(s) dans le FEC sans contrat rattaché
              </div>
              <div className="space-y-1.5">
                {fecSug.leasings.map((s: any) => (
                  <div key={s.key} className="p-2.5 rounded-xl bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <strong className="num text-pistache-800 dark:text-pistache-300">{s.account_num}</strong> ({s.contract_type}) • {s.name} — Total FEC :{' '}
                      <strong className="num">{fmtEur(s.total_rent_fy)}</strong> (~{fmtEur(s.monthly_rent_ht)}/mois)
                    </div>
                    <button
                      type="button"
                      onClick={() => handleApplyLeasingSuggestion(s)}
                      className="px-3 py-1 rounded-lg bg-pistache-600 hover:bg-pistache-700 text-white text-[11px] font-semibold cursor-pointer"
                    >
                      Créer le contrat en 1 clic
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Barre de sélection du contrat unique + bouton Nouveau Contrat CB */}
          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3 flex-1 min-w-[260px]">
              <label className="text-xs font-bold text-[#14291a] dark:text-white shrink-0">
                Contrat sélectionné ({leasings?.contracts?.length || 0}) :
              </label>
              {(leasings?.contracts?.length || 0) > 0 ? (
                <select
                  aria-label="Sélectionner un contrat de crédit-bail à afficher"
                  value={selectedCb?.id ?? ''}
                  onChange={(e) => {
                    setSelectedCbId(Number(e.target.value))
                    setCbEditMode('NONE')
                  }}
                  className="flex-1 min-w-[240px] max-w-xl px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs font-semibold"
                >
                  {(leasings?.contracts || []).map((c: any) => (
                    <option key={c.id} value={c.id}>
                      {c.name} — {c.lessor} ({c.account_num}) • {fmtEur(c.monthly_rent_ht)} HT/mois
                    </option>
                  ))}
                </select>
              ) : (
                <span className="text-xs text-[#5c7361]">Aucun contrat de crédit-bail enregistré sur ce dossier.</span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  setShowImportCb((v) => !v)
                  setShowCreateCb(false)
                }}
                className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border text-xs font-semibold cursor-pointer ${
                  showImportCb
                    ? 'bg-pistache-100 dark:bg-pistache-500/20 border-pistache-500 text-pistache-900 dark:text-pistache-200'
                    : 'border-[#dce6d2] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[#14291a] dark:text-white hover:bg-pistache-50'
                }`}
              >
                <Upload className="w-3.5 h-3.5 text-pistache-700" />
                Importer Excel / PDF
              </button>
              <button
                type="button"
                onClick={() => {
                  setShowCreateCb((v) => !v)
                  setShowImportCb(false)
                }}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold hover:opacity-95 cursor-pointer"
              >
                {showCreateCb ? <X className="w-3.5 h-3.5" /> : <Plus className="w-3.5 h-3.5" />}
                {showCreateCb ? 'Fermer le formulaire' : 'Nouveau contrat CB'}
              </button>
            </div>
          </div>

          {/* Panneau d'importation Excel / CSV / PDF — Crédit-Bail */}
          {showImportCb && (
            <div className="bg-white dark:bg-forest-900 rounded-2xl border-2 border-pistache-400/60 dark:border-pistache-600/50 p-5 space-y-4 text-xs shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="font-bold text-sm text-[#14291a] dark:text-white flex items-center gap-2">
                    <Upload className="w-4 h-4 text-pistache-700" />
                    Importer un contrat ou échéancier de crédit-bail (Excel / CSV / PDF)
                  </h3>
                  <p className="text-[11px] text-[#5c7361] mt-0.5">
                    Les loyers exacts (1er loyer majoré, TVA, hors-bilan Note 8) sont extraits et conservés.
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <a
                    href={api.getLeasingImportTemplateUrl(company.id)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[11px] font-semibold hover:bg-pistache-50"
                  >
                    <Download className="w-3.5 h-3.5 text-pistache-700" />
                    Modèle Excel (.xlsx)
                  </a>
                  <button type="button" onClick={() => setShowImportCb(false)} className="p-1 text-slate-400 hover:text-slate-600 cursor-pointer">
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>

              <div className="p-4 rounded-xl border border-dashed border-pistache-400 dark:border-pistache-700 bg-[#f6f9f2]/70 dark:bg-forest-800/40 flex flex-wrap items-center justify-between gap-3">
                <div className="text-[11px] text-[#445949] dark:text-slate-300">
                  Formats acceptés : <strong>.xlsx</strong>, <strong>.csv</strong>, <strong>.pdf</strong> (natif ou scanné Apple Vision) et images (<strong>.png</strong>, <strong>.jpg</strong>).
                </div>
                <label className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 text-xs font-bold cursor-pointer hover:opacity-90">
                  {importCbParsing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
                  {importCbParsing ? 'Analyse en cours...' : importCbParsed ? 'Choisir un autre fichier' : 'Sélectionner un fichier'}
                  <input type="file" accept=".xlsx,.xlsm,.csv,.txt,.pdf,.png,.jpg,.jpeg" onChange={handleParseCbFile} className="hidden" />
                </label>
              </div>

              {importCbParsed && (
                <form onSubmit={handleCommitCbImport} className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-xl bg-[#f6f9f2] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="px-2 py-0.5 rounded-full bg-pistache-100 text-pistache-900 font-bold text-[10px]">
                        {importCbParsed.source_format}
                      </span>
                      <span className="font-semibold text-[#14291a] dark:text-white">{importCbParsed.filename}</span>
                      <span className="num text-[11px] text-[#5c7361]">
                        • <strong>{importCbParsed.rows_count}</strong> loyer(s) extrait(s)
                      </span>
                    </div>

                    {selectedCb && (
                      <div className="inline-flex p-0.5 rounded-lg bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 text-[11px]">
                        <button
                          type="button"
                          onClick={() => setImportCbTarget('NEW')}
                          className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                            importCbTarget === 'NEW' ? 'bg-pistache-600 text-white' : 'text-[#5c7361]'
                          }`}
                        >
                          Créer un nouveau contrat
                        </button>
                        <button
                          type="button"
                          onClick={() => setImportCbTarget('UPDATE')}
                          className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer ${
                            importCbTarget === 'UPDATE' ? 'bg-pistache-600 text-white' : 'text-[#5c7361]'
                          }`}
                        >
                          Remplacer l’échéancier de « {selectedCb.name} »
                        </button>
                      </div>
                    )}
                  </div>

                  {importCbParsed.warnings?.length > 0 && (
                    <div className="p-2.5 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 text-amber-800 dark:text-amber-200 text-[11px] space-y-0.5">
                      {importCbParsed.warnings.map((w: string, idx: number) => (
                        <div key={idx}>• {w}</div>
                      ))}
                    </div>
                  )}

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                    <div className="lg:col-span-2">
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Bien financé</label>
                      <input required value={importCbForm.name} onChange={(e) => setImportCbForm({ ...importCbForm, name: e.target.value })} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Bailleur</label>
                      <input required value={importCbForm.lessor} onChange={(e) => setImportCbForm({ ...importCbForm, lessor: e.target.value })} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Type</label>
                      <select
                        value={importCbForm.contract_type}
                        onChange={(e) => {
                          const t = e.target.value
                          setImportCbForm({
                            ...importCbForm,
                            contract_type: t,
                            account_num: t === 'IMMOBILIER' ? '612500' : '612200',
                          })
                        }}
                        className="w-full px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                      >
                        <option value="MOBILIER">Mobilier</option>
                        <option value="IMMOBILIER">Immobilier</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Valeur d'origine (€)</label>
                      <input required type="number" step="0.01" value={importCbForm.asset_original_value} onChange={(e) => setImportCbForm({ ...importCbForm, asset_original_value: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Loyer mensuel HT (€)</label>
                      <input required type="number" step="0.01" value={importCbForm.monthly_rent_ht} onChange={(e) => setImportCbForm({ ...importCbForm, monthly_rent_ht: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date de début</label>
                      <input required type="date" value={importCbForm.start_date} onChange={(e) => setImportCbForm({ ...importCbForm, start_date: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Durée (mois)</label>
                      <input required type="number" value={importCbForm.duration_months} onChange={(e) => setImportCbForm({ ...importCbForm, duration_months: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Option d'achat (€)</label>
                      <input type="number" step="0.01" value={importCbForm.residual_purchase_option} onChange={(e) => setImportCbForm({ ...importCbForm, residual_purchase_option: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Dépôt de garantie (€)</label>
                      <input type="number" step="0.01" value={importCbForm.deposit_amount} onChange={(e) => setImportCbForm({ ...importCbForm, deposit_amount: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 p-3 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#dce6d2] dark:border-forest-700">
                    <AccountPicker label="Compte Redevance CB (612*)" value={importCbForm.account_num} onChange={(v) => setImportCbForm({ ...importCbForm, account_num: v })} accounts={accounts} preferredPrefixes={['612', '613', '61']} />
                    <AccountPicker label="Compte TVA déductible" value={importCbForm.account_tva} onChange={(v) => setImportCbForm({ ...importCbForm, account_tva: v })} accounts={accounts} preferredPrefixes={['4456', '445']} />
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Taux de TVA (%)</label>
                      <select value={importCbForm.tva_rate} onChange={(e) => setImportCbForm({ ...importCbForm, tva_rate: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs">
                        {FRENCH_TVA_RATES.map((r) => (
                          <option key={r.value} value={String(r.value)}>
                            {r.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <AccountPicker label="Compte Bailleur / Banque" value={importCbForm.account_counterparty} onChange={(v) => setImportCbForm({ ...importCbForm, account_counterparty: v })} accounts={accounts} preferredPrefixes={['401', '512']} />
                    <AccountPicker label="Compte Dépôt de garantie" value={importCbForm.account_deposit} onChange={(v) => setImportCbForm({ ...importCbForm, account_deposit: v })} accounts={accounts} preferredPrefixes={['275', '27']} />
                    <AccountPicker label="Compte Immo (Levée option)" value={importCbForm.account_option_asset} onChange={(v) => setImportCbForm({ ...importCbForm, account_option_asset: v })} accounts={accounts} preferredPrefixes={['21', '20']} />
                    <JournalPicker label="Journal de comptabilisation" value={importCbForm.journal_code} onChange={(v) => setImportCbForm({ ...importCbForm, journal_code: v })} journals={journals} />
                  </div>

                  {importCbParsed.schedule_rows?.length > 0 && (
                    <div className="space-y-2">
                      <label className="inline-flex items-center gap-2 font-semibold cursor-pointer text-[#14291a] dark:text-white">
                        <input
                          type="checkbox"
                          checked={keepCbSchedule}
                          onChange={(e) => setKeepCbSchedule(e.target.checked)}
                          className="accent-pistache-600"
                        />
                        Conserver l’échéancier exact importé ({importCbParsed.schedule_rows.length} loyers)
                      </label>

                      <div className="overflow-x-auto rounded-xl border border-[#e6ece0] dark:border-forest-800">
                        <table className="w-full text-[11px]">
                          <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                            <tr>
                              <th className="px-2.5 py-1.5 text-left">#</th>
                              <th className="px-2.5 py-1.5 text-left">Date / Mois</th>
                              <th className="px-2.5 py-1.5 text-right">Loyer HT</th>
                              <th className="px-2.5 py-1.5 text-right">TVA</th>
                              <th className="px-2.5 py-1.5 text-right">Loyer TTC</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                            {importCbParsed.schedule_rows.slice(0, 5).map((r: any) => (
                              <tr key={r.installment}>
                                <td className="px-2.5 py-1 num font-semibold">#{r.installment}</td>
                                <td className="px-2.5 py-1 num">{r.due_date || r.month}</td>
                                <td className="px-2.5 py-1 num text-right">{fmtEur(r.rent_ht)}</td>
                                <td className="px-2.5 py-1 num text-right">{fmtEur(r.tva_amount)}</td>
                                <td className="px-2.5 py-1 num text-right font-semibold">{fmtEur(r.rent_ttc)}</td>
                              </tr>
                            ))}
                            {importCbParsed.schedule_rows.length > 5 && (
                              <tr className="bg-[#fafbf8] dark:bg-forest-950 text-[#5c7361]">
                                <td colSpan={5} className="px-2.5 py-1 text-center">
                                  … {importCbParsed.schedule_rows.length - 5} autre(s) loyer(s) inclus (dernier : #
                                  {importCbParsed.schedule_rows[importCbParsed.schedule_rows.length - 1].installment} le{' '}
                                  {importCbParsed.schedule_rows[importCbParsed.schedule_rows.length - 1].due_date ||
                                    importCbParsed.schedule_rows[importCbParsed.schedule_rows.length - 1].month}
                                  )
                                </td>
                              </tr>
                            )}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setShowImportCb(false)
                        setImportCbParsed(null)
                      }}
                      className="px-4 py-2 rounded-xl font-semibold text-[#5c7361] hover:bg-slate-100 cursor-pointer"
                    >
                      Annuler
                    </button>
                    <button
                      type="submit"
                      disabled={importCbSaving}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer disabled:opacity-50"
                    >
                      {importCbSaving && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      {importCbTarget === 'UPDATE' && selectedCb
                        ? 'Mettre à jour avec cet import'
                        : 'Importer & Enregistrer le contrat'}
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}

          {/* Formulaire de création Crédit-Bail avec paramètres de comptes */}
          {showCreateCb && (
            <form
              onSubmit={handleCreateLeasing}
              className="bg-white dark:bg-forest-900 rounded-2xl border-2 border-pistache-400/60 dark:border-pistache-600/50 p-5 space-y-4 text-xs shadow-sm"
            >
              <div className="flex items-center justify-between">
                <h3 className="font-bold text-sm text-[#14291a] dark:text-white">Créer un contrat de crédit-bail</h3>
                <button type="button" onClick={() => setShowCreateCb(false)} className="p-1 text-slate-400 hover:text-slate-600 cursor-pointer">
                  <X className="w-4 h-4" />
                </button>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                <div className="lg:col-span-2">
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Bien financé (Crédit-bail)</label>
                  <input required value={cbName} onChange={(e) => setCbName(e.target.value)} placeholder="Ex: Véhicule utilitaire Peugeot" className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Crédit-Bailleur</label>
                  <input required value={cbLessor} onChange={(e) => setCbLessor(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Type de contrat</label>
                  <select
                    value={cbType}
                    onChange={(e) => {
                      const t = e.target.value as 'MOBILIER' | 'IMMOBILIER'
                      setCbType(t)
                      setCbAccount(t === 'IMMOBILIER' ? '612500' : '612200')
                    }}
                    className="w-full px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950"
                  >
                    <option value="MOBILIER">Mobilier (6122)</option>
                    <option value="IMMOBILIER">Immobilier (6125)</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Valeur d'origine (€)</label>
                  <input required type="number" step="0.01" value={cbOrigVal} onChange={(e) => setCbOrigVal(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Loyer mensuel HT (€)</label>
                  <input required type="number" step="0.01" value={cbRent} onChange={(e) => setCbRent(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date de début</label>
                  <input required type="date" value={cbStartDate} onChange={(e) => setCbStartDate(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Durée (mois)</label>
                  <input required type="number" value={cbMonths} onChange={(e) => setCbMonths(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Option d'achat (€)</label>
                  <input required type="number" step="0.01" value={cbOption} onChange={(e) => setCbOption(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
                <div>
                  <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Dépôt de garantie (€)</label>
                  <input type="number" step="0.01" value={cbDeposit} onChange={(e) => setCbDeposit(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
                </div>
              </div>

              <div className="p-3.5 rounded-xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#dce6d2] dark:border-forest-700 space-y-2.5">
                <div className="text-[11px] font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                  <Settings2 className="w-3.5 h-3.5 text-pistache-700" />
                  Paramètres des comptes, TVA &amp; journal
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                  <AccountPicker label="Compte Redevance CB (612*)" value={cbAccount} onChange={setCbAccount} accounts={accounts} preferredPrefixes={['612', '613', '61']} />
                  <AccountPicker label="Compte TVA déductible" value={cbTvaAccount} onChange={setCbTvaAccount} accounts={accounts} preferredPrefixes={['4456', '445']} />
                  <div>
                    <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Taux de TVA (%)</label>
                    <select value={cbTvaRate} onChange={(e) => setCbTvaRate(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-xs">
                      {FRENCH_TVA_RATES.map((r) => (
                        <option key={r.value} value={String(r.value)}>
                          {r.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <AccountPicker label="Compte Bailleur / Banque" value={cbCounterpartyAccount} onChange={setCbCounterpartyAccount} accounts={accounts} preferredPrefixes={['401', '512']} />
                  <AccountPicker label="Compte Dépôt de garantie" value={cbDepositAccount} onChange={setCbDepositAccount} accounts={accounts} preferredPrefixes={['275', '27']} />
                  <AccountPicker label="Compte Immo (Levée option)" value={cbOptionAccount} onChange={setCbOptionAccount} accounts={accounts} preferredPrefixes={['21', '20']} />
                  <JournalPicker label="Journal de comptabilisation" value={cbJournal} onChange={setCbJournal} journals={journals} />
                </div>
              </div>

              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setShowCreateCb(false)} className="px-4 py-2 rounded-xl font-semibold text-[#5c7361] hover:bg-slate-100 cursor-pointer">
                  Annuler
                </button>
                <button type="submit" className="px-4 py-2 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer">
                  + Créer le contrat CB
                </button>
              </div>
            </form>
          )}

          {/* Vue du contrat de crédit-bail sélectionné UNIQUEMENT */}
          {selectedCb && (
            <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="font-bold text-base flex items-center gap-2 text-[#14291a] dark:text-white">
                      <FileText className="w-4 h-4 text-pistache-600" /> {selectedCb.name}
                    </h2>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[#eef4e7] dark:bg-forest-800 text-[#14291a] dark:text-pistache-300">
                      {selectedCb.contract_type}
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        selectedCb.is_active ? 'bg-pistache-100 text-pistache-900' : 'bg-slate-200 text-slate-700'
                      }`}
                    >
                      {selectedCb.is_active ? 'Contrat actif' : 'Clôturé / Levé'}
                    </span>
                    {selectedCb.schedule_source === 'IMPORTED' && (
                      <>
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-pistache-100 text-pistache-900">
                          Échéancier importé (exact)
                        </span>
                        <button
                          type="button"
                          onClick={() => handleResetCbSchedule(selectedCb.id, selectedCb.name)}
                          className="inline-flex items-center gap-1 text-[10px] font-semibold text-[#5c7361] hover:text-[#14291a] cursor-pointer"
                          title="Revenir au calcul théorique mensuel"
                        >
                          <RotateCcw className="w-3 h-3" />
                          Recalculer théoriquement
                        </button>
                      </>
                    )}
                  </div>
                  <p className="text-xs text-[#5c7361] mt-0.5">
                    Bailleur : <strong>{selectedCb.lessor}</strong> • Début : <strong className="num">{selectedCb.start_date}</strong> • Fin :{' '}
                    <strong className="num">{selectedCb.end_month}</strong> ({selectedCb.duration_months} mois) • Loyer HT :{' '}
                    <strong className="num">{fmtEur(selectedCb.monthly_rent_ht)}</strong>/mois
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setCbEditMode((m) => (m === 'EDIT' ? 'NONE' : 'EDIT'))}
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer ${
                      cbEditMode === 'EDIT'
                        ? 'bg-[#14291a] text-white border-[#14291a]'
                        : 'border-[#dce6d2] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[#14291a] dark:text-white hover:bg-pistache-50'
                    }`}
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    Modifier
                  </button>
                  <button
                    type="button"
                    onClick={() => setCbEditMode((m) => (m === 'ACCOUNTS' ? 'NONE' : 'ACCOUNTS'))}
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer ${
                      cbEditMode === 'ACCOUNTS'
                        ? 'bg-[#14291a] text-white border-[#14291a]'
                        : 'border-[#dce6d2] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[#14291a] dark:text-white hover:bg-pistache-50'
                    }`}
                  >
                    <Settings2 className="w-3.5 h-3.5 text-pistache-700" />
                    Paramètres des comptes
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDeleteLeasing(selectedCb.id, selectedCb.name)}
                    className="p-2 rounded-xl border border-red-200 dark:border-red-900/50 text-red-600 hover:bg-red-50 cursor-pointer"
                    title="Supprimer ce contrat"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              {/* Synthèse financière du contrat sélectionné */}
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2.5 text-xs">
                {[
                  ['Val. origine', fmtEur(selectedCb.asset_original_value)],
                  ['Loyer Exercice', fmtEur(selectedCb.rent_fy)],
                  ['Cumul payé', fmtEur(selectedCb.rents_paid_cumul)],
                  ['≤ 1 an / 1–5 ans', `${fmtEur(selectedCb.remaining_lt_1y)} / ${fmtEur(selectedCb.remaining_1_to_5y)}`],
                  ['Option achat', fmtEur(selectedCb.residual_purchase_option)],
                  ['Hors-Bilan Note 8', fmtEur(selectedCb.total_off_balance_commitment)],
                ].map(([lbl, val]) => (
                  <div key={lbl} className="p-2.5 rounded-xl bg-[#fafbf8] dark:bg-forest-950 border border-[#e6ece0] dark:border-forest-800">
                    <div className="text-[10px] text-[#5c7361]">{lbl}</div>
                    <div className="num font-bold text-[#14291a] dark:text-white mt-0.5">{val}</div>
                  </div>
                ))}
              </div>

              {/* Bandeau des comptes configurés */}
              <div className="flex flex-wrap gap-1.5 text-[11px]">
                {[
                  ['Redevance', selectedCb.account_num || '612200'],
                  ['TVA', `${selectedCb.account_tva || '445660'} (${formatTvaRate(selectedCb.tva_rate)})`],
                  ['Bailleur/Banque', selectedCb.account_counterparty || '401000'],
                  ['Dépôt', selectedCb.account_deposit || '275000'],
                  ['Immo option', selectedCb.account_option_asset || '218200'],
                  ['Journal', selectedCb.journal_code || 'AC'],
                ].map(([lbl, val]) => (
                  <span
                    key={lbl}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#f6f9f2] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700"
                  >
                    <span className="text-[#5c7361]">{lbl} :</span>
                    <strong className="num text-[#14291a] dark:text-pistache-300">{val}</strong>
                  </span>
                ))}
              </div>

              {/* Panneau Modification Complète Crédit-Bail */}
              {cbEditMode === 'EDIT' && (
                <form
                  onSubmit={handleSaveCbEdit}
                  className="p-4 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-pistache-300 dark:border-pistache-700 space-y-3 text-xs"
                >
                  <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                    <Pencil className="w-3.5 h-3.5 text-pistache-700" />
                    Modifier le contrat de crédit-bail &amp; ses comptes
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                    <div className="lg:col-span-2">
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Bien financé</label>
                      <input required value={editCbForm.name} onChange={(e) => setEditCbForm({ ...editCbForm, name: e.target.value })} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Bailleur</label>
                      <input required value={editCbForm.lessor} onChange={(e) => setEditCbForm({ ...editCbForm, lessor: e.target.value })} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Type</label>
                      <select
                        value={editCbForm.contract_type}
                        onChange={(e) => {
                          const t = e.target.value
                          setEditCbForm({
                            ...editCbForm,
                            contract_type: t,
                            account_num:
                              editCbForm.account_num === '612200' || editCbForm.account_num === '612500'
                                ? t === 'IMMOBILIER'
                                  ? '612500'
                                  : '612200'
                                : editCbForm.account_num,
                          })
                        }}
                        className="w-full px-2 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900"
                      >
                        <option value="MOBILIER">Mobilier</option>
                        <option value="IMMOBILIER">Immobilier</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Valeur d'origine (€)</label>
                      <input required type="number" step="0.01" value={editCbForm.asset_original_value} onChange={(e) => setEditCbForm({ ...editCbForm, asset_original_value: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Loyer mensuel HT (€)</label>
                      <input required type="number" step="0.01" value={editCbForm.monthly_rent_ht} onChange={(e) => setEditCbForm({ ...editCbForm, monthly_rent_ht: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Date de début</label>
                      <input required type="date" value={editCbForm.start_date} onChange={(e) => setEditCbForm({ ...editCbForm, start_date: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Durée (mois)</label>
                      <input required type="number" value={editCbForm.duration_months} onChange={(e) => setEditCbForm({ ...editCbForm, duration_months: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Option d'achat (€)</label>
                      <input type="number" step="0.01" value={editCbForm.residual_purchase_option} onChange={(e) => setEditCbForm({ ...editCbForm, residual_purchase_option: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Dépôt de garantie (€)</label>
                      <input type="number" step="0.01" value={editCbForm.deposit_amount} onChange={(e) => setEditCbForm({ ...editCbForm, deposit_amount: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900" />
                    </div>
                    <div className="flex items-end pb-2">
                      <label className="inline-flex items-center gap-2 cursor-pointer font-semibold">
                        <input type="checkbox" checked={editCbForm.is_active} onChange={(e) => setEditCbForm({ ...editCbForm, is_active: e.target.checked })} className="accent-pistache-600" />
                        Contrat actif (Note 8)
                      </label>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                    <AccountPicker label="Compte Redevance (612*)" value={editCbForm.account_num} onChange={(v) => setEditCbForm({ ...editCbForm, account_num: v })} accounts={accounts} preferredPrefixes={['612', '613', '61']} />
                    <AccountPicker label="Compte TVA déductible" value={editCbForm.account_tva} onChange={(v) => setEditCbForm({ ...editCbForm, account_tva: v })} accounts={accounts} preferredPrefixes={['4456', '445']} />
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Taux de TVA (%)</label>
                      <select value={editCbForm.tva_rate} onChange={(e) => setEditCbForm({ ...editCbForm, tva_rate: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs">
                        {FRENCH_TVA_RATES.map((r) => (
                          <option key={r.value} value={String(r.value)}>
                            {r.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <AccountPicker label="Compte Bailleur / Banque" value={editCbForm.account_counterparty} onChange={(v) => setEditCbForm({ ...editCbForm, account_counterparty: v })} accounts={accounts} preferredPrefixes={['401', '512']} />
                    <AccountPicker label="Compte Dépôt garantie" value={editCbForm.account_deposit} onChange={(v) => setEditCbForm({ ...editCbForm, account_deposit: v })} accounts={accounts} preferredPrefixes={['275', '27']} />
                    <AccountPicker label="Compte Immo (Levée option)" value={editCbForm.account_option_asset} onChange={(v) => setEditCbForm({ ...editCbForm, account_option_asset: v })} accounts={accounts} preferredPrefixes={['21', '20']} />
                    <JournalPicker label="Journal de comptabilisation" value={editCbForm.journal_code} onChange={(v) => setEditCbForm({ ...editCbForm, journal_code: v })} journals={journals} />
                  </div>
                  <div className="flex justify-end gap-2">
                    <button type="button" onClick={() => setCbEditMode('NONE')} className="px-3.5 py-1.5 rounded-xl font-semibold text-[#5c7361] hover:bg-white cursor-pointer">
                      Annuler
                    </button>
                    <button type="submit" className="px-4 py-1.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer">
                      Enregistrer les modifications
                    </button>
                  </div>
                </form>
              )}

              {/* Panneau Paramètres des comptes Crédit-Bail */}
              {cbEditMode === 'ACCOUNTS' && (
                <form
                  onSubmit={handleSaveCbAccounts}
                  className="p-4 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-pistache-300 dark:border-pistache-700 space-y-3 text-xs"
                >
                  <div className="font-bold text-[#14291a] dark:text-white flex items-center gap-1.5">
                    <Settings2 className="w-3.5 h-3.5 text-pistache-700" />
                    Paramètres des comptes, TVA &amp; journal — {selectedCb.name}
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                    <AccountPicker label="Compte Redevance CB (612*)" value={editCbForm.account_num} onChange={(v) => setEditCbForm({ ...editCbForm, account_num: v })} accounts={accounts} preferredPrefixes={['612', '613', '61']} />
                    <AccountPicker label="Compte TVA déductible" value={editCbForm.account_tva} onChange={(v) => setEditCbForm({ ...editCbForm, account_tva: v })} accounts={accounts} preferredPrefixes={['4456', '445']} />
                    <div>
                      <label className="block text-[10px] font-semibold text-[#5c7361] mb-1">Taux de TVA (%)</label>
                      <select value={editCbForm.tva_rate} onChange={(e) => setEditCbForm({ ...editCbForm, tva_rate: e.target.value })} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 text-xs">
                        {FRENCH_TVA_RATES.map((r) => (
                          <option key={r.value} value={String(r.value)}>
                            {r.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <AccountPicker label="Compte Bailleur / Banque" value={editCbForm.account_counterparty} onChange={(v) => setEditCbForm({ ...editCbForm, account_counterparty: v })} accounts={accounts} preferredPrefixes={['401', '512']} />
                    <AccountPicker label="Compte Dépôt de garantie" value={editCbForm.account_deposit} onChange={(v) => setEditCbForm({ ...editCbForm, account_deposit: v })} accounts={accounts} preferredPrefixes={['275', '27']} />
                    <AccountPicker label="Compte Immo (Levée option)" value={editCbForm.account_option_asset} onChange={(v) => setEditCbForm({ ...editCbForm, account_option_asset: v })} accounts={accounts} preferredPrefixes={['21', '20']} />
                    <JournalPicker label="Journal de comptabilisation" value={editCbForm.journal_code} onChange={(v) => setEditCbForm({ ...editCbForm, journal_code: v })} journals={journals} />
                  </div>
                  <div className="flex justify-end gap-2">
                    <button type="button" onClick={() => setCbEditMode('NONE')} className="px-3.5 py-1.5 rounded-xl font-semibold text-[#5c7361] hover:bg-white cursor-pointer">
                      Annuler
                    </button>
                    <button type="submit" className="px-4 py-1.5 rounded-xl bg-pistache-600 hover:bg-pistache-700 text-white font-semibold cursor-pointer">
                      Enregistrer les comptes
                    </button>
                  </div>
                </form>
              )}

              {/* Échéancier des loyers du contrat sélectionné */}
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <div className="text-xs font-semibold text-[#5c7361]">
                  Échéancier des loyers ({filteredCbSchedule.length} / {(selectedCb.schedule || []).length} mois affichés)
                </div>
                <div className="inline-flex p-0.5 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-[11px]">
                  {[
                    ['FY', `Exercice ${fy.millesime}`],
                    ['FIRST12', '12 premiers'],
                    ['ALL', `Tous (${(selectedCb.schedule || []).length})`],
                  ].map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setCbScheduleFilter(k as any)}
                      className={`px-2.5 py-1 rounded-lg font-semibold cursor-pointer ${
                        cbScheduleFilter === k ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-2xs' : 'text-[#5c7361]'
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                    <tr>
                      <th className="px-3 py-2 text-left">Échéance</th>
                      <th className="px-3 py-2 text-right">Loyer HT ({selectedCb.account_num || '612200'})</th>
                      <th className="px-3 py-2 text-right">TVA ({selectedCb.account_tva || '445660'} · {formatTvaRate(selectedCb.tva_rate)})</th>
                      <th className="px-3 py-2 text-right">Total TTC ({selectedCb.account_counterparty || '401000'})</th>
                      <th className="px-3 py-2 text-right">Loyers restants HT</th>
                      <th className="px-3 py-2 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                    {filteredCbSchedule.map((row: any) => (
                      <tr key={row.installment}>
                        <td className="px-3 py-2 num font-semibold">#{row.installment} ({row.month})</td>
                        <td className="px-3 py-2 num text-right">{fmtEur(row.rent_ht)}</td>
                        <td className="px-3 py-2 num text-right">{fmtEur(row.tva_amount)}</td>
                        <td className="px-3 py-2 num text-right font-semibold">{fmtEur(row.rent_ttc)}</td>
                        <td className="px-3 py-2 num text-right font-bold">{fmtEur(row.remaining_rents_ht)}</td>
                        <td className="px-3 py-2 text-right">
                          {row.booked ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 text-emerald-800 dark:text-emerald-300 text-[10px] font-semibold num">
                              ✓ {row.booked_ecriture_num}
                            </span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => handleBookLeasingRent(selectedCb.id, row.installment)}
                              className="px-2 py-0.5 rounded bg-pistache-100 dark:bg-pistache-500/20 text-pistache-900 dark:text-pistache-200 text-[10px] font-semibold cursor-pointer"
                            >
                              Comptabiliser ({selectedCb.journal_code || 'AC'})
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-5">
          <form onSubmit={handleAddAlloc} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 grid grid-cols-1 md:grid-cols-5 gap-2 text-xs items-end">
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Axe Analytique</label>
              <select value={allocAxis} onChange={(e) => setAllocAxis(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950">
                <option value="PROJET">PROJET</option>
                <option value="SITE">SITE</option>
                <option value="DEPARTEMENT">DEPARTEMENT</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Section / Tag</label>
              <input required value={allocTag} onChange={(e) => setAllocTag(e.target.value)} className="w-full px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Compte (6xx / 7xx)</label>
              <input required value={allocAcc} onChange={(e) => setAllocAcc(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <div>
              <label className="block text-[10px] text-[#5c7361] mb-1">Montant €</label>
              <input required type="number" step="0.01" value={allocAmt} onChange={(e) => setAllocAmt(e.target.value)} className="w-full num px-2.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
            </div>
            <button type="submit" className="py-2 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">+ Ventilation Analytique</button>
          </form>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {ana.axes.map((ax: any) => (
              <div key={ax.axis} className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5">
                <h2 className="text-sm font-bold flex items-center gap-2 mb-3">
                  <PieChart className="w-4 h-4 text-pistache-600" /> Axe Analytique : {ax.axis}
                </h2>
                <table className="w-full text-xs">
                  <thead className="text-[10px] uppercase text-[#5c7361] border-b border-[#eef3e8] dark:border-forest-800">
                    <tr>
                      <th className="py-2 text-left">Section / Tag</th>
                      <th className="py-2 text-right">Produits</th>
                      <th className="py-2 text-right">Charges</th>
                      <th className="py-2 text-right">Résultat</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#f4f7f0] dark:divide-forest-800">
                    {ax.tags.map((t: any) => (
                      <tr key={t.tag}>
                        <td className="py-2 font-bold text-pistache-800 dark:text-pistache-300">{t.tag}</td>
                        <td className="py-2 num text-right">{fmtEur(t.produits)}</td>
                        <td className="py-2 num text-right">{fmtEur(t.charges)}</td>
                        <td className="py-2 num text-right font-bold">{fmtEur(t.resultat)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}
          </div>

          <div className="bg-white dark:bg-forest-900 rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-5 space-y-4">
            <h2 className="text-base font-bold">Contrôle Budgétaire — Réel vs Budget ({fy.millesime})</h2>
            <form onSubmit={handleAddBudget} className="grid grid-cols-1 md:grid-cols-4 gap-2 text-xs">
              <input required value={newBudgetAcc} onChange={(e) => setNewBudgetAcc(e.target.value)} placeholder="Compte PCG" className="num px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input required value={newBudgetLbl} onChange={(e) => setNewBudgetLbl(e.target.value)} placeholder="Intitulé budget" className="px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <input required type="number" value={newBudgetAmt} onChange={(e) => setNewBudgetAmt(e.target.value)} placeholder="Montant annuel €" className="num px-3 py-1.5 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950" />
              <button type="submit" className="py-1.5 rounded-xl bg-pistache-600 text-white font-semibold cursor-pointer">+ Ajouter Budget</button>
            </form>
            <table className="w-full text-xs">
              <thead className="bg-[#f5f8f1] dark:bg-forest-800 text-[10px] uppercase text-[#5c7361]">
                <tr>
                  <th className="px-3 py-2 text-left">Compte</th>
                  <th className="px-3 py-2 text-left">Poste</th>
                  <th className="px-3 py-2 text-right">Budget Annuel</th>
                  <th className="px-3 py-2 text-right">Réalisé Comptable</th>
                  <th className="px-3 py-2 text-right">Écart €</th>
                  <th className="px-3 py-2 text-right">Écart %</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#eef3e8] dark:divide-forest-800">
                {ana.budget_vs_actual.map((b: any) => (
                  <tr key={b.id}>
                    <td className="px-3 py-2.5 num font-bold text-pistache-800 dark:text-pistache-300">{b.account_num}</td>
                    <td className="px-3 py-2.5 font-medium">{b.label}</td>
                    <td className="px-3 py-2.5 num text-right">{fmtEur(b.annual_budget)}</td>
                    <td className="px-3 py-2.5 num text-right font-semibold">{fmtEur(b.actual)}</td>
                    <td className="px-3 py-2.5 num text-right">{fmtEur(b.variance_eur)}</td>
                    <td className="px-3 py-2.5 num text-right font-bold">{b.variance_pct}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
