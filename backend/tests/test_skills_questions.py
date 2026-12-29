"""Skills qui répondent à une question : retrouver une facture, TVA à payer, résultat fiscal, liasse et annexe.

Tout passe par le connecteur IA, comme un assistant. Les montants attendus viennent du jeu de démonstration
« SAS Atelier Pistache » (app/seed.py) et sont recalculés à la main dans les commentaires.
"""
from test_skills import _ok, _refused, mcp  # noqa: F401 — `mcp` est une fixture


def _ids(s):
    return dict(company_id=s.cid, fiscal_year_id=s.fid)


def _find(s, **criteria):
    return _ok(s.call("rechercher_factures", company_id=s.cid, **criteria))


# --- Retrouver une facture ---------------------------------------------------

def test_supplier_invoice_found_by_amount_and_name(mcp):
    """« Trouve la facture EDF de 1 704,60 € » : 1 420,50 HT + 20 %."""
    found = _find(mcp, montant=1704.60, tiers="edf")
    assert found["total"] == 1
    invoice = found["factures"][0]
    assert (invoice["sens"], invoice["numero"], invoice["date"]) == ("FOURNISSEUR", "ACH-002", "2025-02-12")
    assert (invoice["ht"], invoice["tva"], invoice["ttc"]) == (1420.50, 284.10, 1704.60)
    assert invoice["montant_trouve"] == "TTC" and invoice["ecriture_id"]


def test_invoice_found_by_net_amount_and_by_client_without_accents(mcp):
    """Le montant donné est souvent le HT : la réponse dit lequel correspond."""
    invoice = _find(mcp, montant=27650, tiers="batiment durable")["factures"][0]
    assert (invoice["sens"], invoice["numero"], invoice["montant_trouve"], invoice["ttc"]) == ("CLIENT", "FA-2025-008", "HT", 33180.0)
    assert {f["numero"] for f in _find(mcp, tiers="Groupe Lumière", sens="CLIENT")["factures"]} == {"FA-2025-001", "FA-2025-005", "FA-2025-010"}


def test_same_amount_twice_returns_both_invoices(mcp):
    """Deux factures identiques : c'est à l'utilisateur de choisir, aucune n'est cachée."""
    found = _find(mcp, montant=1548, tiers="Transport Express")
    assert {f["numero"] for f in found["factures"]} == {"ACH-008", "ACH-008B"}


def test_payment_is_not_an_invoice_and_unlettered_is_not_unpaid(mcp):
    s = mcp
    found = _find(s, montant=22140)
    assert [f["numero"] for f in found["factures"]] == ["FA-2025-001"]  # pas l'encaissement VIR-FA-2025-001
    assert found["factures"][0]["reglement"] == {"etat": "NON_LETTREE", "dates": []}
    lines = _ok(s.call("rechercher_ecritures", **_ids(s), texte="FA-2025-001"))["ecritures"]
    group = [l["ligne_id"] for e in lines for l in e["lignes"] if l["compte"] == "411000"]
    _ok(s.call("lettrer", company_id=s.cid, ligne_ids=group))
    assert _find(s, montant=22140)["factures"][0]["reglement"] == {"etat": "LETTREE", "dates": ["2025-02-05"]}


def test_nothing_found_offers_near_misses_without_calling_them_a_match(mcp):
    found = _find(mcp, montant=1700, tiers="EDF")
    assert found["total"] == 0 and found["factures"] == []
    assert found["proches"][0]["numero"] == "ACH-002"
    other = _find(mcp, montant=1704.60, tiers="Orange")
    assert other["total"] == 0 and other["proches"][0]["numero"] == "ACH-002"


