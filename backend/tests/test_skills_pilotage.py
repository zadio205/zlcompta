"""Skills de pilotage : échéances fiscales, trésorerie, évolution du résultat, dividendes.

Tout passe par le connecteur IA. Les montants attendus viennent du jeu de démonstration « SAS Atelier Pistache »
(app/seed.py) et sont recalculés à la main dans les commentaires.
"""
from datetime import date

import pytest

from test_skills import _ok, _refused, mcp  # noqa: F401 — `mcp` est une fixture


def _ids(s):
    return dict(company_id=s.cid, fiscal_year_id=s.fid)


def _codes(data):
    return {p["code"] for p in data["points_a_regler"]}


@pytest.fixture
def base(mcp):  # noqa: F811
    """Accès direct à la base pour poser un cas, remis en l'état après le test."""
    from app.database import SessionLocal
    from app.models import Company
    with SessionLocal() as db:
        company = db.get(Company, mcp.cid)
        kept = {name: getattr(company, name) for name in ("tva_regime", "creation_date", "legal_form", "tax_system")}
        yield db, company
        db.rollback()
        for name, value in kept.items():
            setattr(company, name, value)
        db.commit()


# --- Échéances fiscales --------------------------------------------------------

def _deadlines(s, start, days):
    return _ok(s.call("echeances_fiscales", company_id=s.cid, a_partir_du=start, jours=days))


def _due(data, code):
    return [e for e in data["echeances"] if e["code"] == code]


def test_december_deadlines_with_their_amounts(mcp):
    """Décembre 2025. IS 2024 : 185 000 + 1 200 = 186 200 € → 42 500 × 15 % + 143 700 × 25 % = 42 300 €, soit 10 575 € par acompte.
    TVA de novembre : 7 780 + 1 920 = 9 700 € collectée, rien à déduire."""
    data = _deadlines(mcp, "2025-12-01", 30)
    assert (data["du"], data["au"]) == ("2025-12-01", "2025-12-31")
    instalment = _due(data, "IS_ACOMPTE")[0]
    assert (instalment["date"], instalment["montant"], instalment["formulaire"]) == ("2025-12-15", 10575.0, "2571-SD")
    vat = _due(data, "TVA")[0]
    assert (vat["date"], vat["date_max"], vat["montant"], vat["autre_montant"] is not None) == ("2025-12-15", "2025-12-24", 9700.0, True)
    cfe = _due(data, "CFE_SOLDE")[0]
    assert (cfe["date"], cfe["montant"]) == ("2025-12-15", None)  # l'avis d'imposition n'est pas dans ZLCompta
    assert [e["date"] for e in data["echeances"]] == sorted(e["date"] for e in data["echeances"])
    assert data["total_connu"] == 20275.0 and data["non_couvertes"]


def test_first_instalment_uses_older_year_and_second_catches_up(mcp):
    """Exercice 2026. 15 mars (dimanche, donc le 16) : IS 2024 / 4 = 10 575 €. 15 juin : la moitié de l'IS 2025 moins 10 575 €.
    IS 2025 : 52 354,50 € → 6 375 + 9 854,50 × 25 % = 8 838,62 € : le premier acompte couvre déjà toute l'année.
    Résultat fiscal porté à 200 000 € : IS 45 750 €, donc 22 875 − 10 575 = 12 300 €, puis 11 437,50 € arrondis."""
    s = mcp

    def amounts():
        return {e["date"]: e["montant"] for e in _due(_deadlines(s, "2026-03-01", 200), "IS_ACOMPTE")}

    assert amounts() == {"2026-03-16": 10575.0, "2026-06-15": 0.0, "2026-09-15": 0.0}
    _ok(s.call("enregistrer_retraitements_fiscaux", **_ids(s), justification="test", reintegrations=148845.50))
    try:
        assert amounts() == {"2026-03-16": 10575.0, "2026-06-15": 12300.0, "2026-09-15": 11438.0}
    finally:
        _ok(s.call("enregistrer_retraitements_fiscaux", **_ids(s), justification="retour", reintegrations=1200))


