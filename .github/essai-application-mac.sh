#!/usr/bin/env bash
# Installe la dernière version publiée, y crée des dossiers, puis la remplace par le .dmg qui vient d'être construit.
# Usage : essai-application-mac.sh <ancien.dmg> <nouveau.dmg>     (sur un Mac sans données ZLCompta)
set -euo pipefail

DONNEES="$HOME/Library/Application Support/ZLCompta"
BASE=$DONNEES/zlcompta.db
T=$(mktemp -d)
APP=$T/ZLCompta.app
URL=http://127.0.0.1:18420
[ ! -e "$DONNEES" ] || { echo "Des données ZLCompta existent sur ce Mac : essai annulé."; exit 1; }

rate() { echo "ÉCHEC : $*"; tail -n 40 "$DONNEES"/logs/*.log 2>/dev/null || true; exit 1; }
installer() {
  hdiutil attach -nobrowse -readonly -mountpoint "$T/disque" "$1" >/dev/null
  rm -rf "$APP"; cp -R "$T/disque/ZLCompta.app" "$APP"
  hdiutil detach "$T/disque" >/dev/null
}
ouvrir() {
  "$APP/Contents/MacOS/ZLCompta" & FENETRE=$!
  for _ in $(seq 90); do curl -sf "$URL/api/health" >/dev/null && return; kill -0 "$FENETRE" 2>/dev/null || break; sleep 1; done
  rate "l'application ne démarre pas"
}
fermer() {
  kill "$FENETRE" 2>/dev/null || true; wait "$FENETRE" 2>/dev/null || true
  pkill -f "$APP/Contents/Resources/backend/zlcompta-backend" || true
  for _ in $(seq 20); do curl -s "$URL/api/health" >/dev/null || return 0; sleep 1; done
  rate "le moteur ne s'arrête pas"
}
compter() { sqlite3 "$BASE" "SELECT (SELECT count(*) FROM companies) || ' dossiers, ' || (SELECT count(*) FROM journal_entries) || ' écritures'"; }
trap 'fermer >/dev/null 2>&1 || true' EXIT

echo "--- Version publiée"
installer "$1"; ouvrir
curl -sf -X POST "$URL/api/system/seed-demo" >/dev/null || rate "données de démonstration"
fermer
avant=$(compter); schema=$(sqlite3 "$BASE" "PRAGMA user_version"); echo "$avant, base $schema"
[ "${avant%% *}" -gt 0 ] || rate "aucun dossier créé"

echo "--- Version construite, par-dessus"
installer "$2"
codesign --verify --deep --strict "$APP" || rate "signature de l'application"
[ "$(cat "$APP/Contents/Resources/bundled_data/VERSION")" = "$(cat "$(dirname "$0")/../backend/VERSION")" ] || rate "mauvais numéro de version"
ouvrir
curl -sf "$URL/api/health" | grep -q '"status":"ok"' || rate "l'écran de secours s'est ouvert"
fermer
apres=$(compter); echo "$apres, base $(sqlite3 "$BASE" "PRAGMA user_version")"
[ "$apres" = "$avant" ] || rate "des données ont changé"
[ "$(sqlite3 "$BASE" "PRAGMA integrity_check")" = ok ] || rate "base abîmée"
[ "$(sqlite3 "$BASE" "PRAGMA user_version")" -ge "$schema" ] || rate "base pas mise à jour"
[ -d "$DONNEES/millesimes/.livres" ] || rate "paramètres fiscaux pas mis à jour"
echo "Mise à jour réussie, données conservées."
