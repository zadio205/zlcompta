#!/usr/bin/env bash
# Mise à jour du portail web vers la dernière version publiée sur GitHub (page « Releases »).
#
#   sudo deploy/web/mise-a-jour.sh installer            la lance chaque nuit à 4 h, heure de La Réunion
#   sudo deploy/web/mise-a-jour.sh maintenant           tout de suite, même si cette version a déjà échoué
#   sudo deploy/web/mise-a-jour.sh maintenant v1.2.3    une version précise, plus récente que celle en place
#   journalctl -u zlcompta-maj                          ce qui s'est passé les nuits précédentes
#
# La nouvelle version est construite pendant que le site tourne. Le site est ensuite fermé, les données copiées, la nouvelle
# version démarrée et chaque cabinet vérifié. Au moindre problème, l'ancienne version ET ses données reviennent avant la
# réouverture : une base modifiée par la nouvelle version ne serait plus lisible par l'ancienne.
set -euo pipefail

ICI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEPOT=$(cd "$ICI/../.." && pwd)
DOSSIER=${ZLCOMPTA_MAJ_DIR:-/var/lib/zlcompta-maj}
EN_COURS=$DOSSIER/en-cours       # présent seulement pendant la bascule : sert à reprendre après une coupure
IMAGE=zlcompta-serveur
GARDER=3                         # nombre de sauvegardes conservées
ATTENTE_MAX=${ZLCOMPTA_MAJ_ATTENTE:-1800}     # secondes laissées à tous les cabinets pour démarrer
ATTENTE_PANNE=${ZLCOMPTA_MAJ_ATTENTE_PANNE:-120}  # secondes laissées à un cabinet en panne pour se relever

dire() { echo "$*"; }

# Le dossier appartient souvent à un autre utilisateur que root : git travaille sous son nom, pour ne pas changer les droits
depot() {
  local proprietaire; proprietaire=$(stat -c %U "$DEPOT")
  if [ "$proprietaire" = root ]; then git -C "$DEPOT" "$@"; else runuser -u "$proprietaire" -- git -C "$DEPOT" "$@"; fi
}

compose() { docker compose -f "$DEPOT/deploy/web/compose.yml" "$@"; }

# Commande lancée en root sur les données du portail, sans réseau
sur_les_donnees() {
  local image=$1 volume=$2; shift 2
  docker run --rm --user 0 --network none --entrypoint sh -v "$volume:/data" -v "$DOSSIER/sauvegardes:/sauvegardes" "$image" -c "$@"
}

reglage() { sed -n "s/^$1=//p" "$ICI/.env" 2>/dev/null | tail -n 1 | tr -d "\"' \r"; }

prevenir() {
  local sujet=$1 texte=$2 adresse
  dire "$sujet"; dire "$texte"
  adresse=$(reglage ZLCOMPTA_MAJ_EMAIL)
  [ -n "$adresse" ] || return 0
  compose run --rm --no-deps -T portail python -c 'import sys; from app.services.mailer import send; send(*sys.argv[1:])' \
    "$adresse" "$sujet" "$texte" </dev/null >/dev/null 2>&1 || dire "L'e-mail d'information n'a pas pu partir."
}

# Un même empêchement, retrouvé chaque nuit, n'est signalé par e-mail qu'une fois
empecher() {
  local version=$1 motif=$2
  if [ "$(cat "$DOSSIER/signale" 2>/dev/null)" = "$version $motif" ]; then
    dire "$version pas installée : $motif"
  else
    prevenir "ZLCompta : $version pas installée" "$motif Le site continue de fonctionner avec la version en place."
    echo "$version $motif" > "$DOSSIER/signale"
  fi
  exit 1
}

derniere_version() {
  local page
  page=$(depot remote get-url origin | sed -e 's|^git@github.com:|https://github.com/|' -e 's|\.git$||')/releases/latest
  page=$(curl -fsSL --retry 3 --max-time 60 -o /dev/null -w '%{url_effective}' "$page") || return 1
  case $page in */releases/tag/*) echo "${page##*/}" ;; esac
}

