#!/usr/bin/env bash
# Prépare l'interface web pendant la construction chez Clever Cloud (CC_POST_BUILD_HOOK).
set -euo pipefail
cd "$(dirname "$0")/../.."
if ! command -v npm >/dev/null; then
  python -m venv /tmp/zlc-node
  /tmp/zlc-node/bin/pip install --quiet nodeenv
  /tmp/zlc-node/bin/nodeenv --prebuilt --node=22.21.1 /tmp/zlc-npm
  export PATH="/tmp/zlc-npm/bin:$PATH"
fi
cd frontend
npm ci --no-audit --no-fund
npm run build
rm -rf node_modules
# Lecture des factures scannées : elle a besoin de ces deux programmes
for program in tesseract pdftoppm; do
  command -v "$program" >/dev/null || echo "ATTENTION : $program absent, les factures scannées ne seront pas lues automatiquement."
done
