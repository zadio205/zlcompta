"""
Paramètres fiscaux livrés avec chaque version (taux, seuils, formulaires) : mise à jour de la copie de chaque poste.

Le poste garde ses propres fichiers, que l'utilisateur peut corriger ou importer. À chaque démarrage, une valeur que personne
n'a changée sur ce poste prend celle de la version installée ; une valeur changée par l'utilisateur est conservée.

Pour savoir si une valeur a été changée, la dernière copie livrée est gardée dans `millesimes/.livres/`. Les versions 0.0.1 à
0.0.4 ne la gardaient pas : `millesimes_livres.json` contient l'empreinte de ce qu'elles livraient, et n'évolue plus.
"""
import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path

logger = logging.getLogger("zlcompta.millesimes")

SHIPPED_DIR = ".livres"
_FORMER = Path(__file__).with_name("millesimes_livres.json")


def _mark(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _read(path: Path) -> dict | None:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return content if isinstance(content, dict) else None


def _write(path: Path, content: dict) -> None:
    """Écrit à côté puis renomme : une coupure ne laisse jamais un fichier à moitié écrit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, draft = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(content, f, ensure_ascii=False, indent=2)
        os.replace(draft, path)
    except BaseException:
        Path(draft).unlink(missing_ok=True)
        raise


def _merge(name: str, mine: dict, shipped: dict, last: dict | None, former: dict) -> dict:
    result = dict(mine)
    for key, value in shipped.items():
        known = set(former.get(key, ()))
        if last is not None and key in last:
            known.add(_mark(last[key]))
        if key not in mine or _mark(mine[key]) in known:
            result[key] = value
        elif mine[key] != value and last is not None and last.get(key) != value:
            logger.warning("%s : « %s » a été modifié sur ce poste, la nouvelle valeur livrée n'est pas appliquée", name, key)
    return result


def update_from_shipped(source: Path, target: Path) -> list[str]:
    """Met à jour les fichiers de `target` d'après ceux livrés dans `source`. Renvoie les fichiers changés."""
    if not source.is_dir() or source.resolve() == target.resolve():
        return []
    former = _read(_FORMER) or {}
    changed = []
    for path in sorted(source.rglob("*.json")):
        relative = path.relative_to(source)
        shipped = _read(path)
        if shipped is None or relative.parts[0] == SHIPPED_DIR:
            continue
        kept, name = target / SHIPPED_DIR / relative, relative.as_posix()
        last = _read(kept)
        mine = _read(target / relative)
        # Fichier absent ou illisible : celui de la version installée
        merged = shipped if mine is None else _merge(name, mine, shipped, last, former.get(name, {}))
        if merged != mine:
            _write(target / relative, merged)
            changed.append(name)
        if last != shipped:
            _write(kept, shipped)
    if changed:
        logger.info("Paramètres fiscaux mis à jour : %s", ", ".join(changed))
    return changed
