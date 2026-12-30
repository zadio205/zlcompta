---
title: "Installer sur Windows"
description: "Télécharger, installer et configurer ZLCompta sur Windows 10/11 x64 sans droits administrateur."
sidebar:
  order: 3
---

ZLCompta (version bêta) est distribué sous forme d'installeur Windows pour **Windows 10 et Windows 11 (x64)**.

## Installer

1. Téléchargez le fichier `ZLCompta-*-Windows-x64-Setup.exe` de la dernière version sur [GitHub Releases](https://github.com/zadio205/zlcompta/releases/latest).
2. Lancez l'installeur. L'installation se fait par utilisateur dans `%LOCALAPPDATA%\Programs\ZLCompta`, **sans droits administrateur**.
3. Si **Microsoft Edge WebView2** n'est pas encore présent sur le poste, l'installeur l'installe automatiquement.
4. Au premier lancement, Windows SmartScreen peut afficher un avertissement car l'installeur n'est pas signé par un certificat commercial : cliquez sur **Informations complémentaires → Exécuter quand même**.

:::tip
Rien d'autre à installer : le moteur comptable (`zlcompta-backend.exe`), l'interface et les référentiels fiscaux sont intégrés à l'application.
:::

## Où sont mes données ?

Toutes vos données (base SQLite, pièces justificatives GED, millésimes personnalisés et journaux) restent **en local** dans `%LOCALAPPDATA%\ZLCompta`. Elles sont conservées lors des mises à jour et ne sont jamais supprimées par la désinstallation. Pensez à faire des [sauvegardes](../sauvegarde/).

Si plusieurs personnes ont une session sur le même ordinateur (bureau à distance, poste partagé), seule votre fenêtre ZLCompta peut lire vos dossiers. Pour travailler dans un navigateur, passez par le menu **Fichier → Ouvrir dans le navigateur** : une adresse tapée à la main ou gardée en favori est refusée.

## Connecteur IA (MCP) sous Windows

Le moteur installé fournit directement le mode `stdio` pour Claude Desktop et les autres assistants MCP :

```text
"%LOCALAPPDATA%\Programs\ZLCompta\zlcompta-backend.exe" mcp stdio
```

Pour plus de détails, consultez [Connecteur IA (MCP)](../../ia/connecteur-mcp/).
