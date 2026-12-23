---
title: "Agent IA multi-modules"
description: "Le copilote comptable et fiscal intégré : questions, actions et configuration du modèle."
updatedIn: v0.0.1
sidebar:
  order: 1
---

Le bouton **Agent IA** de la barre du haut ouvre un copilote qui lit et agit sur tous les modules : bilan, SIG, balance, grand livre, anomalies, TVA, banque, GED/OCR, liasse fiscale, lettrage automatique, OD de révision et saisie d'écritures.

## Actions rapides

Les seize missions ci-dessous, saisie en lot de la GED, révision complète, points en suspens et email au client, pré-contrôle du bilan et de la liasse, audit des anomalies, cadrage TVA et CA3.

## Les seize missions

Écrivez la demande, ou utilisez les boutons.

| Mission | Exemple de demande | Ce que vous pouvez valider |
|---|---|---|
| Lettrage | « Lettre les clients » | Les lettrages |
| Pointage | « Pointe la banque » | Les lignes pointées |
| Suspens 471 | « Vide le 471 » | L'imputation de chaque ligne, les questions au client |
| Pièces manquantes | « Quelles pièces manquent ? » | Le rattachement d'une pièce de la GED, la demande au client |
| Saisie des factures | « Saisis les factures en attente » | Les écritures d'achat et de vente |
| Relances | « Qui me doit de l'argent ? » | La trace de la relance |
| Révision | « Révise les achats » | La note et le statut de chaque compte |
| Inventaire | « Passe les CCA » | La régularisation et son extourne |
| Immobilisations | « Passe les amortissements » | Les dotations et les fiches des biens |
| Emprunts | « Contrôle les emprunts » | Les échéances oubliées, leur ventilation, les intérêts courus |
| Crédit-bail | « Contrôle le crédit-bail » | Les loyers oubliés |
| Point commercial (CRM) | « Qui dois-je relancer ? » | Les tâches |
| Liasse | « Contrôle la liasse » | L'écriture d'impôt |
| TVA | « Contrôle la TVA de mars » | Rien : lecture seule |
| Clôture | « Le dossier est-il prêt à clôturer ? » | Rien : lecture seule |
| FEC | « Contrôle le FEC » | Rien : lecture seule |

1. **ZLCompta calcule** et classe les cas : *certains*, *à confirmer*, *à vérifier*. Le modèle d'IA ne calcule rien.
2. **Le modèle connecté explique** le résultat. Si son texte contient un nombre absent du calcul, annonce que c'est déjà fait ou contredit la conclusion, ZLCompta affiche son propre résumé à la place.
3. **Vous validez.** Les cas certains sont cochés d'avance, les cas à confirmer jamais. L'écriture exacte est affichée avant votre clic. Si le dossier a changé entre-temps, le cas est refusé et il faut relancer la mission.

Les écritures restent en **brouillard** : vous les relisez puis les validez dans la saisie. Les messages au client sont à copier, rien n'est envoyé. Chaque validation est inscrite dans la piste d'audit.

Pour le pointage, importez d'abord le relevé dans le module **Banque**, puis donnez la date et le solde qui figurent sur le relevé. Les opérations absentes de la comptabilité sont listées, mais ne sont pas saisies.

Ces missions fonctionnent aussi sans modèle connecté. Un exercice clôturé n'est jamais modifié. Aucune mission ne dépose de déclaration, ne clôture un exercice et ne pose le visa de l'expert-comptable.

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
