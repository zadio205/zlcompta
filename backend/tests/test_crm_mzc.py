"""Tests complets du module CRM Cabinet (portage MZC-Expert) dans ZLCompta."""
from fastapi.testclient import TestClient

from app.main import app


def test_crm_mzc_full_workflow():
    with TestClient(app) as client:
        companies = client.get("/api/companies").json()
        assert len(companies) >= 1
        c1 = companies[0]
        fy = next(f for f in c1["fiscal_years"] if f["millesime"] == 2025)

        # 1. Dashboard CRM Direction
        dash = client.get(f"/api/companies/{c1['id']}/crm/dashboard?fiscal_year_id={fy['id']}")
        assert dash.status_code == 200
        ddata = dash.json()
        assert ddata["indicateurs"]["prospects_actifs"] >= 4
        assert ddata["indicateurs"]["opportunites"] >= 4
        assert len(ddata["par_mois"]) == 12
        assert len(ddata["par_collaborateur"]) >= 3

        # 2. Création prospect + détection doublon + conversion en client
        cr_p = client.post(
            f"/api/companies/{c1['id']}/crm/prospects",
            json={
                "raison_sociale": "SAS Helios Énergie",
                "siren": "899112233",
                "forme_juridique": "SAS",
                "ville": "Bordeaux",
                "origine": "recommandation",
                "qualification": "chaud",
                "contact_nom": "Paul Martin",
                "contact_email": "p.martin@helios.fr",
            },
        )
        assert cr_p.status_code == 200
        pid = cr_p.json()["id"]

        # Import CSV avec 1 nouveau + 1 doublon (SIREN 899112233)
        csv_bytes = (
            "Raison sociale;SIREN;Ville;Contact;Origine\n"
            "SAS Helios Duplicate;899112233;Bordeaux;Paul;recommandation\n"
            "SARL Atelier Nord;877665544;Lille;Claire;site_web\n"
        ).encode("utf-8")
        imp = client.post(
            f"/api/companies/{c1['id']}/crm/prospects/import",
            files={"file": ("prospects.csv", csv_bytes, "text/csv")},
        )
        assert imp.status_code == 200
        assert imp.json()["imported"] == 1
        assert imp.json()["skipped_duplicates"] == 1

        # 3. Pipeline Kanban : créer opportunité + déplacer vers étape gagnée (déclenche automatisation tâche)
        pipe = client.get(f"/api/companies/{c1['id']}/crm/pipeline").json()
        assert len(pipe["stages"]) >= 6
        st_prosp = pipe["stages"][0]
        st_win = next(s for s in pipe["stages"] if s["nature"] == "gagnee")

        cr_o = client.post(
            f"/api/companies/{c1['id']}/crm/opportunities",
            json={
                "prospect_id": pid,
                "stage_id": st_prosp["id"],
                "titre": "Mission complète Helios",
                "montant_ht": 9600.0,
                "probabilite": 20,
            },
        )
        assert cr_o.status_code == 200
        oid = cr_o.json()["id"]

        mv = client.post(f"/api/companies/{c1['id']}/crm/opportunities/{oid}/move", json={"stage_id": st_win["id"]})
        assert mv.status_code == 200
        assert mv.json()["stage_nature"] == "gagnee"

        # 4. Proposition commerciale + PDF ReportLab + Décision acceptée + Conversion facture
        cr_pr = client.post(
            f"/api/companies/{c1['id']}/crm/propositions",
            json={
                "prospect_id": pid,
                "opportunity_id": oid,
                "titre": "Proposition Annuelle Helios",
                "date_proposition": "2026-12-07",
                "validite": "2027-01-07",
                "lignes": [
                    {"type": "tenue", "libelle": "Tenue comptable", "honoraires": 6000.0},
                    {"type": "fiscal", "libelle": "Liasse fiscale IS", "honoraires": 3600.0},
                ],
                "periodicite": "mensuelle",
                "taux_horaire": 160.0,
                "statut": "envoyee",
            },
        )
        assert cr_pr.status_code == 200
        pr_id = cr_pr.json()["id"]
        assert cr_pr.json()["total_ht"] == 9600.0

        pdf = client.get(f"/api/companies/{c1['id']}/crm/propositions/{pr_id}/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")

        dec = client.post(
            f"/api/companies/{c1['id']}/crm/propositions/{pr_id}/decide",
            json={"accepted": True},
        )
        assert dec.status_code == 200 and dec.json()["statut"] == "acceptee"

        # Conversion prospect en client (ThirdParty)
        conv = client.post(f"/api/companies/{c1['id']}/crm/prospects/{pid}/convert", json={})
        assert conv.status_code == 200
        assert conv.json()["created"] is True
        tp_id = conv.json()["third_party_id"]

        # 5. Activités, tâches, réclamations
        act = client.post(
            f"/api/companies/{c1['id']}/crm/activities",
            json={"third_party_id": tp_id, "type_activite": "appel", "sens": "sortant", "objet": "Appel bienvenue"},
        )
        assert act.status_code == 200
        rec = client.post(
            f"/api/companies/{c1['id']}/crm/reclamations",
            json={"third_party_id": tp_id, "objet": "Question facture initiale", "gravite": "faible"},
        )
        assert rec.status_code == 200

        # 6. Automatisations : valider une exécution en attente
        autos = client.get(f"/api/companies/{c1['id']}/crm/automations").json()
        assert len(autos["rules"]) >= 3
        pending = [x for x in autos["executions"] if x["statut"] == "a_valider"]
        assert len(pending) >= 1
        val_res = client.post(
            f"/api/companies/{c1['id']}/crm/automations/executions/{pending[0]['id']}/decide",
            json={"accepted": True, "objet": "Relance validée", "texte": "Bonjour, relance validée."},
        )
        assert val_res.status_code == 200 and val_res.json()["statut"] == "executee"

        # 7. Assistant Risques Clients
        risks = client.get(f"/api/companies/{c1['id']}/crm/assistant/risks?fiscal_year_id={fy['id']}").json()
        assert len(risks["clients_a_risque"]) >= 1
