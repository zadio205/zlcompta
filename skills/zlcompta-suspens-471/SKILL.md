---
name: zlcompta-suspens-471
description: Apurer le compte d'attente 471 d'un dossier ZLCompta. À utiliser pour « vide le 471 », « traite les suspens », « à quoi correspond cette opération en attente ? ».
---

# Suspens du compte 471

Objectif : donner à chaque ligne du 471 sa vraie imputation, ou une question précise au client. Un 471 soldé avec des comptes devinés est pire
qu'un 471 ouvert.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `grand_livre`, `detail_ecriture`, `rechercher_ecritures`, `lister_pieces`,
`plan_comptable`, `propositions_lettrage`, `saisir_ecriture`, `lettrer`, `feuille_travail_compte`, `annoter_compte`, `verifier_piste_audit`.
Droits de la clé : **saisie** pour imputer et lettrer, **révision** pour les questions. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Lire

1. `lister_dossiers` : dossier et exercice non clôturé.
2. `grand_livre(compte_prefixe="471", non_lettrees_seulement=true, limite_mouvements=500)`. Retiens `solde_final` et le nombre de lignes.
   `tronque: true` : l'analyse est partielle, dis-le.
3. `propositions_lettrage(compte="471000", limite=500)` : des lignes déjà compensées se lettrent sans nouvelle écriture. Même montant ne veut pas dire
   même opération : vérifie les libellés.

## 2. Chercher l'origine de chaque ligne

Dans l'ordre, et note la preuve trouvée :

1. L'écriture complète (`detail_ecriture`) : contrepartie, pièce jointe.
2. Une pièce du même montant TTC (`lister_pieces`, sans filtre de statut).
3. Une facture ouverte du même montant : `grand_livre` du 401 (sortie d'argent) ou du 411 (entrée), lignes non lettrées.
4. Un précédent : `rechercher_ecritures(texte=...)` avec le nom lu dans le libellé.

| Preuve | Suite |
|---|---|
| Facture ouverte ou pièce au même montant et même tiers | **imputation proposée** |
| Seulement un précédent ou un libellé parlant | **à confirmer** par l'utilisateur |
| Rien | **question au client**, la ligne reste au 471 |

Un prélèvement personnel probable du dirigeant se demande, il ne s'impute pas d'office au 455 ou au 108. Une charge avec TVA sans facture : pas de TVA
déductible, demande la facture.

## 3. Imputer, après accord

Pour chaque ligne validée, une écriture `OD` qui inverse le 471 :

- ligne au **débit** du 471 (sortie d'argent) : crédit 471, débit du compte définitif ;
- ligne au **crédit** du 471 (entrée d'argent) : débit 471, crédit du compte définitif ;
- 401 ou 411 : renseigne `comp_aux_num`, repris à l'identique de la facture ;
- date : celle de l'opération, sauf si la période de TVA est verrouillée ; dans ce cas, demande la date ;
- `piece_ref` : celle de la ligne d'origine.

1. `saisir_ecriture(simulation=true)`, montre le résultat, puis `simulation=false` après accord.
2. `lettrer` les deux lignes du 471 (l'origine et l'inverse).
3. Si l'imputation solde une facture, `lettrer` aussi le 401 ou le 411.

## 4. Questionner le client

`annoter_compte(question_client=...)` **remplace** la question existante. Lis d'abord `feuille_travail_compte` (`revision_state.client_question`) et renvoie
l'ancienne question complétée. Une ligne par opération : date, montant, libellé, ce qu'il faut fournir. Passe le compte en `A_JUSTIFIER`.

## 5. Contrôler et rendre compte

1. Relis le 471 : solde = solde de départ − lignes imputées ; les lignes restantes sont exactement celles en question.
2. `verifier_piste_audit` : chaîne intègre.
3. Annonce : solde avant et après, lignes imputées avec leur preuve, questions posées, écritures en brouillard à valider dans ZLCompta.

## Interdits

- Solder le 471 par un compte de charge ou de produit exceptionnel pour qu'il soit à zéro.
- Modifier ou supprimer l'écriture d'origine.
- Déduire de la TVA sans facture.
