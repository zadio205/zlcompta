"""
Workflows Autonomes Palier 2 (Autonomie supervisée — Simulation + Validation 1 clic) :
1. `prepare_ged_batch_booking` : simule la comptabilisation en lot de la GED (achat/vente, doublons, pièces incomplètes).
2. `prepare_revision_workflow` : simule la révision complète (lettrage 401/411, amortissements, cut-off, créances douteuses > 1 an, TVA, 471, banque).
3. `generate_client_suspense_pack` : collecte les points en suspens, rédige le brouillon d'email client et exporte en PDF/DOCX.
4. `prepare_closing_and_liasse_check` : pré-contrôle bilan & liasse fiscale (DGFiP, FEC, PAF, résultat fiscal, IS, Dossier de Révision PDF).

Garde-fou fondamental : aucune simulation ne crée d'écriture ni ne clôture d'exercice.
L'application en base ne se fait que sur clic utilisateur explicite (écritures en brouillard `OUVERTE`).
"""
from __future__ import annotations

import json
import threading
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import (
    AiWorkflowProposal,
    BankTransaction,
    Company,
    FiscalYear,
    FixedAsset,
    GedDocument,
    JournalEntry,
)
from .accounting import compute_trial_balance
from .assets import compute_asset_year_values
from .closing import check_pre_closing
from .continuous import run_auto_depreciation
from .documents_ia import _section, enregistrer_document, enregistrer_octets_document
from .ged_ocr import (
    DATE_NOT_READ,
    book_ged_documents_batch,
    compute_company_ged_duplicates_map,
    extract_invoice_ocr_from_bytes,
    normalize_siren,
)
from .missions import PERIME, SANS_EXERCICE, TYPES as MISSIONS, appliquer as appliquer_mission, lettrer_groupes
from .missions.lettrage import analyser as analyser_lettrage
from .revision import compute_detailed_tva_cadrage
from .revision_dossier_pdf import build_complete_revision_dossier_pdf
from .revision_pro import (
    compute_company_anomalies,
    compute_cutoff_proposals,
    compute_doubtful_receivable_proposals,
    generate_cutoff_prorata_with_extourne,
    post_doubtful_receivable_od,
)
from .storage import resolve_ged_path
from .tax_forms import compute_all_tax_forms


def _eur(val: float) -> str:
    return f"{round(float(val or 0.0), 2):,.2f} €".replace(",", " ").replace(".", ",")


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _date_in_year(raw: Optional[str], fy: FiscalYear) -> Optional[date]:
    """Date lue sur la pièce, ramenée à la fin de l'exercice si elle en sort ; None si elle n'a pas été lue."""
    try:
        d = date.fromisoformat(str(raw or "")[:10])
    except ValueError:
        return None
    return d if fy.start_date <= d <= fy.end_date else fy.end_date


def _count_unreconciled_bank(db: Session, company_id: int) -> tuple[int, float, List[BankTransaction]]:
    txs = (
        db.query(BankTransaction)
        .filter(
            BankTransaction.company_id == company_id,
            BankTransaction.reconciled == False,  # noqa: E712
            BankTransaction.linked_entry_id.is_(None),
        )
        .order_by(BankTransaction.booking_date.asc(), BankTransaction.id.asc())
        .all()
    )
    total_abs = round(sum(abs(float(tx.amount_cents or 0)) / 100.0 for tx in txs), 2)
    return len(txs), total_abs, txs


def _estimate_lettrable_401_411(db: Session, company_id: int, fiscal_year_id: int) -> tuple[dict, List[List[int]]]:
    """Lignes 401/411 ouvertes et groupes certains de la mission Lettrage (lecture seule). Les cas douteux n'y sont pas."""
    res = analyser_lettrage(db, company_id, db.get(FiscalYear, fiscal_year_id))
    certains = [g["ligne_ids"] for g in res["groupes"] if g["categorie"] == "CERTAIN"]
    return {
        "open_lines_count": res["lignes_non_lettrees"],
        "candidate_pairs": len(certains),
        "candidate_lines": res["lignes_certaines"],
        "candidate_amount": res["montant_certain_cents"] / 100,
        "to_confirm_count": res["a_confirmer"],
        "actionable": bool(certains),
    }, certains


def _serialize_proposal(p: AiWorkflowProposal) -> dict:
    return {
        "proposal_id": p.id,
        "company_id": p.company_id,
        "fiscal_year_id": p.fiscal_year_id,
        "workflow_type": p.workflow_type,
        "status": p.status,
        "title": p.title,
        "summary": _safe_json_loads(p.summary_json, {}),
        "items": _safe_json_loads(p.items_json, []),
        "result": _safe_json_loads(p.result_json, None),
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "decided_at": p.decided_at.isoformat() if p.decided_at else None,
    }


def list_workflow_proposals(
    db: Session,
    company_id: int,
    fiscal_year_id: Optional[int] = None,
    limit: int = 20,
) -> List[dict]:
    q = db.query(AiWorkflowProposal).filter(AiWorkflowProposal.company_id == company_id)
    if fiscal_year_id is not None:
        q = q.filter(AiWorkflowProposal.fiscal_year_id == fiscal_year_id)
    rows = q.order_by(AiWorkflowProposal.id.desc()).limit(max(1, min(limit, 100))).all()
    return [_serialize_proposal(r) for r in rows]


# ==============================================================================
# 1. SIMULATION SAISIE EN LOT GED
# ==============================================================================

