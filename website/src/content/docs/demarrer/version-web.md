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
| Propriétaire du logiciel | Une commande sur le serveur | La démonstration, la liste des cabinets et de leurs utilisateurs |
| Expert-comptable | Le propriétaire | Tous les dossiers de son cabinet |
| Collaborateur | L'expert-comptable | Les dossiers qui lui sont attribués |
| Client | L'expert-comptable | Son [espace client](../../cabinet/espace-client/) |

Le propriétaire voit le nom, le rôle et la dernière venue de chaque personne. Il ne voit aucun nom de dossier. Dès qu'un expert-comptable est entré dans son cabinet, le propriétaire ne peut plus y créer de lien.

:::note
L'écran du propriétaire n'ouvre aucun dossier. En revanche, la personne qui administre la machine d'hébergement peut techniquement lire ses disques, comme chez tout hébergeur. Un cabinet qui ne le souhaite pas choisit l'hébergement chez lui.
:::

## Entrer pour la première fois

1. Ouvrez le lien sur l'appareil que vous utiliserez. Il ne sert qu'une fois et expire après 7 jours.
2. Choisissez votre **code personnel** à 6 chiffres, puis cliquez sur **Continuer**.
3. Saisissez le **code d'activation** reçu par e-mail, valable 15 minutes. Un lien transféré ne suffit donc pas pour entrer.
4. L'expert-comptable note son **code de secours**, affiché une seule fois.
5. Si l'appareil le permet, votre empreinte ou votre visage peut remplacer la saisie du code personnel.

## Revenir

ZLCompta demande seulement le code personnel après 12 heures sans activité, après 7 jours au plus, ou quand vous cliquez sur **Verrouiller**. Après 5 erreurs de suite, l'appareil n'est plus reconnu.

Code oublié, 5 erreurs, nouvel appareil ou 90 jours sans venir : demandez un nouveau lien à votre cabinet. Chaque appareil a son propre code personnel.

## Gérer les accès

Dans **Comptes du cabinet**, l'expert-comptable peut :

- **Inviter** une personne : le lien part par e-mail et reste affiché, à copier si besoin.
- créer un lien pour un **Autre appareil** ;
- **Retirer** un appareil perdu, ou **Désactiver** une personne. L'effet est immédiat.

Vérifiez bien l'adresse e-mail : c'est elle qui reçoit le code d'activation. Si le destinataire lit que son lien a déjà servi, retirez aussitôt l'appareil inconnu et créez un nouveau lien.

Si le serveur n'a pas de messagerie, le lien et le code d'activation s'affichent à l'écran. Donnez le code de vive voix ou par SMS, jamais avec le lien.

L'expert-comptable qui a perdu tous ses appareils ouvre le site, puis **J'ai un code de secours**.

## Où sont les données : au choix du cabinet

| | Hébergé sur le portail | Hébergé au cabinet |
|---|---|---|
| Installation par le cabinet | Aucune | Un ordinateur ou un serveur toujours allumé |
| Données | Sur le serveur du propriétaire, dans un espace séparé | Au cabinet |
| Reçu par le propriétaire | La liste des personnes | La liste des personnes, si le cabinet se rattache |
| Accès depuis l'extérieur | Direct | Par le VPN du cabinet ou un reverse proxy |

Pour changer d'avis, téléchargez la sauvegarde complète d'un côté, restaurez-la de l'autre, puis invitez de nouveau les personnes et attribuez leurs dossiers.

### Installer le portail sur un serveur Linux

Il faut un serveur Linux avec Docker et un nom de domaine qui pointe vers lui. Comptez environ 200 Mo de mémoire par cabinet hébergé.

```bash
git clone https://github.com/zadio205/zlcompta.git
cd zlcompta
cp deploy/web/env.exemple deploy/web/.env
nano deploy/web/.env
docker compose -f deploy/web/compose.yml up -d --build
docker compose -f deploy/web/compose.yml exec portail python server_entry.py portail lien-proprietaire "Prénom Nom"
```

Dans `.env`, indiquez l'adresse du site et la boîte aux lettres qui enverra les liens et les codes. Les adresses avec et sans `www` doivent déjà pointer vers le serveur.

La dernière commande affiche votre lien et son code d'activation. Relancez-la avec le même nom si vous perdez vos appareils. Ouvrez ensuite **Cabinets invités** dans le menu du profil.

Chaque cabinet a son propre programme, sa base, ses pièces, sa clé de chiffrement et ses sauvegardes quotidiennes. Tout est dans le volume `portail-data` : **copiez-le aussi ailleurs**.

### Installer le portail chez Clever Cloud

:::caution
Cette installation n'a pas encore été essayée chez Clever Cloud. Commencez avec des dossiers fictifs.
:::

Clever Cloud gère le serveur à votre place, mais efface le disque de l'application à chaque déploiement. Les données vont donc dans un **FS Bucket**, un disque réseau conservé et sauvegardé 72 heures. Leur version Docker ne sait pas l'utiliser : créez bien une application **Python**.

1. Créez une application Python reliée au dépôt GitHub, avec **une seule instance** de taille fixe. Comptez environ 200 Mo de mémoire par cabinet.
2. Ajoutez un FS Bucket dans la même région et reliez-le à l'application.
3. Collez les variables de `deploy/clever-cloud/env.exemple`, puis complétez l'adresse du bucket et la messagerie.
4. Dans les réglages de l'application, **désactivez le déploiement sans interruption** (*zero-downtime*). Le site s'arrête quelques minutes à chaque mise à jour, mais deux versions n'écrivent jamais en même temps dans les bases.
   Si l'application a moins de 4 Go, réglez aussi une instance de construction séparée de taille M : préparer l'interface demande plus de mémoire.
5. Ajoutez les adresses avec et sans `www` dans **Domain names**, et recopiez chez votre registrar les valeurs DNS affichées.
6. Déployez, puis créez votre lien depuis une session `clever ssh`, dans le dossier de l'application :

```bash
bash deploy/clever-cloud/demarrer.sh lien-proprietaire "Prénom Nom"
```

Le portail refuse de démarrer si le FS Bucket n'est pas monté. Les factures scannées ne sont lues que si le programme `tesseract` est présent : le journal de construction le signale. Les PDF numériques et Factur-X sont lus dans tous les cas.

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
