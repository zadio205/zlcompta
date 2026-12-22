---
title: "Liasse, Plaquette & EDI"
description: "Produire la liasse fiscale et la plaquette, puis les télétransmettre à la DGFiP."
since: v3.0.0-beta
sidebar:
  order: 3
---

Le hub fiscal réunit deux espaces : **Plaquette, CERFA & Millésimes** et **Éditeur liasse & télétransmission EDI**.

![Hub fiscal : plaquette et liasse CERFA](../../../assets/screens/liasse.webp)

## Choisir le régime et le millésime

Le pack de formulaires dépend du régime du dossier :

| Régime | Formulaires |
|---|---|
| BIC / IS — Réel Normal | 2065 + 2050 à 2058 |
| BIC / IS — Réel Simplifié | 2065 + 2033-A à G |
| BNC — Déclaration contrôlée | 2035-SD, A, B, E |
| SCI — Revenus fonciers simplifiée | 2072-S, A1, A2 |
| SCI — Revenus fonciers complète | 2072-C, A1, A2 |

Le **millésime DGFiP** fixe les barèmes, les dates d'ouverture des campagnes EDI et les révisions des CERFA. Les millésimes se modifient et se dupliquent d'une année sur l'autre.

## Éditer la liasse

Chaque case est calculée depuis la balance. Cliquez sur une ligne pour voir le **détail PCG** : formule officielle, comptes sources et total calculé. Vous pouvez **surcharger** une valeur : le motif est obligatoire et la surcharge est scellée dans la [Chaîne PAF](../../concepts/chaine-paf/). **Rétablir calcul PCG** annule la surcharge.

Les **retraitements extracomptables** (2058-A, 2572-SD, 2069-A/M, 2067-SD) se saisissent à part. Ils partent de zéro : ZLCompta ne suppose aucun montant. Les **contrôles de cohérence DGFiP** s'affichent avant l'envoi.

## Plaquette

La plaquette annuelle comprend la page de garde, l'attestation (NP 2300) et l'annexe légale. Les associés, le capital et l'effectif viennent de la fiche client et des retraitements : ce qui manque est indiqué « À renseigner ». Elle s'imprime ou se télécharge en PDF avec les formulaires CERFA.

## Préparer la déclaration de TVA

Onglet **EDI-TVA** : choisissez la période et l'exigibilité. Par défaut, ZLCompta propose la dernière période terminée. Chaque taux a sa ligne, avec sa base HT. Le crédit de TVA est repris du compte 44567, donc de la dernière déclaration comptabilisée.

## Télétransmettre (EDI-TDFC, EDI-TVA, EDI-PAIEMENT)

**Contrôler & télétransmettre** :

1. ZLCompta exécute les contrôles DGFiP / EDIFICAS avant envoi (bloquants et alertes).
2. Il génère le fichier EDIFACT `.edi`, que vous pouvez inspecter ou télécharger.
3. L'envoi passe par le partenaire EDI configuré (par exemple jedeclare).
4. Les retours `CONTRL`, `INFENT CR` et `AUTACK` sont importés et vérifiés ; la signature AUTACK est contrôlée cryptographiquement.

Statuts d'une transmission : **Brouillon (.edi)**, **Envoyé (ADS)**, **Accepté (ACS)**, **Rejeté (ARS)**.

**Générer le fichier EDI** dans la plaquette, et les fichiers EDI-TVA et EDI-PAIEMENT, restent sur votre poste. Ils portent la mention **Fichier généré, non transmis** : le dépôt reste à faire.

:::tip
Un mode de test local permet de simuler une acceptation ou un rejet, sans rien envoyer à la DGFiP. Ces lignes portent la mention **Simulation, rien n'a été envoyé**.
:::
