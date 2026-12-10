#!/usr/bin/env bash
set -e
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Variables locales (OpenSign, etc.) : backend/.env, jamais commité (voir backend/.env.example)
if [ -f "$ROOT_DIR/backend/.env" ]; then
  set -a; . "$ROOT_DIR/backend/.env"; set +a
fi

# OpenSign auto-hébergé (signature électronique) : ZLCOMPTA_WITH_OPENSIGN=1 ./start.sh
if [ "${ZLCOMPTA_WITH_OPENSIGN:-0}" = "1" ]; then
  if [ ! -f "$ROOT_DIR/deploy/opensign/.env" ]; then
    echo "⚠️  deploy/opensign/.env manquant : copiez deploy/opensign/.env.example et renseignez les secrets." >&2
    exit 1
  fi
  echo "✍️  Démarrage d'OpenSign (docker compose) sur http://localhost:3001 ..."
  (cd "$ROOT_DIR/deploy/opensign" && docker compose up -d)
fi

echo "🚀 Démarrage de ZLCompta (Backend FastAPI :8000 + Frontend Vite :5173)..."
(cd "$ROOT_DIR/backend" && ./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload) &
BACK_PID=$!

(cd "$ROOT_DIR/frontend" && npm run dev) &
FRONT_PID=$!

trap "kill $BACK_PID $FRONT_PID 2>/dev/null || true" EXIT
wait
