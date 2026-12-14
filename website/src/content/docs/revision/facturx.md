---
title: "Factur-X PDF/A-3"
description: "Émettre et importer des factures électroniques Factur-X (EN 16931) et gérer l'e-reporting."
sidebar:
  order: 4
---

Cet écran prépare la facturation électronique obligatoire : factures **Factur-X** (PDF/A-3 avec XML **EN 16931** intégré) et e-reporting.

![Facturation électronique Factur-X](../../../assets/screens/facturx.webp)

## Émettre une facture

**Émettre Factur-X** : flux (vente ou achat), numéro, tiers avec son **SIREN** (obligatoire en 2026), catégorie, montant HT et taux de TVA. Cochez **Flux soumis à e-reporting** pour les ventes B2C ou export. **Générer XML EN 16931 & comptabiliser** crée la facture et son écriture.

## Importer une facture reçue

**Importer XML entrant** : collez le XML (CrossIndustryInvoice) ou importez un PDF Factur-X. ZLCompta l'analyse et pré-comptabilise automatiquement.

## Consulter

Sélectionnez une facture pour inspecter son XML et **télécharger le PDF/A-3 hybride**. Le cycle de vie de la facture (plateformes PDP / PPF) est suivi sur la fiche.
