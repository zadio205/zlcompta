---
name: zlcompta-lettrage
description: Lettrer les comptes de tiers (401, 411) et d'attente (471) d'un dossier ZLCompta. À utiliser pour « lettre les clients », « lettrage fournisseurs », « quelles factures sont soldées ? » ou « délettre ».
---

# Lettrage dans ZLCompta

Objectif : relier chaque facture à son règlement, sans jamais forcer un rapprochement douteux.
Le lettrage ne change aucun solde. S'il en change un, quelque chose s'est mal passé.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `grand_livre`, `propositions_lettrage`,
`lettrer`, `delettrer`, `verifier_piste_audit`, `annoter_compte`. Lettrer demande une clé avec le droit **saisie**.
Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Cadrer

1. `lister_dossiers` : retrouve `company_id` et `fiscal_year_id`. Plusieurs dossiers ou exercices possibles : demande lequel.
2. Exercice clôturé (`cloture: true`) : arrête-toi, son lettrage est figé car il figure dans le FEC.
3. Comptes à traiter : ceux que l'utilisateur nomme, sinon `411` puis `401`.

## 2. Lire l'état de départ

Pour chaque racine : `grand_livre(compte_prefixe, non_lettrees_seulement=true, limite_mouvements=500)`.

- `tronque: true` : toutes les lignes ne sont pas là. Relance avec un numéro de compte plus précis, et si c'est encore
  tronqué, annonce que l'analyse est partielle.
- Retiens pour chaque compte `solde_final` et le nombre de lignes non lettrées : ils servent au contrôle final.
- Travaille **compte par compte** (`411000`, `411100`…) : un lettrage ne mélange jamais deux comptes.

## 3. Trouver les groupes

Appelle `propositions_lettrage(compte, limite=500)`, puis **revérifie chaque proposition** avec les lignes du grand livre.
L'outil prend la première ligne au bon montant : il ne signale pas les cas où plusieurs conviennent.

Range chaque groupe dans une seule catégorie :

| Catégorie | Conditions | Suite |
|---|---|---|
| **A. Certain** | même tiers, débit = crédit au centime, et soit la référence de la facture figure dans le règlement, soit une seule facture et un seul règlement ont ce montant chez ce tiers | à lettrer après accord |
| **B. À confirmer** | total exact, mais plusieurs lignes du même montant chez ce tiers, groupe reconstitué sans référence, ligne sans tiers, règlement antérieur à la facture | une question par cas |
| **C. À ne pas lettrer** | tiers différents, écart même d'un centime, règlement partiel, doublon probable | à signaler |

Cherche ensuite ce que l'outil ne trouve pas, tiers par tiers, sur les lignes restantes :

- **un règlement pour plusieurs factures**, ou **plusieurs règlements pour une facture** : la somme doit tomber juste au centime.
  Références citées dans les libellés, ou tiers entièrement soldé par le groupe : A. Sinon, ou si deux combinaisons donnent le même total : B.
- **avoir** : facture − avoir = règlement.

Calcule en centimes entiers, avec un outil de calcul si tu en as un. Ne fais pas les sommes de tête.

Points de vigilance :

- Une proposition au motif « même montant » (sans « même tiers ») réunit souvent deux tiers différents : catégorie C. Signale une
  possible erreur d'imputation. ZLCompta refuse d'ailleurs ce lettrage.
- Deux factures de même montant et de dates proches chez un même fournisseur : doublon probable, à signaler avant de lettrer.
- Écart de règlement (centimes, escompte, frais bancaires) : ne lettre pas. Propose l'écriture de régularisation (658/758, 665/765, 627)
  et laisse l'utilisateur décider.

## 4. Demander l'accord

Présente un tableau par catégorie, avec dates, références, tiers, montants et `ligne_id`, puis demande **un seul accord** pour la catégorie A
et une réponse pour chaque cas B. Si l'utilisateur a déjà donné son accord pour les lettrages certains, lettre A sans redemander
et garde B en attente.

## 5. Lettrer

Un appel `lettrer(company_id, ligne_ids)` par groupe, sans `code_lettrage` : ZLCompta attribue un code unique.
Si un appel est refusé, note le message exact, passe au groupe suivant et ne contourne pas le refus.

## 6. Contrôler, toujours

1. Relis `grand_livre` (mêmes paramètres) : lignes non lettrées = départ − lignes lettrées, et `solde_final` **identique** au départ.
2. `verifier_piste_audit` : la chaîne doit être intègre et contenir un événement `MCP_LETTRAGE` par groupe.
3. En cas d'erreur, `delettrer(ligne_ids=[une ligne du groupe])`. Cette action défait tout le groupe : demande l'accord, sauf si tu corriges
   un lettrage que tu viens de poser par erreur.

## 7. Rendre compte

```
Lettrage <compte> — <dossier>, <exercice>
Lettré : <n> groupes, <n> lignes, <montant> €
Solde du compte : <avant> → <après> (inchangé)
Reste non lettré : <n> lignes, <solde> €
À décider : <cas B, un par ligne>
À corriger : <cas C, un par ligne, avec l'action conseillée>
```

Propose d'enregistrer ce compte rendu avec `annoter_compte`. Ne le fais pas sans accord.

## Interdits

- Lettrer avec un écart, ou créer une écriture pour faire tomber un écart à zéro sans accord.
- Choisir au hasard entre deux factures de même montant.
- Annoncer « c'est lettré » sans avoir fait les contrôles de l'étape 6.
