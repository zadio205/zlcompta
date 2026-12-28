"""Skills par mission (dossier skills/) : cohérence avec le serveur MCP et parcours complets sur le dossier de démonstration."""
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import TestClient as StarletteClient

from app.database import SessionLocal
from app.main import app
from app.mcp_server.server import build_http_app
from app.models import CrmProspect, EntryLine, FiscalYear, JournalEntry
from test_mcp_server import BASE, McpSession, _create_pat

SKILLS = sorted((Path(__file__).resolve().parents[2] / "skills").glob("*/SKILL.md"))


@pytest.fixture(scope="module")
def mcp():
    with TestClient(app) as api:
        token = _create_pat(api, name="Pytest skills", scopes=["lecture", "revision", "saisie"])["token"]
        company = next(c for c in api.get("/api/companies").json() if c["name"] == "SAS Atelier Pistache")
        fy = next(f for f in company["fiscal_years"] if f["millesime"] == 2025)
        with StarletteClient(build_http_app(BASE), base_url=BASE) as http:
            session = McpSession(http, token)
            session.api, session.cid, session.fid = api, company["id"], fy["id"]
            yield session


def _ok(result):
    ok, data = result
    assert ok, data
    return data


def _ledger(s, prefix, **filters):
    data = _ok(s.call("grand_livre", company_id=s.cid, fiscal_year_id=s.fid, compte_prefixe=prefix, limite_mouvements=500, **filters))
    assert not data["tronque"]
    return data["comptes"][0]


def _bank_payment(s, day, ref, amount, tiers):
    data = _ok(s.call("saisir_ecriture", company_id=s.cid, fiscal_year_id=s.fid, journal="BQ", date_ecriture=day, piece_ref=ref, libelle=ref, lignes=[
        {"compte": "401000", "libelle": ref, "debit": amount, "comp_aux_num": tiers},
        {"compte": "512000", "libelle": ref, "credit": amount},
    ]))
    return {l["compte"]: l["ligne_id"] for l in data["ecriture"]["lignes"]}


def _line(s, piece, account="401000"):
    return next(m for m in _ledger(s, account)["movements"] if m["piece_ref"] == piece)


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_skill_matches_mcp_server(mcp, path):
    """Un skill ne cite que des outils et des paramètres qui existent."""
    text = path.read_text(encoding="utf-8")
    front = re.match(r"---\nname: (.+)\ndescription: (.+)\n---\n", text)
    assert front, "en-tête name / description attendu"
    assert front[1] == path.parent.name
    assert len(front[2]) <= 1024 and "<" not in front[2]

    tools = {t["name"]: set(t["inputSchema"]["properties"]) for t in mcp.list_tools()}
    listed = re.search(r"Outils nécessaires.*?:(.+?)\.(?:\s|$)", text, re.S)
    assert listed, "ligne « Outils nécessaires » attendue"
    assert set(re.findall(r"`(\w+)`", listed[1])) <= set(tools)
    calls = re.findall(r"\b([a-z]+(?:_[a-z]+)*)\(([^()]*)\)", text)
    for name, args in calls:
        if name not in tools:
            assert "=" not in args, f"outil inconnu : {name}"
            continue
        assert set(re.findall(r"(\w+)=", args)) <= tools[name], f"paramètre inconnu : {name}({args})"
    assert any(name in tools for name, _ in calls)


