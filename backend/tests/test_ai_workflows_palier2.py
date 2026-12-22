"""
Tests isolés (SQLite temporaire, ne touche jamais backend/data/zlcompta.db)
pour les 4 workflows autonomes Palier 2 de l'Agent IA ZLCompta :
1. prepare_ged_batch_booking (simulation + validation 1 clic en brouillard + rejet + double-apply refusé)
2. prepare_revision_workflow (simulation 0 écriture + application sélective par blocs)
3. generate_client_suspense_pack (banque, 471, GED, créances > 1 an, brouillon email, PDF & DOCX)
4. prepare_closing_and_liasse_check (pré-clôture, résultat fiscal, IS, Dossier de Révision PDF, exercice non clôturé)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

import pytest

# Force une base isolée avant l'import de app.database / app.main
_TMP_DIR = tempfile.mkdtemp(prefix="zl_palier2_test_")
os.environ["ZLCOMPTA_DATA_DIR"] = _TMP_DIR
os.environ["ZLCOMPTA_VEILLE_AUTO"] = "0"

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Account,
    AiWorkflowProposal,
    BankTransaction,
    Company,
    FiscalYear,
    FixedAsset,
    GedDocument,
    Journal,
    JournalEntry,
)
from app.schemas import JournalEntryCreate  # noqa: E402
from app.services.accounting import create_journal_entry  # noqa: E402
from app.services.ai_agent import AGENT_TOOL_SPECS, execute_agent_tool  # noqa: E402


def _create_test_dossier(db, suffix: str):
    co = Company(
        name=f"SAS Palier2 {suffix}",
        siren=f"88{suffix.zfill(7)[:7]}",
        siret=f"88{suffix.zfill(7)[:7]}00014",
        legal_form="SAS",
        tax_regime="REEL_NORMAL",
        tax_system="IS",
        tva_regime="CA3_MENSUEL",
        director_name="Alice Martin",
        capital_social=10000.0,
    )
    db.add(co)
    db.flush()
    fy = FiscalYear(
        company_id=co.id,
        millesime=2025,
        label="Exercice 2025",
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        pcg_version="PCG_2025",
        is_closed=False,
    )
    db.add(fy)
    db.flush()
    for code, lbl, jtype in [("AC", "Achats", "ACHAT"), ("VE", "Ventes", "VENTE"), ("BQ", "Banque", "BANQUE"), ("OD", "Opérations diverses", "OD")]:
        db.add(Journal(company_id=co.id, code=code, label=lbl, journal_type=jtype))
    for num, lbl, cls, cat in [
        ("218300", "Matériel informatique", 2, "IMMO"),
        ("281830", "Amort. matériel info", 2, "IMMO"),
        ("401000", "Fournisseurs", 4, "TIERS"),
        ("411000", "Clients", 4, "TIERS"),
        ("445660", "TVA déductible ABS", 4, "TIERS"),
        ("445710", "TVA collectée", 4, "TIERS"),
        ("471000", "Compte d'attente", 4, "TIERS"),
        ("512000", "Banque", 5, "TRESORERIE"),
        ("606100", "Fournitures", 6, "CHARGES"),
        ("607000", "Achats marchandises", 6, "CHARGES"),
        ("616000", "Assurances", 6, "CHARGES"),
        ("681120", "Dotations amortissements", 6, "CHARGES"),
        ("706000", "Prestations de services", 7, "PRODUITS"),
    ]:
        db.add(Account(company_id=co.id, number=num, label=lbl, account_class=cls, category=cat))
    db.commit()
    db.refresh(co)
    db.refresh(fy)
    return co, fy


@pytest.fixture(scope="module", autouse=True)
def _init_schema():
    Base.metadata.create_all(bind=engine)
    yield


def test_agent_exposes_28_tools_including_palier2():
    names = {t["name"] for t in AGENT_TOOL_SPECS}
    assert {
        "prepare_ged_batch_booking",
        "prepare_revision_workflow",
        "generate_client_suspense_pack",
        "prepare_closing_and_liasse_check",
    }.issubset(names)
    assert len(AGENT_TOOL_SPECS) == 28


def test_ged_batch_simulation_apply_and_reject():
    db = SessionLocal()
    client = TestClient(app)
    try:
        co, fy = _create_test_dossier(db, "0000001")
        # 1 achat valide
        d_achat = GedDocument(
            company_id=co.id,
            fiscal_year_id=fy.id,
            category="FACTURE",
            filename="achat_fournisseur.pdf",
            file_path="missing_achat.pdf",
            status="A_TRAITER",
            ocr_summary=json.dumps({
                "supplier_name": "Fournisseur Alpha",
                "siren": "123456782",
                "invoice_number": "FA-001",
                "issue_date": "2025-05-10",
                "amount_ht": 100.0,
                "amount_tva": 20.0,
                "amount_ttc": 120.0,
                "tva_rate": 20.0,
                "suggested_journal": "AC",
                "suggested_account": "607000",
            }),
        )
        # 1 doublon exact de FA-001
        d_dup = GedDocument(
            company_id=co.id,
            fiscal_year_id=fy.id,
            category="FACTURE",
            filename="achat_fournisseur_copie.pdf",
            file_path="missing_dup.pdf",
            status="A_TRAITER",
            ocr_summary=json.dumps({
                "supplier_name": "Fournisseur Alpha",
                "siren": "123456782",
                "invoice_number": "FA-001",
                "issue_date": "2025-05-10",
                "amount_ht": 100.0,
                "amount_tva": 20.0,
                "amount_ttc": 120.0,
                "tva_rate": 20.0,
                "suggested_journal": "AC",
                "suggested_account": "607000",
            }),
        )
        # 1 vente valide
        d_vente = GedDocument(
            company_id=co.id,
            fiscal_year_id=fy.id,
            category="FACTURE",
            filename="vente_client.pdf",
            file_path="missing_vente.pdf",
            status="A_TRAITER",
            ocr_summary=json.dumps({
                "supplier_name": "Client Beta",
                "siren": "987654324",
                "invoice_number": "FV-100",
                "issue_date": "2025-06-15",
                "amount_ht": 500.0,
                "amount_tva": 100.0,
                "amount_ttc": 600.0,
                "tva_rate": 20.0,
                "suggested_journal": "VE",
                "suggested_account": "706000",
            }),
        )
        # 1 pièce incomplète (0 €)
        d_inc = GedDocument(
            company_id=co.id,
            fiscal_year_id=fy.id,
            category="FACTURE",
            filename="scan_illisible.png",
            file_path="missing_scan.png",
            status="A_TRAITER",
            ocr_summary="{}",
        )
        db.add_all([d_achat, d_dup, d_vente, d_inc])
        db.commit()

        before_entries = db.query(JournalEntry).filter(JournalEntry.company_id == co.id).count()
        ui_actions = []
        res = execute_agent_tool(db, co, fy, "prepare_ged_batch_booking", {"include_duplicates": False}, ui_actions)

        # Simulation : 0 écriture créée !
        assert db.query(JournalEntry).filter(JournalEntry.company_id == co.id).count() == before_entries
        assert res["status"] == "SIMULATION_PRETE"
        assert res["ready_count"] == 2
        assert res["achats_count"] == 1
        assert res["ventes_count"] == 1
        assert res["duplicates_skipped_count"] == 1
        assert res["incomplete_count"] == 1
        assert res["proposal_id"] is not None
        assert any(a["type"] == "WORKFLOW_PROPOSAL" and a["proposal_id"] == res["proposal_id"] for a in ui_actions)

        # Validation 1 clic : applique en brouillard OUVERTE
        r_apply = client.post(f"/api/ai/workflows/proposals/{res['proposal_id']}/apply", json={})
        assert r_apply.status_code == 200, r_apply.text
        applied = r_apply.json()
        assert applied["status"] == "APPLIED"
        assert applied["result"]["booked_count"] == 2

        new_entries = db.query(JournalEntry).filter(JournalEntry.company_id == co.id).all()
        assert len(new_entries) == 2
        assert {e.journal_code for e in new_entries} == {"AC", "VE"}
        assert all(e.status == "OUVERTE" for e in new_entries)

        # Double apply refusé
        r_twice = client.post(f"/api/ai/workflows/proposals/{res['proposal_id']}/apply", json={})
        assert r_twice.status_code == 400

        # Test du rejet sur une nouvelle simulation (avec doublon inclus)
        ui2 = []
        res2 = execute_agent_tool(db, co, fy, "prepare_ged_batch_booking", {"include_duplicates": True}, ui2)
        assert res2["proposal_id"] is not None
        before_rej = db.query(JournalEntry).filter(JournalEntry.company_id == co.id).count()
        r_rej = client.post(f"/api/ai/workflows/proposals/{res2['proposal_id']}/reject")
        assert r_rej.status_code == 200
        assert r_rej.json()["status"] == "REJECTED"
        assert db.query(JournalEntry).filter(JournalEntry.company_id == co.id).count() == before_rej
    finally:
        db.close()


def test_revision_workflow_suspense_pack_and_closing_precheck():
    db = SessionLocal()
    client = TestClient(app)
    try:
        co, fy = _create_test_dossier(db, "0000002")

        # 1. Facture client ancienne (> 1 an) non soldée -> créances douteuses (rattachée à l'exercice 2024)
        fy_2024 = FiscalYear(
            company_id=co.id,
            label="Exercice 2024",
            millesime=2024,
            start_date=date(2024, 1, 1),
            end_date=date(2024, 12, 31),
            pcg_version="PCG 2014",
        )
        db.add(fy_2024)
        db.flush()
        create_journal_entry(
            db, co.id,
            JournalEntryCreate(
                fiscal_year_id=fy_2024.id,
                journal_code="VE",
                ecriture_date=date(2024, 6, 1),
                piece_ref="FV-OLD-01",
                piece_date=date(2024, 6, 1),
                label="Facture ancienne Client Retard",
                source="FEC",
                validate_immediately=True,
                lines=[
                    {"account_num": "411000", "line_label": "Client Retard", "comp_aux_num": "CLI-RETARD", "comp_aux_lib": "Client Retard", "debit": 1200.0, "credit": 0.0},
                    {"account_num": "706000", "line_label": "Prestation HT", "debit": 0.0, "credit": 1000.0},
                    {"account_num": "445710", "line_label": "TVA collectée", "debit": 0.0, "credit": 200.0},
                ],
            ),
        )
        # 2. Paire 411 lettrable exactement
        create_journal_entry(
            db, co.id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="VE",
                ecriture_date=date(2025, 3, 1),
                piece_ref="FV-LET-1",
                piece_date=date(2025, 3, 1),
                label="Vente lettrable",
                validate_immediately=True,
                lines=[
                    {"account_num": "411000", "line_label": "Client OK", "comp_aux_num": "CLI-OK", "comp_aux_lib": "Client OK", "debit": 600.0, "credit": 0.0},
                    {"account_num": "706000", "line_label": "Prestation OK HT", "debit": 0.0, "credit": 500.0},
                    {"account_num": "445710", "line_label": "TVA collectée OK", "debit": 0.0, "credit": 100.0},
                ],
            ),
        )
        create_journal_entry(
            db, co.id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="BQ",
                ecriture_date=date(2025, 3, 10),
                piece_ref="REG-LET-1",
                piece_date=date(2025, 3, 10),
                label="Règlement client OK",
                validate_immediately=True,
                lines=[
                    {"account_num": "512000", "line_label": "Encaissement", "debit": 600.0, "credit": 0.0},
                    {"account_num": "411000", "line_label": "Client OK régl.", "comp_aux_num": "CLI-OK", "comp_aux_lib": "Client OK", "debit": 0.0, "credit": 600.0},
                ],
            ),
        )
        # 3. Facture d'assurance chevauchant N+1 -> CCA
        create_journal_entry(
            db, co.id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="AC",
                ecriture_date=date(2025, 10, 1),
                piece_ref="ASS-2025",
                piece_date=date(2025, 10, 1),
                label="Assurance RC Pro du 01/10/2025 au 30/09/2026",
                validate_immediately=True,
                lines=[
                    {"account_num": "616000", "line_label": "Assurance RC Pro 01/10/2025 au 30/09/2026", "debit": 1200.0, "credit": 0.0},
                    {"account_num": "401000", "line_label": "Assureur", "comp_aux_num": "FRN-ASS", "comp_aux_lib": "Assureur", "debit": 0.0, "credit": 1200.0},
                ],
            ),
        )
        # 4. Compte d'attente 471 non soldé
        create_journal_entry(
            db, co.id,
            JournalEntryCreate(
                fiscal_year_id=fy.id,
                journal_code="BQ",
                ecriture_date=date(2025, 11, 5),
                piece_ref="ATT-01",
                piece_date=date(2025, 11, 5),
                label="Virement non identifié",
                validate_immediately=False,
                lines=[
                    {"account_num": "512000", "line_label": "Virement reçu", "debit": 350.0, "credit": 0.0},
                    {"account_num": "471000", "line_label": "À affecter", "debit": 0.0, "credit": 350.0},
                ],
            ),
        )
        # 5. Immobilisation amortissable
        db.add(FixedAsset(
            company_id=co.id,
            name="MacBook Pro",
            asset_account="218300",
            depreciation_account="281830",
            expense_account="681120",
            acquisition_date=date(2025, 1, 1),
            acquisition_value=3000.0,
            useful_life_years=3,
            method="LINEAIRE",
            is_active=True,
        ))
        # 6. Transaction bancaire non rapprochée
        db.add(BankTransaction(
            company_id=co.id,
            source_channel="CSV",
            external_id="TX-P2-1",
            dedup_hash="hash_p2_1",
            booking_date=date(2025, 12, 12),
            label="CB RESTAURANT INCONNU",
            amount_cents=-4850,
            reconciled=False,
        ))
        db.commit()

        # --- Workflow 2 : prepare_revision_workflow ---
        before_entries = db.query(JournalEntry).filter(JournalEntry.company_id == co.id).count()
        ui_rev = []
        rev = execute_agent_tool(db, co, fy, "prepare_revision_workflow", {}, ui_rev)
        assert db.query(JournalEntry).filter(JournalEntry.company_id == co.id).count() == before_entries
        assert rev["status"] == "SIMULATION_PRETE"
        assert rev["lettrage"]["candidate_pairs"] >= 1
        assert rev["amortissements"]["actionable"] is True
        assert rev["amortissements"]["total_dotation_economique"] == 1000.0
        assert rev["cutoff"]["actionable_count"] >= 1
        assert rev["creances_douteuses"]["actionable_count"] >= 1
        assert abs(rev["diagnostics"]["compte_471_solde"]) == 350.0
        assert rev["diagnostics"]["banque_non_affectee_count"] == 1
        assert rev["diagnostics"]["banque_non_affectee_montant"] == 48.5

        # Application sélective (lettrage + amortissements + cutoff)
        r_apply = client.post(
            f"/api/ai/workflows/proposals/{rev['proposal_id']}/apply",
            json={"selected_actions": ["lettrage", "amortissements", "cutoff"]},
        )
        assert r_apply.status_code == 200, r_apply.text
        res_app = r_apply.json()["result"]
        assert res_app["lettrage"]["matched_pairs"] >= 1
        assert res_app["amortissements"]["total_depreciation"] == 1000.0
        assert res_app["cutoff"]["posted_count"] >= 1
        assert db.query(JournalEntry).filter(JournalEntry.company_id == co.id).count() > before_entries

        # --- Workflow 3 : generate_client_suspense_pack (PDF + DOCX) ---
        ui_sp = []
        sp = execute_agent_tool(db, co, fy, "generate_client_suspense_pack", {"export_format": "pdf"}, ui_sp)
        assert sp["bank_unreconciled_count"] == 1
        assert sp["compte_471_count"] == 1
        assert sp["old_receivables_count"] >= 1
        assert sp["email_sent"] is False
        assert "Alice Martin" in sp["email_body"]
        assert "48,50" in sp["email_body"]
        dl_sp = [a for a in ui_sp if a["type"] == "DOWNLOAD"]
        em_sp = [a for a in ui_sp if a["type"] == "EMAIL_DRAFT"]
        assert len(em_sp) == 1 and len(dl_sp) == 1
        r_pdf = client.get(dl_sp[0]["url"])
        assert r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF-")

        ui_docx = []
        execute_agent_tool(db, co, fy, "generate_client_suspense_pack", {"export_format": "docx"}, ui_docx)
        dl_docx = [a for a in ui_docx if a["type"] == "DOWNLOAD"]
        r_docx = client.get(dl_docx[0]["url"])
        assert r_docx.status_code == 200 and r_docx.content.startswith(b"PK")

        # --- Workflow 4 : prepare_closing_and_liasse_check ---
        ui_cl = []
        cl = execute_agent_tool(db, co, fy, "prepare_closing_and_liasse_check", {"generate_revision_pdf": True}, ui_cl)
        assert cl["closing_executed"] is False
        assert db.query(FiscalYear).filter(FiscalYear.id == fy.id).first().is_closed is False
        assert "resultat_fiscal" in cl and "is_brut" in cl
        assert len(cl["action_plan"]) >= 1
        dl_cl = [a for a in ui_cl if a["type"] == "DOWNLOAD"]
        assert len(dl_cl) == 1
        r_rev_pdf = client.get(dl_cl[0]["url"])
        assert r_rev_pdf.status_code == 200 and r_rev_pdf.content.startswith(b"%PDF-")

        # Historique des propositions
        r_list = client.get(f"/api/ai/workflows/proposals?company_id={co.id}&fiscal_year_id={fy.id}")
        assert r_list.status_code == 200
        assert any(p["proposal_id"] == rev["proposal_id"] and p["status"] == "APPLIED" for p in r_list.json())
    finally:
        db.close()
