---
title: "Temps passés"
description: "Saisir le temps du cabinet par dossier et par mission, et le comparer aux honoraires."
sidebar:
  order: 5
---

Chaque personne du cabinet saisit son temps par dossier et par mission. ZLCompta le compare ensuite aux honoraires.

![Saisie des temps passés](../../../assets/screens/temps-passes.webp)

## Saisir son temps

1. Choisissez le jour dans la semaine.
2. Choisissez le dossier, ou **Temps interne au cabinet** (formation, administratif, développement commercial).
3. Choisissez la mission, puis tapez la durée : `1h30`, `45` (minutes) ou `1,5` (heures). La durée comprise s'affiche à côté.
4. Décochez **Facturable au client** si ce temps ne le sera pas, puis cliquez sur **Ajouter**.

Le **chronomètre** remplit la durée à votre place. Il continue si vous changez d'écran.

Une date future est refusée, tout comme un total de plus de 24 heures dans la journée pour une même personne.

## Suivi et rentabilité

L'onglet **Suivi et rentabilité** montre, sur la période choisie, le temps par dossier, par personne et par mission.

La marge d'un dossier est la part des honoraires qui reste une fois retirée la valeur du temps passé. Elle ne s'affiche que s'il y a à la fois des honoraires et du temps saisi.

## Réglages

| Réglage | Effet |
|---|---|
| Dossier du cabinet | Le dossier où vous facturez vos clients. Les honoraires sont ses factures moins ses avoirs, et chaque client est rapproché de son dossier par le SIREN |
| Taux horaire par défaut | Valeur d'une heure, 130 € HT tant que vous ne l'avez pas changée |
| Taux par personne | Remplace le taux par défaut |
| Appliquer depuis le | Recalcule aussi les temps déjà saisis depuis cette date. Sans date, un nouveau taux ne vaut que pour la suite |

Sans dossier du cabinet, le suivi prend les honoraires annuels de la fiche client, au prorata de la période. Le [tableau de bord du CRM](../crm/), lui, n'affiche alors ni temps ni marge.

## Qui voit quoi

Avec le [serveur du cabinet](../../demarrer/serveur-cabinet/), un collaborateur ne voit et ne modifie que ses propres temps, sans les taux ni la rentabilité. L'expert-comptable voit tout le cabinet. Dans l'application de bureau, qui n'a pas de comptes protégés, tout est visible.

Un dossier archivé garde ses temps mais n'en accepte plus. Supprimer un dossier supprime aussi ses temps, conservés dans l'archive écrite juste avant.
