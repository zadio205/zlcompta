---
title: "Agent IA multi-modules"
description: "Le copilote comptable et fiscal intégré : questions, actions et configuration du modèle."
updatedIn: v0.0.1
sidebar:
  order: 1
---

Le bouton **Agent IA** de la barre du haut ouvre un copilote qui lit et agit sur tous les modules : bilan, SIG, balance, grand livre, anomalies, TVA, banque, GED/OCR, liasse fiscale, lettrage automatique, OD de révision et saisie d'écritures.

## Actions rapides

Audit des anomalies bloquantes, cadrage TVA & CA3, synthèse bilan & SIG, statut banque & suspens, portefeuille cabinet, lettrage automatique 401/411.

## Choisir le modèle

Onglet **Fournisseurs** :

- **En local** (les données ne quittent pas le Mac) : Ollama (par défaut `http://127.0.0.1:11434`) ou LM Studio.
- **Dans le cloud** : OpenAI, Anthropic, Mistral, Gemini, Groq, OpenRouter ou DeepSeek, avec votre clé d'API.

La liste des modèles disponibles est découverte automatiquement. Une option permet d'utiliser le modèle pour améliorer l'OCR.

:::note
Sans modèle connecté, l'agent fonctionne en **mode autonome local** : les actions rapides et les contrôles restent disponibles, sans LLM externe.
:::

## Agent IA ou Connecteur IA ?

L'Agent IA est **dans** ZLCompta. Le [Connecteur IA (MCP)](../connecteur-mcp/) fait l'inverse : il ouvre vos dossiers à un assistant **externe** (Claude, ChatGPT…).
