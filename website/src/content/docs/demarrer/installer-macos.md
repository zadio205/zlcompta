---
title: "Installer sur macOS"
description: "Télécharger, installer et ouvrir ZLCompta sur un Mac Apple Silicon."
sidebar:
  order: 2
---

ZLCompta (version bêta) est distribué sous forme d'application macOS pour les Mac **Apple Silicon (M1, M2, M3, M4)** sous **macOS 13.0 ou plus récent**.

## Installer

1. Téléchargez le fichier `.dmg` de la dernière version sur [GitHub Releases](https://github.com/zadio205/zlcompta/releases/latest).
2. Ouvrez le `.dmg` et glissez **ZLCompta.app** dans le dossier **Applications**.
3. Au premier lancement, faites un **clic droit → Ouvrir** sur l'application (elle est signée localement, hors App Store). Vous pouvez aussi l'autoriser dans *Réglages Système → Confidentialité et sécurité*.

:::tip
Rien d'autre à installer : le moteur comptable (FastAPI), l'interface et les référentiels fiscaux sont intégrés à l'application.
:::

## Où sont mes données ?

Tout est stocké sur votre Mac, dans `~/Library/Application Support/ZLCompta/` : la base comptable SQLite, les pièces justificatives et les millésimes fiscaux personnalisés. Pensez à faire des [sauvegardes](../sauvegarde/).

Si plusieurs personnes ont une session sur le même Mac, seule votre fenêtre ZLCompta peut lire vos dossiers. Pour travailler dans un navigateur, passez par le menu **Ouvrir dans le navigateur par défaut** : une adresse tapée à la main ou gardée en favori est refusée.
