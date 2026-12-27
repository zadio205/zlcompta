#!/usr/bin/env bash
# Lance le portail chez Clever Cloud (CC_RUN_COMMAND), ou crée un lien :
#   bash deploy/clever-cloud/demarrer.sh lien-proprietaire "Prénom Nom"
set -euo pipefail
cd "$(dirname "$0")/../../backend"
export ZLCOMPTA_DATA_DIR="${ZLCOMPTA_DATA_DIR:-$(dirname "$PWD")/donnees}"
export ZLCOMPTA_BEHIND_PROXY=1
# Une seule instance, sur un disque réseau : voir app/portal/lease.py
export ZLCOMPTA_NETWORK_DISK=1
export ZLCOMPTA_PORT="${PORT:-8080}"
# L'adresse des visiteurs n'est lue que dans les en-têtes posés par Clever Cloud
export FORWARDED_ALLOW_IPS="${CC_REVERSE_PROXY_IPS:-127.0.0.1}"
# Sans ce disque, toutes les données disparaîtraient au prochain déploiement
if ! mountpoint -q "$ZLCOMPTA_DATA_DIR" && [ "${ZLCOMPTA_SANS_BUCKET:-}" != 1 ]; then
  echo "Le FS Bucket n'est pas monté sur $ZLCOMPTA_DATA_DIR : démarrage refusé." >&2
  exit 1
fi
exec python server_entry.py portail "$@"
