---
name: zlcompta-fec
description: Contrôler le fichier des écritures comptables (FEC) d'un exercice ZLCompta avant de le remettre : format, équilibre, numérotation, brouillards, pièces, comptes. À utiliser pour « contrôle le FEC », « le FEC est-il conforme », « prépare le FEC pour le contrôle fiscal ».
---

# Contrôle du FEC

Objectif : dire si le FEC peut être remis tel quel, et sinon quoi corriger, dans quel ordre.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `controler_fec`, `rechercher_ecritures`, `detail_ecriture`, `balance_generale`, `verifier_piste_audit`. Droit de la clé : **lecture**.
Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Lancer le contrôle

`lister_dossiers`, puis `controler_fec(company_id, fiscal_year_id)`. ZLCompta produit le fichier au format de l'article A. 47 A-1 du LPF : 18 colonnes, tabulations, nom `SIRENFECAAAAMMJJ`.

`dgfip_compliant=true` veut dire : aucune erreur, aucune rupture de numéros, aucun brouillard. Ce n'est pas un avis de l'administration.

## 2. Classer les constats

| Constat | Gravité | Suite |
|---|---|---|
| `errors` : écriture déséquilibrée, numéro en double, date hors exercice | bloquant | `detail_ecriture`, corriger dans ZLCompta |
| `numbering_gaps` | bloquant tant que ce n'est pas expliqué | retrouver le numéro absent, noter la raison |
| `BROUILLARD` | bloquant pour une remise | valider dans ZLCompta : acte humain et définitif |
| `COMPTE_HORS_PCG` | à corriger | reclasser sur un compte du plan |
| `PIECE_REF_VIDE` | à compléter | donner une référence, ou une valeur conventionnelle décrite dans le descriptif |
| `A_NOUVEAU_TARDIF` | à expliquer | les à-nouveaux sont en principe les premières écritures de l'exercice |
| `LETTRAGE_SANS_DATE` | mineur | relettrer |
| `missing_documents_count` au-dessus de zéro | à corriger | fichiers de la GED absents du disque |

`warnings_by_type` donne pour chaque nature le nombre et dix exemples. Pour la liste entière des brouillards : `rechercher_ecritures(company_id, fiscal_year_id, statut="OUVERTE", limite=500)`.

## 3. Recouper

- Total débit = total crédit dans le rapport.
- `balance_generale` : débits et crédits de même total que le FEC.
- `SIREN` du nom du fichier = celui de `lister_dossiers`. Neuf zéros : SIREN absent de la fiche.
- `verifier_piste_audit` intacte.

## 4. Rendre compte

Commence par le verdict : **remettable**, **remettable après validation des brouillards**, ou **non remettable**. Puis les constats par gravité avec un exemple chacun, et la marche à suivre.
Le fichier, avec ou sans les pièces, se télécharge dans l'écran FEC de ZLCompta. Rappelle qu'un descriptif accompagne le fichier : codes journaux, valeurs conventionnelles, numérotation par journal
(BOI-CF-IOR-60-40-20).

## Interdits

- Écrire ou retoucher un FEC à la main, ou recopier son contenu dans la conversation.
- Conclure « conforme » avec des brouillards ou une rupture non expliquée.
- Proposer de renuméroter ou de supprimer une écriture validée : elle se corrige par une extourne.
