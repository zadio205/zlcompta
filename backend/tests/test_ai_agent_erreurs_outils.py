"""Une erreur métier d'un outil de l'agent est renvoyée au modèle ({"error": ...}) au lieu d'interrompre le tour."""
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Company
from app.services import ai_agent


def test_ecriture_desequilibree_renvoie_une_erreur_au_modele():
    with TestClient(app):
        pass
    db = SessionLocal()
    try:
        company = db.query(Company).order_by(Company.id).first()
        fy = next(f for f in company.fiscal_years if not f.is_closed)
        res = ai_agent.execute_agent_tool(db, company, fy, "create_journal_entry", {
            "journal_code": "OD", "ecriture_date": fy.start_date.isoformat(), "label": "Test déséquilibre",
            "lines": [{"account_num": "606400", "debit": 100.0, "credit": 0.0}, {"account_num": "401000", "debit": 0.0, "credit": 90.0}],
        }, [])
        assert "error" in res and not res.get("ok")
        res2 = ai_agent.execute_agent_tool(db, company, fy, "create_journal_entry", {"journal_code": "OD", "lines": "pas une liste"}, [])
        assert "error" in res2
    finally:
        db.rollback()
        db.close()


def test_appel_identique_deja_refuse_n_est_pas_rejoue(monkeypatch):
    """Un petit modèle local qui répète le même appel en échec reçoit une consigne au lieu d'une nouvelle exécution."""
    appels = []

    def faux_outil(db, company, fy, name, args, ui_actions):
        appels.append(name)
        return {"error": "Écriture déséquilibrée"}

    monkeypatch.setattr(ai_agent, "execute_agent_tool", faux_outil)
    refus: dict = {}
    args = {"journal_code": "AC", "lines": [{"account_num": "401000", "debit": 120.0, "credit": 0.0}]}
    r1 = ai_agent._guarded_agent_tool(None, None, None, "create_journal_entry", args, [], refus)
    r2 = ai_agent._guarded_agent_tool(None, None, None, "create_journal_entry", dict(args), [], refus)
    assert r1["error"] == "Écriture déséquilibrée"
    assert "déjà refusé" in r2["error"] and appels == ["create_journal_entry"]
    # un appel corrigé est bien exécuté
    ai_agent._guarded_agent_tool(None, None, None, "create_journal_entry", {**args, "journal_code": "OD"}, [], refus)
    assert len(appels) == 2


def test_agent_refuse_une_ecriture_hors_exercice():
    with TestClient(app):
        pass
    db = SessionLocal()
    try:
        company = db.query(Company).order_by(Company.id).first()
        fy = next(f for f in company.fiscal_years if not f.is_closed)
        lignes = [{"account_num": "606400", "debit": 100.0, "credit": 0.0}, {"account_num": "401000", "debit": 0.0, "credit": 100.0}]
        hors = fy.start_date.replace(year=fy.start_date.year - 3).isoformat()
        res = ai_agent.execute_agent_tool(db, company, fy, "create_journal_entry", {"journal_code": "AC", "ecriture_date": hors, "label": "x", "lines": lignes}, [])
        assert "hors de l'exercice" in res.get("error", "")
        res2 = ai_agent.execute_agent_tool(db, company, fy, "create_journal_entry", {"journal_code": "AC", "ecriture_date": "31/02/2026", "label": "x", "lines": lignes}, [])
        assert "invalide" in res2.get("error", "")
    finally:
        db.rollback()
        db.close()


def test_prorata_cca_calcule_par_l_application():
    from datetime import date
    from app.services.ai_agent import prorata_exercice_suivant

    r = prorata_exercice_suivant(1200.0, date(2026, 10, 1), date(2027, 9, 30), date(2026, 12, 31))
    assert (r["unite"], r["n_total"], r["n_apres"], r["montant"]) == ("mois", 12, 9, 900.0)
    # Période entièrement close avant la clôture : rien à reporter.
    assert prorata_exercice_suivant(600.0, date(2026, 1, 1), date(2026, 6, 30), date(2026, 12, 31))["montant"] == 0
    # Période en cours de mois : prorata en jours.
    r = prorata_exercice_suivant(365.0, date(2026, 12, 17), date(2027, 12, 16), date(2026, 12, 31))
    assert r["unite"] == "jours" and r["montant"] == 350.0


def test_part_cca_explicite_non_recalculee(monkeypatch):
    """« dont 10 mois sur l'exercice suivant » : la part donnée prime sur une période reconstruite par le modèle."""
    import app.services.ai_agent as ag

    vus = {}

    def faux_post(**kw):
        vus.update(kw)
        return {"ecriture_num": "OD-X"}

    monkeypatch.setattr(ag, "post_revision_od_for_account", faux_post)

    class FY:
        id, label = 1, "2026"
        from datetime import date as _d
        start_date, end_date, is_closed = _d(2026, 1, 1), _d(2026, 12, 31), False

    class Co:
        id = 1

    # Part donnée cohérente avec la période : acceptée.
    args = {"od_type": "CCA", "account_num": "618100", "amount_ht": 7500, "label": "CCA",
            "montant_total": 9000, "debut_periode": "2026-11-01", "duree_mois": 12}
    res = ag._execute_agent_tool(None, Co(), FY(), "post_revision_od", args, [])
    assert res.get("ok") and vus["amount_ht"] == 7500
    # Part donnée contredite par la période : rien n'est passé.
    vus.clear()
    args = {"od_type": "CCA", "account_num": "616000", "amount_ht": 1000, "label": "CCA",
            "montant_total": 1200, "debut_periode": "2026-10-01", "fin_periode": "2026-12-31"}
    res = ag._execute_agent_tool(None, Co(), FY(), "post_revision_od", args, [])
    assert "Incohérence" in res.get("error", "") and not vus
    # Sans période, la part donnée est passée telle quelle.
    args = {"od_type": "CCA", "account_num": "616000", "amount_ht": 480, "label": "CCA", "montant_total": 720}
    res = ag._execute_agent_tool(None, Co(), FY(), "post_revision_od", args, [])
    assert res.get("ok") and vus["amount_ht"] == 480
