"""
Moteur EDI DGFiP / EDIFICAS — Norme EDIFACT D00B
Gère :
- EDI-TDFC : Liasses fiscales 2050-2059 (Réel Normal) et 2033-A..G (Réel Simplifié) -> message INFENT DF
- EDI-TVA : Déclarations CA3 / CA12 -> message INFENT TVA
- EDI-PAIEMENT : Télérèglement IS, TVA, CVAE, Taxe sur les Salaires -> message INFENT / PAYMUL simplifié DGFiP
- Simulateur d'accusés de réception EDIFACT : CONTRL (syntaxe) et AUTACK (signature/scellement)
"""
import hashlib
from datetime import datetime
from typing import Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ...millesimes import get_millesime
from ...models import Company, EdiTransmission, FiscalYear, TaxFormAdjustment
from ..accounting import compute_trial_balance
from ..liasse_engine import evaluate_liasse_from_millesime, validate_selected_forms_or_raise
from ..cabinet import company_legal_context
from ..paf import append_audit_block
from ..tva import compute_vat, default_period_code, format_eur
from .transmission_status import STATUS_GENERATED


def _load_adjustments_dict(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    adj = (
        db.query(TaxFormAdjustment)
        .filter(TaxFormAdjustment.company_id == company_id, TaxFormAdjustment.fiscal_year_id == fiscal_year_id)
        .first()
    )
    if not adj:
        return {
            "reintegrations_fiscales": 0.0,
            "deductions_fiscales": 0.0,
            "deficits_anterieurs": 0.0,
            "effectif_moyen": 0.0,
        }
    return {
        "reintegrations_fiscales": float(adj.reintegrations_fiscales or 0.0),
        "deductions_fiscales": float(adj.deductions_fiscales or 0.0),
        "deficits_anterieurs": float(adj.deficits_anterieurs or 0.0),
        "effectif_moyen": float(adj.effectif_moyen or 0.0),
    }


def compute_liasse_fiscale(db: Session, company_id: int, fiscal_year_id: int) -> dict:
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

    m_cfg = get_millesime(fy.millesime)
    balance_n = compute_trial_balance(db, company_id, fiscal_year_id)
    prev_fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.company_id == company_id, FiscalYear.millesime == fy.millesime - 1)
        .first()
    )
    balance_n1 = compute_trial_balance(db, company_id, prev_fy.id) if prev_fy else None
    adjustments = _load_adjustments_dict(db, company_id, fiscal_year_id)
    company_ctx = {
        **company_legal_context(db, company),
    }

    engine_res = evaluate_liasse_from_millesime(
        millesime_cfg=m_cfg,
        balance_n=balance_n,
        balance_n1=balance_n1,
        adjustments=adjustments,
        company_ctx=company_ctx,
    )
    vals = engine_res["values"]
    forms_map = engine_res["forms"]
    registry_titles = {f["code"]: f["title"] for f in m_cfg.get("forms_registry", [])}

    def _build_table(form_code: str, short_code: str) -> dict:
        fdata = forms_map.get(form_code, {})
        codes = [
            {
                "code": r["code"],
                "label": r["label"],
                "value": float(r["value"]) if isinstance(r.get("value"), (int, float)) else 0.0,
            }
            for r in fdata.get("rows", [])
            if isinstance(r.get("value"), (int, float))
        ]
        return {
            "form": short_code,
            "form_code": form_code,
            "title": registry_titles.get(form_code, form_code),
            "codes": codes,
            "zones": fdata.get("zones", {}),
        }

    from ..tax_forms import compute_all_tax_forms  # import tardif : tax_forms dépend indirectement de ce module

    tax = compute_all_tax_forms(db, company_id, fiscal_year_id)
    is_calc = tax["is_calc"]
    if company.tax_regime == "REEL_NORMAL":
        form_set = "2050-2059 (Régime Réel Normal)"
        regime_form_codes = ["2050-SD", "2051-SD", "2052-SD", "2053-SD"]
        v2050 = vals.get("2050-SD", {})
        v2051 = vals.get("2051-SD", {})
        v2053 = vals.get("2053-SD", {})
        total_actif = float(v2050.get("CO", 0.0))
        total_passif = float(v2051.get("EE", 0.0))
        res_bilan = float(v2051.get("DI", 0.0))
        res_cr = float(v2053.get("HN", 0.0))
        is_69 = float(v2053.get("HK", 0.0))

        cerfa_tables = [
            _build_table("2050-SD", "2050"),
            _build_table("2051-SD", "2051"),
            _build_table("2052-SD", "2052"),
            _build_table("2053-SD", "2053"),
            {
                "form": "2058-A",
                "form_code": "2058-A-SD",
                "title": "Détermination du Résultat Fiscal & Calcul IS",
                "codes": [
                    {"code": "WA", "label": "Bénéfice comptable de l'exercice", "value": max(0.0, res_cr)},
                    {"code": "WI", "label": "Réintégration Impôt sur les sociétés (695)", "value": is_69},
                    {"code": "WQ", "label": "Autres réintégrations", "value": tax["adjustments"]["reintegrations_fiscales"]},
                    {"code": "XG", "label": "Déductions", "value": -tax["adjustments"]["deductions_fiscales"]},
                    {"code": "XL", "label": "Déficits antérieurs imputés", "value": -tax["deficits_imputes"]},
                    {"code": "XN", "label": "Résultat fiscal", "value": is_calc["taxable_income"]},
                    {"code": "IS-15", "label": "IS taux réduit PME (15% jusqu'à 42 500 €)", "value": is_calc["is_reduced"]},
                    {"code": "IS-25", "label": "IS taux normal (25%)", "value": is_calc["is_normal"]},
                    {"code": "IS-TOT", "label": "Total Impôt sur les Sociétés estimé", "value": is_calc["total_is"]},
                ],
                "zones": {"WA": max(0.0, res_cr), "WI": is_69, "XN": is_calc["taxable_income"]},
            },
        ]
        eq_label = "Équilibre Bilan Actif (2050 CO) = Passif (2051 EE)"
        conc_label = "Concordance Résultat Bilan (2051 DI) = Compte de Résultat (2053 HN)"
        conc_detail = f"DI {res_bilan:,.2f} € vs HN {res_cr:,.2f} €"
    else:
        form_set = "2033-A à 2033-G (Régime Réel Simplifié)"
        regime_form_codes = ["2033-A-SD", "2033-B-SD", "2033-C-SD", "2033-D-SD", "2033-E-SD", "2033-F-SD", "2033-G-SD"]
        v2033a = vals.get("2033-A-SD", {})
        v2033b = vals.get("2033-B-SD", {})
        total_actif = float(v2033a.get("110", 0.0))
        total_passif = float(v2033a.get("180", 0.0))
        res_bilan = float(v2033a.get("136", 0.0))
        res_cr = float(v2033b.get("310", 0.0))
        res_fisc = float(v2033b.get("370", res_cr))

        cerfa_tables = [
            _build_table(fc, fc.replace("-SD", ""))
            for fc in regime_form_codes
            if fc in forms_map
        ]
        eq_label = "Équilibre Bilan Simplifié Actif (2033-A 110) = Passif (2033-A 180)"
        conc_label = "Concordance Résultat Bilan (2033-A 136) = Compte de Résultat (2033-B 310)"
        conc_detail = f"136 {res_bilan:,.2f} € vs 310 {res_cr:,.2f} €"

    regime_set = set(regime_form_codes)
    schema_validations = [
        vr for vr in engine_res["validation_results"] if vr["form"] in regime_set
    ]
    blocking_errors = [
        vr for vr in schema_validations if vr["blocking"] and not vr["ok"]
    ]

    # Contrôles de cohérence DGFiP Volume IV (EDI-TDFC) + validation_rules du millésime JSON
    vol4_controls = [
        {
            "code": "VOL4-EQ-BILAN",
            "label": eq_label,
            "ok": abs(total_actif - total_passif) <= 0.05,
            "blocking": True,
            "detail": f"Actif {total_actif:,.2f} € vs Passif {total_passif:,.2f} €",
        },
        {
            "code": "VOL4-CONC-RES",
            "label": conc_label,
            "ok": abs(res_bilan - res_cr) <= 0.05,
            "blocking": True,
            "detail": conc_detail,
        },
        {
            "code": "VOL4-ID-ROF",
            "label": "Identification obligatoire DGFiP : couple SIREN + ROF",
            "ok": bool(company.siren and len(company.siren) == 9 and getattr(company, "rof_is", "IS1")),
            "blocking": True,
            "detail": f"SIREN {company.siren} / ROF {getattr(company, 'rof_is', 'IS1')}",
        },
        {
            "code": "VOL4-MILLESIME",
            "label": f"Alignement Millésime {fy.millesime} ({m_cfg['pcg_version']})",
            "ok": True,
            "blocking": False,
            "detail": f"Ouverture campagne TDFC : {m_cfg['campaign_open_tdfc']} • Acceptation jusqu'au {m_cfg['dgfip_acceptance_deadline']}",
        },
    ] + [
        {
            "code": vr["code"],
            "form": vr["form"],
            "label": vr["label"],
            "ok": vr["ok"],
            "blocking": vr["blocking"],
            "detail": vr["detail"],
        }
        for vr in schema_validations
    ]

    return {
        "company": company.name,
        "siren": company.siren,
        "rof_is": getattr(company, "rof_is", "IS1"),
        "rof_tva": getattr(company, "rof_tva", "TVA1"),
        "tax_regime": company.tax_regime,
        "tax_system": company.tax_system,
        "millesime": fy.millesime,
        "millesime_info": m_cfg,
        "form_set": form_set,
        "is_computation": is_calc,
        "vol4_controls": vol4_controls,
        "validation_results": schema_validations,
        "blocking_errors": blocking_errors,
        "tables": cerfa_tables,
    }


