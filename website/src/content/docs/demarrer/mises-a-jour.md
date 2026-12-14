---
title: "Mettre à jour en 1 clic"
description: "Comment ZLCompta détecte, vérifie et installe une nouvelle version."
since: v0.0.1
sidebar:
  order: 3
---

Une fois installée dans **Applications**, ZLCompta vérifie automatiquement au démarrage s'il existe une nouvelle version sur GitHub Releases.

## Vérifier manuellement

Menu **ZLCompta → Rechercher des mises à jour…** ou raccourci `⌘U`.

## Ce qui se passe pendant la mise à jour

1. L'application télécharge la nouvelle version.
2. Elle vérifie l'empreinte **SHA-256** du fichier publié avec la version.
3. Elle remplace l'application **sans toucher à vos données**, puis redémarre.

:::note
Chaque version publiée met aussi à jour cette documentation. Ce qui a changé est listé dans [Nouveautés](../../reference/nouveautes/).
:::
