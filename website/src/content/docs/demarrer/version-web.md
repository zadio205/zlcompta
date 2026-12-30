---
title: "Version web sur invitation"
description: "Ouvrir ZLCompta sur Internet, sans page de connexion : liens d'invitation, appareils reconnus et hébergement au choix du cabinet."
sidebar:
  order: 5
---

:::caution
La version web est un **prototype**. Essayez-la avec des dossiers fictifs, et faites contrôler l'installation avant d'y mettre de vrais clients.
:::

La version web est le même ZLCompta, ouvert dans un navigateur. Il n'y a **ni identifiant ni mot de passe** : chacun entre par un lien personnel, choisit un code à 6 chiffres et active son accès avec un code reçu par e-mail. Son appareil est ensuite reconnu.

## Qui invite qui

| Personne | Est invitée par | Voit |
|---|---|---|
| Propriétaire du logiciel | Une commande sur le serveur | La démonstration, la liste des cabinets et des entreprises, avec leurs utilisateurs |
| Expert-comptable | Le propriétaire | Tous les dossiers de son cabinet |
| Collaborateur | L'expert-comptable | Les dossiers qui lui sont attribués |
| Client | L'expert-comptable | Son [espace client](../../cabinet/espace-client/) |
| Dirigeant de TPE ou PME | Le propriétaire | L'espace de son entreprise : le [CRM](../../entreprise/version-entreprise/) |
| Équipe de l'entreprise | Le dirigeant | Le même espace, sans les accès ni les sauvegardes |

Le propriétaire voit le nom, le rôle et la dernière venue de chaque personne. Il ne voit aucun nom de dossier. Dès qu'un expert-comptable ou un dirigeant est entré dans son espace, le propriétaire ne peut plus y créer de lien.

:::note
L'écran du propriétaire n'ouvre aucun dossier. En revanche, la personne qui administre la machine d'hébergement peut techniquement lire ses disques, comme chez tout hébergeur. Un cabinet qui ne le souhaite pas choisit l'hébergement chez lui.
:::

## Entrer pour la première fois

1. Ouvrez le lien sur l'appareil que vous utiliserez. Il ne sert qu'une fois et expire après 7 jours.
2. Choisissez votre **code personnel** à 6 chiffres, puis cliquez sur **Continuer**.
3. Saisissez le **code d'activation** reçu par e-mail, valable 15 minutes. Un lien transféré ne suffit donc pas pour entrer.
4. L'expert-comptable, ou le dirigeant d'une entreprise, note son **code de secours**, affiché une seule fois.
5. Si l'appareil le permet, votre empreinte ou votre visage peut remplacer la saisie du code personnel.

Le lien s'ouvre dans un navigateur. Pour utiliser l'application Mac ou Windows à la place, choisissez **J'ai un code d'accès** et collez le code affiché sous le lien.

## Revenir

ZLCompta demande seulement le code personnel après 12 heures sans activité, après 7 jours au plus, ou quand vous cliquez sur **Verrouiller**. Après 5 erreurs de suite, l'appareil n'est plus reconnu.

Code oublié, 5 erreurs, nouvel appareil ou 90 jours sans venir : demandez un nouveau lien à votre cabinet, ou à l'administrateur de votre entreprise. Chaque appareil a son propre code personnel.

## Gérer les accès

Dans **Comptes du cabinet**, l'expert-comptable peut :

- **Inviter** une personne : le lien part par e-mail et reste affiché, à copier si besoin.
- créer un lien pour un **Autre appareil** ;
- **Retirer** un appareil perdu, ou **Désactiver** une personne. L'effet est immédiat.

Vérifiez bien l'adresse e-mail : c'est elle qui reçoit le code d'activation. Si le destinataire lit que son lien a déjà servi, retirez aussitôt l'appareil inconnu et créez un nouveau lien.

Si le serveur n'a pas de messagerie, le lien et le code d'activation s'affichent à l'écran. Donnez le code de vive voix ou par SMS, jamais avec le lien.

L'expert-comptable qui a perdu tous ses appareils ouvre le site, puis **J'ai un code de secours**.

## L'espace d'une TPE ou PME

Une entreprise a son propre espace, séparé de ceux des cabinets et des autres entreprises. Elle y trouve les écrans de la [version entreprise](../../entreprise/version-entreprise/).

1. Le propriétaire ouvre **Espaces invités**, choisit **Entreprise, TPE ou PME (CRM)**, puis indique le nom de l'entreprise, son dirigeant et son e-mail.
2. Le dirigeant ouvre son lien, puis **Créer mon entreprise**.
3. Il invite son équipe dans **Équipe et accès**, dans le menu du profil. Un **membre de l'équipe** utilise tous les écrans. Un **administrateur** gère aussi les accès et les sauvegardes.

