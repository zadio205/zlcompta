"""Logo d'une entreprise : contrôlé, réduit, puis imprimé en tête de ses devis et de ses factures de vente."""
import base64
import io
from typing import Optional

from fastapi import HTTPException
from PIL import Image, ImageOps
from reportlab.lib.units import mm
from reportlab.platypus import Image as PdfImage, Spacer, Table
from sqlalchemy.orm import Session

from ..models import CompanyLogo

MAX_BYTES = 5 * 1024 * 1024
_MAX_PIXELS = 50_000_000  # au-delà, une image de quelques Ko remplirait la mémoire une fois dépliée
_KEPT_SIZE = (1200, 600)
_PRINTED_SIZE = (55 * mm, 22 * mm)


def _normalized(content: bytes) -> bytes:
    """PNG opaque : un PDF/A-3 accepte mal la transparence, et un logo détouré se lit sur le blanc de la page."""
    if len(content) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="Ce fichier dépasse 5 Mo : réduisez l'image.")
    try:
        with Image.open(io.BytesIO(content), formats=("PNG", "JPEG")) as image:
            if image.width * image.height > _MAX_PIXELS:
                raise HTTPException(status_code=400, detail="Cette image est trop grande : réduisez ses dimensions.")
            image = ImageOps.exif_transpose(image).convert("RGBA")
    except HTTPException:
        raise
    except Exception:  # Pillow lève des erreurs variées selon l'endroit où le fichier est abîmé
        raise HTTPException(status_code=400, detail="Le logo doit être une image PNG ou JPEG lisible.") from None
    image.thumbnail(_KEPT_SIZE, Image.Resampling.LANCZOS)
    page = Image.new("RGB", image.size, "white")
    page.paste(image, mask=image.getchannel("A"))
    out = io.BytesIO()
    page.save(out, "PNG", optimize=True)
    return out.getvalue()


def save_logo(db: Session, company_id: int, content: bytes) -> None:
    data = base64.b64encode(_normalized(content)).decode("ascii")
    row = db.query(CompanyLogo).filter(CompanyLogo.company_id == company_id).first()
    if row is None:
        db.add(CompanyLogo(company_id=company_id, png_base64=data))
    else:
        row.png_base64 = data
    db.commit()


def get_logo(db: Session, company_id: int) -> Optional[bytes]:
    row = db.query(CompanyLogo).filter(CompanyLogo.company_id == company_id).first()
    return base64.b64decode(row.png_base64) if row else None


def delete_logo(db: Session, company_id: int) -> None:
    db.query(CompanyLogo).filter(CompanyLogo.company_id == company_id).delete()
    db.commit()


def printed_logo(logo: Optional[bytes]) -> list:
    """Éléments à placer en tête du document, à ses proportions. Rien sans logo."""
    if not logo:
        return []
    picture = PdfImage(io.BytesIO(logo), hAlign="LEFT")
    scale = min(_PRINTED_SIZE[0] / picture.imageWidth, _PRINTED_SIZE[1] / picture.imageHeight)
    picture.drawWidth, picture.drawHeight = picture.imageWidth * scale, picture.imageHeight * scale
    # Un tableau de la largeur de la page, comme le reste du document, pour s'aligner sur le titre
    line = Table([[picture]], colWidths=[174 * mm], style=[(side, (0, 0), (-1, -1), 0) for side in ("LEFTPADDING", "RIGHTPADDING", "TOPPADDING", "BOTTOMPADDING")])
    return [line, Spacer(1, 6 * mm)]
