"""Missions de l'Agent IA : l'analyse classe les cas, rien n'est enregistré avant la validation."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AiWorkflowProposal, AuditChainBlock, BankTransaction, EntryLine, FiscalYear
from app.services import ai_agent, missions
from tests.helpers import add_accounts, balances, new_company

client = TestClient(app)


@pytest.fixture
def dossier():
    co = new_company(client)
    fy = client.get(f"/api/companies/{co['id']}").json()["fiscal_years"][0]
    return co["id"], fy["id"]


def ecrire(dossier, jour, compte, montant, tiers="", piece="P", libelle="", contre="471000", journal="OD"):
    """Une écriture à deux lignes ; renvoie l'identifiant de la ligne du compte demandé."""
    cid, fid = dossier
    add_accounts(client, cid, compte, contre)
    lignes = [
        {"account_num": compte, "line_label": libelle or piece, "debit": max(montant, 0), "credit": max(-montant, 0), "comp_aux_num": tiers, "comp_aux_lib": tiers},
        {"account_num": contre, "line_label": "contrepartie", "debit": max(-montant, 0), "credit": max(montant, 0)},
    ]
    res = client.post(f"/api/companies/{cid}/entries", json={
        "fiscal_year_id": fid, "journal_code": journal, "ecriture_date": jour, "piece_ref": piece, "label": libelle or piece, "lines": lignes})
    assert res.status_code == 200, res.text
    return next(l["id"] for l in res.json()["lines"] if l["account_num"] == compte)


def demander(dossier, message, **extra):
    res = client.post("/api/ai/chat", json={"company_id": dossier[0], "fiscal_year_id": dossier[1], "message": message, **extra})
    assert res.status_code == 200, res.text
    return res.json()


def carte(rep):
    return next(a for a in rep["ui_actions"] if a["type"] == "MISSION")


def groupes(rep, categorie):
    return [{l["ligne_id"] for l in g["lignes"]} for g in carte(rep)["groupes"] if g["categorie"] == categorie]


def valider(rep, cles=None):
    return client.post(f"/api/ai/workflows/proposals/{carte(rep)['proposal_id']}/apply", json={"selected_actions": cles} if cles is not None else {})


def lettrees(cid):
    with SessionLocal() as db:
        return {l.id: l.ecriture_let for l in db.query(EntryLine).filter(EntryLine.ecriture_let != "") if l.entry.company_id == cid}


def pointees(ids):
    with SessionLocal() as db:
        return {l.id for l in db.query(EntryLine).filter(EntryLine.id.in_(ids), EntryLine.is_pointed.is_(True))}


# --- Lettrage ---------------------------------------------------------------

def test_lettrage_classe_les_cas_et_attend_la_validation(dossier):
    cid, fid = dossier
    f1 = ecrire(dossier, "2025-01-10", "411000", 120, "ALPHA", "FA-2025-001")
    r1 = ecrire(dossier, "2025-02-10", "411000", -120, "ALPHA", "BQ7", "VIR ALPHA FA-2025-001")
    f2 = ecrire(dossier, "2025-01-15", "411000", 80, "BETA", "FA-2025-002")
    r2 = ecrire(dossier, "2025-02-15", "411000", -80, "BETA", "BQ8", "VIR BETA")
    # Trois factures du même montant, un seul règlement
    loyers = [ecrire(dossier, f"2025-0{m}-01", "411000", 50, "GAMMA", f"FA-2025-01{m}") for m in (1, 2, 3)]
    r3 = ecrire(dossier, "2025-03-20", "411000", -50, "GAMMA", "BQ9", "VIR GAMMA")
    avant = balances(client, cid, fid)

    rep = demander(dossier, "Lettre les clients")
    assert groupes(rep, "CERTAIN") == [{f1, r1}, {f2, r2}]
    (doute,) = groupes(rep, "A_CONFIRMER")
    assert r3 in doute and doute & set(loyers)
    assert lettrees(cid) == {}, "l'analyse ne doit rien lettrer"
    assert missions.RIEN_ENREGISTRE in rep["reply"]

    res = valider(rep)
    assert res.status_code == 200, res.text
    bilan = res.json()["result"]
    assert (bilan["groupes_appliques"], bilan["lignes_modifiees"], bilan["controle_ok"]) == (2, 4, True)
    codes = lettrees(cid)
    assert set(codes) == {f1, r1, f2, r2} and codes[f1] == codes[r1] != codes[f2] == codes[r2]
    assert balances(client, cid, fid) == avant
    with SessionLocal() as db:
        assert db.query(AuditChainBlock).filter_by(company_id=cid, event_type="MISSION_LETTRAGE").count() == 1
    assert valider(rep).status_code == 400, "une proposition ne s'applique qu'une fois"


