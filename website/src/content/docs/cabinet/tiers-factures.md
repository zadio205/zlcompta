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