def compute_tva_declaration(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    period_code: Optional[str] = None,
    exigibilite: str = "DEBITS",
) -> dict:
    """Lignes de la CA3 ou de la CA12 pour une période (par défaut, la dernière période terminée du dossier)."""
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = db.query(FiscalYear).filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id).first()
    if not company or not fy:
        raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")
    vat = compute_vat(db, company_id, fiscal_year_id, period_code or default_period_code(company, fy), exigibilite)
    taxable = [r for r in vat["by_rate"] if r["rate"] > 0]
    exempt = round(sum(r["base_ht"] for r in vat["by_rate"] if r["rate"] == 0), 2)

    lines = [
        {"code": "A1", "label": "Ventes, prestations de services (Base HT)", "amount": round(sum(r["base_ht"] for r in taxable) - vat["intra_base"], 2)},
    ]
    if vat["intra_base"]:
        lines.append({"code": "B2", "label": "Acquisitions intracommunautaires (Base HT)", "amount": vat["intra_base"]})
    if exempt:
        lines.append({"code": "E2", "label": "Opérations non imposables (Base HT)", "amount": exempt})
    for r in taxable:
        lines.append({
            "code": r["ca3_line"],
            "label": f"{r['ca3_label']} — TVA brute",
            "base": r["base_ht"],
            "amount": r["tva_comptabilisee"],
        })
    lines.append({"code": "16", "label": "Total de la TVA brute due", "amount": vat["tva_collectee"]})
    if vat["intra_tva"]:
        lines.append({"code": "17", "label": "Dont TVA sur acquisitions intracommunautaires", "amount": vat["intra_tva"]})
    lines += [
        {"code": "19", "label": "Biens constituant des immobilisations (TVA déductible)", "amount": vat["tva_deductible_immo"]},
        {"code": "20", "label": "Autres biens et services (TVA déductible)", "amount": vat["tva_deductible_abs"]},
        {"code": "22", "label": "Report du crédit de TVA de la période précédente", "amount": vat["credit_reporte"]},
        {"code": "23", "label": "Total de la TVA déductible", "amount": vat["tva_deductible_totale"]},
        {"code": "25", "label": "Crédit de TVA (si ligne 23 > ligne 16)", "amount": vat["credit_tva"]},
        {"code": "28", "label": "TVA nette due (si ligne 16 > ligne 23)", "amount": vat["tva_a_payer"]},
        {"code": "32", "label": "TOTAL À PAYER", "amount": vat["tva_a_payer"]},
    ]
    warnings = list(vat["warnings"])
    if abs(vat["ecart_collectee"]) >= 5.0:
        warnings.append(
            f"La TVA comptabilisée s'écarte de {format_eur(vat['ecart_collectee'])} de la TVA calculée sur le chiffre d'affaires : voir le cadrage en Révision."
        )
    return {
        "form": "CA12 (Régime Simplifié Annuel)" if company.tva_regime == "CA12" else "CA3 (3310-CA3)",
        "tva_regime": company.tva_regime,
        "millesime": fy.millesime,
        "siren": company.siren,
        "period_code": vat["period_code"],
        "period_label": vat["period_label"],
        "exigibilite": vat["exigibilite"],
        "warnings": warnings,
        "lines": lines,
        "tva_collectee": vat["tva_collectee"],
        "tva_deductible": vat["tva_deductible_totale"],
        "tva_a_payer": vat["tva_a_payer"],
        "credit_tva": vat["credit_tva"],
    }


