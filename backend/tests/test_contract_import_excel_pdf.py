"""Tests : import Excel (.xlsx) & PDF natif de contrats et tableaux d'amortissement (Emprunts & Crédit-Bail)."""
import io

import openpyxl
from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.main import app


def _make_loan_excel_with_deferred_amortization() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Nom du contrat", "Prêt Innovation Différé"])
    ws.append(["Banque", "Bpifrance"])
    ws.append(["Capital emprunté", 10000.0])
    ws.append(["Taux annuel (%)", 3.6])
    ws.append(["Durée (mois)", 4])
    ws.append(["Date 1re échéance", "2026-01-22"])
    ws.append([])
    ws.append(["N°", "Date", "Capital", "Intérêts", "Assurance", "Total", "Capital Restant Dû"])
    # Mois 1 et 2 en différé d'amortissement (capital = 0)
    ws.append([1, "22/01/2026", 0.0, 30.0, 10.0, 40.0, 10000.0])
    ws.append([2, "22/02/2026", 0.0, 30.0, 10.0, 40.0, 10000.0])
    ws.append([3, "22/03/2026", 5000.0, 30.0, 10.0, 5040.0, 5000.0])
    ws.append([4, "22/04/2026", 5000.0, 15.0, 10.0, 5025.0, 0.0])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_loan_pdf_bytes() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    lines = [
        "CONTRAT DE PRET PROFESSIONNEL",
        "Banque : Crédit Agricole",
        "Objet : Prêt Matériel Atelier",
        "Capital emprunté : 6 000,00 €",
        "Taux nominal : 4,0 %",
        "Durée : 3 mois",
        "Assurance mensuelle : 5,00 €",
        "",
        "N°   Date        Capital    Intérêts   Assurance   Total      CRD",
        "1    15/01/2026  2000,00    20,00      5,00        2025,00    4000,00",
        "2    15/02/2026  2000,00    13,33      5,00        2018,33    2000,00",
        "3    15/03/2026  2000,00    6,67       5,00        2011,67    0,00",
    ]
    y = 780
    for ln in lines:
        c.drawString(40, y, ln)
        y -= 20
    c.save()
    return buf.getvalue()


def _make_leasing_excel_with_major_first_rent() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Bien financé", "Fourgon Utilitaire Master"])
    ws.append(["Bailleur", "ALD Automotive"])
    ws.append(["Type", "MOBILIER"])
    ws.append(["Valeur d'origine", 28000.0])
    ws.append(["Option d'achat", 400.0])
    ws.append(["Dépôt de garantie", 1000.0])
    ws.append(["Taux TVA (%)", 20.0])
    ws.append([])
    ws.append(["N°", "Date", "Loyer HT", "TVA", "Loyer TTC"])
    # 1er loyer majoré à 3000 € en Janvier 2026, puis 500 €/mois sur 14 mois (donc 3 mois en 2027)
    ws.append([1, "05/01/2026", 3000.0, 600.0, 3600.0])
    for i in range(2, 16):
        yr = 2026 if i <= 12 else 2027
        mo = i if i <= 12 else i - 12
        ws.append([i, f"05/{mo:02d}/{yr}", 500.0, 100.0, 600.0])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_leasing_pdf_bytes() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    lines = [
        "CONTRAT DE CREDIT-BAIL MOBILIER",
        "Bailleur : BNP Paribas Lease Group",
        "Bien financé : Pont élévateur industriel",
        "Valeur d'origine : 18 000,00 €",
        "Option d'achat : 180,00 €",
        "Taux TVA : 20 %",
        "",
        "N°   Date         Loyer HT   TVA      Loyer TTC",
        "1    10/01/2026   1200,00    240,00   1440,00",
        "2    10/02/2026   400,00     80,00    480,00",
        "3    10/03/2026   400,00     80,00    480,00",
    ]
    y = 780
    for ln in lines:
        c.drawString(40, y, ln)
        y -= 20
    c.save()
    return buf.getvalue()