# Le portail inscrit ici, après chaque tour des cabinets, ceux qui ne démarrent pas. Fichier absent : premier tour inachevé.
en_panne() { compose exec -T portail cat /tmp/zlcompta-espaces-en-panne 2>/dev/null </dev/null; }

# Quand l'éditeur a une clé (packaging/cle-publication.txt de la version EN PLACE), la nouvelle version doit porter sa
# signature, faite hors de GitHub : un compte GitHub volé ne suffit pas à installer quoi que ce soit ici.
signature_valable() {
  local version=$1 commit=$2 image=$3 cle depot_web signatures
  cle=$(depot show HEAD:packaging/cle-publication.txt 2>/dev/null | tr -d '[:space:]') || cle=""
  [ -n "$cle" ] || return 0
  depot_web=$(depot remote get-url origin | sed -e 's|^git@github.com:|https://github.com/|' -e 's|\.git$||')
  signatures=$(curl -fsSL --retry 3 --max-time 60 "$depot_web/releases/download/$version/signatures.json") || return 1
  docker run --rm -i --network none --entrypoint python "$image" -c '
import base64, json, sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
key, name, commit = sys.argv[1:]
signature = base64.b64decode(json.load(sys.stdin)[name])
Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(signature, f"zlcompta-publication\n{name}\n{commit}".encode())
' "$cle" "web-$version" "$commit" <<<"$signatures" >/dev/null 2>&1
}

# Réussit quand tous les cabinets répondent, sauf ceux qui étaient déjà en panne ($1)
tout_repond() {
  local avant=$1 debut=$SECONDS panne_depuis="" liste nouveaux id
  while [ $((SECONDS - debut)) -lt "$ATTENTE_MAX" ]; do
    id=$(compose ps -aq portail) || return 1
    if [ "$(docker inspect -f '{{.RestartCount}}' "$id")" -gt 2 ]; then dire "Le portail s'arrête dès son démarrage."; return 1; fi
    if liste=$(en_panne); then
      nouveaux=$(comm -13 <(sort <<<"$avant") <(sort <<<"$liste") | sed '/^$/d')
      if [ -z "$nouveaux" ]; then return 0; fi
      panne_depuis=${panne_depuis:-$SECONDS}
      if [ $((SECONDS - panne_depuis)) -ge "$ATTENTE_PANNE" ]; then dire "Espaces qui ne démarrent plus :" $nouveaux; return 1; fi
    fi
    sleep 2
  done
  dire "Les espaces n'ont pas tous démarré à temps."
  return 1
}

noter() { sed -n "s/^$1=//p" "$EN_COURS"; }

# Remet l'ancienne version, et ses données si la nouvelle a pu y toucher. Relançable : « en-cours » n'est effacé qu'à la fin.
revenir() {
  local version ancienne image volume sauvegarde etape avant
  version=$(noter version) ancienne=$(noter ancienne) image=$(noter image) volume=$(noter volume)
  sauvegarde=$(noter sauvegarde) etape=$(noter etape) avant=$(noter panne | tr ' ' '\n')
  dire "Retour à la version précédente."
  compose stop || return 1
  if [ "$etape" = bascule ]; then
    # L'archive est relue en entier avant d'effacer quoi que ce soit
    sur_les_donnees "$image" "$volume" "gzip -t /sauvegardes/$sauvegarde && find /data -mindepth 1 -delete && tar -xzpf /sauvegardes/$sauvegarde --numeric-owner -C /data" || return 1
  fi
  docker tag "$image" "$IMAGE:latest" || return 1
  depot checkout -q "$ancienne" || return 1
  compose up -d --no-build --force-recreate portail || return 1
  tout_repond "$avant" || return 1
  compose up -d --no-build --force-recreate caddy || return 1
  if [ "$etape" = arret ] || [ -n "${INTERROMPUE:-}" ]; then
    rm -f "$EN_COURS"
    prevenir "ZLCompta : $version interrompue" "La mise à jour vers $version s'est arrêtée en route (coupure, redémarrage du serveur ou copie des données impossible). Le site est revenu à la version précédente, avec les données d'avant la mise à jour. Nouvel essai la nuit prochaine."
    return 0
  fi
  noter commit > "$DOSSIER/echec"
  rm -f "$EN_COURS"
  prevenir "ZLCompta : $version annulée" "La version $version n'a pas démarré correctement. Le site est revenu à la version précédente, avec les données d'avant la mise à jour. Cette version ne sera plus essayée automatiquement : publiez une version corrigée. Détail sur le serveur : journalctl -u zlcompta-maj"
}

