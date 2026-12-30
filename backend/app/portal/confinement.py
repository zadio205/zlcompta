"""Enferme le processus d'un cabinet hébergé dans son propre dossier.

Tous les cabinets du portail tournent sous le même compte système : sans cette barrière, une faille dans le processus d'un
cabinet donnerait accès aux fichiers des autres. Landlock est une protection du noyau Linux (5.13 et suivants), sans droit
d'administrateur, qui vaut aussi pour les programmes lancés ensuite (OCR, aperçu des PDF) et ne peut plus être levée.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

_CREATE, _ADD_RULE, _RESTRICT = 444, 445, 446  # mêmes numéros sur x86-64 et ARM64
_EXECUTE, _WRITE, _READ, _READ_DIR = 1 << 0, 1 << 1, 1 << 2, 1 << 3
_TRUNCATE, _IOCTL = 1 << 14, 1 << 15
_ON_FILE = _EXECUTE | _WRITE | _READ | _TRUNCATE | _IOCTL
_READ_ONLY = _EXECUTE | _READ | _READ_DIR
_NO_SIGNAL_OUTSIDE = 1 << 1


class _Ruleset(ctypes.Structure):
    _fields_ = [("files", ctypes.c_uint64), ("network", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]


class _Rule(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed", ctypes.c_uint64), ("parent", ctypes.c_int32)]


def _syscall(number: int, *args) -> int:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    result = libc.syscall(ctypes.c_long(number), *args)
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    return result


def version() -> int:
    """Version de Landlock offerte par ce noyau, 0 s'il n'y en a pas."""
    if not sys.platform.startswith("linux"):
        return 0
    try:
        return _syscall(_CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    except OSError:
        return 0


def confine(own: list[Path], hidden: list[Path], needed: list[Path]) -> bool:
    """Écriture dans `own` seulement. Lecture du système et de `needed`, mais jamais de `hidden`, où sont les autres cabinets.

    À appeler avant de créer le moindre fil d'exécution. Répond False si le noyau n'offre pas cette protection.
    """
    abi = version()
    if not abi:
        return False
    every_right = (1 << (13 if abi == 1 else 14 if abi == 2 else 15 if abi < 5 else 16)) - 1
    hidden_roots = {p.resolve().parts[1] for p in hidden}
    system = [Path("/") / name for name in os.listdir("/") if name not in hidden_roots]

    rules = _Ruleset(every_right, 0, _NO_SIGNAL_OUTSIDE if abi >= 6 else 0)
    ruleset = _syscall(_CREATE, ctypes.byref(rules), ctypes.c_size_t(24 if abi >= 6 else 8), ctypes.c_uint32(0))
    try:
        for path, rights in [
            *((p, _READ_ONLY) for p in (*system, *needed)), *((p, every_right) for p in own), (Path("/dev/null"), _ON_FILE),
        ]:
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue  # absent de cette machine : rien à autoriser
            try:
                allowed = rights & every_right & (-1 if path.is_dir() else _ON_FILE)
                _syscall(_ADD_RULE, ctypes.c_int(ruleset), ctypes.c_int(1), ctypes.byref(_Rule(allowed, fd)), ctypes.c_uint32(0))
            finally:
                os.close(fd)
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(38, ctypes.c_ulong(1), ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0)):  # PR_SET_NO_NEW_PRIVS
            raise OSError(ctypes.get_errno(), "prctl")
        _syscall(_RESTRICT, ctypes.c_int(ruleset), ctypes.c_uint32(0))
    finally:
        os.close(ruleset)
    return True


def confine_space(run_dir: Path) -> bool:
    """Pour le processus d'un cabinet, lancé par le portail (voir spaces.py)."""
    data_dir = Path(os.environ["ZLCOMPTA_DATA_DIR"])
    backend = Path(__file__).resolve().parents[2]
    given = (os.environ.get(name, "").strip() for name in ("ZLCOMPTA_STATIC_DIR", "ZLCOMPTA_BUNDLED_DATA_DIR"))
    needed = [backend / "app", backend / "data" / "millesimes", backend / "data" / "edi", backend / "VERSION", backend / "server_entry.py",
              backend.parent / "frontend" / "dist", Path(sys.prefix), Path(sys.base_prefix), *(Path(p) for p in given if p)]
    return confine([data_dir, run_dir], [data_dir.parent, run_dir.parent], needed)
