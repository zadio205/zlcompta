---
title: "Immobilisations & 5 PDF"
description: "Registre des immobilisations, amortissements, cessions et éditions officielles."
updatedIn: v0.0.1
sidebar:
  order: 5
---

Le registre des immobilisations calcule les plans d'amortissement et vérifie qu'ils concordent avec la comptabilité générale.

![Registre des immobilisations](../../../assets/screens/immobilisations.webp)

## Créer une immobilisation

Saisissez la désignation du bien, le compte PCG, la valeur HT, le mode et la durée. Modes disponibles : **linéaire**, **dégressif fiscal** et **dérogatoire** (comptes 145 / 68725).

Les immobilisations peuvent aussi être importées en lot depuis un fichier texte, CSV ou Excel de n'importe quel logiciel, avec le bouton **Importer TXT / CSV / Excel**. Un aperçu montre les fiches avant leur création.

- Seule la valeur d'origine HT est indispensable. Une colonne absente reçoit une [valeur par défaut](../../reference/formats-import/#colonnes-absentes-dun-fichier-txt-ou-csv) que vous pouvez changer. La date de mise en service vous est demandée.
- La durée peut être en années, en mois ou donnée par un taux linéaire.
- Un bien déjà au fichier n'est pas créé une seconde fois. Un bien déjà sorti n'est pas importé.
- Les amortissements cumulés du fichier ne sont pas repris : ZLCompta les recalcule.

Le bouton **Modèle CSV** donne un exemple de fichier.

## Rapprochement avec la comptabilité

L'**état de rapprochement Immobilisations ↔ Comptabilité générale** compare, par catégorie, le fichier des immobilisations et les soldes comptables. Les écarts sont signalés ; ZLCompta propose de créer les fiches manquantes en ajustant la durée ou le mode.

## Céder ou sortir un bien

**Céder / Sortir** : cession (vente, avec prix HT) ou mise au rebut, à une date donnée. ZLCompta amortit le bien jusqu'à cette date, puis passe la sortie et la vente sur les comptes 657 / 757 du PCG 2025. Le taux de TVA proposé est celui du dossier : 8,5 % à La Réunion, en Guadeloupe et en Martinique. Les écritures arrivent en brouillard.

## Les 5 éditions PDF

État des dotations, rapprochement immobilisations ↔ comptabilité, inventaire détaillé, plan pluriannuel et tableau des cessions.