a_la_sortie() {
  local code=$?
  trap - EXIT
  [ -z "${TEMPORAIRE:-}" ] || rm -rf "$TEMPORAIRE"
  if [ -f "$EN_COURS" ]; then
    code=1
    revenir || prevenir "ZLCompta : le site est peut-être arrêté" "La mise à jour a échoué et le retour à la version précédente aussi. Les données d'avant la mise à jour sont dans $DOSSIER/sauvegardes. Pour réessayer le retour : sudo $ICI/mise-a-jour.sh reprendre"
  fi
  exit "$code"
}

mettre_a_jour() {
  local version=$1 force=$2 commit conteneur image volume place besoin sauvegarde avant precedente
  if [ -z "$version" ]; then
    version=$(derniere_version) || { dire "GitHub ne répond pas : nouvel essai la nuit prochaine."; exit 1; }
    [ -n "$version" ] || { dire "Aucune version publiée."; exit 0; }
  fi
  [[ $version =~ ^v[0-9][0-9A-Za-z.-]*$ ]] || { dire "Nom de version inattendu : $version"; exit 1; }
  depot fetch -q --force origin "refs/tags/$version:refs/tags/$version" || { dire "Version $version introuvable, ou GitHub ne répond pas."; exit 1; }
  commit=$(depot rev-parse "$version^{commit}")
  # Jamais en arrière : une base déjà modifiée ne serait plus lisible
  if depot merge-base --is-ancestor "$commit" HEAD; then dire "Le site est à jour (dernière version publiée : $version)."; exit 0; fi
  depot merge-base --is-ancestor HEAD "$commit" || empecher "$version" "Cette version ne contient pas tout ce qui est déjà installé."
  if [ -z "$force" ] && [ "$(cat "$DOSSIER/echec" 2>/dev/null)" = "$commit" ]; then dire "$version a déjà échoué : en attente d'une version corrigée."; exit 0; fi
  [ -z "$(depot status --porcelain --untracked-files=no)" ] || empecher "$version" "Des fichiers de ZLCompta ont été modifiés à la main sur le serveur."

  conteneur=$(compose ps -q portail)
  [ -n "$conteneur" ] || empecher "$version" "Le portail n'est pas démarré."
  image=$(docker inspect -f '{{.Image}}' "$conteneur")
  volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$conteneur")
  [ -n "$volume" ] || empecher "$version" "Le volume des données est introuvable."

  signature_valable "$version" "$commit" "$image" || empecher "$version" "Cette version ne porte pas la signature de l'éditeur."

  # Place pour la copie des données, l'image et la marge du système, en Mo
  besoin=$(($(sur_les_donnees "$image" "$volume" 'du -sm /data | cut -f1') + 4000))
  place=$(df -Pm "$DOSSIER" | awk 'NR == 2 {print $4}')
  [ "$place" -ge "$besoin" ] || empecher "$version" "Le disque du serveur est trop plein : il faut $besoin Mo libres."

  dire "Préparation de $version, le site reste ouvert."
  TEMPORAIRE=$(mktemp -d)
  depot archive "$commit" | tar -x -C "$TEMPORAIRE"
  docker compose -f "$TEMPORAIRE/deploy/web/compose.yml" --env-file "$ICI/.env" config -q || empecher "$version" "Un réglage manque dans deploy/web/.env."
  docker compose -f "$TEMPORAIRE/deploy/web/compose.yml" --env-file "$ICI/.env" pull -q --ignore-buildable --policy missing || empecher "$version" "Un composant n'a pas pu être téléchargé."
  # Derniers correctifs du système et de Python ; hors ligne, la construction garde les images déjà là
  sed -n 's/^FROM \([^ ]*\).*/\1/p' "$TEMPORAIRE/Dockerfile" | while read -r base; do docker pull -q "$base" >/dev/null 2>&1 || true; done
  docker build -q --build-arg "VERSION=${version#v}" -t "$IMAGE:nouvelle" "$TEMPORAIRE" || empecher "$version" "La construction a échoué."

  avant=$(en_panne || true)
  sauvegarde=$(date -u +%Y%m%d-%H%M%S)-avant-$version.tar.gz
  precedente=$(docker image inspect -f '{{.Id}}' "$IMAGE:precedente" 2>/dev/null || true)
  docker tag "$image" "$IMAGE:precedente"   # garde un nom, donc jamais effacée par un nettoyage
  {
    echo "version=$version"; echo "commit=$commit"
    echo "ancienne=$(depot symbolic-ref --short -q HEAD || depot rev-parse HEAD)"
    echo "image=$image"; echo "volume=$volume"; echo "sauvegarde=$sauvegarde"; echo "panne=$(echo $avant)"; echo "etape=arret"
  } > "$EN_COURS.partiel"
  sync "$EN_COURS.partiel"; mv "$EN_COURS.partiel" "$EN_COURS"

  dire "Fermeture du site et copie des données."
  compose stop
  sur_les_donnees "$image" "$volume" "tar --numeric-owner -cf - -C /data . | gzip -1 > /sauvegardes/$sauvegarde.partiel && gzip -t /sauvegardes/$sauvegarde.partiel && tar -tzf /sauvegardes/$sauvegarde.partiel ./portail.db >/dev/null && mv /sauvegardes/$sauvegarde.partiel /sauvegardes/$sauvegarde"
  sync -f "$DOSSIER/sauvegardes"
  sed 's/^etape=.*/etape=bascule/' "$EN_COURS" > "$EN_COURS.partiel"; sync "$EN_COURS.partiel"; mv "$EN_COURS.partiel" "$EN_COURS"

  dire "Démarrage de $version."
  docker tag "$IMAGE:nouvelle" "$IMAGE:latest"
  depot checkout -q --detach "$commit"
  compose up -d --no-build --force-recreate portail
  tout_repond "$avant"          # le site est encore fermé : rien de saisi ne peut être perdu par un retour en arrière
  compose up -d --no-build --force-recreate caddy
  rm -f "$EN_COURS" "$DOSSIER/echec" "$DOSSIER/signale"

  # Ménage : trois sauvegardes, une seule ancienne image
  docker image rm "$IMAGE:nouvelle" >/dev/null || true
  if [ -n "$precedente" ] && [ "$precedente" != "$image" ]; then docker image rm "$precedente" >/dev/null 2>&1 || true; fi
  docker builder prune -f --filter until=720h >/dev/null || true
  rm -f "$DOSSIER"/sauvegardes/*.partiel
  ls -1 "$DOSSIER"/sauvegardes/*.tar.gz | sort -r | tail -n +$((GARDER + 1)) | xargs -r -d '\n' rm -f
  prevenir "ZLCompta : $version en ligne" "Le site est passé à la version $version et tous les espaces répondent. Données d'avant la mise à jour : $DOSSIER/sauvegardes/$sauvegarde"
}

site_repond() {
  local domaine port
  domaine=$(reglage ZLCOMPTA_DOMAIN) port=$(reglage ZLCOMPTA_HTTPS_PORT)
  for _ in $(seq "${ZLCOMPTA_MAJ_ATTENTE_CADDY:-60}"); do
    curl -ksf --max-time 5 --noproxy '*' --resolve "$domaine:${port:-443}:127.0.0.1" -o /dev/null "https://$domaine:${port:-443}/api/health" && return 0
    sleep 1
  done
  return 1
}

# Caddy est exposé sur Internet : ses correctifs s'installent sans attendre une version de ZLCompta
mettre_a_jour_caddy() {
  local conteneur ancienne nouvelle
  conteneur=$(compose ps -q caddy)
  [ -n "$conteneur" ] || return 0
  ancienne=$(docker inspect -f '{{.Image}}' "$conteneur")
  compose pull -q caddy || { dire "Caddy : téléchargement impossible, nouvel essai la nuit prochaine."; return 0; }
  nouvelle=$(docker image inspect -f '{{.Id}}' caddy:2)
  [ "$nouvelle" != "$ancienne" ] || return 0
  if [ "$(cat "$DOSSIER/caddy-echec" 2>/dev/null)" != "$nouvelle" ]; then
    compose up -d --no-build --no-deps caddy || true
    if site_repond; then dire "Caddy mis à jour."; docker image rm "$ancienne" >/dev/null 2>&1 || true; return 0; fi
    echo "$nouvelle" > "$DOSSIER/caddy-echec"
    docker tag "$ancienne" caddy:2
    compose up -d --no-build --no-deps --force-recreate caddy
    prevenir "ZLCompta : mise à jour de Caddy annulée" "La dernière version de Caddy ne répondait pas : la précédente a été remise. Le site fonctionne."
  else
    docker tag "$ancienne" caddy:2
  fi
}

installer() {
  local unites=/etc/systemd/system
  compose config -q
  cat > $unites/zlcompta-maj.service <<UNITE
[Unit]
Description=Mise à jour du portail ZLCompta
Wants=network-online.target
After=docker.service network-online.target

[Service]
Type=oneshot
Environment=HOME=/root
ExecStart="$ICI/mise-a-jour.sh" nuit
UNITE
  cat > $unites/zlcompta-maj.timer <<UNITE
[Unit]
Description=Mise à jour du portail ZLCompta, chaque nuit

[Timer]
OnCalendar=*-*-* 04:00:00 Indian/Reunion

[Install]
WantedBy=timers.target
UNITE
  cat > $unites/zlcompta-maj-reprise.service <<UNITE
[Unit]
Description=Retour à la version précédente de ZLCompta après une mise à jour interrompue
After=docker.service
Requires=docker.service
ConditionPathExists=$EN_COURS

[Service]
Type=oneshot
Environment=HOME=/root
ExecStart="$ICI/mise-a-jour.sh" reprendre

[Install]
WantedBy=multi-user.target
UNITE
  systemctl daemon-reload
  systemctl enable --now zlcompta-maj.timer
  systemctl enable zlcompta-maj-reprise.service
  dire "C'est réglé : chaque nuit à 4 h (La Réunion), le serveur installe la dernière version publiée."
}

main() {
  [ "$(id -u)" = 0 ] || { dire "Lancez cette commande avec sudo."; exit 1; }
  umask 077
  mkdir -p "$DOSSIER/sauvegardes"
  exec 9> "$DOSSIER/verrou"
  # La nuit, la copie externe peut ne pas être finie : on l'attend
  flock -w "$([ "${1:-}" = nuit ] && echo 7200 || echo 0)" 9 || { dire "Une mise à jour ou une copie est déjà en cours."; exit 1; }
  case ${1:-} in
    installer) installer ;;
    nuit | maintenant | reprendre)
      trap a_la_sortie EXIT
      trap 'INTERROMPUE=oui; exit 1' INT TERM HUP
      # Une mise à jour interrompue (coupure, redémarrage) est d'abord annulée par a_la_sortie
      if [ -f "$EN_COURS" ]; then INTERROMPUE=oui; exit 1; fi
      case $1 in
        nuit) mettre_a_jour_caddy || dire "Caddy n'a pas pu être mis à jour."; mettre_a_jour "" "" ;;
        maintenant) mettre_a_jour "${2:-}" oui ;;
        reprendre) dire "Rien à reprendre." ;;
      esac ;;
    *) sed -n '2,/^set /{/^#/s/^# \{0,1\}//p}' "${BASH_SOURCE[0]}"; exit 2 ;;
  esac
}

# Bash lit un script au fil de l'exécution, et la mise à jour remplace ce fichier : tout est chargé avant de commencer
main "$@"; exit
