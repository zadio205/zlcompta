"""Les quatorze missions du catalogue : la demande est reconnue, l'étude ne modifie rien, la validation est contrôlée."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import (
    AccountRevisionState, AuditChainBlock, Company, CrmTask, EntryLine, FiscalYear, FixedAsset, GedDocument, JournalEntry,
)
from app.services import missions
from app.services.accounting import validate_all_open_entries
from app.services.loans_analytics import get_loans_overview
from app.services.missions import catalogue
from tests.helpers import balances, new_company, post_entry
from tests.test_missions import carte, demander, dossier, ecrire, valider  # noqa: F401  (dossier est une fixture)

client = TestClient(app)


def piece(dossier, fichier, tiers, numero, quand, ht, tva=None, ttc=None, **ocr):
    """Pièce déjà lue par l'OCR, en attente dans la GED."""
    tva = round(ht * 0.2, 2) if tva is None else tva
    contenu = {"supplier_name": tiers, "invoice_number": numero, "issue_date": quand, "amount_ht": ht, "amount_tva": tva,
               "amount_ttc": round(ht + tva, 2) if ttc is None else ttc, "tva_rate": 20.0 if tva else 0.0, **ocr}
    with SessionLocal() as db:
        d = GedDocument(company_id=dossier[0], fiscal_year_id=dossier[1], filename=fichier, category="ACHATS", status="A_TRAITER",
                        file_path=f"/tmp/{fichier}", ocr_summary=json.dumps(contenu))
        db.add(d)
        db.commit()
        return d.id


def par_tiers(rep, mot):
    return next(g for g in carte(rep)["groupes"] if mot.lower() in f"{g['tiers']} {g['motif']}".lower())


def signale(rep, mot):
    return [s for s in carte(rep)["signalements"] if mot.lower() in f"{s['titre']} {s['detail']}".lower()]


def controle(rep, mot):
    return next(c for c in carte(rep)["controles"] if mot.lower() in c["titre"].lower())


def etat_revision(dossier, compte):
    with SessionLocal() as db:
        return db.query(AccountRevisionState).filter_by(company_id=dossier[0], fiscal_year_id=dossier[1], account_num=compte).first()


def empreinte(cid):
    """Tout ce qu'une étude pourrait modifier."""
    with SessionLocal() as db:
        return (
            [(e.id, e.status, [(l.account_num, l.debit, l.credit, l.ecriture_let, l.is_pointed) for l in e.lines]) for e in db.query(JournalEntry).filter_by(company_id=cid)],
            [(d.id, d.status, d.linked_entry_id) for d in db.query(GedDocument).filter_by(company_id=cid)],
            db.query(FixedAsset).filter_by(company_id=cid).count(), db.query(CrmTask).filter_by(company_id=cid).count(),
            [(s.account_num, s.note, s.client_question) for s in db.query(AccountRevisionState).filter_by(company_id=cid)],
        )


# --- Reconnaître la demande -------------------------------------------------