def test_un_cas_a_confirmer_se_valide_un_par_un(dossier):
    a, b = (ecrire(dossier, f"2025-0{m}-01", "401000", -60, "LOYER", f"F{m}00") for m in (1, 3))
    c, d = (ecrire(dossier, f"2025-0{m}-05", "401000", 60, "LOYER", "BQ") for m in (2, 4))
    rep = demander(dossier, "Lettre les fournisseurs")
    assert groupes(rep, "CERTAIN") == [] and groupes(rep, "A_CONFIRMER") == [{a, c}, {b, d}]
    assert valider(rep).status_code == 400, "sans choix explicite, un doute n'est jamais lettré"
    assert valider(rep, []).status_code == 400
    assert valider(rep, [carte(rep)["groupes"][0]["key"]]).status_code == 200
    assert set(lettrees(dossier[0])) == {a, c}


def test_lettrage_regroupements(dossier):
    # Un virement qui cite ses deux factures
    a = {ecrire(dossier, "2025-01-10", "401000", -100, "UN", "AC-101"), ecrire(dossier, "2025-01-20", "401000", -40.5, "UN", "AC-102"),
         ecrire(dossier, "2025-02-01", "401000", 140.5, "UN", "BQ", "VIR AC-101 AC-102")}
    # Un avoir et un règlement qui soldent le tiers
    b = {ecrire(dossier, "2025-01-10", "401000", -100, "DEUX", "Z1"), ecrire(dossier, "2025-01-20", "401000", 30, "DEUX", "AVOIR"),
         ecrire(dossier, "2025-02-01", "401000", 70, "DEUX", "BQ")}
    # Somme exacte sans référence, et une facture qui reste ouverte
    c = {ecrire(dossier, "2025-01-10", "401000", -11, "TROIS", "Z2"), ecrire(dossier, "2025-01-20", "401000", -22, "TROIS", "Z3"),
         ecrire(dossier, "2025-02-01", "401000", 33, "TROIS", "BQ")}
    ecrire(dossier, "2025-03-10", "401000", -500, "TROIS", "Z4")
    rep = demander(dossier, "Lance le lettrage des fournisseurs")
    assert groupes(rep, "CERTAIN") == [b, a]
    assert groupes(rep, "A_CONFIRMER") == [c]


@pytest.mark.parametrize("lignes, titre", [
    ([("2025-01-10", 1000, "A", "FA-1001", ""), ("2025-02-10", -400, "A", "BQ", "acompte FA-1001")], "Règlement partiel ou écart"),
    ([("2025-01-10", 100, "A", "FA-1002", ""), ("2025-02-10", -99.99, "A", "BQ", "")], "Écart de règlement"),
    ([("2025-01-10", 100, "A", "FA-1003", ""), ("2025-02-10", -100, "B", "BQ", "")], "Tiers différents"),
])
def test_ce_qui_ne_se_lettre_pas(dossier, lignes, titre):
    for jour, montant, tiers, piece, libelle in lignes:
        ecrire(dossier, jour, "411000", montant, tiers, piece, libelle)
    rep = demander(dossier, "Lettre les clients")
    assert carte(rep)["groupes"] == [] and carte(rep)["proposal_id"] is None
    assert [s["titre"] for s in carte(rep)["signalements"]] == [titre]
    assert missions.RIEN_ENREGISTRE not in rep["reply"]