def test_year_end_deadlines_move_to_the_next_working_day(mcp):
    """Clôture au 31/12/2025 : liasse le mardi 5 mai 2026 (+ 15 jours en ligne), solde d'IS le vendredi 15 mai 2026.
    Clôture au 31/12/2026 : 15 mai 2027 est un samedi et le 17 le lundi de Pentecôte, donc le 18.
    IS 2025 : 8 839 €, effacé par 1 200 + 7 560 + 1 000 = 9 760 € de crédits et réductions : les 4 500 € d'acomptes sont à restituer."""
    data = _deadlines(mcp, "2026-04-20", 40)
    filing, balance = _due(data, "LIASSE")[0], _due(data, "IS_SOLDE")[0]
    assert (filing["date"], filing["date_max"], filing["montant"]) == ("2026-05-05", "2026-05-20", None)
    assert (balance["date"], balance["montant"], balance["provisoire"]) == ("2026-05-15", 0.0, True)
    assert "4500.00 € à restituer" in balance["base"]
    later = _deadlines(mcp, "2027-04-20", 40)
    assert (_due(later, "LIASSE")[0]["date"], _due(later, "IS_SOLDE")[0]["date"]) == ("2027-05-04", "2027-05-18")


def test_unknown_reference_is_said_not_guessed(mcp, base):
    """2024 est le premier exercice tenu ici : sans IS de référence, aucun montant. Société créée en 2024 : aucun acompte."""
    unknown = _due(_deadlines(mcp, "2024-06-01", 30), "IS_ACOMPTE")[0]
    assert unknown["montant"] is None and "2023" in unknown["base"]
    db, company = base
    company.creation_date = date(2024, 1, 1)
    db.commit()
    assert _due(_deadlines(mcp, "2024-06-01", 30), "IS_ACOMPTE") == []


def test_simplified_vat_regime_no_longer_exists_in_2027(mcp, base):
    """LF 2025, art. 38 : plus de CA12 pour les exercices ouverts à compter du 1er janvier 2027."""
    db, company = base
    company.tva_regime = "CA12"
    db.commit()
    before = _deadlines(mcp, "2026-07-01", 30)
    assert [(e["code"], e["date"], e["montant"]) for e in before["echeances"]] == [("TVA_ACOMPTE", "2026-07-15", None)]
    after = _deadlines(mcp, "2027-05-01", 250)
    assert [(e["code"], e["date"]) for e in after["echeances"] if e["code"].startswith("TVA")] == [("TVA", "2027-05-04")]  # dernière CA12
    assert "REGIME_SIMPLIFIE_SUPPRIME" in _codes(after)


def test_deadlines_refuse_absurd_window(mcp):
    _refused(mcp.call("echeances_fiscales", company_id=mcp.cid, jours=0), "entre 1 et 400")


# --- Trésorerie ----------------------------------------------------------------

def _cash(s, start="2025-12-01", days=30):
    return _ok(s.call("prevision_tresorerie", company_id=s.cid, date_depart=start, jours=days))


def _point(data, code):
    return next(p for p in data["points_a_regler"] if p["code"] == code)


def test_cash_forecast_day_by_day(mcp):
    """1er décembre 2025, 30 jours. Banque : 151 512 + 31 950 (paie du 20/12 pas encore passée) = 183 462 €.
    01/12 factures fournisseurs échues 53 152,10. 15/12 AXA 1 850 ; prêt 549,12 + 18,50 = 567,62 ; TVA 9 700 ; IS 10 575 → 107 617,28.
    20/12 paie 31 950 → 75 667,28 (point bas) puis Groupe Lumière + 46 680. 25/12 Maison… + 11 520 → 133 867,28."""
    data = _cash(mcp)
    assert (data["solde_depart"], data["au"], data["solde_fin"]) == (183462.0, "2025-12-31", 133867.28)
    assert data["point_bas"] == {"date": "2025-12-20", "solde": 75667.28}
    assert (data["total_encaissements"], data["total_decaissements"]) == (58200.0, 107794.72)
    mid = {m["nature"]: m["montant"] for m in data["mouvements"] if m["date"] == "2025-12-15"}
    assert mid == {"FOURNISSEUR": -1850.0, "EMPRUNT": -567.62, "TVA": -9700.0, "IS_ACOMPTE": -10575.0}
    late = [m for m in data["mouvements"] if m["date"] == "2025-12-01"]
    assert round(sum(m["montant"] for m in late), 2) == -53152.10 and all(m["en_retard"] for m in late)