def test_document_not_yet_booked_is_found_too(mcp):
    """Une facture déposée mais pas encore saisie existe : « introuvable » serait faux."""
    s = mcp
    from app.database import SessionLocal
    from app.models import GedDocument
    with SessionLocal() as db:
        db.add(GedDocument(company_id=s.cid, fiscal_year_id=s.fid, filename="orange-mars.pdf", file_path="x", category="FACTURE",
                           ocr_summary='{"supplier_name": "Orange Business", "invoice_number": "OR-77", "issue_date": "2025-03-04", "amount_ht": 50, "amount_tva": 10, "amount_ttc": 60}'))
        db.commit()
    found = _find(s, montant=60, tiers="orange")
    assert found["total"] == 0
    assert [(p["fichier"], p["numero"], p["ttc"]) for p in found["pieces_non_saisies"]] == [("orange-mars.pdf", "OR-77", 60.0)]


def test_invoice_search_needs_a_criterion(mcp):
    _refused(mcp.call("rechercher_factures", company_id=mcp.cid), "au moins")


# --- TVA à payer --------------------------------------------------------------

def _vat(s, period, **more):
    return _ok(s.call("tva_a_payer", **_ids(s), periode=period, **more))


def test_vat_due_for_a_month(mcp):
    """Octobre 2025 : 16 380 × 20 % = 3 276,00 collectée ; 348,00 + 1 260,00 = 1 608,00 déductible ; reste 1 668 €."""
    vat = _vat(mcp, "2025-10")
    assert (vat["du"], vat["au"], vat["periode_terminee"], vat["formulaire"]) == ("2025-10-01", "2025-10-31", True, "CA3 (3310-CA3-SD)")
    assert (vat["tva_collectee"], vat["tva_deductible"], vat["credit_reporte"]) == (3276.0, 1608.0, 0.0)
    assert (vat["a_payer"], vat["credit_a_reporter"]) == (1668, 0)
    assert vat["deja_declaree"] is None


def test_vat_answer_shows_the_other_due_date_rule_for_services(mcp):
    """Le dossier vend des prestations (706) : sans option pour les débits, la TVA suit les encaissements."""
    vat = _vat(mcp, "2025-10")
    assert vat["exigibilite"] == "DEBITS"
    assert vat["autre_exigibilite"]["exigibilite"] == "ENCAISSEMENTS"
    assert vat["autre_exigibilite"]["a_payer"] != vat["a_payer"]
    assert "EXIGIBILITE_A_CONFIRMER" in {p["code"] for p in vat["points_a_regler"]}
    chosen = _vat(mcp, "2025-10", exigibilite="ENCAISSEMENTS")
    assert chosen["a_payer"] == vat["autre_exigibilite"]["a_payer"]
    assert "EXIGIBILITE_A_CONFIRMER" not in {p["code"] for p in chosen["points_a_regler"]}


def test_vat_credit_of_previous_month_left_unbooked_is_reported(mcp):
    """Août 2025 : aucune vente, 258 + 258 = 516 € déductibles, donc un crédit. Sans OD de TVA, septembre ne le reprend pas : il faut le dire."""
    assert (_vat(mcp, "2025-08")["a_payer"], _vat(mcp, "2025-08")["credit_a_reporter"]) == (0, 516)
    september = _vat(mcp, "2025-09")
    assert september["credit_reporte"] == 0
    point = next(p for p in september["points_a_regler"] if p["code"] == "CREDIT_PRECEDENT_NON_REPORTE")
    assert point["montant"] == 516.0


def test_vat_of_a_declared_period_tells_what_changed_since(mcp):
    s = mcp
    lock = s.api.post(f"/api/companies/{s.cid}/v3/revision/tva/lock-period", json={"fiscal_year_id": s.fid, "period_code": "M10"})
    assert lock.status_code == 200, lock.text
    try:
        declared = _vat(s, "2025-10")["deja_declaree"]
        assert (declared["tva_nette"], declared["ecart"]) == (1668.0, 0.0)
    finally:
        assert s.api.delete(f"/api/companies/{s.cid}/v3/revision/tva/lock-period/{lock.json()['id']}").status_code == 200