@pytest.mark.parametrize("message, attendu", [
    ("Vide le 471", "SUSPENS"), ("Traite les suspens", "SUSPENS"), ("Solde les comptes d'attente", "SUSPENS"), ("À quoi correspond cette opération en attente ?", "SUSPENS"),
    ("Quelles pièces manquent ?", "PIECES"), ("Liste les pièces manquantes", "PIECES"), ("Relance le client pour ses factures", "PIECES"), ("Il manque des justificatifs ?", "PIECES"),
    ("Saisis les factures en attente", "SAISIE"), ("Comptabilise ces achats", "SAISIE"), ("Traite les pièces à saisir", "SAISIE"),
    ("Qui me doit de l'argent ?", "RELANCES"), ("Balance âgée", "RELANCES"), ("Prépare les relances", "RELANCES"), ("Impayés", "RELANCES"), ("Quels clients relancer ?", "RELANCES"),
    ("Contrôle la TVA", "TVA"), ("Prépare la CA3", "TVA"), ("Vérifie la TVA du 2e trimestre", "TVA"),
    ("Révise les achats", "REVISION"), ("Fais la révision du dossier", "REVISION"), ("Contrôle le compte 606", "REVISION"), ("Révise les immobilisations", "REVISION"),
    ("Passe les CCA", "INVENTAIRE"), ("Cut-off", "INVENTAIRE"), ("Prépare les écritures d'inventaire", "INVENTAIRE"), ("Calcule les FNP", "INVENTAIRE"),
    ("Le dossier est-il prêt à clôturer ?", "CLOTURE"), ("Contrôle avant clôture", "CLOTURE"), ("Check bilan", "CLOTURE"), ("Puis-je clôturer ?", "CLOTURE"),
    ("Passe les amortissements", "IMMOBILISATIONS"), ("Contrôle les immos", "IMMOBILISATIONS"), ("Crée la fiche de ce bien", "IMMOBILISATIONS"),
    ("Contrôle les emprunts", "EMPRUNTS"), ("Passe les ICNE", "EMPRUNTS"), ("Justifie le 164", "EMPRUNTS"), ("Contrôle le compte 164", "EMPRUNTS"),
    ("Contrôle le crédit-bail", "CREDIT_BAIL"), ("Loyers de leasing", "CREDIT_BAIL"), ("Engagements de crédit-bail", "CREDIT_BAIL"),
    ("Contrôle la liasse", "LIASSE"), ("Prépare la 2065", "LIASSE"), ("Calcule le résultat fiscal", "LIASSE"),
    ("Contrôle le FEC", "FEC"), ("Le FEC est-il conforme ?", "FEC"), ("Prépare le FEC pour le contrôle fiscal", "FEC"),
    ("Revue du pipeline", "CRM"), ("Qui dois-je relancer ?", "CRM"), ("Prépare mon point commercial", "CRM"),
    ("Contrôle le compte 471", "SUSPENS"),
])
def test_la_demande_lance_la_bonne_mission(message, attendu):
    assert (missions.reconnaitre(message) or {}).get("type") == f"MISSION_{attendu}"


@pytest.mark.parametrize("message", [
    "Fais le cadrage TVA CA3 de l'exercice",
    "Analyse mon cadrage TVA (collectée, déductible, écart et solde CA3 à décaisser).",
    "Audit les anomalies bloquantes du dossier",
    "Prépare la révision complète du dossier (lettrage, amortissements, cut-off, créances douteuses, TVA, 471 et banque) en simulation.",
    "Lance le pré-contrôle complet avant bilan et liasse fiscale et génère le Dossier de Révision PDF.",
    "Liste les points en suspens du dossier, rédige un brouillon d'email pour le client et prépare le PDF récapitulatif.",
    "Simule la saisie en lot de toutes les factures en attente dans la GED sans rien enregistrer.",
    "Comment passer les CCA ?", "Pourquoi la TVA ne tombe pas juste ?", "Explique-moi le crédit-bail", "C'est quoi le FEC ?", "Quel est le solde du 471 ?",
    "Saisis une facture Orange de 120 € TTC", "Calcule la TVA sur 1 200 €", "Calcule l'amortissement d'un véhicule de 20 000 euros sur 5 ans",
    "Ne passe pas les amortissements", "Passe les amortissements puis les CCA", "Contrôle la TVA et les emprunts", "Contrôle la TVA et donne-moi le résultat",
    "Exporte la balance âgée en Excel", "Prépare les relances fournisseurs", "Clôture l'exercice", "Exporte le FEC", "Merci", "Donne-moi le chiffre d'affaires",
])
def test_les_autres_demandes_vont_au_modele(message):
    assert missions.reconnaitre(message) is None


def test_parametres_lus_dans_la_demande():
    assert missions.reconnaitre("Vérifie la TVA du 2e trimestre")["periode"] == "T2"
    assert missions.reconnaitre("Contrôle la TVA de mars")["periode"] == "M03"
    assert missions.reconnaitre("Contrôle la TVA")["periode"] == ""
    assert missions.reconnaitre("Révise le cycle C")["cycle"] == "C"
    assert missions.reconnaitre("Révise les ventes")["cycle"] == "B"
    d = missions.reconnaitre("Contrôle le compte 606")
    assert (d["comptes"], d["cycle"]) == (["606"], "")
    assert missions.reconnaitre("Fais la révision du dossier")["cycle"] == ""


