---
name: zlcompta-liasse
description: Relire la liasse fiscale d'un dossier ZLCompta avant dépôt : contrôles DGFiP, passage du résultat comptable au résultat fiscal, réintégrations, impôt, concordance avec la comptabilité. À utiliser pour « contrôle la liasse », « prépare la 2065 », « calcule le résultat fiscal ».
---

# Liasse fiscale

Objectif : une liasse qui se justifie case par case, avec un passage du résultat comptable au résultat fiscal que l'on peut refaire à la main.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `fiche_dossier`, `liasse_fiscale`, `detail_case_liasse`, `balance_generale`, `grand_livre`, `etats_financiers`,
`enregistrer_retraitements_fiscaux`, `saisir_ecriture`, `verifier_piste_audit`. Droit de la clé : **saisie** (lecture pour une simple relecture). Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Vérifier que la comptabilité est prête

`lister_dossiers`, `fiche_dossier` (régime, IS ou IR), puis `liasse_fiscale(company_id, fiscal_year_id)`. Commence par `points_a_regler` : brouillards, compte d'attente, amortissements non passés. Une liasse
préparée avant ces travaux est provisoire, dis-le en tête de réponse.

`edition_formulaires` donne l'édition des imprimés officiels. `EDITION_FORMULAIRES` : l'édition de l'exercice n'est pas disponible, la liasse est provisoire. `ANCIENNES_SURCHARGES` : corrections manuelles qui ne
sont plus appliquées, à ressaisir ou à retirer par le cabinet.

## 2. Lire les contrôles

`bloquants_en_echec` empêche le dépôt. Pour chaque case douteuse : `detail_case_liasse(company_id, fiscal_year_id, formulaire, case)`, qui donne les comptes et la formule. La correction se fait dans la
comptabilité, pas dans la case. Toute `surcharges` doit avoir un motif.

`liasse_fiscale(company_id, fiscal_year_id, formulaire="2058-A-SD")` rend les cases d'un formulaire (2033-B-SD au réel simplifié). Compare le bilan et le résultat avec `etats_financiers`.

## 3. Chercher les retraitements

`grand_livre` des comptes à risque, ligne par ligne :

| À réintégrer | Où chercher |
|---|---|
| amendes et pénalités d'assiette ou de recouvrement | 658, 671 |
| dons ouvrant droit à réduction d'impôt | 623, 658 |
| part non déductible des véhicules de tourisme (amortissements, loyers) | 681, 612, 613 |
| taxe sur les véhicules de tourisme (IS) | 635 |
| dépenses personnelles ou somptuaires | 606, 623, 625 |
| charges de l'exercice sans justificatif | 471, pièces manquantes |

L'impôt sur les sociétés (695) est déjà réintégré par ZLCompta : ne l'ajoute pas. À déduire : dividendes de filiales sous régime mère-fille, plus-values à long terme, produits déjà imposés.
Un taux ou un plafond se vérifie dans le BOFiP du millésime, jamais de mémoire.

## 4. Enregistrer, après accord

`enregistrer_retraitements_fiscaux` **remplace** les totaux. Pars donc de `retraitements` : demande ce que contient le montant déjà enregistré, additionne, et montre avant et après. Mets le détail compte par
compte dans `justification`.

Écris le passage en entier : `résultat comptable + IS comptabilisé + réintégrations − déductions − déficits = résultat fiscal`.

Puis l'impôt : si `impot.calcule` diffère de `impot.comptabilise_695`, propose l'écriture (débit 695, crédit 444) avec `saisir_ecriture`. Le résultat fiscal ne doit pas bouger après cette écriture.

## 5. Contrôler et rendre compte

- `liasse_fiscale` : aucun contrôle bloquant, résultat fiscal égal à ton calcul.
- `CREDITS_IMPOT` : la case 320 et la 2069-RCI ne concordent pas. Donne les deux montants et fais trancher.
- Les montants de `autres_formulaires` sont des simulations. La taxe sur les salaires ne concerne pas une entreprise soumise à la TVA sur la totalité de ses recettes.
- `verifier_piste_audit` intacte.

Donne le verdict (prête, prête sous réserve, à reprendre), le tableau de passage, l'impôt et le solde après acomptes, puis ce qui manque.

## Interdits

- Déposer, transmettre ou valider : c'est un acte de l'expert-comptable dans ZLCompta.
- Modifier une case pour faire passer un contrôle.
- Réintégrer un montant supposé : une charge douteuse sans pièce se demande au client.
