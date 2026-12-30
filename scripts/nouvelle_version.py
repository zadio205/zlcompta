"""Change le numéro de version de ZLCompta partout où il est écrit.

    python scripts/nouvelle_version.py 0.0.5

Tout le reste (installeurs, image Docker, écran « Sauvegarde ») lit backend/VERSION.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    if len(sys.argv) != 2 or not re.fullmatch(r"\d+\.\d+\.\d+", sys.argv[1]):
        print(__doc__)
        return 2
    version = sys.argv[1]
    (ROOT / "backend/VERSION").write_text(version + "\n", encoding="utf-8")
    for name in ("package.json", "package-lock.json"):
        path = ROOT / "frontend" / name
        content = json.loads(path.read_text(encoding="utf-8"))
        content["version"] = version
        if "packages" in content:
            content["packages"][""]["version"] = version
        path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Version {version}. Étapes suivantes : website/src/content/docs/reference/contribuer.md, « Publier une version ».")
    return 0


if __name__ == "__main__":
    sys.exit(main())
