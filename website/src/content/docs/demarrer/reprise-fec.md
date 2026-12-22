---
title: "Reprendre un dossier par FEC"
description: "Créer un dossier complet à partir du FEC d'un autre logiciel, avec rattachement automatique des pièces."
since: v3.0.0-beta
updatedIn: v0.0.1
sidebar:
  order: 7
---

La reprise par FEC crée en une fois le dossier, l'exercice, le plan comptable, les journaux et les tiers à partir d'un Fichier des Écritures Comptables. Elle est accessible depuis **Nouveau dossier → Reprise complète par FEC** ou le bouton **Reprise dossier (FEC)** du Portefeuille.

## 1. Déposer le FEC

Le fichier doit respecter le format DGFiP à **18 colonnes**, séparateur tabulation, `|` ou `;`. Si son nom est normé (`SIRENFECAAAAMMJJ`), le SIREN est détecté et la fiche est pré-remplie.

ZLCompta affiche un aperçu : exercice détecté, nombre d'écritures, journaux, comptes et pièces (`PieceRef`).

## 2. Vérifier les racines clients et fournisseurs

Chaque logiciel numérote les tiers à sa façon. ZLCompta reconnaît les cas courants :

| Cas détecté | Logiciels typiques |
|---|---|
| Racines 09 / 01 | ACD |
| Racines 08 / 01 | Quadratus |
| Préfixes F / C / FRN / CLI | Sage, Cegid |
| Sous-comptes tiers sans `CompAuxNum` | EBP, Ciel |

Le choix recommandé est **Collectif 401/411 + Auxiliaire**. Vous pouvez aussi normaliser les comptes (retirer les préfixes) ou conserver les comptes bruts du FEC. Si des comptes hors PCG restent non reconnus, ajoutez leur préfixe dans **Racines Fournisseurs** ou **Racines Clients** puis cliquez sur **Actualiser l'aperçu**.

## 3. Joindre les pièces justificatives (facultatif)

Cochez **Attacher automatiquement les pièces justificatives (GED)** et sélectionnez des PDF, des images ou une archive `.zip`.

:::caution[Condition stricte]
Une pièce est rattachée à une écriture seulement si **le nom du fichier, sans extension, est identique au numéro de pièce (`PieceRef`)** du FEC. Par exemple `FA-2025-118.pdf` pour la pièce `FA-2025-118`.
:::

Si le SIREN existe déjà, l'option **Reprendre dans le dossier existant** ajoute l'exercice au dossier au lieu d'en créer un nouveau.

Un FEC dont les dates sortent de l'exercice choisi est refusé en entier, pour ne jamais laisser un import partiel.
