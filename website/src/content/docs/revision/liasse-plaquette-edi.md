---
title: "Liasse, Plaquette & EDI"
description: "Produire la liasse fiscale et la plaquette, puis les télétransmettre à la DGFiP."
since: v3.0.0-beta
sidebar:
  order: 4
---

Le hub fiscal réunit trois espaces : **Plaquette, CERFA & Millésimes**, **Éditeur liasse & télétransmission EDI** et [DAS2 & IFU](../das2-ifu/).

![Hub fiscal : plaquette et liasse CERFA](../../../assets/screens/liasse.webp)

## Choisir le régime et le millésime

Le pack de formulaires dépend du régime du dossier :

| Régime | Formulaires |
|---|---|
| IS — Réel Normal | 2065 + 2050 à 2059 |
| IS — Réel Simplifié | 2065 + 2033-A à G |
| BIC à l'IR — Réel Normal | 2031 et 2031 bis + 2050 à 2059 |
| BIC à l'IR — Réel Simplifié | 2031 et 2031 bis + 2033-A à G |
| BNC — Déclaration contrôlée | 2035-SD, A, B, E |
| SCI — Revenus fonciers simplifiée | 2072-S, A1, A2 |
| SCI — Revenus fonciers complète | 2072-C, A1, A2 |

Le **millésime DGFiP** fixe les barèmes et les dates d'ouverture des campagnes EDI. Les millésimes se modifient et se dupliquent d'une année sur l'autre. Ils valent pour tous les dossiers : en mode serveur, seul l'expert-comptable les modifie.

## Les imprimés officiels

Les formulaires 2065, 2031, 2050 à 2059, 2033, 2035 et 2072 sont imprimés sur les pages publiées par la DGFiP, éditions **2024, 2025 et 2026**. ZLCompta choisit l'édition d'après l'exercice :

| Exercice | Édition |
|---|---|
| IS, clôture au 31 décembre 2025 | 2026 |
| IS, clôture au 30 juin 2025 | 2025 |
| BIC, BNC ou SCI, clôture en 2025 | 2026 |

L'édition s'affiche en haut de l'écran Plaquette. Tant que la DGFiP n'a pas publié l'édition d'un exercice, ou que votre version de ZLCompta ne la contient pas, la dernière édition connue est utilisée et chaque page porte la mention **provisoire**.

Les déclarations de TVA (**3310-CA3-SD** et **3517-S-SD**) et le relevé de solde d'IS (**2572-SD**) sont aussi imprimés sur les pages de la DGFiP. Leur édition est celle de l'année du dépôt : la CA3 de décembre 2025, la CA12 et le 2572 d'un exercice clos le 31 décembre 2025 utilisent l'édition 2026.

Certaines cases restent vides, car la comptabilité ne donne pas l'information : échéances à moins ou plus d'un an, part des ventes à l'exportation, plus-values des tableaux 2059-A à 2059-D, répartition par immeuble de la 2072, revenus mobiliers de la ligne 2 de la 2031. Complétez-les avant le dépôt. Les autres annexes (2067, 2069, 2571, 2573) gardent la mise en page de ZLCompta.

## Éditer la liasse

Chaque case est calculée depuis la balance. Cliquez sur une ligne pour voir le **détail PCG** : formule officielle, comptes sources et total calculé. Vous pouvez **surcharger** une valeur : le motif est obligatoire et la surcharge est scellée dans la [Chaîne PAF](../../concepts/chaine-paf/). **Rétablir calcul PCG** annule la surcharge.

Une surcharge saisie avant l'arrivée des imprimés officiels, sur une case qui désigne maintenant autre chose, n'est plus appliquée. L'écran Plaquette la signale avec son montant et son motif : saisissez-la de nouveau dans la bonne case, ou retirez-la.

Les **retraitements extracomptables** (2058-A, 2572-SD, 2069-A/M, 2067-SD) se saisissent à part. Ils partent de zéro : ZLCompta ne suppose aucun montant. Les **contrôles de cohérence DGFiP** s'affichent avant l'envoi.

## Plaquette

La plaquette annuelle comprend la page de garde, l'attestation (NP 2300) et l'annexe légale. Les associés, le capital et l'effectif viennent de la fiche client et des retraitements : ce qui manque est indiqué « À renseigner ». Elle s'imprime ou se télécharge en PDF avec les formulaires CERFA.

## Préparer la déclaration de TVA

Onglet **EDI-TVA** : choisissez la période et l'exigibilité. Par défaut, ZLCompta propose la dernière période terminée. Chaque taux a sa ligne, avec sa base HT. Le crédit de TVA est repris du compte 44567, donc de la dernière déclaration comptabilisée.

La déclaration s'affiche sur l'imprimé officiel rempli : **3310-CA3-SD** au régime réel normal, **3517-S-SD** (CA12) au régime simplifié, pour les exercices ouverts avant le 1er janvier 2027. **Télécharger l'imprimé** l'enregistre en PDF. Les montants y sont arrondis à l'euro, et chaque total additionne les lignes arrondies. Sur la CA12, les acomptes versés viennent du compte 44581 : ceux payés de juin à novembre vont sur l'acompte de juillet, les autres sur celui de décembre. Un paiement de janvier à mai qui correspond au mois de décembre d'avant l'exercice n'est pas déduit, et un avertissement l'indique.

Le fichier EDI-TVA reprend les cases de l'imprimé, avec les codes officiels du formulaire (3310-CA3-SD ou 3517-S-SD).

À compléter à la main si le dossier est concerné : les exportations et les livraisons intracommunautaires (ZLCompta porte toutes les ventes sans TVA en « Autres opérations non imposables »), les taxes assimilées, les accises et les demandes de remboursement.

## Télétransmettre (EDI-TDFC, EDI-TVA, EDI-PAIEMENT)

**Contrôler & télétransmettre** :

1. ZLCompta exécute les contrôles DGFiP / EDIFICAS avant envoi (bloquants et alertes).
2. Il génère le fichier EDIFACT `.edi`, que vous pouvez inspecter ou télécharger.
3. L'envoi passe par le partenaire EDI configuré (par exemple jedeclare).
4. Les retours `CONTRL`, `INFENT CR` et `AUTACK` sont importés et vérifiés ; la signature AUTACK est contrôlée cryptographiquement.

Statuts d'une transmission : **Brouillon (.edi)**, **Envoyé (ADS)**, **Accepté (ACS)**, **Rejeté (ARS)**.

**Générer le fichier EDI** dans la plaquette, et les fichiers EDI-TVA et EDI-PAIEMENT, restent sur votre poste. Ils portent la mention **Fichier généré, non transmis** : téléchargez-les depuis l'onglet **Historique**, le dépôt reste à faire.

:::tip
Un mode de test local permet de simuler une acceptation ou un rejet, sans rien envoyer à la DGFiP. Ces lignes portent la mention **Simulation, rien n'a été envoyé**.
:::
