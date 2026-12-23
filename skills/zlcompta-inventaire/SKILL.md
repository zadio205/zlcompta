---
name: zlcompta-inventaire
description: Préparer les écritures d'inventaire et de cut-off d'un dossier ZLCompta : charges constatées d'avance, factures non parvenues, factures à établir, extournes. À utiliser pour « passe les CCA », « cut-off », « écritures d'inventaire », « FNP ».
---

# Écritures d'inventaire et cut-off

Objectif : rattacher les charges et les produits au bon exercice, avec un calcul que l'on peut refaire à la main.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `grand_livre`, `rechercher_ecritures`, `lister_pieces`, `plan_comptable`, `saisir_ecriture`,
`detail_ecriture`, `balance_generale`, `verifier_piste_audit`. Droit de la clé : **saisie**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Cadrer

`lister_dossiers` : exercice N non clôturé, et existence de l'exercice N+1 pour les extournes. `balance_generale(compte_prefixe="4")` : repère les 408, 418, 486, 487 déjà
comptabilisés, pour ne pas les passer deux fois, et vérifie que ceux de N-1 ont été extournés.

## 2. Chercher les candidats

`grand_livre` des racines 60, 61, 62, 63, 66 puis 70, sur N, et `rechercher_ecritures` sur les premiers mois de N+1 s'il existe.

| Cas | Indice | Écriture au dernier jour de N |
|---|---|---|
| **CCA** 486 | facture de N couvrant une période après la clôture : assurance, loyer, abonnement, maintenance | débit 486, crédit 6xx (HT) |
| **FNP** 408 | charge récurrente avec une échéance absente ; facture de N+1 datée ou livrée en N | débit 6xx (HT), débit 445860, crédit 408100 (TTC) |
| **FAE** 418 | travail livré en N, facturé en N+1 | débit 418100 (TTC), crédit 70x (HT), crédit 445870 |
| **PCA** 487 | facture de N pour une prestation de N+1 | débit 70x (HT), crédit 487 |

Congés à payer, primes, provisions, stocks et amortissements demandent des données absentes du connecteur : demande-les, ou renvoie vers l'écran concerné.

La période couverte se lit sur la facture. Une hypothèse (« assurance annuelle ») se valide avec l'utilisateur avant tout calcul. Une FNP se chiffre avec la facture reçue, un contrat
ou la facture précédente : dis laquelle.

## 3. Calculer

Prorata en jours : montant HT × jours après la clôture ÷ jours de la période, bornes incluses, arrondi au centime. Écris le calcul en entier dans la proposition :
`1 850,00 × 318 / 365 = 1 611,78 €`. Charge sans TVA (assurance) : le montant est le TTC. Demande le seuil de signification du cabinet et n'encombre pas le dossier de
régularisations de quelques euros.

## 4. Saisir, après accord

1. `saisir_ecriture` au journal `OD`, dernier jour de N, `piece_ref` explicite (`CCA-AXA-2025`), d'abord avec `simulation=true`.
2. **Extourne** le premier jour de N+1, écriture exactement inverse, `piece_ref` `EXT-…`. Si N+1 n'existe pas encore, donne la liste des extournes à passer.
3. Les écritures restent en brouillard, à valider dans ZLCompta.

## 5. Contrôler et rendre compte

- `balance_generale` : solde des 408, 418, 486, 487 = somme des écritures proposées + existant.
- Écriture + extourne = 0 sur chaque compte.
- Donne l'effet sur le résultat de N, la justification et le calcul de chaque écriture, et les hypothèses à confirmer.
