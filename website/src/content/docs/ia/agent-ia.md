---
title: "Agent IA multi-modules"
description: "Le copilote comptable et fiscal intégré : questions, actions et configuration du modèle."
updatedIn: v0.0.1
sidebar:
  order: 1
---

Le bouton **Agent IA** de la barre du haut ouvre un copilote qui lit et agit sur tous les modules : bilan, SIG, balance, grand livre, anomalies, TVA, banque, GED/OCR, liasse fiscale, lettrage automatique, OD de révision et saisie d'écritures.

## Actions rapides

Lettrage clients et fournisseurs, pointage de la banque, saisie en lot de la GED, révision complète, points en suspens et email au client, pré-contrôle du bilan et de la liasse, audit des anomalies, cadrage TVA et CA3.

## Missions : lettrage et pointage

Demandez « Lettre les clients » ou « Pointe la banque », ou utilisez les boutons.

1. **ZLCompta calcule** et classe les cas : *certains*, *à confirmer*, *à vérifier*. Le modèle d'IA ne calcule rien.
2. **Le modèle connecté explique** le résultat. Si son texte contient un nombre absent du calcul, ou annonce que c'est déjà fait, ZLCompta affiche son propre résumé à la place.
3. **Vous validez.** Les cas certains sont cochés d'avance, les cas à confirmer jamais. Rien n'est enregistré avant votre clic, et la validation est inscrite dans la piste d'audit.

Pour le pointage, importez d'abord le relevé dans le module **Banque**, puis donnez la date et le solde qui figurent sur le relevé. ZLCompta affiche l'état de rapprochement et l'écart exact. Les opérations absentes de la comptabilité sont listées, mais ne sont pas saisies.

Ces missions fonctionnent aussi sans modèle connecté. Un exercice clôturé n'est jamais modifié.

## Choisir le modèle

Onglet **Fournisseurs** :

- **En local** (les données ne quittent pas le Mac) : Ollama (par défaut `http://127.0.0.1:11434`) ou LM Studio.
- **Dans le cloud** : OpenAI, Anthropic, Mistral, Gemini, Groq, OpenRouter ou DeepSeek, avec votre clé d'API.

:::caution
Avec un service en ligne, vos questions et les données consultées par l'assistant (montants, noms de tiers, texte des factures si l'OCR assisté est activé) quittent votre poste. ZLCompta n'envoie rien tant que vous n'avez pas coché votre accord pour ce service, et le redemande si vous en changez. Vérifiez votre lettre de mission et le contrat du fournisseur.
:::

La liste des modèles disponibles est découverte automatiquement. Une option permet d'utiliser le modèle pour améliorer l'OCR.

:::note
Sans modèle connecté, l'agent fonctionne en **mode autonome local** : les actions rapides et les contrôles restent disponibles, sans LLM externe.
:::

## Agent IA ou Connecteur IA ?

L'Agent IA est **dans** ZLCompta. Le [Connecteur IA (MCP)](../connecteur-mcp/) fait l'inverse : il ouvre vos dossiers à un assistant **externe** (Claude, ChatGPT…).
