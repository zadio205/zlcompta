"""Tests de conformité Inventaire & Cut-Off (Bilan 29/491/59, PDF solde_n, FAE multi-taux, exercices à cheval, Stocks, PAF)."""
import io
from datetime import date
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.database import SessionLocal
from app.main import app
from app.models import Account, AuditChainBlock, Company, EntryLine, FiscalYear, JournalEntry
from app.schemas import CutoffCreateRequest
from app.services.accounting import compute_financial_statements
from app.services.continuous import generate_cutoff_entry
from app.services.edi.validator import is_valid_luhn
from app.services.revision import compute_detailed_tva_cadrage
from app.services.revision_pro import (
    build_full_revision_dossier_pdf,
    compute_company_anomalies,
    compute_doubtful_receivable_proposals,
    generate_cutoff_prorata_with_extourne,
    post_doubtful_receivable_od,
)


def _valid_siret(siren: str) -> str:
    for i in range(10):
        cand = f"{siren}0001{i}"
        if is_valid_luhn(cand):
            return cand
    return f"{siren}00010"


def _mk_company_fy(db, *, name: str, siren: str, start=date(2025, 1, 1), end=date(2025, 12, 31), millesime=2025):
    co = Company(
        name=name,
        siren=siren,
        siret=_valid_siret(siren),
        ape_code="6201Z",
        legal_form="SAS",
        tax_regime="REEL_NORMAL",
        tva_regime="CA3",
        address="10 Rue de Rivoli",
        postal_code="75001",
        city="Paris",
    )
    db.add(co)
    db.flush()
    fy = FiscalYear(
        company_id=co.id,
        label=f"Exercice {millesime}",
        millesime=millesime,
        start_date=start,
        end_date=end,
        pcg_version="PCG_2025",
    )
    db.add(fy)
    db.flush()
    return co, fy


def _add_entry(
    db,
    co_id: int,
    fy_id: int,
    *,
    journal: str,
    num: str,
    d: date,
    ref: str,
    label: str,
    lines: list,
    piece_date: date | None = None,
):
    e = JournalEntry(
        company_id=co_id,
        fiscal_year_id=fy_id,
        journal_code=journal,
        journal_label=journal,
        ecriture_num=num,
        ecriture_date=d,
        piece_ref=ref,
        piece_date=piece_date or d,
        label=label,
        status="VALIDE",
        valid_date=d,
    )
    db.add(e)
    db.flush()
    for ln in lines:
        acc_num = ln["account_num"]
        if not db.query(Account).filter(Account.company_id == co_id, Account.number == acc_num).first():
            cls = int(acc_num[0]) if acc_num and acc_num[0].isdigit() else 4
            db.add(Account(company_id=co_id, number=acc_num, label=ln.get("account_label", acc_num), account_class=cls, category="GENERAL"))
            db.flush()
        db.add(
            EntryLine(
                entry_id=e.id,
                account_num=acc_num,
                account_label=ln.get("account_label", acc_num),
                comp_aux_num=ln.get("comp_aux_num", ""),
                comp_aux_lib=ln.get("comp_aux_lib", ""),
                ecriture_let=ln.get("ecriture_let", ""),
                line_label=ln.get("line_label", label),
                debit=float(ln.get("debit", 0.0)),
                credit=float(ln.get("credit", 0.0)),
                tva_rate=ln.get("tva_rate"),
            )
        )
    db.flush()
    return e


def test_bilan_equilibrium_with_491_296_59_and_reprise_irrecouvrable():
    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _mk_company_fy(db, name="SAS Bilan Depreciations", siren="802954784")
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-1", d=date(2025, 5, 10), ref="FA-1", label="Vente client",
                lines=[
                    {"account_num": "411000", "debit": 6000.0},
                    {"account_num": "706000", "credit": 5000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 1000.0, "tva_rate": 20.0},
                ],
            )
            _add_entry(
                db, co.id, fy.id,
                journal="OD", num="OD-FIN", d=date(2025, 12, 31), ref="DEP-FIN", label="Dépréciations 296 & 590",
                lines=[
                    {"account_num": "261000", "debit": 2000.0},
                    {"account_num": "503000", "debit": 1000.0},
                    {"account_num": "101000", "credit": 3000.0},
                ],
            )
            _add_entry(
                db, co.id, fy.id,
                journal="OD", num="OD-DEP2", d=date(2025, 12, 31), ref="DEP-2", label="Dotations fin & VMP",
                lines=[
                    {"account_num": "686600", "debit": 600.0},
                    {"account_num": "296000", "credit": 400.0},
                    {"account_num": "590000", "credit": 200.0},
                ],
            )
            db.commit()

            # 1. Reclassement + Dotation 50% (2 500 HT)
            post_doubtful_receivable_od(
                db, co.id, fy.id,
                client_name="SAS Litige",
                amount_ttc=6000.0,
                tva_rate=20.0,
                provision_pct=50.0,
                comp_aux_num="CLI99",
            )
            b1 = compute_financial_statements(db, co.id, fy.id)["bilan"]
            assert round(b1["actif"]["total_actif"] - b1["passif"]["total_passif"], 2) == 0.0
            assert b1["actif"]["creances_clients"] == 3500.0  # 6000 - 2500
            assert b1["actif"]["immobilisations_financieres"]["net"] == 1600.0  # 2000 - 400
            assert b1["actif"]["disponibilites"] == 800.0  # 1000 - 200

            # 2. Reprise de dépréciation 491000 / 781740 + Perte irrécouvrable 654000 / 445710 / 416000
            post_doubtful_receivable_od(
                db, co.id, fy.id,
                client_name="SAS Litige",
                amount_ttc=6000.0,
                tva_rate=20.0,
                provision_pct=50.0,
                action="REPRISE",
            )
            post_doubtful_receivable_od(
                db, co.id, fy.id,
                client_name="SAS Litige",
                amount_ttc=6000.0,
                tva_rate=20.0,
                action="IRRECOUVRABLE",
            )
            b2 = compute_financial_statements(db, co.id, fy.id)["bilan"]
            assert round(b2["actif"]["total_actif"] - b2["passif"]["total_passif"], 2) == 0.0
            assert b2["actif"]["creances_clients"] == 0.0
        finally:
            db.close()


