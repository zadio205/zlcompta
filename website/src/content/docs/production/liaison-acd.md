---
title: "Liaison ACD"
description: "Envoyer les écritures de ZLCompta dans i-Suite Expert d'ACD, et recevoir celles saisies dans ACD."
sidebar:
  order: 8
---

ZLCompta échange des écritures avec le serveur **i-Suite Expert** du cabinet, dans les deux sens. Rien ne part et rien n'arrive sans votre clic.

:::caution
Cette liaison a été vérifiée sur un serveur ACD simulé, pas encore sur un vrai. Faites le premier essai sur un dossier fictif, avec quelques écritures.
:::

## Préparer ACD

1. i-Suite Expert doit être à jour et joignable en `https://` depuis le poste où ZLCompta est installé. En dehors du cabinet, il faut son VPN.
2. Dans ACD, créez de préférence un **collaborateur réservé** à cette liaison, avec le droit de saisir et de lire la comptabilité.
3. Partagez en comptabilité les dossiers concernés : **Outils**, puis **Gestion du partage**.
4. Pour envoyer aussi les pièces, réglez le plan de classement de la GED pour chaque journal.

## Relier un dossier

1. Ouvrez **Liaison ACD**. L'expert-comptable saisit l'adresse du serveur (dans ACD : **Aide**, puis **Infrastructure ACD**), l'identifiant et le mot de passe, ou une clé API. ZLCompta les garde chiffrés.
2. Cliquez sur **Afficher les dossiers ACD**. Le dossier qui a le même SIREN est déjà choisi. S'il diffère, une confirmation est demandée.
3. Cliquez sur **Comparer l'exercice**. ZLCompta lit le FEC d'ACD et le compare à ses écritures.

## Indiquer les codes manquants

Les journaux, comptes et tiers sont rapprochés d'eux-mêmes quand ils ont le même code, le même compte aux zéros de fin près (`606400` et `60640000`) ou le même nom. Pour les autres, choisissez le code ACD. Un client ou un fournisseur absent d'ACD peut y être créé depuis ZLCompta. Vos choix sont retenus pour le dossier.

## Envoyer vers ACD

Dans **Vers ACD**, cochez les écritures puis envoyez-les, avec leur pièce si vous le souhaitez.

| État | Ce qu'il veut dire |
| --- | --- |
| À envoyer | Absente d'ACD, prête à partir |
| Code à indiquer | Un journal, un compte ou un tiers n'a pas d'équivalent dans ACD |
| Ne part pas | À-nouveaux, écriture déséquilibrée ou compte interdit en saisie dans ACD |
| Sans réponse | ACD n'a pas répondu. Comparez de nouveau dix minutes plus tard : ZLCompta dit alors si l'écriture existe |
| Écart | Modifiée d'un côté depuis l'échange : reportez la modification à la main |

Une écriture déjà envoyée, reçue ou retrouvée dans ACD ne repart jamais.

## Recevoir d'ACD

Dans **Depuis ACD**, cochez les écritures à reprendre. Elles arrivent **en brouillard**, avec les codes de ZLCompta. Relisez-les et validez-les dans **Saisie & Journaux**.

## Limites

- L'échange se fait à la demande, exercice par exercice. Une modification ou une suppression n'est pas reportée de l'autre côté.
- Le lettrage n'est pas échangé.
- Seule la première pièce d'une écriture part vers ACD. Les pièces d'ACD ne sont pas reprises.
- Le libellé est coupé à 50 caractères et le numéro de pièce à 16, limites d'ACD.
- Les à-nouveaux ne sont pas envoyés. Ils sont reçus seulement si l'exercice n'en a pas dans ZLCompta.

## Sans accès au serveur ACD

Échangez un fichier FEC : exportez-le depuis **Bilan, CR, Clôture & FEC** et importez-le dans ACD, ou l'inverse avec la reprise d'un FEC dans ZLCompta. Les doublons ne sont alors pas contrôlés entre les deux logiciels.
