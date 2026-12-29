---
name: zlcompta-preparation-liasse
description: Préparer la liasse fiscale et l'annexe d'un dossier ZLCompta : travaux préalables, retraitements, impôt, annexe, jusqu'à un dossier prêt à relire par l'expert-comptable. À utiliser pour « prépare la liasse », « prépare la liasse fiscale et l'annexe », « prépare la 2065 ou la 2031 ». Pour relire une liasse déjà prête, utiliser zlcompta-liasse.
---

# Préparer la liasse et l'annexe

Objectif : une liasse et une annexe complètes, dont chaque ajustement est justifié et accepté. ZLCompta remplit les cases depuis la comptabilité : préparer, c'est donc compléter la comptabilité et les
retraitements, jamais écrire dans une case.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `fiche_dossier`, `liasse_fiscale`, `detail_case_liasse`, `annexe_comptable`, `balance_generale`, `grand_livre`, `immobilisations`, `emprunts`,
`credits_bails`, `enregistrer_retraitements_fiscaux`, `saisir_ecriture`, `verifier_piste_audit`. Droit de la clé : **saisie**. Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. État des lieux, sans rien écrire

1. `fiche_dossier` : régime, IS ou impôt sur le revenu. Exercice clôturé : rien ne peut être enregistré, passe à une relecture avec `zlcompta-liasse`.
2. `liasse_fiscale(company_id, fiscal_year_id)` et `annexe_comptable(company_id, fiscal_year_id)`.
3. `immobilisations` : dotations à passer. `emprunts` : écart avec le 164, intérêts courus. `credits_bails` : écart avec le 612.

Donne la liste de ce qui manque, avec le skill qui le règle (suspens 471, immobilisations, emprunts, crédit-bail, inventaire), et demande par quoi commencer. Si l'utilisateur veut avancer quand même, continue et
écris « provisoire » en tête.

## 2. Retraitements

Cherche-les dans `grand_livre`, ligne par ligne : amendes (658, 671), dons (623, 658), véhicules de tourisme (681, 612, 613, 635), dépenses personnelles (606, 623, 625), charges sans pièce. Présente un tableau :
compte, date, montant, sens, motif. Un taux ou un plafond se vérifie dans le BOFiP du millésime.

Après accord, `enregistrer_retraitements_fiscaux`. Il **remplace** les totaux : ajoute à ce que `retraitements` contient déjà, montre avant et après, et mets le détail dans `justification`. L'IS du 695 et la
rémunération de l'exploitant (644) sont déjà réintégrés : ne les ajoute pas.

## 3. Impôt

À l'IS, si `impot.calcule` diffère de `impot.comptabilise_695`, propose l'écriture (débit 695, crédit 444) avec `saisir_ecriture(simulation=true)`, puis enregistre-la après accord. Le résultat fiscal ne doit pas bouger.

## 4. Annexe

`obligatoire: false` : micro-entreprise dispensée d'annexe. Dis-le et demande si le cabinet en veut une. `null` : la taille n'est pas déterminée.

Chaque point de `points_a_regler` se règle à la source :

| Point | Ce qu'il faut faire |
|---|---|
| `EFFECTIF` | demander l'effectif moyen, puis `enregistrer_retraitements_fiscaux(effectif_moyen=…)` avec sa source |
| `ECHEANCES_A_PRECISER` | importer le tableau de la banque ou corriger le 164 ; demander l'échéance des comptes courants d'associés |
| `CREDIT_BAIL_SANS_CONTRAT` | créer le contrat dans ZLCompta |
| `DOTATIONS_NON_CONCORDANTES` | passer les dotations manquantes ou corriger les à-nouveaux des comptes 28 (skill immobilisations) |
| `ASSOCIES` | compléter la fiche du dossier |
| `SORTIES_D_IMMOBILISATIONS` | donner acquisitions et sorties séparément au cabinet |
| `AMORTISSEMENT_NON_LINEAIRE`, `CAPITAL_NON_LIBERE` | la phrase imprimée est fausse pour ce dossier |
| `EXERCICE_PRECEDENT_ABSENT` | demander les comptes de l'exercice précédent |

Puis lis **chaque** phrase de `affirmations_a_confirmer` à l'utilisateur et note sa réponse : événements postérieurs, cautions, retraites, parties liées. ZLCompta les imprime d'office et ne permet pas de les
modifier : si l'une est fausse, l'annexe doit être corrigée hors de ZLCompta avant d'être remise. Dis-le.

## 5. Conclure

Rappelle `liasse_fiscale` et `annexe_comptable` : aucun contrôle bloquant, `controles` sans écart. `verifier_piste_audit` intacte.

```
Liasse et annexe <dossier>, <exercice> : <prêtes à relire | provisoires | pas prêtes>
Édition des formulaires : <…>
Passage : <résultat comptable … résultat fiscal>, impôt <…> €
Enregistré avec votre accord : <retraitements, écritures en brouillard, effectif>
Confirmé par vous : <phrases de l'annexe>
Reste à faire : <point, qui>
```

Les documents se relisent et s'impriment dans ZLCompta, écran « Liasse, Plaquette & EDI ».

## Interdits

- Déposer, transmettre, valider ou clôturer : ce sont des actes de l'expert-comptable.
- Enregistrer quoi que ce soit sans accord, ou supposer un effectif, une échéance ou un retraitement.
- Écrire « rien à signaler » à la place d'une phrase que personne n'a confirmée.