def test_import_loan_and_leasing_from_excel_and_pdf():
    with TestClient(app) as client:
        comp_res = client.post(
            "/api/companies",
            json={
                "name": "SAS Import Contrats",
                "siren": "866778899",
                "siret": "86677889900015",
                "legal_form": "SAS",
                "tax_regime": "REEL_NORMAL",
                "tax_system": "IS",
                "tva_regime": "CA3_MENSUEL",
                "initial_millesime": 2026,
            },
        )
        assert comp_res.status_code == 200, comp_res.text
        cid = comp_res.json()["id"]
        fy_id = comp_res.json()["fiscal_years"][0]["id"]

        # 1. Téléchargement des modèles Excel
        tpl_loan = client.get(f"/api/companies/{cid}/v3/loans/import-template")
        assert tpl_loan.status_code == 200
        wb1 = openpyxl.load_workbook(io.BytesIO(tpl_loan.content), read_only=True)
        assert len(wb1.worksheets) >= 1
        wb1.close()

        tpl_cb = client.get(f"/api/companies/{cid}/v3/leasings/import-template")
        assert tpl_cb.status_code == 200
        wb2 = openpyxl.load_workbook(io.BytesIO(tpl_cb.content), read_only=True)
        assert len(wb2.worksheets) >= 1
        wb2.close()

        # 2. Import Excel emprunt avec différé d'amortissement
        xlsx_loan = _make_loan_excel_with_deferred_amortization()
        parse_l_xlsx = client.post(
            f"/api/companies/{cid}/v3/loans/parse-file",
            data={"fiscal_year_id": str(fy_id)},
            files={"file": ("tableau-differe.xlsx", xlsx_loan, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert parse_l_xlsx.status_code == 200, parse_l_xlsx.text
        pl = parse_l_xlsx.json()
        assert pl["source_format"] == "EXCEL"
        assert pl["schedule_detected"] is True
        assert pl["rows_count"] == 4
        assert pl["contract"]["lender"] == "Bpifrance"
        assert pl["contract"]["principal"] == 10000.0
        assert pl["contract"]["annual_rate"] == 3.6
        assert pl["schedule_rows"][0]["principal_part"] == 0.0
        assert pl["schedule_rows"][0]["due_date"] == "2026-01-22"

        # Création de l'emprunt avec son échéancier exact importé
        created_loan = client.post(
            f"/api/companies/{cid}/v3/loans",
            json={**pl["contract"], "custom_schedule": pl["schedule_rows"]},
        )
        assert created_loan.status_code == 200, created_loan.text
        ld = created_loan.json()
        assert ld["schedule_source"] == "IMPORTED"
        assert ld["schedule"][0]["principal_part"] == 0.0
        assert ld["schedule"][0]["interest_part"] == 30.0
        assert ld["schedule"][2]["principal_part"] == 5000.0

        # Comptabilisation échéance #1 -> utilise la date exacte importée (2026-01-22)
        bk1 = client.post(
            f"/api/companies/{cid}/v3/loans/{ld['id']}/book-installment?fiscal_year_id={fy_id}&installment_num=1"
        )
        assert bk1.status_code == 200, bk1.text
        entries = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}").json()
        e1 = next(e for e in entries if e["ecriture_num"] == bk1.json()["ecriture_num"])
        assert e1["ecriture_date"] == "2026-01-22"

        # 3. Recalcul théorique via clear_custom_schedule=True
        reset_l = client.put(
            f"/api/companies/{cid}/v3/loans/{ld['id']}",
            json={"clear_custom_schedule": True},
        )
        assert reset_l.status_code == 200
        assert reset_l.json()["schedule_source"] == "CALCULATED"
        assert reset_l.json()["schedule"][0]["principal_part"] > 0

        # 4. Import PDF natif d'un tableau d'amortissement d'emprunt
        pdf_loan = _make_loan_pdf_bytes()
        parse_l_pdf = client.post(
            f"/api/companies/{cid}/v3/loans/parse-file",
            data={"fiscal_year_id": str(fy_id)},
            files={"file": ("pret-ca.pdf", pdf_loan, "application/pdf")},
        )
        assert parse_l_pdf.status_code == 200, parse_l_pdf.text
        pl_pdf = parse_l_pdf.json()
        assert "PDF" in pl_pdf["source_format"]
        assert pl_pdf["schedule_detected"] is True
        assert pl_pdf["rows_count"] == 3
        assert pl_pdf["contract"]["lender"] == "Crédit Agricole"
        assert pl_pdf["contract"]["principal"] == 6000.0
        assert pl_pdf["contract"]["annual_rate"] == 4.0
        assert pl_pdf["schedule_rows"][0]["principal_part"] == 2000.0
        assert pl_pdf["schedule_rows"][0]["interest_part"] == 20.0
        assert pl_pdf["schedule_rows"][0]["insurance_part"] == 5.0
        assert pl_pdf["schedule_rows"][0]["remaining_capital"] == 4000.0

        # 5. Import Excel crédit-bail avec 1er loyer majoré (3000 € + 11 * 500 € en 2026, 3 * 500 € en 2027)
        xlsx_cb = _make_leasing_excel_with_major_first_rent()
        parse_cb_xlsx = client.post(
            f"/api/companies/{cid}/v3/leasings/parse-file",
            data={"fiscal_year_id": str(fy_id)},
            files={"file": ("cb-ald.xlsx", xlsx_cb, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert parse_cb_xlsx.status_code == 200, parse_cb_xlsx.text
        pcb = parse_cb_xlsx.json()
        assert pcb["source_format"] == "EXCEL"
        assert pcb["rows_count"] == 15
        assert pcb["contract"]["lessor"] == "ALD Automotive"
        assert pcb["schedule_rows"][0]["rent_ht"] == 3000.0

        created_cb = client.post(
            f"/api/companies/{cid}/v3/leasings",
            json={**pcb["contract"], "custom_schedule": pcb["schedule_rows"]},
        )
        assert created_cb.status_code == 200, created_cb.text
        cbd = created_cb.json()
        assert cbd["schedule_source"] == "IMPORTED"
        # En 2026 : 3000 + 11*500 = 8500 € ; Restant en 2027 (≤ 1 an) : 3*500 = 1500 € ; Option : 400 € => 1900 € hors-bilan
        assert cbd["rent_fy"] == 8500.0
        assert cbd["remaining_lt_1y"] == 1500.0
        assert cbd["total_off_balance_commitment"] == 1900.0

        # Recalcul théorique CB via clear_custom_schedule=True
        reset_cb = client.put(
            f"/api/companies/{cid}/v3/leasings/{cbd['id']}?fiscal_year_id={fy_id}",
            json={"clear_custom_schedule": True},
        )
        assert reset_cb.status_code == 200
        assert reset_cb.json()["schedule_source"] == "CALCULATED"

        # 6. Import PDF natif crédit-bail
        pdf_cb = _make_leasing_pdf_bytes()
        parse_cb_pdf = client.post(
            f"/api/companies/{cid}/v3/leasings/parse-file",
            data={"fiscal_year_id": str(fy_id)},
            files={"file": ("cb-bnp.pdf", pdf_cb, "application/pdf")},
        )
        assert parse_cb_pdf.status_code == 200, parse_cb_pdf.text
        pcb_pdf = parse_cb_pdf.json()
        assert "PDF" in pcb_pdf["source_format"]
        assert pcb_pdf["rows_count"] == 3
        assert pcb_pdf["contract"]["lessor"] == "BNP Paribas Lease Group"
        assert pcb_pdf["contract"]["asset_original_value"] == 18000.0
        assert pcb_pdf["schedule_rows"][0]["rent_ht"] == 1200.0
        assert pcb_pdf["schedule_rows"][0]["tva_amount"] == 240.0
        assert pcb_pdf["schedule_rows"][0]["rent_ttc"] == 1440.0
