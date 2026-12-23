---
name: zlcompta-pieces-manquantes
description: Lister les écritures sans justificatif d'un dossier ZLCompta et préparer la demande au client. À utiliser pour « quelles pièces manquent ? », « relance le client pour ses factures », « justificatifs manquants ».
---

# Pièces manquantes

Objectif : une liste courte et exacte de ce que le client doit envoyer, sans lui demander ce qu'on a déjà.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `grand_livre`, `lister_pieces`, `rechercher_ecritures`, `rattacher_piece`,
`feuille_travail_compte`, `annoter_compte`. Lecture suffit pour l'analyse ; **saisie** pour rattacher, **révision** pour enregistrer la question. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Lister les écritures sans pièce

1. `lister_dossiers` : dossier et exercice.
2. `grand_livre(compte_prefixe="6", limite_mouvements=500)`, puis `"2"`. Retiens les mouvements où `ged_doc_id` est vide.
   Si `tronque: true`, recommence par racine plus fine (`60`, `61`, `62`…) jusqu'à tout lire.
3. Regroupe par `entry_id` : une facture à trois lignes compte pour une pièce.
4. Écarte ce qui n'a pas de facture : à-nouveaux (`AN`), dotations (68), variations de stocks (603), écritures d'inventaire et extournes. La paie
   (64), les impôts (63), les intérêts (661) et les frais bancaires (627) demandent un autre justificatif : bulletin ou DSN, avis, échéancier, relevé. Mets-les dans une liste à part.

## 2. Chercher avant de demander

`lister_pieces(limite=500)` : une pièce sans `ecriture_id` peut déjà être la bonne. Compare le montant TTC (`ocr.amount_ttc`) au crédit du 401 de l'écriture,
puis le fournisseur, le numéro et la date.

- Les quatre concordent, ou montant + numéro : propose `rattacher_piece`, à lancer après accord. Outil absent : demande de le faire dans l'écran GED.
- Montant seul : à confirmer.
- `piece_ref` identique sur deux écritures : doublon possible, signale-le au lieu de demander deux factures.

## 3. Classer

Trie par montant décroissant. En tête : TVA déduite sans facture (ligne 4456 dans l'écriture, voir `rechercher_ecritures`), car la déduction est remise en cause
sans facture ; puis immobilisations ; puis le reste. Donne le total TTC et la TVA en jeu.

## 4. Préparer la demande

Un message prêt à envoyer, sans jargon ni numéro de compte :

```
Bonjour,
Pour finaliser votre comptabilité <exercice>, il nous manque <n> justificatifs :
- <date> — <fournisseur> — <montant TTC> € — réf. <référence si connue>
Une photo lisible ou le PDF suffit. Merci de nous répondre avant le <date>.
```

Ne l'envoie pas : c'est l'utilisateur qui décide. Pour garder la trace dans ZLCompta, propose `annoter_compte(question_client=...)`. Cet appel **remplace** la
question existante : lis-la d'abord avec `feuille_travail_compte` et complète-la.

## 5. Contrôler

Écritures examinées = avec pièce + sans pièce + écartées. Donne ces trois nombres. S'ils ne s'additionnent pas, recommence.

## Interdits

- Dire qu'il ne manque rien si la lecture est tronquée.
- Rattacher une pièce sur le seul montant.
