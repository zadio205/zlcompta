"""
Validateur pré-envoi DGFiP / EDIFICAS (`EdiValidatorService`) :
- Bloque la génération et la télétransmission EDI si un contrôle bloquant échoue :
  * Identité déclarant (SIREN 9 chiffres, SIRET 14 chiffres cohérent avec SIREN, ROF, dates exercice)
  * Configuration cabinet émetteur (SIRET émetteur / identifiants requis en PRODUCTION)
  * Équilibre Bilan Actif == Passif (2050 CO == 2051 EE ou 2033-A 110 == 2033-A 180)
  * Concordance Résultat Bilan == Compte de Résultat (2051 DI == 2053 HN ou 2033-A 136 == 2033-B 310)
  * Toutes les règles `validation_rules` du pack millésime JSON
  * Cohérence TVA 3310-CA3 / CA12 (collectée, déductible, TVA nette)
"""
import re
from typing import Any, Dict, List, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ...models import Company, EdiConfiguration, FiscalYear
from ..liasse import LiasseBuilderService
from ..tva import compute_vat, default_period_code, vat_regime
from . import tdfc_format as tdfc


def _digits_only(raw: Optional[str]) -> str:
    return re.sub(r"\D", "", str(raw or ""))


def is_valid_luhn(digits: str) -> bool:
    """Vérifie la clé de contrôle Luhn (utilisée par l'INSEE pour SIREN/SIRET)."""
    if not digits or not digits.isdigit():
        return False
    total = 0
    rev = digits[::-1]
    for idx, ch in enumerate(rev):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