# --- Garanties communes -----------------------------------------------------

def test_les_etudes_ne_modifient_rien_et_marchent_sur_un_dossier_vide(dossier):
    avant = empreinte(dossier[0])
    with SessionLocal() as db:
        co, fy = db.get(Company, dossier[0]), db.get(FiscalYear, dossier[1])
        for t in catalogue.CATALOGUE:
            res = missions.lancer(db, co, fy, {"type": t})
            assert res["statut"] == "RIEN_A_VALIDER" and res["texte"], t
            json.dumps(res)
    assert empreinte(dossier[0]) == avant


def test_exercice_cloture_etude_possible_sans_proposition(dossier):
    ecrire(dossier, "2025-05-01", "471000", 60, piece="X", libelle="PRLV INCONNU", contre="512000")
    with SessionLocal() as db:
        db.get(FiscalYear, dossier[1]).is_closed = True
        db.commit()
    rep = demander(dossier, "Vide le 471")
    assert carte(rep)["proposal_id"] is None and carte(rep)["groupes"] == [] and signale(rep, "clôturé")
    assert missions.RIEN_ENREGISTRE not in rep["reply"]


def test_une_proposition_perimee_n_est_pas_appliquee(dossier):
    ecrire(dossier, "2025-04-01", "401000", -120, "EDF", "F42", contre="606100")
    ligne = ecrire(dossier, "2025-05-01", "471000", 120, piece="B1", libelle="PRLV EDF F42", contre="512000")
    rep = demander(dossier, "Vide le 471")
    with SessionLocal() as db:  # la ligne a été lettrée à la main entre-temps
        db.get(EntryLine, ligne).ecriture_let = "ZZ"
        db.commit()
    res = valider(rep)
    assert res.status_code == 200, res.text
    bilan = res.json()["result"]
    assert bilan["groupes_appliques"] == 0 and missions.PERIME in bilan["refus"][0]


def test_le_modele_ne_peut_pas_contredire_le_verdict():
    res = {"mission": "MISSION_CLOTURE", "statut": "RIEN_A_VALIDER", "titre": "t", "verdict": "Pas prêt à clôturer : 2 point(s) bloquant(s).", "favorable": False, "texte": "2"}
    assert not missions.explication_fiable("Votre dossier est prêt pour la clôture, félicitations.", res)
    assert missions.explication_fiable("Le dossier n'est pas prêt : il reste 2 points bloquants à traiter.", res)
    assert missions.explication_fiable("Votre dossier est prêt pour la clôture, félicitations.", res | {"favorable": True})
    assert missions.texte_final(res, "Commencez par les brouillards.").startswith("**Pas prêt")


# --- Missions qui proposent -------------------------------------------------

def test_suspens_impute_la_facture_citee_et_questionne_le_reste(dossier):
    cid, fid = dossier
    ecrire(dossier, "2025-04-01", "401000", -120, "EDF", "F42", contre="606100")
    edf = ecrire(dossier, "2025-05-01", "471000", 120, piece="B1", libelle="PRLV EDF F42", contre="512000")
    mystere = ecrire(dossier, "2025-05-03", "471000", 75.5, piece="B2", libelle="CB ZORGLUB", contre="512000")
    rep = demander(dossier, "Vide le 471")
    sure, question = carte(rep)["groupes"]
    assert (sure["categorie"], sure["compte"], sure["montant"]) == ("CERTAIN", "401000", 120)
    assert question["categorie"] == "A_CONFIRMER" and [l["ligne_id"] for l in question["lignes"]] == [mystere]
    assert "ZORGLUB" in carte(rep)["messages"][0]["texte"]
    assert "195,50 €" in rep["reply"]
    bilan = valider(rep, [sure["key"], question["key"]]).json()["result"]
    assert bilan["groupes_appliques"] == 2 and bilan["controle_ok"] and "195,50 € avant, 75,50 € après" in bilan["compte_rendu"]
    soldes = balances(client, cid, fid)
    assert soldes["471000"] == 75.5 and soldes.get("401000", 0) == 0
    with SessionLocal() as db:
        assert db.get(EntryLine, edf).ecriture_let
        assert db.query(JournalEntry).filter_by(company_id=cid, source="MISSION_IA").one().status == "OUVERTE"
        assert db.query(AuditChainBlock).filter_by(company_id=cid, event_type="MISSION_SUSPENS").count() == 1
    assert "ZORGLUB" in etat_revision(dossier, "471000").client_question
    assert not carte(demander(dossier, "Vide le 471"))["groupes"], "la question déjà posée n'est pas reposée"


