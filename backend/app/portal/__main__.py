"""Lancement du portail web.

    python server_entry.py portail                               (HTTPS, ou --behind-proxy derrière Caddy ou nginx)
    python server_entry.py portail lien-proprietaire "Nom"       (premier accès, ou appareils perdus)
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    from ..server_mode import ensure_self_signed_cert, print_link

    parser = argparse.ArgumentParser(prog="server_entry.py portail", description="ZLCompta, portail web sur invitation")
    parser.add_argument("--host", default=os.environ.get("ZLCOMPTA_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("ZLCOMPTA_PORT", "8443")))
    parser.add_argument("--site", default=os.environ.get("ZLCOMPTA_SITE", ""), help="adresse publique, par exemple https://app.exemple.fr")
    parser.add_argument("--behind-proxy", action="store_true", default=os.environ.get("ZLCOMPTA_BEHIND_PROXY", "") == "1", help="HTTP simple, derrière un proxy qui assure le HTTPS")
    sub = parser.add_subparsers(dest="command")
    link = sub.add_parser("lien-proprietaire", help="crée le lien du propriétaire du logiciel")
    link.add_argument("full_name", help="prénom et nom, entre guillemets")

    args = parser.parse_args(argv)

    if sys.platform == "win32":
        print("Le portail web s'installe sur Linux ou macOS, ou avec Docker.", file=sys.stderr)
        return 1

    from .registry import DEMO
    from .spaces import BACKEND, space_environment

    data_dir = Path(os.environ.get("ZLCOMPTA_DATA_DIR", "").strip() or BACKEND / "data" / "portail").expanduser().resolve()
    address = (args.site or f"https://localhost:{args.port}").rstrip("/")

    if args.command == "lien-proprietaire":
        # L'espace de démonstration a sa propre base : la commande y est exécutée à part
        demo = data_dir / "cabinets" / DEMO
        demo.mkdir(parents=True, exist_ok=True, mode=0o700)
        code = (
            "import json, sys; from app.server_mode import create_accountant_link; "
            "print(json.dumps(create_accountant_link(sys.argv[1])))"
        )
        env = {**space_environment(DEMO, demo), "ZLCOMPTA_SERVER_MODE": "1"}
        done = subprocess.run([sys.executable, "-c", code, args.full_name], cwd=BACKEND, env=env, capture_output=True, text=True)
        if done.returncode:
            print(done.stderr, file=sys.stderr)
            return 1
        import json

        print_link(json.loads(done.stdout.strip().splitlines()[-1]), address)
        return 0

    import uvicorn

    from ..page_policy import PAGE_POLICY
    from .lease import Lease, on_network_disk
    from .site import create_site

    static = Path(os.environ.get("ZLCOMPTA_STATIC_DIR", "").strip() or BACKEND.parent / "frontend" / "dist").resolve()
    if not (static / "index.html").is_file():
        print("Interface web introuvable : lancez « npm run build » dans frontend/.", file=sys.stderr)
        return 1
    lease = None
    if on_network_disk():
        data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        lease = Lease(data_dir)
        lease.acquire()
    app = create_site(data_dir, static, PAGE_POLICY, lease)
    tls: dict = {}
    if not args.behind_proxy:
        cert, key = ensure_self_signed_cert(data_dir / "tls", [])
        tls = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
    if not (data_dir / "cabinets" / DEMO / "zlcompta.db").exists():
        print('\n  PREMIER DÉMARRAGE : créez votre lien avec  python server_entry.py portail lien-proprietaire "Prénom Nom"\n', flush=True)
    print(f"ZLCompta, portail web : {address} (données : {data_dir})", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", access_log=False, workers=1, timeout_graceful_shutdown=5, **tls)
    return 0
