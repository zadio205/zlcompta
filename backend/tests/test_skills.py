"""Skills par mission (dossier skills/) : cohérence avec le serveur MCP et parcours complets sur le dossier de démonstration."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import TestClient as StarletteClient

from app.database import SessionLocal
from app.main import app
from app.mcp_server.server import build_http_app
from app.models import FiscalYear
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
