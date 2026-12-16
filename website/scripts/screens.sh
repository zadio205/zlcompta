#!/usr/bin/env bash
# Démarre ZLCompta sur une base de démonstration jetable, puis capture chaque écran
# dans website/src/assets/screens/. Utilisé par le workflow de publication de la doc.
# Prérequis : backend/.venv (pip install -r requirements.txt), frontend/node_modules, Playwright.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DATA="$(mktemp -d)"
export ZLCOMPTA_DATA_DIR="$DATA"

(cd "$ROOT/backend" && exec ./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level warning) &
BACK=$!
(cd "$ROOT/frontend" && exec ./node_modules/.bin/vite --host 127.0.0.1 --port 5173 --strictPort --logLevel warn) &
FRONT=$!
trap 'kill $BACK $FRONT 2>/dev/null || true; rm -rf "$DATA"' EXIT

for i in $(seq 1 60); do
  curl -sf http://127.0.0.1:8000/api/system/info >/dev/null && curl -sf http://127.0.0.1:5173 >/dev/null && break
  sleep 1
done
curl -sf -X POST http://127.0.0.1:8000/api/system/seed-demo >/dev/null
node "$ROOT/website/scripts/screens.mjs"