@pytest.mark.parametrize("lignes, mot", [
    ([("2025-03-10", 100, "A", "FA-1", ""), ("2025-02-10", -100, "A", "BQ", "")], "antérieur"),
    ([("2025-01-10", 100, "A", "FA-2025-001", ""), ("2025-02-10", -100, "A", "BQ", "VIR FA-2025-009")], "FA2025009"),
    ([("2025-01-10", 100, "A", "FA-1", ""), ("2025-02-10", -100, "", "BQ", "")], "aucun tiers"),
])
def test_un_doute_devient_une_question(dossier, lignes, mot):
    for jour, montant, tiers, piece, libelle in lignes:
        ecrire(dossier, jour, "411000", montant, tiers, piece, libelle)
    (g,) = carte(demander(dossier, "Lettre les clients"))["groupes"]
    assert g["categorie"] == "A_CONFIRMER" and mot in g["motif"]


def test_doublon_fournisseur_signale_et_jamais_certain(dossier):
    ecrire(dossier, "2025-01-10", "401000", -200, "OVH", "F-778")
    ecrire(dossier, "2025-01-10", "401000", -200, "OVH", "F-778")
    ecrire(dossier, "2025-02-10", "401000", 200, "OVH", "BQ", "PRLV F-778")
    c = carte(demander(dossier, "Lettre les fournisseurs"))
    assert [s["titre"] for s in c["signalements"]] == ["Doublon probable"]
    assert [g["categorie"] for g in c["groupes"]] == ["A_CONFIRMER"]


def test_ligne_modifiee_depuis_l_analyse(dossier):
    a = ecrire(dossier, "2025-01-10", "411000", 120, "ALPHA", "FA-1")
    b = ecrire(dossier, "2025-02-10", "411000", -120, "ALPHA", "BQ")
    rep = demander(dossier, "Lettre les clients")
    with SessionLocal() as db:
        db.delete(db.get(EntryLine, b).entry)
        db.commit()
    bilan = valider(rep).json()["result"]
    assert bilan["groupes_appliques"] == 0 and bilan["refus"] == [missions.PERIME]
    assert a not in lettrees(dossier[0])


def test_exercice_cloture_et_analyse_remplacee(dossier):
    ecrire(dossier, "2025-01-10", "411000", 120, "ALPHA", "FA-1")
    ecrire(dossier, "2025-02-10", "411000", -120, "ALPHA", "BQ")
    ancienne = demander(dossier, "Lettre les clients")
    nouvelle = demander(dossier, "Lettre les clients")
    assert valider(ancienne).status_code == 400
    with SessionLocal() as db:
        db.get(FiscalYear, dossier[1]).is_closed = True
        db.commit()
    assert valider(nouvelle).status_code == 400
    for message in ("Lettre les clients", "Pointe la banque"):
        rep = demander(dossier, message)
        assert "clôturé" in rep["reply"] and rep["ui_actions"] == []


# --- Pointage ---------------------------------------------------------------

def operation(cid, jour, montant, libelle="VIR", **champs):
    with SessionLocal() as db:
        n = db.query(BankTransaction).count()
        t = BankTransaction(company_id=cid, source_channel="CSV", external_id=f"T{n}", dedup_hash=f"h{n}", booking_date=date.fromisoformat(jour),
                            label=libelle, amount_cents=round(montant * 100), **{"bank_account": "512000", **champs})
        db.add(t)
        db.commit()
        return t.id


def banque(dossier, jour, montant, libelle="", **kw):
    return ecrire(dossier, jour, "512000", montant, libelle=libelle, **kw)


