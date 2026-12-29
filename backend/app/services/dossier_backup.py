"""
Sauvegarde & restauration sélective par dossier(s) au choix (`dossiers/dossier_<id>/`).

Format d'archive ZIP (`scope = "dossiers"`, `format_version = 2`) :
- `manifest.json`
- `dossiers/dossier_<id>/metadata.json`
- `dossiers/dossier_<id>/data.json`    (tables SQL du dossier, dans l'ordre topologique)
- `dossiers/dossier_<id>/ged/<fichier>` (pièces justificatives physiques de ce dossier uniquement)
"""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import Date, DateTime, Text, delete, select, type_coerce
from sqlalchemy.orm import Session

from .. import database as _db_mod
from ..database import Base, EncryptedText, guards_lifted
from ..auth.context import ROLE_CLIENT
from ..models import AuditChainBlock, AuditChainHead, Company, DossierAccess, LocalUser
from .paf import EVENT_RESTORE, append_audit_block, rebase_restored_chain, sign_existing_chain
from .usage import refuse_second_company
from .storage import get_dossier_dir, get_dossier_ged_dir, resolve_ged_path

ARCHIVE_FORMAT_VERSION = 2


@dataclass(frozen=True)
class TableSpec:
    name: str
    scope: str = "company_id"  # "company", "company_id", "via_entry", "via_opportunity"
    fk_map: Dict[str, str] = field(default_factory=dict)  # col -> target_table_name
    user_cols: tuple[str, ...] = ()