def test_vat_question_on_a_file_without_monthly_return(mcp):
    """Franchise : rien à déclarer. Régime simplifié : pas de TVA « du mois », mais une déclaration annuelle."""
    from app.database import SessionLocal
    from app.models import Company
    s = mcp

    def regime(value):
        with SessionLocal() as db:
            db.get(Company, s.cid).tva_regime = value
            db.commit()

    try:
        regime("FRANCHISE")
        _refused(s.call("tva_a_payer", **_ids(s), periode="2025-10"), "franchise")
        regime("CA12")
        _refused(s.call("tva_a_payer", **_ids(s), periode="2025-10"), "ANNUEL")
        assert _vat(s, "ANNUEL")["formulaire"].startswith("CA12")
        regime("CA3_TRIMESTRIEL")
        _refused(s.call("tva_a_payer", **_ids(s), periode="2025-10"), "trimestre")
        assert _vat(s, "T4")["au"] == "2025-12-31"
    finally:
        regime("CA3_MENSUEL")


# --- Résultat fiscal ------------------------------------------------------------

def test_taxable_profit_is_explained_line_by_line(mcp):
    """Le passage se refait à la main : résultat comptable + impôt passé + réintégrations − déductions − déficits = résultat fiscal."""
    s = mcp
    before = _ok(s.call("liasse_fiscale", **_ids(s)))
    _ok(s.call("enregistrer_retraitements_fiscaux", **_ids(s), justification="amende 90 €, produit déjà imposé 40 €",
               reintegrations=before["retraitements"]["reintegrations_fiscales"] + 90, deductions=before["retraitements"]["deductions_fiscales"] + 40))
    _ok(s.call("saisir_ecriture", **_ids(s), journal="OD", date_ecriture="2025-12-31", piece_ref="IS", libelle="IS", lignes=[
        {"compte": "695000", "libelle": "IS", "debit": 1000}, {"compte": "444000", "libelle": "IS", "credit": 1000}]))
    after = _ok(s.call("liasse_fiscale", **_ids(s)))
    steps = {l["code"]: l["montant"] for l in after["passage"]}
    net = _ok(s.call("etats_financiers", **_ids(s)))["compte_de_resultat"]["resultat_net"]
    assert steps["RESULTAT_COMPTABLE"] == net and steps["IMPOT_COMPTABILISE"] == 1000
    assert after["resultat_fiscal"] == round(before["resultat_fiscal"] + 50, 2)
    assert steps["RESULTAT_FISCAL"] == after["resultat_fiscal"]
    assert round(sum(v for k, v in steps.items() if k != "RESULTAT_FISCAL"), 2) == after["resultat_fiscal"]


def test_owner_pay_is_added_back_for_a_sole_trader(mcp):
    """À l'impôt sur le revenu, la rémunération de l'exploitant (644) n'est pas une charge."""
    from app.database import SessionLocal
    from app.models import Company
    s = mcp
    with SessionLocal() as db:
        db.get(Company, s.cid).tax_system = "IR"
        db.commit()
    try:
        _ok(s.call("saisir_ecriture", **_ids(s), journal="OD", date_ecriture="2025-12-30", piece_ref="EXPL", libelle="Exploitant", lignes=[
            {"compte": "644000", "libelle": "Exploitant", "debit": 500}, {"compte": "467000", "libelle": "Exploitant", "credit": 500}]))
        steps = {l["code"]: l["montant"] for l in _ok(s.call("liasse_fiscale", **_ids(s)))["passage"]}
        assert steps["REMUNERATION_EXPLOITANT"] == 500
        assert round(sum(v for k, v in steps.items() if k != "RESULTAT_FISCAL"), 2) == steps["RESULTAT_FISCAL"]
    finally:
        with SessionLocal() as db:
            db.get(Company, s.cid).tax_system = "IS"
            db.commit()


# --- Annexe ----------------------------------------------------------------------

