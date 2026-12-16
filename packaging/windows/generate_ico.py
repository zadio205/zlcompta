"""Génère l'icône Windows zlcompta.ico (multi-résolutions) à partir du dessin maître macOS."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "macos"))
from generate_icon import _draw_master_icon  # noqa: E402

SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("zlcompta.ico")
    out.parent.mkdir(parents=True, exist_ok=True)
    master = _draw_master_icon(512)
    master.save(out, format="ICO", sizes=SIZES)
    print(f"Icône générée : {out}")


if __name__ == "__main__":
    main()