def achat(dossier, quand, tiers, ref, ht, compte="606400"):
    return post_entry(client, *dossier, quand, [(compte, ht), ("445660", round(ht * 0.2, 2)), ("401000", -round(ht * 1.2, 2), tiers)], piece_ref=ref, label=f"Achat {tiers} {ref}", journal_code="AC")


def test_pieces_rattache_celle_de_la_ged_et_demande_les_autres(dossier):
    bureau = achat(dossier, "2025-03-10", "BUREAU VALLEE", "BV-778", 100)
    achat(dossier, "2025-03-12", "METRO", "MT-12", 200)
    doc = piece(dossier, "bv.pdf", "BUREAU VALLEE", "BV-778", "2025-03-10", 100)
    rep = demander(dossier, "Quelles pièces manquent ?")
    assert par_tiers(rep, "BUREAU")["categorie"] == "CERTAIN"
    (message,) = carte(rep)["messages"]
    assert "METRO" in message["texte"] and "BUREAU" not in message["texte"]
    assert valider(rep).json()["result"]["groupes_appliques"] == 1
    with SessionLocal() as db:
        assert db.get(GedDocument, doc).linked_entry_id == bureau["id"]


def test_saisie_en_brouillard_ecarte_les_doublons(dossier):
    cid, fid = dossier
    achat(dossier, "2025-02-01", "ORANGE", "OR-1", 50, "626000")
    piece(dossier, "or1.pdf", "ORANGE", "OR-1", "2025-02-01", 50)  # déjà saisie
    piece(dossier, "or2.pdf", "ORANGE", "OR-2", "2025-03-01", 50)
    piece(dossier, "faux.pdf", "METRO", "M-9", "2025-03-05", 100, 20, 999)
    rep = demander(dossier, "Saisis les factures en attente")
    (seule,) = carte(rep)["groupes"]
    assert (seule["categorie"], seule["compte"]) == ("CERTAIN", "626000") and signale(rep, "déjà saisie") and signale(rep, "faux.pdf")
    bilan = valider(rep).json()["result"]
    assert bilan["groupes_appliques"] == 1 and bilan["controle_ok"]
    soldes = balances(client, cid, fid)
    assert (soldes["626000"], soldes["445660"], soldes["401000"]) == (100, 20, -120)


def test_relances_ecarte_les_reglements_non_lettres(dossier):
    ecrire(dossier, "2025-01-10", "411000", 240, "DURAND SARL", "FA-1", contre="706000")
    ecrire(dossier, "2025-01-10", "411000", 300, "MARTIN", "FA-2", contre="706000")
    ecrire(dossier, "2025-02-10", "411000", -100, "MARTIN", "VIR", contre="512000")
    rep = demander(dossier, "Qui me doit de l'argent ?")
    (g,) = carte(rep)["groupes"]
    assert (g["tiers"], g["montant"]) == ("DURAND SARL", 240) and signale(rep, "non lettré")
    (m,) = carte(rep)["messages"]
    assert "240,00 €" in m["texte"]
    assert valider(rep).json()["result"]["controle_ok"]
    assert "240,00 €" in etat_revision(dossier, "411000:DURAND SARL").note


