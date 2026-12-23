"""
Moteur générique multi-régimes `LiasseBuilderService` :
- Couvre tous les régimes fiscaux français :
  * REEL_SIMPLIFIE (IS / IR) -> 2033-A-SD à 2033-G-SD (+ 2065-SD / 2065-bis-SD si IS, 2031-SD si IR)
  * REEL_NORMAL (IS / IR)    -> 2050-SD à 2058-C-SD, 2059-E-SD (+ 2065-SD / 2065-bis-SD si IS, 2031-SD si IR)
  * BNC (IR)                 -> 2035-SD, 2035-A-SD, 2035-B-SD, 2035-E-SD
  * SCI (IR / IS)            -> 2072-S-SD, 2072-S-A1-SD, 2072-S-A2-SD, 2072-C-SD (ou 2065+2033 si IS)
- Charge automatiquement les fichiers de schémas modulaires JSON depuis
  `backend/data/millesimes/{year}/schemas/*.json`.
- Évalue les `pcg_rules`, les champs `COMPUTED` (AST sécurisé) et les `validation_rules`.
- Retourne un `EdiDeclarationPivot` directement consommable par le connecteur EDI (`EdiProvider`).
"""
from datetime import date
from typing import Any, Dict, List, Optional, Tuple
from fastapi import HTTPException
from sqlalchemy.orm import Session
from ...cerfa_editions import cerfa_number, edition_for_year, edition_info, natural_edition
from ...millesimes import get_millesime, load_modular_schemas
from ...models import Company, EntryLine, FiscalYear, JournalEntry, OLD_ZONE_PREFIX, LiasseZoneOverride, TaxFormAdjustment
from ..accounting import compute_liasse_balance
from ..cabinet import company_legal_context, tax_regime_flags
from ...millesime_schemas import schema_for_edition
from ..edi.schemas import EdiDeclarant, EdiDeclarationPivot, EdiFormPayload, ZoneValue
from ..liasse_engine import evaluate_liasse_from_millesime, get_zone_breakdown, validate_selected_forms_or_raise


