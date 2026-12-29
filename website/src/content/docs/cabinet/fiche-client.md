---
title: "Fiche Client (Dossier)"
description: "Identité, paramétrage fiscal, associés, exercices et lettre de mission d'un dossier."
sidebar:
  order: 3
---

La Fiche Client contient tout ce que le cabinet sait du dossier. Ces informations alimentent la liasse fiscale, la télétransmission et les documents de la plaquette.

![Fiche client du dossier](../../../assets/screens/fiche-client.webp)

## Identité juridique et coordonnées

Raison sociale, forme juridique, SIREN, SIRET, TVA intracommunautaire, code APE, greffe, date de création, capital social, objet social et adresse du siège.

## Paramétrage fiscal, liasses et EDI DGFiP

- **Régime fiscal (liasse)** : BIC/IS Réel Normal (2050–2059), BIC/IS Réel Simplifié (2033-A à G), BNC déclaration contrôlée (2035), SCI revenus fonciers (2072-S / 2072-C).
- **Système d'imposition** : IS (2065-SD) ou IR (BIC, BNC, SCI).
- **Régime de TVA** : CA3 mensuelle, CA3 trimestrielle ou CA12 annuelle. La CA12 est supprimée pour les exercices ouverts à compter du 1er janvier 2027 : un dossier en CA12 passe seul en CA3 trimestrielle à partir de cet exercice, et ses exercices plus anciens restent en CA12, même déclarés en retard. Au-delà de 1 M€ de chiffre d'affaires l'année précédente ou de 1,1 M€ dans l'année, ou sur option, choisissez **CA12, puis CA3 mensuelle dès 2027**.
- **Service des impôts des entreprises (SIE)** : choisissez-le dans l'annuaire de la DGFiP. ZLCompta propose d'abord le service compétent pour le code postal du siège ; vous pouvez aussi chercher par ville, nom ou numéro.
- **N° de dossier au SIE et clé** : ils figurent sur les déclarations préidentifiées et les courriers du SIE.
- **Références ROF** (résultat, TVA, CVAE) pour la télétransmission.

Le SIE, son adresse et le numéro de dossier sont repris sur la **3310-CA3-SD** et la **2072-S-SD** ; la **3517-S-SD** (CA12) n'a pas de cadre pour l'adresse. Le relevé de solde d'IS (2572), la 2065, la 2031, la 2035 et les tableaux de la liasse n'ont pas de case pour le service. Quand la DGFiP change le numéro ou l'adresse d'un SIE, le dossier suit sans nouvelle saisie ; quand un SIE ferme, la fiche demande d'en choisir un autre. L'annuaire est livré avec chaque version de ZLCompta et fonctionne sans connexion.

À l'IS, décochez **Capital libéré et détenu à 75 % au moins par des personnes physiques** si ce n'est pas le cas : tout le bénéfice est alors imposé à 25 %. Le plafond de 42 500 € du taux réduit suit la durée de l'exercice, et le taux réduit s'arrête au-delà de 10 M€ de chiffre d'affaires annuel.

## Dirigeant et coordonnées bancaires

Le dirigeant (nom, e-mail, téléphone) et l'IBAN utilisé pour le mandat SEPA B2B des paiements EDI.

## Associés

Les associés détenant au moins 10 %, repris dans les tableaux 2059-F, 2033-F et 2072-S-A2.

## Exercices fiscaux

La liste des exercices du dossier. **Ouvrir un nouvel exercice** crée l'exercice suivant avec son millésime.

## Lettre de mission, KYC et notes permanentes

Type de mission, honoraires annuels HT, statut KYC / LAB-FT et notes permanentes du cabinet.
