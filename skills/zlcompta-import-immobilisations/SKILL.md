---
name: zlcompta-import-immobilisations
description: Adapter et importer dans ZLCompta un fichier TXT ou CSV d'immobilisations de tout logiciel, en complétant les colonnes absentes (compte, durée, mode). À utiliser pour « importe ces immobilisations », « reprends ce fichier d'immos », « il manque la durée dans ce fichier ».
---

# Importer des immobilisations en TXT ou CSV

Objectif : une fiche juste par bien encore présent, sans doublon, avec des valeurs par défaut connues de l'utilisateur.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `analyser_fichier_import`, `importer_fichier`, `immobilisations`, `plan_comptable`, `verifier_piste_audit`.
Droit de la clé : **saisie** (lecture pour l'analyse seule). Si le connecteur est absent, dis-le et arrête-toi.

## 1. Analyser

Lis le fichier en entier et transmets son texte **tel quel** : `analyser_fichier_import(company_id, type_fichier="IMMOBILISATIONS", contenu)`. Rien n'est enregistré.

Vérifie dans `lignes` que la valeur est bien la valeur d'**origine HT**, pas la valeur nette ni le TTC. Si une colonne est fausse, donne `colonnes` au complet (rang à partir de 0, lu dans `apercu_brut`) et `ligne_titres`.

## 2. Colonnes absentes

`valeurs_ajoutees` liste chaque colonne absente ou incomplète et la valeur mise à la place. Elle se change dans `valeurs_par_defaut`, une seule valeur pour toutes les lignes vides.

| Rôle | Valeur par défaut | À faire |
|---|---|---|
| `date` | aucune | demande la date de mise en service : elle décide des amortissements |
| `account` | 218300 | juge d'après les libellés ; vérifie avec `plan_comptable` |
| `years` | selon le compte, de 3 à 20 ans | compare aux biens semblables dans `immobilisations` et fais confirmer |
| `method` | LINEAIRE | ne choisis jamais seul un mode dégressif ou dérogatoire |
| `name` | « Immobilisation », compte et ligne | propose un libellé plus clair si le fichier en permet un |
| `location` | Siège social | |

La durée se lit aussi en mois ou se déduit d'un taux linéaire. La valeur d'origine n'a pas de valeur par défaut.

Si des biens de natures différentes n'ont pas de compte, une seule valeur ne convient pas : demande un export avec le compte, ou un fichier par nature.

## 3. Lire les avertissements

- **Biens déjà sortis** : ils ne sont pas importés. C'est voulu.
- **Amortissements cumulés** : ils ne sont pas repris, ZLCompta les recalcule. Compare après l'import.
- **Comptes absents du plan** : signale-les.

## 4. Importer, après accord

Montre le nombre de biens, le total, les valeurs ajoutées et les doublons. Puis `importer_fichier` avec exactement les mêmes paramètres.

## 5. Contrôler et rendre compte

- `immobilisations` : le brut du fichier est égal aux comptes 20 et 21, le cumul est proche du compte 28. Explique chaque écart.
- `verifier_piste_audit` intacte.

Donne le nombre de fiches créées, les valeurs par défaut utilisées et les écarts qui restent.

## Interdits

- Prendre la date du jour ou une date inventée comme mise en service.
- Modifier le contenu du fichier avant de l'envoyer.
- Passer les dotations dans la foulée : c'est la mission `zlcompta-immobilisations`.