def pointer(dossier, solde, fin="31/03/2025"):
    return demander(dossier, f"Pointe le compte 512000 au {fin}, solde du relevé : {solde}")


def test_pointage_etat_de_rapprochement(dossier):
    cid, _ = dossier
    an = banque(dossier, "2025-01-01", 1000, "À nouveau", journal="AN")
    vir = banque(dossier, "2025-01-10", 500, "Virement client")
    cheque = banque(dossier, "2025-01-15", -80, "Chèque 7788")
    en_route = banque(dossier, "2025-03-30", -60, "Chèque 7790")
    jumeaux = [banque(dossier, "2025-02-03", -25, "Abonnement"), banque(dossier, "2025-02-05", -25, "Abonnement")]
    operation(cid, "2025-01-12", 500)
    operation(cid, "2025-02-20", -80, "CHQ 7788")  # 36 jours : normal pour un chèque
    operation(cid, "2025-02-04", -25, "PRLV ABO")
    operation(cid, "2025-02-06", -25, "PRLV ABO")
    operation(cid, "2025-03-31", -12.5, "FRAIS DE TENUE", suggested_account="627000")
    operation(cid, "2025-03-31", -999, "EN COURS", is_pending=True)
    operation(cid, "2025-04-02", -999, "APRES LA DATE")
    operation(cid, "2025-02-02", -999, "AUTRE BANQUE", bank_account="512100")

    rep = pointer(dossier, "1 357,50 €")
    c = carte(rep)
    assert c["etat"] == {
        "solde_comptable": 1310.0, "en_compta_pas_en_banque": -110.0, "en_banque_pas_en_compta": -62.5,
        "solde_theorique": 1357.5, "solde_releve": 1357.5, "ecart": 0.0,
    }
    assert set().union(*groupes(rep, "CERTAIN")) == {an, vir, cheque}
    assert set().union(*groupes(rep, "A_CONFIRMER")) == set(jumeaux)
    assert [l["ligne_id"] for l in c["en_compta_pas_en_banque"]] == [en_route]
    assert [(o["montant"], o["compte_suggere"]) for o in c["en_banque_pas_en_compta"]] == [(-12.5, "627000")]
    toutes = [an, vir, cheque, en_route, *jumeaux]
    assert pointees(toutes) == set()

    bilan = valider(rep, [g["key"] for g in c["groupes"]]).json()["result"]
    assert bilan["lignes_modifiees"] == 5 and bilan["ecart"] == 0 and bilan["controle_ok"]
    assert pointees(toutes) == set(toutes) - {en_route}
    with SessionLocal() as db:
        assert db.query(AuditChainBlock).filter_by(company_id=cid, event_type="MISSION_POINTAGE").count() == 1


def test_un_ecart_est_annonce_tel_quel(dossier):
    banque(dossier, "2025-01-10", 500)
    operation(dossier[0], "2025-01-10", 500)
    rep = pointer(dossier, "512,34")
    assert carte(rep)["etat"]["ecart"] == 12.34 and "12,34 €" in rep["reply"]


def test_remise_groupee_validee_reste_reconnue(dossier):
    cheques = {banque(dossier, "2025-01-10", 100, "Chèque A"), banque(dossier, "2025-01-11", 230, "Chèque B")}
    operation(dossier[0], "2025-01-13", 330, "REMISE CHEQUES")
    rep = pointer(dossier, "330")
    assert groupes(rep, "A_CONFIRMER") == [cheques] and carte(rep)["etat"]["ecart"] == 0
    bilan = valider(rep, [carte(rep)["groupes"][0]["key"]]).json()["result"]
    assert bilan["controle_ok"] and bilan["ecart"] == 0
    c = carte(pointer(dossier, "330"))
    assert c["groupes"] == [] and c["signalements"] == [] or [s["titre"] for s in c["signalements"]] == ["Opérations déjà comptabilisées"]
    assert c["en_banque_pas_en_compta"] == [] and c["etat"]["ecart"] == 0