def test_inventaire_prorata_et_extourne(dossier):
    cid, fid = dossier
    post_entry(client, cid, fid, "2025-10-01", [("616000", 1200), ("401000", -1200, "AXA")], piece_ref="AX1", label="Assurance du 01/10/2025 au 30/09/2026", journal_code="AC",)
    with SessionLocal() as db:
        for l in db.query(EntryLine).filter_by(account_num="616000"):
            if l.entry.company_id == cid:
                l.line_label = "Assurance du 01/10/2025 au 30/09/2026"
        db.commit()
    rep = demander(dossier, "Passe les CCA")
    g = par_tiers(rep, "Charge constatée")
    attendu = round(1200 * 273 / 365, 2)
    assert g["montant"] == attendu and g["categorie"] == "CERTAIN" and "273 / 365" in g["motif"]
    assert {(l["compte"], l["debit"], l["credit"]) for l in g["ecriture"]} == {("486000", attendu, 0), ("616000", 0, attendu)}
    res = valider(rep, [g["key"]]).json()["result"]
    assert res["groupes_appliques"] == 1 and len(res["ecritures"]) == 2
    assert balances(client, cid, fid)["486000"] == attendu
    with SessionLocal() as db:
        suivant = db.query(FiscalYear).filter_by(company_id=cid, millesime=2026).one()
    assert balances(client, cid, suivant.id)["486000"] == -attendu
    assert not [g for g in carte(demander(dossier, "Passe les CCA"))["groupes"] if g["key"] == par_tiers(rep, "Charge constatée")["key"]]


def test_immobilisations_dotations_puis_rapprochement(dossier):
    cid, fid = dossier
    achete = dict(serial_number="", expense_account="", residual_value=0, useful_life_years=5, method="LINEAIRE")
    assert client.post(f"/api/companies/{cid}/continuous/assets", json=dict(name="Serveur", asset_account="218300", acquisition_date="2025-01-01", acquisition_value=5000, **achete)).status_code == 200
    ecrire(dossier, "2025-01-01", "218300", 5000, piece="S1", libelle="Serveur", contre="404000")
    ecrire(dossier, "2025-07-01", "218300", 1000, piece="PC", libelle="Portable", contre="404000")
    ecrire(dossier, "2025-07-02", "213500", 900, piece="ST", libelle="Store", contre="404000")
    rep = demander(dossier, "Passe les amortissements")
    dotation, fiche = carte(rep)["groupes"][-1], carte(rep)["groupes"][0]
    assert (dotation["key"], dotation["montant"], dotation["categorie"]) == ("dotations", 1000, "CERTAIN")
    assert (fiche["tiers"], fiche["categorie"]) == ("Portable", "A_CONFIRMER") and "5 ans" in fiche["motif"]
    assert signale(rep, "Store"), "sans bien semblable, la durée n'est pas devinée"
    bilan = valider(rep, [dotation["key"], fiche["key"]]).json()["result"]
    assert bilan["groupes_appliques"] == 2, bilan
    assert balances(client, cid, fid)["281830"] == -1000


def pret(cid, **champs):
    res = client.post(f"/api/companies/{cid}/v3/loans", json=dict(
        name="Prêt four", lender="Banque", account_loan="164000", account_interest="661100", account_insurance="616000", account_bank="512000",
        principal=12000, annual_rate=3.0, duration_months=12, start_date="2025-07-05", **champs))
    assert res.status_code == 200, res.text
    return res.json()


def lire_prets(dossier):
    with SessionLocal() as db:
        return get_loans_overview(db, *dossier)["loans"]


