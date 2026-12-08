# zlcompta

**ZLCompta** — Suite Comptable, Fiscale & Cabinet Nouvelle Génération (PCG ANC n° 2022-06, Plaquette & Liasses CERFA DGFiP 2024–2027, Conformité EDIFICAS `ET27V05` v26.00 & AUTACK RSA-SHA256).

## Stack technique

- **Backend** : Python 3.14, FastAPI, SQLAlchemy 2.0, SQLite (WAL), ReportLab, PyPDF
- **Frontend** : React 19, TypeScript, Vite 6, Tailwind CSS v4
- **Application Desktop** : Enveloppe native macOS Apple Silicon (Swift / WebKit + PyInstaller)

## Démarrage local

```bash
./start.sh
```

- API FastAPI : `http://127.0.0.1:8000`
- Interface Web : `http://127.0.0.1:5173`

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
```

## Build macOS (.app + .dmg)

```bash
./packaging/macos/build_macos_app.sh
```
