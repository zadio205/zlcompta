#!/usr/bin/env bash
set -e
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "🚀 Démarrage de ZLCompta (Backend FastAPI :8000 + Frontend Vite :5173)..."
(cd "$ROOT_DIR/backend" && ./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload) &
BACK_PID=$!

(cd "$ROOT_DIR/frontend" && npm run dev) &
FRONT_PID=$!

MCP_PID=""
if [ "${ZLCOMPTA_MCP:-0}" = "1" ]; then
  echo "🔌 Serveur MCP (assistants IA) : http://127.0.0.1:${ZLCOMPTA_MCP_PORT:-8765}/mcp"
  (cd "$ROOT_DIR/backend" && ./.venv/bin/python -m app.mcp_server http) &
  MCP_PID=$!
fi

trap "kill $BACK_PID $FRONT_PID $MCP_PID 2>/dev/null || true" EXIT
wait