def test_emprunts_echeance_mal_ventilee_et_icne(dossier):
    cid, fid = dossier
    ecrire(dossier, "2025-06-05", "164000", -12000, piece="PRET", contre="512000")
    pret(cid)
    prets = lire_prets(dossier)
    premiere = prets[0]["schedule"][0]
    ecrire(dossier, str(premiere["due_date"])[:10], "164000", premiere["total_payment"], piece="E1", libelle="Echéance 1", contre="512000")
    rep = demander(dossier, "Contrôle les emprunts")
    ventilation = par_tiers(rep, "mal ventilée")
    assert ventilation["montant"] == pytest.approx(premiere["interest_part"] + premiere["insurance_part"], abs=0.01)
    assert all(g["categorie"] == "A_CONFIRMER" for g in carte(rep)["groupes"]), "le tableau est recalculé, pas celui de la banque"
    tout = [g["key"] for g in carte(rep)["groupes"]]
    bilan = valider(rep, tout).json()["result"]
    assert bilan["groupes_appliques"] == len(tout) and bilan["controle_ok"], bilan
    du = lire_prets(dossier)[0]["crd_fin_exercice"]
    assert balances(client, cid, fid)["164000"] == pytest.approx(-du, abs=0.005)
    apres = demander(dossier, "Contrôle les emprunts")
    assert not carte(apres)["groupes"] and not signale(apres, "Écart sur le capital")


def test_credit_bail_facture_oubliee_et_loyer_double(dossier):
    cid, fid = dossier
    res = client.post(f"/api/companies/{cid}/v3/leasings", json=dict(
        name="Fourgon", lessor="LOCAM", account_num="612200", monthly_rent_ht=300, start_date="2025-10-01", duration_months=36, residual_purchase_option=500))
    assert res.status_code == 200, res.text
    achat(dossier, "2025-10-01", "LOCAM", "LC-10", 300, "612200")
    achat(dossier, "2025-10-03", "LOCAM", "LC-10B", 300, "612200")  # le même loyer, passé deux fois
    piece(dossier, "locam-nov.pdf", "LOCAM", "LC-11", "2025-11-01", 300)
    rep = demander(dossier, "Contrôle le crédit-bail")
    novembre = par_tiers(rep, "locam-nov.pdf")
    assert novembre["categorie"] == "CERTAIN"
    decembre = par_tiers(rep, "sans facture")
    assert decembre["categorie"] == "A_CONFIRMER"
    assert signale(rep, "Loyer en trop")
    bilan = valider(rep, [novembre["key"], decembre["key"]]).json()["result"]
    assert bilan["groupes_appliques"] == 2 and bilan["controle_ok"], bilan
    assert balances(client, cid, fid)["612200"] == 1200


def test_crm_propose_des_taches_sans_doublon(dossier):
    cid, _fid = dossier
    p = client.post(f"/api/companies/{cid}/crm/prospects", json={"raison_sociale": "Boulangerie Petit", "email": "contact@example.fr"})
    assert p.status_code == 200, p.text
    rep = demander(dossier, "Qui dois-je relancer ?")
    g = par_tiers(rep, "Boulangerie Petit")
    with SessionLocal() as db:  # le CRM ne dépend pas de l'exercice affiché
        db.get(FiscalYear, dossier[1]).is_closed = True
        db.commit()
    assert valider(rep, [g["key"]]).json()["result"]["controle_ok"]
    with SessionLocal() as db:
        t = db.query(CrmTask).filter_by(company_id=cid).one()
        assert t.echeance > date.today() and t.echeance.weekday() < 5 and not t.fait
    assert not carte(demander(dossier, "Qui dois-je relancer ?"))["groupes"]


def test_revision_justifie_par_une_source_et_garde_le_visa(dossier):
    cid, fid = dossier
    facture = achat(dossier, "2025-03-10", "METRO", "M1", 100)
    doc = piece(dossier, "m1.pdf", "METRO", "M1", "2025-03-10", 100)
    with SessionLocal() as db:
        db.get(GedDocument, doc).linked_entry_id = facture["id"]
        db.commit()
    achat(dossier, "2025-03-11", "EDF", "E1", 80, "606100")
    rep = demander(dossier, "Révise les achats")
    sur = next(g for g in carte(rep)["groupes"] if g["compte"] == "606400")
    assert sur["categorie"] == "CERTAIN" and "GED" in sur["motif"]
    assert signale(rep, "606100"), "un compte sans source reste à contrôler, il n'est pas déclaré conforme"
    assert par_tiers(rep, "401000")["categorie"] == "A_CONFIRMER"
    assert valider(rep).json()["result"]["controle_ok"]
    etat = etat_revision(dossier, "606400")
    assert etat.status == "REVISE" and "GED" in etat.note
    generale = demander(dossier, "Fais la révision du dossier")
    assert carte(generale)["proposal_id"] is None and any(s["demande"] == "Révise le cycle C" for s in carte(generale)["suites"])
    assert all(missions.reconnaitre(s["demande"]) for s in carte(generale)["suites"])


