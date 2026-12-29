# zlcompta

**ZLCompta (Beta)** — Suite Comptable, Fiscale & Cabinet Nouvelle Génération (PCG ANC n° 2022-06)
---

## Télécharger l'application (macOS & Windows)

Des versions installables natives sont disponibles en téléchargement direct :

- **[Télécharger ZLCompta pour macOS (.dmg — Apple Silicon)](https://github.com/zadio205/zlcompta/releases/latest/download/ZLCompta-0.0.4-macOS-arm64.dmg)**
- **[Télécharger ZLCompta pour Windows (.exe — x64)](https://github.com/zadio205/zlcompta/releases/latest/download/ZLCompta-0.0.4-Windows-x64-Setup.exe)**
- [Voir toutes les versions et notes de publication (GitHub Releases)](https://github.com/zadio205/zlcompta/releases/latest)

### Installation et mise à jour sur macOS
1. Téléchargez et ouvrez le fichier **`ZLCompta-0.0.4-macOS-arm64.dmg`**.
2. Glissez **`ZLCompta.app`** dans le dossier **`Applications`**.
3. Au premier lancement (application signée localement hors App Store) : faites un **clic droit → Ouvrir** sur `ZLCompta.app` dans `Applications` (ou autorisez-la dans *Réglages Système → Confidentialité et sécurité*).
4. **Mises à jour intégrées en 1 clic** : une fois installée dans `Applications`, ZLCompta vérifie automatiquement les nouvelles versions sur GitHub Releases au démarrage (ou manuellement via le menu **ZLCompta → Rechercher des mises à jour…** / `⌘U`), télécharge et vérifie l'empreinte SHA-256, remplace l'application sans toucher à vos données et redémarre automatiquement.

### Installation et mise à jour sur Windows
1. Téléchargez et lancez **`ZLCompta-0.0.4-Windows-x64-Setup.exe`** (installation par utilisateur dans `%LOCALAPPDATA%\Programs\ZLCompta`, sans droits administrateur ; Edge WebView2 est installé si absent).
2. Au premier lancement, Windows SmartScreen peut afficher un avertissement (installeur non signé) : cliquez sur **Informations complémentaires → Exécuter quand même**.
3. **Mises à jour intégrées** : menu **Aide → Rechercher des mises à jour…** (vérification SHA-256, installation silencieuse et redémarrage automatique, données conservées dans `%LOCALAPPDATA%\ZLCompta`).

> Aucune installation de Python ou Node.js n'est requise : le backend FastAPI, l'interface React et les référentiels fiscaux sont intégrés dans l'application. Vos données comptables restent **100 % locales** (`~/Library/Application Support/ZLCompta/` sur macOS, `%LOCALAPPDATA%\ZLCompta` sur Windows).

---

## Documentation

Le guide de chaque écran de ZLCompta est disponible en ligne sur **[zadio205.github.io/zlcompta](https://zadio205.github.io/zlcompta/)** et republié automatiquement à chaque nouvelle version. Ses sources sont dans [`website/`](website/) (`cd website && npm install && npm run dev`).

---

## Fonctionnalités principales

- **Portefeuille Cabinet & Création rapide** : supervision multi-dossiers, création avec **remplissage automatique par SIREN** (API officielle INSEE / RNE).
- **Import & Reprise complète par FEC** : création automatique du dossier, de l'exercice, du PCG, des journaux et tiers auxiliaires depuis un FEC 18 colonnes, avec **rattachement automatique des pièces justificatives GED** (PDF, images, `.zip`) par correspondance `PieceRef == nom du fichier`.
- **Import des écritures de paie** : lecture des exports TXT, CSV, FEC ou Excel de tout logiciel de paie (Silae, PayFit, Fulll, ACD…), avec contrôle avant passage en brouillard.
- **Relevés bancaires et immobilisations en TXT ou CSV** : colonnes reconnues quel que soit le logiciel, colonnes absentes complétées par défaut et colonnes en trop retirées, avec un aperçu avant l'import.
- **Production, Banque & Révision par Cycles (A → J)** : saisie, OCR factures & GED, rapprochement bancaire, Balance N/N-1, Grand Livre, cadrage TVA, cut-off et Centre d'Anomalies Bloquantes.
- **Connecteur IA (serveur MCP)** : Claude, ChatGPT, Mistral Le Chat, Gemini, GLM et tout assistant compatible MCP accèdent au dossier (lecture, révision, notes, saisie en brouillard, lettrage, pointage, banque) avec clés à périmètres, OAuth 2.1 et piste d'audit. Voir [docs/MCP.md](docs/MCP.md).

---

## Stack technique

- **Backend** : Python 3.14, FastAPI, SQLAlchemy 2.0, SQLite (WAL), ReportLab, PyPDF
- **Frontend** : React 19, TypeScript, Vite 6, Tailwind CSS v4
- **Application Desktop** : Enveloppe native macOS (Swift / WebKit + PyInstaller) et Windows (Edge WebView2 via pywebview + PyInstaller, installeur Inno Setup)

## Développement local

```bash
./start.sh
```

- API FastAPI : `http://127.0.0.1:8000`
- Interface Web : `http://127.0.0.1:5173`
- Serveur MCP (optionnel) : `ZLCOMPTA_MCP=1 ./start.sh` ou `cd backend && .venv/bin/python -m app.mcp_server http` → `http://127.0.0.1:8765/mcp`

## Mode serveur cabinet (prototype)

ZLCompta peut aussi tourner sur un poste ou un serveur du cabinet et s'ouvrir à plusieurs depuis un navigateur. La base reste au cabinet.

```bash
docker compose -f deploy/serveur/compose.yml up -d --build   # puis https://nom-du-serveur:8443
```

Installation sans Docker, comptes et droits : [guide du serveur du cabinet](website/src/content/docs/demarrer/serveur-cabinet.md).

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
```

Parcours d'écran, dans un vrai navigateur (`npm install --no-save playwright && npx playwright install chromium` une première fois) :

```bash
cd frontend && npm run build && npm run test:interface && npm run test:entreprise && npm run test:facture-electronique
```

## Build macOS (`.app` + `.dmg`)

```bash
./packaging/macos/build_macos_app.sh --version 0.0.4
```

Génère `dist/ZLCompta.app`, `dist/ZLCompta-<version>-macOS-arm64.dmg` et `dist/ZLCompta-<version>-macOS-arm64.dmg.sha256` prêts à joindre à une GitHub Release.

## Build Windows (installeur `.exe`)

Sur un PC Windows 10/11 x64 avec Python 3.12, Node.js 20+ et Inno Setup 6+ (`winget install JRSoftware.InnoSetup`) :

```powershell
powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1 -Version 0.0.4
```

Génère `dist\ZLCompta-<version>-Windows-x64-Setup.exe` et son `.sha256`. Sans PC Windows : le workflow GitHub Actions **Installeur Windows** construit l'installeur à chaque tag `v*` et le joint automatiquement à la release (ou à la demande via *Actions → Installeur Windows → Run workflow*).

- Installation par utilisateur, sans droits administrateur, dans `%LOCALAPPDATA%\Programs\ZLCompta`.
- Données dans `%LOCALAPPDATA%\ZLCompta` (conservées lors des mises à jour et de la désinstallation).
- Mises à jour intégrées : menu **Aide → Rechercher des mises à jour…** (vérification SHA-256, installation silencieuse, redémarrage).
- Serveur MCP : `"%LOCALAPPDATA%\Programs\ZLCompta\zlcompta-backend.exe" mcp stdio`.

## Licence

Copyright (C) 2026 Masykonta

ZLCompta est un logiciel libre distribué sous les termes de la **GNU Affero General Public License v3.0 ou toute version ultérieure** (`AGPL-3.0-or-later`). Le texte complet figure dans le fichier [`LICENSE`](LICENSE).

En résumé : vous pouvez utiliser, étudier, modifier et redistribuer ce logiciel. Si vous le modifiez **et** le mettez à disposition d'utilisateurs via un réseau (par exemple en SaaS), vous devez leur donner accès au code source de votre version modifiée, sous la même licence (article 13 de l'AGPL).

Les dépendances tierces restent soumises à leurs propres licences (MIT, BSD, Apache-2.0, ISC, MPL-2.0…), toutes compatibles avec l'AGPL-3.0.
