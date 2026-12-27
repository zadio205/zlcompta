---
title: "Bilan, CR, Clôture & FEC"
description: "États financiers, SIG, vue IFRS, éditions PDF, export FEC et clôture d'exercice."
sidebar:
  order: 2
---

![États financiers](../../../assets/screens/etats.webp)

## États financiers

- **Bilan** actif (net) et passif avant répartition.
- **Compte de résultat** en liste, au format PCG 2025 (ANC 2022-06).
- **Soldes intermédiaires de gestion (SIG)**, avec le taux de marge d'EBE.

## Vue IFRS (Dual-Ledger)

Les retraitements IFRS sont calculés en parallèle, sans double saisie, à partir de la **table de passage PCG 2025 → IFRS** (par exemple le droit d'utilisation IFRS 16).

## Éditions PDF

Bilan, compte de résultat, balance générale, grand livre, liasse fiscale et déclaration de TVA.

## Exporter le FEC

**Exporter FEC (.txt)** produit le Fichier des Écritures Comptables à 18 colonnes de l'exercice, au format de l'article A.47 A-1 du LPF. Le contrôle signale les écritures déséquilibrées, les numéros en double, les ruptures de numérotation et les écritures restées ouvertes. Le fichier est annoncé conforme seulement s'il n'y a rien à corriger.

## Clôturer l'exercice

La clôture vérifie que le bilan est équilibré, que le FEC ne comporte pas d'erreur bloquante et que la chaîne d'intégrité est intacte. Elle verrouille ensuite l'exercice et ouvre le suivant, avec ses à-nouveaux. Le [Centre d'anomalies](../anomalies/) signale ce qui bloque la clôture.

- L'exercice suivant commence le lendemain de la clôture, même si votre exercice est décalé. S'il existe déjà, ZLCompta l'utilise.
- Les comptes 401 et 411 sont repris **tiers par tiers**, pour continuer le lettrage.
- Le résultat arrive au compte 120 (bénéfice) ou 129 (perte).

## Affecter le résultat

Après l'assemblée, revenez sur l'exercice clôturé, saisissez la **date de l'assemblée** et les **dividendes** éventuels, puis cliquez sur **Affecter le résultat**. ZLCompta impute d'abord les pertes antérieures, dote la réserve légale (5 % du bénéfice, dans la limite de 10 % du capital) et porte le reste en report à nouveau. L'écriture arrive en brouillard dans l'exercice où tombe l'assemblée : relisez-la, puis validez-la.

Pour rédiger aussi le procès-verbal et préparer le dépôt au greffe, passez par [Juridique annuel](../juridique-annuel/) : l'écriture suit alors la décision enregistrée.
