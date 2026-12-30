#!/usr/bin/env bash
# Copie chiffrée de toutes les données du portail hors du serveur, avec restic. Le site reste ouvert.
#
#   sudo deploy/web/copie-externe.sh installer               vérifie les réglages, fait la première copie, puis une chaque nuit à 2 h 30
#   sudo deploy/web/copie-externe.sh maintenant              une copie tout de suite
#   sudo deploy/web/copie-externe.sh lister                  les copies disponibles
#   sudo deploy/web/copie-externe.sh verifier                relit la dernière copie et contrôle chaque base (aussi fait chaque dimanche)
#   sudo deploy/web/copie-externe.sh restaurer [copie]       remet la dernière copie, ou celle indiquée, sur un serveur neuf
#   sudo deploy/web/copie-externe.sh restaurer --remplacer [copie]    sur ce serveur : les données en place sont mises de côté
#   journalctl -u zlcompta-copie                             ce qui s'est passé les nuits précédentes
#
# Réglages dans deploy/web/.env : ZLCOMPTA_COPIE_DEPOT, ZLCOMPTA_COPIE_CLE, ZLCOMPTA_COPIE_SECRET, ZLCOMPTA_COPIE_PHRASE.
# Sont gardées 14 copies quotidiennes, 8 hebdomadaires et 12 mensuelles.
set -euo pipefail

ICI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DOSSIER=${ZLCOMPTA_MAJ_DIR:-/var/lib/zlcompta-maj}   # le même verrou que mise-a-jour.sh : jamais les deux à la fois
RESTIC=restic/restic:0.18.1
IMAGE=zlcompta-serveur

dire() { echo "$*"; }
arreter() { MOTIF=$*; dire "$*" >&2; exit 1; }
compose() { docker compose -f "$ICI/compose.yml" "$@"; }

# Valeur d'un réglage de .env, sans les apostrophes qui l'entourent
reglage() { sed -n "s/^$1=//p" "$ICI/.env" 2>/dev/null | tail -n 1 | tr -d '\r' | sed -e "s/^'\(.*\)'\$/\1/" -e 's/^"\(.*\)"$/\1/'; }

prevenir() {
  local adresse; adresse=$(reglage ZLCOMPTA_MAJ_EMAIL)
  [ -n "$adresse" ] || return 0
  compose run --rm --no-deps -T portail python -c 'import sys; from app.services.mailer import send; send(*sys.argv[1:])' \
    "$adresse" "$1" "$2" </dev/null >/dev/null 2>&1 || dire "L'e-mail d'information n'a pas pu partir."
}

