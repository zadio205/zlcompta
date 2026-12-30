#!/usr/bin/env bash
# Essai réel de deploy/web/mise-a-jour.sh : une version qui marche, une qui casse un cabinet, une coupure en pleine bascule.
# À lancer en root, l'image « zlcompta-serveur » étant déjà construite. Tout se passe dans un dossier temporaire.
set -euo pipefail

SOURCE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d)
export ZLCOMPTA_MAJ_DIR=$T/maj ZLCOMPTA_MAJ_ATTENTE_PANNE=10
SITE="docker compose -f $T/serveur/deploy/web/compose.yml"
MAJ=$T/serveur/deploy/web/mise-a-jour.sh
trap '$SITE down -v >/dev/null 2>&1 || true; docker tag zlcompta-essai-base zlcompta-serveur 2>/dev/null || true; docker tag zlcompta-essai-caddy:bon caddy:2 2>/dev/null || true; rm -rf "$T"' EXIT

rate() { echo "ÉCHEC : $*"; $SITE ps -a; $SITE logs --tail 40; exit 1; }
schema() { $SITE exec -T portail python -c "import sqlite3; print(sqlite3.connect('/data/cabinets/$1/zlcompta.db').execute('PRAGMA user_version').fetchone()[0])"; }
temoin() { $SITE exec -T portail cat /data/cabinets/demo/temoin.txt; }
site_ouvert() { for _ in $(seq 30); do curl -ksf --noproxy localhost https://localhost:8445/api/health >/dev/null && return; sleep 1; done; rate "le site ne répond pas"; }

# --- Un dépôt à part, dont l'image se construit en une seconde sur celle déjà faite ---
docker tag zlcompta-serveur zlcompta-essai-base
mkdir "$T/atelier"; cd "$T/atelier"
git -C "$SOURCE" ls-files -z backend deploy .dockerignore | tar -C "$SOURCE" --null -T - -c | tar -x
git init -q
git config user.name essai; git config user.email essai@localhost
printf 'FROM zlcompta-essai-base\nCOPY backend/ ./\nARG VERSION=""\nUSER root\nRUN [ -z "$VERSION" ] || echo "$VERSION" > /app/backend/VERSION\nUSER zlcompta\n' > Dockerfile
publier() { git add -A; git commit -qm "$1"; git tag "$1"; git push -q origin HEAD:main "$1"; }
# Ajoute une étape de base de données, donc illisible par la version d'avant
etape() { sed -i "s/^SCHEMA_VERSION = /def _essai_$1(conn): $2\n_STEPS += (_essai_$1,)\n&/" backend/app/migrations.py; }
git init -q --bare "$T/origine"; git remote add origin "$T/origine"
publier v90.0.0

git clone -q -b main "$T/origine" "$T/serveur"
cat > "$T/serveur/deploy/web/.env" <<ENV
ZLCOMPTA_DOMAIN=localhost
ZLCOMPTA_REDIRECT_DOMAIN=http://sans-www.localhost
ZLCOMPTA_HTTP_PORT=8082
ZLCOMPTA_HTTPS_PORT=8445
ENV
# GitHub simulé : la dernière version publiée est celle écrite dans $T/derniere
mkdir "$T/bin"
printf '#!/bin/sh\ncase "$*" in */signatures.json) cat %s/signatures.json;; */releases/latest) echo "https://github.com/x/y/releases/tag/$(cat %s/derniere)";; *) exec %s "$@";; esac\n' "$T" "$T" "$(command -v curl)" > "$T/bin/curl"
chmod +x "$T/bin/curl"; export PATH="$T/bin:$PATH"

# Une ancienne image de Caddy en place, une nouvelle au téléchargement, puis une qui ne démarre pas
printf 'FROM caddy:2\nLABEL essai=ancien\n' | docker build -q -t zlcompta-essai-caddy:ancien - >/dev/null
printf 'FROM caddy:2\nCMD ["false"]\n' | docker build -q -t zlcompta-essai-caddy:casse - >/dev/null
docker tag caddy:2 zlcompta-essai-caddy:bon
printf '#!/bin/sh\ncase "$*" in *"compose.yml pull -q caddy") exec %s tag "zlcompta-essai-caddy:$(cat %s/caddy)" caddy:2;; *) exec %s "$@";; esac\n' "$(command -v docker)" "$T" "$(command -v docker)" > "$T/bin/docker"
chmod +x "$T/bin/docker"; echo ancien > "$T/caddy"; docker tag zlcompta-essai-caddy:ancien caddy:2
caddy_est() { [ "$(docker inspect -f '{{.Image}}' "$($SITE ps -q caddy)")" = "$(docker image inspect -f '{{.Id}}' "zlcompta-essai-caddy:$1")" ]; }

$SITE build -q portail
cabinet=$($SITE run --rm --no-deps -T portail python -c "
from pathlib import Path; from app.portal.registry import Registry, ON_PORTAL
print(Registry(Path('/data/portail.db')).add('Cabinet essai', 'Essai', '', ON_PORTAL)['slug'])")
$SITE up -d
for _ in $(seq 60); do panne=$($SITE exec -T portail cat /tmp/zlcompta-espaces-en-panne 2>/dev/null) && break; sleep 1; done
[ -z "${panne-absent}" ] || rate "les espaces ne démarrent pas"
depart=$(schema "$cabinet")
$SITE exec -T portail sh -c 'echo avant > /data/cabinets/demo/temoin.txt'

echo "--- Rien de nouveau"
echo v90.0.0 > "$T/derniere"
$MAJ nuit | grep "à jour" || rate "la version en place a été réinstallée"

echo "--- Caddy se met à jour seul, et revient en arrière s'il ne répond plus"
echo bon > "$T/caddy"; $MAJ nuit | grep "Caddy mis à jour" || rate "Caddy pas mis à jour"
caddy_est bon && site_ouvert || rate "mauvais Caddy en place"
echo casse > "$T/caddy"; ZLCOMPTA_MAJ_ATTENTE_CADDY=5 $MAJ nuit | grep "Caddy annulée" || rate "Caddy cassé non signalé"
caddy_est bon && site_ouvert || rate "Caddy pas remis en place"
$MAJ nuit | grep "Caddy" && rate "le Caddy cassé a été réessayé"
echo bon > "$T/caddy"

echo "--- Une version qui marche, avec une base modifiée"
etape 1 pass; publier v90.1.0; echo v90.1.0 > "$T/derniere"
$MAJ nuit || rate "v90.1.0 aurait dû s'installer"
site_ouvert
[ "$(schema "$cabinet")" = $((depart + 1)) ] || rate "base du cabinet pas à jour"
[ "$(temoin)" = avant ] || rate "données perdues"
[ "$($SITE exec -T portail cat /app/backend/VERSION)" = 90.1.0 ] || rate "mauvaise version affichée"

echo "--- Une version qui modifie la démonstration puis casse le cabinet : tout revient"
sain=$(git rev-parse HEAD)
etape 2 "assert __import__('os').environ['ZLCOMPTA_SPACE'] == 'demo'"; publier v90.2.0; echo v90.2.0 > "$T/derniere"
if $MAJ nuit; then rate "v90.2.0 aurait dû être annulée"; fi
site_ouvert
[ "$(git -C "$T/serveur" rev-parse HEAD)" = "$sain" ] || rate "mauvaise version en place"
for espace in demo "$cabinet"; do [ "$(schema "$espace")" = $((depart + 1)) ] || rate "base de $espace pas restaurée"; done
[ "$(temoin)" = avant ] || rate "données perdues"
[ "$($SITE exec -T portail cat /app/backend/VERSION)" = 90.1.0 ] || rate "mauvaise image en place"
$MAJ nuit | grep "déjà échoué" || rate "la version en échec a été réessayée"

echo "--- Coupure en pleine bascule, puis reprise au redémarrage"
git reset -q --hard v90.1.0; etape 2 pass; git commit -qam corrige; git tag v90.3.0; git push -q -f origin HEAD:main v90.3.0
echo v90.3.0 > "$T/derniere"
setsid "$MAJ" nuit & pid=$!
for _ in $(seq 600); do grep -qs etape=bascule "$ZLCOMPTA_MAJ_DIR/en-cours" && break; sleep 0.1; done
sleep 3; kill -9 -- "-$pid"; wait "$pid" 2>/dev/null || true
[ -f "$ZLCOMPTA_MAJ_DIR/en-cours" ] || rate "la coupure est arrivée trop tard pour cet essai"
$MAJ reprendre || true
[ ! -f "$ZLCOMPTA_MAJ_DIR/en-cours" ] || rate "la reprise a échoué"
site_ouvert
[ "$(schema demo)" = $((depart + 1)) ] || rate "base pas restaurée après la coupure"
[ "$(temoin)" = avant ] || rate "données perdues"

echo "--- La même version s'installe la nuit suivante"
$MAJ nuit || rate "v90.3.0 aurait dû s'installer"
site_ouvert
[ "$(schema "$cabinet")" = $((depart + 2)) ] || rate "base du cabinet pas à jour"
[ "$(ls "$ZLCOMPTA_MAJ_DIR/sauvegardes" | wc -l)" -le 3 ] || rate "trop de sauvegardes gardées"

echo "--- Une fois la clé de l'éditeur livrée, seule une version qu'il a signée s'installe"
signer() {  # crée la clé au premier appel, puis signe la version $1
  docker run --rm --user 0 --network none --entrypoint python -v "$T/cle:/cle" zlcompta-essai-base -c '
import base64, json, sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
f = Path("/cle/privee"); f.exists() or f.write_bytes(Ed25519PrivateKey.generate().private_bytes_raw())
key = Ed25519PrivateKey.from_private_bytes(f.read_bytes())
Path("/cle/publique").write_text(base64.b64encode(key.public_key().public_bytes_raw()).decode())
name = "web-" + sys.argv[1]
print(json.dumps({name: base64.b64encode(key.sign(f"zlcompta-publication\n{name}\n{sys.argv[2]}".encode())).decode()}))' "$1" "$(git rev-parse "$1")"
}
mkdir "$T/cle" packaging
signer v90.3.0 > /dev/null; cp "$T/cle/publique" packaging/cle-publication.txt; publier v90.4.0; echo v90.4.0 > "$T/derniere"
$MAJ nuit || rate "v90.4.0, qui apporte la clé, aurait dû s'installer"
echo suite > suite.txt; publier v90.5.0; echo v90.5.0 > "$T/derniere"
if $MAJ nuit; then rate "v90.5.0 n'est pas signée"; fi
signer v90.4.0 > "$T/signatures.json"
if $MAJ nuit; then rate "v90.5.0 porte la signature d'une autre version"; fi
signer v90.5.0 > "$T/signatures.json"
$MAJ nuit || rate "v90.5.0, signée, aurait dû s'installer"
site_ouvert
[ "$($SITE exec -T portail cat /app/backend/VERSION)" = 90.5.0 ] || rate "v90.5.0 pas en place"
echo "Tous les essais ont réussi."
