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

DEFAULT_JOURNALS = [
    ("AC", "Journal des Achats", "ACHATS"),
    ("VE", "Journal des Ventes", "VENTES"),
    ("BQ", "Journal de Banque", "TRESORERIE"),
    ("OD", "Opérations Diverses", "OD"),
    ("AN", "À-Nouveaux", "AN"),
]
