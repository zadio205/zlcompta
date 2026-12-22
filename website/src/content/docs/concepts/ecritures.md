---
title: "Écriture ouverte, écriture validée"
description: "La différence entre une écriture modifiable et une écriture figée."
sidebar:
  order: 2
---

Une **écriture comptable** est équilibrée (débit = crédit), comporte au moins deux lignes et appartient à un journal d'un exercice. Elle peut justifier une ou plusieurs **pièces justificatives**.

| | Écriture ouverte | Écriture validée |
|---|---|---|
| Modifiable | Oui, jusqu'à validation ou clôture | Non, elle est figée |
| Numéro | Provisoire (`AC-BR-00042`) | Définitif (`AC-2025-00017`), en suite continue par journal et par exercice |
| Date de validation (`ValidDate` du FEC) | Non | Oui |
| Scellée dans la Chaîne PAF | Non | Oui |
| Qui peut la créer | Utilisateurs, Agent IA, assistants via MCP | Seul un utilisateur peut valider |

Une écriture ouverte s'affiche normalement dans les journaux, sans mention particulière. Supprimer une écriture ouverte ne laisse donc pas de trou dans la numérotation. La date de validation est celle du jour où vous validez.

La date d'une écriture doit appartenir à l'exercice. Pour corriger une écriture validée, on passe une **extourne** depuis [Saisie & Journaux](../../production/saisie/).

:::note
Les assistants IA connectés par le [Connecteur IA](../../ia/connecteur-mcp/) ne peuvent créer que des écritures ouvertes. La validation reste toujours une décision humaine.
:::