def load_persisted_zone_overrides(
    db: Session,
    company_id: int,
    fiscal_year_id: int,
    millesime: int,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, dict]]]:
    """Charge les surcharges manuelles persistées en base pour un dossier/exercice/millésime."""
    rows = (
        db.query(LiasseZoneOverride)
        .filter(
            LiasseZoneOverride.company_id == company_id,
            LiasseZoneOverride.fiscal_year_id == fiscal_year_id,
            LiasseZoneOverride.millesime == millesime,
            ~LiasseZoneOverride.zone_code.startswith(OLD_ZONE_PREFIX, autoescape=True),
        )
        .all()
    )
    values_map: Dict[str, Dict[str, Any]] = {}
    meta_map: Dict[str, Dict[str, dict]] = {}
    for row in rows:
        values_map.setdefault(row.form_code, {})[row.zone_code] = row.override_value
        meta_map.setdefault(row.form_code, {})[row.zone_code] = {
            "id": row.id,
            "override_value": row.override_value,
            "reason": row.reason or "",
            "updated_by": row.updated_by or "Expert-Comptable",
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
    return values_map, meta_map


def set_aside_overrides(db: Session, company_id: int, fiscal_year_id: int) -> List[dict]:
    """Corrections manuelles saisies sur les anciens tableaux, non appliquées : la case a changé de sens."""
    rows = (
        db.query(LiasseZoneOverride)
        .filter(
            LiasseZoneOverride.company_id == company_id,
            LiasseZoneOverride.fiscal_year_id == fiscal_year_id,
            LiasseZoneOverride.zone_code.startswith(OLD_ZONE_PREFIX, autoescape=True),
        )
        .order_by(LiasseZoneOverride.form_code, LiasseZoneOverride.zone_code)
        .all()
    )
    return [
        {"form_code": r.form_code, "zone_code": r.zone_code, "former_zone": r.zone_code[len(OLD_ZONE_PREFIX):],
         "millesime": r.millesime, "value": r.override_value, "reason": r.reason or ""}
        for r in rows
    ]


def _credits_2069_rci(db: Session, adj: TaxFormAdjustment, millesime: int) -> float:
    from ..tax_forms import total_tax_credits  # import tardif : tax_forms dépend indirectement de ce module

    return total_tax_credits(db, adj, millesime)


def _reduced_rate_cap(db: Session, company: Company, fy: FiscalYear) -> float:
    from ..tax_forms import company_reduced_rate_cap  # import tardif, même raison

    return company_reduced_rate_cap(db, company, fy)


class LiasseBuilderService:
    """Construit un `EdiDeclarationPivot` complet et validé à partir d'une balance comptable et d'un millésime."""

    @staticmethod
    def resolve_schema_packs(regime: str, tax_system: str) -> Tuple[List[str], str]:
        """Retourne `(pack_names, form_type)` à charger selon le couple `(regime, tax_system)`."""
        reg = (regime or "REEL_SIMPLIFIE").strip().upper()
        ts = (tax_system or "IS").strip().upper()

        if reg == "BNC":
            return ["2035"], "2035"
        if reg == "SCI":
            if ts == "IS":
                return ["2065", "2033"], "2033"
            return ["2072"], "2072"
        if reg == "REEL_NORMAL":
            packs = ["2065", "2050_2059"] if ts == "IS" else ["2031", "2050_2059"]
            return packs, "2050"
        if reg == "REEL_SIMPLIFIE":
            packs = ["2065", "2033"] if ts == "IS" else ["2031", "2033"]
            return packs, "2033"
        raise ValueError(
            f"Régime fiscal non supporté : '{regime}'. Valeurs attendues : REEL_SIMPLIFIE, REEL_NORMAL, BNC, SCI."
        )

    @staticmethod
    def _default_rof(regime: str, tax_system: str) -> str:
        reg = (regime or "").upper()
        ts = (tax_system or "IS").upper()
        if reg == "BNC":
            return "BNC1"
        if reg == "SCI" and ts == "IR":
            return "RF1"
        return "IS1" if ts == "IS" else "BIC1"

    def build_with_report(
        self,
        balance: List[dict],
        millesime: int,
        regime: str,
        tax_system: str = "IS",
        declarant: Optional[EdiDeclarant] = None,
        period_start: Optional[date] = None,
        period_end: Optional[date] = None,
        balance_n1: Optional[List[dict]] = None,
        adjustments: Optional[Dict[str, Any]] = None,
        company_ctx: Optional[Dict[str, Any]] = None,
        selected_forms: Optional[List[str]] = None,
        sci_complete: bool = False,
        zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
        override_meta: Optional[Dict[str, Dict[str, dict]]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        strict: bool = False,
        form_edition: Optional[dict] = None,
    ) -> Tuple[EdiDeclarationPivot, dict]:
        reg = regime.strip().upper()
        ts = tax_system.strip().upper()
        pack_names, form_type = self.resolve_schema_packs(reg, ts)

        m_cfg = get_millesime(millesime)
        modular_schema = load_modular_schemas(millesime, pack_names=pack_names)
        if not modular_schema:
            raise ValueError(f"Aucun schéma modulaire trouvé pour le millésime {millesime} ({pack_names}).")

        # Préparer le contexte déclarant & entreprise
        dec = declarant or EdiDeclarant(
            siren="000000000",
            name="Entreprise",
            rof=self._default_rof(reg, ts),
        )
        c_ctx: Dict[str, Any] = {
            "name": dec.name,
            "siren": dec.siren,
            "rof_is": dec.rof,
            "owner_summary": "À renseigner",
            "owner_pct": 0.0,
            "capital_social": 0.0,
            "subsidiaries_note": "Aucune filiale renseignée dans le dossier",
            "accountant_name": "À renseigner",
        }
        if company_ctx:
            c_ctx.update(company_ctx)
        c_ctx.update(tax_regime_flags(reg, ts))  # le régime demandé prime sur celui du dossier

        edition = form_edition or edition_info(natural_edition(period_end or date(millesime, 12, 31), ts))
        modular_schema = schema_for_edition(modular_schema, edition["edition"])
        eval_cfg = {
            **m_cfg,
            "tables_schema": modular_schema,
            "form_edition": edition["edition"],
        }
        base_eval = evaluate_liasse_from_millesime(
            millesime_cfg=eval_cfg,
            balance_n=balance,
            balance_n1=balance_n1,
            adjustments=adjustments or {},
            company_ctx=c_ctx,
        )
        eval_result = (
            evaluate_liasse_from_millesime(
                millesime_cfg=eval_cfg,
                balance_n=balance,
                balance_n1=balance_n1,
                adjustments=adjustments or {},
                company_ctx=c_ctx,
                zone_overrides=zone_overrides,
            )
            if zone_overrides
            else base_eval
        )

        # Sélection des formulaires à embarquer dans le pivot
        all_loaded_codes = list(modular_schema.keys())
        if selected_forms:
            sel_set = set(selected_forms)
            target_codes = [c for c in all_loaded_codes if c in sel_set]
        elif reg == "SCI" and ts == "IR":
            if sci_complete:
                target_codes = [c for c in ["2072-C-SD", "2072-S-A1-SD", "2072-S-A2-SD"] if c in modular_schema]
            else:
                target_codes = [c for c in ["2072-S-SD", "2072-S-A1-SD", "2072-S-A2-SD"] if c in modular_schema]
        else:
            target_codes = all_loaded_codes

        if strict:
            validate_selected_forms_or_raise(eval_result, target_codes)

        revs = m_cfg.get("cerfa_revisions", {})
        reg_by_code = {f["code"]: f for f in m_cfg.get("forms_registry", [])}

        forms_dict: Dict[str, Dict[str, ZoneValue]] = {}
        forms_detail: List[EdiFormPayload] = []
        for fc in target_codes:
            fdata = eval_result["forms"].get(fc)
            if not fdata:
                continue
            combined_zones: Dict[str, ZoneValue] = {}
            for zk, zv in (fdata.get("text_zones") or {}).items():
                combined_zones[zk] = zv
            for zk, zv in (fdata.get("zones") or {}).items():
                combined_zones[zk] = zv
            forms_dict[fc] = combined_zones

            fmeta = reg_by_code.get(fc, {})
            c_base = str(fmeta.get("cerfa_base", ""))
            cerfa_ref = cerfa_number(fc, edition["edition"], c_base, revs)
            forms_detail.append(
                EdiFormPayload(
                    form_code=fc,
                    cerfa_ref=cerfa_ref,
                    edifact_code=fmeta.get("edifact_code", "").strip() or None,
                    zones=combined_zones,
                )
            )

        p_start = period_start or date(millesime, 1, 1)
        p_end = period_end or date(millesime, 12, 31)

        target_set = set(target_codes)
        relevant_validations = [vr for vr in eval_result["validation_results"] if vr["form"] in target_set]
        relevant_blocking = [vr for vr in relevant_validations if vr["blocking"] and not vr["ok"]]

        pivot_meta = {
            "packs_loaded": pack_names,
            "anc_2022_06_active": bool(m_cfg.get("anc_2022_06_active", True)),
            "form_edition": edition["edition"],
            "validation_passed": len(relevant_blocking) == 0,
            # Colonne « Net » de l'actif : sans code sur l'imprimé, mais attendue par le fichier EDI
            "net_values": {
                fc: {z: v for z, v in eval_result["values"].get(fc, {}).items() if z.endswith("_NET")}
                for fc in target_codes if str(modular_schema[fc].get("layout", "")).upper() == "BILAN_3_COLS"
            },
            **(metadata or {}),
        }

        pivot = EdiDeclarationPivot(
            millesime=millesime,
            procedure="EDI-TDFC",
            form_type=form_type,
            regime=reg,
            tax_system=ts,
            period_start=p_start,
            period_end=p_end,
            declarant=dec,
            forms=forms_dict,
            forms_detail=forms_detail,
            metadata=pivot_meta,
        )

        forms_schema_ui: List[dict] = []
        ov_map = zone_overrides or {}
        meta_map = override_meta or {}
        total_overrides_count = 0
        for fc in target_codes:
            fschema = modular_schema.get(fc)
            fdata = eval_result["forms"].get(fc)
            if not fschema or not fdata:
                continue
            fmeta = reg_by_code.get(fc, {})
            c_base = str(fmeta.get("cerfa_base", ""))
            cerfa_ref = cerfa_number(fc, edition["edition"], c_base, revs)
            base_vals = base_eval["values"].get(fc, {})
            base_texts = base_eval["forms"].get(fc, {}).get("text_zones", {})
            eff_vals = eval_result["values"].get(fc, {})
            eff_texts = fdata.get("text_zones", {})
            form_ov = ov_map.get(fc, {})
            form_ov_meta = meta_map.get(fc, {})

            ui_fields = []
            for fld in fschema.get("fields", []):
                zc = str(fld["zone_code"])
                ftype = str(fld.get("type", "NUMERIC")).upper()
                is_internal = bool(fld.get("internal")) or (
                    str(fschema.get("layout", "")).upper() == "BILAN_3_COLS"
                    and (zc.endswith("_NET") or zc.endswith("_BRUT"))
                )
                base_v = base_texts.get(zc, "") if ftype == "TEXT" else float(base_vals.get(zc, 0.0))
                eff_v = eff_texts.get(zc, "") if ftype == "TEXT" else float(eff_vals.get(zc, 0.0))
                is_ov = zc in form_ov and form_ov[zc] is not None and form_ov[zc] != ""
                if is_ov and not is_internal:
                    total_overrides_count += 1
                z_meta = form_ov_meta.get(zc, {})
                ui_fields.append({
                    "zone_code": zc,
                    "column": fld.get("column", "MONTANT"),
                    "row_key": fld.get("row_key"),
                    "label": fld["label"],
                    "type": ftype,
                    "formula": fld.get("formula"),
                    "is_total": bool(fld.get("is_total", False)),
                    "internal": is_internal,
                    "base_value": base_v,
                    "effective_value": eff_v,
                    "is_overridden": is_ov,
                    "override_reason": z_meta.get("reason") if is_ov else None,
                    "override_updated_by": z_meta.get("updated_by") if is_ov else None,
                    "override_updated_at": z_meta.get("updated_at") if is_ov else None,
                })

            forms_schema_ui.append({
                "form_code": fc,
                "title": fmeta.get("title", fc),
                "cerfa_ref": cerfa_ref,
                "edifact_code": fmeta.get("edifact_code", "").strip(),
                "layout": fschema.get("layout", "STANDARD"),
                "summary_value": fdata.get("summary_value", "—"),
                "fields": ui_fields,
                "validation_results": fdata.get("validation_results", []),
            })

        report = {
            "millesime": millesime,
            "form_edition": edition,
            "regime": reg,
            "tax_system": ts,
            "form_type": form_type,
            "packs_loaded": pack_names,
            "forms_included": target_codes,
            "validation_results": relevant_validations,
            "blocking_errors": relevant_blocking,
            "is_valid": len(relevant_blocking) == 0,
            "overrides_count": total_overrides_count,
            "forms_display": {fc: eval_result["forms"][fc] for fc in target_codes if fc in eval_result["forms"]},
            "forms_ui": forms_schema_ui,
        }
        return pivot, report

    def build(
        self,
        balance: List[dict],
        millesime: int,
        regime: str,
        tax_system: str = "IS",
        declarant: Optional[EdiDeclarant] = None,
        period_start: Optional[date] = None,
        period_end: Optional[date] = None,
        balance_n1: Optional[List[dict]] = None,
        adjustments: Optional[Dict[str, Any]] = None,
        company_ctx: Optional[Dict[str, Any]] = None,
        selected_forms: Optional[List[str]] = None,
        sci_complete: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
        strict: bool = False,
    ) -> EdiDeclarationPivot:
        pivot, _ = self.build_with_report(
            balance=balance,
            millesime=millesime,
            regime=regime,
            tax_system=tax_system,
            declarant=declarant,
            period_start=period_start,
            period_end=period_end,
            balance_n1=balance_n1,
            adjustments=adjustments,
            company_ctx=company_ctx,
            selected_forms=selected_forms,
            sci_complete=sci_complete,
            metadata=metadata,
            strict=strict,
        )
        return pivot

    def build_from_company_db(
        self,
        db: Session,
        company_id: int,
        fiscal_year_id: int,
        millesime_override: Optional[int] = None,
        regime_override: Optional[str] = None,
        tax_system_override: Optional[str] = None,
        selected_forms: Optional[List[str]] = None,
        sci_complete: bool = False,
        zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        strict: bool = False,
    ) -> Tuple[EdiDeclarationPivot, dict, Company, FiscalYear]:
        company = db.query(Company).filter(Company.id == company_id).first()
        fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
            .first()
        )
        if not company or not fy:
            raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

        bal_n = compute_liasse_balance(db, company.id, fy.id)
        prev_fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.company_id == company.id, FiscalYear.millesime == fy.millesime - 1)
            .first()
        )
        bal_n1 = compute_liasse_balance(db, company.id, prev_fy.id) if prev_fy else None

        adj_row = (
            db.query(TaxFormAdjustment)
            .filter(TaxFormAdjustment.company_id == company.id, TaxFormAdjustment.fiscal_year_id == fy.id)
            .first()
        )
        adjustments = (
            {
                "reintegrations_fiscales": float(adj_row.reintegrations_fiscales or 0.0),
                "deductions_fiscales": float(adj_row.deductions_fiscales or 0.0),
                "deficits_anterieurs": float(adj_row.deficits_anterieurs or 0.0),
                "effectif_moyen": float(adj_row.effectif_moyen or 0.0),
                "frais_reception": float(adj_row.frais_reception or 0.0),
                "cadeaux_clients": float(adj_row.cadeaux_clients or 0.0),
                "credits_impot": _credits_2069_rci(db, adj_row, fy.millesime),
                "dividendes": 0.0,
                "forfait_gestion_sci": 20.0,
            }
            if adj_row
            else {"forfait_gestion_sci": 20.0}
        )
        adjustments["plafond_taux_reduit"] = _reduced_rate_cap(db, company, fy)
        if (tax_system_override or company.tax_system or "IS").strip().upper() != "IS":
            adjustments["deficits_anterieurs"] = 0.0  # à l'IR, un déficit s'impute chez l'exploitant ou l'associé

        target_millesime = int(millesime_override) if millesime_override else fy.millesime
        target_regime = regime_override or company.tax_regime
        target_tax_system = tax_system_override or company.tax_system

        declarant = EdiDeclarant(
            siren=company.siren,
            siret=company.siret,
            name=company.name,
            legal_form=company.legal_form,
            ape_code=company.ape_code,
            rof=getattr(company, "rof_is", None) or self._default_rof(target_regime, target_tax_system),
            address=company.address,
            postal_code=company.postal_code,
            city=company.city,
        )
        company_ctx = {
            "name": company.name,
            "siren": company.siren,
            "rof_is": declarant.rof,
            **company_legal_context(db, company),
        }

        persisted_ov, persisted_meta = load_persisted_zone_overrides(
            db, company.id, fy.id, target_millesime
        )
        merged_ov: Dict[str, Dict[str, Any]] = {
            fc: dict(zmap) for fc, zmap in persisted_ov.items()
        }
        if zone_overrides:
            for fc, zmap in zone_overrides.items():
                dst = merged_ov.setdefault(fc, {})
                for zc, zv in (zmap or {}).items():
                    if zv is None or zv == "":
                        dst.pop(zc, None)
                    else:
                        dst[zc] = zv

        pivot, report = self.build_with_report(
            balance=bal_n,
            millesime=target_millesime,
            regime=target_regime,
            tax_system=target_tax_system,
            declarant=declarant,
            period_start=fy.start_date,
            period_end=fy.end_date,
            balance_n1=bal_n1,
            adjustments=adjustments,
            company_ctx=company_ctx,
            selected_forms=selected_forms,
            sci_complete=sci_complete,
            zone_overrides=merged_ov or None,
            override_meta=persisted_meta,
            metadata=metadata,
            strict=strict,
            form_edition=edition_for_year(fy.end_date, target_tax_system, fy.millesime, target_millesime),
        )
        return pivot, report, company, fy

    def get_zone_breakdown_from_db(
        self,
        db: Session,
        company_id: int,
        fiscal_year_id: int,
        form_code: str,
        zone_code: str,
        millesime_override: Optional[int] = None,
        regime_override: Optional[str] = None,
        tax_system_override: Optional[str] = None,
    ) -> dict:
        """Retourne le drill-down PCG complet + écritures récentes + métadonnées de surcharge pour une case."""
        company = db.query(Company).filter(Company.id == company_id).first()
        fy = (
            db.query(FiscalYear)
            .filter(FiscalYear.id == fiscal_year_id, FiscalYear.company_id == company_id)
            .first()
        )
        if not company or not fy:
            raise HTTPException(status_code=404, detail="Dossier ou exercice introuvable.")

        target_millesime = int(millesime_override) if millesime_override else fy.millesime
        target_regime = (regime_override or company.tax_regime or "REEL_SIMPLIFIE").strip().upper()
        target_tax_system = (tax_system_override or company.tax_system or "IS").strip().upper()

        pack_names, _ = self.resolve_schema_packs(target_regime, target_tax_system)
        m_cfg = get_millesime(target_millesime)
        modular_schema = load_modular_schemas(target_millesime, pack_names=pack_names)
        # Fallback si le formulaire demandé appartient à un autre pack du millésime (ex: consultation directe)
        if form_code not in modular_schema:
            all_modular = load_modular_schemas(target_millesime)
            if form_code in all_modular:
                modular_schema = all_modular

        bal_n = compute_liasse_balance(db, company.id, fy.id)
        adj_row = (
            db.query(TaxFormAdjustment)
            .filter(TaxFormAdjustment.company_id == company.id, TaxFormAdjustment.fiscal_year_id == fy.id)
            .first()
        )
        adjustments = (
            {
                "reintegrations_fiscales": float(adj_row.reintegrations_fiscales or 0.0),
                "deductions_fiscales": float(adj_row.deductions_fiscales or 0.0),
                "deficits_anterieurs": float(adj_row.deficits_anterieurs or 0.0),
                "effectif_moyen": float(adj_row.effectif_moyen or 0.0),
                "frais_reception": float(adj_row.frais_reception or 0.0),
                "cadeaux_clients": float(adj_row.cadeaux_clients or 0.0),
                "credits_impot": _credits_2069_rci(db, adj_row, fy.millesime),
                "dividendes": 0.0,
                "forfait_gestion_sci": 20.0,
            }
            if adj_row
            else {"forfait_gestion_sci": 20.0}
        )
        adjustments["plafond_taux_reduit"] = _reduced_rate_cap(db, company, fy)
        if (tax_system_override or company.tax_system or "IS").strip().upper() != "IS":
            adjustments["deficits_anterieurs"] = 0.0  # à l'IR, un déficit s'impute chez l'exploitant ou l'associé
        company_ctx = {
            "name": company.name,
            "siren": company.siren,
            "rof_is": getattr(company, "rof_is", None) or self._default_rof(target_regime, target_tax_system),
            **company_legal_context(db, company),
        }

        persisted_ov, persisted_meta = load_persisted_zone_overrides(
            db, company.id, fy.id, target_millesime
        )
        edition = edition_for_year(fy.end_date, target_tax_system, fy.millesime, target_millesime)
        eval_cfg = {**m_cfg, "tables_schema": modular_schema, "form_edition": edition["edition"]}
        breakdown = get_zone_breakdown(
            millesime_cfg=eval_cfg,
            balance_n=bal_n,
            form_code=form_code,
            zone_code=zone_code,
            adjustments=adjustments,
            company_ctx=company_ctx,
            zone_overrides=persisted_ov or None,
        )

        # Récupérer jusqu'à 25 écritures récentes alimentant les comptes contributeurs
        acc_nums = sorted({a["account_num"] for a in breakdown.get("pcg_breakdown", {}).get("accounts", [])})
        recent_movements: List[dict] = []
        if acc_nums:
            q_moves = (
                db.query(EntryLine, JournalEntry)
                .join(JournalEntry, EntryLine.entry_id == JournalEntry.id)
                .filter(
                    JournalEntry.company_id == company.id,
                    JournalEntry.fiscal_year_id == fy.id,
                    EntryLine.account_num.in_(acc_nums),
                )
                .order_by(JournalEntry.ecriture_date.desc(), JournalEntry.id.desc())
                .limit(25)
                .all()
            )
            for line, entry in q_moves:
                recent_movements.append({
                    "entry_id": entry.id,
                    "ecriture_num": entry.ecriture_num,
                    "ecriture_date": entry.ecriture_date.isoformat(),
                    "journal_code": entry.journal_code,
                    "account_num": line.account_num,
                    "account_label": line.account_label,
                    "piece_ref": entry.piece_ref,
                    "label": line.line_label or entry.label,
                    "debit": round(float(line.debit or 0.0), 2),
                    "credit": round(float(line.credit or 0.0), 2),
                })

        z_meta = persisted_meta.get(form_code, {}).get(zone_code)
        breakdown["millesime"] = target_millesime
        breakdown["form_edition"] = edition
        breakdown["override"] = z_meta
        breakdown["recent_movements"] = recent_movements
        return breakdown
