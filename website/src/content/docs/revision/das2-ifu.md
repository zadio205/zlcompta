---
title: "DAS2 & IFU"
description: "Déclarer les honoraires versés (DAS2), les dividendes et les intérêts de comptes courants (IFU, formulaire 2561)."
sidebar:
  order: 8
---

Dans **Liasse, Plaquette & EDI**, l'onglet **DAS2 & IFU** calcule les sommes versées à chaque bénéficiaire pendant une année civile, contrôle son identité et génère le fichier à déposer à la DGFiP.

## DAS2 : honoraires, commissions, droits d'auteur

ZLCompta part des **paiements** de l'année, TTC, et non des factures. Il rapproche chaque facture de son règlement par le lettrage, sinon par le montant exact, sinon par la date.

| Compte | Nature déclarée |
|---|---|
| 622, sauf exceptions ci-dessous | Honoraires et vacations |
| 6221, 6222 | Commissions |
| 6228 | Autres rémunérations |
| 6516 | Droits d'auteur |
| 6224, 6225 | Non repris |

Un bénéficiaire est déclaré quand le total versé dans l'année **dépasse 2 400 €**. Les autres restent visibles avec **Voir les bénéficiaires non déclarés**. La colonne **Facturé, non réglé** montre ce qui sera déclaré l'année du paiement.

Pour des droits d'auteur, saisissez la **TVA nette** si vous la retenez pour l'auteur : ZLCompta ne la calcule pas et le rappelle sur la ligne.

## IFU : dividendes et intérêts

L'IFU reprend, dès le premier euro :

- les dividendes payés par le compte 457, l'année du paiement et non celle de l'affectation ;
- les intérêts de comptes courants du compte 6615, l'année où ils sont crédités à l'associé ou payés.

Si un seul compte 457 sert à tous les associés, le montant est réparti selon le capital de la fiche client. Vérifiez cette répartition. ZLCompta calcule ensuite le prélèvement de 12,8 % et l'assiette des prélèvements sociaux, et signale un écart avec les retenues comptabilisées.

:::caution
Des dividendes passés directement du compte 110 ou 120 au compte 455, sans compte 457, ne sont pas détectés. Ajoutez-les à la main.
:::

## Compléter une fiche

**Compléter** ouvre la fiche du bénéficiaire. L'identité vient de la fiche du tiers ou de l'associé et se garde d'une année à l'autre.

- La **clé de contrôle du SIRET** est vérifiée. **Chercher dans l'annuaire des entreprises** interroge l'annuaire public de l'État : le nom du bénéficiaire lui est alors envoyé.
- Un montant saisi remplace le montant calculé. Laissez la case vide pour garder le calcul.
- Un bénéficiaire peut être écarté, ajouté à la main ou réuni avec un autre.

## Déposer

1. Complétez les fiches signalées, puis la personne à contacter.
2. **Télécharger le fichier compressé**.
3. Chiffrez-le avec la clé publique de la DGFiP (GPG). ZLCompta ne fait pas cette étape.
4. Déposez-le sur impots.gouv.fr, espace professionnel, service **Tiers déclarants**.

Pour une DAS2 de 50 bénéficiaires au plus, vous pouvez aussi saisir en ligne, avec le **Récapitulatif (CSV)** sous les yeux.

Dates limites pour les versements de 2026 :

| Déclaration | Date limite |
|---|---|
| IFU | 15 février 2027, rectificative jusqu'au 15 juin 2027 |
| DAS2, exercice civil | 18 mai 2027 |
| DAS2, autre exercice | Trois mois après la clôture |

## Limites

- Les fichiers suivent les cahiers des charges de la DGFiP pour les revenus 2026. Ils n'ont pas encore été essayés sur sa plateforme : contrôlez le premier compte rendu de dépôt.
- L'IFU ne traite pas les associés résidant à l'étranger (zones BN et BP). ZLCompta le signale et bloque le fichier tant qu'ils ne sont pas écartés.
- Le relevé à remettre à chaque associé (2561 ter) et l'imprimé DAS2 en PDF ne sont pas produits.
