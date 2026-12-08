"""Génère l'icône macOS haute définition AppIcon.icns pour ZLCompta (gradient pistache + monogramme ZL)."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont


def _draw_master_icon(size: int = 1024) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    margin = int(size * 0.08)
    box_size = size - 2 * margin
    radius = int(box_size * 0.23)

    # Gradient de fond pistache (haut-gauche #a3e635 -> milieu #65a30d -> bas-droite #14291a)
    grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gpx = grad.load()
    for y in range(margin, size - margin):
        ny = (y - margin) / max(1, box_size - 1)
        for x in range(margin, size - margin):
            nx = (x - margin) / max(1, box_size - 1)
            t = min(1.0, max(0.0, 0.55 * nx + 0.45 * ny))
            if t < 0.55:
                u = t / 0.55
                r = int(163 + (101 - 163) * u)
                g = int(230 + (163 - 230) * u)
                b = int(53 + (13 - 53) * u)
            else:
                u = (t - 0.55) / 0.45
                r = int(101 + (28 - 101) * u)
                g = int(163 + (78 - 163) * u)
                b = int(13 + (26 - 13) * u)
            gpx[x, y] = (r, g, b, 255)

    # Masque squircle arrondi
    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=radius,
        fill=255,
    )

    # Ombre portée subtile
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    sdraw.rounded_rectangle(
        [margin, margin + 16, size - margin, size - margin + 16],
        radius=radius,
        fill=(20, 41, 26, 70),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=22))
    img.alpha_composite(shadow)

    # Composer le fond masqué
    card = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    card.paste(grad, (0, 0), mask)

    # Reflet lumineux discret en haut
    highlight = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    hdraw = ImageDraw.Draw(highlight)
    hdraw.ellipse(
        [margin - 80, margin - 260, size - margin + 80, margin + int(box_size * 0.52)],
        fill=(255, 255, 255, 42),
    )
    hl_masked = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    hl_masked.paste(highlight, (0, 0), mask)
    card.alpha_composite(hl_masked)

    # Bordure intérieure fine
    bdraw = ImageDraw.Draw(card)
    bdraw.rounded_rectangle(
        [margin + 3, margin + 3, size - margin - 3, size - margin - 3],
        radius=radius - 2,
        outline=(255, 255, 255, 65),
        width=4,
    )

    # Monogramme "ZL" bien centré
    font = None
    for candidate in (
        "/System/Library/Fonts/SFNS.ttf",
        "/System/Library/Fonts/SFNSRounded.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        if Path(candidate).exists():
            try:
                font = ImageFont.truetype(candidate, int(size * 0.41))
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()

    text = "ZL"
    bbox = bdraw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = (size - tw) / 2 - bbox[0]
    ty = (size - th) / 2 - bbox[1] - int(size * 0.02)

    # Légère ombre sous les lettres
    bdraw.text((tx, ty + 8), text, font=font, fill=(14, 34, 18, 90))
    bdraw.text((tx, ty), text, font=font, fill=(255, 255, 255, 255))

    # Petite barre accent "COMPTA" discrète en bas
    accent_w = int(box_size * 0.34)
    accent_h = 14
    ax0 = (size - accent_w) // 2
    ay0 = size - margin - 92
    bdraw.rounded_rectangle(
        [ax0, ay0, ax0 + accent_w, ay0 + accent_h],
        radius=7,
        fill=(217, 249, 157, 225),
    )

    img.alpha_composite(card)
    return img


def generate_icns(output_icns: Path) -> None:
    output_icns.parent.mkdir(parents=True, exist_ok=True)
    master = _draw_master_icon(1024)

    with tempfile.TemporaryDirectory(prefix="zlcompta_icon_", dir="/tmp") as tmpdir:
        iconset = Path(tmpdir) / "AppIcon.iconset"
        iconset.mkdir()

        sizes = [
            ("icon_16x16.png", 16),
            ("icon_16x16@2x.png", 32),
            ("icon_32x32.png", 32),
            ("icon_32x32@2x.png", 64),
            ("icon_128x128.png", 128),
            ("icon_128x128@2x.png", 256),
            ("icon_256x256.png", 256),
            ("icon_256x256@2x.png", 512),
            ("icon_512x512.png", 512),
            ("icon_512x512@2x.png", 1024),
        ]
        for fname, px in sizes:
            resized = master.resize((px, px), Image.Resampling.LANCZOS)
            resized.save(iconset / fname, "PNG")

        res = subprocess.run(
            ["iconutil", "-c", "icns", str(iconset), "-o", str(output_icns)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            # Repli natif Pillow ICNS si iconutil indisponible
            master.save(
                output_icns,
                format="ICNS",
                sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512), (1024, 1024)],
            )


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AppIcon.icns")
    generate_icns(out)
    print(f"Generated {out} ({out.stat().st_size} bytes)")