def test_lettrage_skill_scenario(mcp):
    s = mcp
    p1 = _bank_payment(s, "2025-05-20", "VIR 1/2 ACH-005", 2000, "F-CABINE")["401000"]
    p2 = _bank_payment(s, "2025-06-10", "VIR 2/2 ACH-005", 1816, "F-CABINE")["401000"]
    other = _bank_payment(s, "2025-11-28", "PRLV 1850", 1850, "F-MAAF")["401000"]
    cents = _bank_payment(s, "2025-10-01", "VIR ACH-009", 5999.98, "F-CONSEI")["401000"]
    before = _ledger(s, "401", non_lettrees_seulement=True)

    # Deux règlements pour une facture : l'outil ne le propose pas, le skill demande de le chercher
    invoice = _line(s, "ACH-005")["line_id"]
    proposals = _ok(s.call("propositions_lettrage", company_id=s.cid, fiscal_year_id=s.fid, compte="401000", limite=500))["propositions"]
    assert not any(invoice in p["ligne_ids"] for p in proposals)
    assert _ok(s.call("lettrer", company_id=s.cid, ligne_ids=[invoice, p1, p2]))["matched_lines"] == 3

    # Catégorie C : tiers différents, puis écart de deux centimes
    assert any(set(p["ligne_ids"]) == {other, _line(s, "ACH-012")["line_id"]} and p["motif"] == "même montant" for p in proposals)
    ok, err = s.call("lettrer", company_id=s.cid, ligne_ids=[other, _line(s, "ACH-012")["line_id"]])
    assert not ok and "même tiers" in err
    ok, err = s.call("lettrer", company_id=s.cid, ligne_ids=[cents, _line(s, "ACH-009")["line_id"]])
    assert not ok and "déséquilibré" in err

    after = _ledger(s, "401", non_lettrees_seulement=True)
    assert after["solde_final"] == before["solde_final"]
    assert len(after["movements"]) == len(before["movements"]) - 3

    # Une seule ligne suffit à défaire tout le groupe
    assert _ok(s.call("delettrer", company_id=s.cid, ligne_ids=[p1]))["unmatched_lines"] == 3
    assert _ok(s.call("verifier_piste_audit", company_id=s.cid))["verification"]["is_intact"]


def test_pointage_skill_scenario(mcp):
    """État de rapprochement au 28/02/2025, à zéro avant et après comptabilisation des frais, sans double écriture."""
    s = mcp
    cheque = _bank_payment(s, "2025-02-27", "CHQ 101", 450, "F-AGENCE")["512000"]
    csv = "Date;Libellé;Montant\n07/02/2025;VIR GROUPE LUMIERE;22140,00\n28/02/2025;FRAIS TENUE DE COMPTE;-18,50\n"
    r = s.api.post(f"/api/companies/{s.cid}/banking/import-statement", files={"file": ("releve.csv", csv.encode())})
    assert r.status_code == 200, r.text
    statement = 92500 + 22140 - 18.5
    end = "2025-02-28"

    def balance(lines):
        return round(sum(m["debit"] - m["credit"] for m in lines if m["ecriture_date"] <= end), 2)

    ops = _ok(s.call("rapprochement_bancaire", company_id=s.cid, fiscal_year_id=s.fid, seulement_non_rapprochees=False, limite=500))["operations"]
    assert {o["compte_banque"] for o in ops} == {"512000"}
    fee = next(o for o in ops if o["montant"] == -18.5)

    seen = [m["line_id"] for m in _ledger(s, "512000")["movements"] if m["ecriture_date"] <= end and m["line_id"] != cheque]
    _ok(s.call("pointer_lignes", company_id=s.cid, ligne_ids=seen))
    unpointed = [m for m in _ledger(s, "512000", non_pointees_seulement=True)["movements"] if m["ecriture_date"] <= end]
    assert [m["line_id"] for m in unpointed] == [cheque]
    assert round(balance(_ledger(s, "512000")["movements"]) - balance(unpointed) + fee["montant"], 2) == statement

    booking = dict(company_id=s.cid, fiscal_year_id=s.fid, transaction_id=fee["transaction_id"], compte_contrepartie="627000")
    entry = _ok(s.call("rapprocher_operation_bancaire", **booking))
    detail = _ok(s.call("detail_ecriture", company_id=s.cid, ecriture_id=entry["entry_id"]))
    assert detail["statut"] == "OUVERTE"
    _ok(s.call("pointer_lignes", company_id=s.cid, ligne_ids=[l["ligne_id"] for l in detail["lignes"] if l["compte"] == "512000"]))
    unpointed = _ledger(s, "512000", non_pointees_seulement=True)["movements"]
    assert round(balance(_ledger(s, "512000")["movements"]) - balance(unpointed), 2) == statement
    assert _ok(s.call("rapprocher_operation_bancaire", **booking))["already_reconciled"]