def simulate_ged_batch_proposal(
    db: Session,
    company: Company,
    fy: FiscalYear,
    include_duplicates: bool = False,
) -> dict:
    all_docs = (
        db.query(GedDocument)
        .filter(GedDocument.company_id == company.id)
        .order_by(GedDocument.id.asc())
        .all()
    )
    dup_map = compute_company_ged_duplicates_map(all_docs)
    pending_docs = [d for d in all_docs if (not d.linked_entry_id and d.status != "COMPTABILISE")]

    ready_items: List[dict] = []
    duplicate_items: List[dict] = []
    incomplete_items: List[dict] = []

    for doc in pending_docs:
        ocr = _safe_json_loads(doc.ocr_summary, {})
        if not isinstance(ocr, dict):
            ocr = {}

        amount_ttc = round(float(ocr.get("amount_ttc") or 0.0), 2)
        amount_ht = round(float(ocr.get("amount_ht") or 0.0), 2)
        amount_tva = round(float(ocr.get("amount_tva") or 0.0), 2)
        tva_rate = round(float(ocr.get("tva_rate") if ocr.get("tva_rate") is not None else 20.0), 2)

        # Si OCR manquant/vide mais fichier présent sur disque, on exécute l'extraction sans modifier la base
        if amount_ttc <= 0 and amount_ht <= 0:
            path = resolve_ged_path(doc.file_path, company.id)
            if path and path.is_file():
                try:
                    raw = path.read_bytes()
                    extracted = extract_invoice_ocr_from_bytes(
                        raw,
                        doc.filename,
                        db=db,
                        company_name=company.name,
                        company_siren=company.siren,
                        upload_category=doc.category or "",
                    )
                    if isinstance(extracted, dict):
                        ocr = {**ocr, **extracted}
                        amount_ttc = round(float(ocr.get("amount_ttc") or 0.0), 2)
                        amount_ht = round(float(ocr.get("amount_ht") or 0.0), 2)
                        amount_tva = round(float(ocr.get("amount_tva") or 0.0), 2)
                        tva_rate = round(float(ocr.get("tva_rate") if ocr.get("tva_rate") is not None else 20.0), 2)
                except Exception:
                    pass

        if amount_ttc <= 0 and amount_ht > 0:
            amount_tva = round(amount_ht * (tva_rate / 100.0), 2)
            amount_ttc = round(amount_ht + amount_tva, 2)
        elif amount_ht <= 0 and amount_ttc > 0:
            amount_ht = round(amount_ttc / (1.0 + tva_rate / 100.0), 2)
            amount_tva = round(amount_ttc - amount_ht, 2)
        elif amount_ht > 0 or amount_tva > 0:
            amount_ttc = round(amount_ht + amount_tva, 2)

        suggested_jrn = str(ocr.get("suggested_journal") or "AC").strip().upper()
        suggested_acc = str(ocr.get("suggested_account") or ("706000" if suggested_jrn == "VE" else "607000")).strip()
        is_sale = suggested_jrn == "VE" or suggested_acc.startswith("7")
        journal_code = "VE" if is_sale else (suggested_jrn if suggested_jrn in ("AC", "VE", "OD") else "AC")
        direction = "VENTE" if is_sale else "ACHAT"
        issue_date = _date_in_year(ocr.get("issue_date"), fy)
        supplier_name = str(ocr.get("supplier_name") or doc.filename).strip()[:120]
        invoice_number = str(ocr.get("invoice_number") or f"OCR-{doc.id}").strip()[:40]
        siren = normalize_siren(ocr.get("siren") or "")
        is_credit_note = bool(ocr.get("is_credit_note", False))

        dup_info = dup_map.get(doc.id) or {}
        is_dup = bool(dup_info.get("is_duplicate"))

        entry_item = {
            "doc_id": doc.id,
            "filename": doc.filename,
            "direction": direction,
            "journal_code": journal_code,
            "account_num": suggested_acc,
            "supplier_name": supplier_name,
            "invoice_number": invoice_number,
            "siren": siren,
            "issue_date": issue_date.isoformat() if issue_date else "",
            "amount_ht": amount_ht,
            "amount_tva": amount_tva,
            "amount_ttc": amount_ttc,
            "tva_rate": tva_rate,
            "is_credit_note": is_credit_note,
            "memorize_rule": True,
        }

        if is_dup and not include_duplicates:
            duplicate_items.append({
                "doc_id": doc.id,
                "filename": doc.filename,
                "supplier_name": supplier_name,
                "amount_ttc": amount_ttc,
                "reasons": (dup_info.get("reasons") or [])[:2],
            })
        elif amount_ttc <= 0:
            incomplete_items.append({
                "doc_id": doc.id,
                "filename": doc.filename,
                "category": doc.category,
                "reason": "Montant HT/TTC non détecté ou nul — pièce à vérifier manuellement.",
            })
        elif not issue_date:
            incomplete_items.append({"doc_id": doc.id, "filename": doc.filename, "category": doc.category, "reason": DATE_NOT_READ})
        else:
            ready_items.append(entry_item)

    total_ht = round(sum(it["amount_ht"] for it in ready_items), 2)
    total_tva = round(sum(it["amount_tva"] for it in ready_items), 2)
    total_ttc = round(sum(it["amount_ttc"] for it in ready_items), 2)
    achats_count = sum(1 for it in ready_items if it["direction"] == "ACHAT")
    ventes_count = sum(1 for it in ready_items if it["direction"] == "VENTE")

    proposal_id: Optional[int] = None
    ui_proposal: Optional[dict] = None
    if fy.is_closed:
        status = "EXERCICE_CLOTURE"
    elif not ready_items:
        status = "RIEN_A_SAISIR"
    else:
        status = "SIMULATION_PRETE"
        title = f"Saisie en lot GED — {len(ready_items)} pièce(s) ({_eur(total_ttc)} TTC)"
        summary = {
            "ready_count": len(ready_items),
            "achats_count": achats_count,
            "ventes_count": ventes_count,
            "total_ht": total_ht,
            "total_tva": total_tva,
            "total_ttc": total_ttc,
            "duplicates_skipped_count": len(duplicate_items),
            "incomplete_count": len(incomplete_items),
        }
        prop = AiWorkflowProposal(
            company_id=company.id,
            fiscal_year_id=fy.id,
            workflow_type="GED_BATCH",
            status="PENDING",
            title=title,
            summary_json=json.dumps(summary, ensure_ascii=False),
            items_json=json.dumps(ready_items, ensure_ascii=False),
        )
        db.add(prop)
        db.commit()
        db.refresh(prop)
        proposal_id = prop.id
        ui_proposal = {
            "proposal_id": prop.id,
            "workflow_type": "GED_BATCH",
            "status": prop.status,
            "title": title,
            "summary": summary,
            "preview_items": [
                {
                    "id": str(it["doc_id"]),
                    "label": f"{it['direction']} • {it['journal_code']} {it['account_num']} — {it['supplier_name']}",
                    "detail": f"{it['invoice_number']} ({it['issue_date']})",
                    "amount": it["amount_ttc"],
                }
                for it in ready_items[:10]
            ],
            "selectable_blocks": [],
        }

    return {
        "proposal_id": proposal_id,
        "status": status,
        "pending_ged_total": len(pending_docs),
        "ready_count": len(ready_items),
        "achats_count": achats_count,
        "ventes_count": ventes_count,
        "total_ht": total_ht,
        "total_tva": total_tva,
        "total_ttc": total_ttc,
        "duplicates_skipped_count": len(duplicate_items),
        "incomplete_count": len(incomplete_items),
        "ready_preview": ready_items[:10],
        "duplicates_preview": duplicate_items[:5],
        "incomplete_preview": incomplete_items[:5],
        "validation_note": (
            "Aucune écriture n'a été créée. Utilisez le bouton de validation sous la réponse pour enregistrer ces écritures en brouillard."
            if proposal_id
            else "Aucune nouvelle écriture à enregistrer."
        ),
        "ui_proposal": ui_proposal,
    }


