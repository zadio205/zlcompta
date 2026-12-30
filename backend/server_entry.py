"""
Point d'entrée serveur autonome de production pour ZLCompta Desktop (macOS .app).
Lancé en sous-processus par l'enveloppe native Swift (WKWebView) sur 127.0.0.1:<port>.
"""
from __future__ import annotations

import multiprocessing
import os
import signal
import sys
from pathlib import Path

# Assurer que le répertoire backend est dans sys.path (utile en mode dev et PyInstaller)
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import uvicorn


def _configure_logging() -> None:
    log_dir_env = os.environ.get("ZLCOMPTA_DATA_DIR", "").strip()
    if log_dir_env:
        log_dir = Path(log_dir_env).expanduser().resolve() / "logs"
    else:
        log_dir = _THIS_DIR / "data" / "logs"
    from app.log_files import configure_logging

    configure_logging(log_dir, "zlcompta-backend.log")


def _run_mcp(argv: list[str]) -> int:
    """Mode serveur MCP embarqué dans l'application macOS :

        zlcompta-backend mcp stdio            (Claude Desktop, Gemini CLI…)
        zlcompta-backend mcp http             (Streamable HTTP, port 8765)
        zlcompta-backend mcp token create …   (gestion des clés)

    En stdio, rien ne doit être écrit sur stdout en dehors du protocole MCP :
    pas de logging console ici.
    """
    from app.mcp_server.__main__ import main as mcp_main

    return mcp_main(argv)


def main() -> None:
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":
        sys.exit(_run_mcp(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "server":
        from app.server_mode import main as server_main

        sys.exit(server_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "portail":
        from app.portal.__main__ import main as portal_main

        sys.exit(portal_main(sys.argv[2:]))
    os.environ.setdefault("ZLCOMPTA_ENV", "production")
    os.environ.setdefault("ZLCOMPTA_SEED_DEMO", "0")
    _configure_logging()

    host = os.environ.get("ZLCOMPTA_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.environ.get("ZLCOMPTA_PORT", "18420"))

    # Base illisible, ou venue d'une version plus récente : l'écran de secours remplace l'application tant que rien n'est réglé
    from app.recovery import run_if_needed

    if not run_if_needed(host, port):
        return

    # Import tardif après initialisation des variables d'environnement (DATA_DIR, STATIC_DIR...)
    from app.main import app as fastapi_app

    def _handle_signal(_signum, _frame):
        sys.exit(0)

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    uvicorn.run(
        fastapi_app,
        host=host,
        port=port,
        log_level="info",
        access_log=False,
        workers=1,
    )


if __name__ == "__main__":
    main()