class EdiValidatorService:
    """Exécute les contrôles pré-envoi DGFiP / EDIFICAS pour les flux EDI-TDFC et EDI-TVA."""

    def __init__(self) -> None:
        self._builder = LiasseBuilderService()

    def _check_identity_and_config(
        self,
        company: Company,
        fy: FiscalYear,
        flow_type: str,
        config: Optional[EdiConfiguration],
    ) -> List[dict]:
        checks: List[dict] = []
        siren = _digits_only(company.siren)
        siret = _digits_only(company.siret)
        rof = (
            (getattr(company, "rof_tva", None) or (config.default_rof_tva if config else None) or "TVA1")
            if flow_type == "TVA"
            else (getattr(company, "rof_is", None) or (config.default_rof_tdfc if config else None) or "IS1")
        ).strip()

        checks.append({
            "code": "ID-SIREN",
            "form": "ENTETE",
            "zone": "SIREN",
            "label": "SIREN déclarant (9 chiffres obligatoires)",
            "blocking": True,
            "severity": "ERROR",
            "ok": len(siren) == 9,
            "detail": f"SIREN {siren} conforme" if len(siren) == 9 else f"SIREN manquant ou invalide ('{company.siren or ''}').",
        })

        siret_ok = len(siret) == 14 and (not siren or siret.startswith(siren))
        checks.append({
            "code": "ID-SIRET",
            "form": "ENTETE",
            "zone": "SIRET",
            "label": "SIRET déclarant (14 chiffres cohérent avec le SIREN)",
            "blocking": True,
            "severity": "ERROR",
            "ok": siret_ok,
            "detail": f"SIRET {siret} conforme" if siret_ok else f"SIRET manquant ou incohérent ('{company.siret or ''}').",
        })

        if siret_ok and not is_valid_luhn(siret):
            checks.append({
                "code": "ID-SIRET-LUHN",
                "form": "ENTETE",
                "zone": "SIRET",
                "label": "Clé de contrôle INSEE (Luhn) du SIRET",
                "blocking": False,
                "severity": "WARNING",
                "ok": False,
                "detail": f"Le SIRET {siret} ne vérifie pas la clé Luhn INSEE (toléré en bac à sable / démo).",
            })

        checks.append({
            "code": "ID-NAME",
            "form": "ENTETE",
            "zone": "DENOM",
            "label": "Dénomination sociale déclarant renseignée",
            "blocking": True,
            "severity": "ERROR",
            "ok": bool((company.name or "").strip()),
            "detail": company.name if (company.name or "").strip() else "Dénomination sociale absente.",
        })

        checks.append({
            "code": "ID-ROF",
            "form": "ENTETE",
            "zone": "ROF",
            "label": f"Référence d'Obligation Fiscale (ROF {flow_type})",
            "blocking": True,
            "severity": "ERROR",
            "ok": bool(rof),
            "detail": f"ROF {rof} présent" if rof else f"ROF {flow_type} manquant.",
        })

        dates_ok = bool(fy.start_date and fy.end_date and fy.start_date < fy.end_date)
        checks.append({
            "code": "ID-EXERCICE",
            "form": "ENTETE",
            "zone": "DATES",
            "label": "Dates d'ouverture et de clôture d'exercice cohérentes",
            "blocking": True,
            "severity": "ERROR",
            "ok": dates_ok,
            "detail": f"Du {fy.start_date} au {fy.end_date}" if dates_ok else "Dates d'exercice invalides.",
        })

        # Contrôle configuration cabinet émetteur
        env_mode = (config.environment if config else "SANDBOX").upper()
        sender_siret = _digits_only(config.sender_siret if config else "")
        sender_ok = len(sender_siret) == 14
        checks.append({
            "code": "CFG-SENDER-SIRET",
            "form": "CONFIG",
            "zone": "SENDER_SIRET",
            "label": "SIRET émetteur cabinet configuré (14 chiffres)",
            "blocking": env_mode == "PRODUCTION",
            "severity": "ERROR" if env_mode == "PRODUCTION" else "WARNING",
            "ok": sender_ok,
            "detail": (
                f"SIRET émetteur {sender_siret} configuré"
                if sender_ok
                else "SIRET émetteur cabinet non renseigné (recommandé en SANDBOX, obligatoire en PRODUCTION)."
            ),
        })

        if env_mode == "PRODUCTION":
            has_creds = bool(config and (config.login or "").strip() and (config.encrypted_password or "").strip())
            checks.append({
                "code": "CFG-CREDENTIALS",
                "form": "CONFIG",
                "zone": "AUTH",
                "label": "Identifiant et mot de passe partenaire renseignés (PRODUCTION)",
                "blocking": True,
                "severity": "ERROR",
                "ok": has_creds,
                "detail": (
                    f"Identifiants {config.partner} configurés"
                    if has_creds
                    else "Identifiant ou mot de passe partenaire manquant pour l'envoi en PRODUCTION."
                ),
            })

        return checks

    def validate_tdfc(
        self,
        db: Session,
        company_id: int,
        fiscal_year_id: int,
        config: Optional[EdiConfiguration] = None,
        selected_forms: Optional[List[str]] = None,
        millesime: Optional[int] = None,
    ) -> dict:
        company = db.query(Company).filter(Company.id == company_id).first()
        fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
            .first()
        )
        if not company or not fy:
            raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

        checks = self._check_identity_and_config(company, fy, "TDFC", config)

        pivot, report, _comp, _fy = self._builder.build_from_company_db(
            db=db,
            company_id=company_id,
            fiscal_year_id=fiscal_year_id,
            millesime_override=millesime,
            selected_forms=selected_forms,
            strict=False,
        )

        # 1. Contrôles comptables fondamentaux DGFiP Volume IV (Actif == Passif & Résultat Bilan == CR)
        forms_map = pivot.forms
        if pivot.regime == "REEL_NORMAL" and "2050-SD" in forms_map and "2051-SD" in forms_map:
            actif = round(float(forms_map["2050-SD"].get("CO", 0.0) or 0.0) - float(forms_map["2050-SD"].get("1A", 0.0) or 0.0), 2)
            passif = float(forms_map["2051-SD"].get("EE", 0.0) or 0.0)
            ecart_bp = round(actif - passif, 2)
            checks.append({
                "code": "TDFC-EQ-BILAN",
                "form": "2050-SD",
                "zone": "CO",
                "label": "Équilibre Bilan Réel Normal : actif net (2050 CO - 1A) = passif (2051 EE)",
                "blocking": True,
                "severity": "ERROR",
                "ok": abs(ecart_bp) <= 0.05,
                "detail": f"Actif {actif:,.2f} € vs Passif {passif:,.2f} € (écart {ecart_bp:+,.2f} €)",
            })
            if "2053-SD" in forms_map:
                res_bilan = float(forms_map["2051-SD"].get("DI", 0.0) or 0.0)
                res_cr = float(forms_map["2053-SD"].get("HN", 0.0) or 0.0)
                ecart_res = round(res_bilan - res_cr, 2)
                checks.append({
                    "code": "TDFC-CONC-RESULTAT",
                    "form": "2051-SD",
                    "zone": "DI",
                    "label": "Concordance Résultat Bilan (2051 DI) = Compte de Résultat (2053 HN)",
                    "blocking": True,
                    "severity": "ERROR",
                    "ok": abs(ecart_res) <= 0.05,
                    "detail": f"Bilan DI {res_bilan:,.2f} € vs CR HN {res_cr:,.2f} € (écart {ecart_res:+,.2f} €)",
                })
        elif pivot.regime == "REEL_SIMPLIFIE" and "2033-A-SD" in forms_map:
            actif = round(float(forms_map["2033-A-SD"].get("110", 0.0) or 0.0) - float(forms_map["2033-A-SD"].get("112", 0.0) or 0.0), 2)
            passif = float(forms_map["2033-A-SD"].get("180", 0.0) or 0.0)
            ecart_bp = round(actif - passif, 2)
            checks.append({
                "code": "TDFC-EQ-BILAN-RS",
                "form": "2033-A-SD",
                "zone": "110",
                "label": "Équilibre Bilan Simplifié : actif net (2033-A 110 - 112) = passif (2033-A 180)",
                "blocking": True,
                "severity": "ERROR",
                "ok": abs(ecart_bp) <= 0.05,
                "detail": f"Actif {actif:,.2f} € vs Passif {passif:,.2f} € (écart {ecart_bp:+,.2f} €)",
            })
            if "2033-B-SD" in forms_map:
                res_bilan = float(forms_map["2033-A-SD"].get("136", 0.0) or 0.0)
                res_cr = float(forms_map["2033-B-SD"].get("310", 0.0) or 0.0)
                ecart_res = round(res_bilan - res_cr, 2)
                checks.append({
                    "code": "TDFC-CONC-RESULTAT-RS",
                    "form": "2033-A-SD",
                    "zone": "136",
                    "label": "Concordance Résultat Bilan (2033-A 136) = Compte de Résultat (2033-B 310)",
                    "blocking": True,
                    "severity": "ERROR",
                    "ok": abs(ecart_res) <= 0.05,
                    "detail": f"Bilan 136 {res_bilan:,.2f} € vs CR 310 {res_cr:,.2f} € (écart {ecart_res:+,.2f} €)",
                })

        # 2. Contrôles déclaratifs issus des schémas JSON du millésime
        seen_codes = {c["code"] for c in checks}
        for vr in report.get("validation_results", []):
            code = str(vr.get("code", "SCHEMA-RULE"))
            if code in seen_codes:
                continue
            seen_codes.add(code)
            blocking = bool(vr.get("blocking", True))
            checks.append({
                "code": code,
                "form": vr.get("form", "LIASSE"),
                "zone": "",
                "label": vr.get("label", code),
                "blocking": blocking,
                "severity": "ERROR" if blocking else "WARNING",
                "ok": bool(vr.get("ok", True)),
                "detail": vr.get("detail", ""),
            })

        # 3. Présence d'au moins un formulaire fiscal
        checks.append({
            "code": "TDFC-FORMS-NONEMPTY",
            "form": "LIASSE",
            "zone": "",
            "label": "Au moins un formulaire fiscal sélectionné dans le lot EDI-TDFC",
            "blocking": True,
            "severity": "ERROR",
            "ok": len(pivot.forms) > 0,
            "detail": f"{len(pivot.forms)} formulaire(s) inclus : {', '.join(pivot.forms.keys())}",
        })

        # 4. Ce que le fichier EDI ne porte pas, ou porte sous réserve
        content, _rof = tdfc.prepare(pivot, report["form_edition"], company, config, selected_forms)
        checks += [
            {
                "code": f"TDFC-EDI-{n:02d}",
                "form": "EDI",
                "zone": "",
                "label": "Fichier EDI-TDFC : à compléter ou à vérifier",
                "blocking": False,
                "severity": "WARNING",
                "ok": False,
                "detail": warning,
            }
            for n, warning in enumerate(content.warnings, start=1)
        ]

        return self._format_report(
            flow_type="TDFC",
            checks=checks,
            extra_summary={
                "millesime": pivot.millesime,
                "regime": pivot.regime,
                "tax_system": pivot.tax_system,
                "forms_count": len(pivot.forms),
                "forms_included": list(pivot.forms.keys()),
                "overrides_count": report.get("overrides_count", 0),
            },
        )

    def validate_tva(
        self,
        db: Session,
        company_id: int,
        fiscal_year_id: int,
        config: Optional[EdiConfiguration] = None,
        period_label: Optional[str] = None,
        period_code: Optional[str] = None,
        exigibilite: str = "DEBITS",
    ) -> dict:
        company = db.query(Company).filter(Company.id == company_id).first()
        fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
            .first()
        )
        if not company or not fy:
            raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

        checks = self._check_identity_and_config(company, fy, "TVA", config)
        vat = compute_vat(db, company_id, fiscal_year_id, period_code or default_period_code(company, fy), exigibilite)

        tva_coll = vat["tva_collectee"]
        tva_theo = vat["tva_theorique"]
        tva_ded = round(vat["tva_deductible_immo"] + vat["tva_deductible_abs"], 2)
        ecart = round(tva_coll - tva_theo, 2)

        checks.append({
            "code": "TVA-COLLECTEE-POSITIVE",
            "form": "3310-CA3",
            "zone": "16",
            "label": "Cohérence TVA brute collectée (ligne 16 ≥ 0)",
            "blocking": True,
            "severity": "ERROR",
            "ok": tva_coll >= -0.01,
            "detail": f"TVA collectée : {tva_coll:,.2f} €",
        })
        checks.append({
            "code": "TVA-DEDUCTIBLE-POSITIVE",
            "form": "3310-CA3",
            "zone": "23",
            "label": "Cohérence TVA déductible totale (ligne 23 ≥ 0)",
            "blocking": True,
            "severity": "ERROR",
            "ok": tva_ded >= -0.01,
            "detail": f"TVA déductible : {tva_ded:,.2f} € (Immos {vat['tva_deductible_immo']:,.2f} € + ABS {vat['tva_deductible_abs']:,.2f} €)",
        })
        checks.append({
            "code": "TVA-CADRAGE-CA",
            "form": "3310-CA3",
            "zone": "08",
            "label": "Cadrage TVA collectée comptabilisée vs TVA théorique sur CA (classe 7)",
            "blocking": False,
            "severity": "WARNING",
            "ok": abs(ecart) < 5.0,
            "detail": (
                f"Cadrage conforme (écart {ecart:+,.2f} €)"
                if abs(ecart) < 5.0
                else f"Écart détecté de {ecart:+,.2f} € entre TVA collectée ({tva_coll:,.2f} €) et théorique ({tva_theo:,.2f} €) — vérifiez l'onglet Cadrage TVA."
            ),
        })

        return self._format_report(
            flow_type="TVA",
            checks=checks,
            extra_summary={
                "millesime": fy.millesime,
                "tva_regime": vat_regime(company, fy),
                "period_label": period_label or vat["period_label"],
                "tva_collectee": tva_coll,
                "tva_deductible": tva_ded,
                "tva_nette": round(tva_coll - vat["tva_deductible_totale"], 2),
            },
        )

    @staticmethod
    def _format_report(flow_type: str, checks: List[dict], extra_summary: Dict[str, Any]) -> dict:
        blocking_errors = [
            {
                "code": c["code"],
                "severity": "ERROR",
                "form": c["form"],
                "zone": c["zone"],
                "label": c["label"],
                "message": c["detail"],
            }
            for c in checks
            if c["blocking"] and not c["ok"]
        ]
        warnings = [
            {
                "code": c["code"],
                "severity": "WARNING",
                "form": c["form"],
                "zone": c["zone"],
                "label": c["label"],
                "message": c["detail"],
            }
            for c in checks
            if not c["blocking"] and not c["ok"]
        ]
        passed_count = sum(1 for c in checks if c["ok"])
        return {
            "flow_type": flow_type,
            "is_valid": len(blocking_errors) == 0,
            "blocking_errors": blocking_errors,
            "warnings": warnings,
            "checks": checks,
            "summary": {
                "total_checks": len(checks),
                "passed_checks": passed_count,
                "errors_count": len(blocking_errors),
                "warnings_count": len(warnings),
                **extra_summary,
            },
        }
