---
name: zlcompta-revision-cycle
description: Réviser un cycle ou un compte d'un dossier ZLCompta et documenter les conclusions. À utiliser pour « révise les achats », « fais la révision du dossier », « contrôle le compte 606 », « feuille de travail ».
---

# Révision par cycle

Objectif : pour chaque compte, un solde justifié ou une question ouverte, et une note qu'un autre réviseur comprend sans refaire le travail.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `dossier_revision`, `feuille_travail_compte`, `grand_livre`, `balance_auxiliaire`, `detail_ecriture`,
`annoter_compte`, `mettre_a_jour_cycle_revision`, `verifier_piste_audit`. Droit de la clé : **révision**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Planifier

`lister_dossiers`, puis `dossier_revision`. Il donne les cycles avec leur guide de questions, les comptes, les soldes N et N-1 et les alertes. Un seul cycle à la fois.
Commence par les comptes en `flux_alert`, puis les plus gros soldes. Demande le seuil de signification ; sans réponse, traite tous les comptes et dis-le.
Sans exercice N-1 comparable (soldes N-1 à zéro partout), la variation ne veut rien dire : dis-le au lieu de la commenter.

## 2. Contrôler chaque compte

`feuille_travail_compte(compte)` : mouvements, note, question et réponse déjà enregistrées. Lis-les avant d'écrire.

| Cycle | Contrôles essentiels |
|---|---|
| Trésorerie | état de rapprochement à zéro, 58 soldé, caisse jamais créditrice |
| Clients et ventes | lettrage, retards de plus de 90 jours, clients créditeurs, ventes de fin d'exercice |
| Fournisseurs et achats | fournisseurs débiteurs, doublons, charge récurrente avec une échéance absente, immobilisation passée en charge |
| État et TVA | cadrage de TVA, impôt et acomptes, dettes soldées sur l'exercice suivant |
| Personnel | 421 et 43 soldés après paiement, charges sociales rapportées au brut, comparées à N-1 |
| Immobilisations | dotation présente si des biens s'amortissent, amortissement jamais supérieur au brut |
| Capitaux | capital conforme aux statuts, résultat N-1 affecté, 455 jamais débiteur pour une personne physique associée |

Pour chaque anomalie : la ligne (date, pièce, montant), le risque, la correction proposée. Un contrôle impossible avec les données disponibles se note « non fait », pas « conforme ».

## 3. Documenter, après accord

- `annoter_compte(note, mode_note="ajouter", statut)` : ce qui a été contrôlé, avec quelle source, le résultat.
  Statut `REVISE` si le solde est justifié, `A_JUSTIFIER` s'il manque un élément, `EN_COURS` si le contrôle n'est pas fini.
- `question_client` et `reponse_client` **remplacent** le texte existant : renvoie l'ancien texte complété.
- `mettre_a_jour_cycle_revision(cycle_id, statut="REVISE", commentaire)` seulement si tous les comptes du cycle sont `REVISE`. Le commentaire remplace le précédent. Les réponses au guide
  se cochent dans ZLCompta.

`VALIDE_EC` est réservé à l'expert-comptable : ne le tente pas.

## 4. Contrôler et rendre compte

Relis `dossier_revision` : statuts et nombre de comptes révisés conformes à ce que tu annonces. Termine par : comptes révisés, comptes à justifier, corrections à passer, questions au client.
