---
title: "Factur-X PDF/A-3"
description: "Émettre et importer des factures électroniques Factur-X (EN 16931) et gérer l'e-reporting."
sidebar:
  order: 5
---

Cet écran prépare la facturation électronique obligatoire : factures **Factur-X** (PDF/A-3 avec XML **EN 16931** intégré) et e-reporting.

![Facturation électronique Factur-X](../../../assets/screens/facturx.webp)

## Émettre une facture

Pour un client enregistré, un acompte ou un abonnement, passez par [Tiers, Factures & Âgée](../../cabinet/tiers-factures/).

**Émettre Factur-X** : flux (vente ou achat), numéro, dates, tiers avec son **SIREN** (vide pour un particulier), adresse, catégorie, puis une ligne par bien ou service avec sa quantité, son prix unitaire HT et son taux de TVA. Une facture peut avoir plusieurs taux. Sans TVA, le motif est obligatoire. Cochez **Flux soumis à e-reporting** pour les ventes B2C ou export. **Générer XML EN 16931 & comptabiliser** contrôle le fichier avec le schéma officiel, puis crée la facture et son écriture.

Sur une vente, la désignation et les deux adresses sont obligatoires. Celle du vendeur vient de la fiche du dossier. ZLCompta ajoute les mentions légales au PDF et au XML : forme juridique, capital, RCS, nature de l'opération, pénalités de retard, indemnité de 40 €, escompte. Vous pouvez remplacer le texte des pénalités et de l'escompte. Les factures déjà enregistrées gardent leur contenu.

:::caution
Dans la version cabinet, ZLCompta ne transmet pas la facture. Envoyez-la à votre client ou déposez-la sur votre plateforme agréée. La version entreprise, elle, [envoie par Super PDP](../../entreprise/facture-electronique/).
:::

## Importer une facture reçue

**Importer XML entrant** : collez le XML (CrossIndustryInvoice) ou importez un PDF Factur-X. ZLCompta lit la facture et propose une écriture **en brouillard**, une ligne par taux de TVA. Vérifiez le compte de charge, puis validez-la. Un avoir est passé dans le sens inverse d'une facture.

L'import est refusé, sans rien enregistrer, si une information manque (numéro, date, montants), si les totaux ne concordent pas, si la facture concerne une autre société, si elle est déjà enregistrée, ou si elle n'est pas en euros. Les factures d'acompte se saisissent à la main.

## Consulter

Sélectionnez une facture pour l'afficher en PDF et **télécharger le PDF/A-3 hybride**. **Voir le XML** montre le fichier joint. Le statut (émise, déposée, reçue, approuvée, encaissée, rejetée) se met à jour à la main.
