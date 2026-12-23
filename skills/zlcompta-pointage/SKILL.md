---
name: zlcompta-pointage
description: Pointer le compte banque (512) d'un dossier ZLCompta avec le relevé et justifier l'écart. À utiliser pour « pointe la banque », « fais le rapprochement bancaire », « état de rapprochement » ou « pourquoi la banque ne tombe pas juste ».
---

# Pointage bancaire dans ZLCompta

Objectif : cocher chaque ligne du 512 qui figure au relevé, puis **prouver** que les lignes restantes expliquent l'écart entre
le solde comptable et le solde du relevé. Un pointage sans état de rapprochement à zéro n'est pas terminé.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `rapprochement_bancaire`, `grand_livre`, `detail_ecriture`,
`pointer_lignes`, `rapprocher_operation_bancaire`, `verifier_piste_audit`, `annoter_compte`. Pointer demande une clé avec le droit
**révision** ; comptabiliser une opération manquante demande le droit **saisie**.
Si le connecteur est absent, dis-le et arrête-toi : ne travaille pas de mémoire.

## 1. Cadrer

1. `lister_dossiers` : `company_id`, `fiscal_year_id`, exercice non clôturé. En cas de doute sur le dossier, demande.
2. Il faut trois informations : le **compte de banque** (`512000`…), la **date d'arrêté** et le **solde du relevé à cette date**.
   Le solde se lit sur le relevé. Demande-le s'il manque. N'utilise pas `solde_releve_bancaire` ni `ecart_rapprochement` de ZLCompta :
   c'est le solde de la dernière synchronisation, à une autre date, ou le solde comptable lui-même si aucune banque n'est connectée.

## 2. Lire les deux côtés

- **Relevé** : le fichier fourni par l'utilisateur, sinon les opérations importées dans ZLCompta :
  `rapprochement_bancaire(seulement_non_rapprochees=false, limite=500)`. Cette liste couvre toutes les années et toutes les banques :
  garde celles du compte (`compte_banque`, s'il est renvoyé) et antérieures ou égales à la date d'arrêté. Ignore celles qui sont `en_cours`.
  Aucune opération et aucun fichier : demande le relevé.
- **Comptabilité** : `grand_livre(compte_prefixe=<compte de banque choisi, ex. "512100">, limite_mouvements=500)` pour le solde à la date d'arrêté, puis le même appel avec
  `non_pointees_seulement=true` pour les lignes à pointer. `tronque: true` : annonce que l'analyse est partielle et ne conclus pas.

Sens : une **entrée** d'argent est positive au relevé et au **débit** du 512 ; une sortie est négative et au **crédit**.
Attention, un relevé papier présente les colonnes à l'inverse.

## 3. Rapprocher ligne à ligne

Compare le relevé à **toutes** les lignes du 512, y compris celles déjà pointées : une ligne présente dans le premier appel et absente du
second est déjà pointée. Associe d'abord les opérations à ces lignes déjà pointées, sinon elles passeraient à tort pour des
opérations oubliées et seraient comptabilisées une deuxième fois. Une ligne pointée sans opération au relevé est une anomalie à signaler.

Une ligne comptable correspond à une seule opération, et inversement. Dans l'ordre :

1. **Lien direct** : l'opération a un `ecriture_id`. La ligne à pointer est celle du 512 de cette écriture (`entry_id` dans le grand livre).
2. **Certain** : même montant au centime, même sens, une seule candidate de chaque côté, et date comptable entre 10 jours avant et 5 jours après
   la banque (jusqu'à 60 jours avant pour un chèque émis).
3. **À confirmer** : plusieurs candidates du même montant. Départage par le libellé ou la référence ; sinon pose la question.
4. **Remise groupée** : plusieurs lignes comptables dont la somme égale une opération (remise de chèques, carte). À confirmer.
5. **Montants proches** (chiffres inversés, écart divisible par 9) : ne pointe pas, signale une erreur de saisie probable.

L'à-nouveau (journal `AN`) se pointe si son montant est égal au solde d'ouverture du relevé.

## 4. État de rapprochement

Calcule en centimes, avec un outil de calcul si tu en as un :

```
  Solde comptable du 512 à la date d'arrêté
− lignes comptables non pointées (débits − crédits)       → en comptabilité, pas encore en banque
+ opérations du relevé sans ligne comptable (signées)     → en banque, pas en comptabilité
= Solde théorique du relevé
  Écart = solde réel du relevé − solde théorique          → doit être 0,00
```

Les cas « à confirmer » et « montants proches » comptent comme non pointés, des deux côtés, tant qu'ils ne sont pas tranchés.
Écart différent de zéro : cherche un relevé incomplet, une page manquante, un solde d'ouverture faux, une opération en double ou un sens inversé.
Donne l'écart tel quel, ne l'arrange jamais.

## 5. Demander l'accord, puis pointer

Montre l'état de rapprochement, le nombre de lignes à pointer et les cas à trancher. Après accord (ou s'il a déjà été donné pour les
lignes certaines), appelle `pointer_lignes(company_id, ligne_ids)` avec **tous** les identifiants en une fois, 500 au maximum.

## 6. Opérations absentes de la comptabilité

Frais, agios, prélèvements oubliés : propose le compte (627 frais bancaires, 661 intérêts, 401/411 règlement de tiers, 471 si inconnu).

`rapprocher_operation_bancaire` **crée une nouvelle écriture** en brouillard. Utilise-le seulement si :

- aucune ligne du 512 ne correspond à l'opération, sinon l'opération serait comptabilisée deux fois ;
- l'utilisateur a validé le compte de contrepartie. Passe toujours `compte_contrepartie` : le compte suggéré se déduit du libellé et se trompe ;
- l'opération ne porte pas de TVA à ventiler. Sinon, il faut passer par une saisie complète.

Pointe ensuite la ligne 512 créée (`detail_ecriture` donne son `ligne_id`) et refais le calcul de l'étape 4.

## 7. Contrôler, toujours

1. `grand_livre(non_pointees_seulement=true)` : les lignes restantes sont exactement celles annoncées.
2. Refais l'état de rapprochement à partir de cette relecture. L'écart doit être le même qu'à l'étape 4.
3. `verifier_piste_audit` : chaîne intègre et événement `MCP_POINTAGE` présent.

Erreur de pointage : `pointer_lignes(ligne_ids, pointe=false)`.

## 8. Rendre compte

```
Pointage <compte> au <date> — <dossier>
Pointé : <n> lignes sur <n>
Solde comptable <…> € | Solde du relevé <…> € | Écart après rapprochement <…> €
En comptabilité, pas en banque : <date, libellé, montant>
En banque, pas en comptabilité : <date, libellé, montant, compte proposé>
À trancher : <cas>
```

Un écart nul justifie le solde. Un écart non nul se dit en première ligne. Propose d'enregistrer ce compte rendu avec `annoter_compte`.

## Interdits

- Pointer une ligne absente du relevé, ou « tout pointer » pour faire disparaître l'alerte.
- Conclure sans le solde du relevé.
- Comptabiliser une opération déjà présente dans le 512.
