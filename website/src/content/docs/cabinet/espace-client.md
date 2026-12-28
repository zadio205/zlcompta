---
title: "Espace client et collecte des pièces"
description: "Demander des pièces au client, recevoir ses envois dans la GED et partager des documents."
sidebar:
  order: 7
---

L'écran **Espace Client & Pièces** réunit les pièces demandées au client, ses envois et les documents que vous lui partagez.

| | Application de bureau | [Mode serveur](../../demarrer/serveur-cabinet/) |
|---|---|---|
| Suivre les demandes, copier la relance | Oui | Oui |
| Le client se connecte et envoie ses pièces | Oui, [avec un code](../acces-client-par-code/) | Oui |

## Donner un accès au client

Depuis l'application de bureau, suivez [Donner accès au client par code](../acces-client-par-code/). En mode serveur :

1. L'expert-comptable ouvre **Comptes du cabinet**.
2. Il ajoute la personne avec le rôle **Client (espace client seulement)** et coche ses dossiers.
3. Il lui transmet l'adresse du serveur, son identifiant et le mot de passe temporaire affiché. Le client choisit le sien à la première connexion.

Un client voit uniquement les pièces demandées, les envois faits pour son dossier et les documents partagés. Il n'a accès ni à la comptabilité, ni au reste de la GED, ni aux autres dossiers. Un compte client ne peut pas devenir un compte de collaborateur : créez un autre compte.

:::caution
Le client doit pouvoir joindre le serveur du cabinet. Lisez [Accès depuis l'extérieur](../../demarrer/serveur-cabinet/#accès-depuis-lextérieur) avant d'ouvrir l'accès à vos clients.
:::

## Demander des pièces

- **Factures manquantes** : ZLCompta cherche les achats de l'exercice comptabilisés sans facture. Il écarte ceux dont la pièce semble déjà dans la GED et ceux déjà demandés. Cochez, puis **Demander**.
- **Une autre pièce** : indiquez son nom, son type et, si besoin, une échéance.
- **Chaque mois** : une demande est créée par mois, 24 au maximum. Le client voit chacune à la fin de son mois. Pratique pour les relevés bancaires.

ZLCompta n'envoie pas d'e-mail. **Copier la relance** prépare le texte avec la liste des pièces attendues, à coller dans votre messagerie.

## Vérifier les envois

Un envoi arrive aussitôt dans la [GED](../../production/ged-ocr/). Les factures y sont lues par l'OCR. Dans **Envois à vérifier** :

- **Accepter** clôt la demande. Si elle vient des factures manquantes, la pièce est rattachée à son écriture.
- **Refuser** demande un motif, que le client lit. La pièce est retirée de la GED et la demande revient chez le client.

Le client peut aussi répondre qu'il n'a pas la pièce, avec une explication. Une demande se clôt seule quand vous rattachez vous-même une facture à l'écriture concernée.

Formats acceptés : PDF, JPG, PNG, WebP, XML, CSV, texte, Excel, OpenDocument et Word, 25 Mo au maximum par fichier.

## Partager un document

**Partager une pièce de la GED** met un document, par exemple le bilan, à disposition du client. **Ne plus partager** le retire de son espace, sans le supprimer de la GED.

Les envois, les refus et les partages sont inscrits dans la piste d'audit.
