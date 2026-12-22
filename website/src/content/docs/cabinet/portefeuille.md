---
title: "Portefeuille Cabinet"
description: "Superviser tous les dossiers du cabinet sur un seul écran."
sidebar:
  order: 1
---

Le Portefeuille est l'écran de pilotage du cabinet. Il montre en temps réel l'état de chaque dossier client.

![Portefeuille dossiers clients](../../../assets/screens/portefeuille.webp)

## Ce que montre chaque ligne

| Colonne | Contenu |
|---|---|
| Dossier / SIREN | Raison sociale et identifiant |
| Régime & TVA | Régime fiscal et régime de TVA |
| CA HT / Résultat | Chiffres de l'exercice en cours |
| Révision | Avancement des cycles de révision |
| Production en attente | Pièces GED à traiter, suspens bancaires, écritures à valider, factures échues |
| Dernier EDI | Statut de la dernière télétransmission |
| Accès rapide | Boutons **Réviser** et **Ouvrir** |

## Actions

- **Nouveau dossier client** : voir [Créer un dossier par SIREN](../../demarrer/creer-dossier/).
- **Reprise dossier (FEC)** : voir [Reprendre un dossier par FEC](../../demarrer/reprise-fec/).
- **Archiver** : le dossier passe en lecture seule et quitte les listes. Il reste consultable en bas du portefeuille, où il se désarchive.

## Supprimer un dossier

Un dossier archivé peut être supprimé définitivement par l'expert-comptable, en saisissant son SIREN. ZLCompta écrit d'abord une archive dans vos sauvegardes, puis efface les écritures, les pièces, les tiers et les déclarations.

:::caution
La comptabilité se conserve dix ans après la clôture (art. L123-22 du Code de commerce). Avant ce délai, ZLCompta demande de confirmer que vous la conservez ailleurs. Pour un effacement complet, supprimez aussi l'archive et les sauvegardes plus anciennes.
:::