def test_pointage_refused_on_closed_year(mcp):
    s = mcp
    line = _ledger(s, "512000")["movements"][0]["line_id"]
    with SessionLocal() as db:
        db.get(FiscalYear, s.fid).is_closed = True
        db.commit()
    try:
        ok, err = s.call("pointer_lignes", company_id=s.cid, ligne_ids=[line])
        assert not ok and "clôturé" in err
    finally:
        with SessionLocal() as db:
            db.get(FiscalYear, s.fid).is_closed = False
            db.commit()


def test_saisie_factures_attaches_document_once(mcp):
    s = mcp
    r = s.api.post(f"/api/companies/{s.cid}/v3/ged/upload", params={"fiscal_year_id": s.fid}, files={"file": ("facture.txt", b"FACTURE ACH-003", "text/plain")})
    assert r.status_code == 200, r.text
    piece = _ok(s.call("lister_pieces", company_id=s.cid))["pieces"][0]["piece_id"]
    first, other = _line(s, "ACH-003")["entry_id"], _line(s, "ACH-004")["entry_id"]
    assert _ok(s.call("rattacher_piece", company_id=s.cid, piece_id=piece, ecriture_id=first))["statut"] == "RATTACHEE"
    ok, err = s.call("rattacher_piece", company_id=s.cid, piece_id=piece, ecriture_id=other)
    assert not ok and "justifie déjà" in err
    assert _ok(s.call("detail_ecriture", company_id=s.cid, ecriture_id=first))["pieces_ged"][0]["piece_id"] == piece
    assert _line(s, "ACH-003")["ged_doc_id"] == piece


def test_inventaire_accrual_and_reversal_cancel_out(mcp):
    s = mcp
    next_year = next(f["id"] for c in s.api.get("/api/companies").json() if c["id"] == s.cid for f in c["fiscal_years"] if f["millesime"] == 2026)
    for fid, day, debit, credit in ((s.fid, "2025-12-31", "486000", "616000"), (next_year, "2026-01-01", "616000", "486000")):
        _ok(s.call("saisir_ecriture", company_id=s.cid, fiscal_year_id=fid, journal="OD", date_ecriture=day, piece_ref="CCA", libelle="CCA", lignes=[
            {"compte": debit, "libelle": "CCA", "debit": 1611.78}, {"compte": credit, "libelle": "CCA", "credit": 1611.78}]))
    solde = [_ok(s.call("balance_generale", company_id=s.cid, fiscal_year_id=fid, compte_prefixe="486"))["lignes"][0]["solde_net"] for fid in (s.fid, next_year)]
    assert solde == [1611.78, -1611.78]


def _refused(result, text):
    ok, err = result
    assert not ok and text in err, err


def test_immobilisations_skill_scenario(mcp):
    """Un bien sans fiche apparaît en écart ; les dotations se passent une fois ; une reprise sans provision au 145 est arrêtée."""
    s = mcp
    ids = dict(company_id=s.cid, fiscal_year_id=s.fid)
    _ok(s.call("saisir_ecriture", **ids, journal="OD", date_ecriture="2025-09-15", piece_ref="FA-PC", libelle="Station", lignes=[
        {"compte": "218300", "libelle": "Station", "debit": 3600}, {"compte": "467000", "libelle": "Station", "credit": 3600}]))

    def gaps():
        data = _ok(s.call("immobilisations", **ids))
        return data["dotations_a_passer"]["total"], {r["account_num"]: r["ecart"] for r in data["rapprochement"] if r["status"] != "OK"}

    assert gaps()[1]["218300"] == -3600
    sheet = dict(company_id=s.cid, nom="Station", compte="218300", date_mise_en_service="2025-09-15", valeur_ht=3600, duree_annees=3)
    assert _ok(s.call("creer_immobilisation", **sheet))["compte_amortissement"] == "281830"
    _refused(s.call("creer_immobilisation", **sheet), "déjà au fichier")

    preview = _ok(s.call("comptabiliser_dotations", **ids, simulation=True))
    assert next(l["debit"] for l in preview["lignes"] if l["line_label"].startswith("Dotation amortissement Station")) == round(1200 * 106 / 360, 2)
    assert "145" in preview["blocage"]
    _refused(s.call("comptabiliser_dotations", **ids), "145")
    assert _ok(s.call("comptabiliser_dotations", **ids, avec_derogatoire=False))["created"]
    assert not _ok(s.call("comptabiliser_dotations", **ids, avec_derogatoire=False))["created"]
    total, left = gaps()
    assert total == 0 and "218300" not in left and "281830" not in left and "681120" not in left


