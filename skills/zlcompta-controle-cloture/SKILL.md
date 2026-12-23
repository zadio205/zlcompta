---
name: zlcompta-controle-cloture
description: Vérifier qu'un dossier ZLCompta est prêt pour la clôture et lister ce qui bloque. À utiliser pour « le dossier est-il prêt à clôturer ? », « contrôle avant clôture », « check bilan », « revue de fin d'exercice ».
---

# Contrôle avant clôture

Objectif : une réponse claire, « prêt » ou « pas prêt », avec la liste de ce qui bloque. Ce skill **ne modifie rien** : la clôture est définitive et reste une action humaine dans ZLCompta.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `fiche_dossier`, `balance_generale`, `balance_auxiliaire`, `grand_livre`, `rechercher_ecritures`, `etats_financiers`,
`dossier_revision`, `lister_pieces`, `verifier_piste_audit`. Droit de la clé : **lecture**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## Contrôles

Fais-les tous, même après un blocage. Chaque contrôle donne : conforme, anomalie (avec le chiffre) ou non vérifiable (avec la raison).

**Bloquants**

1. `balance_generale` : total débit = total crédit.
2. `verifier_piste_audit` : `is_intact: true`, aucune anomalie.
3. `rechercher_ecritures(statut="OUVERTE", limite=1)` : `total` est le nombre d'écritures encore en brouillard. Il doit être de zéro.
4. Comptes 471, 472 et 58 à zéro.
5. Caisse (53) jamais créditrice, 455 non débiteur dans une société.
6. `etats_financiers` : actif = passif, et résultat du bilan = résultat du compte de résultat = −(solde des classes 6 et 7).
7. À-nouveaux : solde de chaque compte de bilan de N-1 = écriture `AN` de N, si N-1 est dans ZLCompta.

**À justifier**

8. Banque : lignes du 512 non pointées (`grand_livre(compte_prefixe="512", non_pointees_seulement=true, limite_mouvements=500)`) et état de rapprochement.
9. Clients créditeurs, fournisseurs débiteurs, retards de plus de 90 jours (`balance_auxiliaire`).
10. Amortissements : des immobilisations amortissables (20, 21) sans dotation 6811 sur l'exercice sont un oubli probable.
11. Emprunt (164) sans intérêts (661), ou l'inverse.
12. Cut-off : aucun 408, 418, 486 ou 487 alors qu'il y a des assurances, loyers ou abonnements.
13. Résultat bénéficiaire à l'IS sans charge d'impôt (695).
14. TVA : cadrage du chiffre d'affaires, 4455 et 4456 soldés par la dernière déclaration.
15. Charges récurrentes : même nombre d'échéances que de périodes (loyers, téléphone, énergie, paie).
16. Pièces en attente : `lister_pieces`, celles sans `ecriture_id`.
17. Révision : `dossier_revision`, comptes `A_REVISER` ou `A_JUSTIFIER`, questions client sans réponse.

`tronque: true` ou une pagination incomplète : le contrôle est « non vérifiable », pas « conforme ».

## Rendre compte

```
<Dossier>, <exercice> : PAS PRÊT — <n> points bloquants, <n> à justifier
Bloquants : <contrôle, chiffre, action, qui>
À justifier : <contrôle, chiffre, action>
Conformes : <numéros>
Non vérifiables : <contrôle, raison>
```

Classe par effet sur le résultat ou par risque fiscal. Propose ensuite le skill qui règle chaque point : lettrage, pointage, suspens 471, TVA, inventaire, révision.

« Prêt » exige zéro bloquant et une explication écrite pour chaque point à justifier. Dans tous les cas, l'expert-comptable garde la décision.
