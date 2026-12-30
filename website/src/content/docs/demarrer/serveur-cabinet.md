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

Pour un accès sans mot de passe, par lien d'invitation, voir la [version web sur invitation](../version-web/).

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

Avec Python 3.12 ou plus récent et Node.js 22 ou plus récent :

```bash
cd frontend && npm ci && npm run build
cd ../backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python server_entry.py server --name compta.cabinet.local
```

Le programme doit rester ouvert. Pensez à autoriser le port `8443` dans le pare-feu, uniquement pour le réseau du cabinet.

## Premier démarrage

1. Ouvrez `https://nom-du-serveur:8443`. Le navigateur affiche un avertissement, car le certificat est créé par ZLCompta et non par une autorité reconnue. La connexion est bien chiffrée. Pour supprimer l'avertissement, installez le fichier `tls/serveur.crt` du dossier de données sur les postes, ou fournissez le certificat du cabinet avec `--tls-cert` et `--tls-key`.
2. Saisissez le code de premier démarrage et créez le compte de l'expert-comptable.
3. Dans le menu du profil, en bas à gauche, ouvrez **Comptes du cabinet** pour ajouter les collaborateurs et choisir leurs dossiers. Chacun reçoit un mot de passe temporaire, à remplacer à la première connexion.

## Reprendre les données d'un poste

1. Sur le poste, **Sauvegarde** puis téléchargez l'archive `.zip`.
2. Sur le serveur, connecté en expert-comptable, **Sauvegarde** puis restaurez cette archive.
3. Reconnectez-vous. Les comptes créés sur le serveur sont conservés.
4. Dans **Comptes du cabinet**, attribuez de nouveau les dossiers aux collaborateurs qui n'ont pas accès à tous.

Les identifiants des partenaires EDI et les clés API des assistants IA suivent avec une archive faite par une version récente. Sinon, saisissez-les de nouveau. Les clés d'accès du connecteur IA, elles, sont à recréer.

## Qui peut faire quoi

| Action | Expert-comptable | Collaborateur |
|---|---|---|
| Dossiers visibles | Tous | Ceux qui lui sont attribués |
| Saisie, banque, GED, révision, états, liasses, télétransmission | Oui | Oui |
| Valider des écritures, verrouiller la TVA | Oui | Seulement si le droit lui est donné |
| Statut « Validé EC » en révision, clôture d'exercice | Oui | Non |
| Comptes du cabinet, sauvegarde et restauration | Oui | Non |
| Configuration EDI, fournisseur IA, clés du connecteur IA | Oui | Non |
| Taux et formulaires des millésimes, communs à tous les dossiers | Oui | Consultation |

### Attribuer les dossiers

Dans **Comptes du cabinet**, cliquez sur le nombre de dossiers en face d'un collaborateur, cochez les siens, puis **Enregistrer les dossiers**. Le changement est immédiat, sans reconnexion. **Tous les dossiers** donne aussi accès à ceux créés plus tard.

Un nouveau compte ne voit aucun dossier tant que rien n'est coché. Un collaborateur qui crée un dossier y a accès. Les clés du connecteur IA ont leur propre liste de dossiers.

### Donner le droit de valider

Valider une écriture est définitif. Un collaborateur prépare donc des écritures **en brouillard**, que l'expert-comptable valide. Pour lui laisser cette étape, cochez **Peut valider** en face de son nom, dans **Comptes du cabinet**. Ce droit couvre aussi le verrouillage d'une période de TVA. Il est retiré par défaut, y compris aux comptes créés avant cette version.

### Travailler à deux sur la même écriture

Si un collègue modifie une écriture en brouillard pendant que vous l'avez ouverte, ZLCompta refuse votre enregistrement et vous prévient. Votre saisie reste affichée. Le bouton **Ouvrir la version actuelle** montre ce que votre collègue a enregistré. La validation et la suppression sont protégées de la même façon.

### Accès et signature

Un client du cabinet se connecte à la même adresse, mais n'ouvre que son [espace client](../../cabinet/espace-client/). La piste d'audit est signée du nom de la personne connectée.

## Sauvegardes

Une archive complète est créée chaque jour dans le dossier `backups` des données. Les 14 dernières archives automatiques sont conservées. Vos sauvegardes manuelles ne sont jamais effacées. Elles sont sur la même machine : **copiez-les aussi ailleurs**.

## Mettre à jour

Quand une nouvelle version est publiée, un message s'affiche en haut de l'écran de l'expert-comptable. Prévenez vos collègues, puis :

1. Dans **Sauvegarde**, téléchargez une sauvegarde complète et gardez-la ailleurs que sur le serveur.
2. Sur le serveur, dans le dossier `zlcompta`, remplacez `v1.2.3` par la version annoncée :

```bash
git fetch --tags
git checkout v1.2.3
docker compose -f deploy/serveur/compose.yml up -d --build
```

Sans Docker, arrêtez le programme, faites le même `git checkout`, relancez les commandes d'[installation](#installer-sans-docker), puis le programme.

Ne revenez pas à une version plus ancienne avec la même base : elle ne saurait plus la lire. Restaurez la sauvegarde de l'étape 1.

## Depuis un téléphone

L'adresse du serveur s'ouvre aussi dans Safari ou Chrome sur un téléphone relié au réseau du cabinet ou à son VPN. Le bouton en haut à gauche ouvre le menu. Les tableaux larges se font glisser avec le doigt.

## Mot de passe oublié

L'expert-comptable réinitialise celui d'un collaborateur dans **Comptes du cabinet**. S'il a perdu le sien, lancez sur le serveur :

```bash
docker compose -f deploy/serveur/compose.yml exec zlcompta python server_entry.py server reset-password prenom.nom
```

## Accès depuis l'extérieur

Pour les collaborateurs, passez par le VPN du cabinet. N'ouvrez pas le port `8443` directement sur Internet.

Pour l'espace client, un VPN est rarement possible. Placez alors le serveur derrière un reverse proxy HTTPS avec un certificat reconnu, et faites valider cette ouverture par la personne qui gère le réseau du cabinet. Le mode serveur reste un prototype.

Si le cabinet a déjà un reverse proxy HTTPS, lancez ZLCompta avec `--behind-proxy`. Le proxy doit transmettre l'en-tête `Host`. S'il est sur une autre machine, indiquez son adresse dans la variable `FORWARDED_ALLOW_IPS`.
