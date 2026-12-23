---
name: zlcompta-emprunts
description: Contrôler les emprunts d'un dossier ZLCompta : capital restant dû et compte 164, échéances oubliées, partage capital et intérêts, intérêts courus à la clôture. À utiliser pour « contrôle les emprunts », « passe les ICNE », « justifie le 164 ».
---

# Emprunts

Objectif : un compte 164 égal au tableau d'amortissement, des intérêts justes, et les intérêts courus passés une fois.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `emprunts`, `grand_livre`, `balance_generale`, `detail_ecriture`, `comptabiliser_echeances_emprunt`,
`comptabiliser_icne`, `saisir_ecriture`, `annoter_compte`, `verifier_piste_audit`. Droit de la clé : **saisie** (lecture pour un simple contrôle). Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Cadrer

`lister_dossiers`, puis `emprunts(company_id, fiscal_year_id)`. Regarde `schedule_source` : `IMPORTED` vient du tableau de la banque, `CALCULATED` est recalculé par ZLCompta et peut différer
de quelques euros. Dans ce second cas, demande le tableau de la banque, à importer dans l'écran Emprunts, avant de corriger quoi que ce soit.

Un solde en 164 sans contrat, ou un contrat sans solde, est la première anomalie à signaler.

## 2. Voir ce qui est vraiment comptabilisé

`booked` ne reconnaît que les échéances passées par ZLCompta. Lis donc toujours `grand_livre(compte_prefixe="164")`, puis les 661 et 616 : une échéance peut venir de la banque, d'un FEC
importé ou d'une seule écriture annuelle.

Pour chaque emprunt, compare :

| Contrôle | Attendu |
|---|---|
| solde du 164 | `crd_fin_exercice` (la somme `crd_total_sur_compte` si plusieurs emprunts partagent le compte) |
| débits du 164 sur l'exercice | `capital_amorti_exercice` |
| total prélevé (164 + 661 + 616) | somme des `total_payment` de l'exercice |
| intérêts en 661 | `interets_exercice` + intérêts courus de fin − extourne de ceux de début |

Si le total prélevé ne colle pas, le tableau n'est pas le bon : arrête la régularisation et demande celui de la banque. Un simple transfert entre 164 et 661 cacherait l'erreur.

Cas fréquents : prélèvement entier passé en 164 (intérêts oubliés), entier passé en 661 (capital oublié), assurance noyée dans les intérêts, différé de remboursement.

## 3. Régulariser, après accord

1. **Échéance absente du grand livre** : `comptabiliser_echeances_emprunt(company_id, fiscal_year_id, emprunt_id, numeros, simulation=true)`, puis sans simulation. Jamais si le prélèvement est déjà
   en banque : ce serait un doublon.
2. **Mauvais partage** : `saisir_ecriture` au journal `OD`, entre 164, 661 et 616, avec le calcul dans le libellé.
3. **Intérêts courus** : `comptabiliser_icne(company_id, fiscal_year_id, emprunt_id)`. Refais le calcul : intérêts de la prochaine échéance × jours courus ÷ jours de la période. Si `icne_ecriture` est
   rempli, ils sont déjà passés.
4. **Extourne** au premier jour de l'exercice suivant avec `saisir_ecriture`, `piece_ref` `EXT-ICNE-…`. Si cet exercice n'existe pas encore, note l'extourne à passer.

## 4. Contrôler et rendre compte

- `emprunts` : écart du 164 à zéro, ou expliqué au centime.
- `repartition_capital_restant` : sa somme égale le capital restant dû. Donne-la pour l'annexe (moins d'un an, un à cinq ans, plus de cinq ans).
- `verifier_piste_audit` intacte.

Donne par emprunt : capital restant dû, intérêts, intérêts courus, écritures passées, écarts qui restent et document à demander à la banque.

## Interdits

- Ajuster le 164 sur un tableau recalculé sans le tableau de la banque.
- Passer une échéance sans avoir lu le grand livre du 164.
