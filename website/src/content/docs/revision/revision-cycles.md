---
title: "Révision, TVA & Cut-Off"
description: "Réviser le dossier par cycles, cadrer la TVA et passer les écritures d'inventaire."
sidebar:
  order: 1
---

L'écran de révision a quatre onglets : **Cycles & Comptes**, **Inventaire & Cut-Off**, **TVA & Verrouillage** et **Imports & Lettrage**.

![Révision comptable par cycles](../../../assets/screens/revision.webp)

## Cycles & Comptes

Les comptes sont regroupés en cycles de révision :

| Cycle | Comptes |
|---|---|
| A — Trésorerie & banques | 51, 53, 58 |
| B — Clients, ventes & produits | 41, 70, 74, 75, 487 |
| C — Fournisseurs, achats & charges externes | 40, 60, 61, 62, 486 |
| D — État, TVA & impôts | 44, 63, 695 |
| E — Personnel & organismes sociaux | 42, 43, 64 |
| F — Immobilisations & amortissements | 20, 21, 27, 28, 681 |
| G — Capitaux propres, provisions & emprunts | 10 à 16, 45, 47, 66, 67, 76, 77 |

Le **seuil de matérialité** (500 € par défaut) masque les comptes non significatifs. Pour chaque compte :

1. pointez les lignes du grand livre (**Tout pointer**), lettrez ou **passez une OD** ;
2. rédigez la **note de révision** et, si besoin, une **question au dirigeant** ;
3. donnez un statut : **À justifier**, **En cours**, **Marquer compte révisé**, puis **Valider EC** (visa de l'expert-comptable).

Chaque cycle a son **guide de révision** (programme de travail) et une **feuille maîtresse** exportable en PDF. **Dossier PDF** produit le dossier de révision complet.

## Inventaire & Cut-Off

Les écritures de fin d'exercice. Voir aussi [Clôture continue & Cash](../../gouvernance/cloture-continue/).

## TVA & Verrouillage

Choisissez la période (mois, trimestre ou exercice) et l'exigibilité : **débits** ou **encaissements**. Sur les encaissements, la TVA est due à la date du règlement lettré avec la facture ; un avertissement signale les encaissements qui ne sont lettrés avec aucune facture. Les taux de La Réunion, de la Guadeloupe et de la Martinique sont reconnus.

Le **cadrage de TVA** compare, taux par taux, la TVA théorique calculée sur les comptes de produits (classe 7) avec la TVA collectée, et le reste à déclarer sur la CA3. Un écart à justifier est signalé ; ZLCompta peut générer l'OD de régularisation. Les périodes déclarées peuvent être verrouillées : factures, règlements et comptes de TVA n'y changent plus. Les écritures d'inventaire (amortissements, provisions, charges constatées d'avance...), la validation des brouillards et la clôture restent possibles.

## Imports & Lettrage

Imports de masse (FEC, pièces, [écritures de paie](../../production/import-paie/)) et lettrage des comptes tiers.