def test_fae_multirate_tva_coherence_and_pdf_nonzero():
    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _mk_company_fy(db, name="SAS FAE PDF", siren="542051180")
            _add_entry(
                db, co.id, fy.id,
                journal="BQ", num="BQ-1", d=date(2025, 3, 1), ref="CAP-1", label="Apport capital",
                lines=[
                    {"account_num": "512000", "debit": 15000.0},
                    {"account_num": "101000", "credit": 15000.0},
                ],
            )
            db.commit()

            # FAE à taux réduit 10% via revision_pro ET FAE à taux 8.5% via continuous
            generate_cutoff_prorata_with_extourne(
                db, co.id, fy.id,
                cutoff_type="FAE",
                base_account="706000",
                label="Presta FAE 10%",
                total_amount_ht=1000.0,
                tva_rate=10.0,
                auto_extourne_n1=False,
            )
            generate_cutoff_entry(
                db, co.id,
                CutoffCreateRequest(
                    fiscal_year_id=fy.id,
                    cutoff_type="FAE",
                    cutoff_date=date(2025, 12, 31),
                    base_account="706100",
                    label="Presta FAE DOM 8.5%",
                    amount_ht=2000.0,
                    tva_rate=8.5,
                ),
            )
            cadrage = compute_detailed_tva_cadrage(db, co.id, fy.id)
            assert cadrage["tva_attente_fae_44587"] == 270.0  # 100 + 170 (cut-off FAE isolé hors CA facturé)

            # PDF Dossier de révision complet : multi-pages, toutes sections + solde réel (15 000,00 €) et A → G
            pdf_bytes = build_full_revision_dossier_pdf(db, co.id, fy.id)
            reader = PdfReader(io.BytesIO(pdf_bytes))
            text = "\n".join(p.extract_text() or "" for p in reader.pages)
            assert len(reader.pages) >= 4
            assert "SOMMAIRE DU DOSSIER DE TRAVAIL" in text
            assert "1. SYNTHÈSE FINANCIÈRE" in text
            assert "A → H" in text
            assert "15 000,00" in text
            assert "3. FEUILLES MAÎTRESSES N / N-1" in text
            assert "4. FEUILLE DE TRAVAIL TVA" in text
            assert "5. INVENTAIRE, CUT-OFF" in text
            assert "6. CONTRÔLES ANNEXES" in text
            assert "7. CENTRE D'ANOMALIES" in text
            assert "8. PISTE D'AUDIT FIABLE (PAF)" in text
            assert "VISA DE RÉVISION & SUPERVISION DU DOSSIER" in text
            assert "A → J" not in text

            # Dossier vierge sans écriture : doit générer un PDF complet sans erreur
            co_empty, fy_empty = _mk_company_fy(db, name="SAS Vierge PDF", siren="552178634")
            db.commit()
            pdf_empty = build_full_revision_dossier_pdf(db, co_empty.id, fy_empty.id)
            reader_empty = PdfReader(io.BytesIO(pdf_empty))
            assert len(reader_empty.pages) >= 4
        finally:
            db.close()


def test_split_fy_extourne_cutoff_validations_stock_and_paf_api():
    with TestClient(app) as client:
        db = SessionLocal()
        try:
            co, fy = _mk_company_fy(
                db,
                name="SAS Cheval Stocks",
                siren="552081317",
                start=date(2024, 7, 1),
                end=date(2025, 6, 30),
                millesime=2025,
            )
            _add_entry(
                db, co.id, fy.id,
                journal="OD", num="AN-1", d=date(2024, 7, 1), ref="AN-2024", label="A-Nouveaux",
                lines=[
                    {"account_num": "370000", "debit": 4000.0},
                    {"account_num": "512000", "debit": 6000.0},
                    {"account_num": "101000", "credit": 10000.0},
                ],
            )
            db.commit()
            cid, fy_id = co.id, fy.id
        finally:
            db.close()

        # 1. Dates inversées -> HTTP 400
        r_inv = client.post(
            f"/api/companies/{cid}/v3/revision/cutoff-prorata",
            json={
                "fiscal_year_id": fy_id,
                "cutoff_type": "CCA",
                "base_account": "616000",
                "label": "Dates inversées",
                "total_amount_ht": 1200.0,
                "period_start": "2025-12-01",
                "period_end": "2025-05-01",
            },
        )
        assert r_inv.status_code == 400

        # 2. Classe de compte incohérente -> HTTP 400
        r_cls = client.post(
            f"/api/companies/{cid}/v3/revision/cutoff-prorata",
            json={
                "fiscal_year_id": fy_id,
                "cutoff_type": "CCA",
                "base_account": "706000",
                "label": "Mauvais compte",
                "total_amount_ht": 1200.0,
                "period_start": "2025-01-01",
                "period_end": "2025-12-31",
            },
        )
        assert r_cls.status_code == 400

        # 3. CCA sur exercice à cheval -> extourne datée au 2025-07-01
        r_cca = client.post(
            f"/api/companies/{cid}/v3/revision/cutoff-prorata",
            json={
                "fiscal_year_id": fy_id,
                "cutoff_type": "CCA",
                "base_account": "616000",
                "label": "Assurance cheval",
                "total_amount_ht": 3650.0,
                "period_start": "2025-01-01",
                "period_end": "2025-12-31",
                "auto_extourne_n1": True,
            },
        )
        assert r_cca.status_code == 200
        assert r_cca.json()["extourne_date"] == "2025-07-01"

        # 4. Variation de stock via API (SI 4000 -> SF 5500 = +1500)
        r_stk = client.post(
            f"/api/companies/{cid}/v3/revision/stock-variation",
            json={
                "fiscal_year_id": fy_id,
                "stock_account": "370000",
                "initial_stock": 4000.0,
                "final_stock": 5500.0,
                "label": "Inventaire physique fin 06/2025",
            },
        )
        assert r_stk.status_code == 200
        assert r_stk.json()["variation_account"] == "603700"
        assert r_stk.json()["net_variation"] == 1500.0

        # 5. Historique des OD d'inventaire & Cut-Off + Traçabilité PAF
        r_hist = client.get(f"/api/companies/{cid}/v3/revision/inventory-entries?fiscal_year_id={fy_id}")
        assert r_hist.status_code == 200
        items = r_hist.json()["items"]
        assert len(items) == 2
        cca_item = next(it for it in items if it["source"] == "REVISION_CUTOFF")
        assert cca_item["extourne_date"] == "2025-07-01"

        db = SessionLocal()
        try:
            stmts = compute_financial_statements(db, cid, fy_id)
            assert stmts["bilan"]["actif"]["stocks"] == 5500.0
            assert round(stmts["bilan"]["actif"]["total_actif"] - stmts["bilan"]["passif"]["total_passif"], 2) == 0.0
            paf_events = {
                b.event_type
                for b in db.query(AuditChainBlock).filter(AuditChainBlock.company_id == cid).all()
            }
            assert {"REVISION_CUTOFF", "REVISION_STOCK"} <= paf_events
        finally:
            db.close()