# ==============================================================================
# 2. SIMULATION RÉVISION COMPLÈTE
# ==============================================================================

def simulate_revision_workflow_proposal(
    db: Session,
    company: Company,
    fy: FiscalYear,
    include_lettrage: bool = True,
    include_amortissements: bool = True,
    include_cutoff: bool = True,
    include_creances_douteuses: bool = True,
) -> dict:
    # A. Estimation lettrage 401/411
    lettrage_est, lettrage_groupes = _estimate_lettrable_401_411(db, company.id, fy.id) if include_lettrage else ({
        "open_lines_count": 0,
        "candidate_pairs": 0,
        "candidate_lines": 0,
        "candidate_amount": 0.0,
        "to_confirm_count": 0,
        "actionable": False,
    }, [])

    # B. Estimation dotations aux amortissements
    amort_info = {
        "already_booked": False,
        "existing_ecriture_num": None,
        "assets_count": 0,
        "total_dotation_economique": 0.0,
        "total_dotation_derogatoire": 0.0,
        "actionable": False,
    }
    if include_amortissements:
        existing_amort = (
            db.query(JournalEntry)
            .filter(
                JournalEntry.company_id == company.id,
                JournalEntry.fiscal_year_id == fy.id,
                (JournalEntry.source == "AMORTISSEMENT") | (JournalEntry.piece_ref == f"AMORT-{fy.millesime}"),
            )
            .first()
        )
        if existing_amort:
            amort_info["already_booked"] = True
            amort_info["existing_ecriture_num"] = existing_amort.ecriture_num
        else:
            assets = (
                db.query(FixedAsset)
                .filter(FixedAsset.company_id == company.id, FixedAsset.is_active == True)  # noqa: E712
                .all()
            )
            tot_eco = 0.0
            tot_der = 0.0
            cnt = 0
            for a in assets:
                vals = compute_asset_year_values(a, fy.start_date, fy.end_date)
                if not vals.get("exists_in_fy"):
                    continue
                eco = round(float(vals.get("dotation_economique") or 0.0), 2)
                der = round(float(vals.get("dotation_derogatoire") or 0.0), 2)
                if eco > 0 or der > 0:
                    cnt += 1
                    tot_eco = round(tot_eco + eco, 2)
                    tot_der = round(tot_der + der, 2)
            amort_info["assets_count"] = cnt
            amort_info["total_dotation_economique"] = tot_eco
            amort_info["total_dotation_derogatoire"] = tot_der
            amort_info["actionable"] = cnt > 0 and (tot_eco > 0 or tot_der > 0)

    # C. Propositions de cut-off (CCA / PCA / FNP / FAE)
    cutoff_actionable: List[dict] = []
    cutoff_info = {
        "actionable_count": 0,
        "counts_by_type": {"CCA": 0, "PCA": 0, "FNP": 0, "FAE": 0},
        "total_actionable_ht": 0.0,
        "preview": [],
    }
    if include_cutoff:
        co_rep = compute_cutoff_proposals(db, company.id, fy.id)
        cutoff_actionable = [p for p in (co_rep.get("proposals") or []) if p.get("actionable")]
        cutoff_info = {
            "actionable_count": len(cutoff_actionable),
            "counts_by_type": co_rep.get("counts_by_type") or {"CCA": 0, "PCA": 0, "FNP": 0, "FAE": 0},
            "total_actionable_ht": round(sum(float(p.get("cutoff_ht") or 0.0) for p in cutoff_actionable), 2),
            "preview": [
                {
                    "type": p.get("cutoff_type"),
                    "account": p.get("base_account"),
                    "label": str(p.get("label") or "")[:90],
                    "cutoff_ht": round(float(p.get("cutoff_ht") or 0.0), 2),
                    "period_start": p.get("period_start"),
                    "period_end": p.get("period_end"),
                }
                for p in cutoff_actionable[:8]
            ],
        }

    # D. Créances douteuses > 1 an
    doubtful_actionable: List[dict] = []
    doubtful_info = {
        "actionable_count": 0,
        "total_remaining_ttc": 0.0,
        "total_additional_provision_ht": 0.0,
        "preview": [],
    }
    if include_creances_douteuses:
        dr_rep = compute_doubtful_receivable_proposals(db, company.id, fy.id)
        doubtful_actionable = [p for p in (dr_rep.get("proposals") or []) if p.get("recommended_action") != "NONE"]
        doubtful_info = {
            "actionable_count": len(doubtful_actionable),
            "total_remaining_ttc": round(sum(float(p.get("remaining_ttc") or 0.0) for p in doubtful_actionable), 2),
            "total_additional_provision_ht": round(sum(float(p.get("additional_provision_ht") or 0.0) for p in doubtful_actionable), 2),
            "preview": [
                {
                    "client": str(p.get("client_name") or p.get("comp_aux_lib") or "Client")[:60],
                    "age_days": p.get("age_days"),
                    "remaining_ttc": round(float(p.get("remaining_ttc") or 0.0), 2),
                    "provision_pct": p.get("recommended_provision_pct"),
                    "additional_provision_ht": round(float(p.get("additional_provision_ht") or 0.0), 2),
                }
                for p in doubtful_actionable[:6]
            ],
        }

    # E. Contrôles de lecture (TVA, 471, banque)
    tva_rep = compute_detailed_tva_cadrage(db, company.id, fy.id)
    bal = compute_trial_balance(db, company.id, fy.id)
    solde_471 = round(sum(float(r.get("solde_net") or 0.0) for r in bal if str(r.get("account_num") or "").startswith("471")), 2)
    bank_count, bank_amount, _bank_txs = _count_unreconciled_bank(db, company.id)

    diagnostics = {
        "tva_collectee": round(float(tva_rep.get("tva_collectee_total") or 0.0), 2),
        "tva_deductible": round(float(tva_rep.get("tva_deductible_total") or 0.0), 2),
        "solde_ca3": round(float(tva_rep.get("tva_a_decaisser_ca3") or 0.0), 2),
        "credit_tva": round(float(tva_rep.get("credit_tva_ca3") or 0.0), 2),
        "ecart_tva_collectee": round(float(tva_rep.get("ecart_collectee") or 0.0), 2),
        "compte_471_solde": solde_471,
        "banque_non_affectee_count": bank_count,
        "banque_non_affectee_montant": bank_amount,
    }

    # Blocs sélectionnables à appliquer en 1 clic
    stored_blocks: Dict[str, Any] = {}
    selectable_blocks: List[dict] = []
    if lettrage_est["actionable"]:
        stored_blocks["lettrage"] = {"enabled": True, **lettrage_est, "groupes": lettrage_groupes}
        selectable_blocks.append({
            "key": "lettrage",
            "label": f"Lettrage 401/411 : {lettrage_est['candidate_pairs']} groupe(s) certain(s)",
            "detail": f"{lettrage_est['candidate_lines']} lignes à lettrer, {lettrage_est['to_confirm_count']} cas à confirmer à part",
            "amount": lettrage_est["candidate_amount"],
        })
    if amort_info["actionable"]:
        stored_blocks["amortissements"] = {"enabled": True, **amort_info}
        selectable_blocks.append({
            "key": "amortissements",
            "label": f"Dotations aux amortissements ({amort_info['assets_count']} bien(s))",
            "detail": f"Économique {_eur(amort_info['total_dotation_economique'])}" + (
                f" · Dérogatoire {_eur(amort_info['total_dotation_derogatoire'])}" if amort_info["total_dotation_derogatoire"] > 0 else ""
            ),
            "amount": round(amort_info["total_dotation_economique"] + amort_info["total_dotation_derogatoire"], 2),
        })
    if cutoff_actionable:
        stored_blocks["cutoff"] = [
            {
                "cutoff_type": p.get("cutoff_type"),
                "base_account": p.get("base_account"),
                "label": p.get("label") or f"Cut-off {p.get('cutoff_type')}",
                "total_amount_ht": float(p.get("source_amount_ht") or p.get("cutoff_ht") or 0.0),
                "cutoff_ht": float(p.get("cutoff_ht") or 0.0),
                "period_start": p.get("period_start"),
                "period_end": p.get("period_end"),
                "tva_rate": float(p.get("tva_rate") or 0.0),
                "comp_aux_num": p.get("comp_aux_num"),
                "comp_aux_lib": p.get("comp_aux_lib"),
            }
            for p in cutoff_actionable
        ]
        selectable_blocks.append({
            "key": "cutoff",
            "label": f"OD de cut-off ({len(cutoff_actionable)} écriture(s))",
            "detail": f"CCA {cutoff_info['counts_by_type'].get('CCA', 0)} · PCA {cutoff_info['counts_by_type'].get('PCA', 0)} · FNP {cutoff_info['counts_by_type'].get('FNP', 0)} · FAE {cutoff_info['counts_by_type'].get('FAE', 0)}",
            "amount": cutoff_info["total_actionable_ht"],
        })
    if doubtful_actionable:
        stored_blocks["creances_douteuses"] = [
            {
                "client_name": str(p.get("client_name") or p.get("comp_aux_lib") or "Client").strip(),
                "amount_ttc": float(p.get("remaining_ttc") or 0.0),
                "tva_rate": float(p.get("tva_rate") or 20.0),
                "provision_pct": float(p.get("recommended_provision_pct") or 50.0),
                "comp_aux_num": p.get("comp_aux_num"),
                "action": p.get("recommended_action") or "RECLASS_AND_PROVISION",
                "client_account": p.get("account_num") or "411000",
                "additional_provision_ht": float(p.get("additional_provision_ht") or 0.0),
            }
            for p in doubtful_actionable
        ]
        selectable_blocks.append({
            "key": "creances_douteuses",
            "label": f"Créances douteuses > 1 an ({len(doubtful_actionable)} facture(s))",
            "detail": f"Provision HT complémentaire : {_eur(doubtful_info['total_additional_provision_ht'])}",
            "amount": doubtful_info["total_additional_provision_ht"],
        })

    proposal_id: Optional[int] = None
    ui_proposal: Optional[dict] = None
    if fy.is_closed:
        status = "EXERCICE_CLOTURE"
    elif not stored_blocks:
        status = "RIEN_A_APPLIQUER"
    else:
        status = "SIMULATION_PRETE"
        title = f"Préparation de révision {fy.millesime} — {len(selectable_blocks)} bloc(s) prêt(s)"
        summary = {
            "blocks_count": len(selectable_blocks),
            "lettrage_pairs": lettrage_est["candidate_pairs"],
            "amort_assets": amort_info["assets_count"] if amort_info["actionable"] else 0,
            "cutoff_count": len(cutoff_actionable),
            "doubtful_count": len(doubtful_actionable),
            "compte_471_solde": solde_471,
            "banque_non_affectee_count": bank_count,
        }
        prop = AiWorkflowProposal(
            company_id=company.id,
            fiscal_year_id=fy.id,
            workflow_type="REVISION_PREP",
            status="PENDING",
            title=title,
            summary_json=json.dumps(summary, ensure_ascii=False),
            items_json=json.dumps(stored_blocks, ensure_ascii=False),
        )
        db.add(prop)
        db.commit()
        db.refresh(prop)
        proposal_id = prop.id
        ui_proposal = {
            "proposal_id": prop.id,
            "workflow_type": "REVISION_PREP",
            "status": prop.status,
            "title": title,
            "summary": summary,
            "preview_items": [],
            "selectable_blocks": selectable_blocks,
        }

    return {
        "proposal_id": proposal_id,
        "status": status,
        "millesime": fy.millesime,
        "lettrage": lettrage_est,
        "amortissements": amort_info,
        "cutoff": cutoff_info,
        "creances_douteuses": doubtful_info,
        "diagnostics": diagnostics,
        "actionable_blocks": [b["key"] for b in selectable_blocks],
        "validation_note": (
            "Simulation uniquement : aucune écriture créée ni lettrage exécuté. Validez les blocs souhaités sous la réponse pour appliquer en brouillard."
            if proposal_id
            else "Aucun bloc d'écriture automatique à appliquer ; vérifiez les diagnostics ci-dessus."
        ),
        "ui_proposal": ui_proposal,
    }