lire_reglages() {
  DEPOT=$(reglage ZLCOMPTA_COPIE_DEPOT)
  [ -n "$DEPOT" ] || arreter "Indiquez l'espace de stockage dans deploy/web/.env : ZLCOMPTA_COPIE_DEPOT."
  export RESTIC_PASSWORD AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY RESTIC_REPOSITORY
  RESTIC_PASSWORD=$(reglage ZLCOMPTA_COPIE_PHRASE) AWS_ACCESS_KEY_ID=$(reglage ZLCOMPTA_COPIE_CLE) AWS_SECRET_ACCESS_KEY=$(reglage ZLCOMPTA_COPIE_SECRET)
  MONTAGE=()
  case $DEPOT in
    /*) MONTAGE=(-v "$DEPOT:/depot"); RESTIC_REPOSITORY=/depot ;;   # autre disque ou partage réseau, déjà monté
    s3:https://*) RESTIC_REPOSITORY=$DEPOT
      [ -n "$AWS_ACCESS_KEY_ID" ] && [ -n "$AWS_SECRET_ACCESS_KEY" ] || arreter "Indiquez ZLCOMPTA_COPIE_CLE et ZLCOMPTA_COPIE_SECRET dans deploy/web/.env." ;;
    *) arreter "ZLCOMPTA_COPIE_DEPOT doit commencer par « s3:https:// », ou être le chemin d'un autre disque." ;;
  esac
}

# Les secrets passent par l'environnement : ils n'apparaissent pas dans la liste des programmes
restic() {
  local options=()
  while [ "$1" != -- ]; do options+=("$1"); shift; done; shift
  docker run --rm --hostname zlcompta -e RESTIC_REPOSITORY -e RESTIC_PASSWORD -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY \
    -v zlcompta-copie-cache:/root/.cache/restic ${MONTAGE[@]+"${MONTAGE[@]}"} ${options[@]+"${options[@]}"} "$RESTIC" --quiet "$@"
}

volume_des_donnees() {
  local conteneur; conteneur=$(compose ps -aq portail)
  [ -n "$conteneur" ] || arreter "Le portail n'est pas encore installé : lancez d'abord « docker compose -f deploy/web/compose.yml up -d --build »."
  VOLUME=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$conteneur")
  [ -n "$VOLUME" ] || arreter "Le volume des données est introuvable."
}

# Commande lancée en root sur les données, sans réseau, avec le Python de l'image
sur_les_donnees() { docker run --rm --user 0 --network none -v "$VOLUME:/data" --entrypoint "$1" "$IMAGE" "${@:2}"; }

copier() {
  local abimees=""
  volume_des_donnees
  dire "Copie des bases."
  sur_les_donnees python -m app.portal.copy prendre /data || abimees=oui
  dire "Envoi chiffré."
  restic -v "$VOLUME:/data:ro" -- backup /data --tag portail \
    --exclude '/data/portail.db*' --exclude '/data/cabinets/*/zlcompta.db*' --exclude '/data/cabinets/*/backups' \
    --exclude '/data/cabinets/*/logs' --exclude '/data/.avant-*' --exclude '/data/.restauration' || arreter "L'envoi de la copie a échoué."
  sur_les_donnees rm -rf /data/.copie
  restic -- forget --tag portail --group-by tags --keep-daily 14 --keep-weekly 8 --keep-monthly 12 --prune || arreter "Les anciennes copies n'ont pas pu être effacées."
  [ -z "$abimees" ] || arreter "La copie est faite, mais la base d'un espace est illisible. Son nom est dans : journalctl -u zlcompta-copie"
  dire "Copie terminée."
}

verifier() {
  dire "Contrôle de la dernière copie."
  restic -- check --read-data-subset=10% || arreter "La copie externe est abîmée."
  TEMPORAIRE=$(mktemp -d "$DOSSIER/verification.XXXXXX")
  restic -v "$TEMPORAIRE:/cible" -- restore latest --tag portail --include /data/.copie --target /cible || arreter "La dernière copie n'a pas pu être relue."
  docker run --rm --user 0 --network none -v "$TEMPORAIRE/data:/data" --entrypoint python "$IMAGE" -m app.portal.copy verifier /data \
    || arreter "Une base de la dernière copie est abîmée ou manque."
}

restaurer() {
  local remplacer="" copie ancien
  if [ "${1:-}" = --remplacer ]; then remplacer=oui; shift; fi
  copie=${1:-latest}
  [ -n "$RESTIC_PASSWORD" ] || arreter "Indiquez dans deploy/web/.env la phrase de la copie : ZLCOMPTA_COPIE_PHRASE."
  docker image inspect "$IMAGE" >/dev/null 2>&1 || compose build -q
  [ -n "$(compose ps -aq portail)" ] || compose create --no-build portail
  volume_des_donnees
  if sur_les_donnees test -e /data/portail.db && [ -z "$remplacer" ]; then
    arreter "Ce serveur contient déjà des données. Pour les remplacer (elles seront mises de côté) : restaurer --remplacer"
  fi
  dire "Téléchargement de la copie. Les données en place ne sont pas encore touchées."
  sur_les_donnees rm -rf /data/.restauration
  restic -v "$VOLUME:/data" -- restore "$copie" --tag portail --target /data/.restauration || arreter "La copie n'a pas pu être téléchargée. Rien n'a changé."
  sur_les_donnees python -m app.portal.copy verifier /data/.restauration/data || arreter "Cette copie contient une base abîmée : choisissez-en une autre avec « lister ». Rien n'a changé."
  sur_les_donnees python -m app.portal.copy ranger /data/.restauration/data
  compose stop
  ancien=.avant-$(date -u +%Y%m%d-%H%M%S)
  sur_les_donnees sh -c "set -e; cd /data; mkdir -m 700 $ancien
    find . -mindepth 1 -maxdepth 1 ! -name '.avant-*' ! -name .restauration -exec mv {} $ancien/ \;
    find .restauration/data -mindepth 1 -maxdepth 1 -exec mv {} . \;
    rm -rf .restauration; rmdir $ancien 2>/dev/null || true"
  compose up -d --no-build
  dire "Données restaurées, le site redémarre."
  if [ -n "$remplacer" ]; then
    dire "Les données d'avant sont dans le dossier $ancien du volume. Une fois tout vérifié, effacez-les :"
    dire "  docker compose -f deploy/web/compose.yml exec --user 0 portail rm -rf /data/$ancien"
  fi
}

