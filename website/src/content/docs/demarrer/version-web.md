---
title: "Version web sur invitation"
description: "Ouvrir ZLCompta sur Internet, sans page de connexion : liens d'invitation, appareils reconnus et hébergement au choix du cabinet."
sidebar:
  order: 5
---

:::caution
La version web est un **prototype**. Essayez-la avec des dossiers fictifs, et faites contrôler l'installation avant d'y mettre de vrais clients.
:::

La version web est le même ZLCompta, ouvert dans un navigateur. Il n'y a **ni identifiant ni mot de passe** : chacun entre par un lien personnel, puis son appareil est reconnu.

## Qui invite qui

| Personne | Est invitée par | Voit |
|---|---|---|
| Propriétaire du logiciel | Une commande sur le serveur | La démonstration, la liste des cabinets et de leurs utilisateurs |
| Expert-comptable | Le propriétaire | Tous les dossiers de son cabinet |
| Collaborateur | L'expert-comptable | Les dossiers qui lui sont attribués |
| Client | L'expert-comptable | Son [espace client](../../cabinet/espace-client/) |

Le propriétaire voit le nom, le rôle et la dernière venue de chaque personne. Il ne voit aucun nom de dossier. Dès qu'un expert-comptable est entré dans son cabinet, le propriétaire ne peut plus y créer de lien.

:::note
L'écran du propriétaire n'ouvre aucun dossier. En revanche, la personne qui administre la machine d'hébergement peut techniquement lire ses disques, comme chez tout hébergeur. Un cabinet qui ne le souhaite pas choisit l'hébergement chez lui.
:::

## Entrer pour la première fois

1. Ouvrez le lien sur l'appareil que vous utiliserez, puis cliquez sur **Activer cet appareil**. Le lien ne sert qu'une fois et expire après 7 jours.
2. L'expert-comptable note son **code de secours**, affiché une seule fois.
3. Si l'appareil le permet, cliquez sur **Protéger cet appareil**. ZLCompta demandera votre empreinte, votre visage ou le code de l'appareil après 12 heures sans activité, ou 7 jours au plus.

Sans cette protection, toute personne qui utilise votre session d'ordinateur peut ouvrir ZLCompta. Un appareil qui ne sert pas pendant 90 jours n'est plus reconnu.

## Gérer les accès

Dans **Comptes du cabinet**, l'expert-comptable peut :

- **Inviter** une personne : le lien s'affiche, à copier ou à envoyer avec votre messagerie. ZLCompta n'envoie pas l'e-mail lui-même.
- créer un lien pour un **Autre appareil** ;
- **Retirer** un appareil perdu, ou **Désactiver** une personne. L'effet est immédiat.

Le premier qui ouvre un lien obtient l'accès. Si le destinataire lit que son lien a déjà servi, retirez aussitôt l'appareil inconnu et créez un nouveau lien.

L'expert-comptable qui a perdu tous ses appareils ouvre le site, puis **J'ai un code de secours**.

## Où sont les données : au choix du cabinet

| | Hébergé sur le portail | Hébergé au cabinet |
|---|---|---|
| Installation par le cabinet | Aucune | Un ordinateur ou un serveur toujours allumé |
| Données | Sur le serveur du propriétaire, dans un espace séparé | Au cabinet |
| Reçu par le propriétaire | La liste des personnes | La liste des personnes, si le cabinet se rattache |
| Accès depuis l'extérieur | Direct | Par le VPN du cabinet ou un reverse proxy |

Pour changer d'avis, téléchargez la sauvegarde complète d'un côté, restaurez-la de l'autre, puis invitez de nouveau les personnes et attribuez leurs dossiers.

### Installer le portail

Il faut un serveur Linux avec Docker et un nom de domaine qui pointe vers lui. Comptez environ 200 Mo de mémoire par cabinet hébergé.

```bash
git clone https://github.com/zadio205/zlcompta.git
cd zlcompta
export ZLCOMPTA_DOMAIN=app.exemple.fr
docker compose -f deploy/web/compose.yml up -d --build
docker compose -f deploy/web/compose.yml exec portail python server_entry.py portail lien-proprietaire "Prénom Nom"
```

La dernière commande affiche votre lien. Relancez-la avec le même nom si vous perdez vos appareils. Ouvrez ensuite **Cabinets invités** dans le menu du profil.

Chaque cabinet a son propre programme, sa base, ses pièces, sa clé de chiffrement et ses sauvegardes quotidiennes. Tout est dans le volume `portail-data` : **copiez-le aussi ailleurs**.

### Installer chez le cabinet

Suivez [Serveur du cabinet](../serveur-cabinet/), en ajoutant l'option `--invitation` :

```bash
python server_entry.py server inviter "Prénom Nom" --email nom@exemple.fr
python server_entry.py server --invitation --name compta.cabinet.local
```

Avec Docker, ajoutez `ZLCOMPTA_ACCESS: invitation` aux variables du service.

Pour figurer dans la liste du propriétaire, lancez la commande qu'il vous remet :

```bash
python server_entry.py server rattacher https://app.exemple.fr CLE
```

Le serveur envoie alors toutes les 15 minutes le nom, le rôle, l'état et la dernière venue des personnes. Rien d'autre ne part. `server detacher` arrête cet envoi.

## Limites actuelles

- Le connecteur IA (MCP) et la copie des sauvegardes vers un disque externe ne sont pas disponibles dans un espace hébergé sur le portail.
- Un fournisseur IA installé sur votre propre ordinateur, comme Ollama, n'est pas joignable depuis le portail.
- Les notifications des banques n'arrivent pas encore jusqu'à un espace hébergé.