# --- Missions de contrôle ---------------------------------------------------

def test_tva_repere_les_erreurs_sans_conclure_a_la_conformite(dossier):
    cid, fid = dossier
    post_entry(client, cid, fid, "2025-02-01", [("411000", 1000, "A"), ("707000", -1000)], journal_code="VE")  # sans TVA
    post_entry(client, cid, fid, "2025-02-02", [("411000", 1170, "B"), ("707000", -1000), ("445710", -170)], journal_code="VE")  # 17 %
    post_entry(client, cid, fid, "2025-02-03", [("625100", 100), ("445660", 20), ("401000", -120, "HOTEL")], journal_code="AC")
    post_entry(client, cid, fid, "2025-05-03", [("218300", 1000), ("445660", 200), ("404000", -1200, "DELL")], journal_code="AC")
    rep = demander(dossier, "Contrôle la TVA")
    for mot in ("sans TVA et sans motif", "taux non légal", "dépense exclue", "mauvais compte", "sans facture"):
        assert signale(rep, mot), mot
    assert carte(rep)["proposal_id"] is None and "reste à faire" in rep["reply"]
    premier = demander(dossier, "Contrôle la TVA du 1er trimestre")
    assert not signale(premier, "mauvais compte") and "31/03/2025" in carte(premier)["title"]


def test_cloture_pas_prete_et_missions_proposees(dossier):
    ecrire(dossier, "2025-05-01", "471000", 60, piece="X", libelle="PRLV INCONNU", contre="512000")
    rep = demander(dossier, "Le dossier est-il prêt à clôturer ?")
    assert carte(rep)["verdict"].startswith("Pas prêt")
    assert controle(rep, "validées")["etat"] == "BLOQUANT" and controle(rep, "attente")["etat"] == "BLOQUANT"
    assert controle(rep, "À-nouveaux")["etat"] == "NON_VERIFIABLE" and controle(rep, "Balance")["etat"] == "OK"
    assert len(carte(rep)["controles"]) == 17
    assert all(missions.reconnaitre(s["demande"]) for s in carte(rep)["suites"])


def test_liasse_propose_l_impot_en_dernier(dossier):
    cid, fid = dossier
    ecrire(dossier, "2025-03-01", "706000", -20000, piece="V1", contre="512000")
    ecrire(dossier, "2025-03-02", "671200", 500, piece="PV", libelle="Amende", contre="512000")
    rep = demander(dossier, "Contrôle la liasse")
    assert signale(rep, "amendes")
    g = carte(rep)["groupes"][0]
    assert g["categorie"] == "A_CONFIRMER" and g["montant"] > 0
    assert valider(rep, [g["key"]]).json()["result"]["controle_ok"]
    assert balances(client, cid, fid)[g["compte"]] == g["montant"]


def test_fec_remettable_apres_validation(dossier):
    cid, fid = dossier
    ecrire(dossier, "2025-03-01", "706000", -100, piece="V1", contre="512000")
    assert "après validation des brouillards" in carte(demander(dossier, "Contrôle le FEC"))["verdict"]
    with SessionLocal() as db:
        validate_all_open_entries(db, db.get(FiscalYear, fid))
        db.commit()
    rep = demander(dossier, "Contrôle le FEC")
    assert carte(rep)["favorable"] and "remettable" in carte(rep)["verdict"]
