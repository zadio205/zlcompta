from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy.orm import Session
from ..database import get_db
from ..services.accounting import compute_financial_statements
from ..services.fec import generate_fec, generate_fec_with_documents_zip

router = APIRouter(prefix="/api/companies/{company_id}", tags=["États Financiers & FEC"])


@router.get("/financial-statements")
def get_financial_statements(
    company_id: int,
    fiscal_year_id: int = Query(...),
    db: Session = Depends(get_db),
):
    return compute_financial_statements(db, company_id, fiscal_year_id)


@router.get("/fec/validate")
def validate_fec_endpoint(
    company_id: int,
    fiscal_year_id: int = Query(...),
    db: Session = Depends(get_db),
):
    _, content, report = generate_fec(db, company_id, fiscal_year_id)
    preview_lines = content.splitlines()[:12]
    return {**report, "preview": preview_lines}


@router.get("/fec/download")
def download_fec_endpoint(
    company_id: int,
    fiscal_year_id: int = Query(...),
    include_documents: bool = Query(False),
    naming: str = Query("piece_ref"),
    db: Session = Depends(get_db),
):
    if include_documents:
        zip_filename, zip_bytes, stats = generate_fec_with_documents_zip(
            db, company_id, fiscal_year_id, naming=naming
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{zip_filename}"',
                "X-FEC-Attached-Documents": str(stats["included_documents"]),
                "X-FEC-Missing-Documents": str(stats["missing_documents"]),
            },
        )
    filename, content, _ = generate_fec(db, company_id, fiscal_year_id)
    return PlainTextResponse(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
