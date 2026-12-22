"""Suite de conformité réglementaire & technique TVA (DGFiP / PCG / EDIFICAS / CGI art. 269)."""
from datetime import date
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Account, Company, EntryLine, FiscalYear, JournalEntry
from app.services.edi.edificas_builder import EdificasBuilderService
from app.services.edi.legacy_edifact import compute_tva_declaration
from app.services.edi.validator import EdiValidatorService, is_valid_luhn
from app.services.forensic import run_forensic_audit
from app.services.revision import compute_detailed_tva_cadrage, generate_tva_od
from app.services.revision_pro import (
    compute_company_anomalies,
    compute_periodic_tva_cadrage,
    resolve_tva_period_bounds,
)


def _valid_siret_for_siren(siren: str) -> str:
    for i in range(10):
        cand = f"{siren}0001{i}"
        if is_valid_luhn(cand):
            return cand
    return f"{siren}00010"


def _create_company_and_fy(db, *, name: str, siren: str, tva_regime: str = "CA3", postal_code: str = "75001", start_date=date(2025, 1, 1), end_date=date(2025, 12, 31), millesime: int = 2025):
    co = Company(
        name=name,
        siren=siren,
        siret=_valid_siret_for_siren(siren),
        ape_code="6201Z",
        legal_form="SAS",
        tax_regime="REEL_NORMAL",
        tva_regime=tva_regime,
        address="10 Rue de Rivoli",
        postal_code=postal_code,
        city="Paris",
    )
    db.add(co)
    db.flush()
    fy = FiscalYear(
        company_id=co.id,
        label=f"Exercice {millesime}",
        millesime=millesime,
        start_date=start_date,
        end_date=end_date,
        pcg_version="PCG_2025",
    )
    db.add(fy)
    db.flush()
    return co, fy


def _add_entry(db, co_id: int, fy_id: int, *, journal: str, num: str, d: date, ref: str, label: str, lines: list, source: str = "MANUEL"):
    e = JournalEntry(
        company_id=co_id,
        fiscal_year_id=fy_id,
        journal_code=journal,
        journal_label=journal,
        ecriture_num=num,
        ecriture_date=d,
        piece_ref=ref,
        piece_date=d,
        label=label,
        status="VALIDE",
        valid_date=d,
        source=source,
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
                line_label=ln.get("line_label", label),
                debit=float(ln.get("debit", 0.0)),
                credit=float(ln.get("credit", 0.0)),
                tva_rate=ln.get("tva_rate"),
                ecriture_let=ln.get("ecriture_let"),
                date_let=ln.get("date_let"),
            )
        )
    db.flush()
    return e


def test_tva_post_ca3_liquidation_not_zeroed_across_engines():
    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _create_company_and_fy(db, name="SAS Post CA3", siren="552100554")
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-001", d=date(2025, 3, 10), ref="FA-001", label="Vente 20%",
                lines=[
                    {"account_num": "411000", "debit": 1200.0},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.0, "tva_rate": 20.0},
                ],
            )
            _add_entry(
                db, co.id, fy.id,
                journal="AC", num="AC-001", d=date(2025, 3, 12), ref="FF-001", label="Achat 20%",
                lines=[
                    {"account_num": "606000", "debit": 500.0},
                    {"account_num": "445660", "debit": 100.0},
                    {"account_num": "401000", "credit": 600.0},
                ],
            )
            db.commit()

            od = generate_tva_od(db, co.id, fy.id, mode="CA3", period_code="M03")
            assert od["tva_a_decaisser"] == 100.0

            det = compute_detailed_tva_cadrage(db, co.id, fy.id)
            assert det["tva_collectee_total"] == 200.0
            assert det["tva_collectee_solde_restant"] == 0.0
            assert det["ca3_entries_count"] == 1

            per = compute_periodic_tva_cadrage(db, co.id, fy.id, "ANNUEL", "DEBITS")
            assert per["totals"]["tva_collectee"] == 200.0
            assert per["totals"]["tva_deductible_abs"] == 100.0
            assert per["totals"]["tva_deja_declaree_4455"] == 100.0
            assert per["totals"]["ecart_collectee"] == 0.0

            decl = compute_tva_declaration(db, co.id, fy.id, period_code="ANNUEL")
            assert decl["tva_collectee"] == 200.0
            assert decl["tva_deductible"] == 100.0
            assert decl["tva_a_payer"] == 100.0
        finally:
            db.close()


