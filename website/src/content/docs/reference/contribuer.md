---
title: "Développer et contribuer"
description: "Lancer ZLCompta en développement, tester et construire les applications macOS et Windows."
sidebar:
  order: 4
---

## Stack technique

- **Backend** : Python, FastAPI, SQLAlchemy 2.0, SQLite (WAL), ReportLab, PyPDF.
- **Frontend** : React 19, TypeScript, Vite 8, Tailwind CSS v4.
- **Application macOS** : enveloppe native Swift / WebKit, backend empaqueté avec PyInstaller.
- **Application Windows** : lanceur Python (`pywebview` + Edge WebView2), backend PyInstaller, installeur Inno Setup.

## Lancer en développement

```bash
./start.sh
```

- API FastAPI : `http://127.0.0.1:8000` (documentation interactive sur `/docs`)
- Interface : `http://127.0.0.1:5173`
- Serveur MCP (facultatif) : `ZLCOMPTA_MCP=1 ./start.sh`

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
```

Les tests utilisent une base temporaire, effacée à la fin : vos données ne sont pas touchées. Le workflow **Tests** les relance sur chaque pull request.

## Variables d'environnement utiles

| Variable | Rôle |
|---|---|
| `ZLCOMPTA_ALLOWED_HOSTS` | Autres noms ou adresses sous lesquels l'API peut répondre, séparés par des virgules. Par défaut, seulement `127.0.0.1` et `localhost`. |
| `ZLCOMPTA_AUTO_BACKUP` | `0` désactive la sauvegarde quotidienne. |
| `ZLCOMPTA_DISABLE_UPDATES` | `1` arrête la recherche de nouvelles versions, sous Windows et sur le serveur d'un cabinet. |
| `EDI_WEBHOOK_SECRET` | Secret partagé avec le partenaire EDI. Sans lui, le webhook est désactivé. |

## Construire l'application macOS

```bash
./packaging/macos/build_macos_app.sh
```

Le script produit `dist/ZLCompta.app`, le `.dmg` et son fichier `.sha256`, à joindre à une GitHub Release.

### Signer pour distribuer

Sans certificat, macOS et Windows affichent un avertissement à la première ouverture. Avec un compte Apple Developer, enregistrez une fois vos accès avec `xcrun notarytool store-credentials zlcompta`, puis :

```bash
ZLCOMPTA_SIGN_IDENTITY="Developer ID Application: Nom (EQUIPE)" ZLCOMPTA_NOTARY_PROFILE=zlcompta ./packaging/macos/build_macos_app.sh
```

Sous Windows, installez le certificat et donnez son empreinte dans `ZLCOMPTA_CERT_SHA1`. Sur GitHub, ajoutez les secrets `WINDOWS_CERT_BASE64` et `WINDOWS_CERT_PASSWORD`.

## Construire l'installeur Windows

Sur un poste Windows (ou via le workflow GitHub Actions **Installeur Windows** sur `windows-latest`) :

```powershell
.\packaging\windows\build_windows.ps1
```

Le script produit l'installeur `ZLCompta-<version>-Windows-x64-Setup.exe` et son fichier `.sha256`, à joindre à la GitHub Release.

Les workflows **Application Mac** et **Installeur Windows** construisent les deux applications chaque lundi, et à chaque pull request qui touche à leur construction. Ils installent la dernière version publiée, y créent des dossiers, puis installent la nouvelle par-dessus et vérifient que les données sont intactes.

## Publier une version

Le numéro de version est écrit dans `backend/VERSION`. Les installeurs, l'image Docker et l'écran **Sauvegarde** le lisent tous là.

1. Changez-le : `python scripts/nouvelle_version.py 0.0.5`, puis fusionnez dans `main` une fois les tests réussis.
2. Lancez à la main **Application Mac** et **Installeur Windows** (onglet **Actions**) et attendez leur succès.
3. Posez le tag : `git tag v0.0.5 && git push origin v0.0.5`. Le tag doit porter le numéro de `backend/VERSION`, sinon la construction s'arrête. L'installeur Windows est joint seul à la Release.
4. Joignez aussitôt le `.dmg` et son `.sha256`, téléchargés depuis le workflow **Application Mac** ou construits et signés sur votre Mac : sans eux, les Mac ne trouvent pas la mise à jour.
5. Si vous [signez vos versions](#signer-les-versions-publiées), signez celle-ci une fois tous les fichiers en ligne.

La publication met aussi à jour le [portail web](../../demarrer/version-web/) la nuit suivante.

### Taux et seuils fiscaux

Les fichiers de `backend/data/millesimes` arrivent sur les postes déjà installés avec la version. Une valeur que l'utilisateur a changée lui-même est gardée.

## Signer les versions publiées

Sans signature, un compte GitHub volé suffit à envoyer un programme modifié à tous les utilisateurs. Avec elle, les applications et le portail installés refusent ce que l'éditeur n'a pas signé sur son propre ordinateur.

1. Une seule fois : `python packaging/signer_version.py creer-cle`. La clé privée reste sur votre ordinateur, protégée par une phrase secrète. Enregistrez `packaging/cle-publication.txt` dans le dépôt.
2. Publiez une version qui contient cette clé. Les installations qui l'ont reçue exigent la signature à partir de la suivante.
3. Après chaque publication, une fois les fichiers Mac et Windows en ligne : `python packaging/signer_version.py signer v1.2.3`.

Tant que la version n'est pas signée, elle n'est ni proposée ni installée automatiquement.

:::danger
Si vous perdez la clé ou sa phrase secrète, chaque utilisateur devra réinstaller ZLCompta à la main. Gardez-en deux copies hors ligne.
:::

Cette signature ne remplace pas les certificats d'Apple et de Windows, qui suppriment les avertissements à l'installation.