def test_late_clients_are_shown_but_not_counted(mcp):
    """Nordic doit 19 656 € depuis le 21/11/2025 : rien ne dit quand il paiera, la prévision ne compte pas dessus."""
    data = _cash(mcp)
    assert [(c["montant"], c["echeance"]) for c in data["clients_en_retard"]] == [(19656.0, "2025-11-21")]
    assert _point(data, "CLIENTS_EN_RETARD")["montant"] == 19656.0
    assert not [m for m in data["mouvements"] if m["montant"] == 19656.0]


def test_unlettered_payment_reduces_the_open_invoice(mcp):
    """Acompte de 6 680 € reçu de Groupe Lumière, non lettré : il reste 40 000 € à encaisser, pas 46 680."""
    s = mcp
    _ok(s.call("saisir_ecriture", **_ids(s), journal="BQ", date_ecriture="2025-11-28", piece_ref="VIR-ACPT", libelle="Acompte", lignes=[
        {"compte": "512000", "libelle": "Acompte", "debit": 6680}, {"compte": "411000", "libelle": "Acompte", "credit": 6680, "comp_aux_num": "C-LUMIERE"}]))
    data = _cash(s)
    assert (data["solde_depart"], data["solde_fin"]) == (190142.0, 133867.28)  # le total ne change pas : l'argent est seulement déjà là
    assert 40000.0 in [m["montant"] for m in data["mouvements"]]
    assert "BROUILLARD" in _codes(data)


def test_debts_without_date_and_bank_gaps_are_reported(mcp, base):
    from datetime import datetime

    from app.models import BankConnection, BankTransaction
    s = mcp
    _ok(s.call("saisir_ecriture", **_ids(s), journal="OD", date_ecriture="2025-11-30", piece_ref="PAIE-NOV", libelle="Paie", lignes=[
        {"compte": "641000", "libelle": "Paie", "debit": 5000}, {"compte": "421000", "libelle": "Paie", "credit": 5000}]))
    data = _cash(s)
    assert data["solde_banque"] is None  # les connexions de démonstration sont simulées : leur solde n'est pas une preuve
    assert data["solde_fin"] == 133867.28 and _point(data, "DETTES_SANS_ECHEANCE")["montant"] == 5000.0
    db, _company = base
    connection = db.query(BankConnection).filter(BankConnection.company_id == s.cid).first()
    connection.mode, connection.last_sync_at = "LIVE", datetime(2025, 12, 1, 8)
    db.add(BankTransaction(company_id=s.cid, source_channel="CSV", external_id="x1", dedup_hash="x1", booking_date=date(2025, 11, 29), label="Frais", amount_cents=-4200))
    db.commit()
    data = _cash(s)
    assert data["solde_banque"]["montant"] == 109450.0 and _point(data, "ECART_BANQUE")["montant"] == -80692.0  # 109 450 − 190 142
    assert _point(data, "MOUVEMENTS_BANCAIRES_NON_SAISIS")["montant"] == -42.0


def test_year_without_opening_entry_still_starts_from_the_real_balance(mcp):
    """Au 5 janvier 2026, 2026 n'a pas d'à-nouveaux : le solde repart de 2025, pas de zéro."""
    data = _cash(mcp, "2026-01-05", 10)
    assert data["solde_depart"] == 158192.0  # 151 512 + 6 680
    assert "A_NOUVEAUX_ABSENTS" in _codes(data)
    _refused(mcp.call("prevision_tresorerie", company_id=mcp.cid, jours=400), "entre 1 et 180")


def test_leasing_rent_is_paid_with_vat(mcp, base):
    """Loyer de 400 € HT le 10 de chaque mois, TVA 20 % : 480 € sortent de la banque."""
    from app.models import LeasingContract
    db, company = base
    contract = LeasingContract(company_id=company.id, name="Utilitaire", lessor="Bail Auto", start_date=date(2025, 6, 10), duration_months=36, monthly_rent_ht=400.0, tva_rate=20.0)
    db.add(contract)
    db.commit()
    try:
        rents = [(m["date"], m["montant"]) for m in _cash(mcp)["mouvements"] if m["nature"] == "CREDIT_BAIL"]
        assert rents == [("2025-12-10", -480.0)]
    finally:
        db.delete(contract)
        db.commit()


# --- Évolution du résultat ------------------------------------------------------

@pytest.fixture(scope="module")
def fresh(mcp):  # noqa: F811
    """Retire les deux écritures posées par les tests de trésorerie."""
    from app.database import SessionLocal
    from app.models import JournalEntry
    with SessionLocal() as db:
        for entry in db.query(JournalEntry).filter(JournalEntry.company_id == mcp.cid, JournalEntry.piece_ref.in_(("VIR-ACPT", "PAIE-NOV"))):
            db.delete(entry)
        db.commit()
    return mcp


