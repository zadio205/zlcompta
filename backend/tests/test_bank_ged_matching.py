import json
from datetime import date

import uuid

from app.database import Base, SessionLocal, engine
from app.models import BankTransaction, Company, FiscalYear, GedDocument
from app.services.banking import get_bank_reconciliation_state


def test_bank_debit_matches_supplier_invoice_from_ged_ocr():
    """Une sortie bancaire doit être rapprochée de la facture fournisseur GED de même montant TTC."""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        siren = str(uuid.uuid4().int)[:9]
        co = Company(name="Test Rappro GED", siren=siren, siret=siren + "00011")
        db.add(co)
        db.flush()
        fy = FiscalYear(company_id=co.id, label="Exercice 2025", start_date=date(2025, 1, 1), end_date=date(2025, 12, 31), millesime=2025)
        db.add(fy)
        db.flush()
        ged = GedDocument(
            company_id=co.id,
            fiscal_year_id=fy.id,
            filename="facture_orange.pdf",
            file_path="/tmp/facture_orange.pdf",
            ocr_summary=json.dumps({"amount_ttc": 123.45, "supplier_name": "Orange"}),
        )
        tx = BankTransaction(
            company_id=co.id,
            source_channel="CSV",
            external_id="T-GED-1",
            dedup_hash="t-ged-1",
            booking_date=date(2025, 3, 10),
            label="PRLV ORANGE",
            amount_cents=-12345,
        )
        db.add_all([ged, tx])
        db.commit()

        state = get_bank_reconciliation_state(db, co.id, fy.id)
        row = next(t for t in state["transactions"] if t["id"] == tx.id)
        assert row["invoice_match"] is not None
        assert row["invoice_match"]["kind"] == "FACTURE_FOURNISSEUR_GED"
        assert row["invoice_match"]["ged_id"] == ged.id
        assert "Orange" in row["invoice_match"]["label"]
    finally:
        db.close()
