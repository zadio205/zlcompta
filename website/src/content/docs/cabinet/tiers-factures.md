---
title: "Tiers, Factures & Âgée"
description: "Clients et fournisseurs, facturation et balance âgée."
sidebar:
  order: 6
---

Cet écran gère le référentiel des tiers (comptes 411 et 401), la facturation et le suivi des échéances.

![Tiers, facturation et balance âgée](../../../assets/screens/tiers.webp)

## Créer un tiers

**Nouveau tiers (Annuaire INSEE)** : choisissez **Client (411)** ou **Fournisseur (401)**, recherchez l'entreprise et validez avec **Créer le tiers**. Le SIREN, la TVA et le délai de paiement sont enregistrés sur la fiche.

## Facturer

Le cycle est **Devis → Acompte → Facture Factur-X → Avoir**. Dans **Devis / Factures / Avoirs**, choisissez le client, puis saisissez une ligne par bien ou service : désignation, quantité, prix unitaire HT, taux de TVA et compte de vente. **Ajouter une ligne** en crée une autre, à un autre taux si besoin. Pour une remise, ajoutez une ligne avec un prix négatif. La TVA est calculée sur le total de chaque taux.

**Créer le devis** n'écrit rien en comptabilité. **Émettre la facture** la numérote, crée son Factur-X et passe son écriture : seul un avoir l'annule. L'adresse du dossier et celle du client doivent être complètes. **PDF** télécharge la facture. ZLCompta ne la transmet pas au client.

Depuis la liste : **Facturer** un devis, marquer une facture **Payée**, la **Relancer** ou émettre un **Avoir**. La flèche à gauche du numéro montre les lignes.

Le numéro est donné par ZLCompta, dans une suite sans trou par année et par type : `DEV-2026-0001`, `FAC-2026-0001`, `AV-2026-0001`. Une facture ne peut pas être datée avant la précédente. Un devis se facture une seule fois. Un avoir reprend toute la facture, passe l'écriture inverse et se lettre avec elle.

### Acomptes

Sur un devis, **Acompte** émet une facture d'acompte, en pourcentage ou en montant HT, répartie sur les taux du devis. Elle est comptabilisée au 4191 avec sa TVA. Vous pouvez en faire plusieurs, jusqu'au total du devis.

**Facturer le solde** émet ensuite la facture finale : toutes les lignes du devis, puis chaque acompte en moins. Le 4191 est soldé et il ne reste que la différence à payer. Un acompte annulé par un avoir n'est pas déduit. En TVA sur les encaissements, lettrez l'avoir avec le remboursement : c'est à cette date que la TVA vient en moins. Pour annuler un acompte déjà déduit, faites d'abord l'avoir de la facture de solde.

### Abonnements

L'onglet **Abonnements** facture les mêmes lignes tous les mois, trimestres, semestres ou ans. Une période devient facturable le jour où elle commence. Rien ne part tout seul : l'écran annonce les factures à émettre, et un clic les émet toutes, à la date du jour, avec la période indiquée sur chacune.

Un nouveau prix vaut pour les prochaines factures. **Suspendre** arrête la facturation ; à la reprise, les périodes commencées entre-temps ne sont pas facturées. Pour arrêter un abonnement, indiquez une date de fin. Une période entamée est facturée en entier.

Voir aussi [Factur-X PDF/A-3](../../revision/facturx/).

## Balance âgée

Les soldes ouverts par tiers, répartis en non échu, 0–30 jours, 31–60 jours, 61–90 jours et plus de 90 jours, côté clients et côté fournisseurs.
