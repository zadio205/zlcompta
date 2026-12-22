"""Raccourcis communs aux tests d'API."""
import random


def new_company(client, **fields) -> dict:
    """Dossier vierge créé par l'API, comme depuis l'interface."""
    payload = {"name": "Dossier de test", "siren": f"{random.randint(100000000, 799999999)}", "initial_millesime": 2025, **fields}
    res = client.post("/api/companies", json=payload)
    assert res.status_code == 200, res.text
    return res.json()


def entry_payload(fy_id: int, day: str = "2025-03-10", amount: float = 100.0, journal: str = "OD", **fields) -> dict:
    return {
        "fiscal_year_id": fy_id,
        "journal_code": journal,
        "ecriture_date": day,
        "piece_ref": "P1",
        "label": "Écriture de test",
        "lines": [
            {"account_num": "606400", "line_label": "Charge", "debit": amount, "credit": 0.0},
            {"account_num": "512000", "line_label": "Banque", "debit": 0.0, "credit": amount},
        ],
        **fields,
    }
