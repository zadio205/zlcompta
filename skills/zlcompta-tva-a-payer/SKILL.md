---
name: zlcompta-tva-a-payer
description: Dire combien de TVA un dossier ZLCompta doit payer, ou quel crédit il reporte, pour un mois, un trimestre ou une année. À utiliser pour « combien de TVA dois-je payer ce mois-ci ? », « montant de la CA3 de novembre », « ai-je un crédit de TVA ? ». Pour chercher les erreurs de TVA, utiliser zlcompta-controle-tva.
---

# TVA à payer

Objectif : un montant clair, la période exacte qu'il couvre, et ce qui peut encore le changer.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `tva_a_payer`, `rechercher_ecritures`. Droit de la clé : **lecture**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Choisir la période

`lister_dossiers` donne les exercices, chacun avec son `regime_tva`. Prends celui de l'**exercice**, pas celui du dossier : un dossier en CA12 passe seul en CA3 pour les exercices ouverts à compter du 1er janvier 2027,
et garde la CA12 pour les précédents, même déclarés en retard.

« Ce mois-ci » a deux sens. En CA3 mensuelle, la TVA **payée** ce mois-ci est celle du **mois dernier**. Donne ce montant en premier, puis celui du mois en cours comme provisoire si l'utilisateur peut l'attendre.
En janvier, le mois dernier est dans l'exercice précédent : prends son `fiscal_year_id`.

| Régime | `periode` |
|---|---|
| CA3 mensuelle | `2026-11` |
| CA3 trimestrielle | `T1` à `T4` ; `2028-T1` pour un trimestre que l'exercice touche une seconde fois |
| CA12 | `ANNUEL` ; en cours d'année, seuls les acomptes de juillet et de décembre se paient. |
| Franchise, Guyane, Mayotte | rien à payer, l'outil le dit |

## 2. Demander le montant

`tva_a_payer(company_id, fiscal_year_id, periode="2026-11")`. `a_payer` et `credit_a_reporter` sont arrondis à l'euro, comme sur la déclaration. Ne refais pas le calcul.

- `autre_exigibilite` : le dossier vend des services et l'option pour les débits n'est pas connue. Donne **les deux montants** et demande laquelle s'applique. Une fois la réponse connue, rappelle l'outil avec
  `exigibilite`.
- `deja_declaree` : la période est verrouillée. Donne le montant déclaré. Un `ecart` différent de zéro veut dire que des écritures ont changé depuis : à régulariser sur la prochaine déclaration.
- `CREDIT_PRECEDENT_NON_REPORTE` ou `CREDIT_PRECEDENT_DEJA_UTILISE` : le montant annoncé est faux de ce crédit tant que l'OD de TVA précédente n'est pas passée. Dis-le à côté du montant, pas en bas de page.
- `CREDIT_CA12_NON_REPORTE` : premier trimestre en CA3, le crédit de la dernière CA12 manque au calcul. Même règle.
- `SEUIL_TRIMESTRIEL_DEPASSE` : ce dossier doit déclarer au mois. Dis-le en premier, avec le réglage à choisir dans la fiche client.
- `TRIMESTRE_SUR_DEUX_EXERCICES` : le montant ne couvre qu'une partie du trimestre. Rappelle l'outil sur l'autre exercice et donne les deux parts.
- `FACTURES_NON_SAISIES` : la TVA de ces factures manque au calcul. Ne la déduis pas toi-même.
- `avertissements` : encaissements non lettrés, écart de cadrage. Reprends-les avec leur montant.

## 3. Répondre

```
TVA à payer pour <période> : <montant> € (<formulaire>, <débits | encaissements>)
Collectée <…> €, déductible <…> €, crédit reporté <…> €
<Provisoire : période non terminée | n écritures en brouillard>
Avant de payer : <points qui changent le montant, avec leur effet>
```

La date limite dépend du dossier : elle est indiquée dans son espace professionnel sur impots.gouv.fr. Ne l'invente pas. Pour les autres impôts à venir, propose `zlcompta-echeances-fiscales`.

Si l'utilisateur doute du montant, `rechercher_ecritures(compte_prefixe="4456", date_debut, date_fin)` ou `"4457"` en donne le détail ; pour un vrai contrôle, propose `zlcompta-controle-tva`.

## Interdits

- Dire que la déclaration est déposée ou payée : ce skill ne déclare rien.
- Donner un seul montant quand l'exigibilité n'est pas confirmée.