def test_doubtful_receivable_proposals_fifo_tva_ht_and_normes():
    """
    Vérifie la conformité normative des propositions de créances douteuses (> 1 an) :
    - Détection des factures > 365 j (exercices antérieurs sans AN ou AN avec piece_date d'origine)
    - Imputation FIFO des règlements partiels non lettrés (Code civil art. 1342-10)
    - Calcul de la dépréciation sur la base HT réelle de la facture (TVA 10% — CGI art. 39-1-5°)
    - Exclusion des factures lettrées, compensées ou < 365 j
    - Anti-double dotation (416/491 déjà provisionnée = DEJA_PROVISIONNE)
    - Remontée dans anomalies, endpoint API, PDF Dossier de Révision et équilibre Bilan après passation
    """
    with TestClient(app) as client:
        db = SessionLocal()
        try:
            co, fy_24 = _mk_company_fy(
                db,
                name="SAS Créances Normes",
                siren="712042498",
                start=date(2024, 1, 1),
                end=date(2024, 12, 31),
                millesime=2024,
            )
            fy_25 = FiscalYear(
                company_id=co.id,
                label="Exercice 2025",
                millesime=2025,
                start_date=date(2025, 1, 1),
                end_date=date(2025, 12, 31),
                pcg_version="PCG_2025",
            )
            db.add(fy_25)
            db.flush()

            # 1) Facture FA-2024-101 du 01/06/2024 (578 j au 31/12/2025 -> 75%), TVA 10% (2200 TTC = 2000 HT),
            #    règlement partiel 550 TTC non lettré => reste 1650 TTC = 1500 HT => dotation 75% = 1125 HT
            _add_entry(
                db, co.id, fy_24.id,
                journal="VE", num="VE-2024-01", d=date(2024, 6, 1), ref="FA-2024-101", label="Vente client Retard",
                lines=[
                    {"account_num": "411000", "comp_aux_num": "CLI_RETARD", "comp_aux_lib": "SAS Retard 10%", "debit": 2200.0},
                    {"account_num": "706000", "credit": 2000.0, "tva_rate": 10.0},
                    {"account_num": "445710", "credit": 200.0},
                ],
            )
            _add_entry(
                db, co.id, fy_24.id,
                journal="BQ", num="BQ-2024-02", d=date(2024, 9, 15), ref="VIR-PARTIEL", label="Acompte client Retard",
                lines=[
                    {"account_num": "512000", "debit": 550.0},
                    {"account_num": "411000", "comp_aux_num": "CLI_RETARD", "comp_aux_lib": "SAS Retard 10%", "credit": 550.0},
                ],
            )

            # 2) Client lettré : doit être exclu
            _add_entry(
                db, co.id, fy_24.id,
                journal="VE", num="VE-2024-02", d=date(2024, 3, 10), ref="FA-2024-LET", label="Client lettré",
                lines=[
                    {"account_num": "411000", "comp_aux_num": "CLI_OK", "comp_aux_lib": "SAS Réglée", "ecriture_let": "AA", "debit": 1200.0},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.0},
                ],
            )

            # 3) Client compensé sans lettrage (240 D / 240 C) : doit être exclu par FIFO
            _add_entry(
                db, co.id, fy_24.id,
                journal="VE", num="VE-2024-03", d=date(2024, 2, 1), ref="FA-2024-COMP", label="Client compensé",
                lines=[
                    {"account_num": "411000", "comp_aux_num": "CLI_COMP", "comp_aux_lib": "SAS Compensée", "debit": 240.0},
                    {"account_num": "706000", "credit": 200.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 40.0},
                ],
            )
            _add_entry(
                db, co.id, fy_24.id,
                journal="BQ", num="BQ-2024-03", d=date(2024, 2, 10), ref="VIR-COMP", label="Règlement compensé",
                lines=[
                    {"account_num": "512000", "debit": 240.0},
                    {"account_num": "411000", "comp_aux_num": "CLI_COMP", "comp_aux_lib": "SAS Compensée", "credit": 240.0},
                ],
            )

            # 4) Client déjà en 416000 depuis 2023 (> 730 j -> 100%) et déjà provisionné à 100% en 491000
            _add_entry(
                db, co.id, fy_24.id,
                journal="OD", num="OD-2024-01", d=date(2023, 10, 1), ref="CD-2023-01", label="Ancien douteux",
                lines=[
                    {"account_num": "416000", "comp_aux_num": "CLI_416", "comp_aux_lib": "SARL Déjà Prov", "debit": 1200.0},
                    {"account_num": "681740", "debit": 1000.0},
                    {"account_num": "491000", "comp_aux_num": "CLI_416", "comp_aux_lib": "SARL Déjà Prov", "credit": 1000.0},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.0},
                ],
            )

            # 5) Facture 2025 récente (61 j < 365 j) : exclue du filtre > 1 an, incluse si filtre > 30 j
            _add_entry(
                db, co.id, fy_25.id,
                journal="VE", num="VE-2025-01", d=date(2025, 10, 31), ref="FA-2025-REC", label="Facture récente",
                lines=[
                    {"account_num": "411000", "comp_aux_num": "CLI_REC", "comp_aux_lib": "SAS Récente", "debit": 1200.0},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.0},
                ],
            )
            db.commit()
            cid, fy25_id = co.id, fy_25.id
        finally:
            db.close()

        # Vérification API > 1 an (365 j)
        r_prop = client.get(f"/api/companies/{cid}/v3/revision/doubtful-proposals?fiscal_year_id={fy25_id}&min_age_days=365")
        assert r_prop.status_code == 200
        data = r_prop.json()
        assert data["count"] == 2
        assert data["actionable_count"] == 1

        by_ref = {p["piece_ref"]: p for p in data["proposals"]}
        assert "FA-2024-LET" not in by_ref
        assert "FA-2024-COMP" not in by_ref
        assert "FA-2025-REC" not in by_ref

        p_ret = by_ref["FA-2024-101"]
        assert p_ret["age_days"] == 578
        assert p_ret["tva_rate"] == 10.0
        assert p_ret["remaining_ttc"] == 1650.0
        assert p_ret["remaining_ht"] == 1500.0
        assert p_ret["recommended_pct"] == 75.0
        assert p_ret["recommended_provision_ht"] == 1125.0
        assert p_ret["additional_provision_ht"] == 1125.0
        assert p_ret["recommended_action"] == "RECLASS_AND_PROVISION"

        p_416 = by_ref["CD-2023-01"]
        assert p_416["status"] == "DEJA_PROVISIONNE"
        assert p_416["recommended_action"] == "NONE"
        assert p_416["additional_provision_ht"] == 0.0

        # Vérification anomalies + PDF Dossier de Révision
        db = SessionLocal()
        try:
            anom = compute_company_anomalies(db, cid, fy25_id)
            assert any(it["id"] == "CREANCES-ANCIENNES-365J" for it in anom["items"])

            pdf_bytes = build_full_revision_dossier_pdf(db, cid, fy25_id)
            txt = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)
            assert "Factures clients non soldées > 1 an" in txt
            assert "FA-2024-101" in txt
        finally:
            db.close()

        # Passation de l'OD proposée (416/411 + 68174/491) et vérification disparition + équilibre bilan
        r_post = client.post(
            f"/api/companies/{cid}/v3/revision/doubtful-receivable",
            json={
                "fiscal_year_id": fy25_id,
                "client_name": p_ret["client_name"],
                "comp_aux_num": p_ret["comp_aux_num"],
                "amount_ttc": p_ret["remaining_ttc"],
                "tva_rate": p_ret["tva_rate"],
                "provision_pct": p_ret["recommended_pct"],
                "action": "RECLASS_AND_PROVISION",
                "client_account": p_ret["account_num"],
            },
        )
        assert r_post.status_code == 200
        assert r_post.json()["depreciation_ht"] == 1125.0

        r_after = client.get(f"/api/companies/{cid}/v3/revision/doubtful-proposals?fiscal_year_id={fy25_id}&min_age_days=365")
        assert r_after.status_code == 200
        assert r_after.json()["actionable_count"] == 0

        # Filtre > 30 j doit bien inclure FA-2025-REC (61 j) + vérifier équilibre Bilan (416/491/68174)
        r_30 = client.get(f"/api/companies/{cid}/v3/revision/doubtful-proposals?fiscal_year_id={fy25_id}&min_age_days=30")
        assert r_30.status_code == 200
        assert any(p["piece_ref"] == "FA-2025-REC" for p in r_30.json()["proposals"])

        db = SessionLocal()
        try:
            stmts = compute_financial_statements(db, cid, fy25_id)
            assert round(stmts["bilan"]["actif"]["total_actif"] - stmts["bilan"]["passif"]["total_passif"], 2) == 0.0
            anom_after = compute_company_anomalies(db, cid, fy25_id)
            assert not any(it["id"] == "CREANCES-ANCIENNES-365J" for it in anom_after["items"])
        finally:
            db.close()

        # Vérifie scénario AN (reprise d'à-nouveaux sur 411* : piece_date d'origine conservée & zéro double comptage N-1)
        db = SessionLocal()
        try:
            co2, fy24_b = _mk_company_fy(
                db,
                name="SAS Reprise AN",
                siren="384091526",
                start=date(2024, 1, 1),
                end=date(2024, 12, 31),
                millesime=2024,
            )
            fy25_b = FiscalYear(
                company_id=co2.id,
                label="Exercice 2025",
                millesime=2025,
                start_date=date(2025, 1, 1),
                end_date=date(2025, 12, 31),
                pcg_version="PCG_2025",
            )
            db.add(fy25_b)
            db.flush()
            _add_entry(
                db, co2.id, fy24_b.id,
                journal="VE", num="VE-24-DUP", d=date(2023, 5, 1), ref="FA-2023-OLD", label="Facture N-2",
                lines=[
                    {"account_num": "411000", "comp_aux_num": "CLI_OLD", "comp_aux_lib": "Client Ancien", "debit": 1200.0},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.0},
                ],
            )
            _add_entry(
                db, co2.id, fy25_b.id,
                journal="AN", num="AN-25-01", d=date(2025, 1, 1), ref="FA-2023-OLD", label="Reprise À-Nouveaux",
                piece_date=date(2023, 5, 1),
                lines=[
                    {"account_num": "411000", "comp_aux_num": "CLI_OLD", "comp_aux_lib": "Client Ancien", "debit": 1200.0},
                    {"account_num": "890000", "credit": 1200.0},
                ],
            )
            db.commit()
            res_an = compute_doubtful_receivable_proposals(db, co2.id, fy25_b.id, min_age_days=365)
            assert res_an["count"] == 1
            assert res_an["proposals"][0]["age_days"] == (date(2025, 12, 31) - date(2023, 5, 1)).days
            assert res_an["proposals"][0]["recommended_pct"] == 100.0
            assert res_an["total_remaining_ttc"] == 1200.0
        finally:
            db.close()