def _change(s, **more):
    return _ok(s.call("evolution_resultat", **_ids(s), **more))


def test_result_change_adds_up_and_ranks_the_causes(fresh):
    """2024 : 185 000 € de résultat. 2025 : 226 490 − 175 335,50 = 51 154,50 €, soit − 133 845,50 €."""
    data = _change(fresh)
    assert (data["resultat"], data["resultat_precedent"], data["variation"]) == (51154.50, 185000.0, -133845.50)
    effects = {f["famille"]: f["effet"] for f in data["familles"]}
    assert effects["Chiffre d'affaires"] == 41490.0 and effects["Personnel"] == -127800.0
    assert round(sum(effects.values()), 2) == data["variation"] == round(sum(a["effet"] for a in data["comptes"]), 2)
    assert [f["effet"] for f in data["familles"]] == sorted(effects.values())  # ce qui fait le plus baisser d'abord
    assert (data["comptes"][0]["compte"], data["comptes"][0]["effet"]) == ("641000", -90000.0)


def test_result_change_warns_when_the_comparison_is_not_fair(fresh):
    """2024 ne contient aucune charge, et les amortissements de 2025 ne sont pas passés : la baisse affichée n'en est pas une preuve."""
    data = _change(fresh)
    assert {"PRECEDENT_SANS_CHARGES", "DOTATIONS_ABSENTES"} <= _codes(data)


def test_result_change_compares_the_same_months(fresh):
    """Au 30 juin 2025 : 114 120 − 21 985,50 − 63 900 = 28 234,50 €, face au 1er semestre 2024 (facture du 15 juin)."""
    data = _change(fresh, jusqu_au="2025-06-30")
    assert (data["du"], data["au"], data["precedent_du"], data["precedent_au"]) == ("2025-01-01", "2025-06-30", "2024-01-01", "2024-06-30")
    assert (data["resultat"], data["resultat_precedent"]) == (28234.50, 185000.0)
    assert _change(fresh, jusqu_au="2025-02-28")["precedent_au"] == "2024-02-29"  # fin de mois contre fin de mois


def test_result_change_needs_two_years(fresh):
    s = fresh
    first = next(f for c in s.api.get("/api/companies").json() if c["id"] == s.cid for f in c["fiscal_years"] if f["millesime"] == 2024)
    _refused(s.call("evolution_resultat", company_id=s.cid, fiscal_year_id=first["id"]), "précédent")
    empty = next(f for c in s.api.get("/api/companies").json() if c["id"] == s.cid for f in c["fiscal_years"] if f["millesime"] == 2026)
    _refused(s.call("evolution_resultat", company_id=s.cid, fiscal_year_id=empty["id"]), "aucun produit ni charge")


# --- Dividendes ------------------------------------------------------------------

def _dividends(s, **more):
    return _ok(s.call("dividendes_possibles", **_ids(s), **more))


@pytest.fixture
def no_credit(fresh, base):
    """Sans crédit d'impôt : IS 2025 = 8 839 €, que les comptes ne portent pas encore."""
    from app.models import TaxFormAdjustment
    db, _company = base
    row = db.query(TaxFormAdjustment).filter(TaxFormAdjustment.fiscal_year_id == fresh.fid).one()
    names = ("depenses_cir_personnel", "depenses_cir_amort", "depenses_cii_pme", "dons_mecenat")
    kept = {n: getattr(row, n) for n in names}
    for n in names:
        setattr(row, n, 0.0)
    db.commit()
    yield fresh
    for n, v in kept.items():
        setattr(row, n, v)
    db.commit()


def test_dividend_ceiling_from_profit_and_retained_earnings(fresh):
    """51 154,50 + report à nouveau 36 000 = 87 154,50 €. Réserve légale déjà au plafond (8 000 = 10 % de 80 000).
    Capitaux propres 175 154,50 − capital 80 000 − réserve légale 8 000 = 87 154,50 € : même plafond."""
    data = _dividends(fresh)
    assert (data["maximum"], data["resultat_retenu"], data["report_a_nouveau"], data["reserve_legale_a_doter"]) == (87154.50, 51154.50, 36000.0, 0.0)
    assert data["plafond_capitaux_propres"] == 87154.50
    assert data["date_limite_paiement"] == "2026-09-30"
    assert "COMPTES_PROVISOIRES" in _codes(data)