def test_operation_importee_apres_l_analyse(dossier):
    """Le relevé complété entre l'analyse et la validation rend le cas douteux : la ligne n'est pas pointée."""
    a, b = banque(dossier, "2025-01-10", 50), banque(dossier, "2025-01-10", 80)
    operation(dossier[0], "2025-01-10", 50)
    operation(dossier[0], "2025-01-10", 80)
    rep = pointer(dossier, "130")
    operation(dossier[0], "2025-01-11", 50)
    bilan = valider(rep).json()["result"]
    assert bilan["refus"] == [missions.PERIME] and pointees([a, b]) == {b} and bilan["controle_ok"]


def test_operation_confirmee_puis_modifiee(dossier):
    ligne = banque(dossier, "2025-01-10", 77)
    op = operation(dossier[0], "2025-02-20", 77)
    rep = pointer(dossier, "77")
    with SessionLocal() as db:
        db.get(BankTransaction, op).amount_cents = 7800
        db.commit()
    bilan = valider(rep, [carte(rep)["groupes"][0]["key"]]).json()["result"]
    assert bilan["lignes_modifiees"] == 0 and "opération du relevé" in bilan["refus"][0] and pointees([ligne]) == set()


def test_ecriture_ajoutee_apres_l_analyse_du_lettrage(dossier):
    ecrire(dossier, "2025-01-10", "411000", 120, "ALPHA", "FA-1")
    ecrire(dossier, "2025-02-10", "411000", -120, "ALPHA", "BQ")
    rep = demander(dossier, "Lettre les clients")
    ecrire(dossier, "2025-01-20", "411000", 120, "ALPHA", "FA-2")
    assert valider(rep).json()["result"]["refus"] == [missions.PERIME] and lettrees(dossier[0]) == {}


def test_date_eloignee_validee_reste_reconnue(dossier):
    banque(dossier, "2025-01-10", 77)
    operation(dossier[0], "2025-02-20", 77)
    rep = pointer(dossier, "77")
    (g,) = carte(rep)["groupes"]
    assert g["categorie"] == "A_CONFIRMER" and "41 jours" in g["motif"]
    assert valider(rep, [g["key"]]).json()["result"]["controle_ok"]


def test_pointage_anomalies_de_saisie(dossier):
    banque(dossier, "2025-01-10", 540, "Client X")
    operation(dossier[0], "2025-01-10", 450)
    banque(dossier, "2025-02-10", 33, "Remboursement")
    operation(dossier[0], "2025-02-10", -33)
    c = carte(pointer(dossier, "417"))
    assert c["groupes"] == [] and c["etat"]["ecart"] == 0
    assert {s["titre"] for s in c["signalements"]} == {"Chiffres inversés", "Sens inversé"}


def test_ligne_pointee_absente_du_releve(dossier):
    fausse = banque(dossier, "2025-01-20", 40)
    banque(dossier, "2025-01-10", 10)
    operation(dossier[0], "2025-01-10", 10)
    with SessionLocal() as db:
        db.get(EntryLine, fausse).is_pointed = True
        db.commit()
    c = carte(pointer(dossier, "10"))
    assert "Ligne pointée sans opération" in {s["titre"] for s in c["signalements"]}
    assert c["etat"]["ecart"] == -40


def test_pointage_demande_ce_qui_manque_puis_enchaine(dossier):
    banque(dossier, "2025-01-10", 500)
    operation(dossier[0], "2025-01-10", 500)
    demande = "Pointe la banque au 31 mars 2025"
    rep = demander(dossier, demande)
    (form,) = rep["ui_actions"]
    assert form["type"] == "MISSION_FORM" and form["date_arrete"] == "2025-03-31" and form["compte"] == "512000"
    assert missions.QUESTION_POINTAGE in rep["reply"]
    suite = demander(dossier, "500,00", history=[
        {"role": "user", "content": demande}, {"role": "assistant", "content": rep["reply"]}, {"role": "user", "content": "500,00"}])
    assert carte(suite)["etat"]["ecart"] == 0 and carte(suite)["title"].endswith("31/03/2025")


