"""Un gros dossier reste rapide : le nombre de lectures en base ne dépend pas du nombre d'écritures."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from app.database import SessionLocal, engine
from app.main import app
from app.models import JournalEntry
from app.schemas import JournalEntryOut
from helpers import new_company, post_entry

SCREENS = [
    "entries", "trial-balance", "general-ledger", "auxiliary-balance", "financial-statements", "banking/state", "forensic",
    "fec/validate", "continuous", "tax-forms", "v3/revision", "v3/anomalies", "v3/analytics", "v3/crm", "v3/loans",
    "v3/fec-post-import-suggestions", "v3/revision/tva/cadrage", "v3/revision/tva/periodic", "edi/tva",
]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _post_sales(client, cid, fy_id, count):
    for n in range(count):
        day = f"2025-{n % 12 + 1:02d}-10"
        post_entry(client, cid, fy_id, day, [("411000", 120.0, "C1"), ("706000", -100.0), ("445710", -20.0)], piece_ref=f"V{n}")
        post_entry(client, cid, fy_id, day, [("512000", 120.0), ("411000", -120.0, "C1")], piece_ref=f"R{n}")


def _count_reads(client, cid, fy_id, screen):
    seen = []

    def on_execute(_conn, _cur, statement, *_):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", on_execute)
    try:
        res = client.get(f"/api/companies/{cid}/{screen}?fiscal_year_id={fy_id}")
    finally:
        event.remove(engine, "before_cursor_execute", on_execute)
    assert res.status_code == 200, res.text
    return len(seen)


def test_reads_do_not_grow_with_entries(client):
    counts = []
    for sales in (12, 24):
        company = new_company(client)
        cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
        _post_sales(client, cid, fy_id, sales)
        for screen in SCREENS:  # premier passage : créations faites une seule fois
            client.get(f"/api/companies/{cid}/{screen}?fiscal_year_id={fy_id}")
        counts.append({s: _count_reads(client, cid, fy_id, s) for s in SCREENS})
    small, large = counts
    assert {s: (small[s], large[s]) for s in SCREENS if large[s] > small[s]} == {}


def test_entries_list_matches_the_schema(client):
    """La liste rapide rend exactement ce que rendrait le schéma, dans le même ordre."""
    company = new_company(client)
    cid, fy_id = company["id"], company["fiscal_years"][0]["id"]
    _post_sales(client, cid, fy_id, 3)
    rows = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}").json()
    with SessionLocal() as db:
        entries = (
            db.query(JournalEntry)
            .filter(JournalEntry.company_id == cid)
            .order_by(JournalEntry.ecriture_date.desc(), JournalEntry.id.desc())
            .all()
        )
        assert rows == [JournalEntryOut.model_validate(e).model_dump(mode="json") for e in entries]
    other_journal = client.get(f"/api/companies/{cid}/entries?fiscal_year_id={fy_id}&journal_code=VE").json()
    assert other_journal == []