Le type d'un espace ne change plus après sa création. Pour confier la comptabilité à un cabinet, reliez-le dans **Mon comptable**, ou donnez-lui votre sauvegarde. Pour venir de l'application installée, restaurez votre sauvegarde dans l'espace.

L'espace est toujours hébergé sur le portail. Une entreprise qui veut garder ses données chez elle installe l'application.

## Où sont les données : au choix du cabinet

| | Hébergé sur le portail | Hébergé au cabinet |
|---|---|---|
| Installation par le cabinet | Aucune | Un ordinateur ou un serveur toujours allumé |
| Données | Sur le serveur du propriétaire, dans un espace séparé | Au cabinet |
| Reçu par le propriétaire | La liste des personnes | La liste des personnes, si le cabinet se rattache |
| Accès depuis l'extérieur | Direct | Par le VPN du cabinet ou un reverse proxy |

Pour changer d'avis, téléchargez la sauvegarde complète d'un côté, restaurez-la de l'autre, puis invitez de nouveau les personnes et attribuez leurs dossiers.

### Installer le portail

Il faut un serveur Linux avec Docker et un nom de domaine qui pointe vers lui. Comptez environ 200 Mo de mémoire par espace hébergé, cabinet ou entreprise.

```bash
git clone https://github.com/zadio205/zlcompta.git
cd zlcompta
cp deploy/web/env.exemple deploy/web/.env
nano deploy/web/.env
docker compose -f deploy/web/compose.yml up -d --build
docker compose -f deploy/web/compose.yml exec portail python server_entry.py portail lien-proprietaire "Prénom Nom"
```

Dans `.env`, indiquez l'adresse du site et la boîte aux lettres qui enverra les liens et les codes. Les adresses avec et sans `www` doivent déjà pointer vers le serveur.

La dernière commande affiche votre lien et son code d'activation. Relancez-la avec le même nom si vous perdez vos appareils. Ouvrez ensuite **Espaces invités** dans le menu du profil.

