---
name: zlcompta-saisie-factures
description: Saisir en brouillard les factures déposées dans la GED de ZLCompta. À utiliser pour « saisis les factures en attente », « comptabilise ces achats », « traite les pièces à saisir ».
---

# Saisie des factures

Objectif : une écriture juste par facture, en brouillard, sans doublon, avec sa pièce rattachée.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `fiche_dossier`, `lister_pieces`, `rechercher_ecritures`, `plan_comptable`, `lister_journaux`,
`saisir_ecriture`, `rattacher_piece`, `detail_ecriture`, `verifier_piste_audit`. Droit de la clé : **saisie**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Lister le travail

1. `lister_dossiers` : dossier et exercice non clôturé. `fiche_dossier` : régime de TVA (franchise : pas de TVA déductible).
2. `lister_pieces(limite=500)` **sans filtre** : garde les pièces sans `ecriture_id`, statut `A_TRAITER` ou `A_VALIDER`. Filtrer sur `A_TRAITER` seul ferait
   oublier les pièces déjà lues par l'OCR.

## 2. Contrôler chaque facture

L'OCR propose, il ne prouve rien. Si le PDF est disponible, lis-le.

- **Sens** : le dossier est l'acheteur (achat, journal `AC`) ou l'émetteur (vente, journal `VE`). Compare les noms et le SIREN.
- **Calcul** : HT + TVA = TTC au centime, TVA = HT × taux. Taux métropole : 20, 10, 5,5, 2,1 ; Guadeloupe, Martinique, Réunion : 8,5 et 2,1.
  Plusieurs taux : une ligne de charge et une ligne de TVA par taux.
- **Date** dans l'exercice. Sinon, exercice précédent ou suivant : demande.
- **Doublon** : `rechercher_ecritures(texte=<numéro de facture>)`, puis `rechercher_ecritures(montant_min=TTC, montant_max=TTC)`. Même numéro ou même tiers,
  même montant et date proche : ne saisis pas. Si l'écriture existe sans pièce, propose de rattacher la pièce.
- Donnée illisible ou incohérente : mets la facture de côté avec la raison. N'invente ni numéro, ni date, ni montant.

## 3. Choisir les comptes

1. **Précédent** : `rechercher_ecritures(texte=<fournisseur>)` donne le compte de charge et le code tiers déjà utilisés. Reprends le code tiers à l'identique.
2. Sinon `plan_comptable(recherche=...)`, et marque le choix « à confirmer ». Nouveau tiers : code sur le modèle des codes existants.
3. Immobilisation (classe 2) et non charge si le bien sert plusieurs exercices ; tolérance fiscale à 500 € HT par bien. Au-delà, demande.
4. TVA non déductible : transport de personnes, hébergement des dirigeants et salariés, véhicules de tourisme et leur entretien. Passe la charge en TTC.
5. Autoliquidation (fournisseur étranger, sous-traitance BTP) : ne saisis pas en achat simple, soumets le cas.

Achat : débit charge HT, débit `445660` (ou `445620` pour une immobilisation), crédit `401000` TTC (ou `404000`) avec `comp_aux_num`.
Vente : débit `411000` TTC avec `comp_aux_num`, crédit 70x HT, crédit `445710`. Avoir : écriture inverse, jamais de montant négatif.

## 4. Simuler, valider, saisir

1. `saisir_ecriture(simulation=true)` pour chaque facture, avec `piece_ref` = numéro de facture.
2. Montre un tableau : fournisseur, numéro, date, HT, TVA, TTC, compte, raison du choix. Demande un accord global et une réponse pour chaque « à confirmer ».
3. `saisir_ecriture(simulation=false)`, puis `rattacher_piece(piece_id, ecriture_id)` aussitôt. Outil absent (ancienne version) : note la pièce à rattacher dans
   l'écran GED, car une pièce non rattachée réapparaît au passage suivant.

Saisie refusée : cite le message et passe à la suivante. Ne change pas une date ou un montant pour que l'écriture passe.

## 5. Contrôler et rendre compte

- `lister_pieces` : les pièces saisies ont leur `ecriture_id`. Pièces de départ = saisies + mises de côté.
- Somme des TTC saisis = somme des factures. `verifier_piste_audit` : chaîne intègre.
- Annonce les écritures en brouillard à valider dans ZLCompta, et la liste des pièces mises de côté avec leur raison.
