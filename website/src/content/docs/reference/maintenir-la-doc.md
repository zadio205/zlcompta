---
title: "Tenir cette documentation à jour"
description: "Comment la documentation est organisée, générée et publiée à chaque version."
sidebar:
  order: 5
---

La documentation vit dans le dossier `website/` du dépôt, à côté du code. Elle est faite avec [Astro Starlight](https://starlight.astro.build/).

## Ce qui se met à jour tout seul

À chaque construction, `website/scripts/generate.mjs` régénère :

| Page | Source |
|---|---|
| Numéro de version (en haut de chaque page) | Dernière GitHub Release publiée (repli : `frontend/package.json`) |
| [Nouveautés](../nouveautes/) | Notes des GitHub Releases |
| [Connecteur IA (MCP)](../../ia/connecteur-mcp/) | `docs/MCP.md` |
| [Référence des outils MCP](../../ia/outils-mcp/) | `backend/app/mcp_server/tools.py` et `tools_entreprise.py` |
| [API REST](../api/) | Schéma OpenAPI de FastAPI |
| [Glossaire](../../concepts/glossaire/) | `GLOSSARY.md` |

Les **captures d'écran** sont refaites par `website/scripts/screens.sh` : l'application démarre sur une base de démonstration jetable et Playwright photographie chaque écran de la barre latérale.

Ces fichiers générés ne sont pas versionnés (voir `website/.gitignore`), sauf les captures, gardées dans le dépôt pour que la doc se construise aussi hors ligne.

## Ce qui s'écrit à la main

Une page Markdown par écran, dans `website/src/content/docs/<rubrique>/`. Quand une PR modifie un écran (`frontend/src/pages/`), mettez à jour sa page dans la même PR. Le contrôle **Docs** de la PR le rappelle par un avertissement.

Champs utiles en tête de page :

```yaml
---
title: Banque & Règles
description: Une phrase qui résume la page.
since: v3.0.0-beta      # version où l'écran est apparu
updatedIn: v0.0.2       # dernière version qui l'a modifié
sidebar:
  order: 3
---
```

## Publication

Le workflow `.github/workflows/docs.yml` construit et publie le site sur GitHub Pages :

- à chaque **publication d'une Release** (le même geste que pour le `.dmg` et l'installeur Windows) : le workflow relance la publication sur `main`, seule branche autorisée à déployer sur GitHub Pages, et refait les captures ;
- chaque lundi matin, par sécurité ;
- à chaque fusion sur `main` qui touche `website/`, `docs/` ou `GLOSSARY.md` ;
- à la demande, depuis l'onglet Actions (**Run workflow**).

L'adresse se règle avec les variables de dépôt `DOCS_SITE` et `DOCS_BASE` (Settings → Secrets and variables → Actions → Variables), sans modifier le code. Par défaut : `https://zadio205.github.io/zlcompta/`. Pour un domaine dédié, mettez `DOCS_SITE` à l'adresse (par exemple `https://docs.mondomaine.fr`) et `DOCS_BASE` à `/`.

## Travailler en local

```bash
cd website
npm install
npm run dev        # http://localhost:4321/zlcompta/
npm run screens    # refaire les captures (backend/.venv et frontend/node_modules requis)
```