# ==============================================================================
# 3. APPLICATION / REJET D'UNE PROPOSITION VALIDÉE
# ==============================================================================

# Une proposition enregistre plusieurs opérations à la suite : le verrou de la base est rendu entre deux. Celui-ci tient du
# contrôle « en attente » jusqu'au statut final. Il suffit car un seul processus applique les propositions.
_DECISION = threading.Lock()


def _pending_proposal(db: Session, proposal_id: int) -> AiWorkflowProposal:
    prop = db.query(AiWorkflowProposal).filter(AiWorkflowProposal.id == proposal_id).populate_existing().first()
    if not prop:
        raise HTTPException(status_code=404, detail="Proposition de workflow introuvable.")
    if prop.status != "PENDING":
        raise HTTPException(status_code=400, detail=f"Cette proposition a déjà été traitée (statut : {prop.status}).")
    return prop


def apply_workflow_proposal(
    db: Session,
    proposal_id: int,
    selected_actions: Optional[List[str]] = None,
) -> dict:
    with _DECISION:  # un double clic passerait toutes les écritures deux fois
        return _apply_pending_proposal(db, proposal_id, selected_actions)


def _apply_pending_proposal(db: Session, proposal_id: int, selected_actions: Optional[List[str]]) -> dict:
    prop = _pending_proposal(db, proposal_id)
    fy = db.query(FiscalYear).filter(FiscalYear.id == prop.fiscal_year_id, FiscalYear.company_id == prop.company_id).first()
    if not fy:
        raise HTTPException(status_code=404, detail="Exercice comptable introuvable.")
    if fy.is_closed and prop.workflow_type not in SANS_EXERCICE:
        raise HTTPException(status_code=400, detail="Exercice clôturé : application impossible.")

    raw_items = _safe_json_loads(prop.items_json, [] if prop.workflow_type == "GED_BATCH" else {})
    result_payload: Dict[str, Any] = {}

    if prop.workflow_type == "GED_BATCH":
        if not raw_items:
            raise HTTPException(status_code=400, detail="Aucune pièce GED à comptabiliser dans cette proposition.")
        res = book_ged_documents_batch(
            db=db,
            company_id=prop.company_id,
            fiscal_year_id=prop.fiscal_year_id,
            items=raw_items,
            actor_name="Validation Agent IA",
            actor_role="EXPERT_COMPTABLE",
        )
        result_payload = res

    elif prop.workflow_type == "REVISION_PREP":
        blocks: dict = raw_items if isinstance(raw_items, dict) else {}
        chosen = list(blocks.keys()) if not selected_actions else [k for k in selected_actions if k in blocks]
        if not chosen:
            raise HTTPException(status_code=400, detail="Aucun bloc d'action valide sélectionné.")

        if "lettrage" in chosen:
            try:
                groupes = (blocks.get("lettrage") or {}).get("groupes")
                actuels = _estimate_lettrable_401_411(db, prop.company_id, prop.fiscal_year_id)[1]
                if groupes is None:  # proposition préparée par une version précédente
                    groupes = actuels
                valables = [g for g in groupes if g in actuels]
                faits = lettrer_groupes(db, prop.company_id, valables)
                faits["refus"] = [PERIME] * (len(groupes) - len(valables)) + faits["refus"]
                result_payload["lettrage"] = {
                    "matched_pairs": len(faits["faits"]),
                    "matched_lines": sum(f["matched_lines"] for f in faits["faits"]),
                    "matched_amount": round(sum(f["amount"] for f in faits["faits"]), 2),
                    "errors": faits["refus"][:5],
                }
            except Exception as exc:
                result_payload["lettrage"] = {"error": str(exc)}

        if "amortissements" in chosen:
            try:
                result_payload["amortissements"] = run_auto_depreciation(db, prop.company_id, prop.fiscal_year_id)
            except HTTPException as exc:
                result_payload["amortissements"] = {"skipped": True, "detail": exc.detail}
            except Exception as exc:
                result_payload["amortissements"] = {"error": str(exc)}

        if "cutoff" in chosen:
            posted_co = 0
            errors_co: List[str] = []
            for item in blocks.get("cutoff") or []:
                try:
                    ps = date.fromisoformat(item["period_start"][:10]) if item.get("period_start") else None
                    pe = date.fromisoformat(item["period_end"][:10]) if item.get("period_end") else None
                    amt_for_fn = float(item.get("total_amount_ht") or item.get("cutoff_ht") or 0.0) if (ps and pe) else float(item.get("cutoff_ht") or 0.0)
                    generate_cutoff_prorata_with_extourne(
                        db=db,
                        company_id=prop.company_id,
                        fiscal_year_id=prop.fiscal_year_id,
                        cutoff_type=str(item.get("cutoff_type") or "CCA"),
                        base_account=str(item.get("base_account") or "616000"),
                        label=str(item.get("label") or "OD Cut-off Agent IA"),
                        total_amount_ht=amt_for_fn,
                        period_start=ps,
                        period_end=pe,
                        tva_rate=float(item.get("tva_rate") or 0.0),
                        auto_extourne_n1=True,
                        comp_aux_num=item.get("comp_aux_num"),
                        comp_aux_lib=item.get("comp_aux_lib"),
                        actor="Validation Agent IA",
                    )
                    posted_co += 1
                except Exception as exc:
                    db.rollback()
                    errors_co.append(getattr(exc, "detail", str(exc)))
            result_payload["cutoff"] = {"posted_count": posted_co, "errors_count": len(errors_co), "errors": errors_co[:5]}

        if "creances_douteuses" in chosen:
            posted_dr = 0
            errors_dr: List[str] = []
            for item in blocks.get("creances_douteuses") or []:
                try:
                    post_doubtful_receivable_od(
                        db=db,
                        company_id=prop.company_id,
                        fiscal_year_id=prop.fiscal_year_id,
                        client_name=str(item.get("client_name") or "Client"),
                        amount_ttc=float(item.get("amount_ttc") or 0.0),
                        tva_rate=float(item.get("tva_rate") or 20.0),
                        provision_pct=float(item.get("provision_pct") or 50.0),
                        comp_aux_num=item.get("comp_aux_num"),
                        action=str(item.get("action") or "RECLASS_AND_PROVISION"),
                        client_account=str(item.get("client_account") or "411000"),
                        actor="Validation Agent IA",
                    )
                    posted_dr += 1
                except Exception as exc:
                    db.rollback()
                    errors_dr.append(getattr(exc, "detail", str(exc)))
            result_payload["creances_douteuses"] = {"posted_count": posted_dr, "errors_count": len(errors_dr), "errors": errors_dr[:5]}

        result_payload["applied_blocks"] = chosen
    elif prop.workflow_type in MISSIONS:
        result_payload = appliquer_mission(db, prop, fy, selected_actions)
    else:
        raise HTTPException(status_code=400, detail=f"Type de workflow inconnu : {prop.workflow_type}")

    prop = db.query(AiWorkflowProposal).filter(AiWorkflowProposal.id == proposal_id).first()
    prop.status = "APPLIED"
    prop.decided_at = datetime.utcnow()
    prop.result_json = json.dumps(result_payload, ensure_ascii=False, default=str)
    db.commit()
    db.refresh(prop)

    return {
        "ok": True,
        "proposal_id": prop.id,
        "workflow_type": prop.workflow_type,
        "status": prop.status,
        "result": result_payload,
    }