def test_unbooked_corporate_tax_lowers_the_ceiling(no_credit):
    """L'IS de 8 839 € n'est pas en charge : le maximum tombe à 78 315,50 €."""
    data = _dividends(no_credit)
    assert (data["is_non_comptabilise"], data["resultat_retenu"], data["maximum"]) == (8839.0, 42315.50, 78315.50)
    assert "IS_NON_COMPTABILISE" in _codes(data)


def test_net_received_by_each_shareholder(fresh):
    """20 000 € : 31,4 % de prélèvement forfaitaire depuis 2026 (12,8 + 18,6). 13 000 → 8 918 € nets, 7 000 → 4 802 € nets."""
    simulation = _dividends(fresh, montant=20000)["simulation"]
    assert (simulation["possible"], simulation["prelevements"], simulation["net"]) == (True, 6280.0, 13720.0)
    assert [(a["associe"], a["brut"], a["net"]) for a in simulation["associes"]] == [("Sophie Laurent", 13000.0, 8918.0), ("Marc Vidal", 7000.0, 4802.0)]
    refused = _dividends(fresh, montant=90000)["simulation"]
    assert refused["possible"] is False and refused["depassement"] == 2845.50


def test_dividends_after_a_loss_come_only_from_reserves(fresh):
    """Perte de 48 845,50 € (100 000 € de charge en plus) : le report à nouveau de 36 000 € ne la couvre pas, rien à distribuer."""
    s = fresh
    _ok(s.call("saisir_ecriture", **_ids(s), journal="OD", date_ecriture="2025-12-31", piece_ref="PERTE", libelle="Perte", lignes=[
        {"compte": "654000", "libelle": "Perte", "debit": 100000}, {"compte": "411000", "libelle": "Perte", "credit": 100000}]))
    data = _dividends(s)
    assert (data["resultat_retenu"], data["maximum"]) == (-48845.50, 0.0)
    assert "PERTE" in _codes(data)
    from app.database import SessionLocal
    from app.models import JournalEntry
    with SessionLocal() as db:
        db.delete(db.query(JournalEntry).filter(JournalEntry.company_id == s.cid, JournalEntry.piece_ref == "PERTE").one())
        db.commit()


def test_dividend_rules_by_legal_form(fresh, base):
    """SARL : au-delà de 10 % du capital, le gérant majoritaire paie des cotisations. Entreprise individuelle : pas de dividendes."""
    db, company = base
    company.legal_form = "SARL"
    db.commit()
    point = _point(_dividends(fresh), "COTISATIONS_GERANT_MAJORITAIRE")
    assert point["montant"] == 8000.0
    company.legal_form = "EI"
    db.commit()
    _refused(fresh.call("dividendes_possibles", **_ids(fresh)), "sociétés")


def test_vat_due_refuses_the_simplified_regime_from_2027(base, fresh):
    """Un exercice 2027 encore en CA12 : l'outil dit de changer de régime au lieu de donner un montant annuel."""
    from app.models import FiscalYear
    db, company = base
    company.tva_regime = "CA12"
    year = FiscalYear(company_id=company.id, label="Exercice 2027", millesime=2027, start_date=date(2027, 1, 1), end_date=date(2027, 12, 31))
    db.add(year)
    db.commit()
    try:
        _refused(fresh.call("tva_a_payer", company_id=company.id, fiscal_year_id=year.id), "supprimé")
    finally:
        db.delete(year)
        db.commit()


def test_old_or_incomplete_books_are_said(fresh):
    """2026 n'a ni écriture ni à-nouveaux : la banque n'est plus suivie depuis un an, et le capital manque au passif."""
    s = fresh
    data = _cash(s, "2026-12-29")
    assert _point(data, "BANQUE_PAS_A_JOUR")["derniere_ecriture"] == "2025-12-20"
    assert "BANQUE_PAS_A_JOUR" not in _codes(_cash(s))
    year = next(f for c in s.api.get("/api/companies").json() if c["id"] == s.cid for f in c["fiscal_years"] if f["millesime"] == 2026)
    empty = _ok(s.call("dividendes_possibles", company_id=s.cid, fiscal_year_id=year["id"]))
    assert "CAPITAL_ABSENT_DES_COMPTES" in _codes(empty) and "CAPITAL_ABSENT_DES_COMPTES" not in _codes(_dividends(s))