def _build_edifact_tdfc(company: Company, fy: FiscalYear, liasse: dict, ref: str) -> str:
    now = datetime.utcnow()
    dt = now.strftime("%y%m%d:%H%M")
    segments = [
        "UNA:+.? '",
        f"UNB+UNOC:3+{company.siren}:14+DGFIP-TDFC:14+{dt}+{ref}++TDFC-{fy.millesime}'",
        f"UNH+1+INFENT:D:00B:UN:EDF{str(fy.millesime)[-2:]}1'",
        f"BGM+DF+{ref}+9'",
        f"DTM+137:{now.strftime('%Y%m%d')}:102'",
        f"DTM+194:{fy.start_date.strftime('%Y%m%d')}:102'",
        f"DTM+206:{fy.end_date.strftime('%Y%m%d')}:102'",
        f"NAD+DT+{company.siren}::107++{company.name.upper()[:35]}+{company.address[:35]}+{company.city}++{company.postal_code}+FR'",
        f"RFF+ROF:{getattr(company, 'rof_is', 'IS1')}'",
        f"RFF+API:{company.ape_code}'",
        f"RFF+REG:{company.tax_regime}'",
        f"RFF+PCG:{fy.pcg_version}'",
    ]
    for tbl in liasse["tables"]:
        raw_code = str(tbl.get("form", "")).replace("-", "")
        norm_form = (raw_code + "          ")[:10]
        segments.append(f"GIS+{norm_form}:TDFC:{fy.millesime}'")
        zones = tbl.get("zones")
        if zones:
            for zcode, zval in zones.items():
                if isinstance(zval, (int, float)):
                    segments.append(f"MOA+{zcode}:{int(round(zval))}:EUR'")
        else:
            for c in tbl["codes"]:
                segments.append(f"MOA+{c['code']}:{int(round(c['value']))}:EUR'")
    seg_count = len(segments) - 1  # excl UNA, UNB
    segments.append(f"UNT+{seg_count}+1'")
    segments.append(f"UNZ+1+{ref}'")
    return "\n".join(segments)


