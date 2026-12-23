"""
Jeu de données de démonstration réaliste pour ZLCompta :
1. SAS Atelier Pistache (Réel Normal IS — Millésimes 2024, 2025 ANC 2022-06, 2026 Factur-X)
2. EURL Studio Verveine (Réel Simplifié IS — Millésime 2025)
Inclut écritures équilibrées, immobilisations, Factur-X, CARE, et quelques anomalies volontaires pour l'audit Benford.
"""
import json
from datetime import date
from sqlalchemy.orm import Session
from .actor import set_current_actor
from .millesimes import get_millesime
from .models import (
    Account,
    AnalyticAllocation,
    BankConnection,
    BankRule,
    BudgetLine,
    CareCapitalItem,
    CommercialDoc,
    Company,
    ExpenseReport,
    FixedAsset,
    FiscalYear,
    FxOperation,
    Journal,
    LabAssessment,
    Loan,
    LocalUser,
    TaxFormAdjustment,
    ThirdParty,
)
from .auth.context import is_server_mode
from .pcg_data import DEFAULT_JOURNALS, PCG_2025_ACCOUNTS
from .schemas import FacturXCreateRequest, JournalEntryCreate
from .services.accounting import create_journal_entry
from .services.cabinet import DEMO_ACCOUNTANT_FULL_NAME, DEMO_ACCOUNTANT_USERNAME, PLACEHOLDER_FULL_NAME, PLACEHOLDER_USERNAME
from .services.edi import generate_edi_transmission
from .services.facturx import create_facturx_invoice


def _init_company_referentials(db: Session, company_id: int):
    for num, lbl, cls, cat, st, ifrs_c, ifrs_l, co2, tva in PCG_2025_ACCOUNTS:
        db.add(
            Account(
                company_id=company_id,
                number=num,
                label=lbl,
                account_class=cls,
                category=cat,
                pcg_2025_status=st,
                ifrs_code=ifrs_c,
                ifrs_label=ifrs_l,
                co2_factor_kg_per_eur=co2,
                tva_default_rate=tva,
            )
        )
    for code, lbl, jtype in DEFAULT_JOURNALS:
        db.add(Journal(company_id=company_id, code=code, label=lbl, journal_type=jtype))
    db.flush()


def ensure_default_users(db: Session, *, demo: bool = False):
    """Crée les profils de départ : l'équipe fictive avec la démonstration, sinon un seul profil à nommer."""
    if is_server_mode():
        return  # les comptes réels sont créés au premier démarrage
    if db.query(LocalUser).count() == 0:
        if not demo:
            db.add(LocalUser(username=PLACEHOLDER_USERNAME, full_name=PLACEHOLDER_FULL_NAME, role="EXPERT_COMPTABLE", email=""))
            db.commit()
            return
        db.add_all([
            LocalUser(username=DEMO_ACCOUNTANT_USERNAME, full_name=DEMO_ACCOUNTANT_FULL_NAME, role="EXPERT_COMPTABLE", email="claire@cabinet-zl.fr"),
            LocalUser(username="lucas.col", full_name="Lucas Bernard (Collaborateur)", role="COLLABORATEUR", email="lucas@cabinet-zl.fr"),
            LocalUser(username="sophie.dir", full_name="Sophie Laurent (Dirigeante)", role="DIRIGEANT", email="sophie@atelier-pistache.fr"),
        ])
        db.commit()


def seed_database(db: Session, *, seed_demo: bool = True):
    if not seed_demo or db.query(Company).count() > 0:
        ensure_default_users(db)
        return

    seed_demo_companies(db)


