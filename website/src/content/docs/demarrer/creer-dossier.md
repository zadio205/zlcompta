---
title: "Créer un dossier par SIREN"
description: "Créer un dossier client avec remplissage automatique depuis l'INSEE."
sidebar:
  order: 6
---

Le bouton **Nouveau dossier** (barre du haut ou Portefeuille Cabinet) ouvre la fenêtre de création.

## Remplissage automatique

Saisissez le **SIREN (9 chiffres)** : dès le 9e chiffre, ZLCompta interroge l'API officielle de l'INSEE (et le RNE) et remplit la raison sociale, la forme juridique, l'adresse, le code APE et la date de création.

Complétez ensuite :

- le **régime fiscal** (Réel Normal ou Réel Simplifié) et l'**imposition** (IS ou IR) ;
- le **régime de TVA** (CA3 mensuelle, CA3 trimestrielle, ou CA12 pour les exercices ouverts avant 2027) ;
- l'**exercice** (dates d'ouverture et de clôture).

Le dossier est créé avec son plan comptable PCG, ses journaux et son premier exercice. Toutes les informations restent modifiables dans la [Fiche client](../../cabinet/fiche-client/).

:::tip
Vous avez déjà la comptabilité dans un autre logiciel ? Utilisez plutôt la [reprise par FEC](../reprise-fec/), qui crée le dossier et importe toutes les écritures.
:::