def _build_edifact_tva(company: Company, fy: FiscalYear, tva: dict, period_label: str, ref: str) -> str:
    now = datetime.utcnow()
    dt = now.strftime("%y%m%d:%H%M")
    form_code = "CA12" if company.tva_regime == "CA12" else "CA3"
    segments = [
        "UNA:+.? '",
        f"UNB+UNOC:3+{company.siren}:14+DGFIP-TVA:14+{dt}+{ref}++TVA-{fy.millesime}'",
        f"UNH+1+INFENT:D:00B:UN:TVA{str(fy.millesime)[-2:]}1'",
        f"BGM+{form_code}+{ref}+9'",
        f"DTM+137:{now.strftime('%Y%m%d')}:102'",
        f"FTX+PRD+++{period_label}'",
        f"NAD+DT+{company.siren}::107++{company.name.upper()[:35]}++{company.city}++{company.postal_code}+FR'",
    ]
    for l in tva["lines"]:
        if "base" in l:
            segments.append(f"MOA+BHT{l['code']}:{int(round(l['base']))}:EUR'")
        segments.append(f"MOA+TVA{l['code']}:{int(round(l['amount']))}:EUR'")
    segments.append(f"FII+OR+{company.iban}:{company.name.upper()[:25]}+{company.bic}'")
    seg_count = len(segments) - 1
    segments.append(f"UNT+{seg_count}+1'")
    segments.append(f"UNZ+1+{ref}'")
    return "\n".join(segments)


