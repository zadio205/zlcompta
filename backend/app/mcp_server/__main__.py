"""CLI du serveur MCP ZLCompta.

  python -m app.mcp_server http  [--host 127.0.0.1] [--port 8765]   # Streamable HTTP + OAuth
  python -m app.mcp_server stdio                                    # stdio (ZLCOMPTA_MCP_TOKEN requis)
  python -m app.mcp_server token create --name "Claude cabinet" --scopes lecture,revision,saisie [--companies 1,2] [--days 90]
  python -m app.mcp_server token list
  python -m app.mcp_server token revoke ID
"""
from __future__ import annotations

import argparse
import os
import sys


def _token_cmd(args) -> int:
    from ..database import SessionLocal
    from ..migrations import open_database
    from ..models import McpAccessToken
    from .security import create_personal_token, revoke_token

    open_database()
    with SessionLocal() as db:
        if args.action == "create":
            companies = [int(x) for x in args.companies.split(",")] if args.companies else None
            tok, secret = create_personal_token(db, args.name, args.scopes, companies, args.actor, args.days)
            print(f"Clé créée (id={tok.id}) — périmètres : {tok.scopes} — dossiers : {tok.company_ids or 'tous'}")
            print("Copiez-la maintenant, elle ne sera plus affichée :")
            print(secret)
        elif args.action == "list":
            rows = db.query(McpAccessToken).filter(McpAccessToken.kind == "PAT").order_by(McpAccessToken.id).all()
            for t in rows:
                state = "révoquée" if t.revoked_at else "active"
                print(f"{t.id:>4}  {t.token_prefix}…  {state:<9} {t.name}  [{t.scopes}]  dossiers={t.company_ids or 'tous'}  dernier usage={t.last_used_at or '-'}")
        elif args.action == "revoke":
            n = revoke_token(db, args.id)
            print(f"{n} jeton(s) révoqué(s).")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.mcp_server", description="Serveur MCP ZLCompta")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_http = sub.add_parser("http", help="Serveur Streamable HTTP (/mcp) avec OAuth 2.1 + Bearer")
    p_http.add_argument("--host", default=os.environ.get("ZLCOMPTA_MCP_HOST", "127.0.0.1"))
    p_http.add_argument("--port", type=int, default=int(os.environ.get("ZLCOMPTA_MCP_PORT", 8765)))

    sub.add_parser("stdio", help="Transport stdio (jeton dans ZLCOMPTA_MCP_TOKEN)")

    p_tok = sub.add_parser("token", help="Gérer les clés d'accès")
    tsub = p_tok.add_subparsers(dest="action", required=True)
    c = tsub.add_parser("create")
    c.add_argument("--name", required=True)
    c.add_argument("--scopes", default="lecture", help="lecture,revision,saisie")
    c.add_argument("--companies", default="", help="ids de dossiers autorisés, ex. 1,2 (vide = tous)")
    c.add_argument("--actor", default=None, help="nom affiché dans la piste d'audit")
    c.add_argument("--days", type=int, default=None, help="durée de validité en jours")
    tsub.add_parser("list")
    r = tsub.add_parser("revoke")
    r.add_argument("id", type=int)

    args = parser.parse_args(argv)
    if args.cmd == "token":
        return _token_cmd(args)
    if args.cmd == "stdio":
        from .server import build_stdio_server

        token = os.environ.get("ZLCOMPTA_MCP_TOKEN", "").strip()
        if not token:
            print("ZLCOMPTA_MCP_TOKEN manquant.", file=sys.stderr)
            return 2
        build_stdio_server(token).run("stdio")
        return 0
    if args.cmd == "http":
        import uvicorn

        os.environ.setdefault("ZLCOMPTA_MCP_PORT", str(args.port))
        from .server import build_http_app, public_url

        print(f"Serveur MCP ZLCompta : {public_url()}/mcp", file=sys.stderr)
        uvicorn.run(build_http_app(), host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips=os.environ.get("ZLCOMPTA_MCP_FORWARDED_ALLOW_IPS", "127.0.0.1"))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
