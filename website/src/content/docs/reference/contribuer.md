---
title: "Développer et contribuer"
description: "Lancer ZLCompta en développement, tester et construire les applications macOS et Windows."
sidebar:
  order: 4
---

## Stack technique

- **Backend** : Python, FastAPI, SQLAlchemy 2.0, SQLite (WAL), ReportLab, PyPDF.
- **Frontend** : React 19, TypeScript, Vite 6, Tailwind CSS v4.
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

## Construire l'application macOS

```bash
./packaging/macos/build_macos_app.sh --version 0.0.2
```

Le script produit `dist/ZLCompta.app`, le `.dmg` et son fichier `.sha256`, à joindre à une GitHub Release.

## Construire l'installeur Windows

Sur un poste Windows (ou via le workflow GitHub Actions **Installeur Windows** sur `windows-latest`) :

```powershell
.\packaging\windows\build_windows.ps1 -Version 0.0.2
```

Le script produit l'installeur `ZLCompta-0.0.2-Windows-x64-Setup.exe` et son fichier `.sha256`, à joindre à la GitHub Release.
