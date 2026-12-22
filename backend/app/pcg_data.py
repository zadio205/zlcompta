"""
Plan Comptable Général (PCG) 2025 — Règlement ANC n° 2022-06
Inclut le mapping Dual-Ledger IFRS et les facteurs d'émission carbone EEIO (kgCO2e / EUR).
"""

# Format: (number, label, class, category, pcg_2025_status, ifrs_code, ifrs_label, co2_factor, tva_default)
PCG_2025_ACCOUNTS = [
    # Classe 1 — Comptes de capitaux
    ("101000", "Capital social", 1, "CAPITAUX_PROPRES", "ACTIVE", "EQ-CAP", "Issued Share Capital", 0.0, None),
    ("106100", "Réserve légale", 1, "CAPITAUX_PROPRES", "ACTIVE", "EQ-RES", "Legal Reserves", 0.0, None),
    ("106800", "Autres réserves", 1, "CAPITAUX_PROPRES", "ACTIVE", "EQ-RES", "Other Reserves", 0.0, None),
    ("110000", "Report à nouveau (solde créditeur)", 1, "CAPITAUX_PROPRES", "ACTIVE", "EQ-RE", "Retained Earnings", 0.0, None),
    ("119000", "Report à nouveau (solde débiteur)", 1, "CAPITAUX_PROPRES", "ACTIVE", "EQ-RE", "Accumulated Losses", 0.0, None),
    ("120000", "Résultat de l'exercice (bénéfice)", 1, "CAPITAUX_PROPRES", "ACTIVE", "EQ-NI", "Net Profit for the Period", 0.0, None),
    ("129000", "Résultat de l'exercice (perte)", 1, "CAPITAUX_PROPRES", "ACTIVE", "EQ-NI", "Net Loss for the Period", 0.0, None),
    ("145000", "Amortissements dérogatoires", 1, "PROVISIONS", "ACTIVE", "LIAB-TAX-DEF", "Regulated Tax Depreciation", 0.0, None),
    ("151100", "Provisions pour litiges", 1, "PROVISIONS", "ACTIVE", "LIAB-PROV", "Provisions (IAS 37)", 0.0, None),
    ("164000", "Emprunts auprès des établissements de crédit", 1, "DETTES_FINANCIERES", "ACTIVE", "LIAB-FIN", "Bank Borrowings (IFRS 9)", 0.0, None),
    ("168840", "Intérêts courus sur emprunts (ICNE)", 1, "DETTES_FINANCIERES", "ACTIVE", "LIAB-INT", "Accrued Interest Payable", 0.0, None),

    # Classe 2 — Comptes d'immobilisations
    ("205000", "Concessions, brevets, licences, logiciels", 2, "IMMO_INCORP", "ACTIVE", "ASSET-INT", "Intangible Assets (IAS 38)", 0.05, 20.0),
    ("215400", "Matériel industriel", 2, "IMMO_CORP", "ACTIVE", "ASSET-PPE", "Property, Plant & Equipment (IAS 16)", 0.42, 20.0),
    ("218200", "Matériel de transport", 2, "IMMO_CORP", "ACTIVE", "ASSET-PPE", "Vehicles (IAS 16)", 0.58, 20.0),
    ("218300", "Matériel de bureau et matériel informatique", 2, "IMMO_CORP", "ACTIVE", "ASSET-PPE", "IT & Office Equipment (IAS 16)", 0.35, 20.0),
    ("218400", "Mobilier", 2, "IMMO_CORP", "ACTIVE", "ASSET-PPE", "Furniture & Fixtures (IAS 16)", 0.28, 20.0),
    ("275000", "Dépôts et cautionnements versés", 2, "IMMO_FIN", "ACTIVE", "ASSET-FIN", "Long-term Deposits (IFRS 9)", 0.0, None),
    ("280500", "Amortissements des logiciels et brevets", 2, "AMORT_IMMO", "ACTIVE", "ASSET-INT-DEP", "Accumulated Amortisation", 0.0, None),
    ("281540", "Amortissements du matériel industriel", 2, "AMORT_IMMO", "ACTIVE", "ASSET-PPE-DEP", "Accumulated Depreciation", 0.0, None),
    ("281820", "Amortissements du matériel de transport", 2, "AMORT_IMMO", "ACTIVE", "ASSET-PPE-DEP", "Accumulated Depreciation", 0.0, None),
    ("281830", "Amortissements du matériel de bureau et informatique", 2, "AMORT_IMMO", "ACTIVE", "ASSET-PPE-DEP", "Accumulated Depreciation", 0.0, None),
    ("281840", "Amortissements du mobilier", 2, "AMORT_IMMO", "ACTIVE", "ASSET-PPE-DEP", "Accumulated Depreciation", 0.0, None),

    # Classe 3 — Comptes de stocks
    ("370000", "Stocks de marchandises", 3, "STOCKS", "ACTIVE", "ASSET-INV", "Inventories (IAS 2)", 0.0, None),

    # Classe 4 — Comptes de tiers
    ("401000", "Fournisseurs", 4, "DETTES_EXPLOIT", "ACTIVE", "LIAB-AP", "Trade Payables", 0.0, None),
    ("408100", "Fournisseurs - Factures non parvenues (FNP)", 4, "DETTES_EXPLOIT", "ACTIVE", "LIAB-ACCR", "Accrued Payables", 0.0, None),
    ("411000", "Clients", 4, "CREANCES_EXPLOIT", "ACTIVE", "ASSET-AR", "Trade Receivables (IFRS 15)", 0.0, None),
    ("418100", "Clients - Produits non encore facturés (FAE)", 4, "CREANCES_EXPLOIT", "ACTIVE", "ASSET-CONT", "Contract Assets (IFRS 15)", 0.0, None),
    ("421000", "Personnel - Rémunérations dues", 4, "DETTES_SOCIALES", "ACTIVE", "LIAB-EMP", "Employee Benefits Payable (IAS 19)", 0.0, None),
    ("431000", "Sécurité sociale (URSSAF)", 4, "DETTES_SOCIALES", "ACTIVE", "LIAB-SOC", "Social Security Payables", 0.0, None),
    ("437000", "Autres organismes sociaux (Retraite, Prévoyance)", 4, "DETTES_SOCIALES", "ACTIVE", "LIAB-SOC", "Pension & Welfare Payables", 0.0, None),
    ("444000", "État - Impôts sur les bénéfices (IS)", 4, "DETTES_FISCALES", "ACTIVE", "LIAB-TAX", "Current Tax Liabilities (IAS 12)", 0.0, None),
    ("442100", "Prélèvement à la source (PAS)", 4, "DETTES_FISCALES", "ACTIVE", "LIAB-TAX", "Withholding Tax Payable", 0.0, None),
    ("445510", "TVA à décaisser", 4, "DETTES_FISCALES", "ACTIVE", "LIAB-VAT", "VAT Payable", 0.0, None),
    ("445620", "TVA déductible sur immobilisations", 4, "CREANCES_FISCALES", "ACTIVE", "ASSET-VAT", "VAT Receivable (Capex)", 0.0, None),
    ("445660", "TVA déductible sur autres biens et services", 4, "CREANCES_FISCALES", "ACTIVE", "ASSET-VAT", "VAT Receivable (Opex)", 0.0, None),
    ("445670", "Crédit de TVA à reporter", 4, "CREANCES_FISCALES", "ACTIVE", "ASSET-VAT", "VAT Credit Carryforward", 0.0, None),
    ("445710", "TVA collectée", 4, "DETTES_FISCALES", "ACTIVE", "LIAB-VAT", "VAT Collected", 0.0, None),
    ("445860", "TVA sur factures non parvenues", 4, "CREANCES_FISCALES", "ACTIVE", "ASSET-VAT", "Accrued Input VAT", 0.0, None),
    ("445870", "TVA sur factures à établir", 4, "DETTES_FISCALES", "ACTIVE", "LIAB-VAT", "Accrued Output VAT", 0.0, None),
    ("455000", "Associés - Comptes courants", 4, "DETTES_FINANCIERES", "ACTIVE", "LIAB-SH", "Shareholder Loans", 0.0, None),
    ("457000", "Associés - Dividendes à payer", 4, "DETTES_FINANCIERES", "ACTIVE", "LIAB-DIV", "Dividends Payable", 0.0, None),
    ("476000", "Différence de conversion - Actif (perte latente)", 4, "REGULARISATION_ACTIF", "ACTIVE", "ASSET-FX", "Unrealised FX Loss", 0.0, None),
    ("477000", "Différence de conversion - Passif (gain latent)", 4, "REGULARISATION_PASSIF", "ACTIVE", "LIAB-FX", "Unrealised FX Gain", 0.0, None),
    ("486000", "Charges constatées d'avance (CCA)", 4, "REGULARISATION_ACTIF", "ACTIVE", "ASSET-PREP", "Prepaid Expenses", 0.0, None),
    ("487000", "Produits constatés d'avance (PCA)", 4, "REGULARISATION_PASSIF", "ACTIVE", "LIAB-DEF", "Deferred Revenue (IFRS 15)", 0.0, None),

    # Classe 5 — Comptes financiers
    ("512000", "Banque — Compte courant principal", 5, "TRESORERIE", "ACTIVE", "ASSET-CASH", "Cash and Cash Equivalents (IAS 7)", 0.0, None),
    ("530000", "Caisse", 5, "TRESORERIE", "ACTIVE", "ASSET-CASH", "Cash on Hand", 0.0, None),

    # Classe 6 — Comptes de charges (avec facteurs EEIO kgCO2e / €)
    ("601000", "Achats stockés - Matières premières", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-COGS", "Cost of Goods Sold", 0.55, 20.0),
    ("606100", "Fournitures non stockables (eau, énergie, électricité)", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-UTIL", "Utilities & Energy", 0.62, 20.0),
    ("606300", "Fournitures d'entretien et de petit équipement", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-OPEX", "Maintenance Supplies", 0.31, 20.0),
    ("606400", "Fournitures administratives", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-ADMIN", "Office Supplies", 0.24, 20.0),
    ("607000", "Achats de marchandises", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-COGS", "Merchandise Purchases", 0.48, 20.0),
    ("613200", "Locations immobilières (Bureaux)", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-LEASE", "Lease / Right-of-use (IFRS 16)", 0.14, 20.0),
    ("615000", "Entretien et réparations", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-MAINT", "Repairs & Maintenance", 0.27, 20.0),
    ("616000", "Primes d'assurance", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-INS", "Insurance Expense", 0.08, 0.0),
    ("622600", "Honoraires (Comptable, Juridique, Conseil)", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-PROF", "Professional Fees", 0.11, 20.0),
    ("623000", "Publicité, publications, relations publiques", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-MKT", "Marketing & Advertising", 0.19, 20.0),
    ("624100", "Transports sur achats et fret", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-FREIGHT", "Freight & Logistics", 0.89, 20.0),
    ("625100", "Voyages et déplacements (IK / Trains / Vols)", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-TRAVEL", "Business Travel", 0.95, 10.0),
    ("625600", "Missions et réceptions (Hôtels / Restaurants)", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-ENT", "Meals & Hospitality", 0.45, 10.0),
    ("626000", "Frais postaux, télécommunications & Cloud SaaS", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-IT", "Telecom & Cloud Infrastructure", 0.22, 20.0),
    ("627000", "Services bancaires et assimilés", 6, "CHARGES_EXPLOIT", "ACTIVE", "EXP-BANK", "Bank Charges", 0.04, 0.0),
    ("635110", "Contribution Économique Territoriale (CFE / CVAE)", 6, "IMPOTS_TAXES", "ACTIVE", "EXP-TAX-OP", "Local Business Taxes", 0.0, 0.0),
    ("641000", "Rémunérations du personnel", 6, "CHARGES_PERSONNEL", "ACTIVE", "EXP-SAL", "Salaries & Wages (IAS 19)", 0.02, 0.0),
    ("645000", "Charges de sécurité sociale et de prévoyance", 6, "CHARGES_PERSONNEL", "ACTIVE", "EXP-SOC", "Social Security Contributions", 0.0, 0.0),
    ("649000", "Remboursements de charges de personnel (ANC 2022-06)", 6, "CHARGES_PERSONNEL", "NEW_ANC_2022_06", "EXP-SAL-ADJ", "Staff Cost Reimbursements", 0.0, 0.0),
    ("657000", "Valeurs comptables des immobilisations cédées (ANC 2022-06)", 6, "CHARGES_EXPLOIT", "NEW_ANC_2022_06", "EXP-DISP", "Carrying Amount of Disposed Assets", 0.0, 0.0),
    ("661100", "Intérêts des emprunts et dettes", 6, "CHARGES_FINANCIERES", "ACTIVE", "EXP-FIN", "Finance Costs (IFRS 9)", 0.0, 0.0),
    ("666000", "Pertes de change financières", 6, "CHARGES_FINANCIERES", "ACTIVE", "EXP-FX", "Foreign Exchange Losses (IAS 21)", 0.0, 0.0),
    ("671000", "Charges exceptionnelles — Événements majeurs et inhabituels (ANC 2022-06)", 6, "CHARGES_EXCEPTIONNELLES", "NEW_ANC_2022_06", "EXP-EXC", "Unusual & Major Items (Note IFRS)", 0.0, 0.0),
    ("681120", "Dotations aux amortissements sur immobilisations corporelles", 6, "DOTATIONS_AMORT", "ACTIVE", "EXP-DEP", "Depreciation Expense (IAS 16)", 0.0, 0.0),
    ("681110", "Dotations aux amortissements sur immobilisations incorporelles", 6, "DOTATIONS_AMORT", "ACTIVE", "EXP-AMORT", "Amortisation Expense (IAS 38)", 0.0, 0.0),
    ("687250", "Dotations aux amortissements dérogatoires", 6, "CHARGES_EXCEPTIONNELLES", "ACTIVE", "EXP-TAX-DEP", "Tax Depreciation Charge", 0.0, 0.0),
    ("695000", "Impôts sur les bénéfices (IS)", 6, "IMPOT_BENEFICES", "ACTIVE", "EXP-CIT", "Income Tax Expense (IAS 12)", 0.0, 0.0),

    # Classe 7 — Comptes de produits
    ("701000", "Ventes de produits finis", 7, "CHIFFRE_AFFAIRES", "ACTIVE", "REV-GOODS", "Revenue — Sale of Goods (IFRS 15)", 0.0, 20.0),
    ("706000", "Prestations de services", 7, "CHIFFRE_AFFAIRES", "ACTIVE", "REV-SERV", "Revenue — Services (IFRS 15)", 0.0, 20.0),
    ("707000", "Ventes de marchandises", 7, "CHIFFRE_AFFAIRES", "ACTIVE", "REV-MERCH", "Revenue — Merchandise (IFRS 15)", 0.0, 20.0),
    ("708000", "Produits des activités annexes (refacturations ANC 2022-06)", 7, "CHIFFRE_AFFAIRES", "NEW_ANC_2022_06", "REV-OTHER", "Ancillary Operating Revenue", 0.0, 20.0),
    ("740000", "Subventions d'exploitation", 7, "AUTRES_PRODUITS_EXPLOIT", "ACTIVE", "REV-GRANT", "Government Grants (IAS 20)", 0.0, 0.0),
    ("757000", "Produits des cessions d'immobilisations (ANC 2022-06)", 7, "AUTRES_PRODUITS_EXPLOIT", "NEW_ANC_2022_06", "REV-DISP", "Proceeds from Asset Disposal", 0.0, 20.0),
    ("764000", "Revenus des valeurs mobilières de placement", 7, "PRODUITS_FINANCIERS", "ACTIVE", "REV-FIN", "Finance Income", 0.0, 0.0),
    ("766000", "Gains de change financiers", 7, "PRODUITS_FINANCIERS", "ACTIVE", "REV-FX", "Foreign Exchange Gains (IAS 21)", 0.0, 0.0),
    ("771000", "Produits exceptionnels — Événements majeurs et inhabituels (ANC 2022-06)", 7, "PRODUITS_EXCEPTIONNELS", "NEW_ANC_2022_06", "REV-EXC", "Unusual & Major Gains", 0.0, 0.0),
    ("787250", "Reprises sur amortissements dérogatoires", 7, "PRODUITS_EXCEPTIONNELS", "ACTIVE", "REV-TAX-DEP", "Tax Depreciation Reversal", 0.0, 0.0),
    ("791000", "[SUPPRIMÉ PCG 2025] Transferts de charges d'exploitation", 7, "AUTRES_PRODUITS_EXPLOIT", "DEPRECATED_PCG_2025", "REV-LEGACY", "Legacy Expense Transfers", 0.0, 0.0),
]

# Autres comptes du plan comptable général, sans correspondance IFRS ni facteur carbone propres
_OTHER_ACCOUNTS = """
104100|Primes d'émission
105000|Écarts de réévaluation
106300|Réserves statutaires ou contractuelles
106400|Réserves réglementées
108000|Compte de l'exploitant
109000|Actionnaires : capital souscrit non appelé
131000|Subventions d'investissement
139000|Subventions d'investissement inscrites au compte de résultat
142000|Provisions réglementées relatives aux immobilisations
151000|Provisions pour risques
151200|Provisions pour garanties données aux clients
153000|Provisions pour pensions et obligations similaires
155000|Provisions pour impôts
157000|Provisions pour charges à répartir sur plusieurs exercices
158000|Autres provisions pour charges
165000|Dépôts et cautionnements reçus
166000|Participation des salariés aux résultats
167000|Emprunts et dettes assortis de conditions particulières
168000|Autres emprunts et dettes assimilées
201000|Frais d'établissement
203000|Frais de développement
206000|Droit au bail
207000|Fonds commercial
208000|Autres immobilisations incorporelles
211000|Terrains
212000|Agencements et aménagements de terrains
213000|Constructions
213500|Installations générales, agencements des constructions
215000|Installations techniques, matériel et outillage industriels
215500|Outillage industriel
218100|Installations générales, agencements, aménagements divers
231000|Immobilisations corporelles en cours
232000|Immobilisations incorporelles en cours
238000|Avances et acomptes versés sur commandes d'immobilisations
261000|Titres de participation
267000|Créances rattachées à des participations
271000|Titres immobilisés (droit de propriété)
274000|Prêts
280100|Amortissements des frais d'établissement
280700|Amortissements du fonds commercial
281300|Amortissements des constructions
281500|Amortissements des installations techniques, matériel et outillage
281550|Amortissements de l'outillage industriel
281810|Amortissements des installations générales et agencements divers
290700|Dépréciations du fonds commercial
291000|Dépréciations des immobilisations corporelles
296000|Dépréciations des participations
310000|Matières premières et fournitures
320000|Autres approvisionnements
330000|En-cours de production de biens
340000|En-cours de production de services
350000|Stocks de produits
391000|Dépréciations des matières premières
395000|Dépréciations des stocks de produits
397000|Dépréciations des stocks de marchandises
403000|Fournisseurs - Effets à payer
404000|Fournisseurs d'immobilisations
408400|Fournisseurs d'immobilisations - Factures non parvenues
409100|Fournisseurs - Avances et acomptes versés sur commandes
409800|Rabais, remises, ristournes à obtenir
413000|Clients - Effets à recevoir
416000|Clients douteux ou litigieux
419100|Clients - Avances et acomptes reçus sur commandes
419800|Rabais, remises, ristournes à accorder
422000|Comité social et économique
424000|Participation des salariés aux résultats
425000|Personnel - Avances et acomptes
427000|Personnel - Oppositions
428200|Dettes provisionnées pour congés à payer
428600|Personnel - Autres charges à payer
438200|Charges sociales sur congés à payer
438600|Organismes sociaux - Autres charges à payer
441000|État - Subventions à recevoir
445200|TVA due intracommunautaire
445662|TVA déductible intracommunautaire
445800|TVA à régulariser ou en attente
447000|Autres impôts, taxes et versements assimilés
448600|État - Charges à payer
448700|État - Produits à recevoir
451000|Groupe
456100|Associés - Comptes d'apport en société
462000|Créances sur cessions d'immobilisations
465000|Dettes sur acquisitions de valeurs mobilières
467000|Autres comptes débiteurs ou créditeurs
468600|Charges à payer
468700|Produits à recevoir
471000|Compte d'attente
481000|Charges à répartir sur plusieurs exercices
491000|Dépréciations des comptes de clients
496000|Dépréciations des comptes de débiteurs divers
503000|Actions
508000|Autres valeurs mobilières de placement
511200|Chèques à encaisser
511500|Cartes bancaires à l'encaissement
519000|Concours bancaires courants
580000|Virements internes
590000|Dépréciations des valeurs mobilières de placement
602000|Achats stockés - Autres approvisionnements
603100|Variation des stocks de matières premières
603200|Variation des stocks des autres approvisionnements
603700|Variation des stocks de marchandises
604000|Achats d'études et prestations de services
605000|Achats de matériel, équipements et travaux
606000|Achats non stockés de matières et fournitures
606800|Autres matières et fournitures
609000|Rabais, remises et ristournes obtenus sur achats
611000|Sous-traitance générale
612000|Redevances de crédit-bail
612200|Crédit-bail mobilier
612500|Crédit-bail immobilier
613000|Locations
613500|Locations mobilières
614000|Charges locatives et de copropriété
615200|Entretien et réparations sur biens immobiliers
615500|Entretien et réparations sur biens mobiliers
615600|Maintenance
617000|Études et recherches
618000|Divers (documentation, colloques)
618100|Documentation générale
618500|Frais de colloques, séminaires, conférences
621000|Personnel extérieur à l'entreprise
622000|Rémunérations d'intermédiaires et honoraires
622200|Commissions sur ventes
622700|Frais d'actes et de contentieux
623400|Cadeaux à la clientèle
624000|Transports de biens et transports collectifs du personnel
625000|Déplacements, missions et réceptions
625700|Réceptions
628000|Services extérieurs divers
628100|Cotisations professionnelles
631000|Impôts et taxes sur rémunérations (administration des impôts)
633000|Impôts et taxes sur rémunérations (autres organismes)
633300|Contribution à la formation professionnelle
635000|Autres impôts et taxes
635120|Taxes foncières
635140|Taxe sur les véhicules
637000|Autres impôts et taxes (autres organismes)
641200|Congés payés
641300|Primes et gratifications
644000|Rémunération du travail de l'exploitant
645100|Cotisations à l'URSSAF
645300|Cotisations aux caisses de retraite
646000|Cotisations sociales personnelles de l'exploitant
647000|Autres charges sociales
648000|Autres charges de personnel
651000|Redevances pour concessions, brevets, licences, logiciels
653000|Rémunérations des administrateurs et gérants
654000|Pertes sur créances irrécouvrables
658000|Pénalités et autres charges de gestion courante
661000|Charges d'intérêts
665000|Escomptes accordés
667000|Charges nettes sur cessions de valeurs mobilières
668000|Autres charges financières
678000|Autres charges exceptionnelles
681000|Dotations aux amortissements, dépréciations et provisions - Exploitation
681500|Dotations aux provisions d'exploitation
681600|Dotations aux dépréciations des immobilisations
681730|Dotations aux dépréciations des stocks
681740|Dotations aux dépréciations des créances
686000|Dotations financières aux amortissements, dépréciations et provisions
686500|Dotations aux provisions financières
687500|Dotations aux provisions exceptionnelles
691000|Participation des salariés aux résultats
698000|Intégration fiscale
699000|Produits - Reports en arrière des déficits
702000|Ventes de produits intermédiaires
703000|Ventes de produits résiduels
704000|Travaux
705000|Études
708300|Locations diverses
708500|Ports et frais accessoires facturés
709000|Rabais, remises et ristournes accordés
713000|Variation des stocks (en-cours de production, produits)
713500|Variation des stocks de produits
721000|Production immobilisée - Immobilisations incorporelles
722000|Production immobilisée - Immobilisations corporelles
747000|Quote-part des subventions d'investissement virée au résultat
751000|Redevances pour concessions, brevets, licences, logiciels
752000|Revenus des immeubles non affectés aux activités professionnelles
754000|Indemnités d'assurance
758000|Produits divers de gestion courante
761000|Produits de participations
762000|Produits des autres immobilisations financières
763000|Revenus des autres créances
765000|Escomptes obtenus
767000|Produits nets sur cessions de valeurs mobilières
768000|Autres produits financiers
778000|Autres produits exceptionnels
781000|Reprises sur amortissements, dépréciations et provisions - Exploitation
781500|Reprises sur provisions d'exploitation
781730|Reprises sur dépréciations des stocks
781740|Reprises sur dépréciations des créances
786000|Reprises sur dépréciations et provisions financières
787500|Reprises sur provisions exceptionnelles
"""
_CATEGORY_BY_PREFIX = {
    "10": "CAPITAUX_PROPRES", "13": "CAPITAUX_PROPRES", "14": "PROVISIONS", "15": "PROVISIONS", "1": "DETTES_FINANCIERES",
    "20": "IMMO_INCORP", "232": "IMMO_INCORP", "26": "IMMO_FIN", "27": "IMMO_FIN", "28": "AMORT_IMMO", "29": "AMORT_IMMO", "2": "IMMO_CORP",
    "3": "STOCKS", "409": "CREANCES_EXPLOIT", "40": "DETTES_EXPLOIT", "419": "DETTES_EXPLOIT", "41": "CREANCES_EXPLOIT", "49": "CREANCES_EXPLOIT",
    "42": "DETTES_SOCIALES", "43": "DETTES_SOCIALES", "441": "CREANCES_FISCALES", "445662": "CREANCES_FISCALES", "4487": "CREANCES_FISCALES",
    "44": "DETTES_FISCALES", "45": "DETTES_FINANCIERES", "481": "REGULARISATION_ACTIF", "4": "TIERS", "5": "TRESORERIE",
    "63": "IMPOTS_TAXES", "64": "CHARGES_PERSONNEL", "66": "CHARGES_FINANCIERES", "686": "CHARGES_FINANCIERES", "67": "CHARGES_EXCEPTIONNELLES",
    "687": "CHARGES_EXCEPTIONNELLES", "68": "DOTATIONS_AMORT", "691": "CHARGES_PERSONNEL", "69": "IMPOT_BENEFICES", "6": "CHARGES_EXPLOIT",
    "70": "CHIFFRE_AFFAIRES", "76": "PRODUITS_FINANCIERS", "786": "PRODUITS_FINANCIERS", "77": "PRODUITS_EXCEPTIONNELS",
    "787": "PRODUITS_EXCEPTIONNELS", "7": "AUTRES_PRODUITS_EXPLOIT",
}


def _category(number: str) -> str:
    return next(_CATEGORY_BY_PREFIX[number[:n]] for n in range(6, 0, -1) if number[:n] in _CATEGORY_BY_PREFIX)


PCG_2025_ACCOUNTS += [
    (number, label, int(number[0]), _category(number), "ACTIVE", "", "", 0.0, None)
    for number, label in (row.split("|") for row in _OTHER_ACCOUNTS.strip().splitlines())
]
PCG_2025_ACCOUNTS.sort(key=lambda row: row[0])


DEFAULT_JOURNALS = [
    ("AC", "Journal des Achats", "ACHATS"),
    ("VE", "Journal des Ventes", "VENTES"),
    ("BQ", "Journal de Banque", "TRESORERIE"),
    ("OD", "Opérations Diverses", "OD"),
    ("AN", "À-Nouveaux", "AN"),
]
