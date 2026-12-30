#!/usr/bin/env bash
# Compile la fenêtre Mac et l'ouvre avec le moteur du dépôt : elle seule doit pouvoir lire les dossiers.
set -euo pipefail

RACINE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d)
APP=$T/ZLCompta.app
DONNEES="$HOME/Library/Application Support/ZLCompta"
[ ! -e "$DONNEES" ] || { echo "Des données ZLCompta existent sur ce Mac : essai annulé."; exit 1; }

mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/backend"
cp "$RACINE/packaging/macos/Info.plist" "$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString 999.0.0" "$APP/Contents/Info.plist"  # aucune mise à jour proposée
swiftc -target "$(uname -m)-apple-macos13.0" -framework Cocoa -framework WebKit "$RACINE/packaging/macos/ZLComptaApp.swift" -o "$APP/Contents/MacOS/ZLCompta"
cp -R "$RACINE/frontend/dist" "$APP/Contents/Resources/frontend"
printf '#!/bin/sh\ncd "%s/backend" && exec "%s" server_entry.py\n' "$RACINE" "$(command -v python)" > "$APP/Contents/Resources/backend/zlcompta-backend"
chmod +x "$APP/Contents/Resources/backend/zlcompta-backend"
codesign --force --deep --sign - "$APP"

"$APP/Contents/MacOS/ZLCompta" & FENETRE=$!
trap 'kill "$FENETRE" 2>/dev/null || true' EXIT
for _ in $(seq 60); do curl -sf http://127.0.0.1:18420/api/health >/dev/null && break; sleep 1; done
[ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18420/api/companies)" = 403 ] || { echo "ÉCHEC : l'API répond sans la clé"; exit 1; }
for _ in $(seq 60); do
  if grep -rqs "Fenêtre reliée au moteur" "$DONNEES/logs"; then echo "Fenêtre reliée au moteur."; exit 0; fi
  sleep 1
done
echo "ÉCHEC : la fenêtre n'a pas pu se relier au moteur"; tail -n 40 "$DONNEES"/logs/*.log
exit 1