def test_pointage_sans_releve_ou_hors_exercice(dossier):
    banque(dossier, "2025-01-10", 500)
    assert "Importez le relevé" in pointer(dossier, "500")["reply"]
    assert "n'est pas dans l'exercice" in pointer(dossier, "500", "31/03/2031")["reply"]


# --- Reconnaître la demande et contrôler le modèle ----------------------------

@pytest.mark.parametrize("message, attendu", [
    ("Lettre les clients", ["411"]),
    ("lettrer les comptes fournisseurs svp", ["401"]),
    ("Lance le lettrage automatique des comptes 411 et 401", ["411", "401"]),
    ("Fais le lettrage", []),
    ("Lettre le 471", ["471"]),
])
def test_demande_de_lettrage(message, attendu):
    assert missions.reconnaitre(message) == {"type": missions.LETTRAGE, "comptes": attendu}


@pytest.mark.parametrize("message", [
    "Comment fonctionne le lettrage ?", "Prépare une lettre de mission", "Rédige la lettre client", "Fais une lettre au client",
    "Prépare la révision complète du dossier (lettrage, amortissements, cut-off)", "Ne lettre pas les clients", "Délettre le compte 411",
    "Lettre les clients puis donne-moi la TVA", "Quel est le solde de la banque ?", "Analyse mon cadrage TVA", "Pourquoi la banque ne tombe pas juste ?",
])
def test_le_reste_va_au_modele(message):
    assert missions.reconnaitre(message) is None


@pytest.mark.parametrize("message, compte, jour, solde", [
    ("Pointe la banque", "", None, None),
    ("Pointe le compte 512100 au 31/12/2025, solde du relevé : 12 345,67 €", "512100", date(2025, 12, 31), 1234567),
    ("Fais le rapprochement bancaire au 2025-06-30 avec un solde de -1 250,5", "", date(2025, 6, 30), -125050),
    ("État de rapprochement au 1er mars 2025, le solde du relevé est 1.234,00", "", date(2025, 3, 1), 123400),
    ("Pointe la banque au 31.12.2025, solde 1234.56", "", date(2025, 12, 31), 123456),
    ("Pointe la banque au 31/12/2025, solde du relevé 512 340,00 €", "", date(2025, 12, 31), 51234000),
    ("Pointe le 512 au 31/12/2025, solde : 512,34", "512", date(2025, 12, 31), 51234),
    ("Pointe la banque 512100, solde du compte 512100 : 10", "512100", None, 1000),
])
def test_demande_de_pointage(message, compte, jour, solde):
    assert missions.reconnaitre(message) == {"type": missions.POINTAGE, "compte": compte, "date_arrete": jour, "solde": solde}


def test_l_explication_du_modele_est_controlee(dossier, monkeypatch):
    ecrire(dossier, "2025-01-10", "411000", 120, "ALPHA", "FA-1")
    ecrire(dossier, "2025-02-10", "411000", -120, "ALPHA", "BQ")
    consignes = []
    reponses = iter([
        "Un groupe est prêt à valider pour 120,00 €. Vous pouvez le vérifier ci-dessous.",
        "Un groupe est prêt pour 999,00 €, vous pouvez le valider ci-dessous.",
        "J'ai lettré le groupe de 120,00 € du client ALPHA.",
    ])
    monkeypatch.setattr(ai_agent, "_completion_simple", lambda *a, **k: consignes.append(a[4]) or next(reponses))
    bonne, montant_invente, deja_fait = (demander(dossier, "Lettre les clients") for _ in range(3))
    assert bonne["mode"] == "LIVE_LLM" and bonne["reply"].startswith("Un groupe est prêt") and missions.RIEN_ENREGISTRE in bonne["reply"]
    for rep in (montant_invente, deja_fait):
        assert rep["mode"] == "BUILTIN_FALLBACK" and rep["reply"].startswith("**Lettrage 411") and "écartée" in rep["fallback_reason"]
    assert "ligne_id" not in consignes[0] and len(consignes[0]) < 7000
    assert lettrees(dossier[0]) == {}


