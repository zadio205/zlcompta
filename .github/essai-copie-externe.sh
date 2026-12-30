#!/usr/bin/env bash
# Essai réel de deploy/web/copie-externe.sh : copie, contrôle, panne, puis restauration sur un serveur neuf et sur place.
# À lancer en root, l'image « zlcompta-serveur » étant déjà construite. Le dépôt externe est un dossier local.
set -euo pipefail

SOURCE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d)
export ZLCOMPTA_MAJ_DIR=$T/maj COMPOSE_PROJECT_NAME=zlcompta-essai-copie
SITE="docker compose -f $T/web/compose.yml"
COPIE=$T/web/copie-externe.sh
trap '$SITE down -v >/dev/null 2>&1 || true; docker volume rm zlcompta-copie-cache >/dev/null 2>&1 || true; rm -rf "$T"' EXIT

rate() { echo "ÉCHEC : $*"; $SITE ps -a; $SITE logs --tail 40; exit 1; }
dans() { $SITE exec -T portail "$@"; }
pret() { for _ in $(seq 90); do [ "$(dans cat /tmp/zlcompta-espaces-en-panne 2>/dev/null || echo attente)" != "" ] || return 0; sleep 1; done; rate "les espaces ne démarrent pas"; }

cp -r "$SOURCE/deploy/web" "$T/web"
sed -i 's|build: ../..|build: .|' "$T/web/compose.yml"
mkdir "$T/depot"
cat > "$T/web/.env" <<ENV
ZLCOMPTA_DOMAIN=localhost
ZLCOMPTA_REDIRECT_DOMAIN=http://sans-www.localhost
ZLCOMPTA_HTTP_PORT=8083
ZLCOMPTA_HTTPS_PORT=8446
ZLCOMPTA_COPIE_DEPOT=$T/depot
ENV
# systemd n'est pas de la partie
mkdir "$T/bin"; printf '#!/bin/sh\nexit 0\n' > "$T/bin/systemctl"; chmod +x "$T/bin/systemctl"; export PATH="$T/bin:$PATH"

$SITE up -d --no-build
pret
dans sh -c 'echo piece > /data/cabinets/demo/piece-temoin.txt'

echo "--- Installation : phrase créée, première copie, contrôle"
$COPIE installer | tee "$T/sortie" || rate "installation"
rm -f /etc/systemd/system/zlcompta-copie.service /etc/systemd/system/zlcompta-copie.timer
grep -q "PHRASE DE LA COPIE" "$T/sortie" || rate "phrase absente"
grep -q "2 base(s) contrôlée(s), 0 problème" "$T/sortie" || rate "les bases ne sont pas toutes dans la copie"
! grep -rqa "piece-temoin\|SQLite format" "$T/depot" || rate "la copie n'est pas chiffrée"
! dans test -e /data/.copie || rate "bases temporaires laissées sur le serveur"

echo "--- La nuit : une copie de plus, et un dépôt absent est signalé"
$COPIE nuit || rate "copie de nuit"
$COPIE lister | grep "2 snapshots" || rate "deux copies attendues"
mv "$T/depot" "$T/absent"
if $COPIE maintenant; then rate "l'absence du dépôt n'est pas signalée"; fi
rm -rf "$T/depot"; mv "$T/absent" "$T/depot"

echo "--- Sur place : refus sans confirmation, puis retour à la copie, données d'avant gardées"
dans sh -c 'echo apres > /data/cabinets/demo/piece-temoin.txt'
if $COPIE restaurer; then rate "des données ont été remplacées sans confirmation"; fi
$COPIE restaurer --remplacer || rate "restauration sur place"
pret
[ "$(dans cat /data/cabinets/demo/piece-temoin.txt)" = piece ] || rate "données pas restaurées"
[ "$($SITE exec -T --user 0 portail sh -c 'cat /data/.avant-*/cabinets/demo/piece-temoin.txt')" = apres ] || rate "données d'avant perdues"

echo "--- Serveur perdu : restauration sur un serveur neuf, avec le dépôt et la phrase"
$SITE down -v >/dev/null 2>&1
$COPIE restaurer || rate "restauration sur un serveur neuf"
pret
[ "$(dans cat /data/cabinets/demo/piece-temoin.txt)" = piece ] || rate "données pas restaurées"
[ "$(dans python -c "import sqlite3; print(sqlite3.connect('/data/cabinets/demo/zlcompta.db').execute('SELECT count(*) > 0 FROM companies').fetchone()[0])")" = 1 ] || rate "base vide"
echo "Tous les essais ont réussi."