installer() {
  local unites=/etc/systemd/system
  if [ -z "$RESTIC_PASSWORD" ]; then
    RESTIC_PASSWORD=$(od -An -N20 -tx1 /dev/urandom | tr -d ' \n' | sed 's/..../&-/g; s/-$//')
    printf "\nZLCOMPTA_COPIE_PHRASE='%s'\n" "$RESTIC_PASSWORD" >> "$ICI/.env"
    dire ""
    dire "  PHRASE DE LA COPIE, à garder ailleurs que sur ce serveur (gestionnaire de mots de passe, coffre) :"
    dire "  $RESTIC_PASSWORD"
    dire "  Sans elle, personne ne pourra relire la copie si le serveur est perdu."
    dire ""
  fi
  if ! restic -- cat config >/dev/null 2>&1; then
    restic -- init || arreter "L'espace de stockage refuse la connexion, ou contient déjà une copie faite avec une autre phrase."
  fi
  copier
  verifier
  cat > $unites/zlcompta-copie.service <<UNITE
[Unit]
Description=Copie chiffrée du portail ZLCompta hors du serveur
Wants=network-online.target
After=docker.service network-online.target

[Service]
Type=oneshot
Environment=HOME=/root
ExecStart="$ICI/copie-externe.sh" nuit
UNITE
  cat > $unites/zlcompta-copie.timer <<UNITE
[Unit]
Description=Copie chiffrée du portail ZLCompta, chaque nuit

[Timer]
OnCalendar=*-*-* 02:30:00 Indian/Reunion
Persistent=true

[Install]
WantedBy=timers.target
UNITE
  systemctl daemon-reload
  systemctl enable --now zlcompta-copie.timer
  dire "C'est réglé : une copie chiffrée part chaque nuit à 2 h 30 (La Réunion)."
}

a_la_sortie() {
  local code=$?
  trap - EXIT
  [ -z "${TEMPORAIRE:-}" ] || rm -rf "$TEMPORAIRE"
  if [ "$code" != 0 ] && [ "${COMMANDE:-}" = nuit ]; then
    prevenir "ZLCompta : la copie externe a échoué" "${MOTIF:-La copie des données hors du serveur a échoué.} Le site fonctionne. Nouvel essai la nuit prochaine. Détail sur le serveur : journalctl -u zlcompta-copie"
  fi
  exit "$code"
}

main() {
  COMMANDE=${1:-}
  case $COMMANDE in
    installer | nuit | maintenant | lister | verifier | restaurer) ;;
    *) sed -n '2,/^set /{/^#/s/^# \{0,1\}//p}' "${BASH_SOURCE[0]}"; exit 2 ;;
  esac
  [ "$(id -u)" = 0 ] || { dire "Lancez cette commande avec sudo."; exit 1; }
  umask 077
  trap a_la_sortie EXIT
  lire_reglages
  if [ "$COMMANDE" != lister ]; then
    mkdir -p "$DOSSIER"
    exec 9> "$DOSSIER/verrou"
    flock -w "$([ "$COMMANDE" = nuit ] && echo 3600 || echo 0)" 9 || arreter "Une mise à jour ou une copie est déjà en cours."
  fi
  case $COMMANDE in
    installer) installer ;;
    maintenant) copier ;;
    nuit) copier; if [ "$(date +%u)" = 7 ]; then verifier; fi ;;
    lister) restic -- snapshots --tag portail ;;
    verifier) verifier ;;
    restaurer) restaurer "${@:2}" ;;
  esac
}

# Tout est chargé avant de commencer : une mise à jour peut remplacer ce fichier
main "$@"; exit