def reject_workflow_proposal(db: Session, proposal_id: int) -> dict:
    with _DECISION:  # une proposition en cours d'application ne peut plus être rejetée
        prop = _pending_proposal(db, proposal_id)
        prop.status = "REJECTED"
        prop.decided_at = datetime.utcnow()
        db.commit()
        return {"ok": True, "proposal_id": prop.id, "workflow_type": prop.workflow_type, "status": prop.status}


# ==============================================================================
# 4. PACK POINTS EN SUSPENS & BROUILLON D'EMAIL CLIENT
# ==============================================================================

def build_client_suspense_pack(
    db: Session,
    company: Company,
    fy: FiscalYear,
    export_format: str = "pdf",
) -> dict:
    bank_count, bank_amount, bank_txs = _count_unreconciled_bank(db, company.id)

    bal = compute_trial_balance(db, company.id, fy.id)
    acct_471 = [
        {
            "account_num": r["account_num"],
            "label": r.get("account_label") or "Compte d'attente",
            "solde_net": round(float(r.get("solde_net") or 0.0), 2),
        }
        for r in bal
        if str(r.get("account_num") or "").startswith("471") and abs(float(r.get("solde_net") or 0.0)) >= 0.01
    ]
    solde_471_total = round(sum(a["solde_net"] for a in acct_471), 2)

    all_docs = db.query(GedDocument).filter(GedDocument.company_id == company.id).order_by(GedDocument.id.asc()).all()
    dup_map = compute_company_ged_duplicates_map(all_docs)
    ged_clarify: List[dict] = []
    for d in all_docs:
        if d.linked_entry_id or d.status == "COMPTABILISE":
            continue
        ocr = _safe_json_loads(d.ocr_summary, {})
        ttc = round(float((ocr or {}).get("amount_ttc") or 0.0), 2)
        is_dup = bool((dup_map.get(d.id) or {}).get("is_duplicate"))
        if is_dup:
            ged_clarify.append({"filename": d.filename, "issue": "Doublon potentiel à confirmer (garder/supprimer)", "amount_ttc": ttc})
        elif ttc <= 0:
            ged_clarify.append({"filename": d.filename, "issue": "Montant ou pièce illisible à préciser", "amount_ttc": 0.0})

    dr_rep = compute_doubtful_receivable_proposals(db, company.id, fy.id)
    old_receivables = [
        {
            "client": str(p.get("client_name") or p.get("comp_aux_lib") or "Client")[:80],
            "piece_ref": str(p.get("piece_ref") or ""),
            "invoice_date": str(p.get("invoice_date") or ""),
            "age_days": int(p.get("age_days") or 0),
            "remaining_ttc": round(float(p.get("remaining_ttc") or 0.0), 2),
        }
        for p in (dr_rep.get("proposals") or [])
        if p.get("recommended_action") != "NONE"
    ]

    anom_rep = compute_company_anomalies(db, company.id, fy.id)
    blocking_anoms = [
        {"title": str(it.get("title") or ""), "detail": str(it.get("detail") or "")[:160]}
        for it in (anom_rep.get("items") or [])
        if str(it.get("severity") or "").upper() == "BLOCKING"
    ]

    total_points = bank_count + len(acct_471) + len(ged_clarify) + len(old_receivables) + len(blocking_anoms)

    # Construction du brouillon d'email client strictement factuel
    recipient_name = (company.director_name or "").strip() or "Madame, Monsieur"
    email_subject = f"[{company.name}] Points en suspens & pièces à transmettre — Exercice {fy.millesime}"
    email_lines = [
        f"Bonjour {recipient_name},",
        "",
        f"Dans le cadre de la révision comptable de l'exercice {fy.millesime} de {company.name}, "
        f"nous avons relevé {total_points} point(s) nécessitant votre retour ou un justificatif complémentaire :",
        "",
    ]
    idx = 1
    if bank_count > 0:
        email_lines.append(f"{idx}. Mouvements bancaires sans justificatif ({bank_count} ligne(s), total absolu {_eur(bank_amount)}) :")
        for tx in bank_txs[:10]:
            amt = round(float(tx.amount_cents or 0) / 100.0, 2)
            email_lines.append(f"   - {tx.booking_date.isoformat()} | {tx.label[:70]} | {_eur(amt)}")
        if bank_count > 10:
            email_lines.append(f"   - ... et {bank_count - 10} autre(s) mouvement(s) bancaire(s) détaillé(s) en pièce jointe.")
        email_lines.append("")
        idx += 1

    if acct_471:
        email_lines.append(f"{idx}. Opérations en compte d'attente 471 ({len(acct_471)} compte(s), solde net {_eur(solde_471_total)}) :")
        for a in acct_471[:6]:
            email_lines.append(f"   - {a['account_num']} ({a['label']}) : {_eur(a['solde_net'])}")
        email_lines.append("   Merci de nous indiquer la nature exacte de ces opérations.")
        email_lines.append("")
        idx += 1

    if ged_clarify:
        email_lines.append(f"{idx}. Pièces déposées en GED à clarifier ({len(ged_clarify)}) :")
        for g in ged_clarify[:8]:
            email_lines.append(f"   - {g['filename']} : {g['issue']}")
        email_lines.append("")
        idx += 1

    if old_receivables:
        email_lines.append(f"{idx}. Créances clients impayées de plus d'un an ({len(old_receivables)}) :")
        for r in old_receivables[:8]:
            email_lines.append(f"   - {r['client']} (réf. {r['piece_ref']}, {r['invoice_date']}) : {_eur(r['remaining_ttc'])} TTC — recouvrement espéré ?")
        email_lines.append("")
        idx += 1

    if blocking_anoms and total_points == len(blocking_anoms):
        email_lines.append(f"{idx}. Points de contrôle à confirmer ({len(blocking_anoms)}) :")
        for b in blocking_anoms[:6]:
            email_lines.append(f"   - {b['title']}")
        email_lines.append("")

    if total_points == 0:
        email_lines = [
            f"Bonjour {recipient_name},",
            "",
            f"La revue préliminaire de l'exercice {fy.millesime} de {company.name} ne fait apparaître aucun point bloquant en suspens à ce stade.",
            "Nous pouvons procéder à la finalisation des états financiers.",
            "",
            "Bien cordialement,",
            "Votre équipe comptable",
        ]
    else:
        email_lines.extend([
            "Merci de nous transmettre ces éléments par retour d'email ou de les déposer directement dans votre espace GED.",
            "",
            "Nous restons à votre disposition pour en échanger.",
            "",
            "Bien cordialement,",
            "Votre équipe comptable",
        ])

    email_body = "\n".join(email_lines)

    # Export PDF / DOCX optionnel
    fmt = (export_format or "pdf").strip().lower()
    file_meta: Optional[dict] = None
    if fmt in ("pdf", "docx"):
        sections = [
            _section(
                "Synthèse des points en suspens",
                ["Catégorie", "Nombre", "Montant / Observation"],
                ["texte", "nombre", "texte"],
                [
                    ["Mouvements bancaires non rapprochés", bank_count, _eur(bank_amount)],
                    ["Comptes d'attente 471 non soldés", len(acct_471), _eur(solde_471_total)],
                    ["Pièces GED à clarifier / doublons", len(ged_clarify), f"{len(ged_clarify)} pièce(s)"],
                    ["Créances clients > 1 an", len(old_receivables), _eur(sum(r["remaining_ttc"] for r in old_receivables))],
                    ["Anomalies bloquantes détectées", len(blocking_anoms), f"{len(blocking_anoms)} point(s)"],
                ],
            )
        ]
        if bank_txs:
            sections.append(
                _section(
                    "Mouvements bancaires sans justificatif",
                    ["Date", "Libellé", "Montant"],
                    ["texte", "texte", "montant"],
                    [[tx.booking_date.isoformat(), tx.label[:90], round(float(tx.amount_cents or 0) / 100.0, 2)] for tx in bank_txs[:50]],
                )
            )
        if acct_471:
            sections.append(
                _section(
                    "Comptes d'attente 471",
                    ["Compte", "Libellé", "Solde net"],
                    ["texte", "texte", "montant"],
                    [[a["account_num"], a["label"], a["solde_net"]] for a in acct_471],
                )
            )
        if ged_clarify:
            sections.append(
                _section(
                    "Pièces GED à clarifier",
                    ["Fichier", "Observation", "TTC détecté"],
                    ["texte", "texte", "montant"],
                    [[g["filename"], g["issue"], g["amount_ttc"]] for g in ged_clarify[:40]],
                )
            )
        if old_receivables:
            sections.append(
                _section(
                    "Créances clients impayées > 1 an",
                    ["Client", "Pièce", "Date", "Ancienneté (j)", "Reste TTC"],
                    ["texte", "texte", "texte", "nombre", "montant"],
                    [[r["client"], r["piece_ref"], r["invoice_date"], r["age_days"], r["remaining_ttc"]] for r in old_receivables[:40]],
                )
            )
        doc_payload = {
            "entete": f"{company.name} • SIREN {company.siren or 'non renseigné'}",
            "titre": f"Points en suspens — Exercice {fy.millesime}",
            "sous_titre": f"Du {fy.start_date.strftime('%d/%m/%Y')} au {fy.end_date.strftime('%d/%m/%Y')} • {total_points} point(s) à traiter",
            "paragraphes": [f"Objet : {email_subject}", email_body],
            "sections": sections,
        }
        file_meta = enregistrer_document(doc_payload, fmt, f"points-suspens-{company.name}-{fy.millesime}")

    return {
        "total_points": total_points,
        "bank_unreconciled_count": bank_count,
        "bank_unreconciled_amount": bank_amount,
        "compte_471_count": len(acct_471),
        "compte_471_solde": solde_471_total,
        "ged_to_clarify_count": len(ged_clarify),
        "old_receivables_count": len(old_receivables),
        "blocking_anomalies_count": len(blocking_anoms),
        "email_recipient": recipient_name,
        "email_subject": email_subject,
        "email_body": email_body,
        "email_sent": False,
        "file_meta": file_meta,
    }


