---
name: zlcompta-relances
description: Analyser la balance âgée d'un dossier ZLCompta et préparer les relances des clients en retard. À utiliser pour « qui me doit de l'argent ? », « balance âgée », « prépare les relances », « impayés ».
---

# Balance âgée et relances

Objectif : relancer les bons clients, du bon montant. Relancer un client qui a payé coûte plus cher que d'attendre un jour.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `balance_auxiliaire`, `grand_livre`, `rapprochement_bancaire`, `feuille_travail_compte`,
`annoter_compte`. Lecture suffit pour l'analyse, **révision** pour enregistrer une note. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Lire

1. `lister_dossiers`, puis `balance_auxiliaire`. `ref_date` est la date de calcul des retards : la fin d'exercice si elle est passée. Annonce-la, et recalcule le retard
   à aujourd'hui si l'exercice est terminé.
2. Colonnes : `non_echu`, `d0_30`, `d31_60`, `d61_90`, `d90_plus` sont des jours de **retard sur l'échéance**, pas l'âge de la facture. Sans échéance connue, ZLCompta compte
   30 jours après la facture : l'échéance du contrat peut être différente.
3. `grand_livre(compte_prefixe="411", non_lettrees_seulement=true, limite_mouvements=500)` : le détail des factures ouvertes.

## 2. Fiabiliser avant de relancer

- **Règlements non lettrés** : un tiers avec des débits et des crédits ouverts n'est pas analysable. Fais d'abord le lettrage de ce tiers.
- **Règlements en attente** : `rapprochement_bancaire`, opérations positives non rapprochées au même montant qu'une facture ouverte. Suspends la relance. Regarde aussi les
  entrées du 471.
- **Solde créditeur** : avoir, acompte ou trop-perçu, à traiter, pas à relancer.
- **Même client sous deux codes** (libellé identique) : regroupe pour la relance et signale-le.
- Exercice suivant ouvert : vérifie que la facture n'y a pas été payée.

## 3. Classer

| Retard | Action proposée |
|---|---|
| non échu | rien |
| 1 à 30 jours | rappel courtois |
| 31 à 60 jours | relance ferme, avec pénalités mentionnées |
| 61 à 90 jours | appel, puis mise en demeure |
| plus de 90 jours | mise en demeure ; avis de l'expert-comptable sur le reclassement en 416 et la dépréciation 491 |

Trie par montant en retard. Donne aussi la part du premier client dans le total.

## 4. Rédiger

Un message par client : numéro, date, échéance et montant de chaque facture, total, coordonnées de paiement à compléter par l'utilisateur. Entre professionnels, le retard ouvre droit
à des pénalités et à une indemnité forfaitaire de 40 € par facture (Code de commerce, art. L441-10 et D441-5). Ne les réclame pas à un particulier.

N'envoie rien et ne passe aucune écriture de dépréciation : tu prépares, l'utilisateur décide. Il peut demander de garder la trace avec `annoter_compte(mode_note="ajouter")` sur le
411 et le code tiers.

## 5. Contrôler

Somme des soldes clients de `balance_auxiliaire` = solde du 411 dans `grand_livre`. Pour chaque client relancé, le total du message = ses factures ouvertes. Un écart se dit, il ne se
cache pas.
