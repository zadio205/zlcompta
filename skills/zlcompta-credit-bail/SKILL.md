---
name: zlcompta-credit-bail
description: Suivre les crédits-bails d'un dossier ZLCompta : loyers de l'exercice et compte 612, factures du bailleur oubliées, loyers d'avance, engagements hors bilan pour l'annexe. À utiliser pour « contrôle le crédit-bail », « loyers de leasing », « engagements de crédit-bail ».
---

# Crédit-bail

Objectif : un compte 612 égal aux loyers de la période, aucun loyer en double, et les engagements prêts pour l'annexe.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `credits_bails`, `grand_livre`, `lister_pieces`, `detail_ecriture`, `balance_generale`, `comptabiliser_loyers_credit_bail`,
`saisir_ecriture`, `annoter_compte`, `verifier_piste_audit`. Droit de la clé : **saisie** (lecture pour un simple contrôle). Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Cadrer

`lister_dossiers`, puis `credits_bails(company_id, fiscal_year_id)`. Vérifie sur le contrat : date de départ, durée, loyer HT, option d'achat, premier loyer majoré. Un solde en 612 sans contrat
enregistré est à signaler : le contrat s'ajoute dans l'écran Crédit-bail.

Location longue durée (sans option d'achat) : ce n'est pas du crédit-bail, la charge va en 613.

## 2. Voir ce qui est vraiment comptabilisé

`booked` ne reconnaît que les loyers passés par ZLCompta. Lis toujours `grand_livre(compte_prefixe="612")` et le 401 du bailleur, puis classe chaque échéance de l'exercice :

| Constat | Suite |
|---|---|
| facture saisie en 612, bonne période | rien à passer |
| facture saisie ailleurs (613, 471, 218) | reclasser |
| ni facture ni loyer | vérifier `lister_pieces`, demander la facture |
| loyer passé deux fois (facture et outil) | montrer les deux écritures, faire supprimer le brouillard de trop |
| bien inscrit à l'actif pendant le contrat | anomalie : il n'entre en 21x qu'à la levée d'option, pour le prix de l'option |

## 3. Régulariser, après accord

1. **Loyers absents** : `comptabiliser_loyers_credit_bail(company_id, fiscal_year_id, contrat_id, numeros, simulation=true)` avec les seuls numéros absents du grand livre, puis sans simulation. La TVA se déduit
   sur la facture : sans facture, passe plutôt une facture non parvenue avec `saisir_ecriture`.
2. **Premier loyer majoré ou loyer trimestriel d'avance** : la part des mois suivants va en 486 au dernier jour de l'exercice, prorata écrit en entier.
3. **Véhicule de tourisme** : une part du loyer peut être non déductible (CGI art. 39, 4). Le bailleur la communique. Demande-la et transmets-la pour la liasse, ne l'estime pas.
   La TVA sur ce loyer n'est en principe pas récupérable.

## 4. Contrôler et rendre compte

- `credits_bails` : écart du 612 à zéro, ou expliqué.
- Engagements : moins d'un an + un à cinq ans + plus de cinq ans = loyers restants, option d'achat à part.
- `verifier_piste_audit` intacte.

Donne par contrat : loyers de l'exercice, loyers cumulés, engagements par échéance, option d'achat, valeur d'origine du bien et amortissement théorique (informations de l'annexe), puis les pièces manquantes.

## Interdits

- Passer tous les loyers d'un coup sans avoir lu le grand livre du 612.
- Inscrire à l'actif un bien dont l'option n'est pas levée.
