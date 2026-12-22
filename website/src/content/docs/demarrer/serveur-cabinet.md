---
title: "Serveur du cabinet (navigateur)"
description: "Installer ZLCompta sur un poste ou un serveur du cabinet et y accéder à plusieurs depuis un navigateur."
sidebar:
  order: 4
---

:::caution
Le mode serveur est un **prototype**. Essayez-le avec une copie de vos données, et gardez l'accès limité au réseau du cabinet ou à son VPN.
:::

ZLCompta peut tourner sur **un seul ordinateur du cabinet** et s'ouvrir depuis le navigateur des autres postes. La base de données, les pièces et les sauvegardes restent sur cet ordinateur.

| | Application de bureau | Mode serveur |
|---|---|---|
| Où tourne ZLCompta | Sur votre poste | Sur un poste ou un serveur du cabinet |
| Accès | Fenêtre de l'application | Navigateur, à l'adresse `https://nom-du-serveur:8443` |
| Utilisateurs | Un seul poste | Plusieurs en même temps, chacun avec son compte |
| Données | Sur votre poste | Sur le serveur du cabinet |

## Installer avec Docker

Sur le serveur (Linux, ou Windows et macOS avec Docker Desktop) :

```bash
git clone https://github.com/zadio205/zlcompta.git
cd zlcompta
export ZLCOMPTA_SERVER_NAMES=compta.cabinet.local,192.168.1.20
docker compose -f deploy/serveur/compose.yml up -d --build
docker compose -f deploy/serveur/compose.yml logs zlcompta
```

`ZLCOMPTA_SERVER_NAMES` contient les noms et adresses IP que les collaborateurs taperont dans leur navigateur. La dernière commande affiche le **code de premier démarrage**.

## Installer sans Docker

Avec Python 3.12 ou plus récent et Node.js 20 ou plus récent :

```bash
cd frontend && npm ci && npm run build
cd ../backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python server_entry.py server --name compta.cabinet.local
```

Le programme doit rester ouvert. Pensez à autoriser le port `8443` dans le pare-feu, uniquement pour le réseau du cabinet.

## Premier démarrage

1. Ouvrez `https://nom-du-serveur:8443`. Le navigateur affiche un avertissement, car le certificat est créé par ZLCompta et non par une autorité reconnue. La connexion est bien chiffrée. Pour supprimer l'avertissement, installez le fichier `tls/serveur.crt` du dossier de données sur les postes, ou fournissez le certificat du cabinet avec `--tls-cert` et `--tls-key`.
2. Saisissez le code de premier démarrage et créez le compte de l'expert-comptable.
3. Dans le menu du profil, en bas à gauche, ouvrez **Comptes du cabinet** pour ajouter les collaborateurs. Chacun reçoit un mot de passe temporaire, à remplacer à la première connexion.

## Reprendre les données d'un poste

1. Sur le poste, **Sauvegarde** puis téléchargez l'archive `.zip`.
2. Sur le serveur, connecté en expert-comptable, **Sauvegarde** puis restaurez cette archive.
3. Reconnectez-vous. Les comptes créés sur le serveur sont conservés.

Les identifiants des partenaires EDI et les clés API des assistants IA sont à saisir de nouveau.

## Qui peut faire quoi

| Action | Expert-comptable | Collaborateur |
|---|---|---|
| Saisie, banque, GED, révision, états, liasses, télétransmission | Oui | Oui |
| Statut « Validé EC » en révision, clôture d'exercice | Oui | Non |
| Comptes du cabinet, sauvegarde et restauration | Oui | Non |
| Configuration EDI, fournisseur IA, clés du connecteur IA | Oui | Non |

Tous les comptes voient **tous les dossiers**. Les profils « Dirigeant » n'ont pas encore d'accès web. La piste d'audit est signée du nom de la personne connectée.

## Sauvegardes

Une archive complète est créée chaque jour dans le dossier `backups` des données. Les 30 dernières archives sont conservées, sauvegardes manuelles comprises. Elles sont sur la même machine : **copiez-les aussi ailleurs**.

## Mot de passe oublié

L'expert-comptable réinitialise celui d'un collaborateur dans **Comptes du cabinet**. S'il a perdu le sien, lancez sur le serveur :

```bash
docker compose -f deploy/serveur/compose.yml exec zlcompta python server_entry.py server reset-password prenom.nom
```

## Accès depuis l'extérieur

Passez par le VPN du cabinet. N'ouvrez pas le port `8443` sur Internet.

Si le cabinet a déjà un reverse proxy HTTPS, lancez ZLCompta avec `--behind-proxy`. Le proxy doit transmettre l'en-tête `Host`. S'il est sur une autre machine, indiquez son adresse dans la variable `FORWARDED_ALLOW_IPS`.