# ==============================================================================
# 5. PRÉ-CONTRÔLE BILAN & LIASSE FISCALE
# ==============================================================================

def run_closing_and_liasse_precheck(
    db: Session,
    company: Company,
    fy: FiscalYear,
    generate_revision_pdf: bool = True,
) -> dict:
    pre = check_pre_closing(db, company.id, fy.id)
    anoms = compute_company_anomalies(db, company.id, fy.id)
    tf = compute_all_tax_forms(db, company.id, fy.id)

    adj = tf.get("adjustments") or {}
    forms = tf.get("forms") or []
    forms_by_code = {f.get("code"): f for f in forms if f.get("code")}

    def _lval(fcode: str, lcode: str, default: float = 0.0) -> float:
        form = forms_by_code.get(fcode) or {}
        for ln in form.get("lines") or []:
            if ln.get("code") == lcode:
                try:
                    return round(float(ln.get("value") or 0.0), 2)
                except (TypeError, ValueError):
                    return default
        return default

    resultat_comptable = round(float(pre.get("resultat_net") or 0.0), 2)
    reintegrations = round(float(adj.get("reintegrations_fiscales") or 0.0), 2)
    deductions = round(float(adj.get("deductions_fiscales") or 0.0), 2)
    deficits = round(float(adj.get("deficits_anterieurs") or 0.0), 2)
    rf_fallback = round(resultat_comptable + reintegrations - deductions - deficits, 2)
    f_2058 = forms_by_code.get("2054-2059") or {}
    has_xn = any(ln.get("code") == "2058A-XN" for ln in (f_2058.get("lines") or []))
    resultat_fiscal = _lval("2054-2059", "2058A-XN", rf_fallback) if has_xn else rf_fallback

    is_brut = forms_by_code["2572-SD"]["totals"]["is_brut"]
    credits_impot = round(float((forms_by_code.get("2069-RCI-SD") or {}).get("amount_due") or 0.0), 2)
    is_net = forms_by_code["2572-SD"]["totals"]["balance"]

    # Contrôles DGFiP sur l'ensemble des formulaires
    dgfip_ok = 0
    dgfip_failed: List[str] = []
    for f in forms:
        for ctrl in f.get("controls") or []:
            if ctrl.get("ok") or ctrl.get("passed"):
                dgfip_ok += 1
            else:
                dgfip_failed.append(f"{f.get('code')} — {ctrl.get('label') or ctrl.get('code')}")

    # Plan d'actions priorisé
    action_plan: List[str] = []
    for chk in pre.get("checks") or []:
        if not chk.get("ok"):
            action_plan.append(f"[BLOQUANT] {chk.get('label')}")
    if dgfip_failed:
        action_plan.append(f"[BLOQUANT] Corriger {len(dgfip_failed)} contrôle(s) DGFiP en échec sur la liasse.")
    blocking_count = int(anoms.get("blocking_count") or 0)
    if blocking_count > 0:
        action_plan.append(f"[BLOQUANT] Traiter {blocking_count} anomalie(s) bloquante(s) dans le centre d'anomalies.")
    open_entries = int(pre.get("open_entries_to_seal") or 0)
    if open_entries > 0:
        action_plan.append(f"[ALERTE] Vérifier et valider/sceller {open_entries} écriture(s) en brouillard avant clôture définitive.")
    if not action_plan:
        action_plan.append("Tous les contrôles sont au vert : vous pouvez procéder à la validation finale puis à la clôture depuis le module Clôture & Liasse.")

    file_meta: Optional[dict] = None
    if generate_revision_pdf:
        pdf_bytes = build_complete_revision_dossier_pdf(db, company.id, fy.id)
        file_meta = enregistrer_octets_document(pdf_bytes, "pdf", f"dossier-revision-{company.name}-{fy.millesime}")

    return {
        "millesime": fy.millesime,
        "is_closed": bool(fy.is_closed),
        "ready_for_closing": bool(pre.get("can_close")) and len(dgfip_failed) == 0 and blocking_count == 0,
        "open_entries_to_seal": open_entries,
        "checks": pre.get("checks") or [],
        "blocking_anomalies_count": blocking_count,
        "warning_anomalies_count": int(anoms.get("warning_count") or 0),
        "resultat_comptable": resultat_comptable,
        "reintegrations_fiscales": reintegrations,
        "deductions_fiscales": deductions,
        "deficits_anterieurs": deficits,
        "resultat_fiscal": resultat_fiscal,
        "is_brut": is_brut,
        "credits_impot": credits_impot,
        "is_net_a_payer": is_net,
        "dgfip_controls_ok": dgfip_ok,
        "dgfip_controls_failed_count": len(dgfip_failed),
        "failed_controls": dgfip_failed[:8],
        "action_plan": action_plan[:8],
        "closing_executed": False,
        "file_meta": file_meta,
    }
