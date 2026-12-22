---
title: "Benford & Chaîne PAF"
description: "Audit forensique (loi de Benford, scores de défaillance) et registre de la Piste d'Audit Fiable."
sidebar:
  order: 2
---

![Audit forensique et Chaîne PAF](../../../assets/screens/audit.webp)

## Audit forensique

- **Loi de Benford (1er chiffre)** : compare la répartition des premiers chiffres des montants à la distribution attendue. Un écart important peut révéler des erreurs ou des montants inventés.
- **Score Z'' d'Altman (PME)** et **score Conan-Holder (France)** : deux scores de risque de défaillance calculés sur les états financiers.

## Registre de la Chaîne PAF

Le registre cryptographique liste chaque bloc : numéro, horodatage UTC, auteur, événement, référence et empreinte SHA-256. L'indicateur **Intégrité Chaîne PAF SHA-256** confirme que la chaîne et les écritures validées n'ont pas été altérées. Sinon, la liste des anomalies s'affiche. Voir [Chaîne PAF et intangibilité](../../concepts/chaine-paf/).