def test_emprunt_and_credit_bail_skill_scenarios(mcp):
    s = mcp
    ids = dict(company_id=s.cid, fiscal_year_id=s.fid)
    schedule = [{"installment": n, "due_date": f"2025-{n + 9:02d}-10" if n < 4 else f"2026-{n - 3:02d}-10", "principal_part": 500, "interest_part": 31}
                for n in range(1, 7)]
    loan = s.api.post(f"/api/companies/{s.cid}/v3/loans", json=dict(
        name="Prêt test", lender="Banque", principal=3000, annual_rate=4, duration_months=6, start_date="2025-10-10", account_loan="164100",
        custom_schedule=schedule)).json()["id"]
    booking = dict(ids, emprunt_id=loan)
    result = _ok(s.call("comptabiliser_echeances_emprunt", **booking, numeros=[1, 2, 3, 4], simulation=True))
    assert [e["installment"] for e in result["echeances"]] == [1, 2, 3] and [r["echeance"] for r in result["refusees"]] == [4]
    assert len(_ok(s.call("comptabiliser_echeances_emprunt", **booking, numeros=[1, 2, 3]))["comptabilisees"]) == 3
    again = _ok(s.call("comptabiliser_echeances_emprunt", **booking, numeros=[1]))
    assert not again["comptabilisees"] and "déjà comptabilisée" in again["refusees"][0]["motif"]
    r = s.api.post(f"/api/companies/{s.cid}/v3/loans/{loan}/book-installment", params={"fiscal_year_id": s.fid, "installment_num": 1})
    assert r.status_code == 400 and "déjà comptabilisée" in r.text

    assert _ok(s.call("comptabiliser_icne", **booking))["icne"] == 21.0  # 31 € × 21 jours sur 31
    _refused(s.call("comptabiliser_icne", **booking), "déjà passés")
    seen = next(e for e in _ok(s.call("emprunts", **ids))["emprunts"] if e["id"] == loan)
    assert seen["crd_fin_exercice"] == 1500 == seen["repartition_capital_restant"]["moins_1_an"]
    assert seen["icne_ecriture"] and [e["installment"] for e in seen["echeances"]] == [1, 2, 3]

    contract = s.api.post(f"/api/companies/{s.cid}/v3/leasings", json=dict(
        name="Utilitaire", lessor="Bailleur", start_date="2025-10-05", duration_months=48, monthly_rent_ht=620, residual_purchase_option=1500)).json()["id"]
    booking = dict(ids, contrat_id=contract)
    result = _ok(s.call("comptabiliser_loyers_credit_bail", **booking, numeros=[1, 2, 3, 4]))
    assert len(result["comptabilisees"]) == 3 and [r["echeance"] for r in result["refusees"]] == [4]
    assert "déjà comptabilisée" in _ok(s.call("comptabiliser_loyers_credit_bail", **booking, numeros=[2]))["refusees"][0]["motif"]
    data = _ok(s.call("credits_bails", **ids))
    c = next(x for x in data["contrats"] if x["id"] == contract)
    assert data["rapprochement_612"]["ecart"] == 0
    assert (c["remaining_lt_1y"], c["remaining_1_to_5y"], c["total_off_balance_commitment"]) == (12 * 620, 33 * 620, 45 * 620 + 1500)


