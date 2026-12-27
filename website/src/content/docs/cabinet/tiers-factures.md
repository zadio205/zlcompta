---
title: "Tiers, Factures & Âgée"
description: "Clients et fournisseurs, facturation, balance âgée et virements."
sidebar:
  order: 6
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

## Payer les fournisseurs

L'onglet **Virements fournisseurs** prépare un fichier de virements SEPA à déposer sur le site de votre banque. ZLCompta n'envoie aucun paiement.

1. Choisissez le **compte à débiter** (ceux de l'écran Banque et de la fiche client) et la **date d'exécution**, un jour ouvré bancaire.
2. Cochez les factures. **Cocher les factures échues** laisse de côté celles qui demandent une vérification. Le montant peut être réduit, pour déduire un avoir ou payer en partie.
3. Ajoutez ou corrigez l'IBAN d'un fournisseur en cliquant sous son nom. Sa clé de contrôle est vérifiée.
4. **Générer le fichier**, déposez-le à la banque, puis comparez le nombre de virements et le total avant de signer.

La liste reprend les factures non lettrées des comptes 401 et 404 des exercices ouverts. Une facture mise dans un fichier n'est plus proposée. Si la banque refuse un virement, ou si le fichier n'est pas déposé, annulez-le dans **Fichiers générés** : la facture redevient à payer.

:::caution[IBAN nouveau ou modifié]
ZLCompta demande une confirmation avant le premier virement vers un IBAN. Vérifiez-le auprès du fournisseur, à un numéro que vous connaissiez déjà : le changement d'IBAN par courriel est une fraude courante. Les changements faits dans cet onglet sont gardés dans la piste d'audit.
:::

Aucune écriture n'est passée : le règlement se comptabilise et se lettre avec le relevé bancaire, dans [Banque](../../production/banque/).

### Format du fichier

Le format proposé est `pain.001.001.09`, celui des règles SEPA en vigueur. Choisissez `pain.001.001.03` si votre banque refuse le premier. L'adresse d'un fournisseur est facultative ; elle est jointe si sa fiche indique la ville et le pays. Le nom de sa fiche doit être celui du titulaire du compte, car les banques comparent le nom et l'IBAN.
