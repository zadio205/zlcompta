---
title: "Donner accès au client par code"
description: "Un client ouvre son dossier depuis ZLCompta sur Mac ou Windows, avec un code donné par le cabinet."
sidebar:
  order: 8
---

Votre client installe ZLCompta, saisit le code que vous lui donnez et ouvre son [espace client](../espace-client/). Il y trouve les pièces demandées, ses envois et les documents que vous partagez. Il peut aussi lire les états comptables que vous cochez pour lui, et rien d'autre. Les autres dossiers lui restent fermés.

## Côté cabinet

1. Ouvrez **Espace Client & Pièces**, puis **Donner un code d'accès**. Cette fenêtre s'ouvre aussi depuis le menu de votre profil.
2. Cliquez sur **Activer l'accès des clients**. Votre Mac ou votre PC peut demander d'autoriser les connexions entrantes : acceptez.
3. Indiquez le nom du client, cochez ses dossiers et [ce qu'il peut consulter](../espace-client/#choisir-ce-que-le-client-peut-consulter), puis cliquez sur **Créer son code**.
4. Envoyez-lui le **code d'accès**, puis donnez-lui à part le **code d'activation** à 6 chiffres, de vive voix ou par SMS.

Le code ne sert qu'une fois et expire après 7 jours. **Nouveau code** en crée un autre, pour un second ordinateur ou un code personnel oublié. **Modifier** change ses dossiers et les états qu'il peut lire, sans nouveau code. **Retirer l'accès** agit aussitôt. Les pièces déjà envoyées restent dans le dossier.

## Côté client

1. Installez ZLCompta sur [Mac](../../demarrer/installer-macos/) ou [Windows](../../demarrer/installer-windows/).
2. Cliquez sur **J'ai un code d'accès** et collez le code. Sur Mac, autorisez ZLCompta à utiliser le réseau local si la question s'affiche.
3. Choisissez un code personnel à 6 chiffres, puis saisissez le code d'activation.

**Revenir à mes dossiers** ramène à ses propres dossiers, qui restent sur son ordinateur. **J'ai un code d'accès**, puis **Ouvrir mon espace**, ramène au cabinet.

## Recevoir ses factures automatiquement

Un client qui gère son entreprise dans la [version entreprise](../../entreprise/version-entreprise/#envoyer-ses-factures-à-son-comptable) colle le même code dans son écran **Mon comptable**. Ses factures d'achat et de vente arrivent alors seules dans **Envois à vérifier**, avec leur numéro, leur date et leur montant. Acceptez-les, ou refusez-les avec un motif qu'il lira chez lui.

Donnez-lui un code par usage : celui qui sert à l'envoi automatique ne peut plus ouvrir son espace client sur un autre appareil.

## D'où le client peut-il se connecter ?

Les données restent au cabinet : l'ordinateur du cabinet doit être allumé, avec ZLCompta ouvert, et joignable par le client.

| Le client est | À prévoir |
|---|---|
| Sur le même réseau que le cabinet | Rien |
| Ailleurs, avec le VPN du cabinet | L'adresse du poste sur le VPN |
| Ailleurs, sans VPN | Une redirection du port 18443 sur la box, vers le poste du cabinet, et une adresse Internet fixe |
| Ailleurs, cabinet sur la [version web](../../demarrer/version-web/) | Rien au cabinet : le code pour l'application s'affiche sous le lien d'invitation |

Pour les deuxième et troisième cas, indiquez l'adresse dans **Adresse inscrite dans les codes** avant de créer le code. Si cette adresse change, donnez un nouveau code : réservez donc une adresse fixe à votre poste dans les réglages de la box.

:::caution
Rediriger un port expose votre ordinateur à Internet. Faites valider ce réglage par la personne qui gère votre réseau.
:::

## Sécurité

- L'accès est fermé tant que vous ne l'activez pas. Seul l'espace client répond aux connexions extérieures.
- La connexion est chiffrée. Le code contient l'empreinte de votre clé : l'application du client refuse toute autre machine, même à la même adresse.
- Après une [restauration](../../demarrer/sauvegarde/) complète, tous les clients ont besoin d'un nouveau code.
