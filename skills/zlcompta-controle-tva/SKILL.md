---
name: zlcompta-controle-tva
description: Contrôler la TVA d'un dossier ZLCompta avant déclaration : cohérence des taux, cadrage du chiffre d'affaires, TVA déductible à risque. À utiliser pour « contrôle la TVA », « cadrage TVA », « prépare la CA3 ». Pour le seul montant à payer, utiliser zlcompta-tva-a-payer.
---

# Contrôle de TVA

Objectif : trouver les erreurs de TVA avant la déclaration. Ce skill contrôle et prépare. Il ne déclare rien : la CA3 ou la CA12 se calcule et se valide dans ZLCompta.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `fiche_dossier`, `balance_generale`, `grand_livre`, `rechercher_ecritures`, `detail_ecriture`,
`annoter_compte`. Lecture suffit, **révision** pour enregistrer une note. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Cadrer

1. `lister_dossiers` et `fiche_dossier` : régime de l'exercice (`CA3_MENSUEL`, `CA3_TRIMESTRIEL`, `CA12`, franchise), département. Taux de métropole : 20, 10, 5,5, 2,1 ; Guadeloupe, Martinique, Réunion : 8,5 et 2,1 ;
   Guyane et Mayotte : pas de TVA.
2. Période à contrôler, et **exigibilité** : livraisons de biens à la livraison ; prestations de services à l'encaissement, sauf option pour les débits. Demande si l'option existe,
   le résultat en dépend.

## 2. TVA collectée

Pour la période : `rechercher_ecritures(compte_prefixe="70", date_debut, date_fin, limite=500)`. Si `total` dépasse le nombre reçu, continue avec `decalage`.

- Par écriture : TVA 4457 ÷ base 70x doit donner un taux légal, à 2 centimes près. Sinon : erreur de saisie.
- Vente sans TVA : demande le motif (export, livraison intracommunautaire, exonération, autoliquidation). Une vente au 70 sans 4457 et sans motif est une anomalie.
- Un 4457 sans 70x : acompte, cession ou erreur.

**Cadrage** : Σ (base 70x × taux) comparé au crédit du 4457 (`balance_generale(compte_prefixe="4457")`). L'écart doit être de zéro ou expliqué ligne à ligne.

Services à l'encaissement : TVA exigible = Σ règlements clients TTC × taux ÷ (1 + taux). La différence avec le 4457 est la TVA des factures non encaissées : rapproche-la du 411
(solde TTC × taux ÷ (1 + taux)).

## 3. TVA déductible

`rechercher_ecritures(compte_prefixe="4456", …)`. Signale :

- taux recalculé non légal ;
- TVA déduite sur transport de personnes ou hébergement (6251), véhicules de tourisme, assurances (616), intérêts, impôts, salaires ;
- écriture sans facture : `detail_ecriture`, `pieces_ged` vide ;
- même tiers, même montant, dates proches : TVA déduite deux fois ;
- immobilisation avec TVA au 445660 au lieu du 445620.

Le carburant et les cadeaux suivent des règles particulières : signale-les sans trancher.

## 4. Rendre compte

```
Contrôle TVA — <dossier>, <période>, régime <…>, exigibilité <débits | encaissements | à confirmer>
Collectée : comptabilisée <…> €, recalculée <…> €, écart <…> €
Déductible : <…> €, dont à risque <…> €
TVA nette estimée : <…> € (due | crédit)
Anomalies : <écriture, problème, TVA en jeu, correction proposée>
À fournir : <déclaration déposée à comparer, factures, option sur les débits>
```

Si l'utilisateur donne les déclarations déposées, compare-les ligne à ligne. Sans elles, dis clairement que le rapprochement avec le déclaré n'est pas fait.

## Interdits

- Annoncer « TVA conforme » sans les déclarations.
- Corriger une période déclarée ou verrouillée : propose une régularisation sur la prochaine déclaration.
