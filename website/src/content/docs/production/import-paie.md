---
title: "Import de la paie"
description: "Importer les écritures de paie de Silae, PayFit, Fulll, ACD ou de tout autre logiciel de paie."
sidebar:
  order: 7
---

ZLCompta ne calcule pas les bulletins et n'envoie pas la DSN. Il reprend les écritures comptables préparées par votre logiciel de paie.

## Importer un mois

1. Dans le logiciel de paie, exportez les **écritures comptables** en texte ou CSV (`.txt`, `.csv`), au format FEC ou en Excel (`.xlsx`, `.xls`).
2. Dans ZLCompta, ouvrez **Révision, TVA & Cut-Off**, onglet **Imports & Lettrage**, puis **Import des écritures de paie**.
3. Choisissez le fichier. L'aperçu montre les écritures, les comptes et les totaux à comparer au livre de paie. Rien n'est encore enregistré.
4. Choisissez le journal, puis importez. Les écritures arrivent en brouillard : validez-les depuis **Saisie & Journaux**.

## Colonnes

Chaque logiciel de paie a ses modèles d'export, souvent réglables par le cabinet. ZLCompta retrouve donc les colonnes par leur titre. S'il ne les reconnaît pas, indiquez-les dans **Colonnes du fichier** : il faut le compte, puis le débit et le crédit, ou un montant et son sens. Ce choix est retenu sur votre poste pour le mois suivant.

Un fichier texte ou CSV sans ligne de titres est aussi lu : ZLCompta déduit les colonnes de leur contenu et vous demande de les vérifier.

Si le fichier n'a pas de libellé, de pièce ou de journal, ZLCompta ajoute une valeur par défaut que vous pouvez changer. S'il n'a pas de date, il vous la demande.

## Formats texte

- Colonnes séparées par une tabulation, `;`, `|` ou `,` : avec ou sans titres.
- Largeur fixe **Quadra (ASCII)**, **Sage (PNM)** et **Ciel (XIMPORT)** : reconnus sans réglage.
- Autre texte à largeur fixe : ouvrez **Colonnes du fichier** et tapez la position où commence chaque colonne. Une règle graduée s'affiche au-dessus des premières lignes.
- Montants écrits en centimes, sans virgule : cochez la case prévue.

## Comptes

- Un compte plus court ou plus long que celui du dossier est rapproché : `421` devient `421000` si ce compte existe.
- Un compte absent du dossier est signalé **à créer**. Vous pouvez taper un autre compte à la place.
- Pour un exercice ouvert depuis 2025, un compte 79 est remplacé par le 649000. Vérifiez ce choix ou modifiez-le.

## Ce qui bloque l'import

Un écart entre débit et crédit, une ligne illisible, une date hors de l'exercice ou une paie identique déjà enregistrée à la même date. Le message indique la ligne ou l'écriture en cause.

:::tip
Cochez **Une seule ligne par compte** si le fichier détaille chaque salarié : les noms et les salaires individuels n'apparaissent alors pas dans les écritures ni dans le FEC.
:::

La répartition analytique du fichier n'est pas reprise.