def _annex(s):
    return _ok(s.call("annexe_comptable", **_ids(s)))


def _table(annex, name):
    return {row[0]: row[1:] for row in annex["tableaux"][name]["lignes"]}


def _points(answer):
    return {p["code"]: p for p in answer["points_a_regler"]}


def test_annex_never_invents_a_debt_schedule(mcp):
    """Le tableau du prêt (23 188 € restants) ne justifie pas le 164 (22 880 €) : l'échéance reste à préciser, rien n'est réparti au forfait."""
    annex = _annex(mcp)
    debts = _table(annex, "dettes")
    assert debts["Emprunts et dettes financières, échéance à préciser"][1:] == ["À préciser"] * 3
    assert debts["TOTAL DES DETTES"][1:] == ["À préciser"] * 3
    assert "ECHEANCES_A_PRECISER" in _points(annex)


def test_annex_takes_debt_maturities_from_the_loan_schedule(mcp):
    """Prêt soldé par son tableau : 72 échéances de 100 € dont 0 payée au 31/12/2025, soit 1 200 à un an, 4 800 de un à cinq ans, 1 200 au-delà."""
    from app.database import SessionLocal
    from app.models import EntryLine, JournalEntry, Loan
    s = mcp
    schedule = [{"installment": n, "due_date": f"{2026 + (n - 1) // 12}-{(n - 1) % 12 + 1:02d}-10", "principal_part": 100, "interest_part": 5} for n in range(1, 73)]
    with SessionLocal() as db:
        balance = -sum((l.debit or 0) - (l.credit or 0) for l in db.query(EntryLine).join(JournalEntry).filter(
            JournalEntry.company_id == s.cid, JournalEntry.fiscal_year_id == s.fid, EntryLine.account_num.like("164%")))
        db.query(Loan).filter(Loan.company_id == s.cid).delete()
        db.commit()
    created = s.api.post(f"/api/companies/{s.cid}/v3/loans", json=dict(
        name="Prêt machine", lender="Banque", principal=7200, annual_rate=4, duration_months=72, start_date="2025-12-31", account_loan="164000", custom_schedule=schedule))
    assert created.status_code == 200, created.text
    _ok(s.call("saisir_ecriture", **_ids(s), journal="OD", date_ecriture="2025-12-31", piece_ref="PRET", libelle="Prêt", lignes=[
        {"compte": "164000", "libelle": "Prêt", "debit": round(balance - 7200, 2)}, {"compte": "467000", "libelle": "Prêt", "credit": round(balance - 7200, 2)}]))
    annex = _annex(s)
    rows = _table(annex, "dettes")
    assert [c.replace("\u202f", " ") for c in rows["Emprunts, d'après leur tableau (16x)"]] == ["7 200,00 €", "1 200,00 €", "4 800,00 €", "1 200,00 €"]
    assert "À préciser" not in rows["TOTAL DES DETTES"]
    assert "ECHEANCES_A_PRECISER" not in _points(annex)


def test_annex_tax_table_adds_up_once_tax_is_booked(mcp):
    """L'annexe reprend le même passage que la liasse, impôt comptabilisé compris."""
    s = mcp
    liasse = _ok(s.call("liasse_fiscale", **_ids(s)))
    rows = [r[0] for r in _annex(s)["tableaux"]["resultat_fiscal"]["lignes"]]
    assert liasse["passage"][1]["code"] == "IMPOT_COMPTABILISE"
    assert [step["libelle"] for step in liasse["passage"]] == rows[:len(liasse["passage"])]


def test_annex_totals_agree_with_the_balance_sheet(mcp):
    """Capitaux propres : les provisions réglementées (14) y sont aussi."""
    s = mcp
    _ok(s.call("saisir_ecriture", **_ids(s), journal="OD", date_ecriture="2025-12-31", piece_ref="DEROG", libelle="Dérogatoire", lignes=[
        {"compte": "687250", "libelle": "Dérogatoire", "debit": 700}, {"compte": "145000", "libelle": "Dérogatoire", "credit": 700}]))
    controls = _annex(s)["controles"]
    assert {c["libelle"] for c in controls} >= {"Immobilisations brutes", "Capitaux propres", "Dettes", "Chiffre d'affaires"}
    assert all(c["ecart"] == 0 for c in controls), controls


