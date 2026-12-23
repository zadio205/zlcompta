---
name: zlcompta-immobilisations
description: Tenir les immobilisations d'un dossier ZLCompta : biens sans fiche, charges à immobiliser, dotations aux amortissements, rapprochement du fichier et de la comptabilité. À utiliser pour « passe les amortissements », « contrôle les immos », « crée la fiche de ce bien ».
---

# Immobilisations et amortissements

Objectif : un fichier des immobilisations égal à la comptabilité, compte par compte, et des dotations passées une seule fois.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `immobilisations`, `grand_livre`, `balance_generale`, `plan_comptable`, `detail_ecriture`, `lister_pieces`,
`creer_immobilisation`, `comptabiliser_dotations`, `saisir_ecriture`, `verifier_piste_audit`. Droit de la clé : **saisie** (lecture pour un simple contrôle). Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Cadrer

`lister_dossiers` : exercice et état. Un exercice clôturé se lit, il ne se modifie pas. Puis `immobilisations(company_id, fiscal_year_id)` : biens, rapprochement, sorties, dotations à passer.

## 2. Expliquer chaque écart du rapprochement

| Écart | Cause à chercher | Suite |
|---|---|---|
| Brut 20/21 : comptabilité > fichier | acquisition sans fiche : `grand_livre(compte_prefixe="218")`, mouvement du montant de l'écart | créer la fiche |
| Brut : fichier > comptabilité | fiche en double, bien vendu, facture passée en charge | montrer, corriger dans ZLCompta |
| 28 et 681 : fichier > comptabilité, du montant de la dotation | dotations pas encore passées | étape 4 |
| 28 : autre montant | cumul repris différent, durée ou date modifiée | comparer l'à-nouveau et la fiche, ne pas passer de complément sans explication |
| 145 | à-nouveau absent ou reprise non passée | vérifier l'à-nouveau avant toute reprise |

Cherche aussi les **charges à immobiliser** : `grand_livre` des 606, 615 et 618. Le petit matériel, le mobilier de bureau et les logiciels peuvent rester en charge jusqu'à 500 € HT par
unité (BOI-BIC-CHG-20-30-10). Au-delà, propose le reclassement. Une réparation qui n'allonge pas la durée de vie du bien reste en charge.

## 3. Créer les fiches manquantes, après accord

Lis la facture (`detail_ecriture`, `lister_pieces`). La date est celle de la **mise en service**, la valeur est le HT (TTC si la TVA n'est pas récupérable). La durée est celle de
l'usage prévu : propose-la d'après les biens semblables du dossier et fais-la confirmer. Puis `creer_immobilisation(company_id, nom, compte, date_mise_en_service, valeur_ht, duree_annees)`.

Une charge à immobiliser se reclasse d'abord avec `saisir_ecriture` (débit 2xx, crédit du compte de charge, `simulation=true` avant).

## 4. Passer les dotations

1. `comptabiliser_dotations(company_id, fiscal_year_id, simulation=true)` : montre les lignes et refais au moins un calcul à la main (linéaire : valeur ÷ durée, prorata en jours sur 360).
2. Un `blocage` sur le 145 signale une reprise sans provision au bilan. Explique-le, puis passe les dotations économiques seules avec `avec_derogatoire=false` si l'utilisateur est d'accord.
3. Après accord, le même appel sans simulation. L'écriture est en brouillard, au dernier jour de l'exercice.

## 5. Contrôler et rendre compte

- `immobilisations` : `dotations_a_passer` à zéro, chaque ligne du rapprochement à `OK` ou expliquée.
- Un second `comptabiliser_dotations` ne crée rien.
- `verifier_piste_audit` intacte.

Donne le total des dotations, les fiches créées avec leur durée, les écarts qui restent et leur cause.

## Interdits

- Forcer un écart avec une écriture de complément sans en connaître la cause.
- Choisir seul une durée, ou un mode dégressif ou dérogatoire.
- Sortir un bien d'ici : la cession ou la mise au rebut se fait dans l'écran Immobilisations. Donne la date, le prix HT et la valeur nette pour la préparer.