def test_tva_encaissements_by_settlement_date_and_411_reconciliation():
    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _create_company_and_fy(db, name="SARL Services Encaissements", siren="732829320")
            # Facture F1 en janvier, encaissée en février (lettrage LET1)
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-JAN-1", d=date(2025, 1, 15), ref="F1", label="Prestation F1",
                lines=[
                    {"account_num": "411000", "debit": 1200.0, "ecriture_let": "LET1"},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.0, "tva_rate": 20.0},
                ],
            )
            # Facture F2 en janvier, impayée
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-JAN-2", d=date(2025, 1, 20), ref="F2", label="Prestation F2 impayée",
                lines=[
                    {"account_num": "411000", "debit": 600.0},
                    {"account_num": "706000", "credit": 500.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 100.0, "tva_rate": 20.0},
                ],
            )
            # Règlement de F1 en février
            _add_entry(
                db, co.id, fy.id,
                journal="BQ", num="BQ-FEB-1", d=date(2025, 2, 10), ref="VIR-F1", label="Encaissement F1",
                lines=[
                    {"account_num": "512000", "debit": 1200.0},
                    {"account_num": "411000", "credit": 1200.0, "ecriture_let": "LET1"},
                ],
            )
            db.commit()

            m01 = compute_periodic_tva_cadrage(db, co.id, fy.id, "M01", "ENCAISSEMENTS")
            assert m01["totals"]["tva_collectee"] == 0.0
            assert m01["excluded_unpaid_ca"] == 1500.0
            assert m01["cadrage_encaissements_411"]["ventes_ttc_periode"] == 1800.0
            assert m01["cadrage_encaissements_411"]["solde_411_fin"] == 1800.0
            assert m01["cadrage_encaissements_411"]["encaissements_ttc_theoriques"] == 0.0

            m02 = compute_periodic_tva_cadrage(db, co.id, fy.id, "M02", "ENCAISSEMENTS")
            assert m02["totals"]["ca_ht"] == 1000.0
            assert m02["totals"]["tva_collectee"] == 200.0
            assert m02["totals"]["ecart_collectee"] == 0.0
            assert m02["cadrage_encaissements_411"]["solde_411_debut"] == 1800.0
            assert m02["cadrage_encaissements_411"]["solde_411_fin"] == 600.0
            assert m02["cadrage_encaissements_411"]["encaissements_ttc_theoriques"] == 1200.0
            assert m02["cadrage_encaissements_411"]["encaissements_411_credits"] == 1200.0
        finally:
            db.close()


def test_split_fiscal_year_tva_period_bounds():
    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _create_company_and_fy(
                db,
                name="SAS Exercice Cheval",
                siren="443061841",
                start_date=date(2024, 7, 1),
                end_date=date(2025, 6, 30),
                millesime=2025,
            )
            s_m07, e_m07, _ = resolve_tva_period_bounds(fy, "M07")
            s_m02, e_m02, _ = resolve_tva_period_bounds(fy, "M02")
            s_t3, e_t3, _ = resolve_tva_period_bounds(fy, "T3")
            s_t1, e_t1, _ = resolve_tva_period_bounds(fy, "T1")
            assert (s_m07, e_m07) == (date(2024, 7, 1), date(2024, 7, 31))
            assert (s_m02, e_m02) == (date(2025, 2, 1), date(2025, 2, 28))
            assert (s_t3, e_t3) == (date(2024, 7, 1), date(2024, 9, 30))
            assert (s_t1, e_t1) == (date(2025, 1, 1), date(2025, 3, 31))

            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-07", d=date(2024, 7, 18), ref="FA-07", label="Vente Juillet N-1",
                lines=[
                    {"account_num": "411000", "debit": 1200.0},
                    {"account_num": "707000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.0, "tva_rate": 20.0},
                ],
            )
            db.commit()

            m07 = compute_periodic_tva_cadrage(db, co.id, fy.id, "M07", "DEBITS")
            assert m07["totals"]["ca_ht"] == 1000.0
            assert m07["totals"]["tva_collectee"] == 200.0
        finally:
            db.close()


