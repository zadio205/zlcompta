---
title: "OCR Factures & GED"
description: "Classer les pièces justificatives, les lire par OCR et créer les écritures."
sidebar:
  order: 2
---

La GED (gestion électronique des documents) conserve les pièces justificatives du dossier, les lit par OCR et les rapproche des écritures.

![GED, pièces justificatives et OCR](../../../assets/screens/ged.webp)

## Déposer des pièces

Glissez-déposez des PDF ou des images dans la GED. Chaque pièce est classée par **catégorie** et reçoit un **statut** :

| Statut | Sens |
|---|---|
| À valider | Lue par l'OCR, en attente de contrôle |
| À traiter | À compléter avant comptabilisation |
| Rattachée | Liée à une écriture |
| Archivée | Conservée, sans action attendue |

À côté de chaque catégorie, le nombre indique les pièces **en attente** : une pièce rattachée ou archivée n'y compte plus. Vous la retrouvez avec le statut correspondant.

## Lecture OCR

L'OCR relève le fournisseur, le SIREN, le montant TTC et la catégorie. Voir [OCR gratuit hybride](../../ia/ocr/) pour les moteurs utilisés.

Si la date de la facture n'a pas pu être lue, elle reste vide et la pièce porte la mention **Date à saisir**. Ouvrez-la et saisissez la date écrite sur le document : la comptabilisation par lot met de côté les pièces sans date.

Une pièce non lue (photo floue, page blanche) est classée **À traiter**. Rien n'est pré-rempli : saisissez-la d'après le document affiché à côté.

## Saisie guidée et règles SIREN

Ouvrez une pièce pour la comptabiliser en **saisie guidée** : la pièce s'affiche à côté de l'écriture. Une **règle SIREN** mémorise le journal et le compte d'un fournisseur pour pré-remplir les dépôts suivants (**Ajouter une règle SIREN**).

## Doublons

Les pièces identiques, ou qui ont le même fournisseur et le même numéro de facture, sont signalées. Pour chacune, choisissez **Garder** ou **Supprimer**.