# Ordre topologique strict des tables dépendant d'un dossier (`Company`).
# Remarque : `mcp_call_logs` est volontairement exclue (journal global d'appels MCP).
DOSSIER_TABLES_SPEC: tuple[TableSpec, ...] = (
    TableSpec("companies", scope="company"),
    # Niveau 1 (dépend uniquement de `companies`)
    TableSpec("dossier_access", user_cols=("user_id",)),
    TableSpec("fiscal_years"),
    TableSpec("accounts"),
    TableSpec("journals"),
    TableSpec("third_parties"),
    TableSpec("fixed_assets"),
    TableSpec("bank_connections"),
    TableSpec("bank_rules"),
    TableSpec("audit_chain_blocks"),
    TableSpec("loans"),
    TableSpec("leasing_contracts"),
    TableSpec("lab_assessments"),
    TableSpec("supplier_ocr_rules"),
    TableSpec("edi_configurations"),
    TableSpec("edi_software_profiles"),
    TableSpec("company_revision_settings"),
    TableSpec("crm_pipeline_stages"),
    TableSpec("crm_automation_rules", user_cols=("membre_id",)),
    TableSpec("time_entries", user_cols=("user_id",)),
    TableSpec("return_beneficiaries"),
    TableSpec("return_lines", fk_map={"beneficiary_id": "return_beneficiaries"}),
    # Niveau 2
    TableSpec("journal_entries", fk_map={"fiscal_year_id": "fiscal_years", "reversal_of_id": "journal_entries"}),
    # Niveau 2b / 3
    TableSpec("entry_lines", scope="via_entry", fk_map={"entry_id": "journal_entries"}),
    TableSpec(
        "bank_transactions",
        fk_map={"connection_id": "bank_connections", "linked_entry_id": "journal_entries"},
    ),
    TableSpec("tax_form_adjustments", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec(
        "facturx_invoices",
        fk_map={"fiscal_year_id": "fiscal_years", "linked_entry_id": "journal_entries"},
    ),
    TableSpec("edi_transmissions", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec("care_capital_items", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec("revision_cycles", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec(
        "ged_documents",
        fk_map={"fiscal_year_id": "fiscal_years", "linked_entry_id": "journal_entries"},
    ),
    TableSpec("document_requests", fk_map={"fiscal_year_id": "fiscal_years", "linked_entry_id": "journal_entries"}),
    TableSpec("annual_legal_files", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec("client_deposits", fk_map={"request_id": "document_requests", "ged_document_id": "ged_documents"}),
    TableSpec("shared_documents", fk_map={"ged_document_id": "ged_documents"}),
    TableSpec("payment_batches"),
    TableSpec("payment_orders", fk_map={"batch_id": "payment_batches", "linked_entry_id": "journal_entries"}),
    TableSpec("ai_workflow_proposals", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec(
        "analytic_allocations",
        fk_map={"fiscal_year_id": "fiscal_years", "entry_line_id": "entry_lines"},
    ),
    TableSpec("budget_lines", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec(
        "commercial_docs",
        fk_map={
            "fiscal_year_id": "fiscal_years",
            "third_party_id": "third_parties",
            "linked_entry_id": "journal_entries",
        },
    ),
    TableSpec("commercial_doc_lines", fk_map={"doc_id": "commercial_docs"}),
    TableSpec("commercial_doc_links", fk_map={"doc_id": "commercial_docs", "quote_id": "commercial_docs"}),
    TableSpec("company_logos"),
    TableSpec(
        "purchase_invoices",
        fk_map={"third_party_id": "third_parties", "linked_entry_id": "journal_entries", "ged_document_id": "ged_documents"},
    ),
    TableSpec("cabinet_sendings", fk_map={"ged_document_id": "ged_documents", "facturx_invoice_id": "facturx_invoices"}),
    TableSpec("electronic_addresses", fk_map={"third_party_id": "third_parties"}),
    TableSpec(
        "electronic_invoices",
        fk_map={"facturx_invoice_id": "facturx_invoices", "purchase_invoice_id": "purchase_invoices", "ged_document_id": "ged_documents"},
    ),
    TableSpec("electronic_invoice_events", fk_map={"electronic_invoice_id": "electronic_invoices"}),
    TableSpec("crm_catalog_items"),
    TableSpec("crm_contacts", fk_map={"third_party_id": "third_parties"}),
    TableSpec("billing_subscriptions", fk_map={"third_party_id": "third_parties"}),
    TableSpec("billing_subscription_periods", fk_map={"subscription_id": "billing_subscriptions", "doc_id": "commercial_docs"}),
    TableSpec(
        "expense_reports",
        fk_map={"fiscal_year_id": "fiscal_years", "linked_entry_id": "journal_entries"},
    ),
    TableSpec("fx_operations", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec("account_revision_states", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec("liasse_zone_overrides", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec("tva_period_locks", fk_map={"fiscal_year_id": "fiscal_years"}),
    TableSpec(
        "crm_prospects",
        fk_map={"converted_third_party_id": "third_parties"},
        user_cols=("responsable_id",),
    ),
    TableSpec("crm_automation_executions", fk_map={"rule_id": "crm_automation_rules"}),
    # Niveau 3b / 4
    TableSpec(
        "crm_opportunities",
        fk_map={"prospect_id": "crm_prospects", "stage_id": "crm_pipeline_stages"},
        user_cols=("responsable_id",),
    ),
    TableSpec("crm_opportunity_quotes", fk_map={"opportunity_id": "crm_opportunities", "doc_id": "commercial_docs"}),
    TableSpec(
        "crm_opportunity_history",
        scope="via_opportunity",
        fk_map={
            "opportunity_id": "crm_opportunities",
            "stage_before_id": "crm_pipeline_stages",
            "stage_after_id": "crm_pipeline_stages",
        },
    ),
    TableSpec(
        "crm_propositions",
        fk_map={
            "prospect_id": "crm_prospects",
            "third_party_id": "third_parties",
            "opportunity_id": "crm_opportunities",
            "linked_doc_id": "commercial_docs",
        },
        user_cols=("responsable_id",),
    ),
    TableSpec(
        "crm_activities",
        fk_map={"prospect_id": "crm_prospects", "third_party_id": "third_parties"},
        user_cols=("created_by_id",),
    ),
    TableSpec(
        "crm_tasks",
        fk_map={"prospect_id": "crm_prospects", "third_party_id": "third_parties"},
        user_cols=("assigne_id",),
    ),
    TableSpec(
        "crm_reclamations",
        fk_map={"third_party_id": "third_parties"},
        user_cols=("responsable_id",),
    ),
)

_SPEC_BY_NAME: Dict[str, TableSpec] = {s.name: s for s in DOSSIER_TABLES_SPEC}


def _serialize_value(val: Any) -> Any:
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, date):
        return val.isoformat()
    return val


def _deserialize_value(col: Any, val: Any) -> Any:
    if val is None:
        return None
    col_type = col.type
    if isinstance(col_type, DateTime) and isinstance(val, str):
        try:
            return datetime.fromisoformat(val)
        except ValueError:
            return None
    if isinstance(col_type, Date) and not isinstance(col_type, DateTime) and isinstance(val, str):
        try:
            return date.fromisoformat(val[:10])
        except ValueError:
            return None
    return val


def _select_table_rows(
    db: Session,
    spec: TableSpec,
    company_id: int,
    entry_ids: List[int],
    opportunity_ids: List[int],
) -> List[Dict[str, Any]]:
    table = Base.metadata.tables[spec.name]
    if spec.scope == "company":
        stmt = select(table).where(table.c.id == company_id)
    elif spec.scope == "company_id":
        stmt = select(table).where(table.c.company_id == company_id)
    elif spec.scope == "via_entry":
        if not entry_ids:
            return []
        stmt = select(table).where(table.c.entry_id.in_(entry_ids))
    elif spec.scope == "via_opportunity":
        if not opportunity_ids:
            return []
        stmt = select(table).where(table.c.opportunity_id.in_(opportunity_ids))
    else:
        raise ValueError(f"Scope inconnu : {spec.scope}")

    if "id" in table.c:
        stmt = stmt.order_by(table.c.id.asc())

    # Un secret part chiffré dans l'archive : seul un poste qui a la clé peut le relire
    stmt = stmt.with_only_columns(*(type_coerce(c, Text).label(c.name) if isinstance(c.type, EncryptedText) else c for c in table.c))
    rows = db.execute(stmt).mappings().all()
    return [{k: _serialize_value(v) for k, v in dict(r).items()} for r in rows]


def _delete_company_rows(db: Session, company_id: int) -> None:
    """Supprime toutes les lignes SQL d'un dossier dans l'ordre strictement inverse des dépendances."""
    je_table = Base.metadata.tables["journal_entries"]
    opp_table = Base.metadata.tables["crm_opportunities"]

    entry_ids = [
        r[0]
        for r in db.execute(select(je_table.c.id).where(je_table.c.company_id == company_id)).all()
    ]
    opportunity_ids = [
        r[0]
        for r in db.execute(select(opp_table.c.id).where(opp_table.c.company_id == company_id)).all()
    ]

    for spec in reversed(DOSSIER_TABLES_SPEC):
        table = Base.metadata.tables[spec.name]
        if spec.scope == "company":
            db.execute(delete(AuditChainHead).where(AuditChainHead.company_id == company_id))
            db.execute(delete(table).where(table.c.id == company_id))
        elif spec.scope == "company_id":
            db.execute(delete(table).where(table.c.company_id == company_id))
        elif spec.scope == "via_entry":
            if entry_ids:
                db.execute(delete(table).where(table.c.entry_id.in_(entry_ids)))
        elif spec.scope == "via_opportunity":
            if opportunity_ids:
                db.execute(delete(table).where(table.c.opportunity_id.in_(opportunity_ids)))
    db.flush()


def _free_ids(db: Session, table, rows: List[Dict[str, Any]]) -> bool:
    """Vrai si toutes les lignes peuvent reprendre leur identifiant d'origine : les empreintes restent alors valables."""
    ids = [int(r["id"]) for r in rows if r.get("id") is not None]
    return bool(ids) and not any(
        db.execute(select(table.c.id).where(table.c.id.in_(ids[i : i + 500])).limit(1)).first() for i in range(0, len(ids), 500)
    )


def _chain_end(db: Session, company_id: int) -> Optional[dict]:
    """Fin de la piste d'audit que la restauration va remplacer : elle sera citée dans la nouvelle."""
    last = (
        db.query(AuditChainBlock).filter(AuditChainBlock.company_id == company_id).order_by(AuditChainBlock.block_index.desc()).first()
    )
    return {"blocs": last.block_index, "derniere_empreinte": last.block_hash} if last else None


def _without_duplicates(table_name: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Archive d'une ancienne version : un compte ou un journal en double est repris une fois, un tiers est renommé."""
    seen = set()
    kept = []
    for row in rows:
        if table_name == "accounts":
            key = row.get("number")
        elif table_name == "journals":
            key = row.get("code")
        else:
            code, number = str(row.get("code_aux") or ""), 2
            while (row.get("party_type"), row.get("code_aux")) in seen:
                row = {**row, "code_aux": f"{code[:26]}-{number}"}
                number += 1
            key = (row.get("party_type"), row.get("code_aux"))
        if key not in seen:
            seen.add(key)
            kept.append(row)
    return kept


def _normalize_company_ids(company_ids: Sequence[int]) -> List[int]:
    seen = set()
    result = []
    for raw in company_ids:
        cid = int(raw)
        if cid not in seen:
            seen.add(cid)
            result.append(cid)
    return result


def build_dossiers_backup_zip(
    db: Session,
    company_ids: Sequence[int],
    zip_path: Path,
    app_version: str = "",
) -> dict:
    """Construit une archive ZIP sélective contenant strictement les dossiers demandés."""
    ordered_ids = _normalize_company_ids(company_ids)
    if not ordered_ids:
        raise HTTPException(status_code=400, detail="Veuillez sélectionner au moins un dossier à sauvegarder.")

    companies = db.query(Company).filter(Company.id.in_(ordered_ids)).all()
    by_id = {c.id: c for c in companies}
    missing = [cid for cid in ordered_ids if cid not in by_id]
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"Dossier(s) introuvable(s) : {', '.join(str(x) for x in missing)}.",
        )

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    dossiers_manifest: List[dict] = []
    total_ged_files = 0
    total_entries = 0

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for cid in ordered_ids:
            company = by_id[cid]
            folder_rel = f"dossiers/dossier_{cid}"

            je_table = Base.metadata.tables["journal_entries"]
            opp_table = Base.metadata.tables["crm_opportunities"]
            entry_ids = [
                r[0] for r in db.execute(select(je_table.c.id).where(je_table.c.company_id == cid)).all()
            ]
            opportunity_ids = [
                r[0] for r in db.execute(select(opp_table.c.id).where(opp_table.c.company_id == cid)).all()
            ]

            tables_data: Dict[str, List[Dict[str, Any]]] = {}
            tables_counts: Dict[str, int] = {}
            for spec in DOSSIER_TABLES_SPEC:
                rows = _select_table_rows(db, spec, cid, entry_ids, opportunity_ids)
                tables_data[spec.name] = rows
                tables_counts[spec.name] = len(rows)

            # Pièces physiques GED strictement limitées à ce dossier
            archived_sources: Dict[Path, str] = {}
            used_arc_names: set[str] = set()

            def _reserve_ged_name(preferred_name: str) -> str:
                safe = Path(preferred_name).name or "piece.pdf"
                candidate = safe
                idx = 2
                while candidate.lower() in used_arc_names:
                    candidate = f"{Path(safe).stem}_{idx}{Path(safe).suffix}"
                    idx += 1
                used_arc_names.add(candidate.lower())
                return candidate

            ged_rows = tables_data.get("ged_documents", [])
            ged_files_count = 0
            for grow in ged_rows:
                resolved = resolve_ged_path(grow.get("file_path"), cid)
                if not resolved or not resolved.is_file():
                    continue
                resolved_abs = resolved.resolve()
                if resolved_abs in archived_sources:
                    rel_ged = archived_sources[resolved_abs]
                else:
                    arc_name = _reserve_ged_name(resolved_abs.name)
                    rel_ged = f"ged/{arc_name}"
                    archived_sources[resolved_abs] = rel_ged
                    zf.write(resolved_abs, arcname=f"{folder_rel}/{rel_ged}")
                    ged_files_count += 1
                grow["_archive_ged_rel"] = rel_ged

            # Inclut aussi tout fichier physique orphelin présent dans `dossiers/dossier_<id>/ged/`
            dossier_ged_dir = Path(_db_mod.DATA_DIR) / "dossiers" / f"dossier_{cid}" / "ged"
            if dossier_ged_dir.is_dir():
                for f in sorted(dossier_ged_dir.rglob("*")):
                    if not f.is_file():
                        continue
                    f_abs = f.resolve()
                    if f_abs in archived_sources:
                        continue
                    rel_sub = f.relative_to(dossier_ged_dir).as_posix()
                    if rel_sub.lower() in used_arc_names or Path(rel_sub).name.lower() in used_arc_names:
                        arc_name = _reserve_ged_name(f.name)
                        rel_ged = f"ged/{arc_name}"
                    else:
                        used_arc_names.add(Path(rel_sub).name.lower())
                        rel_ged = f"ged/{rel_sub}"
                    archived_sources[f_abs] = rel_ged
                    zf.write(f_abs, arcname=f"{folder_rel}/{rel_ged}")
                    ged_files_count += 1

            metadata = {
                "id": cid,
                "folder": folder_rel,
                "name": company.name,
                "siren": company.siren,
                "entries_count": tables_counts.get("journal_entries", 0),
                "ged_documents_count": tables_counts.get("ged_documents", 0),
                "ged_files_count": ged_files_count,
                "tables_counts": tables_counts,
            }
            zf.writestr(f"{folder_rel}/metadata.json", json.dumps(metadata, indent=2, ensure_ascii=False))
            zf.writestr(f"{folder_rel}/data.json", json.dumps(tables_data, ensure_ascii=False))

            dossiers_manifest.append(metadata)
            total_ged_files += ged_files_count
            total_entries += tables_counts.get("journal_entries", 0)

        created_at = datetime.now().isoformat(timespec="seconds")
        manifest = {
            "app": "ZLCompta",
            "version": app_version,
            "scope": "dossiers",
            "format_version": ARCHIVE_FORMAT_VERSION,
            "created_at": created_at,
            "company_ids": ordered_ids,
            "dossiers": dossiers_manifest,
            "ged_files_count": total_ged_files,
            "entries_count": total_entries,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))

    return {
        "filename": zip_path.name,
        "path": str(zip_path),
        "scope": "dossiers",
        "company_ids": ordered_ids,
        "dossiers": [
            {"id": d["id"], "name": d["name"], "siren": d["siren"], "folder": d["folder"]}
            for d in dossiers_manifest
        ],
        "size_bytes": zip_path.stat().st_size,
        "ged_files_count": total_ged_files,
        "entries_count": total_entries,
        "created_at": created_at,
    }


def _safe_extract_zip(raw_zip_bytes: bytes, dest_root: Path) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_zip_bytes), "r") as zf:
            root_resolved = dest_root.resolve()
            for member in zf.infolist():
                member_path = (dest_root / member.filename).resolve()
                if not member_path.is_relative_to(root_resolved):
                    raise HTTPException(status_code=400, detail="Archive ZIP non sécurisée (chemin invalide).")
                if member.is_dir():
                    member_path.mkdir(parents=True, exist_ok=True)
                else:
                    member_path.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, open(member_path, "wb") as dst:
                        shutil.copyfileobj(src, dst)
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="Archive ZIP corrompue.")


def restore_dossiers_backup_zip(
    db: Session,
    raw_zip_bytes: bytes,
    selected_company_ids: Optional[Sequence[int]] = None,
) -> dict:
    """Restaure 1 ou plusieurs dossiers depuis un `.zip` sélectif sans altérer les autres dossiers."""
    with tempfile.TemporaryDirectory(prefix="zlcompta_restore_dos_") as tmpdir:
        tmp_root = Path(tmpdir)
        _safe_extract_zip(raw_zip_bytes, tmp_root)

        manifest_file = tmp_root / "manifest.json"
        if not manifest_file.is_file():
            raise HTTPException(status_code=400, detail="Archive invalide : manifest.json introuvable.")
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except Exception:
            raise HTTPException(status_code=400, detail="manifest.json illisible.")

        if manifest.get("scope") != "dossiers":
            raise HTTPException(
                status_code=400,
                detail="Cette archive n'est pas une sauvegarde sélective par dossier (scope='dossiers' attendu).",
            )

        dossiers_meta = manifest.get("dossiers") or []
        if not isinstance(dossiers_meta, list) or not dossiers_meta:
            raise HTTPException(status_code=400, detail="Aucun dossier trouvé dans l'archive.")

        filter_set = set(_normalize_company_ids(selected_company_ids)) if selected_company_ids else None
        selected_metas = [
            m for m in dossiers_meta if filter_set is None or int(m.get("id", -1)) in filter_set
        ]
        if not selected_metas:
            raise HTTPException(status_code=400, detail="Aucun des dossiers sélectionnés n'est présent dans l'archive.")

        valid_user_ids = {r[0] for r in db.query(LocalUser.id).all()}
        # Le même numéro peut désigner un autre client ici : ses accès sont ceux de cette base, jamais ceux de l'archive
        client_ids = {r[0] for r in db.query(LocalUser.id).filter(LocalUser.role == ROLE_CLIENT)}
        restored_dossiers: List[dict] = []

        for meta in selected_metas:
            src_cid = int(meta["id"])
            folder_rel = str(meta.get("folder") or f"dossiers/dossier_{src_cid}")
            dossier_arc_dir = (tmp_root / folder_rel).resolve()
            if not dossier_arc_dir.is_relative_to(tmp_root.resolve()) or not dossier_arc_dir.is_dir():
                raise HTTPException(
                    status_code=400,
                    detail=f"Répertoire du dossier {src_cid} manquant dans l'archive.",
                )

            data_file = dossier_arc_dir / "data.json"
            if not data_file.is_file():
                raise HTTPException(
                    status_code=400,
                    detail=f"Fichier data.json manquant pour le dossier {src_cid}.",
                )
            tables_data: Dict[str, List[Dict[str, Any]]] = json.loads(data_file.read_text(encoding="utf-8"))
            company_rows = tables_data.get("companies") or []
            if len(company_rows) != 1:
                raise HTTPException(
                    status_code=400,
                    detail=f"Données société invalides pour le dossier {src_cid}.",
                )

            src_company = dict(company_rows[0])
            src_siren = str(src_company.get("siren") or "").strip()

            existing_by_siren = (
                db.query(Company).filter(Company.siren == src_siren).first() if src_siren else None
            )
            disk_backup_dir: Optional[Path] = None
            target_dir: Optional[Path] = None
            replaced_existing = False

            try:
                with guards_lifted(db):
                    replaced_chain = _chain_end(db, existing_by_siren.id) if existing_by_siren is not None else None
                    kept_clients = (
                        [u for (u,) in db.query(DossierAccess.user_id).filter(DossierAccess.company_id == existing_by_siren.id) if u in client_ids]
                        if existing_by_siren is not None
                        else []
                    )
                    if existing_by_siren is not None:
                        target_cid = existing_by_siren.id
                        replaced_existing = True
                        target_dir = Path(_db_mod.DATA_DIR) / "dossiers" / f"dossier_{target_cid}"
                        if target_dir.exists():
                            disk_backup_dir = tmp_root / f"_bkp_target_{target_cid}"
                            shutil.copytree(target_dir, disk_backup_dir)
                        _delete_company_rows(db, target_cid)
                    else:
                        refuse_second_company(db)
                        src_id_occupied = db.query(Company).filter(Company.id == src_cid).first() is not None
                        target_cid = None if src_id_occupied else src_cid

                    id_maps: Dict[str, Dict[int, int]] = {spec.name: {} for spec in DOSSIER_TABLES_SPEC}

                    # 1. Insertion de la ligne `companies`
                    comp_table = Base.metadata.tables["companies"]
                    comp_payload = {
                        col.name: _deserialize_value(col, src_company.get(col.name))
                        for col in comp_table.columns
                        if col.name in src_company and col.name != "id"
                    }
                    if target_cid is not None:
                        comp_payload["id"] = target_cid
                    res = db.execute(comp_table.insert().values(**comp_payload))
                    new_company_id = int(res.inserted_primary_key[0])
                    id_maps["companies"][src_cid] = new_company_id
                    target_cid = new_company_id

                    # Dossier physique cible préparé
                    target_dir = Path(_db_mod.DATA_DIR) / "dossiers" / f"dossier_{target_cid}"
                    target_ged_dir = target_dir / "ged"
                    if target_dir.exists():
                        shutil.rmtree(target_dir)
                    target_ged_dir.mkdir(parents=True, exist_ok=True)

                    # Copie des pièces GED depuis l'archive vers `dossiers/dossier_<target_cid>/ged/`
                    arc_ged_dir = dossier_arc_dir / "ged"
                    restored_ged_files = 0
                    if arc_ged_dir.is_dir():
                        for f in arc_ged_dir.rglob("*"):
                            if f.is_file():
                                rel = f.relative_to(arc_ged_dir)
                                dst = target_ged_dir / rel
                                dst.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(f, dst)
                                restored_ged_files += 1

                    # 2. Insertion des autres tables dans l'ordre topologique
                    for spec in DOSSIER_TABLES_SPEC[1:]:
                        rows = tables_data.get(spec.name) or []
                        if spec.name in ("accounts", "journals", "third_parties"):
                            rows = _without_duplicates(spec.name, rows)
                        if spec.name == "dossier_access":
                            rows = [r for r in rows if r.get("user_id") not in client_ids] + [{"user_id": u, "company_id": src_cid} for u in kept_clients]
                        if not rows:
                            continue
                        table = Base.metadata.tables[spec.name]
                        has_pk_id = "id" in table.c
                        keep_ids = has_pk_id and _free_ids(db, table, rows)

                        for raw_row in rows:
                            row = dict(raw_row)
                            old_id = row.get("id")
                            archive_ged_rel = row.pop("_archive_ged_rel", None)

                            payload: Dict[str, Any] = {}
                            for col in table.columns:
                                cname = col.name
                                if cname == "id":
                                    if keep_ids:
                                        payload["id"] = int(old_id)
                                    continue
                                if cname not in row:
                                    continue
                                val = row[cname]

                                if cname == "company_id":
                                    val = target_cid if val is not None else None
                                elif cname in spec.fk_map and val is not None:
                                    ref_table = spec.fk_map[cname]
                                    mapped = id_maps.get(ref_table, {}).get(int(val))
                                    if mapped is None and col.nullable:
                                        val = None
                                    elif mapped is not None:
                                        val = mapped
                                    elif spec.name == "crm_opportunity_history" and cname in (
                                        "stage_before_id",
                                        "stage_after_id",
                                    ):
                                        val = int(val)
                                elif cname in spec.user_cols and val is not None:
                                    if int(val) not in valid_user_ids:
                                        if not col.nullable:
                                            payload = None  # type: ignore[assignment]
                                            break
                                        val = None

                                payload[cname] = _deserialize_value(col, val)

                            if payload is None:
                                continue

                            if spec.name == "ged_documents":
                                if archive_ged_rel:
                                    rel_clean = archive_ged_rel[4:] if archive_ged_rel.startswith("ged/") else archive_ged_rel
                                    candidate_dst = (target_ged_dir / rel_clean).resolve()
                                    if candidate_dst.is_relative_to(target_ged_dir.resolve()):
                                        payload["file_path"] = str(candidate_dst)
                                else:
                                    # Repli : pointer vers le nom de fichier dans le nouveau dossier GED
                                    old_name = Path(str(payload.get("file_path") or "")).name
                                    if old_name:
                                        payload["file_path"] = str((target_ged_dir / old_name).resolve())

                            ins = db.execute(table.insert().values(**payload))
                            if has_pk_id and old_id is not None:
                                new_id = int(ins.inserted_primary_key[0])
                                id_maps[spec.name][int(old_id)] = new_id


                    # 3. Piste d'audit : empreintes adaptées si les identifiants ont changé, puis trace de la restauration
                    db.expire_all()
                    entry_ids, year_ids = id_maps["journal_entries"], id_maps["fiscal_years"]
                    if target_cid != src_cid or any(o != n for ids in (entry_ids, year_ids) for o, n in ids.items()):
                        rebase_restored_chain(db, target_cid, src_cid, entry_ids, year_ids)
                    sign_existing_chain(db, target_cid)
                    append_audit_block(
                        db,
                        company_id=target_cid,
                        event_type=EVENT_RESTORE,
                        reference=f"DOSSIER-{src_siren}",
                        payload={"sauvegarde_du": manifest.get("created_at"), "dossier_d_origine": src_cid, "piste_remplacee": replaced_chain},
                    )
                db.commit()
                restored_dossiers.append(
                    {
                        "source_id": src_cid,
                        "id": target_cid,
                        "name": src_company.get("name") or "",
                        "siren": src_siren,
                        "folder": f"dossiers/dossier_{target_cid}",
                        "replaced_existing": replaced_existing,
                        "ged_files_count": restored_ged_files,
                    }
                )
            except Exception:
                db.rollback()
                if target_dir is not None:
                    if target_dir.exists():
                        shutil.rmtree(target_dir, ignore_errors=True)
                    if disk_backup_dir is not None and disk_backup_dir.exists():
                        shutil.copytree(disk_backup_dir, target_dir)
                raise

        return {
            "status": "restored",
            "scope": "dossiers",
            "restored_count": len(restored_dossiers),
            "restored_dossiers": restored_dossiers,
            "companies_count": db.query(Company).count(),
        }


def inspect_backup_zip_manifest(zip_path: Path) -> dict:
    """Lit les métadonnées `manifest.json` d'un `.zip` local sans l'extraire."""
    info = {
        "scope": "cabinet",
        "company_ids": [],
        "dossier_labels": [],
    }
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            if "manifest.json" not in zf.namelist():
                return info
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            scope = str(manifest.get("scope") or "cabinet")
            info["scope"] = scope
            info["company_ids"] = [int(x) for x in (manifest.get("company_ids") or []) if str(x).isdigit()]
            if scope == "dossiers":
                info["dossier_labels"] = [
                    f"dossier_{d.get('id')} — {d.get('name')}"
                    for d in (manifest.get("dossiers") or [])
                ]
    except Exception:
        pass
    return info
