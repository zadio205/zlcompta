# zlcompta

**ZLCompta (Beta)** — Suite Comptable, Fiscale & Cabinet Nouvelle Génération (PCG ANC n° 2022-06, Plaquette & Liasses CERFA DGFiP 2024–2027, Conformité EDIFICAS `ET27V05` v26.00 & AUTACK RSA-SHA256).

---

## Télécharger l'application macOS (Disponible)

La version installable native pour **macOS (Apple Silicon M1/M2/M3/M4 — macOS 13.0+)** est disponible en téléchargement direct :

- **[Télécharger ZLCompta pour macOS (.dmg — Apple Silicon)](https://github.com/zadio205/zlcompta/releases/latest/download/ZLCompta-3.0.0-macOS-arm64.dmg)**
- [Voir toutes les versions et notes de publication (GitHub Releases)](https://github.com/zadio205/zlcompta/releases/latest)

### Installation sur macOS
1. Téléchargez et ouvrez le fichier **`ZLCompta-3.0.0-macOS-arm64.dmg`**.
2. Glissez **`ZLCompta.app`** dans le dossier **`Applications`**.
3. Au premier lancement (application signée localement hors App Store) : faites un **clic droit → Ouvrir** sur `ZLCompta.app` dans `Applications` (ou autorisez-la dans *Réglages Système → Confidentialité et sécurité*).

> Aucune installation de Python ou Node.js n'est requise : le backend FastAPI, l'interface React et les référentiels fiscaux 2024–2028 sont intégrés dans l'application. Vos données comptables restent **100 % locales** dans `~/Library/Application Support/ZLCompta/`.

---

## Fonctionnalités principales

- **Portefeuille Cabinet & Création rapide** : supervision multi-dossiers, création avec **remplissage automatique par SIREN** (API officielle INSEE / RNE).
- **Import & Reprise complète par FEC** : création automatique du dossier, de l'exercice, du PCG, des journaux et tiers auxiliaires depuis un FEC 18 colonnes, avec **rattachement automatique des pièces justificatives GED** (PDF, images, `.zip`) par correspondance `PieceRef == nom du fichier`.
- **Production, Banque & Révision par Cycles (A → J)** : saisie, OCR factures & GED, rapprochement bancaire, Balance N/N-1, Grand Livre, cadrage TVA, cut-off et Centre d'Anomalies Bloquantes.
- **Plaquette Comptable Officielle** : Page de garde dédiée (sommaire exhaustif), **Attestation de l'Expert-Comptable (Norme OEC NP 2300)**, SIG/CAF et **Annexe Légale complète (8 notes réglementaires & tableaux chiffrés)**.
- **Liasses Fiscales CERFA & EDIFICAS 2027** : millésimes 2024 à 2027 (TDFC 3e épreuve : `2069-FA-SD`, `2079-BIO-SD`, `2076-SD` et nouvelles cases), générateur EDIFACT `UNOL:3` (`ET27V05` v26.00), `3310-CA3 2027` et signature/vérification **AUTACK RSA-2048/SHA-256**.

---

## Stack technique

- **Backend** : Python 3.14, FastAPI, SQLAlchemy 2.0, SQLite (WAL), ReportLab, PyPDF
- **Frontend** : React 19, TypeScript, Vite 6, Tailwind CSS v4
- **Application Desktop** : Enveloppe native macOS (Swift / WebKit + PyInstaller)

## Développement local

```bash
./start.sh
```

- API FastAPI : `http://127.0.0.1:8000`
- Interface Web : `http://127.0.0.1:5173`

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
```

## Build macOS (`.app` + `.dmg`)

```bash
./packaging/macos/build_macos_app.sh
```