def test_stock_variation_and_depreciation_pcg_liasse_compliance():
    """
    Vérifie la conformité PCG / CGI / DGFiP des variations et dépréciations de stocks :
    - Mapping exact 33* -> 713300 / 393000 et 34* -> 713400 / 394000 (PCG art. 943-39 & 947-71)
    - Reprise dépréciation initiale (39x / 781730) et dotation finale (681730 / 39x) sans compensation (PCG art. 112-2)
    - Plafond légal dépréciation <= stock final brut (PCG art. 214-22) et rejet comptes 38x/39x
    - Intégration dans Bilan, Compte de Résultat (production stockée 71x), Liasse 2050/2052, PAF et PDF
    """
    from app.services.accounting import compute_trial_balance
    from app.services.edi import EdiDeclarant
    from app.services.liasse import LiasseBuilderService
    from app.services.edi.validator import EdiValidatorService

    with TestClient(app) as client:
        db = SessionLocal()
        try:
            co, fy = _mk_company_fy(
                db,
                name="SAS Industrie En-Cours",
                siren="491827366",
                start=date(2025, 1, 1),
                end=date(2025, 12, 31),
                millesime=2025,
            )
            _add_entry(
                db, co.id, fy.id,
                journal="AN", num="AN-25-STK", d=date(2025, 1, 1), ref="AN-2025", label="À-Nouveaux",
                lines=[
                    {"account_num": "331000", "debit": 4000.0},
                    {"account_num": "393000", "credit": 500.0},
                    {"account_num": "512000", "debit": 6500.0},
                    {"account_num": "101000", "credit": 10000.0},
                ],
            )
            db.commit()
            cid, fy_id = co.id, fy.id
        finally:
            db.close()

        # 1. Rejets normatifs (38x interdit, 39x interdit, dépréciation > stock final)
        for bad_payload in (
            {"fiscal_year_id": fy_id, "stock_account": "380000", "initial_stock": 100.0, "final_stock": 100.0},
            {"fiscal_year_id": fy_id, "stock_account": "397000", "initial_stock": 100.0, "final_stock": 100.0},
            {"fiscal_year_id": fy_id, "stock_account": "331000", "initial_stock": 4000.0, "final_stock": 6000.0, "final_depreciation": 7000.0},
        ):
            r_bad = client.post(f"/api/companies/{cid}/v3/revision/stock-variation", json=bad_payload)
            assert r_bad.status_code == 400

        # 2. Passation variation + dépréciation en-cours 331000 (SI 4000 -> SF 6000 ; DepI 500 -> DepF 800)
        r_ok = client.post(
            f"/api/companies/{cid}/v3/revision/stock-variation",
            json={
                "fiscal_year_id": fy_id,
                "stock_account": "331000",
                "initial_stock": 4000.0,
                "final_stock": 6000.0,
                "initial_depreciation": 500.0,
                "final_depreciation": 800.0,
                "label": "Inventaire en-cours 2025",
            },
        )
        assert r_ok.status_code == 200
        res = r_ok.json()
        assert res["variation_account"] == "713300"
        assert res["depreciation_account"] == "393000"
        assert res["net_variation"] == 2000.0
        assert res["net_depreciation_variation"] == 300.0
        assert res["net_final_stock"] == 5200.0
        assert res["variation_ecriture_num"] is not None
        assert res["depreciation_ecriture_num"] is not None

        # 3. En-cours services 341000 -> 713400 / 394000 (dépréciation seule plafonnée au brut)
        r_34 = client.post(
            f"/api/companies/{cid}/v3/revision/stock-variation",
            json={
                "fiscal_year_id": fy_id,
                "stock_account": "341000",
                "initial_stock": 0.0,
                "final_stock": 1000.0,
                "initial_depreciation": 0.0,
                "final_depreciation": 100.0,
                "label": "En-cours études 2025",
            },
        )
        assert r_34.status_code == 200
        assert r_34.json()["variation_account"] == "713400"
        assert r_34.json()["depreciation_account"] == "394000"

        # Dépréciation seule excédant le solde brut 341000 (1000) -> HTTP 400
        r_over = client.post(
            f"/api/companies/{cid}/v3/revision/stock-variation",
            json={
                "fiscal_year_id": fy_id,
                "stock_account": "341000",
                "initial_stock": 0.0,
                "final_stock": 0.0,
                "initial_depreciation": 0.0,
                "final_depreciation": 1500.0,
                "label": "Dépassement brut",
            },
        )
        assert r_over.status_code == 400

        # 4. Vérifications États financiers, Non-compensation, Liasse 2050/2052, Historique, PAF et PDF
        r_hist = client.get(f"/api/companies/{cid}/v3/revision/inventory-entries?fiscal_year_id={fy_id}")
        assert r_hist.status_code == 200
        hist_sources = {it["source"] for it in r_hist.json()["items"]}
        assert {"REVISION_STOCK", "REVISION_STOCK_DEPRECIATION"} <= hist_sources

        db = SessionLocal()
        try:
            # Vérification non-compensation sur OD Dépréciation (393000 D 500 / 781730 C 500 + 681730 D 800 / 393000 C 800)
            dep_entry = (
                db.query(JournalEntry)
                .filter(JournalEntry.company_id == cid, JournalEntry.ecriture_num == res["depreciation_ecriture_num"])
                .first()
            )
            assert dep_entry is not None
            lines_map = [(l.account_num, float(l.debit or 0.0), float(l.credit or 0.0)) for l in dep_entry.lines]
            assert ("393000", 500.0, 0.0) in lines_map
            assert ("781730", 0.0, 500.0) in lines_map
            assert ("681730", 800.0, 0.0) in lines_map
            assert ("393000", 0.0, 800.0) in lines_map

            stmts = compute_financial_statements(db, cid, fy_id)
            assert stmts["bilan"]["actif"]["stocks"] == 6100.0  # (6000 - 800) + (1000 - 100)
            assert stmts["compte_de_resultat"]["production_stockee"] == 3000.0  # +2000 (331) + 1000 (341)
            assert stmts["bilan"]["ecart_equilibre"] == 0.0

            bal = compute_trial_balance(db, cid, fy_id)
            pivot, rep = LiasseBuilderService().build_with_report(
                balance=bal,
                millesime=2025,
                regime="REEL_NORMAL",
                tax_system="IS",
                declarant=EdiDeclarant(siren="491827366", siret=_valid_siret("491827366"), name="SAS Industrie En-Cours", rof="IS1"),
                strict=True,
            )
            assert rep["is_valid"] is True
            # En-cours de biens (33) et de services (34) ont chacun leur ligne sur le 2050
            assert (pivot.forms["2050-SD"]["BN"], pivot.forms["2050-SD"]["BO"]) == (6000.0, 800.0)
            assert (pivot.forms["2050-SD"]["BP"], pivot.forms["2050-SD"]["BQ"]) == (1000.0, 100.0)
            assert pivot.forms["2052-SD"]["FM"] == 3000.0
            val_rep = EdiValidatorService().validate_tdfc(db, cid, fy_id)
            assert val_rep["blocking_errors"] == []

            paf_events = {
                b.event_type for b in db.query(AuditChainBlock).filter(AuditChainBlock.company_id == cid).all()
            }
            assert {"REVISION_STOCK", "REVISION_STOCK_DEPRECIATION"} <= paf_events

            pdf_bytes = build_full_revision_dossier_pdf(db, cid, fy_id)
            txt = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)
            assert "393000" in txt
        finally:
            db.close()


