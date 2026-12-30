import React, { useState } from 'react'
import { FileCheck2, HandCoins, Send } from 'lucide-react'
import { Company, FiscalYear } from '../types'
import { PlaquettePage } from './PlaquettePage'
import { DeclarationsTiersPage } from './DeclarationsTiersPage'
import { EdiTeletransmissionPage } from './EdiTeletransmissionPage'

interface Props {
  company: Company
  fy: FiscalYear
  canAdminister: boolean
  initialTab?: 'PLAQUETTE' | 'EDI' | 'TIERS'
}

export const FiscalHubPage: React.FC<Props> = ({ company, fy, canAdminister, initialTab = 'PLAQUETTE' }) => {
  const [mode, setMode] = useState<'PLAQUETTE' | 'EDI' | 'TIERS'>(initialTab)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-white dark:bg-forest-900 border border-[#e6ece0] dark:border-forest-800 px-4 py-2.5">
        <div className="text-xs font-semibold text-[#5c7361] dark:text-slate-400">
          Hub Fiscal Unifié — Plaquette annuelle, Liasses CERFA (2033 / 2050-2059 / 2065 / 2035 / 2072), Millésimes &amp; Télétransmission EDI-TDFC / EDI-TVA, DAS2 &amp; IFU
        </div>
        <div className="inline-flex flex-wrap p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700">
          <button
            type="button"
            onClick={() => setMode('PLAQUETTE')}
            className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              mode === 'PLAQUETTE'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361]'
            }`}
          >
            <FileCheck2 className="w-3.5 h-3.5" /> Plaquette, CERFA &amp; Millésimes
          </button>
          <button
            type="button"
            onClick={() => setMode('EDI')}
            className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              mode === 'EDI'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361]'
            }`}
          >
            <Send className="w-3.5 h-3.5" /> Éditeur Liasse &amp; Télétransmission EDI
          </button>
          <button
            type="button"
            onClick={() => setMode('TIERS')}
            className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              mode === 'TIERS'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361]'
            }`}
          >
            <HandCoins className="w-3.5 h-3.5" /> DAS2 &amp; IFU
          </button>
        </div>
      </div>

      {mode === 'PLAQUETTE' ? (
        <PlaquettePage company={company} fy={fy} onGoToEdi={() => setMode('EDI')} />
      ) : mode === 'TIERS' ? (
        <DeclarationsTiersPage key={company.id} company={company} fy={fy} />
      ) : (
        <EdiTeletransmissionPage company={company} fy={fy} onGoToPlaquette={() => setMode('PLAQUETTE')} canAdminister={canAdminister} />
      )}
    </div>
  )
}
