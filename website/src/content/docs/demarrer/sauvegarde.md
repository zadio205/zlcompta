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

ZLCompta crée aussi une **sauvegarde automatique par jour** tant que l'application est ouverte. Les 14 dernières sont conservées dans le dossier `backups` de vos données. Elles sont sur le même disque que la base : réglez aussi une copie externe.

:::caution
La sauvegarde complète `.zip` n'est pas chiffrée et contient la clé qui déchiffre vos identifiants bancaires et EDI. Qui possède ce fichier peut tout lire.
:::

## Copie chiffrée hors du poste

Dans la même fenêtre, **Copie chiffrée hors de ce poste** demande un dossier (disque externe, partage réseau, dossier synchronisé) et une phrase de passe d'au moins 12 caractères. ZLCompta y dépose chaque jour une sauvegarde complète chiffrée (`.zlbak`), la relit pour vérifier qu'elle est utilisable, et garde les 14 dernières.

- Si le disque est débranché, la fenêtre l'indique et la copie reprend quand il revient.
- **Notez la phrase de passe ailleurs que sur ce poste.** Sans elle, la copie est illisible, y compris pour nous.
- En mode serveur, le chemin est celui de la machine qui héberge ZLCompta.

## Restaurer

Choisissez un fichier `.zip`, `.db` ou `.zlbak`, puis confirmez. Une copie chiffrée demande sa phrase de passe. La restauration remplace la base actuelle, après une sauvegarde de sécurité. Elle fonctionne aussi sur un autre poste : les pièces de la GED sont retrouvées à leur nouvel emplacement.

Par sécurité, une restauration complète révoque les clés d'accès des assistants IA : créez-en de nouvelles dans **Connecteur IA**.

:::danger
**Réinitialiser (base vierge)** efface tous les dossiers. Téléchargez une sauvegarde complète avant.
:::