def test_cutoff_auto_detection_cca_pca_fnp_fae_and_antidoublon():
    """
    Vérifie la détection automatique des propositions Cut-Off (CCA / PCA / FNP / FAE) :
    - CCA sur plage explicite à cheval (du 01/07/2025 au 30/06/2026) -> prorata 181j / 365j = 1810 € HT
    - PCA sur mot-clé périodique (Abonnement annuel client 01/10/2025) -> 01/10/2025 au 30/09/2026
    - FNP via facture début N+1 rattachée à N (Honoraires bilan exercice 2025 en janvier 2026, TVA 20%)
    - FNP par rupture de récurrence mensuelle (11 loyers jan->nov 2025, décembre manquant)
    - Zéro faux positif sur charge ponctuelle ou couvrant strictement 01/01/2025 au 31/12/2025
    - Remontée API, Anomalies (CUTOFF-A-REGULARISER), PDF et bascule anti-doublon DEJA_TRAITE
    """
    with TestClient(app) as client:
        db = SessionLocal()
        try:
            co, fy_25 = _mk_company_fy(
                db,
                name="SAS Auto Cutoff Normes",
                siren="618293740",
                start=date(2025, 1, 1),
                end=date(2025, 12, 31),
                millesime=2025,
            )
            fy_26 = FiscalYear(
                company_id=co.id,
                label="Exercice 2026",
                millesime=2026,
                start_date=date(2026, 1, 1),
                end_date=date(2026, 12, 31),
                pcg_version="PCG_2025",
            )
            db.add(fy_26)
            db.flush()

            # 1) CCA : Assurance multirisque du 01/07/2025 au 30/06/2026 (3650 € HT -> 181/365 = 1810 €)
            _add_entry(
                db, co.id, fy_25.id,
                journal="AC", num="AC-25-ASS", d=date(2025, 7, 1), ref="ASS-2025",
                label="Assurance RC Pro du 01/07/2025 au 30/06/2026",
                lines=[
                    {"account_num": "616000", "debit": 3650.0},
                    {"account_num": "401000", "comp_aux_num": "F-AXA", "comp_aux_lib": "AXA Pro", "credit": 3650.0},
                ],
            )

            # 2) PCA : Abonnement annuel client facturé le 01/10/2025 (1200 € HT)
            _add_entry(
                db, co.id, fy_25.id,
                journal="VE", num="VE-25-ABO", d=date(2025, 10, 1), ref="FA-25-ABO",
                label="Maintenance abonnement annuel SaaS",
                lines=[
                    {"account_num": "411000", "comp_aux_num": "C-ABO", "comp_aux_lib": "Client SaaS", "debit": 1440.0},
                    {"account_num": "706000", "credit": 1200.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 240.0},
                ],
            )

            # 3) FNP via facture début N+1 rattachée à l'exercice 2025
            _add_entry(
                db, co.id, fy_26.id,
                journal="AC", num="AC-26-HON", d=date(2026, 1, 20), ref="HON-2026-01",
                label="Honoraires bilan exercice 2025 — Cabinet Expert",
                lines=[
                    {"account_num": "622600", "debit": 1500.0},
                    {"account_num": "445660", "debit": 300.0},
                    {"account_num": "401000", "comp_aux_num": "F-CAB", "comp_aux_lib": "Cabinet Expert", "credit": 1800.0},
                ],
            )

            # 4) FNP par rupture de récurrence mensuelle : 11 loyers jan->nov 2025 (1000 € HT)
            for m in range(1, 12):
                _add_entry(
                    db, co.id, fy_25.id,
                    journal="AC", num=f"AC-25-L{m:02d}", d=date(2025, m, 5), ref=f"LOY-2025-{m:02d}",
                    label=f"Loyer bureaux {m:02d}/2025",
                    lines=[
                        {"account_num": "613200", "debit": 1000.0},
                        {"account_num": "445660", "debit": 200.0},
                        {"account_num": "401000", "comp_aux_num": "F-BAIL", "comp_aux_lib": "SCI Bailleur", "credit": 1200.0},
                    ],
                )

            # 5) Zéro faux positif : charge ponctuelle + charge couvrant exactement l'exercice N
            _add_entry(
                db, co.id, fy_25.id,
                journal="AC", num="AC-25-DEP", d=date(2025, 6, 15), ref="SNCF-01",
                label="Billet train déplacement client",
                lines=[
                    {"account_num": "625100", "debit": 250.0},
                    {"account_num": "401000", "comp_aux_num": "F-SNCF", "comp_aux_lib": "SNCF", "credit": 250.0},
                ],
            )
            _add_entry(
                db, co.id, fy_25.id,
                journal="AC", num="AC-25-N", d=date(2025, 1, 2), ref="COT-2025",
                label="Cotisation annuelle du 01/01/2025 au 31/12/2025",
                lines=[
                    {"account_num": "616100", "debit": 900.0},
                    {"account_num": "401000", "comp_aux_num": "F-COT", "comp_aux_lib": "Mutuelle", "credit": 900.0},
                ],
            )
            db.commit()
            cid, fy25_id = co.id, fy_25.id
        finally:
            db.close()

        r_cut = client.get(f"/api/companies/{cid}/v3/revision/cutoff-proposals?fiscal_year_id={fy25_id}")
        assert r_cut.status_code == 200
        cdata = r_cut.json()
        assert cdata["actionable_count"] == 4
        assert cdata["counts_by_type"] == {"CCA": 1, "PCA": 1, "FNP": 2, "FAE": 0}

        by_key = {(p["cutoff_type"], p["base_account"]): p for p in cdata["proposals"]}
        assert ("FNP", "625100") not in by_key and ("CCA", "625100") not in by_key
        assert ("CCA", "616100") not in by_key

        p_cca = by_key[("CCA", "616000")]
        assert p_cca["confidence"] == "HAUTE"
        assert p_cca["prorata_days_n1"] == 181 and p_cca["prorata_days_total"] == 365
        assert p_cca["cutoff_ht"] == 1810.0

        p_pca = by_key[("PCA", "706000")]
        assert p_pca["period_start"] == "2025-10-01" and p_pca["period_end"] == "2026-09-30"
        assert p_pca["cutoff_ht"] > 800.0

        p_fnp_n1 = by_key[("FNP", "622600")]
        assert p_fnp_n1["confidence"] == "HAUTE"
        assert p_fnp_n1["cutoff_ht"] == 1500.0 and p_fnp_n1["tva_rate"] == 20.0

        p_fnp_rec = by_key[("FNP", "613200")]
        assert p_fnp_rec["confidence"] == "MOYENNE"
        assert p_fnp_rec["cutoff_ht"] == 1000.0

        # Vérification anomalie + PDF
        db = SessionLocal()
        try:
            anom = compute_company_anomalies(db, cid, fy25_id)
            assert any(it["id"] == "CUTOFF-A-REGULARISER" for it in anom["items"])

            pdf_bytes = build_full_revision_dossier_pdf(db, cid, fy25_id)
            txt = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)
            assert "Propositions de Cut-Off détectées à régulariser" in txt
            assert "ASS-2025" in txt
        finally:
            db.close()

        # Passation de l'OD CCA -> anti-doublon bascule 616000 en DEJA_TRAITE
        r_post = client.post(
            f"/api/companies/{cid}/v3/revision/cutoff-prorata",
            json={
                "fiscal_year_id": fy25_id,
                "cutoff_type": p_cca["cutoff_type"],
                "base_account": p_cca["base_account"],
                "label": p_cca["label"],
                "total_amount_ht": p_cca["total_amount_ht"],
                "period_start": p_cca["period_start"],
                "period_end": p_cca["period_end"],
                "auto_extourne_n1": True,
            },
        )
        assert r_post.status_code == 200
        assert r_post.json()["cutoff_ht"] == 1810.0

        r_after = client.get(f"/api/companies/{cid}/v3/revision/cutoff-proposals?fiscal_year_id={fy25_id}")
        assert r_after.status_code == 200
        assert r_after.json()["actionable_count"] == 3
        cca_after = next(p for p in r_after.json()["proposals"] if p["base_account"] == "616000")
        assert cca_after["status"] == "DEJA_TRAITE" and cca_after["actionable"] is False