Chaque cabinet et chaque entreprise a son propre programme, sa base, ses pièces, sa clé de chiffrement et ses sauvegardes quotidiennes. Tout est dans le volume `portail-data` : réglez [la copie hors du serveur](#copier-les-données-hors-du-serveur) avant d'inviter un vrai cabinet. Le programme d'un cabinet ne peut pas ouvrir les fichiers d'un autre, si le noyau Linux du serveur offre la protection Landlock (version 5.13 ou plus récente).

### Mettre à jour le portail automatiquement

Une seule fois, après l'installation :

```bash
sudo deploy/web/mise-a-jour.sh installer
```

Ensuite, il suffit de **publier une version sur GitHub** (page **Releases**, bouton **Draft a new release**). Une modification seulement fusionnée ne part pas en ligne, ni un brouillon ou une version cochée « pre-release ».

Chaque nuit à 4 h, heure de La Réunion, le serveur regarde s'il existe une version plus récente que la sienne. Si oui :

1. il la prépare pendant que le site reste ouvert ;
2. il ferme le site et copie toutes les données ;
3. il démarre la nouvelle version et vérifie que chaque cabinet répond ;
4. il rouvre le site. **En cas de problème, il remet d'abord l'ancienne version avec ses données.**

Personne ne peut saisir pendant la fermeture : un retour en arrière ne fait donc rien perdre. Elle dure le temps de copier les données et de démarrer les cabinets un par un. Après une coupure de courant en pleine mise à jour, le serveur revient seul à l'ancienne version au redémarrage.

Une version annulée n'est pas réessayée : publiez-en une nouvelle, corrigée. Pour recevoir un e-mail après chaque mise à jour, réussie ou annulée, indiquez votre adresse dans `ZLCOMPTA_MAJ_EMAIL`, dans `deploy/web/.env`.

| Besoin | Commande |
|---|---|
| Mettre à jour sans attendre la nuit | `sudo deploy/web/mise-a-jour.sh maintenant` |
| Lire ce qui s'est passé | `journalctl -u zlcompta-maj` |
| Voir la prochaine vérification | `systemctl list-timers zlcompta-maj.timer` |
| Arrêter les mises à jour automatiques | `sudo systemctl disable --now zlcompta-maj.timer` |

Les trois dernières copies sont dans `/var/lib/zlcompta-maj/sauvegardes`, sur le même serveur : elles ne remplacent pas [la copie hors du serveur](#copier-les-données-hors-du-serveur). Ne modifiez pas les fichiers de ZLCompta sur le serveur, sauf `.env`, sinon la mise à jour s'arrête et vous prévient.

:::caution
Celui qui peut publier une version sur GitHub peut modifier le site de tous les cabinets. Protégez ce compte par la double authentification, et [signez vos versions](../../reference/contribuer/#signer-les-versions-publiées) : le serveur refuse alors toute version que vous n'avez pas signée.
:::

Un cabinet qui a son propre serveur n'est pas concerné : il installe les nouvelles versions lui-même.

Caddy, qui assure le HTTPS, reçoit aussi ses correctifs chaque nuit. S'il ne répond plus après, le précédent est remis.

### Copier les données hors du serveur

Si le serveur est perdu, cette copie est la seule qui reste. Il faut un espace de stockage compatible S3, de préférence chez un autre hébergeur que celui du serveur : la copie survit alors aussi à un problème de compte. Dans `deploy/web/.env`, indiquez son adresse et ses deux clés (`ZLCOMPTA_COPIE_DEPOT`, `ZLCOMPTA_COPIE_CLE`, `ZLCOMPTA_COPIE_SECRET`), puis :

```bash
sudo deploy/web/copie-externe.sh installer
```

La commande crée la **phrase de la copie**, fait la première copie et la relit. Ensuite, une copie part chaque nuit à 2 h 30, heure de La Réunion, sans fermer le site. Tout est chiffré avant de quitter le serveur. Sont gardées 14 copies quotidiennes, 8 hebdomadaires et 12 mensuelles. Chaque dimanche, la dernière est relue et chaque base contrôlée.

:::danger
Notez la phrase de la copie ailleurs que sur le serveur. Sans elle, la copie est illisible, pour tout le monde.
:::

| Besoin | Commande |
|---|---|
| Copier tout de suite | `sudo deploy/web/copie-externe.sh maintenant` |
| Voir les copies | `sudo deploy/web/copie-externe.sh lister` |
| Contrôler la dernière copie | `sudo deploy/web/copie-externe.sh verifier` |
| Revenir à une copie, données en place mises de côté | `sudo deploy/web/copie-externe.sh restaurer --remplacer` |

**Serveur perdu** : installez Docker et ZLCompta sur un nouveau serveur, remplissez `deploy/web/.env` avec les mêmes réglages et la phrase (`ZLCOMPTA_COPIE_PHRASE`), puis lancez `sudo deploy/web/copie-externe.sh restaurer`. Faites pointer le nom de domaine vers lui.

Une personne qui prend le contrôle du serveur pourrait aussi effacer la copie. Activez la gestion des versions (« versioning ») sur l'espace de stockage pour garder un recours.

### Être prévenu d'une panne

Avec `ZLCOMPTA_MAJ_EMAIL`, vous recevez un e-mail quand un espace ne démarre plus depuis cinq minutes, quand il revient, et quand la copie externe échoue.

Si le serveur entier s'arrête, il ne peut pas vous écrire. Faites surveiller `https://votre-site/portail/api/etat` par un service extérieur : cette adresse répond 200 quand tout va bien et 503 quand un espace est en panne, sans dire lequel.

### Installer chez le cabinet

Suivez [Serveur du cabinet](../serveur-cabinet/), en ajoutant l'option `--invitation` :

```bash
python server_entry.py server inviter "Prénom Nom" --email nom@exemple.fr
python server_entry.py server --invitation --name compta.cabinet.local
```

Avec Docker, ajoutez `ZLCOMPTA_ACCESS: invitation` aux variables du service.

Pour que votre serveur envoie les liens et les codes par e-mail, ajoutez ces variables : `ZLCOMPTA_SITE` (son adresse complète, avec `https://`), `ZLCOMPTA_SMTP_HOST`, `ZLCOMPTA_SMTP_PORT`, `ZLCOMPTA_SMTP_USER` et `ZLCOMPTA_SMTP_PASSWORD`.

Pour figurer dans la liste du propriétaire, lancez la commande qu'il vous remet :

```bash
python server_entry.py server rattacher https://app.exemple.fr CLE
```

Le serveur envoie alors toutes les 15 minutes le nom, le rôle, l'état et la dernière venue des personnes. Rien d'autre ne part. `server detacher` arrête cet envoi.

## Limites actuelles

- Le connecteur IA (MCP) et la copie des sauvegardes vers un disque externe ne sont pas disponibles dans un espace hébergé sur le portail.
- Un fournisseur IA installé sur votre propre ordinateur, comme Ollama, n'est pas joignable depuis le portail.
- Les notifications des banques n'arrivent pas encore jusqu'à un espace hébergé.