def seed_demo_companies(db: Session) -> list[dict]:
    """Insère les 2 dossiers de démonstration (Atelier Pistache + Studio Verveine) s'ils n'existent pas déjà."""
    ensure_default_users(db, demo=True)
    set_current_actor("Jeu de démonstration", "DEMONSTRATION")
    existing_sirens = {c.siren for c in db.query(Company).all()}
    created: list[dict] = []

    if "892451203" in existing_sirens and "914782310" in existing_sirens:
        return created

    if "892451203" in existing_sirens:
        return created

    # === DOSSIER 1 : SAS Atelier Pistache (Réel Normal IS) ===
    c1 = Company(
        name="SAS Atelier Pistache",
        siren="892451203",
        siret="89245120300018",
        tva_intracom="FR42892451203",
        ape_code="6201Z",
        legal_form="SAS",
        tax_regime="REEL_NORMAL",
        tax_system="IS",
        tva_regime="CA3_MENSUEL",
        address="24 Rue de la Paix",
        city="Lyon",
        postal_code="69002",
        capital_social=80000.0,
        iban="FR7630004008120001024589652",
        bic="BNPAFRPPXXX",
        rcs_city="Lyon",
        sie_name="SIE LYON 1",
        sie_id="0000009227",
        director_name="Sophie Laurent",
        associates_json=json.dumps(
            [
                {"name": "Sophie Laurent", "role": "Présidente", "shares_pct": 65.0, "shares_count": 5200, "capital_amount": 52000.0},
                {"name": "Marc Vidal", "role": "Directeur général", "shares_pct": 35.0, "shares_count": 2800, "capital_amount": 28000.0},
            ],
            ensure_ascii=False,
        ),
        mission_fee_annual=3600.0,
        kyc_status="VALIDE",
    )
    db.add(c1)
    db.flush()
    _init_company_referentials(db, c1.id)

    fy2024 = FiscalYear(
        company_id=c1.id,
        label="Exercice 2024 (N-1)",
        millesime=2024,
        start_date=date(2024, 1, 1),
        end_date=date(2024, 12, 31),
        is_closed=False,
        pcg_version=get_millesime(2024)["pcg_version"],
    )
    fy2025 = FiscalYear(
        company_id=c1.id,
        label="Exercice 2025 (PCG ANC 2022-06)",
        millesime=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        is_closed=False,
        pcg_version=get_millesime(2025)["pcg_version"],
    )
    fy2026 = FiscalYear(
        company_id=c1.id,
        label="Exercice 2026 (Factur-X)",
        millesime=2026,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        is_closed=False,
        pcg_version=get_millesime(2026)["pcg_version"],
    )
    db.add_all([fy2024, fy2025, fy2026])
    db.flush()

    # À-Nouveaux 2025
    create_journal_entry(
        db,
        c1.id,
        JournalEntryCreate(
            fiscal_year_id=fy2025.id,
            journal_code="AN",
            ecriture_date=date(2025, 1, 1),
            piece_ref="AN-2025",
            label="Report à-nouveaux ouverture 2025",
            validate_immediately=True,
            lines=[
                {"account_num": "205000", "line_label": "Licences ERP & logiciels", "debit": 24000.0, "credit": 0.0},
                {"account_num": "218300", "line_label": "Parc informatique & serveurs", "debit": 48000.0, "credit": 0.0},
                {"account_num": "218400", "line_label": "Mobilier de bureau", "debit": 18000.0, "credit": 0.0},
                {"account_num": "512000", "line_label": "Solde banque ouverture", "debit": 92500.0, "credit": 0.0},
                {"account_num": "280500", "line_label": "Amort. cumulés logiciels", "debit": 0.0, "credit": 8000.0},
                {"account_num": "281830", "line_label": "Amort. cumulés matériel IT", "debit": 0.0, "credit": 16000.0},
                {"account_num": "281840", "line_label": "Amort. cumulés mobilier", "debit": 0.0, "credit": 4500.0},
                {"account_num": "101000", "line_label": "Capital social", "debit": 0.0, "credit": 80000.0},
                {"account_num": "106100", "line_label": "Réserve légale", "debit": 0.0, "credit": 8000.0},
                {"account_num": "110000", "line_label": "Report à nouveau créditeur", "debit": 0.0, "credit": 36000.0},
                {"account_num": "164000", "line_label": "Emprunt BPI Croissance", "debit": 0.0, "credit": 30000.0},
            ],
        ),
    )

    # Ventes réalistes 2025 (chiffres variés respectant globalement Benford + quelques ventes)
    sales_2025 = [
        (date(2025, 1, 18), "FA-2025-001", "Groupe Lumière SA", "C-LUMIERE", 18450.0),
        (date(2025, 2, 14), "FA-2025-002", "Maison Botanique SAS", "C-BOTAN", 12780.0),
        (date(2025, 3, 21), "FA-2025-003", "Nordic Logistics FR", "C-NORDIC", 24320.0),
        (date(2025, 4, 15), "FA-2025-004", "Clinique du Parc", "C-PARC", 15900.0),
        (date(2025, 5, 19), "FA-2025-005", "Groupe Lumière SA", "C-LUMIERE", 31250.0),
        (date(2025, 6, 26), "FA-2025-006", "Atelier Solidaire", "C-SOLID", 11420.0),
        (date(2025, 7, 17), "FA-2025-007", "Maison Botanique SAS", "C-BOTAN", 19840.0),
        (date(2025, 9, 12), "FA-2025-008", "Bâtiment Durable SAS", "C-BATDUR", 27650.0),
        (date(2025, 10, 22), "FA-2025-009", "Nordic Logistics FR", "C-NORDIC", 16380.0),
        (date(2025, 11, 20), "FA-2025-010", "Groupe Lumière SA", "C-LUMIERE", 38900.0),
    ]
    for dt, ref, cli, aux, ht in sales_2025:
        tva = round(ht * 0.20, 2)
        ttc = round(ht + tva, 2)
        create_journal_entry(
            db,
            c1.id,
            JournalEntryCreate(
                fiscal_year_id=fy2025.id,
                journal_code="VE",
                ecriture_date=dt,
                piece_ref=ref,
                label=f"Facture client {cli}",
                validate_immediately=True,
                lines=[
                    {"account_num": "411000", "comp_aux_num": aux, "comp_aux_lib": cli, "line_label": f"Client {cli} {ref}", "debit": ttc, "credit": 0.0},
                    {"account_num": "706000", "line_label": f"Prestation conseil & ingénierie {ref}", "debit": 0.0, "credit": ht, "tva_rate": 20.0},
                    {"account_num": "445710", "line_label": f"TVA collectée 20% {ref}", "debit": 0.0, "credit": tva, "tva_rate": 20.0},
                ],
            ),
        )
        # Encaissement pour les 8 premières factures
        if ref <= "FA-2025-008":
            create_journal_entry(
                db,
                c1.id,
                JournalEntryCreate(
                    fiscal_year_id=fy2025.id,
                    journal_code="BQ",
                    ecriture_date=date(dt.year, min(12, dt.month + 1), 5),
                    piece_ref=f"VIR-{ref}",
                    label=f"Encaissement {cli}",
                    validate_immediately=True,
                    lines=[
                        {"account_num": "512000", "line_label": f"Virement reçu {cli}", "debit": ttc, "credit": 0.0},
                        {"account_num": "411000", "comp_aux_num": aux, "comp_aux_lib": cli, "line_label": f"Règlement {ref}", "debit": 0.0, "credit": ttc},
                    ],
                ),
            )

    # Achats & charges externes 2025 (avec 2 anomalies volontaires : 1 doublon potentiel, 1 montant rond week-end, 1 TVA atypique)
    expenses_2025 = [
        (date(2025, 1, 10), "ACH-001", "SCI Bellecour", "613200", "Loyer bureaux T1", 6300.0, 20.0, True),
        (date(2025, 2, 12), "ACH-002", "EDF Entreprises", "606100", "Électricité & chauffage", 1420.50, 20.0, True),
        (date(2025, 3, 15), "ACH-003", "OVHcloud SAS", "626000", "Hébergement Cloud & SaaS", 2840.0, 20.0, True),
        (date(2025, 4, 10), "ACH-004", "SCI Bellecour", "613200", "Loyer bureaux T2", 6300.0, 20.0, True),
        (date(2025, 5, 8), "ACH-005", "Cabinet LexAudit", "622600", "Honoraires juridiques", 3180.0, 20.0, True),
        (date(2025, 6, 18), "ACH-006", "SNCF & Air France", "625100", "Déplacements clients", 1945.0, 10.0, True),
        (date(2025, 7, 10), "ACH-007", "SCI Bellecour", "613200", "Loyer bureaux T3", 6300.0, 20.0, True),
        (date(2025, 8, 14), "ACH-008", "Transport Express", "624100", "Fret matériel clients", 1290.0, 20.0, True),
        # Anomalie volontaire 1 : doublon exact même fournisseur / montant / compte
        (date(2025, 8, 19), "ACH-008B", "Transport Express", "624100", "Fret matériel clients (bis)", 1290.0, 20.0, True),
        # Anomalie volontaire 2 : saisie manuelle un dimanche avec montant rond suspect
        (date(2025, 9, 14), "ACH-009", "Conseil Stratégie XYZ", "622600", "Prestation conseil exceptionnelle", 5000.0, 20.0, False),
        # Anomalie volontaire 3 : taux de TVA incohérent (14.5%)
        (date(2025, 10, 8), "ACH-010", "Agence CréaCom", "623000", "Campagne publicitaire automne", 2400.0, 14.5, True),
        (date(2025, 10, 12), "ACH-011", "SCI Bellecour", "613200", "Loyer bureaux T4", 6300.0, 20.0, True),
        (date(2025, 11, 15), "ACH-012", "AXA Pro", "616000", "Assurance RC Pro annuelle", 1850.0, 0.0, True),
    ]
    for dt, ref, supp, acc, desc, ht, rate, val in expenses_2025:
        tva = round(ht * (rate / 100.0), 2)
        ttc = round(ht + tva, 2)
        lines = [
            {"account_num": acc, "line_label": desc, "debit": ht, "credit": 0.0, "tva_rate": rate},
        ]
        if tva > 0:
            lines.append({"account_num": "445660", "line_label": f"TVA déductible {rate}%", "debit": tva, "credit": 0.0, "tva_rate": rate})
        lines.append({
            "account_num": "401000",
            "comp_aux_num": f"F-{supp[:6].upper().replace(' ', '')}",
            "comp_aux_lib": supp,
            "line_label": f"{supp} — {ref}",
            "debit": 0.0,
            "credit": ttc,
        })
        create_journal_entry(
            db,
            c1.id,
            JournalEntryCreate(
                fiscal_year_id=fy2025.id,
                journal_code="AC",
                ecriture_date=dt,
                piece_ref=ref,
                label=f"{supp} — {desc}",
                validate_immediately=val,
                lines=lines,
            ),
        )

    # Salaires & charges sociales 2025 (mensualisé condensé par trimestre)
    for m_idx, dt in enumerate([date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30), date(2025, 12, 20)], start=1):
        create_journal_entry(
            db,
            c1.id,
            JournalEntryCreate(
                fiscal_year_id=fy2025.id,
                journal_code="OD",
                ecriture_date=dt,
                piece_ref=f"PAIE-T{m_idx}-2025",
                label=f"Centralisation paie T{m_idx} 2025",
                validate_immediately=True,
                lines=[
                    {"account_num": "641000", "line_label": f"Salaires bruts T{m_idx}", "debit": 22500.0, "credit": 0.0},
                    {"account_num": "645000", "line_label": f"Charges patronales URSSAF T{m_idx}", "debit": 9450.0, "credit": 0.0},
                    {"account_num": "512000", "line_label": f"Virement salaires & URSSAF T{m_idx}", "debit": 0.0, "credit": 31950.0},
                ],
            ),
        )

    # Remboursement partiel & intérêts emprunt + dotation amortissements
    create_journal_entry(
        db,
        c1.id,
        JournalEntryCreate(
            fiscal_year_id=fy2025.id,
            journal_code="BQ",
            ecriture_date=date(2025, 11, 30),
            piece_ref="EMP-2025",
            label="Échéance annuelle emprunt BPI",
            validate_immediately=True,
            lines=[
                {"account_num": "164000", "line_label": "Remboursement capital BPI", "debit": 6000.0, "credit": 0.0},
                {"account_num": "661100", "line_label": "Intérêts emprunt BPI", "debit": 1120.0, "credit": 0.0},
                {"account_num": "512000", "line_label": "Prélèvement BPI", "debit": 0.0, "credit": 7120.0},
            ],
        ),
    )

    # Immobilisations pour Continuous Accounting
    db.add_all([
        FixedAsset(
            company_id=c1.id,
            name="Licences ERP & Suite IA",
            asset_account="205000",
            depreciation_account="280500",
            expense_account="681110",
            acquisition_date=date(2023, 1, 1),
            acquisition_value=24000.0,
            useful_life_years=5,
            method="LINEAIRE",
        ),
        FixedAsset(
            company_id=c1.id,
            name="Serveurs & Postes de travail Mac Studio",
            serial_number="IMM-IT-2024-02",
            location="Salle Serveurs Lyon",
            asset_account="218300",
            depreciation_account="281830",
            expense_account="681120",
            acquisition_date=date(2024, 1, 1),
            acquisition_value=48000.0,
            useful_life_years=3,
            method="DEROGATOIRE",
        ),
        FixedAsset(
            company_id=c1.id,
            name="Mobilier ergonomique Lyon",
            serial_number="IMM-MOB-2023-03",
            location="Open Space Lyon",
            asset_account="218400",
            depreciation_account="281840",
            expense_account="681120",
            acquisition_date=date(2023, 1, 1),
            acquisition_value=18000.0,
            useful_life_years=8,
            method="LINEAIRE",
        ),
    ])

    # Connexions bancaires Powens & EBICS jedeclare + règles auto
    db.add_all([
        BankConnection(
            company_id=c1.id,
            provider="POWENS",
            mode="SIMULATOR",
            bank_name="BNP Paribas — Open Banking Powens",
            iban=c1.iban,
            bic=c1.bic,
            config_domain="zlcompta-sandbox.biapi.pro",
            status="CONNECTED",
            bank_balance=109450.00,
        ),
        BankConnection(
            company_id=c1.id,
            provider="EBICS_JEDECLARE",
            mode="SIMULATOR",
            bank_name="BNP Paribas — EBICS via jedeclare.com (CFONB 120)",
            iban=c1.iban,
            bic=c1.bic,
            config_domain="cabinet-zl@jedeclare.com",
            status="CONNECTED",
            bank_balance=102660.00,
        ),
    ])
    db.add_all([
        BankRule(company_id=c1.id, keyword="OVHCLOUD", target_account="626000", tva_rate=20.0),
        BankRule(company_id=c1.id, keyword="AXA PRO", target_account="616000", tva_rate=0.0),
        BankRule(company_id=c1.id, keyword="SNCF", target_account="625100", tva_rate=10.0),
    ])

    # ZLCompta v3 Seed : Emprunt BPI, Analytique, Budgets, CRM Tiers & Devis, NDF/IK, Multi-Devises & LAB
    db.add(
        Loan(
            company_id=c1.id,
            name="Prêt BPI Croissance Numérique",
            lender="Bpifrance Financement",
            principal=30000.0,
            annual_rate=3.75,
            duration_months=60,
            start_date=date(2025, 1, 15),
            monthly_insurance=18.50,
        )
    )
    db.add_all([
        AnalyticAllocation(company_id=c1.id, fiscal_year_id=fy2025.id, axis_name="PROJET", tag_code="CONSEIL-IA", account_num="706000", amount=145000.0),
        AnalyticAllocation(company_id=c1.id, fiscal_year_id=fy2025.id, axis_name="PROJET", tag_code="CONSEIL-IA", account_num="641000", amount=-62000.0),
        AnalyticAllocation(company_id=c1.id, fiscal_year_id=fy2025.id, axis_name="PROJET", tag_code="CLOUD-FINOPS", account_num="706000", amount=81490.0),
        AnalyticAllocation(company_id=c1.id, fiscal_year_id=fy2025.id, axis_name="PROJET", tag_code="CLOUD-FINOPS", account_num="626000", amount=-28400.0),
        AnalyticAllocation(company_id=c1.id, fiscal_year_id=fy2025.id, axis_name="DEPARTEMENT", tag_code="LYON-SIEGE", account_num="613200", amount=-25200.0),
    ])
    db.add_all([
        BudgetLine(company_id=c1.id, fiscal_year_id=fy2025.id, account_num="706000", label="Objectif CA Prestations", analytic_tag="GLOBAL", annual_budget=240000.0),
        BudgetLine(company_id=c1.id, fiscal_year_id=fy2025.id, account_num="613200", label="Budget Loyers Bureaux", analytic_tag="LYON-SIEGE", annual_budget=25000.0),
        BudgetLine(company_id=c1.id, fiscal_year_id=fy2025.id, account_num="626000", label="Budget Cloud & Télécoms", analytic_tag="CLOUD-FINOPS", annual_budget=3500.0),
        BudgetLine(company_id=c1.id, fiscal_year_id=fy2025.id, account_num="641000", label="Budget Masse Salariale Brute", analytic_tag="GLOBAL", annual_budget=95000.0),
    ])
    tp1 = ThirdParty(company_id=c1.id, party_type="CLIENT", code_aux="C-LUMIERE", name="Groupe Lumière SA", siren="552100554", siret="55210055400018", tva_intracom="FR61552100554", address="12 Place Bellecour, 69002 Lyon", email="compta@groupe-lumiere.fr", payment_terms_days=30, kyc_risk_level="FAIBLE")
    tp2 = ThirdParty(company_id=c1.id, party_type="CLIENT", code_aux="C-BOTAN", name="Maison Botanique SAS", siren="812345676", siret="81234567600012", tva_intracom="FR19812345676", address="8 Rue Mercière, 69002 Lyon", email="finance@maison-botanique.fr", payment_terms_days=45, kyc_risk_level="FAIBLE")
    tp3 = ThirdParty(company_id=c1.id, party_type="FOURNISSEUR", code_aux="F-OVHCL", name="OVHcloud SAS", siren="424761419", siret="42476141900045", tva_intracom="FR22424761419", address="2 Rue Kellermann, 59100 Roubaix", email="billing@ovhcloud.com", payment_terms_days=30, kyc_risk_level="FAIBLE")
    db.add_all([tp1, tp2, tp3])
    db.flush()
    db.add_all([
        CommercialDoc(company_id=c1.id, fiscal_year_id=fy2025.id, third_party_id=tp1.id, doc_type="DEVIS", doc_number="DEV-2025-041", issue_date=date(2025, 11, 20), due_date=date(2025, 12, 20), status="ACCEPTE", description="Audit Architecture IA & FinOps T1 2026", amount_ht=14500.0, tva_rate=20.0, amount_tva=2900.0, amount_ttc=17400.0),
        CommercialDoc(company_id=c1.id, fiscal_year_id=fy2025.id, third_party_id=tp2.id, doc_type="FACTURE", doc_number="FAC-2025-088", issue_date=date(2025, 10, 15), due_date=date(2025, 11, 29), status="EN_RETARD", description="Accompagnement Factur-X & ERP", amount_ht=6800.0, tva_rate=20.0, amount_tva=1360.0, amount_ttc=8160.0, reminder_count=1),
    ])
    db.add_all([
        ExpenseReport(company_id=c1.id, fiscal_year_id=fy2025.id, employee_name="Sophie Laurent", report_date=date(2025, 11, 18), expense_type="IK", description="Déplacement client Lyon ↔ Grenoble (A/R)", km_distance=220.0, vehicle_cv=5, amount_ttc=139.92, tva_recoverable=0.0, status="SOUMIS"),
        ExpenseReport(company_id=c1.id, fiscal_year_id=fy2025.id, employee_name="Lucas Bernard", report_date=date(2025, 11, 21), expense_type="REPAS", description="Déjeuner d'affaires Groupe Lumière", km_distance=0.0, vehicle_cv=5, amount_ttc=132.00, tva_recoverable=12.00, status="SOUMIS"),
    ])
    db.add_all([
        FxOperation(company_id=c1.id, fiscal_year_id=fy2025.id, op_type="CREANCE_CLIENT", reference="INV-US-2025-09", counterparty="Acme Cloud Inc. (New York)", currency="USD", amount_fx=18000.0, booking_rate=1.08, closing_rate=1.04),
        FxOperation(company_id=c1.id, fiscal_year_id=fy2025.id, op_type="DETTE_FOURNISSEUR", reference="UK-DEV-2025-03", counterparty="London SaaS Ltd", currency="GBP", amount_fx=4200.0, booking_rate=0.86, closing_rate=0.83),
    ])
    db.add(LabAssessment(company_id=c1.id, beneficial_owner="Mme Sophie Laurent (65 %) & M. Marc Vidal (35 %)", rbe_verified=True, pep_exposed=False, high_risk_country=False, cash_intensive=False, vigilance_level="SIMPLIFIEE", risk_score=10))

    # Éléments CARE (Multi-capitaux Naturel & Humain)
    db.add_all([
        CareCapitalItem(
            company_id=c1.id,
            fiscal_year_id=fy2025.id,
            capital_type="NATUREL",
            label="Sobriété numérique & migration datacenter bas-carbone",
            preservation_cost=4500.0,
            actual_spent=2800.0,
            ecological_debt=1700.0,
            unit_indicator="12 tCO2e évitées",
        ),
        CareCapitalItem(
            company_id=c1.id,
            fiscal_year_id=fy2025.id,
            capital_type="HUMAIN",
            label="Plan formation continue & prévention épuisement (QVT)",
            preservation_cost=8200.0,
            actual_spent=6500.0,
            ecological_debt=1700.0,
            unit_indicator="140 h formation / 8 salariés",
        ),
    ])
    db.flush()

    # Factur-X initiales
    create_facturx_invoice(
        db,
        c1.id,
        FacturXCreateRequest(
            fiscal_year_id=fy2025.id,
            direction="SORTANTE",
            invoice_number="FX-2025-101",
            issue_date=date(2025, 11, 25),
            due_date=date(2025, 12, 25),
            counterparty_name="Maison Botanique SAS",
            counterparty_siren="812345676",
            counterparty_address="8 allée des Tilleuls",
            counterparty_postal_code="69006",
            counterparty_city="Lyon",
            description="Mission de conseil et d'accompagnement, novembre 2025",
            operation_category="SERVICES",
            tva_on_debits=False,
            amount_ht=9600.0,
            tva_rate=20.0,
            profile="EN16931",
            e_reporting_required=False,
            auto_book=True,
        ),
    )

    # Génération initiale d'un flux EDI-TVA CA3 pour l'historique
    generate_edi_transmission(
        db,
        c1.id,
        fy2025.id,
        procedure="EDI-TVA",
        period_label="Novembre 2025 (CA3)",
    )

    # Quelques écritures sur 2024 (N-1) pour comparaison
    create_journal_entry(
        db,
        c1.id,
        JournalEntryCreate(
            fiscal_year_id=fy2024.id,
            journal_code="VE",
            ecriture_date=date(2024, 6, 15),
            piece_ref="FA-2024-001",
            label="Prestations annuelles 2024 (synthèse)",
            validate_immediately=True,
            lines=[
                {"account_num": "512000", "line_label": "Encaissements clients 2024", "debit": 222000.0, "credit": 0.0},
                {"account_num": "706000", "line_label": "CA Prestations 2024", "debit": 0.0, "credit": 185000.0},
                {"account_num": "445710", "line_label": "TVA collectée 2024", "debit": 0.0, "credit": 37000.0},
            ],
        ),
    )

    # === DOSSIER 2 : EURL Studio Verveine (Réel Simplifié IS) ===
    c2 = Company(
        name="EURL Studio Verveine",
        siren="914782310",
        siret="91478231000012",
        tva_intracom="FR19914782310",
        ape_code="7410Z",
        legal_form="EURL",
        tax_regime="REEL_SIMPLIFIE",
        tax_system="IS",
        tva_regime="CA12",
        address="11 Cours Mirabeau",
        city="Aix-en-Provence",
        postal_code="13100",
        capital_social=10000.0,
        iban="FR7610278060450002014589611",
        bic="CMCIFR2AXXX",
        rcs_city="Aix-en-Provence",
        mission_fee_annual=3600.0,
        kyc_status="VALIDE",
    )
    db.add(c2)
    db.flush()
    _init_company_referentials(db, c2.id)

    fy_c2 = FiscalYear(
        company_id=c2.id,
        label="Exercice 2025 (Réel Simplifié)",
        millesime=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        is_closed=False,
        pcg_version=get_millesime(2025)["pcg_version"],
    )
    db.add(fy_c2)
    db.flush()

    create_journal_entry(
        db,
        c2.id,
        JournalEntryCreate(
            fiscal_year_id=fy_c2.id,
            journal_code="AN",
            ecriture_date=date(2025, 1, 1),
            piece_ref="AN-2025",
            label="Ouverture exercice 2025",
            validate_immediately=True,
            lines=[
                {"account_num": "512000", "line_label": "Trésorerie initiale", "debit": 24500.0, "credit": 0.0},
                {"account_num": "101000", "line_label": "Capital social", "debit": 0.0, "credit": 10000.0},
                {"account_num": "110000", "line_label": "Report à nouveau", "debit": 0.0, "credit": 14500.0},
            ],
        ),
    )
    create_journal_entry(
        db,
        c2.id,
        JournalEntryCreate(
            fiscal_year_id=fy_c2.id,
            journal_code="VE",
            ecriture_date=date(2025, 4, 12),
            piece_ref="FV-2025-01",
            label="Identité visuelle Maison Olive",
            validate_immediately=True,
            lines=[
                {"account_num": "512000", "line_label": "Règlement Maison Olive", "debit": 38400.0, "credit": 0.0},
                {"account_num": "706000", "line_label": "Honoraires design", "debit": 0.0, "credit": 32000.0, "tva_rate": 20.0},
                {"account_num": "445710", "line_label": "TVA collectée 20%", "debit": 0.0, "credit": 6400.0, "tva_rate": 20.0},
            ],
        ),
    )
    create_journal_entry(
        db,
        c2.id,
        JournalEntryCreate(
            fiscal_year_id=fy_c2.id,
            journal_code="AC",
            ecriture_date=date(2025, 5, 20),
            piece_ref="FA-STD-02",
            label="Abonnements Adobe & Figma + Coworking",
            validate_immediately=True,
            lines=[
                {"account_num": "626000", "line_label": "Logiciels SaaS & Cloud", "debit": 3600.0, "credit": 0.0, "tva_rate": 20.0},
                {"account_num": "613200", "line_label": "Espace coworking", "debit": 5400.0, "credit": 0.0, "tva_rate": 20.0},
                {"account_num": "445660", "line_label": "TVA déductible 20%", "debit": 1800.0, "credit": 0.0, "tva_rate": 20.0},
                {"account_num": "512000", "line_label": "Paiement fournisseurs", "debit": 0.0, "credit": 10800.0},
            ],
        ),
    )
    # Retraitements fiscaux de démonstration, saisis explicitement pour alimenter les formulaires
    for fy in db.query(FiscalYear).filter(FiscalYear.company_id.in_([c1.id, c2.id])).all():
        db.add(
            TaxFormAdjustment(
                company_id=fy.company_id,
                fiscal_year_id=fy.id,
                reintegrations_fiscales=1200.0,
                acomptes_is_verses=4500.0,
                depenses_cir_personnel=15000.0,
                depenses_cir_amort=2400.0,
                depenses_cii_pme=5000.0,
                dons_mecenat=2000.0,
                effectif_moyen=8,
                frais_reception=4200.0,
                cadeaux_clients=1800.0,
            )
        )
    db.commit()
    from .services.crm_mzc import seed_crm_demo_for_company
    seed_crm_demo_for_company(db, c1.id)
    seed_crm_demo_for_company(db, c2.id)
    return [
        {"id": c1.id, "name": c1.name, "siren": c1.siren},
        {"id": c2.id, "name": c2.name, "siren": c2.siren},
    ]
