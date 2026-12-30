# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
BACKEND = ROOT / "backend"

datas = [
    (str(BACKEND / "data" / "edi"), "data/edi"),
    (str(BACKEND / "app" / "cerfa_forms"), "app/cerfa_forms"),
    (str(BACKEND / "app" / "millesimes_livres.json"), "app"),
]
for pkg in ("facturx", "reportlab", "certifi", "iso4217", "stdnum", "pikepdf", "openpyxl", "docx", "mcp", "pypdfium2", "pypdfium2_raw"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.loops.uvloop",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "sqlalchemy.dialects.sqlite",
    "sqlalchemy.sql.default_comparator",
    "multipart",
    "python_multipart",
    "email.mime.multipart",
    "email.mime.text",
    "lxml.etree",
    "lxml._elementpath",
    "PIL._imaging",
]

for pkg in ("app", "uvicorn", "fastapi", "starlette", "pydantic", "facturx", "reportlab", "pikepdf", "pypdf", "openpyxl", "docx", "mcp", "mcp_types", "sse_starlette", "jsonschema", "httpx", "httpx2", "jwt", "opentelemetry"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass

a = Analysis(
    [str(BACKEND / "server_entry.py")],
    pathex=[str(BACKEND)],
    binaries=[],
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "_pytest", "tkinter", "matplotlib", "scipy", "numpy"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="zlcompta-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="zlcompta-backend",
)
