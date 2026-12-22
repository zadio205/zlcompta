---
title: "Chaîne PAF et intangibilité"
description: "Comment ZLCompta garantit la Piste d'Audit Fiable."
sidebar:
  order: 3
---

La **Chaîne PAF** est un registre où chaque événement important est enregistré dans un bloc qui contient l'empreinte **SHA-256** du bloc précédent. Modifier un ancien bloc casserait toute la chaîne : c'est ce qui garantit l'intangibilité.

Sont scellés dans la chaîne :

- la validation des écritures, avec toutes leurs lignes ;
- les fichiers et transmissions EDI ;
- les pièces justificatives scellées ;
- les surcharges manuelles de la liasse fiscale, avec leur motif obligatoire.

Le nom affiché dans le **profil** (en bas de la barre latérale) est inscrit dans la piste d'audit. Renseignez-le au premier lancement.

## Vérifier la chaîne

L'écran [Benford & Chaîne PAF](../../gouvernance/audit-paf/) affiche le registre bloc par bloc (horodatage UTC, événement, référence, empreinte) et l'état d'intégrité de la chaîne.

La vérification compare aussi chaque écriture validée à son scellement. Une ligne modifiée ou une écriture disparue est signalée avec son numéro. Pour les écritures validées avant cette version, seuls la date, la pièce, le libellé et le total sont contrôlés. Le lettrage n'est pas scellé, car il évolue après la validation.

![Registre cryptographique de la Chaîne PAF](../../../assets/screens/audit.webp)
