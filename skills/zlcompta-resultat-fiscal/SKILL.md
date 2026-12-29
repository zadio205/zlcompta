---
name: zlcompta-resultat-fiscal
description: Donner le résultat fiscal d'un dossier ZLCompta et expliquer comment on y arrive depuis le résultat comptable, avec l'impôt. À utiliser pour « combien est le résultat fiscal ? », « combien d'IS cette année ? », « pourquoi le résultat fiscal diffère-t-il du résultat comptable ? ». Ne modifie rien.
---

# Résultat fiscal

Objectif : le chiffre, le passage qui l'explique, et son degré de fiabilité.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `liasse_fiscale`, `detail_case_liasse`. Droit de la clé : **lecture**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## Méthode

1. `lister_dossiers` : dossier, exercice, IS ou impôt sur le revenu. Sans exercice précisé, prends le dernier terminé et dis-le.
2. `liasse_fiscale(company_id, fiscal_year_id)`. `resultat_fiscal` est la réponse, `passage` l'explique ligne à ligne. Les montants de `passage` s'additionnent, déductions et déficits déjà en négatif.
3. À l'IS, `impot.calcule` donne l'impôt et `impot.detail` les parts à 15 % et 25 %. À l'impôt sur le revenu, la société ne paie pas l'impôt : le résultat est imposé chez l'exploitant ou les associés. N'annonce
   pas d'IS.
4. Fiabilité : lis `points_a_regler`. Avec un brouillard, un compte d'attente, un exercice non terminé ou `IS_NON_CONCORDANT`, le chiffre est **provisoire**. Dis pourquoi, en une ligne par point.
5. Réintégrations à zéro : signale que rien n'a été saisi. Cela ne prouve pas qu'il n'y en a pas ; `zlcompta-preparation-liasse` les cherche.

Pour l'origine d'un montant : `detail_case_liasse(company_id, fiscal_year_id, formulaire="2058-A", case="XN")` au réel normal.

## Répondre

```
Résultat fiscal <exercice> : <montant> € <bénéfice | déficit> <définitif | provisoire>
Résultat comptable        <…> €
+ impôt comptabilisé      <…> €
+ réintégrations          <…> €
− déductions              <…> €
− déficits imputés        <…> €
= résultat fiscal         <…> €
Impôt sur les sociétés : <…> € (15 % sur <…> €, 25 % sur <…> €)
À régler avant de s'y fier : <points>
```

N'écris que les lignes présentes dans `passage`.

## Interdits

- Recalculer l'impôt de tête, ou citer un taux ou un plafond de mémoire.
- Extrapoler un résultat annuel à partir d'un exercice en cours sans le dire.
