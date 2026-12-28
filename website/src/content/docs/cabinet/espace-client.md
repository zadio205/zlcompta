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
2. Il ajoute la personne avec le rôle **Client (espace client seulement)** et coche ses dossiers et les états qu'il peut consulter.
3. Il lui transmet l'adresse du serveur, son identifiant et le mot de passe temporaire affiché. Le client choisit le sien à la première connexion.

Un client voit uniquement les pièces demandées, les envois faits pour son dossier, les documents partagés et les états comptables que vous lui ouvrez. Il n'a accès ni au reste de la comptabilité, ni au reste de la GED, ni aux autres dossiers. Un compte client ne peut pas devenir un compte de collaborateur : créez un autre compte.

:::caution
Le client doit pouvoir joindre le serveur du cabinet. Lisez [Accès depuis l'extérieur](../../demarrer/serveur-cabinet/#accès-depuis-lextérieur) avant d'ouvrir l'accès à vos clients.
:::

## Choisir ce que le client peut consulter

Rien n'est ouvert au départ. Pour chaque client, cochez les états qu'il peut lire :

| État | Ce que voit le client |
|---|---|
| Bilan | L'actif et le passif en valeurs nettes |
| Compte de résultat | Les produits, les charges et le résultat |
| Balance générale | Les totaux et le solde de chaque compte |
| Grand livre | Toutes les lignes de chaque compte, avec une recherche |
| Factures en attente de paiement | Ce que ses clients lui doivent et ce qu'il doit à ses fournisseurs, par ancienneté |

Le client choisit l'exercice et peut télécharger l'état en PDF. Il ne peut rien modifier. Tant que l'exercice n'est pas clôturé, l'état porte la mention « Situation provisoire », car les écritures en brouillard y figurent aussi.

Le choix vaut pour tous les dossiers de ce client et prend effet aussitôt, dans les deux sens. Il fonctionne de la même façon que les données soient sur le poste du cabinet, sur son serveur ou sur la [version web](../../demarrer/version-web/).

:::caution
Le grand livre et la balance montrent aussi les comptes de paie et les comptes d'associés. Ne les ouvrez qu'à une personne autorisée à les lire.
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
