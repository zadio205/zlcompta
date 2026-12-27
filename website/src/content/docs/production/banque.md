---
title: "Banque & Règles"
description: "Importer les relevés, imputer automatiquement et rapprocher la banque."
sidebar:
  order: 3
---

Importez vos relevés bancaires, laissez les règles imputer les opérations récurrentes et rapprochez le compte 512 avec le relevé.

![Banque, règles d'affectation et rapprochement](../../../assets/screens/banque.webp)

## Les indicateurs

En haut de l'écran : **Solde comptable (512000)**, **Solde relevé bancaire**, **Opérations en suspens** et **Écart de rapprochement**.

## Importer un relevé

Onglet **Passerelles & Imports** :

1. indiquez le **compte 512** de la banque concernée (512000 par défaut) ;
2. choisissez le format : **CFONB 120**, **CAMT.053** (ISO 20022 XML), **MT940** (SWIFT), **OFX** ou **TXT ou CSV** bancaire ;
3. choisissez le fichier.

Pour un fichier TXT ou CSV, un aperçu s'affiche avant l'import. ZLCompta reconnaît les colonnes par leur titre ou par leur contenu : date, libellé, puis montant ou débit et crédit. Si une colonne n'est pas la bonne, corrigez-la dans **Colonnes du fichier** : ce choix est retenu sur votre poste.

- Un libellé absent reçoit une [valeur par défaut](../../reference/formats-import/#colonnes-absentes-dun-fichier-txt-ou-csv) que vous pouvez changer. Une date absente vous est demandée. Le montant est indispensable.
- Si une date ou un montant est illisible, l'import est refusé avec le numéro de la ligne.
- Les lignes de solde et de total sont ignorées.
- Un relevé importé deux fois n'ajoute pas de doublon.

Les opérations arrivent dans l'onglet **Opérations**.

:::note
La connexion directe à la banque (Powens, EBICS) n'est pas encore disponible. Dans les dossiers de démonstration, le bouton **Simuler** ajoute des mouvements fictifs. Il est refusé dans vos vrais dossiers.
:::

## Comptabiliser

Pour chaque opération : **Comptabiliser** sur le compte cible proposé, ou **Rapprocher facture** quand une facture de la GED correspond (montant et tiers). Les opérations se valident aussi en lot. Filtres : **Toutes**, **À rapprocher**, **Rapprochées**.

## Règles automatiques

Onglet **Règles** → **Nouvelle règle automatique** :

1. **Si le libellé bancaire contient** un mot-clé ;
2. imputer sur un **compte PCG**, avec un taux de **TVA** et un **libellé comptable** facultatif ;
3. **Créer & appliquer**.

**Appliquer les règles** (ou **Réappliquer aux suspens**) relance toutes les règles sur les opérations non traitées.

## État de rapprochement

**Rapprochement PDF** produit l'état de rapprochement bancaire pour le dossier de révision (cycle A, Trésorerie & banques).
