---
name: zlcompta-evolution-resultat
description: Expliquer pourquoi le résultat d'un dossier ZLCompta a baissé ou monté par rapport à l'exercice précédent, par famille puis par compte, avec les écritures en preuve. À utiliser pour « pourquoi mon résultat a baissé ? », « d'où vient l'écart avec l'an dernier ? », « quelles charges ont augmenté ? ». Pour le résultat fiscal, utiliser zlcompta-resultat-fiscal.
---

# Évolution du résultat

Objectif : trois causes au plus, chiffrées, prouvées par des écritures, et séparées des simples effets de saisie.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `evolution_resultat`, `grand_livre`. Droit de la clé : **lecture**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Comparer

`evolution_resultat(company_id, fiscal_year_id)`. Pour un exercice en cours, la comparaison s'arrête à la dernière écriture et prend les mêmes mois l'an dernier. Pour une autre date : `evolution_resultat(company_id, fiscal_year_id, jusqu_au="2026-06-30")`.

`effet` négatif = fait baisser le résultat, qu'il s'agisse d'une vente en moins ou d'une charge en plus. La somme des effets est égale à la variation.

## 2. Vérifier que la comparaison est juste

Lis `points_a_regler` **avant** d'expliquer. Un écart de saisie n'est pas une cause.

| Point | Ce qu'il faut dire |
|---|---|
| `PRECEDENT_VIDE`, `PRECEDENT_SANS_CHARGES` | L'an dernier n'est pas complet dans ZLCompta : arrête-toi là, sans expliquer la variation |
| `DUREES_DIFFERENTES` | Donne les deux durées ; ne compare pas les montants bruts |
| `DOTATIONS_ABSENTES`, `IS_ABSENT`, `VARIATION_DE_STOCK_ABSENTE` | Le résultat va encore bouger, avec le montant de l'an dernier en repère |
| `CHARGES_DISPARUES` | Une économie ou un oubli de saisie : pose la question, compte par compte |
| `PERIODE_PARTIELLE`, `BROUILLARD` | Résultat provisoire |

## 3. Trouver la cause, pas seulement le compte

Pars de `familles`, puis des `comptes` qui font l'essentiel de l'effet. Pour les trois premiers, ouvre le détail des deux exercices : `grand_livre(company_id, fiscal_year_id, compte_prefixe="622")`.

Cherche dans les mouvements : une facture exceptionnelle, un nouveau fournisseur, un client perdu, une facture comptée deux fois, un changement de compte d'une année sur l'autre (une baisse ici, la même hausse là).

## 4. Répondre

```
Résultat <période> : <…> €, contre <…> € l'an dernier (<variation> €)
1. <cause> : <effet> € — <preuve : écriture, date, tiers>
2. …
3. …
Le reste : <…> € répartis sur <n> comptes
À vérifier avant de conclure : <points qui faussent la comparaison>
```

Dis « le chiffre d'affaires baisse de… », pas « la famille 70 a un effet de… ».

## Interdits

- Donner une raison que les écritures ne montrent pas (conjoncture, prix, concurrence). Pose la question à la place.
- Expliquer une variation quand l'exercice précédent est incomplet.
