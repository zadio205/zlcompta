---
name: zlcompta-import-banque
description: Adapter et importer dans ZLCompta un relevé bancaire TXT ou CSV de toute banque, même sans titres ou avec des colonnes absentes ou en trop. À utiliser pour « importe ce relevé », « adapte ce CSV de banque », « le relevé n'est pas reconnu ».
---

# Importer un relevé bancaire en TXT ou CSV

Objectif : toutes les opérations du relevé, avec le bon signe, une seule fois.

Outils nécessaires (connecteur MCP ZLCompta) : `lister_dossiers`, `analyser_fichier_import`, `importer_fichier`, `rapprochement_bancaire`, `plan_comptable`, `verifier_piste_audit`.
Droit de la clé : **saisie** (lecture pour l'analyse seule). Si le connecteur est absent, dis-le et arrête-toi.

Les fichiers CFONB 120, CAMT.053, MT940 et OFX s'importent directement dans l'écran Banque de ZLCompta : ils n'ont pas besoin d'être adaptés.

## 1. Analyser

1. Trouve le compte 512 de cette banque : `plan_comptable(company_id, prefixe="512")`. S'il y en a plusieurs, demande lequel.
2. Lis le fichier en entier et transmets son texte **tel quel** : `analyser_fichier_import(company_id, type_fichier="BANQUE", contenu, compte_banque="512000")`. Rien n'est enregistré.

## 2. Vérifier le sens des montants

Un encaissement est positif, un paiement négatif. Prends deux ou trois libellés parlants (prélèvement, virement reçu) et vérifie leur signe dans `lignes`. Si débit et crédit sont inversés, ou si une colonne est fausse, donne `colonnes` au complet
(rang à partir de 0, lu dans `apercu_brut`) et `ligne_titres` (-1 sans titres). La colonne du solde n'est jamais un montant.

Si tous les montants sont positifs sans colonne de sens, ne l'importe pas ainsi : demande un export avec débit et crédit.

## 3. Colonnes absentes

`valeurs_ajoutees` liste chaque colonne absente ou incomplète et la valeur mise à la place. Elle se change dans `valeurs_par_defaut`.

- **Libellé** (`label`) : « Opération CSV ». Un libellé plus précis aide le rapprochement. Garde le même si tu réimportes le fichier : il sert à repérer les doublons.
- **Date** (`date`) : aucune valeur par défaut. Une date unique pour tout un relevé fausse le rapprochement : demande d'abord un export daté, et n'en mets une qu'avec l'accord de l'utilisateur.
- **Date de valeur** : la date de l'opération. **Devise** : l'euro.
- **Montant** : aucune valeur par défaut.

## 4. Colonnes en trop

`colonnes_retirees` liste les colonnes du fichier dont ZLCompta n'a pas besoin, avec un exemple. Elles ne sont pas importées et le fichier n'est pas modifié : n'enlève rien toi-même du texte.
Vérifie qu'aucune n'est utile : une colonne Débit ou un libellé plus complet, par exemple. Si oui, change `colonnes`. Solde, catégorie, référence et type d'opération sont retirés normalement.

## 5. Importer, après accord

Quand le relevé donne les soldes, vérifie : solde de début + `total` = solde de fin. Un écart signale une ligne perdue ou un signe faux. Montre ensuite le nombre d'opérations, les valeurs ajoutées et `deja_importes`, puis `importer_fichier` avec exactement les mêmes paramètres.

## 6. Contrôler et rendre compte

- `rapprochement_bancaire(company_id, fiscal_year_id)` : les opérations sont là, à rapprocher.
- `verifier_piste_audit` intacte.

Donne le nombre d'opérations ajoutées, les doublons écartés et les valeurs par défaut utilisées. La suite est la mission `zlcompta-pointage`.

## Interdits

- Changer un signe ou un montant pour retomber sur le solde.
- Modifier le contenu du fichier avant de l'envoyer.
- Comptabiliser les opérations dans la foulée.