def test_annex_lists_what_the_accountant_must_confirm(mcp):
    """Des phrases types sont imprimées d'office : elles sont rendues à part, et celles que le dossier contredit deviennent un point à régler."""
    from app.database import SessionLocal
    from app.models import FixedAsset, TaxFormAdjustment
    s = mcp

    def headcount(n):
        with SessionLocal() as db:
            db.query(TaxFormAdjustment).filter(TaxFormAdjustment.fiscal_year_id == s.fid).one().effectif_moyen = n
            db.commit()

    annex = _annex(s)
    assert {a["note"] for a in annex["affirmations_a_confirmer"]} == {"1.2", "2.2", "5", "8.2", "8.3", "8.4"}
    # Le parc Mac Studio est en dérogatoire : linéaire en comptabilité, l'écart fiscal est au 145. La note 2.2 reste donc vraie.
    assert not {"EFFECTIF", "AMORTISSEMENT_NON_LINEAIRE"} & set(_points(annex))
    # Tableau 3.2 : 28 500 € de hausse des cumuls (8 000 + 20 500), aucune dotation passée en charge
    gap = _points(annex)["DOTATIONS_NON_CONCORDANTES"]
    assert (gap["variation_des_cumuls"], gap["dotations_en_charge"]) == (28500.0, 0.0)
    with SessionLocal() as db:
        asset = db.query(FixedAsset).filter(FixedAsset.company_id == s.cid, FixedAsset.name.like("Mobilier%")).one()
        asset.method = "DEGRESSIF"
        db.commit()
        assert _points(_annex(s))["AMORTISSEMENT_NON_LINEAIRE"]["biens"] == [asset.name]
        asset.method = "LINEAIRE"
        db.commit()
    headcount(0)
    try:
        assert "EFFECTIF" in _points(_annex(s))
    finally:
        headcount(8)


def test_printed_annex_contains_the_sentences_to_confirm(mcp):
    """Ce que l'outil demande de confirmer est bien ce que le PDF imprime."""
    import io
    import re

    from pypdf import PdfReader
    s = mcp
    pdf = s.api.get(f"/api/companies/{s.cid}/plaquette/pdf", params={"fiscal_year_id": s.fid, "codes": "PLAQUETTE-ANNEXE"})
    assert pdf.status_code == 200
    flat = lambda t: re.sub(r"\s+", "", t)  # noqa: E731
    text = flat("".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages))
    for claim in _annex(s)["affirmations_a_confirmer"]:
        assert flat(claim["texte"]) in text, claim


def test_headcount_can_be_recorded_and_is_never_assumed(mcp):
    """L'annexe et la 2058-C reprennent l'effectif saisi ; un enregistrement qui l'omet ne le met plus à 8."""
    s = mcp
    before = _ok(s.call("liasse_fiscale", **_ids(s)))["retraitements"]
    saved = _ok(s.call("enregistrer_retraitements_fiscaux", **_ids(s), justification="DSN de décembre", effectif_moyen=3))
    assert saved["apres"] == {"effectif_moyen": 3} and saved["avant"] == {"effectif_moyen": 8}
    assert _table(_annex(s), "personnel")["Effectif moyen salarié de l'exercice"] == ["3 ETP"]
    r = s.api.put(f"/api/companies/{s.cid}/tax-forms/adjustments", params={"fiscal_year_id": s.fid}, json={"reintegrations_fiscales": before["reintegrations_fiscales"]})
    assert r.status_code == 200 and r.json()["adjustments"]["effectif_moyen"] == 0
