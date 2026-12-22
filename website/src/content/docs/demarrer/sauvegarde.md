---
title: "Sauvegarde et restauration"
description: "Sauvegarder, restaurer ou réinitialiser la base ZLCompta."
sidebar:
  order: 8
---

Le bouton **Sauvegarde** de la barre du haut ouvre la fenêtre *Sauvegarde, Restauration & Base de données*.

## Sauvegarder

- **Télécharger sauvegarde complète (.zip)** : la base comptable SQLite, toutes les pièces justificatives de la GED, vos millésimes fiscaux personnalisés et la clé qui déchiffre les mots de passe de vos partenaires EDI. C'est la sauvegarde à conserver, dans un endroit protégé.
- **Export base SQLite (.db)** : la base seule, sans les pièces.
- **Créer un instantané local** : une copie gardée en local sur votre poste, listée dans la fenêtre et téléchargeable plus tard. Elle n'est jamais effacée automatiquement.

ZLCompta crée aussi une **sauvegarde automatique par jour** tant que l'application est ouverte. Les 14 dernières sont conservées dans le dossier `backups` de vos données. Elles sont sur le même disque que la base : gardez aussi une copie ailleurs.

## Restaurer

Choisissez un fichier `.zip` ou `.db`, puis confirmez. La restauration remplace la base actuelle, après une sauvegarde de sécurité. Elle fonctionne aussi sur un autre poste : les pièces de la GED sont retrouvées à leur nouvel emplacement.

:::danger
**Réinitialiser (base vierge)** efface tous les dossiers. Téléchargez une sauvegarde complète avant.
:::
