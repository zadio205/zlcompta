---
title: "Chaîne PAF et intangibilité"
description: "Comment ZLCompta garantit la Piste d'Audit Fiable."
sidebar:
  order: 3
---

La **Chaîne PAF** est un registre où chaque événement important est enregistré dans un bloc qui contient l'empreinte **SHA-256** du bloc précédent. Modifier un ancien bloc casserait toute la chaîne : c'est ce qui garantit l'intangibilité.

Sont scellés dans la chaîne :

- la validation des écritures ;
- les transmissions EDI ;
- les pièces justificatives scellées ;
- les surcharges manuelles de la liasse fiscale, avec leur motif obligatoire.

Le nom affiché dans le **profil** (en bas de la barre latérale) est inscrit dans la piste d'audit.

## Vérifier la chaîne

L'écran [Benford & Chaîne PAF](../../gouvernance/audit-paf/) affiche le registre bloc par bloc (horodatage UTC, événement, référence, empreinte) et l'état d'intégrité de la chaîne.

![Registre cryptographique de la Chaîne PAF](../../../assets/screens/audit.webp)