def test_liasse_skill_scenario(mcp):
    """Le résultat fiscal se refait à la main et ne bouge pas quand l'impôt est comptabilisé."""
    s = mcp
    ids = dict(company_id=s.cid, fiscal_year_id=s.fid)
    old = _ok(s.call("liasse_fiscale", **ids))
    assert not old["controles"]["bloquants_en_echec"]
    assert "CREDITS_IMPOT" not in {p["code"] for p in old["points_a_regler"]}
    total = old["retraitements"]["reintegrations_fiscales"] + 135
    _refused(s.call("enregistrer_retraitements_fiscaux", **ids, justification="x", reintegrations=-5), "positifs")
    saved = _ok(s.call("enregistrer_retraitements_fiscaux", **ids, justification="+ 135 € d'amende (658000)", reintegrations=total))
    net = _ok(s.call("etats_financiers", **ids))["compte_de_resultat"]["resultat_net"]
    assert saved["resultat_fiscal"] == round(old["resultat_fiscal"] + 135, 2) == round(net + total, 2)

    tax = saved["impot"]["calcule"]
    _ok(s.call("saisir_ecriture", **ids, journal="OD", date_ecriture="2025-12-31", piece_ref="IS", libelle="IS", lignes=[
        {"compte": "695000", "libelle": "IS", "debit": tax}, {"compte": "444000", "libelle": "IS", "credit": tax}]))
    after = _ok(s.call("liasse_fiscale", **ids))
    assert after["resultat_fiscal"] == saved["resultat_fiscal"] and after["impot"]["comptabilise_695"] == tax
    assert "IS_NON_CONCORDANT" not in {p["code"] for p in after["points_a_regler"]}
    cells = {c["case"]: c["valeur"] for c in _ok(s.call("liasse_fiscale", **ids, formulaire="2058-A"))["cases"]}
    assert cells["XN"] == after["resultat_fiscal"]
    assert _ok(s.call("detail_case_liasse", **ids, formulaire="2058-A", case="XN"))["source_zones"]


def test_crm_skill_scenario(mcp):
    s = mcp
    review = _ok(s.call("revue_crm", company_id=s.cid))
    text = str(review)
    with SessionLocal() as db:
        for p in db.query(CrmProspect).filter(CrmProspect.company_id == s.cid):
            assert not any(v and v in text for v in (p.email, p.telephone, p.contact_email)), "coordonnée dans la revue"
    target = next(o for o in review["opportunites_a_relancer"] if "aucune action prévue" in o["motifs"])
    task = dict(company_id=s.cid, titre="Appeler", echeance="2099-01-05", prospect_id=target["prospect_id"])
    _ok(s.call("creer_tache_crm", **task))
    _refused(s.call("creer_tache_crm", **task), "déjà ouverte")
    _refused(s.call("creer_tache_crm", company_id=s.cid, titre="x", echeance="2099-01-05"), "soit prospect_id")
    _refused(s.call("noter_echange_crm", company_id=s.cid, type_echange="appel", objet="x", date_echange="2099-01-01", prospect_id=target["prospect_id"]), "une fois passé")
    stages = review["pipeline"]["etapes"]
    won = next(e["etape_id"] for e in stages if e["nature"] == "gagnee")
    _refused(s.call("deplacer_opportunite_crm", company_id=s.cid, opportunite_id=target["opportunite_id"], etape_id=won), "gagnée ou perdue")
    after = _ok(s.call("revue_crm", company_id=s.cid))["opportunites_a_relancer"]
    assert not any(o["opportunite_id"] == target["opportunite_id"] and "aucune action prévue" in o["motifs"] for o in after)


def test_new_writes_refused_on_closed_year(mcp):
    s = mcp
    ids = dict(company_id=s.cid, fiscal_year_id=s.fid)
    with SessionLocal() as db:
        db.get(FiscalYear, s.fid).is_closed = True
        db.commit()
    try:
        for tool, args in (("comptabiliser_dotations", {}), ("comptabiliser_echeances_emprunt", {"emprunt_id": 1, "numeros": [1]}),
                           ("comptabiliser_icne", {"emprunt_id": 1}), ("enregistrer_retraitements_fiscaux", {"justification": "x", "reintegrations": 1})):
            _refused(s.call(tool, **ids, **args), "lôtur")
    finally:
        with SessionLocal() as db:
            db.get(FiscalYear, s.fid).is_closed = False
            db.commit()
    assert _ok(s.call("verifier_piste_audit", company_id=s.cid))["verification"]["is_intact"]