def test_revision_console_all_12_upgrades_pcg_nep_compliance():
    """
    Vérifie l'ensemble des 12 améliorations Cycles & Comptes :
    - 8 cycles A..H couvrant 100 % des comptes (491000 en B, 651000 en C, 370/397/713 en H)
    - Contrôles auto : caisse 530 créditrice, CCA associé 455 débiteur, 416000 collectif
    - Délimiteur auxiliaire `411000:CLI_X` remonté proprement dans compute_company_anomalies
    - Garde-fou rôle VALIDE_EC (403 Collaborateur / 200 Expert-Comptable) + reviewed_by dynamique + PAF
    - OD rapide FNP (TVA 10% + extourne N+1), RECLASSEMENT sens DEBIT_ACCOUNT, GED liée dans workpaper
    - Verrouillage exercice clôturé (pointage, réimputation, lettrage, délettrage, OD -> 400)
    """
    from app.models import GedDocument

    with TestClient(app) as client:
        db = SessionLocal()
        try:
            co, fy = _mk_company_fy(
                db,
                name="SAS Audit 12 Points",
                siren="827364514",
                start=date(2025, 1, 1),
                end=date(2025, 12, 31),
                millesime=2025,
            )
            e1 = _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-25-01", d=date(2025, 4, 10), ref="FA-2025-10", label="Prestation CLI_X",
                lines=[
                    {"account_num": "411000", "comp_aux_num": "CLI_X", "comp_aux_lib": "Client X", "debit": 1200.0},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.0},
                ],
            )
            _add_entry(
                db, co.id, fy.id,
                journal="BQ", num="BQ-25-01", d=date(2025, 5, 10), ref="REG-X", label="Règlement partiel",
                lines=[
                    {"account_num": "512000", "debit": 1200.0},
                    {"account_num": "411000", "comp_aux_num": "CLI_X", "comp_aux_lib": "Client X", "credit": 1200.0},
                ],
            )
            # Caisse créditrice (530000), CCA débiteur (455000), 416000, 491000, 651000, 370000/397000/713500
            _add_entry(
                db, co.id, fy.id,
                journal="OD", num="OD-25-DIV", d=date(2025, 12, 31), ref="DIV-25", label="Comptes audit",
                lines=[
                    {"account_num": "530000", "credit": 200.0},
                    {"account_num": "455000", "debit": 500.0},
                    {"account_num": "416000", "comp_aux_num": "DOU1", "comp_aux_lib": "Douteux", "debit": 600.0},
                    {"account_num": "491000", "comp_aux_num": "DOU1", "comp_aux_lib": "Douteux", "credit": 300.0},
                    {"account_num": "651000", "debit": 48.0},
                    {"account_num": "370000", "debit": 1000.0},
                    {"account_num": "397000", "credit": 150.0},
                    {"account_num": "713500", "credit": 1000.0},
                    {"account_num": "681730", "debit": 150.0},
                    {"account_num": "101000", "credit": 648.0},
                ],
            )
            gd = GedDocument(
                company_id=co.id,
                fiscal_year_id=fy.id,
                filename="facture-clix.pdf",
                mime_type="application/pdf",
                file_path="/tmp/facture-clix.pdf",
                linked_entry_id=e1.id,
                status="COMPTABILISE",
            )
            db.add(gd)
            db.commit()
            cid, fy_id, gd_id = co.id, fy.id, gd.id
        finally:
            db.close()

        # 1. Exhaustivité des 8 cycles A..H + rattachements 491 (B), 651 (C), 370/397/713 (H) + 416 collectif
        r_rev = client.get(f"/api/companies/{cid}/v3/revision?fiscal_year_id={fy_id}")
        assert r_rev.status_code == 200
        cycles = {c["cycle_code"]: c for c in r_rev.json()["cycles"]}
        assert set(cycles.keys()) == {"A", "B", "C", "D", "E", "F", "G", "H"}
        assert "491000" in {r["account_num"] for r in cycles["B"]["lead_sheet"]}
        assert "651000" in {r["account_num"] for r in cycles["C"]["lead_sheet"]}
        assert {"370000", "397000", "713500"} <= {r["account_num"] for r in cycles["H"]["lead_sheet"]}
        r416 = next(r for r in cycles["B"]["lead_sheet"] if r["account_num"] == "416000")
        assert r416["is_collective"] is True and len(r416["auxiliaries"]) == 1

        # 2. Contrôles automatiques (530 créditrice, 455 débiteur) + GED attachée dans workpaper
        w530 = client.get(f"/api/companies/{cid}/v3/revision/accounts/530000?fiscal_year_id={fy_id}").json()
        assert any("caisse créditeur" in w.lower() for w in w530["warnings"])
        w455 = client.get(f"/api/companies/{cid}/v3/revision/accounts/455000?fiscal_year_id={fy_id}").json()
        assert any("associé débiteur" in w.lower() for w in w455["warnings"])
        w411 = client.get(f"/api/companies/{cid}/v3/revision/accounts/411000?fiscal_year_id={fy_id}").json()
        assert w411["is_lettrable"] is True
        assert any(m["ged_doc_id"] == gd_id for m in w411["movements"])

        # 3. Garde-fou rôle VALIDE_EC + reviewed_by réel + délimiteur 411000:CLI_X dans anomalies
        r_forbid = client.patch(
            f"/api/companies/{cid}/v3/revision/accounts/411000?fiscal_year_id={fy_id}&comp_aux_num=CLI_X",
            headers={"X-ZL-Role": "COLLABORATEUR", "X-ZL-Actor": "Jean Collaborateur"},
            json={"status": "VALIDE_EC"},
        )
        assert r_forbid.status_code == 403

        r_just = client.patch(
            f"/api/companies/{cid}/v3/revision/accounts/411000?fiscal_year_id={fy_id}&comp_aux_num=CLI_X",
            headers={"X-ZL-Role": "COLLABORATEUR", "X-ZL-Actor": "Jean Collaborateur"},
            json={"status": "A_JUSTIFIER", "client_question": "Merci de confirmer le solde"},
        )
        assert r_just.status_code == 200
        assert r_just.json()["reviewed_by"] == "Jean Collaborateur"

        db = SessionLocal()
        try:
            anom = compute_company_anomalies(db, cid, fy_id)
            rev_hit = next(it for it in anom["items"] if it["category"] == "REVISION")
            assert rev_hit["target_account"] == "411000" and rev_hit["target_aux"] == "CLI_X"
        finally:
            db.close()

        r_ec = client.patch(
            f"/api/companies/{cid}/v3/revision/accounts/530000?fiscal_year_id={fy_id}",
            headers={"X-ZL-Role": "EXPERT_COMPTABLE", "X-ZL-Actor": "Claire EC"},
            json={"status": "VALIDE_EC", "note": "Caisse contrôlée"},
        )
        assert r_ec.status_code == 200 and r_ec.json()["reviewed_by"] == "Claire EC"

        cyc_h_id = cycles["H"]["id"]
        assert client.patch(
            f"/api/companies/{cid}/v3/revision/cycles/{cyc_h_id}",
            headers={"X-ZL-Role": "COLLABORATEUR"},
            json={"status": "VALIDE_EC"},
        ).status_code == 403
        assert client.patch(
            f"/api/companies/{cid}/v3/revision/cycles/{cyc_h_id}",
            headers={"X-ZL-Role": "EXPERT_COMPTABLE", "X-ZL-Actor": "Claire EC"},
            json={"status": "VALIDE_EC", "client_answer": "Inventaire signé reçu"},
        ).status_code == 200

        # 4. OD rapide FNP (TVA 10% + extourne N+1) & RECLASSEMENT (DEBIT_ACCOUNT) + trace PAF
        r_fnp = client.post(
            f"/api/companies/{cid}/v3/revision/od",
            headers={"X-ZL-Actor": "Claire EC"},
            json={
                "fiscal_year_id": fy_id,
                "od_type": "FNP",
                "account_num": "651000",
                "label": "Redevance décembre",
                "amount_ht": 200.0,
                "tva_rate": 10.0,
                "auto_extourne_n1": True,
            },
        )
        assert r_fnp.status_code == 200 and r_fnp.json()["extourne_ecriture_num"] is not None

        r_rec = client.post(
            f"/api/companies/{cid}/v3/revision/od",
            headers={"X-ZL-Actor": "Claire EC"},
            json={
                "fiscal_year_id": fy_id,
                "od_type": "RECLASSEMENT",
                "account_num": "651000",
                "counterpart_account": "628000",
                "label": "Reclassement licence",
                "amount_ht": 48.0,
                "direction": "DEBIT_ACCOUNT",
            },
        )
        assert r_rec.status_code == 200

        db = SessionLocal()
        try:
            evts = {b.event_type for b in db.query(AuditChainBlock).filter(AuditChainBlock.company_id == cid).all()}
            assert {"REVISION_ACCOUNT_STATUS", "REVISION_CYCLE_STATUS", "REVISION_OD"} <= evts
            # Clôture de l'exercice -> verrouille toutes les modifications de révision/lettrage
            fy_obj = db.query(FiscalYear).filter(FiscalYear.id == fy_id).first()
            fy_obj.is_closed = True
            db.commit()
        finally:
            db.close()

        line_ids_411 = [m["line_id"] for m in w411["movements"]]
        assert client.post(f"/api/companies/{cid}/v3/revision/lines/{line_ids_411[0]}/toggle-point").status_code == 400
        assert client.post(f"/api/companies/{cid}/v3/revision/lines/{line_ids_411[0]}/reclassify", json={"new_account_num": "411100"}).status_code == 400
        assert client.post(f"/api/companies/{cid}/lettrage", json={"line_ids": line_ids_411}).status_code == 400
        assert client.post(f"/api/companies/{cid}/v3/revision/od", json={"fiscal_year_id": fy_id, "od_type": "PROVISION", "account_num": "416000", "counterpart_account": "681740", "label": "Bloqué", "amount_ht": 100.0}).status_code == 400
