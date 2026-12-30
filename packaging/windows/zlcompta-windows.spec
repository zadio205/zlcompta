# -*- mode: python ; coding: utf-8 -*-
"""
Spec PyInstaller Windows : un seul dossier « ZLCompta » contenant deux exécutables
qui partagent les mêmes bibliothèques (_internal) :

  ZLCompta.exe          lanceur fenêtré (Edge WebView2 via pywebview)
  zlcompta-backend.exe  moteur FastAPI (console : requis pour « mcp stdio »)
"""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
BACKEND = ROOT / "backend"
WIN = ROOT / "packaging" / "windows"
ICON = str(ROOT / "build" / "windows" / "zlcompta.ico")

# ----------------------------------------------------------------- moteur
datas = [(str(BACKEND / "data" / "edi"), "data/edi"), (str(BACKEND / "app" / "cerfa_forms"), "app/cerfa_forms"),
         (str(BACKEND / "app" / "millesimes_livres.json"), "app")]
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
for pkg in ("app", "uvicorn", "fastapi", "starlette", "pydantic", "facturx", "reportlab", "pikepdf", "pypdf",
            "openpyxl", "docx", "mcp", "mcp_types", "sse_starlette", "jsonschema", "httpx", "httpx2", "jwt", "opentelemetry"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass

a_backend = Analysis(
    [str(BACKEND / "server_entry.py")],
    pathex=[str(BACKEND)],
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    excludes=["pytest", "_pytest", "tkinter", "matplotlib", "scipy", "numpy", "webview", "clr"],
    noarchive=False,
)
pyz_backend = PYZ(a_backend.pure)
exe_backend = EXE(
    pyz_backend,
    a_backend.scripts,
    [],
    exclude_binaries=True,
    name="zlcompta-backend",
    console=True,
    upx=False,
    icon=ICON,
)

# ----------------------------------------------------------------- lanceur
a_launcher = Analysis(
    [str(WIN / "zlcompta_launcher.py")],
    pathex=[str(WIN)],
    hiddenimports=collect_submodules("webview") + ["cryptography.hazmat.primitives.asymmetric.ed25519"],
    excludes=["pytest", "_pytest", "tkinter", "matplotlib", "scipy", "numpy"],
    noarchive=False,
)
pyz_launcher = PYZ(a_launcher.pure)
exe_launcher = EXE(
    pyz_launcher,
    a_launcher.scripts,
    [],
    exclude_binaries=True,
    name="ZLCompta",
    console=False,
    upx=False,
    icon=ICON,
)

coll = COLLECT(
    exe_launcher,
    a_launcher.binaries,
    a_launcher.datas,
    exe_backend,
    a_backend.binaries,
    a_backend.datas,
    strip=False,
    upx=False,
    name="ZLCompta",
)