def test_intracom_4452_fae_44587_acomptes_ca12_and_euro_rounding():
    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _create_company_and_fy(db, name="SAS Intracom FAE CA12", siren="356000000", tva_regime="CA12")
            # 1. Vente 20% avec montant à centimes (5002 * 20% = 1000.40)
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-1", d=date(2025, 5, 10), ref="FA-1", label="Vente normale",
                lines=[
                    {"account_num": "411000", "debit": 6002.40},
                    {"account_num": "707000", "credit": 5002.00, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 1000.40, "tva_rate": 20.0},
                ],
            )
            # 2. FAE 44587 (ne doit PAS créer de faux écart de cadrage, ne doit PAS être liquidé en CA3)
            _add_entry(
                db, co.id, fy.id,
                journal="OD", num="OD-FAE", d=date(2025, 12, 31), ref="FAE-1", label="Facture à établir",
                lines=[
                    {"account_num": "418100", "debit": 1200.0},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445870", "credit": 200.0},
                ],
            )
            # 3. Acquisition intracommunautaire autoliquidée (445662 / 445200 = 200)
            _add_entry(
                db, co.id, fy.id,
                journal="AC", num="AC-UE", d=date(2025, 6, 15), ref="UE-1", label="Acquisition UE",
                lines=[
                    {"account_num": "607100", "debit": 1000.0},
                    {"account_num": "445662", "debit": 200.0},
                    {"account_num": "445200", "credit": 200.0},
                    {"account_num": "401000", "credit": 1000.0},
                ],
            )
            # 4. Acompte CA12 déjà versé en 445810 = 300
            _add_entry(
                db, co.id, fy.id,
                journal="BQ", num="BQ-ACOMPTE", d=date(2025, 7, 15), ref="CA12-ACP", label="Acompte TVA Juillet",
                lines=[
                    {"account_num": "445810", "debit": 300.0},
                    {"account_num": "512000", "credit": 300.0},
                ],
            )
            db.commit()

            det = compute_detailed_tva_cadrage(db, co.id, fy.id)
            assert det["ecart_collectee"] == 0.0
            assert det["status_collectee"] == "OK"
            assert det["tva_intracom_due_4452"] == 200.0
            assert det["tva_acomptes_ca12_44581"] == 300.0
            # Net : 1000.40 + 200.00 (4452) - 200.00 (445662) - 300.00 (44581) = 700.40
            assert det["tva_a_decaisser_ca3"] == 700.40
            assert det["tva_a_decaisser_arrondie_euro"] == 700

            # Génération OD CA3 avec arrondi euro DGFiP : 445510 = 700.00, 758000 = 0.40
            od = generate_tva_od(db, co.id, fy.id, mode="CA3", round_to_euro=True)
            assert od["tva_a_decaisser"] == 700.0
            assert od["rounding_diff"] == 0.40
            e = db.query(JournalEntry).filter(JournalEntry.id == od["entry_id"]).first()
            assert round(sum(l.debit for l in e.lines), 2) == round(sum(l.credit for l in e.lines), 2)
            accs = {l.account_num: (l.debit, l.credit) for l in e.lines}
            assert accs["445510"] == (0.0, 700.0)
            assert accs["758000"] == (0.0, 0.40)
            assert "445870" not in accs  # FAE jamais liquidée en CA3

            # Arrondi DGFiP vers le haut (>= 0,50 €) -> 658000 au débit pour 0,40 €
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-2", d=date(2025, 8, 10), ref="FA-2", label="Vente arrondi supérieur",
                lines=[
                    {"account_num": "411000", "debit": 6003.60},
                    {"account_num": "707000", "credit": 5003.00, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 1000.60, "tva_rate": 20.0},
                ],
            )
            db.commit()
            od2 = generate_tva_od(db, co.id, fy.id, mode="CA3", period_code="M08", round_to_euro=True)
            assert od2["tva_a_decaisser"] == 1001.0
            assert od2["rounding_diff"] == -0.40
            e2 = db.query(JournalEntry).filter(JournalEntry.id == od2["entry_id"]).first()
            assert round(sum(l.debit for l in e2.lines), 2) == round(sum(l.credit for l in e2.lines), 2)
            accs2 = {l.account_num: (l.debit, l.credit) for l in e2.lines}
            assert accs2["445510"] == (0.0, 1001.0)
            assert accs2["658000"] == (0.40, 0.0)
        finally:
            db.close()