def test_import_skills_scenarios(mcp):
    """Un fichier incomplet s'analyse sans rien écrire, se complète par réglages, puis s'importe une seule fois."""
    s = mcp
    base = dict(company_id=s.cid)

    def adapt(kind, content, settings, **extra):
        call = dict(base, type_fichier=kind, contenu=content, **extra)
        first = _ok(s.call("analyser_fichier_import", **call))
        assert not first["pret_a_importer"] and first["valeurs_ajoutees"]
        ok, err = s.call("importer_fichier", **call)
        assert not ok and "date" in err  # une date ne s'invente pas
        call["reglages"] = settings
        ready = _ok(s.call("analyser_fichier_import", **call))
        assert ready["pret_a_importer"], ready["problemes"]
        return ready, call

    ready, call = adapt("PAIE", "Compte;Débit;Crédit\n641000;1234,00;\n421000;;1234,00\n", {"valeurs_par_defaut": {"date": "2025-10-31", "label": "Paie d'octobre"}}, fiscal_year_id=s.fid)
    done = _ok(s.call("importer_fichier", **call))
    entry = _ok(s.call("detail_ecriture", company_id=s.cid, ecriture_id=done["ecritures"][0]["id"]))
    assert entry["statut"] == "OUVERTE" and entry["date"] == "2025-10-31" and entry["lignes"][0]["libelle"] == "Paie d'octobre"
    _refused(s.call("importer_fichier", **call), "déjà enregistrée")
    _refused(s.call("analyser_fichier_import", company_id=s.cid, type_fichier="PAIE", contenu="a;b\n1;2"), "fiscal_year_id")

    ready, call = adapt("IMMOBILISATIONS", "Bien;Prix HT\nServeur d'import;4000\n", {"valeurs_par_defaut": {"date": "2025-10-01", "years": "4"}})
    assert ready["lignes"][0]["values"]["years"] == "4 ans" and ready["nombre"] == 1
    assert _ok(s.call("importer_fichier", **call))["creees"] == 1
    assert _ok(s.call("importer_fichier", **call))["deja_au_fichier"] == 1

    ready, call = adapt("BANQUE", "Libellé;Montant\nVIR IMPORT;77,00\nPRLV IMPORT;-7,00\n", {"valeurs_par_defaut": {"date": "2025-10-05"}})
    assert ready["total"] == 70 and ready["colonnes_retirees"] == []
    assert _ok(s.call("importer_fichier", **call))["ajoutees"] == 2
    assert _ok(s.call("importer_fichier", **call))["deja_importees"] == 2
    _refused(s.call("analyser_fichier_import", **dict(call, compte_banque="606000")), "512")
    assert _ok(s.call("verifier_piste_audit", company_id=s.cid))["verification"]["is_intact"]


def test_fec_skill_scenario(mcp):
    """Aucune nature d'anomalie n'est masquée par le nombre de brouillards."""
    s = mcp
    ids = dict(company_id=s.cid, fiscal_year_id=s.fid)
    before = _ok(s.call("controler_fec", **ids))
    assert before["errors_count"] == 0 and before["is_balanced"] and not before["dgfip_compliant"]
    drafts = _ok(s.call("rechercher_ecritures", **ids, statut="OUVERTE", limite=500))["ecritures"]
    assert before["warnings_by_type"]["BROUILLARD"]["count"] == len(drafts) > 15
    with SessionLocal() as db:  # une écriture validée ne se modifie plus : on en ajoute une, mal numérotée et mal imputée
        day = date(2025, 12, 30)
        db.add(JournalEntry(
            company_id=s.cid, fiscal_year_id=s.fid, journal_code="AC", journal_label="Achats", ecriture_num="AC-2025-00999", ecriture_date=day,
            piece_ref="", piece_date=day, label="Anomalies", status="VALIDE", valid_date=day,
            lines=[EntryLine(account_num="99X", account_label="?", line_label="x", debit=10, credit=0),
                   EntryLine(account_num="401000", account_label="Fournisseurs", line_label="x", debit=0, credit=9)],
        ))
        db.commit()
    after = _ok(s.call("controler_fec", **ids))
    assert any("déséquilibrée" in e for e in after["errors"]) and any("Rupture" in g for g in after["numbering_gaps"])
    assert {"BROUILLARD", "PIECE_REF_VIDE", "COMPTE_HORS_PCG"} <= set(after["warnings_by_type"])
