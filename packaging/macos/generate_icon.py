"""Génère l'icône macOS haute définition AppIcon.icns pour ZLCompta (monogramme ZL + croissant orbital)."""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter


ZL_PATH_Z = (
    "M 24 27.5 L 54.0 27.5 C 60.8 27.5 62.2 33.2 56.8 39.0 L 31.8 58.3 "
    "L 55.8 58.3 L 49.0 69.5 L 18.5 69.5 C 11.8 69.5 10.6 64.0 16.0 58.7 "
    "L 41.2 38.5 L 15.5 38.5 Z"
)
ZL_PATH_L = (
    "M 62.8 27.5 L 74.2 27.5 L 69.9 58.3 L 76.4 58.3 "
    "C 73.0 62.7 69.0 66.5 64.0 69.5 L 56.8 69.5 Z"
)
ZL_PATH_SWOOSH = (
    "M 85.2 18.5 C 97.6 16.8 104.2 23.6 101.6 35.8 C 99.7 44.2 95.6 51.8 90.6 58.3 "
    "L 98.4 58.3 L 90.0 69.5 L 81.6 69.5 C 71.2 79.8 58.6 86.5 49.6 86.5 "
    "C 43.2 86.5 41.4 81.0 43.0 72.2 L 48.6 72.2 C 50.2 77.0 54.4 77.8 60.8 74.8 "
    "C 70.6 70.4 80.4 60.4 87.2 48.2 C 93.2 37.6 95.6 27.8 92.5 22.6 "
    "C 90.9 19.9 88.4 18.8 85.2 18.5 Z"
)
ZL_PATH_ARC = (
    "M 65.5 26.0 C 75.5 14.5 89.2 8.4 98.5 10.4 C 105.5 11.9 107.2 19.4 103.8 27.8 "
    "C 103.5 20.4 100.2 15.1 93.8 14.0 C 84.8 12.4 74.5 17.4 65.5 26.0 Z"
)


def _sample_cubic(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int = 40,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = (mt**3) * p0[0] + 3 * (mt**2) * t * p1[0] + 3 * mt * (t**2) * p2[0] + (t**3) * p3[0]
        y = (mt**3) * p0[1] + 3 * (mt**2) * t * p1[1] + 3 * mt * (t**2) * p2[1] + (t**3) * p3[1]
        pts.append((x, y))
    return pts


def _path_to_polygon(path_d: str, sx: float, sy: float, ox: float, oy: float) -> list[tuple[float, float]]:
    tokens = re.findall(r"[MCLZ]|-?\d+(?:\.\d+)?", path_d)
    pts: list[tuple[float, float]] = []
    cur = (0.0, 0.0)
    idx = 0
    cmd = ""
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in ("M", "L", "C", "Z"):
            cmd = tok
            idx += 1
            if cmd == "Z":
                continue
        if cmd == "M":
            cur = (float(tokens[idx]), float(tokens[idx + 1]))
            idx += 2
            pts.append((ox + cur[0] * sx, oy + cur[1] * sy))
        elif cmd == "L":
            cur = (float(tokens[idx]), float(tokens[idx + 1]))
            idx += 2
            pts.append((ox + cur[0] * sx, oy + cur[1] * sy))
        elif cmd == "C":
            p1 = (float(tokens[idx]), float(tokens[idx + 1]))
            p2 = (float(tokens[idx + 2]), float(tokens[idx + 3]))
            p3 = (float(tokens[idx + 4]), float(tokens[idx + 5]))
            idx += 6
            for bx, by in _sample_cubic(cur, p1, p2, p3):
                pts.append((ox + bx * sx, oy + by * sy))
            cur = p3
    return pts


def _linear_gradient_layer(
    size: int,
    c0: tuple[int, int, int],
    c1: tuple[int, int, int],
    wx: float,
    wy: float,
) -> Image.Image:
    """Crée un dégradé linéaire directionnel (wx + wy == 1 ou normalisé)."""
    grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = grad.load()
    denom = max(1.0, (abs(wx) + abs(wy)) * (size - 1))
    for y in range(size):
        vy = y * wy
        for x in range(size):
            t = (x * wx + vy + (max(0.0, -wx) + max(0.0, -wy)) * (size - 1)) / denom
            t = min(1.0, max(0.0, t))
            px[x, y] = (
                int(c0[0] + (c1[0] - c0[0]) * t),
                int(c0[1] + (c1[1] - c0[1]) * t),
                int(c0[2] + (c1[2] - c0[2]) * t),
                255,
            )
    return grad


def _draw_master_icon(size: int = 1024) -> Image.Image:
    # Supersampling 2x pour des courbes vectorielles parfaitement lisses
    ss = size * 2
    img = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    margin = int(ss * 0.08)
    box_size = ss - 2 * margin
    radius = int(box_size * 0.23)

    # Ombre portée macOS douce
    shadow = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    sdraw.rounded_rectangle(
        [margin, margin + int(ss * 0.015), ss - margin, ss - margin + int(ss * 0.015)],
        radius=radius,
        fill=(20, 41, 26, 60),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=int(ss * 0.022)))
    img.alpha_composite(shadow)

    # Fond squircle blanc-crème très doux (#ffffff -> #f3f9ea)
    bg_grad = _linear_gradient_layer(ss, (255, 255, 255), (243, 249, 234), 0.15, 0.85)
    mask = Image.new("L", (ss, ss), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([margin, margin, ss - margin, ss - margin], radius=radius, fill=255)

    card = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    card.paste(bg_grad, (0, 0), mask)

    # Fine bordure intérieure élégante
    bdraw = ImageDraw.Draw(card)
    bdraw.rounded_rectangle(
        [margin + 3, margin + 3, ss - margin - 3, ss - margin - 3],
        radius=radius - 2,
        outline=(216, 229, 200, 230),
        width=max(2, ss // 256),
    )

    # Mise en échelle du repère SVG 120x96 centré dans le squircle avec marges optiques
    inner_pad = int(box_size * 0.07)
    avail_w = box_size - 2 * inner_pad
    scale = avail_w / 120.0
    ox = margin + inner_pad
    oy = (ss - 96.0 * scale) / 2.0

    pistache_grad = _linear_gradient_layer(ss, (137, 199, 36), (105, 158, 20), 0.5, 0.5)
    forest_grad = _linear_gradient_layer(ss, (22, 79, 29), (8, 41, 12), -0.45, 0.55)

    for path_d, grad_layer in (
        (ZL_PATH_Z, pistache_grad),
        (ZL_PATH_L, pistache_grad),
        (ZL_PATH_SWOOSH, forest_grad),
        (ZL_PATH_ARC, pistache_grad),
    ):
        poly = _path_to_polygon(path_d, scale, scale, ox, oy)
        shape_mask = Image.new("L", (ss, ss), 0)
        ImageDraw.Draw(shape_mask).polygon(poly, fill=255)
        shape_layer = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
        shape_layer.paste(grad_layer, (0, 0), shape_mask)
        card.alpha_composite(shape_layer)

    img.alpha_composite(card)
    return img.resize((size, size), Image.Resampling.LANCZOS)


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
