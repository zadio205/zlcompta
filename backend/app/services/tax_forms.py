"""
Moteur de Calcul du Catalogue Complet des Formulaires Fiscaux DGFiP (Millésimes 2024, 2025, 2026) :
- 2571-SD (Acomptes IS), 2572-SD (Relevé de solde IS + CSB 3,3% + CEBGE), 2573-SD (Remboursement créances CIR/RAD)
- 2069-RCI-SD (Récapitulatif crédits d'impôt), 2069-A-SD (CIR / CII LF 2025), 2069-M-FC-SD (Mécénat)
- 1329-AC & 1329-DEF (CVAE barèmes exacts 2024/2025+47,4%/2026 gelé)
- 2501-SD & 2502-SD (Taxe sur les salaires seuils 2024/2025/2026 + décote)
- 2067-SD (Relevé des frais généraux)
- Tableaux annexes liasse 2054, 2055, 2056, 2057, 2058-A/B/C, 2059-A
"""
from sqlalchemy.orm import Session
from ..millesimes import compute_corporate_tax_is
from ..models import Company, FiscalYear, TaxFormAdjustment
from .accounting import compute_financial_statements
from .assets import get_assets_full_overview

TS_THRESHOLDS = {
    2024: (8985.0, 17936.0, 23616.0),
    2025: (9147.0, 18258.0, 24041.0),
    2026: (9229.0, 18423.0, 24256.0),
}


def _get_or_create_adjustment(db: Session, company_id: int, fiscal_year_id: int) -> TaxFormAdjustment:
    adj = (
        db.query(TaxFormAdjustment)
        .filter(TaxFormAdjustment.company_id == company_id, TaxFormAdjustment.fiscal_year_id == fiscal_year_id)
        .first()
    )
    if not adj:
        adj = TaxFormAdjustment(
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            reintegrations_fiscales=1200.0,
            deductions_fiscales=0.0,
            deficits_anterieurs=0.0,
            acomptes_is_verses=4500.0,
            depenses_cir_personnel=15000.0,
            depenses_cir_amort=2400.0,
            depenses_cii_pme=5000.0,
            dons_mecenat=2000.0,
            carry_back_rad=0.0,
            effectif_moyen=8,
            frais_reception=4200.0,
            cadeaux_clients=1800.0,
        )
        db.add(adj)
        db.commit()
        db.refresh(adj)
    return adj


