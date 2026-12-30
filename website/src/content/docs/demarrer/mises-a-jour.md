---
title: "Mettre à jour en 1 clic"
description: "Comment ZLCompta détecte, vérifie et installe une nouvelle version sur macOS et Windows."
since: v0.0.1
sidebar:
  order: 5
---

Une fois installée (**Applications** sur macOS ou `%LOCALAPPDATA%\Programs\ZLCompta` sur Windows), ZLCompta vérifie automatiquement au démarrage s'il existe une nouvelle version sur GitHub Releases.

## Vérifier manuellement

- **macOS** : menu **ZLCompta → Rechercher des mises à jour…** ou raccourci `⌘U`.
- **Windows** : menu **Aide → Rechercher des mises à jour…**.

## Ce qui se passe pendant la mise à jour

1. L'application télécharge la nouvelle version correspondant à votre système (`.dmg` sur macOS, `*-Windows-x64-Setup.exe` sur Windows).
2. Elle vérifie l'empreinte **SHA-256** du fichier publié avec la version. Si cette empreinte est absente ou différente, rien n'est installé. Quand l'éditeur signe ses versions, elle vérifie aussi sa signature.
3. Elle remplace l'application (en mode silencieux via Inno Setup sur Windows) **sans toucher à vos données**, puis redémarre automatiquement.

Les taux et seuils fiscaux livrés avec la version remplacent les anciens. Ceux que vous avez changés vous-même dans ZLCompta sont gardés.

Le [serveur d'un cabinet](../serveur-cabinet/#mettre-à-jour) se met à jour à la main.

:::note
Chaque version publiée met aussi à jour cette documentation. Ce qui a changé est listé dans [Nouveautés](../../reference/nouveautes/).
:::