def test_edificas_dom_corse_export_arithmetic_and_forensic():
    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _create_company_and_fy(db, name="SAS DOM Export UE", siren="542107651", postal_code="97400")
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-DOM", d=date(2025, 4, 1), ref="FA-DOM", label="Vente DOM 8,5%",
                lines=[
                    {"account_num": "411000", "debit": 1085.0},
                    {"account_num": "706100", "credit": 1000.0, "tva_rate": 8.5},
                    {"account_num": "4457185", "credit": 85.0, "tva_rate": 8.5},
                ],
            )
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-EXP", d=date(2025, 4, 2), ref="FA-EXP", label="Vente Export hors UE",
                lines=[
                    {"account_num": "411000", "debit": 500.0},
                    {"account_num": "707003", "account_label": "Ventes Export hors UE", "credit": 500.0, "tva_rate": 0.0},
                ],
            )
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-MIX", d=date(2025, 4, 3), ref="FA-MIX", label="Facture multi-taux 20% + 5.5%",
                lines=[
                    {"account_num": "411000", "debit": 225.50},
                    {"account_num": "707200", "credit": 100.0, "tva_rate": 20.0},
                    {"account_num": "707550", "credit": 100.0, "tva_rate": 5.5},
                    {"account_num": "445710", "credit": 25.50},
                ],
            )
            _add_entry(
                db, co.id, fy.id,
                journal="AC", num="AC-ERR", d=date(2025, 4, 4), ref="FF-BAD", label="Achat taux 15% anormal",
                lines=[
                    {"account_num": "606000", "debit": 100.0},
                    {"account_num": "445660", "debit": 15.0},
                    {"account_num": "401000", "credit": 115.0},
                ],
            )
            db.commit()

            # 1. EDIFICAS DOM + Export + Arithmétique
            edi = EdificasBuilderService().build_tva_edi(db, co.id, fy.id, period_code="ANNUEL")
            pedi_dict = edi["zones_ca3"]
            assert pedi_dict["FM"] == 1000.0  # DOM 8.5% Base
            assert pedi_dict["GM"] == 85.0    # DOM 8.5% TVA
            assert pedi_dict["DB"] == 500.0   # Export / exonéré 0% (zone E2 unifiée)
            assert pedi_dict["GH"] == 85.0 + 25.50  # Total général TVA brute collectée
            assert edi["validation_report"]["is_valid"] is True
            assert edi["syntax_check"]["valid"] is True

            # 2. Forensique : DOM 8.5% et Mixte 20%+5.5% OK, seul 15% incohérent signalé
            anomalies = run_forensic_audit(db, co.id, fy.id)["anomalies"]
            tva_incoh = [a for a in anomalies if a["type"] == "TVA_INCOHERENTE"]
            assert len(tva_incoh) == 1
            assert tva_incoh[0]["ecriture_num"] == "AC-ERR"
        finally:
            db.close()


def test_tva_lock_role_guard_and_tolerance_alignment():
    with TestClient(app) as client:
        db = SessionLocal()
        try:
            co, fy = _create_company_and_fy(db, name="SAS Role & Tolerance", siren="380129866")
            _add_entry(
                db, co.id, fy.id,
                journal="VE", num="VE-TOL", d=date(2025, 8, 10), ref="FA-TOL", label="Vente écart 0.80 EUR",
                lines=[
                    {"account_num": "411000", "debit": 1200.80},
                    {"account_num": "706000", "credit": 1000.0, "tva_rate": 20.0},
                    {"account_num": "445710", "credit": 200.80, "tva_rate": 20.0},
                ],
            )
            db.commit()

            det = compute_detailed_tva_cadrage(db, co.id, fy.id)
            assert det["status_collectee"] == "OK"  # 0.80 < TVA_TOLERANCE_OK (1.0)
            val = EdiValidatorService().validate_tva(db, co.id, fy.id)
            cadrage_chk = next(c for c in val["checks"] if c["code"] == "TVA-CADRAGE-CA")
            assert cadrage_chk["ok"] is True
            anom = compute_company_anomalies(db, co.id, fy.id)
            assert not any(it["id"] == "TVA-ECART" for it in anom["items"])

            # Verrouillage + contrôle rôle déverrouillage
            r_lock = client.post(
                f"/api/companies/{co.id}/v3/revision/tva/lock-period",
                json={"fiscal_year_id": fy.id, "period_code": "M08", "exigibilite": "DEBITS"},
            )
            assert r_lock.status_code == 200
            lock_id = r_lock.json()["id"]

            r_forbid = client.delete(
                f"/api/companies/{co.id}/v3/revision/tva/lock-period/{lock_id}",
                headers={"X-ZL-Role": "COLLABORATEUR"},
            )
            assert r_forbid.status_code == 403

            r_ok = client.delete(
                f"/api/companies/{co.id}/v3/revision/tva/lock-period/{lock_id}",
                headers={"X-ZL-Role": "EXPERT_COMPTABLE"},
            )
            assert r_ok.status_code == 200
        finally:
            db.close()