def test_le_modele_qui_lance_l_outil_ne_lettre_rien(dossier):
    ecrire(dossier, "2025-01-10", "411000", 120, "ALPHA", "FA-1")
    ecrire(dossier, "2025-02-10", "411000", -120, "ALPHA", "BQ")
    actions = []
    with SessionLocal() as db:
        from app.models import Company
        res = ai_agent.execute_agent_tool(db, db.get(Company, dossier[0]), db.get(FiscalYear, dossier[1]), "run_auto_lettrage", {}, actions)
    assert res["groupes_certains"] == 1 and actions[0]["type"] == "MISSION" and len(json.dumps(res)) < 6000
    assert lettrees(dossier[0]) == {}
    trace = [{"tool": "run_auto_lettrage", "args": {}, "result": res}]
    corrigee = ai_agent._verifier_annonce_mission("Le lettrage automatique a été exécuté : 1 paire lettrée ✓", trace)
    assert corrigee.startswith("**Lettrage 411 et 401") and missions.RIEN_ENREGISTRE in corrigee


def test_revision_ne_lettre_que_les_cas_certains(dossier):
    cid, fid = dossier
    certain = {ecrire(dossier, "2025-01-10", "411000", 120, "ALPHA", "FA-1"), ecrire(dossier, "2025-02-10", "411000", -120, "ALPHA", "BQ")}
    for m in (1, 2):
        ecrire(dossier, f"2025-0{m}-01", "411000", 50, "GAMMA", f"FA-{m}0")
    ecrire(dossier, "2025-03-20", "411000", -50, "GAMMA", "BQ")
    with SessionLocal() as db:
        from app.models import Company
        res = ai_agent.execute_agent_tool(db, db.get(Company, cid), db.get(FiscalYear, fid), "prepare_revision_workflow", {}, [])
    assert client.post(f"/api/ai/workflows/proposals/{res['proposal_id']}/apply", json={"selected_actions": ["lettrage"]}).status_code == 200
    assert set(lettrees(cid)) == certain
    with SessionLocal() as db:
        assert db.query(AiWorkflowProposal).filter_by(company_id=cid, status="APPLIED").count() == 1


def test_gros_dossier_reste_rapide(dossier):
    """3 000 lignes chez un même tiers, toutes de montants différents : le nombre de combinaisons doit rester borné."""
    import time

    from app.models import JournalEntry
    cid, fid = dossier
    add_accounts(client, cid, "411000")
    with SessionLocal() as db:
        for i in range(3000):
            sens = 1 if i % 2 else -1
            e = JournalEntry(company_id=cid, fiscal_year_id=fid, journal_code="OD", journal_label="OD", ecriture_num=f"X{i}", ecriture_date=date(2025, 1 + i % 12, 1),
                             piece_ref="P", piece_date=date(2025, 1, 1), label="x")
            montant = 100 + i * 0.37
            e.lines = [EntryLine(account_num="411000", account_label="c", comp_aux_num="T", line_label="x", debit=montant if sens > 0 else 0, credit=montant if sens < 0 else 0)]
            db.add(e)
        db.commit()
        debut = time.monotonic()
        res = missions.lettrage.analyser(db, cid, db.get(FiscalYear, fid), ["411"])
        assert time.monotonic() - debut < 20 and res["lignes_non_lettrees"] == 3000