def compute_all_tax_forms(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    stmts = compute_financial_statements(db, company_id, fiscal_year_id)
    assets = get_assets_full_overview(db, company_id, fiscal_year_id)
    adj = _get_or_create_adjustment(db, company_id, fiscal_year_id)

    m = fy.millesime
    cr = stmts["compte_de_resultat"]
    sig = stmts["sig"]
    actif = stmts["bilan"]["actif"]
    passif = stmts["bilan"]["passif"]
    ca = cr["chiffre_affaires"]

    # 1. 2058-A & 2058-B : Résultat fiscal
    benef_compta = cr["resultat_net"]
    wr_total_reint = round(max(0.0, benef_compta) + cr["impot_sur_benefices"] + adj.reintegrations_fiscales, 2)
    xh_total_ded = round(max(0.0, -benef_compta) + adj.deductions_fiscales, 2)
    xi_avant_deficits = round(wr_total_reint - xh_total_ded, 2)
    plafond_def = round(1_000_000.0 + 0.5 * max(0.0, xi_avant_deficits - 1_000_000.0), 2)
    xl_deficits_imputes = round(min(adj.deficits_anterieurs, max(0.0, xi_avant_deficits), plafond_def), 2)
    xn_resultat_fiscal = round(xi_avant_deficits - xl_deficits_imputes, 2)

    # 2. 2069-A-SD (CIR & CII — règles LF 2025)
    cir_fonct_rate = 0.43 if m <= 2024 else 0.40
    cii_rate = 0.30 if m <= 2024 else 0.20
    assiette_cir = round(adj.depenses_cir_personnel * (1.0 + cir_fonct_rate) + adj.depenses_cir_amort * 1.75, 2)
    montant_cir = round(assiette_cir * 0.30, 2)
    montant_cii = round(adj.depenses_cii_pme * cii_rate, 2)
    total_cir_cii = round(montant_cir + montant_cii, 2)

    # 3. 2069-M-FC-SD (Mécénat art. 238 bis CGI)
    plafond_mecenat = round(max(20000.0, ca * 0.005), 2)
    dons_retenus = min(adj.dons_mecenat, plafond_mecenat)
    reduction_mecenat = round(dons_retenus * 0.60, 2)
    total_credits_2069_rci = round(total_cir_cii + reduction_mecenat, 2)

    # 4. 2572-SD (Relevé de solde IS + Contrib. sociale 3,3% + CEBGE 2025/2026)
    is_calc = compute_corporate_tax_is(xn_resultat_fiscal, m)
    is_brut = is_calc["total_is"]
    csb_33 = round(0.033 * max(0.0, is_brut - 763000.0), 2) if ca >= 7_630_000 else 0.0
    cebge_threshold = 1_500_000_000.0 if m >= 2026 else 1_000_000_000.0
    cebge = round(is_brut * (0.412 if ca >= 3_000_000_000 else 0.206), 2) if (m >= 2025 and ca >= cebge_threshold) else 0.0
    is_total_du = round(is_brut + csb_33 + cebge, 2)
    credits_imputes = min(is_total_du, total_credits_2069_rci)
    creance_non_imputee = round(max(0.0, total_credits_2069_rci - credits_imputes), 2)
    solde_is_net = round(is_total_du - credits_imputes - adj.acomptes_is_verses, 2)

    # 5. 2571-SD (Acomptes trimestriels IS : 3,75% / 6,25%)
    dispense_acomptes = is_brut < 3000.0
    acompte_trimestriel = 0.0 if dispense_acomptes else round(is_brut / 4.0, 2)

    # 6. 2573-SD (Demande de remboursement créances : CIR / RAD carry-back)
    remboursement_cir = round(min(creance_non_imputee, total_cir_cii), 2)
    remboursement_rad = round(min(1_000_000.0, adj.carry_back_rad), 2)
    total_2573 = round(remboursement_cir + remboursement_rad, 2)

    # 7. 1329-AC & 1329-DEF (CVAE barèmes exacts 2024 / 2025+47,4% / 2026 gelé)
    va = max(0.0, sig["valeur_ajoutee"])
    if ca <= 500_000:
        cvae_rate = 0.0
    elif ca <= 3_000_000:
        base_r = 0.00063 if m == 2025 else 0.00094
        cvae_rate = base_r * ((ca - 500_000) / 2_500_000)
    elif ca <= 10_000_000:
        cvae_rate = (0.00063 + 0.00113 * ((ca - 3_000_000) / 7_000_000)) if m == 2025 else (0.00094 + 0.00169 * ((ca - 3_000_000) / 7_000_000))
    elif ca <= 50_000_000:
        cvae_rate = (0.00175 + 0.00013 * ((ca - 10_000_000) / 40_000_000)) if m == 2025 else (0.00263 + 0.00019 * ((ca - 10_000_000) / 40_000_000))
    else:
        cvae_rate = 0.0019 if m == 2025 else 0.0028

    cvae_brute = round(va * cvae_rate, 2)
    degrevement = 188.0 if (ca > 500_000 and ca < 2_000_000) else 0.0
    cvae_nette = max(0.0, round(cvae_brute - degrevement, 2))
    if cvae_nette <= 63.0:
        cvae_nette = 0.0
    contrib_compl_2025 = round(cvae_nette * 0.474, 2) if m == 2025 else 0.0
    cvae_totale = round(cvae_nette + contrib_compl_2025, 2)
    acompte_1329_ac = round(cvae_totale * 0.5, 2) if cvae_totale > 1500.0 else 0.0

    # 8. 2501-SD & 2502-SD (Taxe sur les salaires — simulation sur masse salariale 641)
    salaires_bruts = cr["charges_personnel"] * 0.70  # approx part brute 641
    t1, t2, _ = TS_THRESHOLDS.get(m, TS_THRESHOLDS[2026])
    eff = max(1, adj.effectif_moyen)
    sal_moy = salaires_bruts / eff
    ts_par_sal = (
        min(sal_moy, t1) * 0.0425
        + max(0.0, min(sal_moy, t2) - t1) * 0.085
        + max(0.0, sal_moy - t2) * 0.136
    )
    ts_brute = round(ts_par_sal * eff, 2)
    if ts_brute <= 1200.0:
        ts_nette = 0.0
        ts_decote = ts_brute
    elif ts_brute < 2040.0:
        ts_decote = round(0.75 * (2040.0 - ts_brute), 2)
        ts_nette = round(max(0.0, ts_brute - ts_decote), 2)
    else:
        ts_decote = 0.0
        ts_nette = ts_brute

    # 9. 2067-SD (Relevé des frais généraux)
    seuil_rem = 540000.0 if adj.effectif_moyen > 200 else 270000.0
    obligatoire_2067 = (adj.cadeaux_clients > 3000.0) or (adj.frais_reception > 6100.0) or (salaires_bruts > seuil_rem)

    forms = [
        {
            "code": "2571-SD",
            "title": "Relevé d'Acompte d'Impôt sur les Sociétés (IS)",
            "edi_channel": "EDI-PAIEMENT",
            "amount_due": acompte_trimestriel,
            "lines": [
                {"code": "IS-REF", "label": "IS de référence calculé", "value": is_brut},
                {"code": "DISP", "label": "Dispense (< 3 000 €)", "value": 1.0 if dispense_acomptes else 0.0},
                {"code": "AC-15", "label": "Taux acompte tranche réduite (3,75 %)", "value": round(is_calc["is_reduced"] / 4.0, 2) if not dispense_acomptes else 0.0},
                {"code": "AC-25", "label": "Taux acompte tranche normale (6,25 %)", "value": round(is_calc["is_normal"] / 4.0, 2) if not dispense_acomptes else 0.0},
                {"code": "TOTAL", "label": "Montant de chaque acompte trimestriel (15/03, 15/06, 15/09, 15/12)", "value": acompte_trimestriel},
            ],
        },
        {
            "code": "2572-SD",
            "title": "Relevé de Solde d'Impôt sur les Sociétés (IS)",
            "edi_channel": "EDI-PAIEMENT",
            "amount_due": max(0.0, solde_is_net),
            "lines": [
                {"code": "I-A01", "label": "IS au taux normal (25 %)", "value": is_calc["is_normal"]},
                {"code": "I-A02", "label": "IS au taux réduit PME (15 % ≤ 42 500 €)", "value": is_calc["is_reduced"]},
                {"code": "I-A05", "label": "Total IS brut", "value": is_brut},
                {"code": "CSB", "label": "Contribution sociale 3,3 % (si CA ≥ 7,63 M€ & IS > 763 k€)", "value": csb_33},
                {"code": "CEBGE", "label": f"Contribution exceptionnelle GE (Millésime {m})", "value": cebge},
                {"code": "II-B", "label": "Imputation créances & crédits d'impôt (CIR/CII/Mécénat)", "value": -credits_imputes},
                {"code": "II-D", "label": "Acomptes IS déjà versés (2571-SD)", "value": -adj.acomptes_is_verses},
                {"code": "SOLDE", "label": "SOLDE D'IS À PAYER (ou excédent si négatif)", "value": solde_is_net},
            ],
        },
        {
            "code": "2573-SD",
            "title": "Demande de Remboursement de Créances IS (CIR / Carry-Back RAD)",
            "edi_channel": "EDI-PAIEMENT",
            "amount_due": total_2573,
            "lines": [
                {"code": "CIR", "label": "Créance CIR / CII non imputée remboursable (PME/JEI)", "value": remboursement_cir},
                {"code": "RAD", "label": "Créance Carry-Back (Report en arrière de déficits, plaf. 1 M€)", "value": remboursement_rad},
                {"code": "TOTAL", "label": "TOTAL CRÉANCES DEMANDÉES EN REMBOURSEMENT", "value": total_2573},
            ],
        },
        {
            "code": "2069-RCI-SD",
            "title": "Récapitulatif des Réductions et Crédits d'Impôt",
            "edi_channel": "EDI-TDFC",
            "amount_due": total_credits_2069_rci,
            "lines": [
                {"code": "CIR", "label": "Crédit d'Impôt Recherche (report 2069-A-SD)", "value": montant_cir},
                {"code": "CII", "label": f"Crédit d'Impôt Innovation PME (taux {int(cii_rate*100)} %)", "value": montant_cii},
                {"code": "MEC", "label": "Réduction d'impôt Mécénat (report 2069-M-FC-SD)", "value": reduction_mecenat},
                {"code": "TOTAL", "label": "TOTAL CRÉDITS & RÉDUCTIONS D'IMPÔT", "value": total_credits_2069_rci},
            ],
        },
        {
            "code": "2069-A-SD",
            "title": f"Crédit d'Impôt Recherche & Innovation (CIR/CII — Millésime {m})",
            "edi_channel": "EDI-TDFC",
            "amount_due": total_cir_cii,
            "lines": [
                {"code": "PERS", "label": "Dépenses de personnel R&D éligibles", "value": adj.depenses_cir_personnel},
                {"code": "FONCT", "label": f"Forfait frais de fonctionnement ({int(cir_fonct_rate*100)} % LF {m})", "value": round(adj.depenses_cir_personnel * cir_fonct_rate, 2)},
                {"code": "AMORT", "label": "Dotations amortissements R&D (majorées 75 %)", "value": round(adj.depenses_cir_amort * 1.75, 2)},
                {"code": "CIR30", "label": "CIR calculé (30 %)", "value": montant_cir},
                {"code": "CII", "label": f"CII PME ({int(cii_rate*100)} % sur {adj.depenses_cii_pme:,.0f} €)", "value": montant_cii},
                {"code": "TOTAL", "label": "TOTAL CIR + CII", "value": total_cir_cii},
            ],
        },
        {
            "code": "2069-M-FC-SD",
            "title": "Fiche d'Aide au Calcul — Réduction d'Impôt Mécénat (art. 238 bis)",
            "edi_channel": "EDI-TDFC",
            "amount_due": reduction_mecenat,
            "lines": [
                {"code": "DONS", "label": "Total des dons versés sur l'exercice", "value": adj.dons_mecenat},
                {"code": "PLAF", "label": "Plafond annuel applicable max(20 000 €, 5 ‰ CA)", "value": plafond_mecenat},
                {"code": "RET", "label": "Base retenue après plafonnement", "value": dons_retenus},
                {"code": "RED60", "label": "Réduction d'impôt Mécénat (60 %)", "value": reduction_mecenat},
            ],
        },
        {
            "code": "1329-DEF",
            "title": f"Déclaration de Liquidation CVAE (et acomptes 1329-AC — Millésime {m})",
            "edi_channel": "EDI-PAIEMENT",
            "amount_due": cvae_totale,
            "lines": [
                {"code": "CA", "label": "Chiffre d'affaires de référence (seuil 500 k€)", "value": ca},
                {"code": "VA", "label": "Valeur Ajoutée fiscale (2059-E)", "value": va},
                {"code": "CVAE-B", "label": f"CVAE brute (taux effectif {cvae_rate*100:.3f} %)", "value": cvae_brute},
                {"code": "DEGR", "label": "Dégrèvement PME (CA < 2 M€ : 188 €)", "value": -degrevement},
                {"code": "COMPL", "label": "Contribution complémentaire 2025 (47,4 %)", "value": contrib_compl_2025},
                {"code": "AC-50", "label": "Acompte 1329-AC unitaire (50 % si > 1 500 €)", "value": acompte_1329_ac},
                {"code": "TOTAL", "label": "CVAE NETTE TOTALE DUE", "value": cvae_totale},
            ],
        },
        {
            "code": "2502-SD",
            "title": f"Liquidation Annuelle Taxe sur les Salaires (et 2501-SD — Millésime {m})",
            "edi_channel": "EDI-PAIEMENT",
            "amount_due": ts_nette,
            "lines": [
                {"code": "MASS", "label": f"Masse salariale brute estimée ({eff} salariés)", "value": round(salaires_bruts, 2)},
                {"code": "SEUILS", "label": f"Tranches {m} : ≤ {t1:,.0f} € (4,25%) | ≤ {t2:,.0f} € (8,5%) | > (13,6%)", "value": t2},
                {"code": "TS-B", "label": "Taxe sur les salaires brute", "value": ts_brute},
                {"code": "DEC", "label": "Franchise (≤ 1 200 €) / Décote (1 200 – 2 040 €)", "value": -ts_decote},
                {"code": "TOTAL", "label": "TAXE SUR LES SALAIRES NETTE", "value": ts_nette},
            ],
        },
        {
            "code": "2067-SD",
            "title": "Relevé des Frais Généraux (Annexe Liasse)",
            "edi_channel": "EDI-TDFC",
            "amount_due": round(adj.frais_reception + adj.cadeaux_clients, 2),
            "lines": [
                {"code": "REM", "label": f"Rémunérations personnel (seuil {seuil_rem:,.0f} €)", "value": round(salaires_bruts, 2)},
                {"code": "CAD", "label": "Cadeaux de toute nature (seuil 3 000 €)", "value": adj.cadeaux_clients},
                {"code": "REC", "label": "Frais de réception / restaurant (seuil 6 100 €)", "value": adj.frais_reception},
                {"code": "OBLIG", "label": "Production obligatoire (1=Oui, 0=Non)", "value": 1.0 if obligatoire_2067 else 0.0},
            ],
        },
        {
            "code": "2054-2059",
            "title": "Tableaux Annexes Liasse (2054 Immo, 2055 Amort, 2056 Prov, 2057 Éch., 2058-A/B/C, 2059-A)",
            "edi_channel": "EDI-TDFC",
            "amount_due": xn_resultat_fiscal,
            "lines": [
                {"code": "2054", "label": "Immobilisations Brut fin d'exercice", "value": assets["summary"]["total_brut"]},
                {"code": "2055", "label": "Amortissements cumulés fin d'exercice", "value": assets["summary"]["total_cumul_amort"]},
                {"code": "2056", "label": "Provisions inscrites au bilan", "value": passif["provisions_risques_charges"]},
                {"code": "2057-VT", "label": "Total créances brutes (≤ 1 an)", "value": round(actif["creances_clients"] + actif["creances_fiscales_sociales"], 2)},
                {"code": "2057-VY", "label": "Total dettes brutes", "value": passif["total_dettes"]},
                {"code": "2058A-WR", "label": "Total réintégrations fiscales (WR)", "value": wr_total_reint},
                {"code": "2058A-XH", "label": "Total déductions fiscales (XH)", "value": xh_total_ded},
                {"code": "2058A-XN", "label": "Résultat fiscal définitif (XN)", "value": xn_resultat_fiscal},
                {"code": "2059A", "label": "Plus / Moins-values nettes sur cessions", "value": round(sum(d["plus_moins_value"] for d in assets["disposals"]), 2)},
            ],
        },
    ]

    return {
        "company": company.name,
        "siren": company.siren,
        "millesime": m,
        "adjustments": {
            "reintegrations_fiscales": adj.reintegrations_fiscales,
            "deductions_fiscales": adj.deductions_fiscales,
            "deficits_anterieurs": adj.deficits_anterieurs,
            "acomptes_is_verses": adj.acomptes_is_verses,
            "depenses_cir_personnel": adj.depenses_cir_personnel,
            "depenses_cir_amort": adj.depenses_cir_amort,
            "depenses_cii_pme": adj.depenses_cii_pme,
            "dons_mecenat": adj.dons_mecenat,
            "carry_back_rad": adj.carry_back_rad,
            "effectif_moyen": adj.effectif_moyen,
            "frais_reception": adj.frais_reception,
            "cadeaux_clients": adj.cadeaux_clients,
        },
        "forms": forms,
    }
