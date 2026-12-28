---
name: zlcompta-import-paie
description: Adapter et importer dans ZLCompta un fichier TXT ou CSV d'écritures de paie de tout logiciel (Silae, PayFit, Fulll, ACD…), même si des colonnes manquent ou sont en trop. À utiliser pour « importe cette paie », « adapte ce fichier de paie », « le fichier de paie n'est pas reconnu ».
---

# Importer une paie en TXT ou CSV

Objectif : les écritures du mois en brouillard, équilibrées, égales au livre de paie, sans information inventée.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `analyser_fichier_import`, `importer_fichier`, `plan_comptable`, `lister_journaux`, `detail_ecriture`, `verifier_piste_audit`.
Droit de la clé : **saisie** (lecture pour l'analyse seule). Si le connecteur est absent, dis-le et arrête-toi.

## 1. Analyser

1. `lister_dossiers` : dossier et exercice ouvert qui contient la date de la paie.
2. Lis le fichier en entier et transmets son texte **tel quel** : `analyser_fichier_import(company_id, type_fichier="PAIE", contenu, fiscal_year_id)`. Ne corrige rien dans le texte, ne retire pas de ligne : tout se règle par `reglages`.

## 2. Adapter

| Ce que dit l'analyse | Réglage |
|---|---|
| Colonnes non reconnues, ou fausses | `colonnes` : rôle et rang à partir de 0, lus dans `apercu_brut`. Redonne toutes les colonnes, pas seulement la fautive, avec `ligne_titres` (-1 sans titres) |
| Texte à largeur fixe mal découpé | `positions` : premier caractère de chaque colonne, à partir de 1 |
| Montants cent fois trop grands | `centimes` |
| Compte du fichier différent du dossier | `comptes`, après `plan_comptable` |
| Compte absent du plan | `creer_comptes`, avec l'accord de l'utilisateur |
| Détail par salarié | propose `une_ligne_par_compte` : les noms n'apparaissent alors pas dans le FEC |

## 3. Colonnes absentes

`valeurs_ajoutees` liste chaque colonne absente ou incomplète et la valeur mise à la place. Elle se change dans `valeurs_par_defaut`.

- **Libellé** (`label`) et **pièce** (`piece`) : propose « Paie de mars 2025 » et « PAIE-2025-03 ».
- **Journal** : `journal`, choisi dans `lister_journaux`.
- **Date** (`date`) : propose le dernier jour du mois de paie et fais confirmer. Le nom du fichier est un indice, pas une preuve.
- **Compte et montant** : aucune valeur par défaut. S'ils manquent, demande un autre export.

Relance `analyser_fichier_import` après chaque réglage, jusqu'à `pret_a_importer`.

## 4. Colonnes en trop

`colonnes_retirees` liste les colonnes du fichier dont ZLCompta n'a pas besoin, avec un exemple. Elles ne sont pas importées et le fichier n'est pas modifié : n'enlève rien toi-même du texte.
Vérifie qu'aucune n'est utile : un libellé, une pièce ou un numéro d'écriture au titre inhabituel. Si oui, ajoute-la dans `colonnes`. La répartition analytique n'est pas reprise : dis-le.

## 5. Importer, après accord

Montre les valeurs ajoutées, les comptes à créer et `totaux_a_comparer_au_livre_de_paie` : l'utilisateur les compare au livre de paie. Puis `importer_fichier` avec exactement les mêmes paramètres.

## 6. Contrôler et rendre compte

- `detail_ecriture` : débit égal au crédit, bon journal, bonne date.
- `verifier_piste_audit` intacte.

Donne les numéros d'écriture, les valeurs par défaut utilisées et ce qui reste à vérifier. Garde le réglage trouvé : il resservira le mois suivant.

## Interdits

- Ajouter une ligne ou un montant pour équilibrer un fichier faux.
- Modifier le contenu du fichier avant de l'envoyer.
- Citer un salarié ou son salaire dans le compte rendu sans que ce soit demandé.
