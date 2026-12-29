"""
Générateur authentique des documents juridiques et réglementaires de la Plaquette Comptable Annuelle :
  1. PLAQUETTE-COUV   : Page de garde dédiée (sans attestation) — mise en page cabinet éditoriale
  2. PLAQUETTE-ATTEST : Vraie Attestation de l'Expert-Comptable conforme à la Norme Professionnelle
                        NP 2300 du Conseil Supérieur de l'Ordre des Experts-Comptables (CSOEC)
  3. PLAQUETTE-ANNEXE : Vraie Annexe Légale aux Comptes Annuels (Code de commerce art. L.123-12 à L.123-17,
                        R.123-195 à R.123-198 & PCG Règlement ANC n° 2014-03 modifié par ANC n° 2022-06)
                        structurée en 8 notes réglementaires avec tableaux chiffrés réels.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from ..models import Company, EdiConfiguration, FiscalYear, FixedAsset, Loan
from .cabinet import accountant_user
from .loans_analytics import get_leasings_overview, get_loans_overview, loan_maturities

FOREST = colors.HexColor("#14291a")
FOREST_MED = colors.HexColor("#24472d")
PISTACHE_BG = colors.HexColor("#e8f2dc")
PISTACHE_LIGHT = colors.HexColor("#f5f9f0")
PISTACHE_ACCENT = colors.HexColor("#5e8f2f")
BORDER_GRAY = colors.HexColor("#cbd5c0")
TEXT_DARK = colors.HexColor("#111827")
TEXT_MUTED = colors.HexColor("#4b5563")


def _esc(val: object) -> str:
    return xml_escape(str(val if val is not None else ""))


def _eur(v: float) -> str:
    return f"{float(v or 0.0):,.0f} €".replace(",", " ")


def _eur2(v: float) -> str:
    return f"{float(v or 0.0):,.2f} €".replace(",", " ").replace(".", ",")


def _fmt_date_fr(d: object) -> str:
    if isinstance(d, (date, datetime)):
        return d.strftime("%d/%m/%Y")
    s = str(d or "").strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return f"{s[8:10]}/{s[5:7]}/{s[0:4]}"
    return s or "—"


def _months_duration(start_d: date, end_d: date) -> int:
    if not isinstance(start_d, date) or not isinstance(end_d, date):
        return 12
    months = (end_d.year - start_d.year) * 12 + (end_d.month - start_d.month)
    if end_d.day >= start_d.day:
        months += 1
    return max(1, months)


_TO_FILL = "À préciser"


def _loan_due_dates(db: Session, company_id: int, fy: FiscalYear, financial_debt: float) -> tuple[dict, float]:
    """Échéances des emprunts d'après leur tableau, et part des dettes financières qu'aucun tableau ne justifie.

    Un tableau qui dépasse la dette comptabilisée ne la justifie pas : dans ce cas, rien n'est réparti.
    """
    due = {"moins_1_an": 0.0, "de_1_a_5_ans": 0.0, "plus_5_ans": 0.0}
    overview = get_loans_overview(db, company_id, fy.id)
    for loan in overview["loans"]:
        if loan["crd_fin_exercice"] > 0:
            for bucket, amount in loan_maturities(loan["schedule"], fy.end_date).items():
                due[bucket] = round(due[bucket] + amount, 2)
    left = round(financial_debt - sum(due.values()), 2)
    if left < -1 or abs(overview["reconciliation_164"]["ecart"]) > 1:
        return dict.fromkeys(due, 0.0), round(financial_debt, 2)
    return due, left if left > 1 else 0.0


def _sum_bal_debit(bal: Optional[List[dict]], prefixes: tuple[str, ...]) -> float:
    if not bal:
        return 0.0
    return round(
        sum(
            float(r.get("debit", 0.0)) - float(r.get("credit", 0.0))
            for r in bal
            if any(str(r.get("account_num", "")).startswith(p) for p in prefixes)
        ),
        2,
    )


def _sum_bal_credit(bal: Optional[List[dict]], prefixes: tuple[str, ...]) -> float:
    if not bal:
        return 0.0
    return round(
        sum(
            float(r.get("credit", 0.0)) - float(r.get("debit", 0.0))
            for r in bal
            if any(str(r.get("account_num", "")).startswith(p) for p in prefixes)
        ),
        2,
    )


def _resolve_cabinet_and_ec(db: Session, company: Company) -> dict:
    ec_user = accountant_user(db, company)
    edi_cfg = (
        db.query(EdiConfiguration)
        .filter(EdiConfiguration.company_id == company.id)
        .first()
        or db.query(EdiConfiguration).filter(EdiConfiguration.company_id.is_(None)).first()
    )
    ec_name = (ec_user.full_name if ec_user else "") or "Expert-comptable à renseigner"
    ec_email = (ec_user.email if ec_user else "") or ""
    cabinet_name = "Cabinet d'Expertise Comptable ZLCompta"
    cabinet_siret = (edi_cfg.sender_siret if edi_cfg and edi_cfg.sender_siret else "") or "à renseigner"
    cabinet_city = company.rcs_city or company.city or "(ville à renseigner)"
    return {
        "cabinet_name": cabinet_name,
        "cabinet_siret": cabinet_siret,
        "cabinet_city": cabinet_city,
        "oec_region": f"Conseil Régional de l'Ordre des Experts-Comptables ({cabinet_city})",
        "ec_name": ec_name,
        "ec_title": "Expert-Comptable Diplômé — Associé Signataire",
        "ec_email": ec_email,
    }


def _parse_associates(company: Company) -> List[dict]:
    raw = getattr(company, "associates_json", "") or "[]"
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list) and parsed:
            return parsed
    except Exception:
        pass
    return []


def compute_plaquette_legal_bundle(
    db: Session,
    company: Company,
    fy: FiscalYear,
    stmts: dict,
    stmts_n1: Optional[dict],
    bal: List[dict],
    bal_n1: Optional[List[dict]],
    assets: List[FixedAsset],
    adj: dict,
    is_calc: dict,
    res_fisc: float,
    eff_millesime: int,
    passage: List[dict],
) -> Dict[str, dict]:
    """Construit les données structurées pour PLAQUETTE-COUV, PLAQUETTE-ATTEST et PLAQUETTE-ANNEXE."""
    actif = stmts["bilan"]["actif"]
    passif = stmts["bilan"]["passif"]
    cr = stmts["compte_de_resultat"]

    actif_n1 = stmts_n1["bilan"]["actif"] if stmts_n1 else None
    passif_n1 = stmts_n1["bilan"]["passif"] if stmts_n1 else None
    cr_n1 = stmts_n1["compte_de_resultat"] if stmts_n1 else None

    loans = db.query(Loan).filter(Loan.company_id == company.id).all()
    cab = _resolve_cabinet_and_ec(db, company)
    associates = _parse_associates(company)
    duration_months = _months_duration(fy.start_date, fy.end_date)

    regime_txt = (
        f"{company.tax_system} — "
        f"{'Réel Normal' if company.tax_regime == 'REEL_NORMAL' else ('Déclaration Contrôlée BNC' if company.tax_regime == 'BNC' else 'Réel Simplifié')}"
    )
    full_addr = " ".join(
        p for p in [company.address or "", f"{company.postal_code or ''} {company.city or ''}".strip()] if p
    ).strip() or "Siège social non renseigné"
    rcs_label = f"RCS {company.rcs_city or company.city or 'Paris'} {company.siren}"
    mission_map = {
        "PRESENTATION": "Mission de présentation des comptes annuels (Norme NP 2300)",
        "EXAMEN_LIMITE": "Mission d'examen limité des comptes annuels (Norme NP 2400)",
        "AUDIT": "Mission d'audit contractuel des comptes annuels",
    }
    mission_label = mission_map.get(
        (getattr(company, "mission_type", None) or "PRESENTATION").upper(),
        "Mission de présentation des comptes annuels (Norme NP 2300)",
    )

    total_bilan = float(actif["total_actif"])
    total_bilan_n1 = float(actif_n1["total_actif"]) if actif_n1 else 0.0
    ca_ht = float(cr["chiffre_affaires"])
    ca_ht_n1 = float(cr_n1["chiffre_affaires"]) if cr_n1 else 0.0
    res_net = float(cr["resultat_net"])
    res_net_n1 = float(cr_n1["resultat_net"]) if cr_n1 else 0.0
    cap_propres = float(passif["total_capitaux_propres"])
    cap_propres_n1 = float(passif_n1["total_capitaux_propres"]) if passif_n1 else 0.0

    # --- 1. PLAQUETTE-COUV (Page de garde UNIQUEMENT, sans attestation) ---
    couv_meta = {
        "cabinet": cab,
        "company_name": company.name,
        "legal_form": company.legal_form,
        "capital_social": float(company.capital_social or 0.0),
        "address": full_addr,
        "siren": company.siren,
        "siret": company.siret,
        "rcs": rcs_label,
        "ape_code": company.ape_code,
        "tva_intracom": company.tva_intracom or "—",
        "activity": getattr(company, "activity_description", "") or f"Activité APE {company.ape_code}",
        "director": getattr(company, "director_name", "") or "Direction Générale",
        "regime_txt": regime_txt,
        "start_date_fr": _fmt_date_fr(fy.start_date),
        "end_date_fr": _fmt_date_fr(fy.end_date),
        "duration_months": duration_months,
        "millesime": eff_millesime,
        "pcg_version": fy.pcg_version,
        "kpis": {
            "total_bilan": total_bilan,
            "total_bilan_n1": total_bilan_n1,
            "ca_ht": ca_ht,
            "ca_ht_n1": ca_ht_n1,
            "res_net": res_net,
            "res_net_n1": res_net_n1,
            "cap_propres": cap_propres,
            "cap_propres_n1": cap_propres_n1,
            "has_n1": bool(stmts_n1),
        },
    }

    plaquette_couv = {
        "summary_value": f"Total Bilan {_eur(total_bilan)}",
        "columns": ["Rubrique", "Identification & Synthèse"],
        "rows": [
            {"code": "ENT", "label": "Dénomination sociale", "cols": [company.name]},
            {"code": "FOR", "label": "Forme juridique & Capital social", "cols": [f"{company.legal_form} au capital de {_eur2(company.capital_social)}"]},
            {"code": "SIE", "label": "Siège social", "cols": [full_addr]},
            {"code": "RCS", "label": "Immatriculation RCS / SIREN / SIRET", "cols": [f"{rcs_label} — SIRET {company.siret}"]},
            {"code": "APE", "label": "Code APE / Activité", "cols": [f"{company.ape_code} — {couv_meta['activity']}"]},
            {"code": "TVA", "label": "N° TVA Intracommunautaire", "cols": [couv_meta["tva_intracom"]]},
            {"code": "REG", "label": "Régime fiscal & Référentiel", "cols": [f"{regime_txt} ({fy.pcg_version})"]},
            {"code": "EXO", "label": "Exercice social", "cols": [f"Du {_fmt_date_fr(fy.start_date)} au {_fmt_date_fr(fy.end_date)} ({duration_months} mois)"]},
            {"code": "BIL", "label": "Total du Bilan", "cols": [_eur2(total_bilan)], "is_total": True},
            {"code": "CA", "label": "Chiffre d'affaires net HT", "cols": [_eur2(ca_ht)]},
            {"code": "RES", "label": "Résultat net comptable", "cols": [_eur2(res_net)], "is_total": True},
            {"code": "CAP", "label": "Capitaux propres à la clôture", "cols": [_eur2(cap_propres)]},
            {"code": "CAB", "label": "Cabinet d'Expertise Comptable", "cols": [f"{cab['cabinet_name']} — {cab['ec_name']}"]},
        ],
        "meta": couv_meta,
    }

    # --- 2. PLAQUETTE-ATTEST (Vraie Attestation de l'Expert-Comptable — Norme NP 2300 CSOEC) ---
    res_nature = "bénéfice" if res_net >= 0 else "perte"
    today_fr = datetime.utcnow().strftime("%d/%m/%Y")

    attest_p1 = (
        f"Dans le cadre de la mission de présentation des comptes annuels qui nous a été confiée par "
        f"la direction de l'entité {company.name} ({company.legal_form}, SIREN {company.siren}, "
        f"sise {full_addr}) pour l'exercice du {_fmt_date_fr(fy.start_date)} au {_fmt_date_fr(fy.end_date)} "
        f"(d'une durée de {duration_months} mois), et conformément aux termes de notre lettre de mission, "
        f"nous avons effectué les diligences prévues par la norme professionnelle du Conseil Supérieur "
        f"de l'Ordre des Experts-Comptables applicable à la mission de présentation des comptes (NP 2300) "
        f"qui ne constitue ni un audit ni un examen limité."
    )
    attest_p2 = (
        "Les comptes annuels ci-joints, qui comportent le bilan, le compte de résultat et l'annexe, "
        "ont été établis conformément aux règles et principes comptables français en vigueur "
        "(Code de commerce et Plan Comptable Général — Règlement ANC n° 2014-03 modifié par le règlement ANC n° 2022-06) "
        "et se caractérisent par les données suivantes :"
    )
    attest_diligences = [
        "Prise de connaissance générale de l'entreprise, de son organisation comptable et de son environnement économique et réglementaire ;",
        "Appréciation de la régularité formelle de la comptabilité, de la tenue des livres obligatoires et de l'existence des pièces justificatives ;",
        "Contrôles par épreuves des soldes significatifs, des rapprochements bancaires, du lettrage des comptes de tiers et des écritures d'inventaire (amortissements, provisions, rattachement des charges et produits) ;",
        "Revue analytique et examen critique de la cohérence et de la vraisemblance d'ensemble des comptes annuels.",
    ]
    attest_conclusion = (
        "Sur la base de nos travaux, nous n'avons pas relevé d'éléments remettant en cause "
        "la cohérence et la vraisemblance des comptes annuels pris dans leur ensemble "
        "tels qu'ils sont joints à la présente attestation."
    )
    attest_responsabilite = (
        "Conformément aux dispositions légales et réglementaires, l'établissement des comptes annuels "
        "ainsi que le respect des obligations comptables, fiscales et sociales relèvent de la responsabilité "
        "exclusive des dirigeants de l'entité."
    )

    attest_meta = {
        "cabinet": cab,
        "mission_label": mission_label,
        "company_name": company.name,
        "legal_form": company.legal_form,
        "siren": company.siren,
        "address": full_addr,
        "start_date_fr": _fmt_date_fr(fy.start_date),
        "end_date_fr": _fmt_date_fr(fy.end_date),
        "duration_months": duration_months,
        "date_emission_fr": today_fr,
        "total_bilan": total_bilan,
        "ca_ht": ca_ht,
        "res_net": res_net,
        "res_nature": res_nature,
        "p1": attest_p1,
        "p2": attest_p2,
        "diligences": attest_diligences,
        "conclusion": attest_conclusion,
        "responsabilite": attest_responsabilite,
    }

    plaquette_attest = {
        "summary_value": f"NP 2300 • Sans observation ({cab['ec_name']})",
        "columns": ["Section", "Contenu officiel (Norme OEC NP 2300)"],
        "rows": [
            {"code": "CADRE", "label": "Cadre de la mission (NP 2300)", "cols": [attest_p1]},
            {"code": "BILAN", "label": "Grandeur 1 — Total du bilan", "cols": [_eur2(total_bilan)], "is_total": True},
            {"code": "CA_HT", "label": "Grandeur 2 — Chiffre d'affaires hors taxes", "cols": [_eur2(ca_ht)], "is_total": True},
            {"code": "RESUL", "label": f"Grandeur 3 — Résultat net comptable ({res_nature})", "cols": [_eur2(res_net)], "is_total": True},
            {"code": "DILIG", "label": "Diligences mises en œuvre", "cols": [" ".join(attest_diligences)]},
            {"code": "OPIN", "label": "Conclusion de l'Expert-Comptable", "cols": [attest_conclusion], "is_total": True},
            {"code": "RESP", "label": "Responsabilité des dirigeants", "cols": [attest_responsabilite]},
            {"code": "SIGN", "label": "Signataire & Inscription OEC", "cols": [f"Fait à {cab['cabinet_city']}, le {today_fr} — {cab['ec_name']} ({cab['ec_title']}, {cab['oec_region']})"]},
        ],
        "meta": attest_meta,
    }

    # --- 3. PLAQUETTE-ANNEXE (Vraie Annexe Légale complète — Notes 1 à 8 + tableaux réels) ---
    # 3.a Immobilisations & Amortissements
    immo_inc_b = float(actif["immobilisations_incorporelles"]["brut"])
    immo_cor_b = float(actif["immobilisations_corporelles"]["brut"])
    immo_fin_b = float(actif["immobilisations_financieres"]["brut"])
    immo_tot_b = round(immo_inc_b + immo_cor_b + immo_fin_b, 2)

    immo_inc_b_n1 = float(actif_n1["immobilisations_incorporelles"]["brut"]) if actif_n1 else immo_inc_b
    immo_cor_b_n1 = float(actif_n1["immobilisations_corporelles"]["brut"]) if actif_n1 else immo_cor_b
    immo_fin_b_n1 = float(actif_n1["immobilisations_financieres"]["brut"]) if actif_n1 else immo_fin_b
    immo_tot_b_n1 = round(immo_inc_b_n1 + immo_cor_b_n1 + immo_fin_b_n1, 2)

    amort_inc = float(actif["immobilisations_incorporelles"]["amort"])
    amort_cor = float(actif["immobilisations_corporelles"]["amort"])
    amort_tot = round(amort_inc + amort_cor, 2)
    amort_inc_n1 = float(actif_n1["immobilisations_incorporelles"]["amort"]) if actif_n1 else max(0.0, round(amort_inc - _sum_bal_debit(bal, ("68111",)), 2))
    amort_cor_n1 = float(actif_n1["immobilisations_corporelles"]["amort"]) if actif_n1 else max(0.0, round(amort_cor - _sum_bal_debit(bal, ("68112",)), 2))
    dot_amort = float(cr["dotations_amortissements"])

    def _split_mv(n1_val: float, n_val: float) -> tuple[float, float]:
        diff = round(n_val - n1_val, 2)
        return (diff, 0.0) if diff >= 0 else (0.0, abs(diff))

    inc_aug, inc_dim = _split_mv(immo_inc_b_n1, immo_inc_b)
    cor_aug, cor_dim = _split_mv(immo_cor_b_n1, immo_cor_b)
    fin_aug, fin_dim = _split_mv(immo_fin_b_n1, immo_fin_b)
    tot_aug = round(inc_aug + cor_aug + fin_aug, 2)
    tot_dim = round(inc_dim + cor_dim + fin_dim, 2)

    # 3.b Créances & Dettes (échéances)
    cre_clients = float(actif["creances_clients"])
    cre_fisc_soc = float(actif["creances_fiscales_sociales"])
    cre_autres = float(actif.get("autres_creances", 0.0))
    cca = max(float(actif["charges_constatees_avance"]), max(0.0, _sum_bal_debit(bal, ("486",))))
    tot_creances = round(cre_clients + cre_fisc_soc + cre_autres + cca, 2)

    det_fin = float(passif["dettes_financieres"])
    loan_due, det_fin_open = _loan_due_dates(db, company.id, fy, det_fin)
    det_fin_1y, det_fin_1_5, det_fin_gt5 = loan_due["moins_1_an"], loan_due["de_1_a_5_ans"], loan_due["plus_5_ans"]
    det_fourn = float(passif["dettes_fournisseurs"])
    det_fisc_soc = round(float(passif["dettes_sociales"]) + float(passif["dettes_fiscales"]), 2)
    det_banque = float(passif["concours_bancaires"])
    pca = max(float(passif.get("produits_constates_avance", 0.0)), max(0.0, _sum_bal_credit(bal, ("487",))))
    tot_dettes_echeances = round(det_fin + det_fourn + det_fisc_soc + det_banque + pca, 2)

    # 3.c Capitaux propres variation N-1 -> N
    cap_soc_n = float(passif["capital_social"])
    cap_soc_n1 = float(passif_n1["capital_social"]) if passif_n1 else cap_soc_n
    reserves_n = float(passif["reserves"])
    reserves_n1 = float(passif_n1["reserves"]) if passif_n1 else reserves_n
    ran_n = float(passif["report_a_nouveau"])
    ran_n1 = float(passif_n1["report_a_nouveau"]) if passif_n1 else ran_n
    res_ex_n = float(passif["resultat_exercice"])
    res_ex_n1 = float(passif_n1["resultat_exercice"]) if passif_n1 else 0.0
    regl_n = round(float(passif["subventions_investissement"]) + float(passif["provisions_reglementees"]), 2)
    regl_n1 = round(float(passif_n1["subventions_investissement"]) + float(passif_n1["provisions_reglementees"]), 2) if passif_n1 else regl_n
    tot_cp_n1 = round(cap_soc_n1 + reserves_n1 + ran_n1 + res_ex_n1 + regl_n1, 2)
    tot_cp_n = round(cap_soc_n + reserves_n + ran_n + res_ex_n + regl_n, 2)

    # 3.d Provisions, Dépréciations & Régularisations (CCA, PCA, FAE, FNP)
    prov_rc = float(passif["provisions_risques_charges"])
    prov_rc_n1 = float(passif_n1["provisions_risques_charges"]) if passif_n1 else 0.0
    deprec_act = round(max(0.0, _sum_bal_credit(bal, ("29", "39", "49"))), 2)
    deprec_act_n1 = round(max(0.0, _sum_bal_credit(bal_n1, ("29", "39", "49"))), 2) if bal_n1 else 0.0
    dot_prov = round(max(0.0, _sum_bal_debit(bal, ("6815", "6816", "6817", "686", "687"))), 2)
    rep_prov = round(max(0.0, _sum_bal_credit(bal, ("781", "786", "787"))), 2)

    fae = round(max(0.0, _sum_bal_debit(bal, ("418",))), 2)
    autres_par = round(max(0.0, _sum_bal_debit(bal, ("4098", "4487", "4687", "5187"))), 2)
    fnp = round(max(0.0, _sum_bal_credit(bal, ("408",))), 2)
    cap_soc_fisc = round(max(0.0, _sum_bal_credit(bal, ("428", "438", "4486", "1688"))), 2)

    # 3.e Ventilation CA & Personnel
    ca_march = round(max(0.0, _sum_bal_credit(bal, ("707",))), 2)
    ca_biens = round(max(0.0, _sum_bal_credit(bal, ("701", "702", "703"))), 2)
    ca_serv = round(max(0.0, _sum_bal_credit(bal, ("706", "704", "705"))), 2)
    ca_annex = round(max(0.0, _sum_bal_credit(bal, ("708",))) - max(0.0, _sum_bal_debit(bal, ("709",))), 2)
    if round(ca_march + ca_biens + ca_serv + ca_annex, 2) == 0.0 and ca_ht > 0:
        ca_serv = ca_ht

    ca_march_n1 = round(max(0.0, _sum_bal_credit(bal_n1, ("707",))), 2) if bal_n1 else 0.0
    ca_biens_n1 = round(max(0.0, _sum_bal_credit(bal_n1, ("701", "702", "703"))), 2) if bal_n1 else 0.0
    ca_serv_n1 = round(max(0.0, _sum_bal_credit(bal_n1, ("706", "704", "705"))), 2) if bal_n1 else ca_ht_n1
    ca_annex_n1 = round(max(0.0, _sum_bal_credit(bal_n1, ("708",))) - max(0.0, _sum_bal_debit(bal_n1, ("709",))), 2) if bal_n1 else 0.0

    salaires_bruts = round(max(0.0, _sum_bal_debit(bal, ("641", "644"))), 2)
    charges_soc = round(max(0.0, _sum_bal_debit(bal, ("645", "646", "647", "648"))), 2)
    autres_personnel = round(float(cr["charges_personnel"]) - salaires_bruts - charges_soc, 2)
    effectif = int(adj.get("effectif_moyen", 0) or 0)
    credit_bail_compta = round(max(0.0, _sum_bal_debit(bal, ("612",))), 2)
    leasings_ov = get_leasings_overview(db, company.id, fy.id)
    leasing_summary = leasings_ov["summary"]
    leasing_contracts = leasings_ov["contracts"]
    credit_bail = round(max(credit_bail_compta, float(leasing_summary.get("total_rent_fy", 0.0))), 2)

    ca_var_txt = (
        f"en évolution de {((ca_ht - ca_ht_n1) / ca_ht_n1 * 100):+.1f} % par rapport à l'exercice précédent ({_eur2(ca_ht_n1)})"
        if ca_ht_n1 > 0
        else "au titre du présent exercice"
    )

    annexe_meta = {
        "cabinet": cab,
        "company_name": company.name,
        "legal_form": company.legal_form,
        "capital_social": cap_soc_n,
        "siren": company.siren,
        "siret": company.siret,
        "rcs": rcs_label,
        "ape_code": company.ape_code,
        "address": full_addr,
        "start_date_fr": _fmt_date_fr(fy.start_date),
        "end_date_fr": _fmt_date_fr(fy.end_date),
        "duration_months": duration_months,
        "pcg_version": fy.pcg_version,
        "total_bilan": total_bilan,
        "ca_ht": ca_ht,
        "res_net": res_net,
        "res_nature": res_nature,
        "ca_var_txt": ca_var_txt,
        "anc_2022_06_note": (
            "Première application / application du règlement ANC n° 2022-06 relatif à la modernisation des états financiers : "
            "suppression de la technique des transferts de charges (comptes 79x) et redéfinition stricte du résultat exceptionnel "
            "limité aux produits et charges directement liés à un événement majeur et inhabituel ; reclassement des cessions "
            "d'immobilisations dans le résultat d'exploitation (comptes 657 / 757)."
        ),
        "immo_rows": [
            ["Immobilisations incorporelles (20x)", _eur2(immo_inc_b_n1), _eur2(inc_aug), _eur2(inc_dim), _eur2(immo_inc_b)],
            ["Immobilisations corporelles (21x)", _eur2(immo_cor_b_n1), _eur2(cor_aug), _eur2(cor_dim), _eur2(immo_cor_b)],
            ["Immobilisations financières (26x/27x)", _eur2(immo_fin_b_n1), _eur2(fin_aug), _eur2(fin_dim), _eur2(immo_fin_b)],
            ["TOTAL IMMOBILISATIONS BRUTES", _eur2(immo_tot_b_n1), _eur2(tot_aug), _eur2(tot_dim), _eur2(immo_tot_b)],
        ],
        "amort_rows": [
            ["Amortissements incorporelles (280)", _eur2(amort_inc_n1), _eur2(max(0.0, round(amort_inc - amort_inc_n1, 2))), _eur2(amort_inc), _eur2(max(0.0, round(immo_inc_b - amort_inc, 2)))],
            ["Amortissements corporelles (281)", _eur2(amort_cor_n1), _eur2(max(0.0, round(amort_cor - amort_cor_n1, 2))), _eur2(amort_cor), _eur2(max(0.0, round(immo_cor_b - amort_cor, 2)))],
            ["Immobilisations financières (non amort.)", _eur2(0.0), _eur2(0.0), _eur2(0.0), _eur2(immo_fin_b)],
            ["TOTAL AMORTISSEMENTS & VNC", _eur2(round(amort_inc_n1 + amort_cor_n1, 2)), _eur2(dot_amort), _eur2(amort_tot), _eur2(max(0.0, round(immo_tot_b - amort_tot, 2)))],
        ],
        "assets_detail": [
            [
                a.name,
                a.asset_account,
                _fmt_date_fr(a.acquisition_date),
                f"{a.useful_life_years} ans ({a.method.capitalize()})",
                _eur2(a.acquisition_value),
            ]
            for a in assets[:12]
        ],
        "assets_total_count": len(assets),
        "creances_rows": [
            ["Clients et comptes rattachés (411)", _eur2(cre_clients), _eur2(cre_clients), _eur2(0.0)],
            ["État — TVA, IS et autres créances fiscales/sociales (44x)", _eur2(cre_fisc_soc), _eur2(cre_fisc_soc), _eur2(0.0)],
            ["Autres créances d'exploitation et diverses (46x)", _eur2(cre_autres), _eur2(cre_autres), _eur2(0.0)],
            ["Charges constatées d'avance (486)", _eur2(cca), _eur2(cca), _eur2(0.0)],
            ["TOTAL DES CRÉANCES", _eur2(tot_creances), _eur2(tot_creances), _eur2(0.0)],
        ],
        "dettes_rows": [
            *([["Emprunts, d'après leur tableau (16x)", _eur2(sum(loan_due.values())), _eur2(det_fin_1y), _eur2(det_fin_1_5), _eur2(det_fin_gt5)]] if any(loan_due.values()) else []),
            *([["Emprunts et dettes financières, échéance à préciser", _eur2(det_fin_open), _TO_FILL, _TO_FILL, _TO_FILL]] if det_fin_open else []),
            ["Dettes fournisseurs et comptes rattachés (401)", _eur2(det_fourn), _eur2(det_fourn), _eur2(0.0), _eur2(0.0)],
            ["Dettes fiscales et sociales (42x / 43x / 44x)", _eur2(det_fisc_soc), _eur2(det_fisc_soc), _eur2(0.0), _eur2(0.0)],
            ["Découverts et concours bancaires", _eur2(det_banque), _eur2(det_banque), _eur2(0.0), _eur2(0.0)],
            ["Produits constatés d'avance (487)", _eur2(pca), _eur2(pca), _eur2(0.0), _eur2(0.0)],
            ["TOTAL DES DETTES", _eur2(tot_dettes_echeances), *(
                [_TO_FILL] * 3 if det_fin_open else [_eur2(round(tot_dettes_echeances - det_fin_1_5 - det_fin_gt5, 2)), _eur2(det_fin_1_5), _eur2(det_fin_gt5)]
            )],
        ],
        "loans_detail": [
            [
                ln.name,
                ln.lender,
                _fmt_date_fr(ln.start_date),
                f"{ln.annual_rate:.2f} % / {ln.duration_months} mois",
                _eur2(ln.principal),
            ]
            for ln in loans[:8]
        ],
        "cp_rows": [
            ["Capital social (101)", _eur2(cap_soc_n1), _eur2(round(cap_soc_n - cap_soc_n1, 2)), _eur2(cap_soc_n)],
            ["Réserve légale & Autres réserves (106)", _eur2(reserves_n1), _eur2(round(reserves_n - reserves_n1, 2)), _eur2(reserves_n)],
            ["Report à nouveau (110 / 119)", _eur2(ran_n1), _eur2(round(ran_n - ran_n1, 2)), _eur2(ran_n)],
            ["Résultat de l'exercice (120 / 129)", _eur2(res_ex_n1), _eur2(round(res_ex_n - res_ex_n1, 2)), _eur2(res_ex_n)],
            *([["Subventions d'investissement et provisions réglementées (13 / 14)", _eur2(regl_n1), _eur2(round(regl_n - regl_n1, 2)), _eur2(regl_n)]] if regl_n or regl_n1 else []),
            ["TOTAL CAPITAUX PROPRES", _eur2(tot_cp_n1), _eur2(round(tot_cp_n - tot_cp_n1, 2)), _eur2(tot_cp_n)],
        ],
        "associates": associates,
        "provisions_rows": [
            ["Provisions pour risques et charges (15x)", _eur2(prov_rc_n1), _eur2(dot_prov), _eur2(rep_prov), _eur2(prov_rc)],
            ["Dépréciations des actifs (29x / 39x / 49x)", _eur2(deprec_act_n1), _eur2(max(0.0, round(deprec_act - deprec_act_n1, 2))), _eur2(max(0.0, round(deprec_act_n1 - deprec_act, 2))), _eur2(deprec_act)],
            ["TOTAL PROVISIONS & DÉPRÉCIATIONS", _eur2(round(prov_rc_n1 + deprec_act_n1, 2)), _eur2(round(dot_prov + max(0.0, deprec_act - deprec_act_n1), 2)), _eur2(round(rep_prov + max(0.0, deprec_act_n1 - deprec_act), 2)), _eur2(round(prov_rc + deprec_act, 2))],
        ],
        "reguls_rows": [
            ["Produits à recevoir — Clients factures à établir (418)", _eur2(fae)],
            ["Autres produits à recevoir (4098 / 4487 / 5187)", _eur2(autres_par)],
            ["Charges constatées d'avance — CCA (486)", _eur2(cca)],
            ["Charges à payer — Fournisseurs factures non parvenues (408)", _eur2(fnp)],
            ["Charges à payer — Dettes sociales & fiscales provisionnées (428 / 438 / 4486)", _eur2(cap_soc_fisc)],
            ["Produits constatés d'avance — PCA (487)", _eur2(pca)],
        ],
        "ca_rows": [
            ["Ventes de marchandises (707)", _eur2(ca_march), _eur2(ca_march_n1)],
            ["Production vendue — Biens (701)", _eur2(ca_biens), _eur2(ca_biens_n1)],
            ["Production vendue — Prestations de services (706)", _eur2(ca_serv), _eur2(ca_serv_n1)],
            ["Produits des activités annexes & RRR (708 / 709)", _eur2(ca_annex), _eur2(ca_annex_n1)],
            ["TOTAL CHIFFRE D'AFFAIRES NET HT", _eur2(ca_ht), _eur2(ca_ht_n1)],
        ],
        "personnel_rows": [
            ["Effectif moyen salarié de l'exercice", f"{effectif} ETP"],
            ["Salaires et traitements bruts (641 / 644)", _eur2(salaires_bruts)],
            ["Charges sociales et organismes sociaux (645 / 647)", _eur2(charges_soc)],
            *([["Autres charges de personnel (64)", _eur2(autres_personnel)]] if autres_personnel else []),
            ["TOTAL CHARGES DE PERSONNEL", _eur2(float(cr["charges_personnel"]))],
        ],
        "is_rows": [
            *([step["libelle"], _eur2(step["montant"])] for step in passage),
            ["Impôt sur les sociétés au taux réduit PME (15 %)", _eur2(is_calc["is_15"])],
            ["Impôt sur les sociétés au taux normal (25 %)", _eur2(is_calc["is_25"])],
            ["TOTAL IMPÔT SUR LES SOCIÉTÉS DÛ", _eur2(is_calc["is_total"])],
        ],
        "credit_bail": credit_bail,
        "leasing_summary": leasing_summary,
        "leasing_contracts": leasing_contracts,
        "effectif": effectif,
        # Totaux des tableaux, en nombres : la relecture les compare au bilan et au compte de résultat
        "totaux": {
            "immobilisations": immo_tot_b, "variation_amortissements": round(amort_tot - amort_inc_n1 - amort_cor_n1, 2), "capitaux_propres": tot_cp_n, "dettes": tot_dettes_echeances,
            "chiffre_affaires": round(ca_march + ca_biens + ca_serv + ca_annex, 2), "dettes_echeance_a_preciser": det_fin_open,
        },
    }

    plaquette_annexe = {
        "summary_value": f"8 notes légales • PCG ANC 2022-06 ({len(assets)} immo., {len(loans)} emp.)",
        "columns": ["Note", "Intitulé réglementaire & Données chiffrées"],
        "rows": [
            {"code": "PREA", "label": "Préambule — Identification & Cadre légal", "cols": [f"{company.name} ({company.legal_form}, {rcs_label}) • Exercice du {_fmt_date_fr(fy.start_date)} au {_fmt_date_fr(fy.end_date)} ({duration_months} mois) • Total Bilan {_eur2(total_bilan)}, CA HT {_eur2(ca_ht)}, Résultat net {_eur2(res_net)}."]},
            {"code": "N1", "label": "Note 1 — Faits caractéristiques & Événements postérieurs", "cols": [f"Chiffre d'affaires {_eur2(ca_ht)} ({ca_var_txt}). {annexe_meta['anc_2022_06_note']} Aucun événement post-clôture ne remet en cause la continuité d'exploitation."]},
            {"code": "N2", "label": "Note 2 — Règles et méthodes comptables (art. 831-1 PCG)", "cols": ["Conventions générales (continuité d'exploitation, permanence des méthodes, indépendance des exercices, prudence, coût historique). Immobilisations au coût d'acquisition amorties en linéaire (3 à 10 ans). Créances/dettes à la valeur nominale. Résultat exceptionnel conforme ANC 2022-06."]},
            {"code": "N3", "label": "Note 3 — Immobilisations, Amortissements & VNC", "cols": [f"Brut clôture {_eur2(immo_tot_b)} (Incorp. {_eur2(immo_inc_b)}, Corp. {_eur2(immo_cor_b)}, Fin. {_eur2(immo_fin_b)}) • Amort. cumulés {_eur2(amort_tot)} (Dotations {_eur2(dot_amort)}) • VNC {_eur2(max(0.0, round(immo_tot_b - amort_tot, 2)))} ({len(assets)} bien(s) suivis)."], "is_total": True},
            {"code": "N4", "label": "Note 4 — Échéances des Créances & Dettes (art. R.123-196)", "cols": [f"Créances brutes {_eur2(tot_creances)} (Clients {_eur2(cre_clients)}, Fisc./Soc. {_eur2(cre_fisc_soc)}, CCA {_eur2(cca)}) — 100 % ≤ 1 an. Dettes {_eur2(tot_dettes_echeances)} (Emprunts {_eur2(det_fin)}, Fournisseurs {_eur2(det_fourn)}, Fisc./Soc. {_eur2(det_fisc_soc)}, PCA {_eur2(pca)}) dont {_eur2(round(det_fin_1_5 + det_fin_gt5, 2))} > 1 an{f" et {_eur2(det_fin_open)} d'échéance à préciser" if det_fin_open else ""} ({len(loans)} emprunt(s))."], "is_total": True},
            {"code": "N5", "label": "Note 5 — Capital Social & Variation des Capitaux Propres", "cols": [f"Capitaux propres : {_eur2(tot_cp_n1)} (N-1) → {_eur2(tot_cp_n)} (N) — Capital {_eur2(cap_soc_n)}, Réserves {_eur2(reserves_n)}, RAN {_eur2(ran_n)}, Résultat {_eur2(res_ex_n)}."]},
            {"code": "N6", "label": "Note 6 — Provisions, Dépréciations & Régularisations", "cols": [f"Provisions risques/charges {_eur2(prov_rc)}, Dépréciations {_eur2(deprec_act)} • FAE (418) {_eur2(fae)}, CCA (486) {_eur2(cca)}, FNP (408) {_eur2(fnp)}, CAP sociales/fiscales {_eur2(cap_soc_fisc)}, PCA (487) {_eur2(pca)}."]},
            {"code": "N7", "label": "Note 7 — Ventilation CA HT, Effectif Moyen & Personnel", "cols": [f"CA HT {_eur2(ca_ht)} (Marchandises {_eur2(ca_march)}, Biens {_eur2(ca_biens)}, Services {_eur2(ca_serv)}, Annexes {_eur2(ca_annex)}) • Effectif moyen : {effectif} ETP • Charges de personnel : {_eur2(float(cr["charges_personnel"]))}."]},
            {"code": "N8", "label": "Note 8 — Fiscalité (IS), Engagements Hors Bilan & IDR", "cols": [f"Résultat fiscal {_eur2(res_fisc)} → IS dû {_eur2(is_calc['is_total'])} (15 % : {_eur2(is_calc['is_15'])} ; 25 % : {_eur2(is_calc['is_25'])}) • Crédit-bail : {_eur2(credit_bail)} (engagements restants {_eur2(leasing_summary.get('total_off_balance_commitment', 0.0))} sur {leasing_summary.get('contracts_count', 0)} contrat(s)) • IDR : engagement non significatif au regard de l'ancienneté et de l'effectif ({effectif} ETP)."], "is_total": True},
        ],
        "meta": annexe_meta,
    }

    return {
        "PLAQUETTE-COUV": plaquette_couv,
        "PLAQUETTE-ATTEST": plaquette_attest,
        "PLAQUETTE-ANNEXE": plaquette_annexe,
    }


# ==============================================================================
# RENDUS PDF ÉDITORIAUX HAUT DE GAMME (ReportLab)
# ==============================================================================

def _styled_table(
    headers: List[str],
    rows: List[List[str]],
    col_widths: List[float],
    bold_last: bool = False,
    cell_style: ParagraphStyle = None,
    bold_style: ParagraphStyle = None,
) -> Table:
    tbl_data = [[Paragraph(f"<b>{_esc(h)}</b>", bold_style) for h in headers]]
    for r_i, row in enumerate(rows):
        is_last_total = bold_last and (r_i == len(rows) - 1)
        st = bold_style if is_last_total else cell_style
        cells = []
        for c_i, val in enumerate(row):
            s_val = str(val)
            align = 2 if (c_i > 0 and ("€" in s_val or "%" in s_val or s_val.endswith("ETP"))) else 0
            cells.append(Paragraph(_esc(s_val), ParagraphStyle(f"c_{r_i}_{c_i}", parent=st, alignment=align)))
        tbl_data.append(cells)

    tbl = Table(tbl_data, colWidths=col_widths, repeatRows=1)
    cmds = [
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER_GRAY),
        ("BOX", (0, 0), (-1, -1), 0.85, FOREST),
        ("BACKGROUND", (0, 0), (-1, 0), PISTACHE_BG),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4.5),
    ]
    if bold_last and rows:
        cmds.append(("BACKGROUND", (0, len(rows)), (-1, len(rows)), PISTACHE_LIGHT))
    tbl.setStyle(TableStyle(cmds))
    return tbl


def render_page_de_garde_pdf(
    story: list,
    form_obj: dict,
    co: dict,
    fy: dict,
    selected_forms: List[dict],
    base_styles,
) -> None:
    """Rend une vraie Page de Garde éditoriale de Plaquette Comptable Annuelle (sans attestation)."""
    meta = form_obj.get("meta") or {}
    cab = meta.get("cabinet") or {}
    kpis = meta.get("kpis") or {}

    p_white_sm = ParagraphStyle("cg_ws", parent=base_styles["Normal"], fontName="Helvetica", fontSize=8, leading=10.5, textColor=colors.HexColor("#d9f99d"))
    p_white_lg = ParagraphStyle("cg_wl", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=12, leading=15, textColor=colors.white)
    p_center_tag = ParagraphStyle("cg_tag", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=10, leading=13, alignment=1, textColor=PISTACHE_ACCENT)
    p_center_h1 = ParagraphStyle("cg_h1", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=22, leading=26, alignment=1, textColor=FOREST)
    p_center_co = ParagraphStyle("cg_co", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=16, leading=20, alignment=1, textColor=FOREST)
    p_center_sub = ParagraphStyle("cg_sub", parent=base_styles["Normal"], fontName="Helvetica", fontSize=9.5, leading=13, alignment=1, textColor=TEXT_MUTED)
    p_lbl = ParagraphStyle("cg_lbl", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10.5, textColor=FOREST)
    p_val = ParagraphStyle("cg_val", parent=base_styles["Normal"], fontName="Helvetica", fontSize=8.5, leading=11, textColor=TEXT_DARK)
    p_kpi_t = ParagraphStyle("cg_kt", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=7.5, leading=9.5, alignment=1, textColor=TEXT_MUTED)
    p_foot = ParagraphStyle("cg_ft", parent=base_styles["Normal"], fontName="Helvetica", fontSize=7, leading=9, alignment=1, textColor=TEXT_MUTED)

    # 1. Bandeau Cabinet en haut de page
    cab_hdr = Table(
        [[
            Paragraph(
                f"<b>{_esc(cab.get('cabinet_name', 'CABINET D’EXPERTISE COMPTABLE'))}</b><br/>"
                f"<font size='7.5' color='#d9f99d'>{_esc(cab.get('oec_region', 'Ordre des Experts-Comptables'))}</font>",
                p_white_lg,
            ),
            Paragraph(
                f"PLAQUETTE ANNUELLE<br/>Millésime {fy['millesime']}",
                ParagraphStyle("cg_wr", parent=p_white_sm, alignment=2, fontName="Helvetica-Bold"),
            ),
        ]],
        colWidths=[136 * mm, 50 * mm],
    )
    cab_hdr.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), FOREST),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(cab_hdr)
    story.append(Spacer(1, 7 * mm))

    # 2. Cartouche Central — COMPTES ANNUELS + Entreprise
    hero_rows = [
        [Paragraph("DOSSIER DE SYNTHÈSE FINANCIÈRE ET FISCALE", p_center_tag)],
        [Paragraph("COMPTES ANNUELS", p_center_h1)],
        [Paragraph(
            f"<b>Exercice du {_esc(meta.get('start_date_fr', fy['start_date']))} "
            f"au {_esc(meta.get('end_date_fr', fy['end_date']))}</b> "
            f"({meta.get('duration_months', 12)} mois)",
            p_center_sub,
        )],
        [Spacer(1, 3 * mm)],
        [Paragraph(_esc(co["name"]).upper(), p_center_co)],
        [Paragraph(
            f"{_esc(co['legal_form'])} au capital de {_eur2(meta.get('capital_social', 0.0))}<br/>"
            f"{_esc(meta.get('address', ''))}<br/>"
            f"<b>{_esc(meta.get('rcs', ''))}</b> • SIRET {_esc(co['siret'])} • APE {_esc(co['ape_code'])}",
            p_center_sub,
        )],
    ]
    hero_tbl = Table(hero_rows, colWidths=[186 * mm])
    hero_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1.4, FOREST),
        ("BACKGROUND", (0, 0), (-1, -1), PISTACHE_LIGHT),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (0, 0), 10),
        ("BOTTOMPADDING", (0, -1), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(hero_tbl)
    story.append(Spacer(1, 5.5 * mm))

    # 3. Quatre Chiffres Clés de l'Exercice
    has_n1 = bool(kpis.get("has_n1"))
    kpi_cells = [
        Paragraph(
            f"TOTAL DU BILAN<br/><font size='11' color='#14291a'><b>{_eur2(kpis.get('total_bilan', 0.0))}</b></font>"
            + (f"<br/><font size='6.8' color='#6b7280'>N-1 : {_eur2(kpis.get('total_bilan_n1', 0.0))}</font>" if has_n1 else ""),
            p_kpi_t,
        ),
        Paragraph(
            f"CHIFFRE D'AFFAIRES HT<br/><font size='11' color='#14291a'><b>{_eur2(kpis.get('ca_ht', 0.0))}</b></font>"
            + (f"<br/><font size='6.8' color='#6b7280'>N-1 : {_eur2(kpis.get('ca_ht_n1', 0.0))}</font>" if has_n1 else ""),
            p_kpi_t,
        ),
        Paragraph(
            f"RÉSULTAT NET<br/><font size='11' color='#14291a'><b>{_eur2(kpis.get('res_net', 0.0))}</b></font>"
            + (f"<br/><font size='6.8' color='#6b7280'>N-1 : {_eur2(kpis.get('res_net_n1', 0.0))}</font>" if has_n1 else ""),
            p_kpi_t,
        ),
        Paragraph(
            f"CAPITAUX PROPRES<br/><font size='11' color='#14291a'><b>{_eur2(kpis.get('cap_propres', 0.0))}</b></font>"
            + (f"<br/><font size='6.8' color='#6b7280'>N-1 : {_eur2(kpis.get('cap_propres_n1', 0.0))}</font>" if has_n1 else ""),
            p_kpi_t,
        ),
    ]
    kpi_tbl = Table([kpi_cells], colWidths=[46.5 * mm] * 4)
    kpi_tbl.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.7, BORDER_GRAY),
        ("BOX", (0, 0), (-1, -1), 1.0, FOREST),
        ("BACKGROUND", (0, 0), (-1, -1), colors.white),
        ("TOPPADDING", (0, 0), (-1, -1), 6.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6.5),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(kpi_tbl)
    story.append(Spacer(1, 5.5 * mm))

    # 4. Fiche Signalétique Juridique & Fiscale
    info_data = [
        [Paragraph("<b>IDENTIFICATION JURIDIQUE ET FISCALE</b>", p_lbl), Paragraph("", p_lbl)],
        [Paragraph("Activité principale", p_lbl), Paragraph(_esc(meta.get("activity", "—")), p_val)],
        [Paragraph("Dirigeant / Représentant légal", p_lbl), Paragraph(_esc(meta.get("director", "—")), p_val)],
        [Paragraph("Régime fiscal & ROF", p_lbl), Paragraph(f"{_esc(meta.get('regime_txt', ''))} — ROF IS : {_esc(co.get('rof_is', 'IS1'))}", p_val)],
        [Paragraph("N° TVA Intracommunautaire", p_lbl), Paragraph(_esc(meta.get("tva_intracom", "—")), p_val)],
        [Paragraph("Référentiel comptable", p_lbl), Paragraph(f"Plan Comptable Général — Règlement ANC n° 2014-03 modifié ANC n° 2022-06 ({_esc(fy['pcg_version'])})", p_val)],
    ]
    info_tbl = Table(info_data, colWidths=[56 * mm, 130 * mm])
    info_tbl.setStyle(TableStyle([
        ("SPAN", (0, 0), (1, 0)),
        ("BACKGROUND", (0, 0), (1, 0), PISTACHE_BG),
        ("GRID", (0, 0), (-1, -1), 0.45, BORDER_GRAY),
        ("BOX", (0, 0), (-1, -1), 0.85, FOREST),
        ("TOPPADDING", (0, 0), (-1, -1), 3.2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2),
        ("LEFTPADDING", (0, 0), (-1, -1), 5.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5.5),
    ]))
    story.append(info_tbl)
    story.append(Spacer(1, 5.5 * mm))

    # 5. Sommaire exhaustif de la Plaquette (TOUS les numéros de feuillets, sans jamais tronquer)
    n_forms = len(selected_forms)
    p_som_t = ParagraphStyle("cg_st", parent=p_val, fontSize=7.0, leading=8.6)
    p_som_c = ParagraphStyle("cg_sc", parent=p_val, fontSize=6.7, leading=8.6, alignment=2, fontName="Helvetica-Bold", textColor=FOREST)

    if n_forms <= 10:
        sommaire_rows = [[
            Paragraph(f"<b>SOMMAIRE DU DOSSIER ({n_forms} feuillet{'s' if n_forms > 1 else ''})</b>", p_lbl),
            Paragraph("<b>N° / Réf.</b>", ParagraphStyle("sr", parent=p_lbl, alignment=2)),
        ]]
        for i, sf in enumerate(selected_forms, start=1):
            sommaire_rows.append([
                Paragraph(f"{i}. {_esc(sf['title'])}", p_val),
                Paragraph(_esc(sf["code"]), ParagraphStyle("sc", parent=p_val, alignment=2, fontName="Helvetica-Bold", textColor=FOREST)),
            ])
        som_tbl = Table(sommaire_rows, colWidths=[144 * mm, 42 * mm], repeatRows=1)
        som_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), PISTACHE_BG),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, FOREST),
            ("LINEBELOW", (0, 1), (-1, -2), 0.3, BORDER_GRAY),
            ("BOX", (0, 0), (-1, -1), 0.85, FOREST),
            ("TOPPADDING", (0, 0), (-1, -1), 3.0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.0),
            ("LEFTPADDING", (0, 0), (-1, -1), 5.5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5.5),
        ]))
    else:
        # Présentation exhaustive en 2 colonnes équilibrées pour afficher 100 % des feuillets sur la Page de garde
        half = (n_forms + 1) // 2
        sommaire_rows = [[
            Paragraph(f"<b>SOMMAIRE DU DOSSIER ({n_forms} feuillets)</b>", p_lbl),
            Paragraph("<b>N°</b>", ParagraphStyle("sr1", parent=p_lbl, alignment=2)),
            Paragraph("<b>Suite du sommaire</b>", p_lbl),
            Paragraph("<b>N°</b>", ParagraphStyle("sr2", parent=p_lbl, alignment=2)),
        ]]
        for row_i in range(half):
            left_idx = row_i
            right_idx = row_i + half
            lf = selected_forms[left_idx]
            l_title = Paragraph(f"<b>{left_idx + 1}.</b> {_esc(lf['title'])}", p_som_t)
            l_code = Paragraph(_esc(lf["code"]), p_som_c)
            if right_idx < n_forms:
                rf = selected_forms[right_idx]
                r_title = Paragraph(f"<b>{right_idx + 1}.</b> {_esc(rf['title'])}", p_som_t)
                r_code = Paragraph(_esc(rf["code"]), p_som_c)
            else:
                r_title = Paragraph("", p_som_t)
                r_code = Paragraph("", p_som_c)
            sommaire_rows.append([l_title, l_code, r_title, r_code])

        som_tbl = Table(sommaire_rows, colWidths=[64 * mm, 29 * mm, 64 * mm, 29 * mm], repeatRows=1)
        som_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), PISTACHE_BG),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, FOREST),
            ("LINEBELOW", (0, 1), (-1, -2), 0.25, BORDER_GRAY),
            ("LINEBEFORE", (2, 0), (2, -1), 0.6, BORDER_GRAY),
            ("BOX", (0, 0), (-1, -1), 0.85, FOREST),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 2.2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
    story.append(som_tbl)
    story.append(Spacer(1, 5.5 * mm))

    story.append(
        Paragraph(
            f"Document établi par <b>{_esc(cab.get('cabinet_name', 'Cabinet ZLCompta'))}</b> — "
            f"SIRET {_esc(cab.get('cabinet_siret', ''))} — Édité le {datetime.utcnow().strftime('%d/%m/%Y')}.<br/>"
            f"<i>Comptes annuels présentés conformément aux dispositions du Code de commerce et du Plan Comptable Général.</i>",
            p_foot,
        )
    )


def render_attestation_ec_pdf(
    story: list,
    form_obj: dict,
    co: dict,
    fy: dict,
    base_styles,
) -> None:
    """Rend la vraie Attestation officielle de l'Expert-Comptable (Norme OEC NP 2300)."""
    meta = form_obj.get("meta") or {}
    cab = meta.get("cabinet") or {}

    p_hdr_l = ParagraphStyle("at_hl", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=colors.white)
    p_hdr_r = ParagraphStyle("at_hr", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10.5, alignment=2, textColor=colors.HexColor("#d9f99d"))
    p_title = ParagraphStyle("at_t", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=14, leading=18, alignment=1, textColor=FOREST)
    p_sub = ParagraphStyle("at_sub", parent=base_styles["Normal"], fontName="Helvetica-Oblique", fontSize=8.5, leading=11.5, alignment=1, textColor=TEXT_MUTED)
    p_body = ParagraphStyle("at_b", parent=base_styles["Normal"], fontName="Helvetica", fontSize=9.5, leading=14, alignment=4, textColor=TEXT_DARK)
    p_bullet = ParagraphStyle("at_bl", parent=base_styles["Normal"], fontName="Helvetica", fontSize=9, leading=13, leftIndent=12, firstLineIndent=-8, textColor=TEXT_DARK)
    p_sec = ParagraphStyle("at_sec", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=9.5, leading=12.5, textColor=FOREST)
    p_conc = ParagraphStyle("at_cn", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=9.5, leading=14, alignment=4, textColor=FOREST)
    p_fig_l = ParagraphStyle("at_fl", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=9.5, leading=13, textColor=FOREST)
    p_fig_r = ParagraphStyle("at_fr", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=10.5, leading=13, alignment=2, textColor=FOREST)
    p_sign = ParagraphStyle("at_sg", parent=base_styles["Normal"], fontName="Helvetica", fontSize=9, leading=13, textColor=TEXT_DARK)
    p_foot = ParagraphStyle("at_ft", parent=base_styles["Normal"], fontName="Helvetica", fontSize=7, leading=9.5, alignment=1, textColor=TEXT_MUTED)

    # En-tête officiel Cabinet / OEC
    hdr = Table(
        [[
            Paragraph(
                f"<b>{_esc(cab.get('cabinet_name', 'Cabinet d’Expertise Comptable'))}</b><br/>"
                f"<font size='7.5' color='#d9f99d'>{_esc(cab.get('oec_region', 'Ordre des Experts-Comptables'))}</font>",
                p_hdr_l,
            ),
            Paragraph(
                f"NORME OEC NP 2300<br/>{_esc(co['name'])}<br/>Exercice clos le {_esc(meta.get('end_date_fr', fy['end_date']))}",
                p_hdr_r,
            ),
        ]],
        colWidths=[126 * mm, 60 * mm],
    )
    hdr.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), FOREST),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(hdr)
    story.append(Spacer(1, 8 * mm))

    # Titre officiel
    story.append(Paragraph("ATTESTATION DE L'EXPERT-COMPTABLE", p_title))
    story.append(Spacer(1, 1.5 * mm))
    story.append(Paragraph(
        "Mission de présentation des comptes annuels — Conformément à la norme professionnelle NP 2300 "
        "du Conseil Supérieur de l'Ordre des Experts-Comptables",
        p_sub,
    ))
    story.append(Spacer(1, 7 * mm))

    # Paragraphe 1 — Cadre de la mission
    story.append(Paragraph("1. Cadre de la mission", p_sec))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(_esc(meta.get("p1", "")), p_body))
    story.append(Spacer(1, 4.5 * mm))

    # Paragraphe 2 — Grandeurs caractéristiques (3 chiffres obligatoires NP 2300)
    story.append(Paragraph("2. Données caractéristiques des comptes annuels", p_sec))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(_esc(meta.get("p2", "")), p_body))
    story.append(Spacer(1, 3.5 * mm))

    res_lbl = "Résultat net comptable (Bénéfice)" if float(meta.get("res_net", 0.0)) >= 0 else "Résultat net comptable (Perte)"
    figs_tbl = Table(
        [
            [Paragraph("Total du bilan", p_fig_l), Paragraph(_eur2(meta.get("total_bilan", 0.0)), p_fig_r)],
            [Paragraph("Chiffre d'affaires hors taxes", p_fig_l), Paragraph(_eur2(meta.get("ca_ht", 0.0)), p_fig_r)],
            [Paragraph(res_lbl, p_fig_l), Paragraph(_eur2(meta.get("res_net", 0.0)), p_fig_r)],
        ],
        colWidths=[116 * mm, 70 * mm],
    )
    figs_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1.2, FOREST),
        ("INNERGRID", (0, 0), (-1, -1), 0.45, BORDER_GRAY),
        ("BACKGROUND", (0, 0), (-1, -1), PISTACHE_LIGHT),
        ("TOPPADDING", (0, 0), (-1, -1), 6.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(figs_tbl)
    story.append(Spacer(1, 5.5 * mm))

    # Paragraphe 3 — Nature et étendue des diligences
    story.append(Paragraph("3. Diligences mises en œuvre", p_sec))
    story.append(Spacer(1, 2 * mm))
    for dil in meta.get("diligences") or []:
        story.append(Paragraph(f"• {_esc(dil)}", p_bullet))
        story.append(Spacer(1, 1.2 * mm))
    story.append(Spacer(1, 4.5 * mm))

    # Paragraphe 4 — Conclusion officielle NP 2300 encadrée
    story.append(Paragraph("4. Conclusion de l'Expert-Comptable", p_sec))
    story.append(Spacer(1, 2 * mm))
    conc_box = Table(
        [[Paragraph(_esc(meta.get("conclusion", "")), p_conc)]],
        colWidths=[186 * mm],
    )
    conc_box.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1.1, FOREST),
        ("LINEBEFORE", (0, 0), (0, 0), 3.5, PISTACHE_ACCENT),
        ("BACKGROUND", (0, 0), (-1, -1), PISTACHE_BG),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(conc_box)
    story.append(Spacer(1, 4 * mm))

    story.append(Paragraph(f"<i>{_esc(meta.get('responsabilite', ''))}</i>", ParagraphStyle("at_rs", parent=p_body, fontSize=8.5, textColor=TEXT_MUTED)))
    story.append(Spacer(1, 10 * mm))

    # Bloc Signature & Cachet
    sign_tbl = Table(
        [[
            Paragraph(
                f"<b>Fait à {_esc(cab.get('cabinet_city', 'Paris'))}, le {_esc(meta.get('date_emission_fr', ''))}</b><br/><br/>"
                f"<i>Cachet du cabinet d'expertise comptable</i>",
                p_sign,
            ),
            Paragraph(
                f"<b>{_esc(cab.get('ec_name', 'Expert-Comptable'))}</b><br/>"
                f"{_esc(cab.get('ec_title', 'Expert-Comptable Diplômé'))}<br/>"
                f"<font size='8' color='#4b5563'>{_esc(cab.get('cabinet_name', ''))}<br/>"
                f"Inscrit au Tableau de l'Ordre des Experts-Comptables</font><br/><br/><br/>"
                f"<font size='7.5' color='#6b7280'>Signature :</font>",
                p_sign,
            ),
        ]],
        colWidths=[88 * mm, 98 * mm],
    )
    sign_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.75, BORDER_GRAY),
        ("LINEBEFORE", (1, 0), (1, 0), 0.5, BORDER_GRAY),
        ("BACKGROUND", (0, 0), (-1, -1), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(sign_tbl)
    story.append(Spacer(1, 8 * mm))

    story.append(
        Paragraph(
            f"Attestation établie conformément à la norme professionnelle NP 2300 (CSOEC) — "
            f"{_esc(cab.get('cabinet_name', ''))} (SIRET {_esc(cab.get('cabinet_siret', ''))}) — "
            f"Dossier {_esc(co['name'])} (SIREN {_esc(co['siren'])}).",
            p_foot,
        )
    )


def render_annexe_legale_pdf(
    story: list,
    form_obj: dict,
    co: dict,
    fy: dict,
    m_cfg: dict,
    base_styles,
) -> None:
    """Rend la vraie Annexe Légale complète aux Comptes Annuels (8 notes réglementaires & tableaux chiffrés)."""
    meta = form_obj.get("meta") or {}

    p_hdr_l = ParagraphStyle("an_hl", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=colors.white)
    p_hdr_r = ParagraphStyle("an_hr", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10.5, alignment=2, textColor=colors.HexColor("#d9f99d"))
    p_h2 = ParagraphStyle("an_h2", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=9.5, leading=12.5, textColor=colors.white)
    p_h3 = ParagraphStyle("an_h3", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=FOREST)
    p_body = ParagraphStyle("an_b", parent=base_styles["Normal"], fontName="Helvetica", fontSize=8.2, leading=11.5, alignment=4, textColor=TEXT_DARK)
    p_cell = ParagraphStyle("an_c", parent=base_styles["Normal"], fontName="Helvetica", fontSize=7.4, leading=9.5, textColor=TEXT_DARK)
    p_cbold = ParagraphStyle("an_cb", parent=base_styles["Normal"], fontName="Helvetica-Bold", fontSize=7.5, leading=9.5, textColor=FOREST)
    p_foot = ParagraphStyle("an_ft", parent=base_styles["Normal"], fontName="Helvetica", fontSize=6.8, leading=8.8, textColor=TEXT_MUTED)

    def _section_banner(title: str) -> Table:
        t = Table([[Paragraph(_esc(title), p_h2)]], colWidths=[186 * mm])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), FOREST),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ]))
        return t

    # En-tête Annexe Légale
    hdr = Table(
        [[
            Paragraph(
                f"<b>ANNEXE LÉGALE AUX COMPTES ANNUELS</b><br/>"
                f"<font size='7.5' color='#d9f99d'>Code de commerce (art. L.123-12 à L.123-17, R.123-195 à R.123-198) & PCG ANC n° 2022-06</font>",
                p_hdr_l,
            ),
            Paragraph(
                f"{_esc(co['name'])}<br/>Exercice du {_esc(meta.get('start_date_fr', ''))} au {_esc(meta.get('end_date_fr', ''))}<br/>SIREN {_esc(co['siren'])}",
                p_hdr_r,
            ),
        ]],
        colWidths=[124 * mm, 62 * mm],
    )
    hdr.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), FOREST),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 7.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(hdr)
    story.append(Spacer(1, 3.5 * mm))

    # Préambule réglementaire
    preambule = (
        f"Au bilan avant répartition de l'exercice clos le <b>{_esc(meta.get('end_date_fr', ''))}</b> "
        f"(durée <b>{meta.get('duration_months', 12)} mois</b>), dont le total est de "
        f"<b>{_eur2(meta.get('total_bilan', 0.0))}</b>, et au compte de résultat de l'exercice présenté sous forme de liste, "
        f"dégageant un chiffre d'affaires net hors taxes de <b>{_eur2(meta.get('ca_ht', 0.0))}</b> et un résultat net comptable "
        f"({meta.get('res_nature', 'résultat')}) de <b>{_eur2(meta.get('res_net', 0.0))}</b>. "
        f"Les notes et tableaux présentés ci-après font partie intégrante des comptes annuels de l'entité "
        f"<b>{_esc(co['name'])}</b> ({_esc(co['legal_form'])}, {_esc(meta.get('rcs', ''))})."
    )
    pre_box = Table([[Paragraph(preambule, p_body)]], colWidths=[186 * mm])
    pre_box.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.7, BORDER_GRAY),
        ("BACKGROUND", (0, 0), (-1, -1), PISTACHE_LIGHT),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.append(pre_box)
    story.append(Spacer(1, 4.5 * mm))

    # === NOTE 1 : Faits caractéristiques & Événements postérieurs ===
    story.append(KeepTogether([
        _section_banner("NOTE 1 — FAITS CARACTÉRISTIQUES DE L'EXERCICE & ÉVÉNEMENTS POSTÉRIEURS"),
        Spacer(1, 2.5 * mm),
        Paragraph(
            f"<b>1.1 Faits significatifs de l'exercice :</b> Au cours de l'exercice clos le {_esc(meta.get('end_date_fr', ''))}, "
            f"la société a réalisé un chiffre d'affaires net hors taxes de {_eur2(meta.get('ca_ht', 0.0))}, "
            f"{_esc(meta.get('ca_var_txt', ''))}. {_esc(meta.get('anc_2022_06_note', ''))}",
            p_body,
        ),
        Spacer(1, 2 * mm),
        Paragraph(
            "<b>1.2 Événements postérieurs à la clôture (art. L.123-20 C. com.) :</b> Aucun événement significatif "
            "intervenu entre la date de clôture de l'exercice et la date d'arrêté des comptes n'est susceptible "
            "de remettre en cause la continuité d'exploitation ou d'affecter de manière significative la situation "
            "patrimoniale et financière de l'entreprise.",
            p_body,
        ),
        Spacer(1, 4 * mm),
    ]))

    # === NOTE 2 : Règles et Méthodes Comptables ===
    dur_tbl = _styled_table(
        ["Catégorie d'immobilisations", "Mode d'amortissement", "Durée d'usage retenue"],
        [
            ["Logiciels, brevets et licences (205)", "Linéaire", "1 à 5 ans"],
            ["Installations techniques, matériel et outillage (215)", "Linéaire", "5 à 10 ans"],
            ["Installations générales, agencements (2181)", "Linéaire", "7 à 10 ans"],
            ["Matériel de transport (2182)", "Linéaire", "4 à 5 ans"],
            ["Matériel de bureau et informatique (2183)", "Linéaire", "3 à 5 ans"],
            ["Mobilier de bureau (2184)", "Linéaire", "5 à 10 ans"],
        ],
        [96 * mm, 42 * mm, 48 * mm],
        bold_last=False,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    story.append(KeepTogether([
        _section_banner("NOTE 2 — RÈGLES ET MÉTHODES COMPTABLES (ART. 831-1 DU PCG)"),
        Spacer(1, 2.5 * mm),
        Paragraph(
            "<b>2.1 Référentiel et conventions générales :</b> Les comptes annuels ont été établis conformément aux "
            "dispositions du Code de commerce (articles L.123-12 à L.123-28), du règlement ANC n° 2014-03 modifié par "
            "le règlement ANC n° 2022-06 relatif au Plan Comptable Général. Les conventions générales comptables ont "
            "été appliquées dans le respect du principe de prudence, conformément aux hypothèses de base : continuité "
            "d'exploitation, permanence des méthodes comptables d'un exercice à l'autre et indépendance des exercices. "
            "La méthode de base retenue pour l'évaluation des éléments inscrits en comptabilité est la méthode des coûts historiques.",
            p_body,
        ),
        Spacer(1, 2 * mm),
        Paragraph(
            "<b>2.2 Immobilisations incorporelles et corporelles :</b> Elles sont évaluées à leur coût d'acquisition "
            "(prix d'achat et frais accessoires, hors frais d'acquisition des immobilisations). Les amortissements pour "
            "dépréciation sont calculés suivant le mode linéaire en fonction de la durée réelle d'utilisation prévue :",
            p_body,
        ),
        Spacer(1, 2 * mm),
        dur_tbl,
        Spacer(1, 2.5 * mm),
        Paragraph(
            "<b>2.3 Créances, Dettes, Stocks & Disponibilités :</b> Les créances et dettes sont valorisées à leur valeur nominale. "
            "Une dépréciation est pratiquée lorsque la valeur d'inventaire d'une créance est inférieure à sa valeur comptable "
            "en raison d'un risque de non-recouvrement identifié. Les liquidités disponibles en banque ou en caisse ont été "
            "évaluées pour leur valeur nominale. Les provisions pour risques et charges sont comptabilisées lorsqu'il existe "
            "une obligation actuelle probable entraînant une sortie de ressources sans contrepartie.",
            p_body,
        ),
        Spacer(1, 4.5 * mm),
    ]))

    # === NOTE 3 : État des Immobilisations & Amortissements ===
    immo_tbl = _styled_table(
        ["Poste d'immobilisations (valeurs brutes)", "Début N", "Augmentations", "Diminutions", "Clôture N"],
        meta.get("immo_rows", []),
        [74 * mm, 28 * mm, 28 * mm, 28 * mm, 28 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    amort_tbl = _styled_table(
        ["Amortissements & Valeurs Nettes Comptables", "Cumul début", "Dotations N", "Cumul clôture", "VNC Clôture"],
        meta.get("amort_rows", []),
        [74 * mm, 28 * mm, 28 * mm, 28 * mm, 28 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    story.append(KeepTogether([
        _section_banner("NOTE 3 — ÉTAT DES IMMOBILISATIONS ET DES AMORTISSEMENTS"),
        Spacer(1, 2.5 * mm),
        Paragraph("3.1 Tableau de variation des valeurs brutes", p_h3),
        Spacer(1, 1.5 * mm),
        immo_tbl,
        Spacer(1, 3 * mm),
        Paragraph("3.2 Tableau des amortissements et valeurs nettes comptables (VNC)", p_h3),
        Spacer(1, 1.5 * mm),
        amort_tbl,
        Spacer(1, 3 * mm),
    ]))

    assets_detail = meta.get("assets_detail") or []
    if assets_detail:
        ass_tbl = _styled_table(
            ["Désignation du bien immobilisé", "Compte", "Date acq.", "Durée / Mode", "Valeur brute"],
            assets_detail,
            [72 * mm, 22 * mm, 24 * mm, 36 * mm, 32 * mm],
            bold_last=False,
            cell_style=p_cell,
            bold_style=p_cbold,
        )
        story.append(KeepTogether([
            Paragraph(f"3.3 Extrait du registre des immobilisations ({meta.get('assets_total_count', len(assets_detail))} bien(s) suivis)", p_h3),
            Spacer(1, 1.5 * mm),
            ass_tbl,
            Spacer(1, 4 * mm),
        ]))

    # === NOTE 4 : État des Échéances des Créances & Dettes ===
    cre_tbl = _styled_table(
        ["État des créances à la clôture", "Montant brut", "À 1 an au plus", "À plus d'1 an"],
        meta.get("creances_rows", []),
        [96 * mm, 30 * mm, 30 * mm, 30 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    det_tbl = _styled_table(
        ["État des dettes à la clôture", "Montant brut", "≤ 1 an", "1 à 5 ans", "> 5 ans"],
        meta.get("dettes_rows", []),
        [78 * mm, 27 * mm, 27 * mm, 27 * mm, 27 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    story.append(KeepTogether([
        _section_banner("NOTE 4 — ÉTAT DES ÉCHÉANCES DES CRÉANCES ET DES DETTES (ART. R.123-196)"),
        Spacer(1, 2.5 * mm),
        Paragraph("4.1 Échéancier des créances", p_h3),
        Spacer(1, 1.5 * mm),
        cre_tbl,
        Spacer(1, 3 * mm),
        Paragraph("4.2 Échéancier des dettes", p_h3),
        Spacer(1, 1.5 * mm),
        det_tbl,
        Spacer(1, 3 * mm),
    ]))

    loans_detail = meta.get("loans_detail") or []
    if loans_detail:
        ln_tbl = _styled_table(
            ["Emprunt", "Établissement prêteur", "Date début", "Taux / Durée", "Capital initial"],
            loans_detail,
            [52 * mm, 44 * mm, 24 * mm, 36 * mm, 30 * mm],
            bold_last=False,
            cell_style=p_cell,
            bold_style=p_cbold,
        )
        story.append(KeepTogether([
            Paragraph("4.3 Détail des emprunts bancaires en cours", p_h3),
            Spacer(1, 1.5 * mm),
            ln_tbl,
            Spacer(1, 4 * mm),
        ]))

    # === NOTE 5 : Capitaux Propres & Composition du Capital Social ===
    cp_tbl = _styled_table(
        ["Tableau de variation des capitaux propres", "Clôture N-1", "Variations / Affect.", "Clôture N"],
        meta.get("cp_rows", []),
        [96 * mm, 30 * mm, 30 * mm, 30 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    assoc_rows = [
        [
            str(a.get("name") or ""),
            str(a.get("role") or ""),
            f"{float(a.get('shares_pct') or 0.0):.1f} %",
        ]
        for a in (meta.get("associates") or [])
    ]
    assoc_tbl = _styled_table(
        ["Associé / Actionnaire", "Qualité", "Quote-part détenue"],
        assoc_rows or [["Associés à renseigner dans la fiche client", "", ""]],
        [96 * mm, 54 * mm, 36 * mm],
        bold_last=False,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    story.append(KeepTogether([
        _section_banner("NOTE 5 — CAPITAUX PROPRES & COMPOSITION DU CAPITAL SOCIAL (ART. 833-14 PCG)"),
        Spacer(1, 2.5 * mm),
        Paragraph(
            f"Le capital social s'élève à <b>{_eur2(meta.get('capital_social', 0.0))}</b>, entièrement libéré. "
            f"L'évolution des capitaux propres au cours de l'exercice se présente comme suit :",
            p_body,
        ),
        Spacer(1, 2 * mm),
        cp_tbl,
        Spacer(1, 2.5 * mm),
        assoc_tbl,
        Spacer(1, 4 * mm),
    ]))

    # === NOTE 6 : Provisions, Dépréciations & Comptes de Régularisation ===
    prov_tbl = _styled_table(
        ["Provisions & Dépréciations", "Début N", "Dotations N", "Reprises N", "Clôture N"],
        meta.get("provisions_rows", []),
        [74 * mm, 28 * mm, 28 * mm, 28 * mm, 28 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    reg_tbl = _styled_table(
        ["Comptes de régularisation (Produits à recevoir, Charges à payer, CCA, PCA)", "Montant clôture N"],
        meta.get("reguls_rows", []),
        [146 * mm, 40 * mm],
        bold_last=False,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    story.append(KeepTogether([
        _section_banner("NOTE 6 — PROVISIONS, DÉPRÉCIATIONS & COMPTES DE RÉGULARISATION"),
        Spacer(1, 2.5 * mm),
        prov_tbl,
        Spacer(1, 3 * mm),
        reg_tbl,
        Spacer(1, 4 * mm),
    ]))

    # === NOTE 7 : Ventilation CA, Effectif & Charges de Personnel ===
    ca_tbl = _styled_table(
        ["Ventilation du Chiffre d'Affaires net HT", "Exercice N", "Exercice N-1"],
        meta.get("ca_rows", []),
        [116 * mm, 35 * mm, 35 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    pers_tbl = _styled_table(
        ["Effectif moyen & Charges de personnel", "Données Exercice N"],
        meta.get("personnel_rows", []),
        [146 * mm, 40 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    story.append(KeepTogether([
        _section_banner("NOTE 7 — VENTILATION DU CHIFFRE D'AFFAIRES, EFFECTIF & PERSONNEL"),
        Spacer(1, 2.5 * mm),
        ca_tbl,
        Spacer(1, 3 * mm),
        pers_tbl,
        Spacer(1, 4 * mm),
    ]))

    # === NOTE 8 : Fiscalité (IS) & Engagements Hors Bilan ===
    is_tbl = _styled_table(
        ["Passage Résultat Comptable → Résultat Fiscal & Impôt sur les Sociétés", "Montant (€)"],
        meta.get("is_rows", []),
        [146 * mm, 40 * mm],
        bold_last=True,
        cell_style=p_cell,
        bold_style=p_cbold,
    )
    ls_sum = meta.get("leasing_summary") or {}
    ls_contracts = meta.get("leasing_contracts") or []
    if ls_contracts:
        cb_txt = (
            f"Redevances de crédit-bail de l'exercice (compte 612) : {_eur2(meta.get('credit_bail', 0.0))} "
            f"sur {len(ls_contracts)} contrat(s) suivi(s) (valeur d'origine {_eur2(ls_sum.get('total_original_value', 0.0))}). "
            f"Engagements hors bilan restants : {_eur2(ls_sum.get('remaining_lt_1y', 0.0))} à ≤ 1 an, "
            f"{_eur2(ls_sum.get('remaining_1_to_5y', 0.0))} de 1 à 5 ans, "
            f"{_eur2(ls_sum.get('remaining_gt_5y', 0.0))} à > 5 ans, "
            f"et options d'achat résiduelles de {_eur2(ls_sum.get('total_purchase_options', 0.0))} "
            f"(soit un engagement total hors bilan de {_eur2(ls_sum.get('total_off_balance_commitment', 0.0))})."
        )
    elif float(meta.get("credit_bail", 0.0)) > 0:
        cb_txt = f"Redevances de crédit-bail comptabilisées en charges de l'exercice (compte 612) : {_eur2(meta.get('credit_bail', 0.0))}."
    else:
        cb_txt = "Néant — aucun contrat de crédit-bail significatif en cours à la clôture."
    story.append(KeepTogether([
        _section_banner("NOTE 8 — FISCALITÉ (IS), ENGAGEMENTS HORS BILAN & INFORMATIONS DIVERSES"),
        Spacer(1, 2.5 * mm),
        is_tbl,
        Spacer(1, 3 * mm),
        Paragraph(
            f"<b>8.2 Engagements financiers & Crédit-bail :</b> {cb_txt} Aucune caution, aval ou sûreté réelle "
            f"significative donnée ou reçue n'est à mentionner hors ceux rattachés aux financements bancaires figurant au bilan.",
            p_body,
        ),
        Spacer(1, 2 * mm),
        Paragraph(
            f"<b>8.3 Engagements en matière de retraite (IDR) :</b> La société n'a signé aucun accord particulier "
            f"en matière d'engagements de retraite ; ceux-ci se limitent aux indemnités conventionnelles de départ "
            f"à la retraite. Compte tenu de l'effectif moyen ({meta.get('effectif', 0)} ETP), de l'âge et de "
            f"l'ancienneté des salariés, le montant de l'engagement hors bilan n'est pas jugé significatif et ne "
            f"fait pas l'objet d'une provision au bilan.",
            p_body,
        ),
        Spacer(1, 2 * mm),
        Paragraph(
            "<b>8.4 Transactions avec les parties liées (art. R.123-198 C. com.) :</b> Les transactions réalisées "
            "avec les parties liées au cours de l'exercice ont été conclues à des conditions normales de marché.",
            p_body,
        ),
        Spacer(1, 5 * mm),
        Paragraph(
            f"Fin de l'Annexe Légale aux Comptes Annuels — {_esc(co['name'])} (Exercice clos le {_esc(meta.get('end_date_fr', ''))}) — "
            f"Référentiel PCG ANC n° 2022-06 / Millésime {fy['millesime']} ({m_cfg['campaign_open_tdfc']}).",
            p_foot,
        ),
    ]))