def _build_edifact_paiement(
    company: Company, fy: FiscalYear, tax_type: str, amount: float, period_label: str, ref: str
) -> str:
    now = datetime.utcnow()
    dt = now.strftime("%y%m%d:%H%M")
    segments = [
        "UNA:+.? '",
        f"UNB+UNOC:3+{company.siren}:14+DGFIP-PAIEMENT:14+{dt}+{ref}++PAI-{fy.millesime}'",
        f"UNH+1+INFENT:D:00B:UN:PAI{str(fy.millesime)[-2:]}1'",
        f"BGM+TLRG+{ref}+9'",
        f"DTM+137:{now.strftime('%Y%m%d')}:102'",
        f"DTM+203:{now.strftime('%Y%m%d')}:102'",
        f"RFF+IMP:{tax_type}'",
        f"FTX+PRD+++{period_label}'",
        f"NAD+OR+{company.siren}::107++{company.name.upper()[:35]}++{company.city}++{company.postal_code}+FR'",
        f"FII+OR+{company.iban}:{company.name.upper()[:25]}+{company.bic}'",
        f"MOA+9:{amount:.2f}:EUR'",
        f"UNT+11+1'",
        f"UNZ+1+{ref}'",
    ]
    return "\n".join(segments)


def generate_edi_transmission(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    procedure: str,
    period_label: str = "Exercice complet",
    tax_type: Optional[str] = "IS",
    amount_override: Optional[float] = None,
    period_code: Optional[str] = None,
    exigibilite: str = "DEBITS",
) -> EdiTransmission:
    company = db.query(Company).filter(Company.id == company_id).first()
    fy = (
        db.query(FiscalYear)
        .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
        .first()
    )
    count = db.query(EdiTransmission).filter(EdiTransmission.company_id == company_id).count()
    ref = f"ZL{fy.millesime}{company.id:02d}{count + 1:04d}"

    if procedure == "EDI-TDFC":
        liasse = compute_liasse_fiscale(db, company_id, fiscal_year_id)
        validate_selected_forms_or_raise({"blocking_errors": liasse.get("blocking_errors", [])})
        payload = _build_edifact_tdfc(company, fy, liasse, ref)
        form_code = "2050-2059" if company.tax_regime == "REEL_NORMAL" else "2033-A..G"
        amount_due = liasse["is_computation"]["total_is"]
    elif procedure == "EDI-TVA":
        tva = compute_tva_declaration(db, company_id, fiscal_year_id, period_code, exigibilite)
        period_label = tva["period_label"]
        payload = _build_edifact_tva(company, fy, tva, period_label, ref)
        form_code = "CA12" if company.tva_regime == "CA12" else "CA3"
        amount_due = tva["tva_a_payer"]
    else:
        liasse = compute_liasse_fiscale(db, company_id, fiscal_year_id)
        tva = compute_tva_declaration(db, company_id, fiscal_year_id, period_code, exigibilite)
        default_amt = tva["tva_a_payer"] if tax_type == "TVA" else liasse["is_computation"]["total_is"]
        amount_due = amount_override if amount_override is not None else default_amt
        payload = _build_edifact_paiement(company, fy, tax_type or "IS", amount_due, period_label, ref)
        form_code = f"TLRG-{tax_type or 'IS'}"

    tx = EdiTransmission(
        company_id=company_id,
        fiscal_year_id=fiscal_year_id,
        millesime=fy.millesime,
        procedure=procedure,
        form_code=form_code,
        period_label=period_label,
        status=STATUS_GENERATED,  # aucun envoi : le fichier reste sur ce poste
        interchange_ref=ref,
        edifact_payload=payload,
        amount_due=round(amount_due, 2),
    )
    db.add(tx)
    append_audit_block(
        db,
        company_id=company_id,
        event_type="EDI_GENERATION",
        reference=ref,
        payload={
            "procedure": procedure,
            "form_code": form_code,
            "millesime": fy.millesime,
            "amount_due": round(amount_due, 2),
            "status": STATUS_GENERATED,
        },
    )
    db.commit()
    db.refresh(tx)
    return tx
