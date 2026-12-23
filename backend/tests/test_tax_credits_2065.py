"""La case 320 de la 2065 reprend le total de la 2069-RCI, quel que soit le circuit qui produit la liasse."""
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Company, FiscalYear
from app.services.liasse import LiasseBuilderService
from app.services.plaquette_cerfa import _compute_form_data_map


def _box(lines, key):
    return next(float(z["value"]) for z in lines if str(z[key]) == "320")


def test_box_320_equals_2069_rci():
    with TestClient(app) as api:
        company = next(c for c in api.get("/api/companies").json() if c["name"] == "SAS Atelier Pistache")
        cid, fid = company["id"], next(f["id"] for f in company["fiscal_years"] if f["millesime"] == 2025)
        taxes = api.get(f"/api/companies/{cid}/tax-forms", params={"fiscal_year_id": fid}).json()
        # CIR (15 000 x 1,40 + 2 400 x 1,75) x 30 % + CII 5 000 x 20 % + mécénat 2 000 x 60 %
        expected = 7560 + 1000 + 1200
        assert next(f["amount_due"] for f in taxes["forms"] if f["code"] == "2069-RCI-SD") == expected

        builder = LiasseBuilderService()
        with SessionLocal() as db:
            _pivot, report, _c, _f = builder.build_from_company_db(db, cid, fid)
            fields = next(f["fields"] for f in report["forms_ui"] if f["form_code"] == "2065-SD")
            assert next(z["effective_value"] for z in fields if z["zone_code"] == "320") == expected
            assert builder.get_zone_breakdown_from_db(db, cid, fid, "2065-SD", "320")["effective_value"] == expected
            forms, _ = _compute_form_data_map(db, db.get(Company, cid), db.get(FiscalYear, fid))
            assert _box(forms["2065-SD"]["rows"], "code") == expected
