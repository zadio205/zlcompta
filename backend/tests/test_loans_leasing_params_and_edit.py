"""Tests : paramétrage des comptes/journaux, édition complète, échéanciers et comptabilisation Emprunts & Crédit-Bail."""
from fastapi.testclient import TestClient

from app.main import app


def test_loan_and_leasing_custom_accounts_edit_booking_and_delete():
    with TestClient(app) as client:
        comp_res = client.post(
            "/api/companies",
            json={
                "name": "SAS Param Emprunt CB",
                "siren": "855667788",
                "siret": "85566778800011",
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

        # 1. Création d'un emprunt avec comptes personnalisés
        loan_create = client.post(
            f"/api/companies/{cid}/v3/loans",
            json={
                "name": "Prêt Machine CNC",
                "lender": "Société Générale",
                "principal": 12000.0,
                "annual_rate": 4.2,
                "duration_months": 24,
                "start_date": "2026-01-15",
                "monthly_insurance": 12.5,
                "account_loan": "164100",
                "account_interest": "661110",
                "account_insurance": "616200",
                "account_bank": "512100",
                "account_icne": "168841",
                "journal_code": "BQ",
                "icne_journal_code": "OD",
            },
        )
        assert loan_create.status_code == 200, loan_create.text
        loan_data = loan_create.json()
        loan_id = loan_data["id"]
        assert loan_data["account_loan"] == "164100"
        assert loan_data["account_interest"] == "661110"
        assert loan_data["account_insurance"] == "616200"
        assert loan_data["account_bank"] == "512100"
        assert loan_data["account_icne"] == "168841"
        assert loan_data["journal_code"] == "BQ"
        assert loan_data["icne_journal_code"] == "OD"

        # 2. Modification de l'emprunt via PUT (caractéristiques + comptes)
        loan_upd = client.put(
            f"/api/companies/{cid}/v3/loans/{loan_id}",
            json={
                "name": "Prêt Machine CNC Révisé",
                "principal": 15000.0,
                "annual_rate": 3.6,
                "account_loan": "164200",
                "account_interest": "661120",
                "account_bank": "512200",
            },
        )
        assert loan_upd.status_code == 200, loan_upd.text
        upd_data = loan_upd.json()
        assert upd_data["name"] == "Prêt Machine CNC Révisé"
        assert upd_data["principal"] == 15000.0
        assert upd_data["annual_rate"] == 3.6
        assert upd_data["account_loan"] == "164200"
        assert upd_data["account_interest"] == "661120"
        assert upd_data["account_bank"] == "512200"
        assert upd_data["account_icne"] == "168841"  # Inchangé

        # 3. Comptabilisation d'une échéance et d'une OD ICNE avec vérification des lignes
        inst_res = client.post(
            f"/api/companies/{cid}/v3/loans/{loan_id}/book-installment?fiscal_year_id={fy_id}&installment_num=1"
        )
        assert inst_res.status_code == 200, inst_res.text
        inst_num = inst_res.json()["ecriture_num"]

        icne_res = client.post(
            f"/api/companies/{cid}/v3/loans/{loan_id}/book-icne?fiscal_year_id={fy_id}"
        )
        assert icne_res.status_code == 200, icne_res.text
        icne_num = icne_res.json()["ecriture_num"]

        entries = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}").json()
        inst_entry = next(e for e in entries if e["ecriture_num"] == inst_num)
        inst_accs = {line["account_num"]: (line["debit"], line["credit"]) for line in inst_entry["lines"]}
        assert "164200" in inst_accs and inst_accs["164200"][0] > 0
        assert "661120" in inst_accs and inst_accs["661120"][0] > 0
        assert "616200" in inst_accs and abs(inst_accs["616200"][0] - 12.5) < 0.01
        assert "512200" in inst_accs and inst_accs["512200"][1] > 0

        icne_entry = next(e for e in entries if e["ecriture_num"] == icne_num)
        icne_accs = {line["account_num"]: (line["debit"], line["credit"]) for line in icne_entry["lines"]}
        assert "661120" in icne_accs and icne_accs["661120"][0] > 0
        assert "168841" in icne_accs and icne_accs["168841"][1] > 0

        # 4. Création d'un crédit-bail avec comptes personnalisés
        cb_create = client.post(
            f"/api/companies/{cid}/v3/leasings",
            json={
                "name": "Fourgon Électrique Kangoo",
                "lessor": "Renault Lease",
                "contract_type": "MOBILIER",
                "account_num": "612210",
                "account_tva": "445662",
                "account_counterparty": "401000",
                "account_deposit": "275100",
                "account_option_asset": "218200",
                "tva_rate": 20.0,
                "journal_code": "AC",
                "asset_original_value": 36000.0,
                "start_date": "2026-01-01",
                "duration_months": 36,
                "monthly_rent_ht": 500.0,
                "residual_purchase_option": 1500.0,
                "deposit_amount": 2000.0,
            },
        )
        assert cb_create.status_code == 200, cb_create.text
        cb_data = cb_create.json()
        cb_id = cb_data["id"]
        assert cb_data["account_num"] == "612210"
        assert cb_data["account_tva"] == "445662"
        assert cb_data["account_counterparty"] == "401000"
        assert cb_data["account_deposit"] == "275100"
        assert cb_data["account_option_asset"] == "218200"
        assert cb_data["tva_rate"] == 20.0
        assert cb_data["journal_code"] == "AC"
        assert len(cb_data["schedule"]) == 36

        # 5. Modification du crédit-bail via PUT
        cb_upd = client.put(
            f"/api/companies/{cid}/v3/leasings/{cb_id}?fiscal_year_id={fy_id}",
            json={
                "monthly_rent_ht": 600.0,
                "account_num": "612290",
                "account_counterparty": "512000",
                "tva_rate": 10.0,
            },
        )
        assert cb_upd.status_code == 200, cb_upd.text
        cb_upd_data = cb_upd.json()
        assert cb_upd_data["monthly_rent_ht"] == 600.0
        assert cb_upd_data["account_num"] == "612290"
        assert cb_upd_data["account_counterparty"] == "512000"
        assert cb_upd_data["tva_rate"] == 10.0
        assert cb_upd_data["schedule"][0]["rent_ht"] == 600.0
        assert cb_upd_data["schedule"][0]["tva_amount"] == 60.0
        assert cb_upd_data["schedule"][0]["rent_ttc"] == 660.0

        # 6. Comptabilisation d'un loyer CB avec vérification des lignes HT/TVA/TTC
        rent_res = client.post(
            f"/api/companies/{cid}/v3/leasings/{cb_id}/book-rent?fiscal_year_id={fy_id}&installment_num=1"
        )
        assert rent_res.status_code == 200, rent_res.text
        rdata = rent_res.json()
        assert rdata["rent_ht"] == 600.0
        assert rdata["tva_amount"] == 60.0
        assert rdata["rent_ttc"] == 660.0

        entries_after = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}").json()
        rent_entry = next(e for e in entries_after if e["ecriture_num"] == rdata["ecriture_num"])
        rent_accs = {line["account_num"]: (line["debit"], line["credit"]) for line in rent_entry["lines"]}
        assert rent_accs["612290"] == (600.0, 0.0)
        assert rent_accs["445662"] == (60.0, 0.0)
        assert rent_accs["512000"] == (0.0, 660.0)

        # 6b. Vérification des KPIs réels par contrat et du marquage booked
        loans_ov = client.get(f"/api/companies/{cid}/v3/loans?fiscal_year_id={fy_id}").json()
        ov_loan = next(x for x in loans_ov["loans"] if x["id"] == loan_id)
        assert ov_loan["booked_installments_count"] == 1
        assert ov_loan["schedule"][0]["booked"] is True
        assert ov_loan["schedule"][0]["booked_ecriture_num"] == inst_num
        assert ov_loan["schedule"][1]["booked"] is False
        assert ov_loan["crd_fin_exercice"] > 0
        # Le compte 164200 a été débité de la 1re échéance donc solde_comptable_compte < 0 et ecart_compte == crd_fin_exercice - solde_comptable_compte
        assert ov_loan["solde_comptable_compte"] < 0
        assert abs(ov_loan["ecart_compte"] - (ov_loan["crd_fin_exercice"] - ov_loan["solde_comptable_compte"])) < 0.01

        # Isolation stricte par contrat et par sous-compte (164100 vs 164200)
        loan_164100 = client.post(
            f"/api/companies/{cid}/v3/loans",
            json={
                "name": "Prêt Véhicule 164100",
                "lender": "BNP",
                "principal": 30000.0,
                "annual_rate": 4.0,
                "duration_months": 36,
                "start_date": "2026-01-01",
                "account_loan": "164100",
            },
        ).json()
        # Ajouter un autre prêt sur le même compte 164200 ne doit pas modifier crd_fin_exercice ni ecart_compte du premier prêt
        loan_164200_bis = client.post(
            f"/api/companies/{cid}/v3/loans",
            json={
                "name": "Prêt Trésorerie Bis 164200",
                "lender": "BNP",
                "principal": 20000.0,
                "annual_rate": 3.0,
                "duration_months": 24,
                "start_date": "2026-01-01",
                "account_loan": "164200",
            },
        ).json()
        loans_iso = client.get(f"/api/companies/{cid}/v3/loans?fiscal_year_id={fy_id}").json()
        ov_164200 = next(x for x in loans_iso["loans"] if x["id"] == loan_id)
        ov_164100 = next(x for x in loans_iso["loans"] if x["id"] == loan_164100["id"])
        assert ov_164200["solde_comptable_compte"] == ov_loan["solde_comptable_compte"]
        assert abs(ov_164200["ecart_compte"] - (ov_164200["crd_fin_exercice"] - ov_164200["solde_comptable_compte"])) < 0.01
        assert ov_164100["solde_comptable_compte"] == 0.0
        assert abs(ov_164100["ecart_compte"] - ov_164100["crd_fin_exercice"]) < 0.01
        assert client.delete(f"/api/companies/{cid}/v3/loans/{loan_164100['id']}").status_code == 200
        assert client.delete(f"/api/companies/{cid}/v3/loans/{loan_164200_bis['id']}").status_code == 200

        # Un emprunt démarrant l'année suivante (2027 > 2026) a crd_fin_exercice == 0.0 sur 2026
        future_loan = client.post(
            f"/api/companies/{cid}/v3/loans",
            json={
                "name": "Prêt Futur 2027",
                "lender": "LCL",
                "principal": 50000.0,
                "annual_rate": 3.5,
                "duration_months": 60,
                "start_date": "2027-02-01",
                "account_loan": "164300",
            },
        ).json()
        loans_ov_2 = client.get(f"/api/companies/{cid}/v3/loans?fiscal_year_id={fy_id}").json()
        ov_future = next(x for x in loans_ov_2["loans"] if x["id"] == future_loan["id"])
        assert ov_future["crd_fin_exercice"] == 0.0
        assert client.delete(f"/api/companies/{cid}/v3/loans/{future_loan['id']}").status_code == 200

        cb_ov = client.get(f"/api/companies/{cid}/v3/leasings?fiscal_year_id={fy_id}").json()
        ov_cb = next(x for x in cb_ov["contracts"] if x["id"] == cb_id)
        assert ov_cb["booked_rents_count"] == 1
        assert ov_cb["schedule"][0]["booked"] is True
        assert ov_cb["schedule"][0]["booked_ecriture_num"] == rdata["ecriture_num"]
        assert ov_cb["solde_comptable_compte"] == 600.0
        assert ov_cb["ecart_compte"] == round(ov_cb["rent_fy"] - ov_cb["solde_comptable_compte"], 2)

        # 7. Suppression et vérifications 404
        assert client.delete(f"/api/companies/{cid}/v3/loans/{loan_id}").status_code == 200
        assert client.delete(f"/api/companies/{cid}/v3/leasings/{cb_id}").status_code == 200
        assert client.put(f"/api/companies/{cid}/v3/loans/999999", json={"name": "X"}).status_code == 404
        assert client.delete(f"/api/companies/{cid}/v3/loans/999999").status_code == 404
        assert client.put(f"/api/companies/{cid}/v3/leasings/999999", json={"name": "X"}).status_code == 404
        assert client.post(
            f"/api/companies/{cid}/v3/leasings/999999/book-rent?fiscal_year_id={fy_id}&installment_num=1"
        ).status_code == 404
