---
title: "Tiers, Factures & Âgée"
description: "Clients et fournisseurs, facturation et balance âgée."
sidebar:
  order: 5
---

Cet écran gère le référentiel des tiers (comptes 411 et 401), la facturation et le suivi des échéances.

![Tiers, facturation et balance âgée](../../../assets/screens/tiers.webp)

## Créer un tiers

**Nouveau tiers (Annuaire INSEE)** : choisissez **Client (411)** ou **Fournisseur (401)**, recherchez l'entreprise et validez avec **Créer le tiers**. Le SIREN, la TVA et le délai de paiement sont enregistrés sur la fiche.

## Facturer

Le cycle est **Devis → Facture Factur-X → Avoir**. Depuis la liste des documents : **Facturer**, marquer **Payée**, **Relancer** ou émettre un **Avoir**. 

Le numéro est donné par ZLCompta, dans une suite sans trou par année et par type : `DEV-2026-0001`, `FAC-2026-0001`, `AV-2026-0001`. Un devis se facture une seule fois. Un avoir passe l'écriture inverse de la facture et se lettre avec elle.

Voir aussi [Factur-X PDF/A-3](../../revision/facturx/).

## Balance âgée

Les soldes ouverts par tiers, répartis en non échu, 0–30 jours, 31–60 jours, 61–90 jours et plus de 90 jours, côté clients et côté fournisseurs.
