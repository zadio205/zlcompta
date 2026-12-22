"""Outil generer_document de l'assistant IA : PDF, Excel et Word construits par ZLCompta, téléchargeables."""
import io

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Company
from app.services import ai_agent


def _dossier(db):
    co = db.query(Company).order_by(Company.id).first()
    fy = sorted(co.fiscal_years, key=lambda f: f.millesime)[-1]
    return co, fy


def test_generer_document_trois_formats_et_telechargement():
    with TestClient(app) as client:
        db = SessionLocal()
        try:
            co, fy = _dossier(db)
            signatures = {"pdf": b"%PDF", "xlsx": b"PK", "docx": b"PK"}
            for fmt, attendu_fmt in (("pdf", "pdf"), ("excel", "xlsx"), ("word", "docx"), ("xlsx", "xlsx")):
                actions: list = []
                res = ai_agent._execute_agent_tool(db, co, fy, "generer_document", {"document": "etats_synthese", "format": fmt}, actions)
                assert res.get("ok"), res
                assert res["format"] == attendu_fmt and res["fichier"].endswith("." + attendu_fmt)
                assert actions and actions[0]["type"] == "DOWNLOAD" and actions[0]["filename"] == res["fichier"]
                assert "/api/ai/documents" not in str(res)  # le lien n'est jamais donné au modèle
                r = client.get(actions[0]["url"])
                assert r.status_code == 200
                assert r.content.startswith(signatures[attendu_fmt])
                assert res["fichier"] in r.headers.get("content-disposition", "")

            # contenu Excel : vrais nombres, dont le résultat net calculé par ZLCompta
            from openpyxl import load_workbook

            from app.services.accounting import compute_financial_statements

            rn = round(compute_financial_statements(db, co.id, fy.id)["compte_de_resultat"]["resultat_net"], 2)
            actions = []
            ai_agent._execute_agent_tool(db, co, fy, "generer_document", {"document": "compte_resultat", "format": "xlsx"}, actions)
            wb = load_workbook(io.BytesIO(client.get(actions[0]["url"]).content))
            valeurs = {c.value for ws in wb for row in ws.iter_rows() for c in row}
            assert "RÉSULTAT NET DE L'EXERCICE" in valeurs and rn in valeurs
        finally:
            db.close()


def test_generer_document_refus_et_jeton_invalide():
    with TestClient(app) as client:
        db = SessionLocal()
        try:
            co, fy = _dossier(db)
            res = ai_agent._execute_agent_tool(db, co, fy, "generer_document", {"document": "plaquette_inventee", "format": "pdf"}, [])
            assert "inconnu" in res.get("error", "")
            res = ai_agent._execute_agent_tool(db, co, fy, "generer_document", {"document": "bilan", "format": "odt"}, [])
            assert "format inconnu" in res.get("error", "")
            res = ai_agent._execute_agent_tool(db, None, None, "generer_document", {"document": "bilan", "format": "pdf"}, [])
            assert "error" in res
        finally:
            db.close()
        assert client.get("/api/ai/documents/..%2F..%2Fzlcompta.db").status_code == 404
        assert client.get("/api/ai/documents/jeton-qui-n-existe-pas").status_code == 404


def test_tous_les_documents_se_generent():
    from app.services.documents_ia import DOCUMENTS, construire_document, rendre_docx, rendre_pdf, rendre_xlsx

    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _dossier(db)
            for d in DOCUMENTS:
                doc = construire_document(db, co, fy, d)
                assert doc["sections"]
                assert rendre_pdf(doc).startswith(b"%PDF")
                assert rendre_xlsx(doc).startswith(b"PK")
                assert rendre_docx(doc).startswith(b"PK")
        finally:
            db.close()


def test_reponse_sans_lien_de_document():
    actions = [{"type": "DOWNLOAD", "url": "/api/ai/documents/abcdefghijkl"}]
    texte = ai_agent._retirer_liens_documents(
        "Document **etats.docx** téléchargé : https://zlcompta.cloud/api/ai/documents/CKQ8prM_OL9LFfNE et [ici](/api/ai/documents/abcdefghijkl).", actions
    )
    assert "/api/ai/documents" not in texte and "zlcompta.cloud" not in texte and "téléchargé" not in texte
    assert "bouton" in texte
    texte = ai_agent._retirer_liens_documents("Fichier prêt : [note.docx](note.docx).", actions)
    assert texte.startswith("Fichier prêt : **note.docx**")
    assert ai_agent._retirer_liens_documents("Voir https://www.impots.gouv.fr", []) == "Voir https://www.impots.gouv.fr"


def test_note_synthese_commentaire_controle():
    from app.services.documents_ia import calculer_indicateurs, commentaire_automatique, construire_document, verifier_chiffres

    with TestClient(app):
        db = SessionLocal()
        try:
            co, fy = _dossier(db)
            ind = calculer_indicateurs(db, co, fy)
            assert [l["cle"] for l in ind["indicateurs"]][:3] == ["chiffre_affaires", "valeur_ajoutee", "ebe"]
            # le commentaire rédigé par ZLCompta passe son propre contrôle
            assert verifier_chiffres(commentaire_automatique(ind), ind) == []
            ca = ind["indicateurs"][0]["n"]
            juste = f"Le chiffre d'affaires atteint {ca:,.2f} €".replace(",", " ").replace(".", ",") + f" en {fy.millesime}."
            assert verifier_chiffres(juste, ind) == []
            assert set(verifier_chiffres("Le CA progresse de 18,7 % pour atteindre 1 234 567,89 €.", ind)) == {"18,7", "1 234 567,89"}
            # commentaire avec chiffre inventé : refus, aucun document
            try:
                construire_document(db, co, fy, "note_synthese", "Le résultat net atteint 987 654,32 €.")
                assert False, "commentaire inventé accepté"
            except ValueError as exc:
                assert "987 654,32" in str(exc)
            doc = construire_document(db, co, fy, "note_synthese", juste)
            assert doc["paragraphes"][0] == juste and "contrôlé" in doc["paragraphes"][-1]
            doc = construire_document(db, co, fy, "note_synthese")
            assert "automatiquement" in doc["paragraphes"][-1]
            # par l'agent : le refus remonte en erreur, sans bouton de téléchargement
            actions: list = []
            res = ai_agent._execute_agent_tool(
                db, co, fy, "generer_document", {"document": "note_synthese", "format": "docx", "commentaires": "Marge de 77,77 %."}, actions
            )
            assert "refusé" in res.get("error", "") and not actions
            assert ai_agent._execute_agent_tool(db, co, fy, "get_indicateurs_gestion", {}, [])["indicateurs"]
        finally:
            db.close()
